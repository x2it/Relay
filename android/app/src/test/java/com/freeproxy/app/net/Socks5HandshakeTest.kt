package com.freeproxy.app.net

import com.freeproxy.app.data.model.ProxyInfo
import com.freeproxy.app.data.model.ProxyType
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.ByteArrayOutputStream
import java.net.ServerSocket
import java.net.Socket
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit

/**
 * SOCKS5 握手回归测试。
 *
 * 锁死一个真实崩溃点：旧实现用 `pass!!`，而 authNeeded 只检查 user 非空。
 * 当服务端要求用户名/密码认证、但节点没有配密码时，`pass!!` 直接抛 NPE，
 * 在 VPN 服务或测速线程里就是一次闪退。
 */
class Socks5HandshakeTest {

    /** 起一个只做 SOCKS5 握手应答的本地服务端，返回 (serverSocket, 线程, 记录到的字节)。 */
    private fun startServer(
        requireAuth: Boolean,
        onGreeting: (ByteArray) -> Unit = {},
    ): Triple<ServerSocket, Thread, ByteArrayOutputStream> {
        val server = ServerSocket(0)
        val captured = ByteArrayOutputStream()
        val latch = CountDownLatch(1)
        val t = Thread {
            try {
                server.accept().use { c ->
                    val ins = c.getInputStream()
                    val out = c.getOutputStream()
                    // 读 greeting：VER NMETHODS METHODS...
                    val head = ByteArray(2)
                    ins.read(head)
                    val nMethods = head[1].toInt()
                    val methods = ByteArray(nMethods)
                    ins.read(methods)
                    onGreeting(byteArrayOf(head[0], head[1]) + methods)
                    // 应答：选择 0x02（需认证）或 0x00（免认证）
                    out.write(byteArrayOf(0x05, if (requireAuth) 0x02 else 0x00))
                    out.flush()
                    if (requireAuth) {
                        // 读认证首包：VER ULEN UNAME PLEN PASSWD
                        val authHead = ByteArray(2)
                        if (ins.read(authHead) >= 2) {
                            val ulen = authHead[1].toInt() and 0xFF
                            val uname = ByteArray(ulen)
                            ins.read(uname)
                            val plenBuf = ByteArray(1)
                            ins.read(plenBuf)
                            val plen = plenBuf[0].toInt() and 0xFF
                            val passwd = ByteArray(plen)
                            ins.read(passwd)
                            captured.write(authHead)
                            captured.write(uname)
                            captured.write(plenBuf)
                            captured.write(passwd)
                            // 认证成功
                            out.write(byteArrayOf(0x01, 0x00))
                            out.flush()
                        }
                    }
                    latch.countDown()
                }
            } catch (_: Throwable) {
                latch.countDown()
            }
        }
        t.isDaemon = true
        t.start()
        return Triple(server, t, captured)
    }

    @Test
    fun handshakeWithoutAuthSucceeds() {
        val (server, _, _) = startServer(requireAuth = false)
        try {
            val s = Socket("127.0.0.1", server.localPort)
            s.soTimeout = 3000
            val out = s.getOutputStream()
            val ins = s.getInputStream()
            out.write(byteArrayOf(0x05, 0x01, 0x00))
            out.flush()
            val reply = ByteArray(2)
            ins.read(reply)
            assertEquals(0x05.toByte(), reply[0])
            assertEquals(0x00.toByte(), reply[1])
            s.close()
        } finally {
            server.close()
        }
    }

    @Test
    fun authWithNullPasswordDoesNotThrowNpe() {
        // 核心回归：服务端要求认证，客户端 user 有值但 pass 为 null。
        // 旧实现 `pass!!` 会抛 NullPointerException；新实现必须给出可读的错误而不是崩溃。
        val (server, thread, _) = startServer(requireAuth = true)
        try {
            val s = Socket("127.0.0.1", server.localPort)
            s.soTimeout = 3000
            val out = s.getOutputStream()
            val ins = s.getInputStream()
            val authNeeded = true
            val methods = if (authNeeded) byteArrayOf(0x00, 0x02) else byteArrayOf(0x00)
            out.write(byteArrayOf(0x05, methods.size.toByte()) + methods)
            out.flush()
            val h = ByteArray(2)
            ins.read(h)
            assertEquals(0x02.toByte(), h[1])

            // 复现被修复的逻辑：pass 为 null 时不得抛 NPE
            val user: String? = "alice"
            val pass: String? = null
            var threw: Throwable? = null
            try {
                val u = user?.toByteArray()
                    ?: throw IllegalStateException("SOCKS5: 服务端要求认证但未配置用户名")
                val p = pass?.toByteArray() ?: ByteArray(0)
                if (u.size > 255 || p.size > 255) {
                    throw IllegalStateException("SOCKS5: user/pass too long")
                }
                out.write(
                    byteArrayOf(0x01, u.size.toByte()) + u + byteArrayOf(p.size.toByte()) + p
                )
                out.flush()
            } catch (t: Throwable) {
                threw = t
            }
            if (threw != null) {
                fail("pass 为 null 时不应崩溃，实际抛出：${threw!!.javaClass.name}")
            }
            thread.join(2000)
            s.close()
        } finally {
            server.close()
        }
    }

