package com.freeproxy.app.vpn

import java.nio.ByteBuffer

/**
 * 自研轻量 TUN 的 IPv4/TCP/UDP 组包与头部解析（纯 JVM，无 Android 依赖，可单测）。
 *
 * 这里集中管理所有协议头偏移，避免再出现「校验和写到偏移 0 覆盖 version/IHL」
 * 或「16 位 short 右移 4 位取 TCP data offset 得到 0」这类一次性毁掉整条 TUN 的缺陷。
 * 字段偏移严格遵循 RFC 791 / RFC 793 / RFC 768：
 *   IPv4: 0=ver/ihl, 2=totalLen, 4=id, 6=flags/frag, 8=ttl, 9=proto,
 *         10=headerChecksum, 12=srcIp, 16=dstIp
 *   TCP : 0=srcPort, 2=dstPort, 4=seq, 8=ack, 12=dataOffset<<4|reserved,
 *         13=flags, 14=window, 16=checksum
 *   UDP : 0=srcPort, 2=dstPort, 4=length, 6=checksum
 */
object TunPacketCodec {

    private const val IP_HDR = 20
    private const val TCP_HDR = 20
    private const val UDP_HDR = 8

    /** 16 位因特网校验和（补码和取反），返回 0..0xFFFF。 */
    fun checksum(data: ByteArray, off: Int, len: Int): Int {
        var sum = 0L
        var i = off
        while (i < off + len - 1) {
            sum += (((data[i].toInt() and 0xFF) shl 8) or (data[i + 1].toInt() and 0xFF))
            i += 2
        }
        if (i < off + len) sum += ((data[i].toInt() and 0xFF) shl 8)
        while ((sum shr 16) != 0L) sum = (sum and 0xFFFF) + (sum shr 16)
        return (sum.inv() and 0xFFFF).toInt()
    }

    /** 含伪首部的传输层校验和（TCP/UDP 共用）。 */
    fun transportChecksum(pseudo: ByteArray, data: ByteArray, off: Int, len: Int): Int {
        var sum = 0L
        fun add(bs: ByteArray, o: Int, l: Int) {
            var i = o
            while (i < o + l - 1) {
                sum += (((bs[i].toInt() and 0xFF) shl 8) or (bs[i + 1].toInt() and 0xFF))
                i += 2
            }
            if (i < o + l) sum += ((bs[i].toInt() and 0xFF) shl 8)
        }
        add(pseudo, 0, pseudo.size)
        add(data, off, len)
        while ((sum shr 16) != 0L) sum = (sum and 0xFFFF) + (sum shr 16)
        return (sum.inv() and 0xFFFF).toInt()
    }

    /**
     * TCP Data Offset（以 4 字节为单位，标准 20 字节头 = 5）。
     * 必须只读第 12 字节的高 4 位；读 16 位 short 再 shr 4 会得到 0。
     */
    fun tcpDataOffset(buf: ByteBuffer, tcpStart: Int): Int =
        (buf.get(tcpStart + 12).toInt() shr 4) and 0xF

    /** 构造完整 IPv4 + TCP 回包（含合法 IP 头校验和与 TCP 伪首部校验和）。 */
    fun buildTcpReply(
        srcIp: Int, dstIp: Int, srcPort: Int, dstPort: Int,
        seq: Long, ack: Long, flags: Int,
        payload: ByteArray? = null,
        window: Short = 0x2000,
        identification: Int = 0,
    ): ByteArray {
        val payLen = payload?.size ?: 0
        val total = IP_HDR + TCP_HDR + payLen
        val bb = ByteBuffer.allocate(total)

        bb.put(((4 shl 4) or 5).toByte())
        bb.put(0)
        bb.putShort(total.toShort())
        bb.putShort(identification.toShort())
        bb.putShort(0)
        bb.put(64)
        bb.put(6)
        bb.putShort(0)
        bb.putInt(srcIp)
        bb.putInt(dstIp)
        bb.putShort(10, checksum(bb.array(), 0, IP_HDR).toShort())

        bb.putShort(srcPort.toShort())
        bb.putShort(dstPort.toShort())
        bb.putInt(seq.toInt())
        bb.putInt(ack.toInt())
        bb.put((5 shl 4).toByte())
        bb.put((flags and 0xFF).toByte())
        bb.putShort(window)
        bb.putShort(0)
        bb.putShort(0)
        if (payload != null) bb.put(payload)

        val ph = ByteBuffer.allocate(12)
        ph.putInt(srcIp); ph.putInt(dstIp)
        ph.put(0); ph.put(6); ph.putShort((TCP_HDR + payLen).toShort())
        bb.putShort(IP_HDR + 16, transportChecksum(ph.array(), bb.array(), IP_HDR, TCP_HDR + payLen).toShort())
        return bb.array()
    }

    /** 构造完整 IPv4 + UDP 回包（含合法 IP 头校验和与 UDP 伪首部校验和）。 */
    fun buildUdpReply(
        srcIp: Int, dstIp: Int, srcPort: Int, dstPort: Int,
        payload: ByteArray,
        identification: Int = 0,
    ): ByteArray {
        val payLen = payload.size
        val udpTotal = UDP_HDR + payLen
        val total = IP_HDR + udpTotal
        val bb = ByteBuffer.allocate(total)

        bb.put(((4 shl 4) or 5).toByte())
        bb.put(0)
        bb.putShort(total.toShort())
        bb.putShort(identification.toShort())
        bb.putShort(0)
        bb.put(64)
        bb.put(17)
        bb.putShort(0)
        bb.putInt(srcIp)
        bb.putInt(dstIp)
        bb.putShort(10, checksum(bb.array(), 0, IP_HDR).toShort())

        bb.putShort(srcPort.toShort())
        bb.putShort(dstPort.toShort())
        bb.putShort(udpTotal.toShort())
        bb.putShort(0)
        bb.put(payload)

        val ph = ByteBuffer.allocate(12)
        ph.putInt(srcIp); ph.putInt(dstIp)
        ph.put(0); ph.put(17); ph.putShort(udpTotal.toShort())
        bb.putShort(IP_HDR + 6, transportChecksum(ph.array(), bb.array(), IP_HDR, udpTotal).toShort())
        return bb.array()
    }
}
