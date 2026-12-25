package com.freeproxy.app.vpn

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.nio.ByteBuffer

/**
 * 回归测试：自研 TUN 回包必须产生合法 IPv4/TCP/UDP 报文。
 *
 * 历史缺陷（曾导致「自检全通、连上 VPN 却 ERR_TIMED_OUT」）：
 *   1. IP Header Checksum 被写到偏移 0，覆盖 Version/IHL(0x45) → 内核丢弃全部回包；
 *   2. TCP Data Offset 用 16 位 short shr 4 计算得到 0 → 20 字节 TCP 头被当载荷转发。
 */
class TunPacketCodecTest {

    private val srcIp = ipInt("8.8.8.8")
    private val dstIp = ipInt("10.0.2.1")

    private fun ipInt(s: String): Int {
        val p = s.split(".").map { it.toInt() }
        return (p[0] shl 24) or (p[1] shl 16) or (p[2] shl 8) or p[3]
    }

    private fun u16(b: ByteArray, off: Int): Int =
        ((b[off].toInt() and 0xFF) shl 8) or (b[off + 1].toInt() and 0xFF)

    @Test
    fun tcpReplyHasValidIpv4HeaderAndChecksum() {
        val payload = "HTTP/1.1 200 OK\r\n\r\n".toByteArray()
        val pkt = TunPacketCodec.buildTcpReply(
            srcIp = srcIp, dstIp = dstIp, srcPort = 443, dstPort = 51000,
            seq = 123456L, ack = 654321L, flags = 0x18, payload = payload,
        )

        assertEquals(0x45, pkt[0].toInt() and 0xFF)          // version=4, IHL=5
        assertEquals(20 + 20 + payload.size, u16(pkt, 2))   // total length
        assertEquals(64, pkt[8].toInt() and 0xFF)           // TTL
        assertEquals(6, pkt[9].toInt() and 0xFF)            // TCP
        assertEquals(srcIp, ByteBuffer.wrap(pkt).getInt(12))
        assertEquals(dstIp, ByteBuffer.wrap(pkt).getInt(16))
        // 含校验和的整个 IP 头求一补和必须为 0（校验和正确）
        assertEquals(0, TunPacketCodec.checksum(pkt, 0, 20))
        assertEquals(pkt.size, u16(pkt, 2))
    }

    @Test
    fun tcpReplyHasValidTcpHeaderChecksumAndPayload() {
        val payload = "hello".toByteArray()
        val pkt = TunPacketCodec.buildTcpReply(
            srcIp, dstIp, 443, 51000, 100L, 200L, 0x18, payload,
        )
        val bb = ByteBuffer.wrap(pkt)
        assertEquals(443, u16(pkt, 20))
        assertEquals(51000, u16(pkt, 22))
        assertEquals(100L, bb.getInt(24).toLong() and 0xFFFFFFFFL)
        assertEquals(200L, bb.getInt(28).toLong() and 0xFFFFFFFFL)
        assertEquals(0x50, pkt[32].toInt() and 0xFF)        // dataOffset=5
        assertEquals(0x18, pkt[33].toInt() and 0xFF)        // PSH|ACK
        assertEquals(0x2000, u16(pkt, 34))

        val ph = ByteBuffer.allocate(12)
        ph.putInt(srcIp); ph.putInt(dstIp); ph.put(0); ph.put(6)
        ph.putShort((20 + payload.size).toShort())
        assertEquals(0, TunPacketCodec.transportChecksum(ph.array(), pkt, 20, 20 + payload.size))
        assertEquals("hello", String(pkt, 40, payload.size, Charsets.US_ASCII))
    }

    @Test
    fun udpReplyHasValidIpv4AndUdpChecksum() {
        // 标准 DNS 响应片段
        val payload = byteArrayOf(0x12, 0x34, 0x81.toByte(), 0x80.toByte(), 0, 1, 0, 1, 0, 0, 0, 0)
        val pkt = TunPacketCodec.buildUdpReply(
            srcIp, dstIp, 53, 54321, payload,
        )
        assertEquals(0x45, pkt[0].toInt() and 0xFF)
        assertEquals(20 + 8 + payload.size, u16(pkt, 2))
        assertEquals(17, pkt[9].toInt() and 0xFF)
        assertEquals(0, TunPacketCodec.checksum(pkt, 0, 20))
        assertEquals(53, u16(pkt, 20))
        assertEquals(54321, u16(pkt, 22))
        assertEquals(8 + payload.size, u16(pkt, 24))

        val ph = ByteBuffer.allocate(12)
        ph.putInt(srcIp); ph.putInt(dstIp); ph.put(0); ph.put(17)
        ph.putShort((8 + payload.size).toShort())
        assertEquals(0, TunPacketCodec.transportChecksum(ph.array(), pkt, 20, 8 + payload.size))
    }

    @Test
    fun tcpDataOffsetParsesRealTcpHeaders() {
        // 构造真实 IPv4+TCP SYN / SYN-ACK / PSH+ACK 三种头部
        for (flags in listOf(0x02, 0x12, 0x18)) {
            val pkt = TunPacketCodec.buildTcpReply(
                srcIp, dstIp, 443, 51000, 1L, 2L, flags,
                if (flags == 0x18) byteArrayOf(0x16, 0x03, 0x01) else null,
            )
            assertEquals("flags=$flags", 5, TunPacketCodec.tcpDataOffset(ByteBuffer.wrap(pkt), 20))
            val dataOffset = TunPacketCodec.tcpDataOffset(ByteBuffer.wrap(pkt), 20)
            assertEquals("flags=$flags", 40, 20 + dataOffset * 4)
        }
    }

    @Test
    fun checksumRejectsCorruptedHeader() {
        val pkt = TunPacketCodec.buildTcpReply(srcIp, dstIp, 443, 51000, 1L, 2L, 0x12)
        assertEquals(0, TunPacketCodec.checksum(pkt, 0, 20))
        pkt[12] = (pkt[12].toInt() xor 0x01).toByte() // 篡改 srcIp 一比特
        assertTrue(TunPacketCodec.checksum(pkt, 0, 20) != 0)
    }
}
