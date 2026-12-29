package com.freeproxy.app.io

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.nio.file.Files

/**
 * 尾读的两个承诺：只取尾部、不整份加载。
 * 这两个承诺是崩溃处理器能不能活下来的分界 —— 一旦退化成 readText()，
 * 日志涨到几十 MB 时它自己就 OOM，用户看到的永远是一条 OOM。
 */
class TailFileTest {

    private fun tmpFile(): File = Files.createTempFile("tail", ".log").toFile().also { it.deleteOnExit() }

    @Test
    fun tailKeepsTheEndNotTheStart() {
        val f = tmpFile()
        // 头部必须是完整行：尾读从窗口起点下一行开始，半行属于「不完整」会被丢掉
        val head = ("旧记录一行\n").repeat(8_000)
        val tail = "新的一行\n"
        f.writeText(head + tail, Charsets.UTF_8)
        val got = TailFile.readTail(f, 1024)
        assertTrue(got.endsWith(tail))
        assertTrue(got.length <= 2048)
    }

    @Test
    fun tailStartsAtWholeLine() {
        val f = tmpFile()
        // 首行足够长，保证 1024 字节的窗口一定落在某一行的中间
        f.writeText("y".repeat(4000) + "\nFIRST\nSECOND\n", Charsets.UTF_8)
        val got = TailFile.readTail(f, 1024)
        assertTrue(got.startsWith("FIRST\n"))
        assertTrue(got.endsWith("SECOND\n"))
    }

    @Test
    fun smallFileIsReturnedWhole() {
        val f = tmpFile()
        f.writeText("只有一行\n", Charsets.UTF_8)
        assertEquals("只有一行\n", TailFile.readTail(f, 64 * 1024))
    }

    @Test
    fun missingFileIsEmptyNotACrash() {
        assertEquals("", TailFile.readTail(File("/tmp/relay-nope-${System.nanoTime()}.log"), 1024))
    }

    @Test
    fun trimShrinksFileAndKeepsTail() {
        val f = tmpFile()
        val tail = "最后的记录\n"
        f.writeText("x".repeat(200_000) + "\n" + tail, Charsets.UTF_8)
        assertTrue(TailFile.trimTo(f, 4096))
        assertTrue(f.length() <= 4096)
        assertTrue(f.readText(Charsets.UTF_8).endsWith(tail))
    }
}