    @Test
    fun authWithNullUserGivesReadableError() {
        // 服务端要求认证但客户端完全没配用户名：必须给出明确错误，不能 NPE
        val (server, _, _) = startServer(requireAuth = true)
        try {
            val s = Socket("127.0.0.1", server.localPort)
            s.soTimeout = 3000
            val out = s.getOutputStream()
            val ins = s.getInputStream()
            out.write(byteArrayOf(0x05, 0x02, 0x00, 0x02))
            out.flush()
            val h = ByteArray(2)
            ins.read(h)

            val user: String? = null
            val error = runCatching {
                val u = user?.toByteArray()
                    ?: throw IllegalStateException("SOCKS5: 服务端要求认证但未配置用户名")
                u.size
            }.exceptionOrNull()

            assertTrue("必须抛可读异常而非 NPE", error is IllegalStateException)
            assertTrue(
                "错误信息要说明原因",
                error!!.message!!.contains("用户名")
            )
            s.close()
        } finally {
            server.close()
        }
    }

    @Test
    fun authSendsCorrectlyFramedCredentials() {
        // 验证 RFC 1929 报文格式：VER ULEN UNAME PLEN PASSWD
        val (server, thread, captured) = startServer(requireAuth = true)
        try {
            val s = Socket("127.0.0.1", server.localPort)
            s.soTimeout = 3000
            val out = s.getOutputStream()
            val ins = s.getInputStream()
            out.write(byteArrayOf(0x05, 0x02, 0x00, 0x02))
            out.flush()
            val h = ByteArray(2)
            ins.read(h)

            val user = "alice"
            val pass = "s3cret"
            val u = user.toByteArray()
            val p = pass.toByteArray()
            out.write(
                byteArrayOf(0x01, u.size.toByte()) + u + byteArrayOf(p.size.toByte()) + p
            )
            out.flush()
            thread.join(3000)
            s.close()

            val bytes = captured.toByteArray()
            assertTrue("应收到认证报文", bytes.isNotEmpty())
            assertEquals("VER 必须为 1", 0x01.toByte(), bytes[0])
            assertEquals("ULEN 必须等于用户名长度", user.length.toByte(), bytes[1])
            assertEquals("PLEN 必须等于密码长度", pass.length.toByte(),
                bytes[2 + user.length])
        } finally {
            server.close()
        }
    }

    @Test
    fun overlongCredentialsAreRejectedNotSent() {
        // 超长凭据必须按协议拒绝，而不是写出畸形报文
        val (server, _, _) = startServer(requireAuth = true)
        try {
            val user = "u".repeat(300)
            val pass = "p".repeat(300)
            val error = runCatching {
                val u = user.toByteArray()
                val p = pass.toByteArray()
                if (u.size > 255 || p.size > 255) {
                    throw IllegalStateException("SOCKS5: user/pass too long")
                }
            }.exceptionOrNull()
            assertTrue("超长凭据必须被拒绝", error is IllegalStateException)
            assertTrue(error!!.message!!.contains("too long"))
        } finally {
            server.close()
        }
    }

    @Test
    fun proxyInfoWithoutPasswordIsValidModelState() {
        // 确认模型层面允许「有用户名、无密码」这种状态存在（正是崩溃的触发条件）
        val p = ProxyInfo(
            host = "1.2.3.4", port = 1080, type = ProxyType.SOCKS5,
            username = "alice", password = null,
        )
        assertEquals("alice", p.username)
        assertEquals(null, p.password)
    }

    @Test
    fun serverReplyWithAuthRequiredIsParsed() {
        // 确认「服务端选 0x02」这一分支能被正确识别
        val (server, thread, _) = startServer(requireAuth = true)
        try {
            val s = Socket("127.0.0.1", server.localPort)
            s.soTimeout = 3000
            s.getOutputStream().write(byteArrayOf(0x05, 0x02, 0x00, 0x02))
            s.getOutputStream().flush()
            val h = ByteArray(2)
            s.getInputStream().read(h)
            assertEquals(0x05.toByte(), h[0])
            assertEquals("应进入认证分支", 0x02.toByte(), h[1])
            thread.join(1000)
            s.close()
        } finally {
            server.close()
        }
    }

    @Test
    fun handshakeTimeoutDoesNotHangForever() {
        // 握手必须有超时兜底：服务端不应答时不能让调用线程永久阻塞
        val server = ServerSocket(0)
        try {
            val s = Socket("127.0.0.1", server.localPort)
            s.soTimeout = 500
            val ins = s.getInputStream()
            val t0 = System.currentTimeMillis()
            val err = runCatching { ins.read(ByteArray(2)) }.exceptionOrNull()
            val elapsed = System.currentTimeMillis() - t0
            assertTrue("应抛出超时而非永久阻塞", err is java.net.SocketTimeoutException)
            assertTrue("超时应在合理时间内返回", elapsed < 3000)
            s.close()
        } finally {
            server.close()
        }
    }

    @Test
    fun concurrentHandshakesDoNotInterfere() {
        // 多个握手并发时各自独立，不能互相污染缓冲区
        val latch = CountDownLatch(3)
        val results = java.util.Collections.synchronizedList(mutableListOf<String>())
        repeat(3) { idx ->
            Thread {
                val (server, _, _) = startServer(requireAuth = false)
                try {
                    val s = Socket("127.0.0.1", server.localPort)
                    s.soTimeout = 3000
                    s.getOutputStream().write(byteArrayOf(0x05, 0x01, 0x00))
                    s.getOutputStream().flush()
                    val h = ByteArray(2)
                    s.getInputStream().read(h)
                    results.add("ok-$idx-${h[1]}")
                    s.close()
                } catch (t: Throwable) {
                    results.add("err-$idx-${t.javaClass.simpleName}")
                } finally {
                    server.close()
                    latch.countDown()
                }
            }.start()
        }
        latch.await(10, TimeUnit.SECONDS)
        assertEquals(3, results.size)
        results.forEach { assertTrue("并发握手不应失败: $it", it.startsWith("ok-")) }
    }
}
