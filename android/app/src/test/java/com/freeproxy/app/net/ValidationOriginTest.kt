package com.freeproxy.app.net

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

/**
 * L2 假代理判据回归。
 *
 * 旧判据「origin == 代理 host 即假代理」会把出口 IP 等于入口 IP 的
 * BGP/单机 VPS 节点全杀掉（付费节点的常态），表现为「一键找可用恒为 0」。
 * 正确判据：只有出口落在回环/私网/链路本地才算没出这台设备。
 */
class ValidationOriginTest {

    @Test
    fun loopbackAndPrivateAreRejected() {
        assertTrue(ValidationTester.isNonRoutableOrigin("127.0.0.1"))
        assertTrue(ValidationTester.isNonRoutableOrigin("10.0.0.5"))
        assertTrue(ValidationTester.isNonRoutableOrigin("192.168.1.1"))
        assertTrue(ValidationTester.isNonRoutableOrigin("169.254.1.1"))
        assertTrue(ValidationTester.isNonRoutableOrigin("172.16.0.1"))
        assertTrue(ValidationTester.isNonRoutableOrigin("172.31.255.255"))
        assertTrue(ValidationTester.isNonRoutableOrigin("::1"))
        assertTrue(ValidationTester.isNonRoutableOrigin("fe80::1"))
        assertTrue(ValidationTester.isNonRoutableOrigin("fd12:3456::1"))
        assertTrue(ValidationTester.isNonRoutableOrigin("::ffff:127.0.0.1"))
        assertTrue(ValidationTester.isNonRoutableOrigin(""))
        assertTrue(ValidationTester.isNonRoutableOrigin("  "))
    }

    @Test
    fun publicExitIsAcceptedEvenWhenEqualToProxyHost() {
        // 单机 VPS / BGP 节点：出口 IP 就是入口 IP，必须放行
        assertFalse(ValidationTester.isNonRoutableOrigin("154.21.88.10"))
        assertFalse(ValidationTester.isNonRoutableOrigin("8.8.8.8"))
        assertFalse(ValidationTester.isNonRoutableOrigin("172.32.0.1"))
        assertFalse(ValidationTester.isNonRoutableOrigin("172.15.0.1"))
        assertFalse(ValidationTester.isNonRoutableOrigin("2001:db8::1"))
        assertFalse(ValidationTester.isNonRoutableOrigin("::ffff:8.8.8.8"))
    }
}
