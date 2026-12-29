# -*- coding: utf-8 -*-
"""打包层的两条硬约束：版本同源、Windows 不弹黑窗。

两个已修的问题：关于窗口显示的版本号与真实版本对不上；点打开 Google 会弹出多个
sing-box 命令窗口。前者根因是 exe 的文件属性没有版本资源，
后者根因是 GUI 进程起控制台子进程没带 CREATE_NO_WINDOW。两条都用源码级断言钉住。
"""
from pathlib import Path

from config import APP_VERSION

ROOT = Path(__file__).resolve().parent.parent


def test_spec_stamps_version_from_config():
    src = (ROOT / "Relay.spec").read_text(encoding="utf-8")
    assert "from config import APP_VERSION" in src, "版本必须从 config 取，不能另写一份"
    assert "version=_verfile" in src, "EXE 必须带版本资源，否则属性页版本为空"


def test_version_info_template_uses_real_version():
    """按 spec 的逻辑生成一次，字符串版本与固定版本都要是当前版本。"""
    spec = (ROOT / "Relay.spec").read_text(encoding="utf-8")
    head = spec.split("a = Analysis")[0]
    ns = {"__file__": str(ROOT / "Relay.spec")}
    exec(compile(head, "Relay.spec", "exec"), ns)    # noqa: S102  只执行 spec 的版本段
    text = Path(ns["_verfile"]).read_text(encoding="utf-8")
    assert f"FileVersion', '{APP_VERSION}'" in text
    assert f"ProductVersion', '{APP_VERSION}'" in text
    nums = tuple(int(x) for x in APP_VERSION.split(".")[:3])
    assert f"filevers={nums + (0,)}".replace(" ", "") in text.replace(" ", "")


def test_all_subprocess_spawns_go_through_hidden_helper():
    """sing-box / icotool 一律经 core.proc 起，Windows 才不会闪黑框。"""
    bad = []
    for path in list((ROOT / "core").rglob("*.py")) + list((ROOT / "ui").rglob("*.py")):
        if path.name in ("proc.py",) or "test" in path.name:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if "subprocess.Popen(" in text or "subprocess.run(" in text:
            bad.append(str(path.relative_to(ROOT)))
    assert not bad, f"这些文件绕过了 core.proc，Windows 上会弹命令行窗口：{bad}"


def test_hidden_kwargs_is_noop_off_windows():
    from core import proc
    if not proc.IS_WIN:
        assert proc.hidden_kwargs() == {}
