# -*- coding: utf-8 -*-
"""netinfo：本机可达地址的判定。

二维码/订阅地址必须写"手机真的能连上"的地址，写 127.0.0.1 一律不可用。
这里只做三件事：取本机局域网 IPv4、判断是否回环、判断监听是否对外。
"""
from __future__ import annotations

import ipaddress
import socket

LOOPBACK = {"127.0.0.1", "localhost", "::1", "0:0:0:0:0:0:0:1"}


def is_loopback(host: str) -> bool:
    h = (host or "").strip().lower()
    if not h:
        return True
    if h in LOOPBACK:
        return True
    try:
        return ipaddress.ip_address(h).is_loopback
    except ValueError:
        return False


def connect_host(host: str, default: str = "127.0.0.1") -> str:
    """把「监听地址」换成「本机可连地址」。

    通配地址（0.0.0.0 / :: / * / 空）是给 bind 用的，拿它当 connect 的目标在
    Windows 上直接是 WinError 10049（该请求的地址无效）。所有从本机发起的自检、
    看门狗探测、出口验证都必须先过这里，否则「开了局域网访问」就会让自检全部失败，
    界面上表现为「节点都可用但出口不通」，看门狗还会误判端口没起来去关系统代理。
    """
    h = (host or "").strip()
    if not h or is_wildcard(h) or is_loopback(h):
        return default
    return h


def is_wildcard(host: str) -> bool:
    h = (host or "").strip()
    return h in ("", "0.0.0.0", "::", "*")


def listens_lan(host: str) -> bool:
    """监听在通配地址上才可能被同网段设备访问。"""
    return is_wildcard(host) or not is_loopback(host)


def _usable(ip: str) -> bool:
    if not ip or is_loopback(ip):
        return False
    # 169.254.x.x 是没连上网时的自分配地址，手机连不上
    return not ip.startswith("169.254.")


def lan_ip(default: str = "") -> str:
    """取本机对外网卡的 IPv4（UDP connect 不真正发包，只让内核选出口）。"""
    ip = ""
    for probe in (("223.5.5.5", 80), ("8.8.8.8", 53)):
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                s.connect(probe)
                ip = s.getsockname()[0]
            finally:
                s.close()
        except OSError:
            ip = ""
        if _usable(ip):
            return ip
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            cand = info[4][0]
            if _usable(cand):
                return cand
    except OSError:
        pass
    return default


def pick_host(bound_host: str, request_host: str = "") -> str:
    """决定二维码/订阅地址该写哪个主机。

    优先用"用户此刻访问控制台用的主机"（他显然能连上），
    其次用本机局域网 IP；都拿不到时退回回环地址。
    """
    rh = (request_host or "").strip()
    if rh:
        rh = rh.split("://")[-1].split("/")[0]
        if rh.startswith("["):
            rh = rh[1:].split("]")[0]
        else:
            rh = rh.rsplit(":", 1)[0] if rh.count(":") == 1 else rh
        if rh and not is_loopback(rh) and not is_wildcard(rh):
            return rh
    if listens_lan(bound_host):
        cand = lan_ip()
        if cand and not is_loopback(cand):
            return cand
    return "127.0.0.1"
