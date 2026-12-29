package com.freeproxy.app.io

import java.io.File
import java.io.RandomAccessFile

/**
 * 只读文件尾部，不把整份日志读进内存。
 *
 * 为什么需要它：崩溃日志与运行日志都是会一直追加的文件，而读它们的地方恰恰是
 * 「已经出事」的时候 —— 未捕获异常处理器、诊断页。旧写法是 `file.readText().takeLast(N)`，
 * 先把整份文件读成字符串再截断；文件涨到几十 MB 时，这一步自己就会抛 OutOfMemoryError，
 * 原来的错误被覆盖掉，用户看到的还是一条 OOM。
 *
 * 这里直接从尾部按块往回读，内存里最多只有 maxBytes 的字节，外加一行补齐。
 */
object TailFile {

    /** 读取尾部 maxBytes 字节；从第一个完整行开始，避免半行乱码。 */
    fun readTail(file: File, maxBytes: Int): String {
        if (!file.isFile || file.length() == 0L) return ""
        val cap = maxBytes.coerceIn(1024, 4 * 1024 * 1024)
        return runCatching {
            RandomAccessFile(file, "r").use { raf ->
                val len = raf.length()
                val from = (len - cap).coerceAtLeast(0L)
                raf.seek(from)
                val buf = ByteArray((len - from).toInt())
                raf.readFully(buf)
                val text = String(buf, Charsets.UTF_8)
                if (from == 0L) text else text.substringAfter('\n', text)
            }
        }.getOrDefault("")
    }

    /** 把文件裁到只剩尾部 maxBytes 并写到临时文件后改名，全程不整份加载。 */
    fun trimTo(file: File, maxBytes: Int): Boolean {
        if (!file.isFile) return false
        return runCatching {
            val tail = readTail(file, maxBytes)
            val tmp = File(file.parentFile, file.name + ".tmp")
            tmp.writeText(tail, Charsets.UTF_8)
            if (!tmp.renameTo(file)) {
                file.delete()
                tmp.renameTo(file)
            }
            true
        }.getOrDefault(false)
    }
}
