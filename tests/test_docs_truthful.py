# -*- coding: utf-8 -*-
"""README / docs 与现实对不上的地方，机器扫。

仓库信息与实现脱节时，形态很固定：
- 链接指向已经改名的文件（`docs/04-xxx.md` → `docs/04-yyy.md`），点开 404；
- 代码树里写的路径早就不存在（`relay/xxx.py`），照着找找不到；
- 下载入口指向带版本号的文件名，发一次版就失效；
- 版本表列数不一致，GitHub 直接渲染成乱行。

人不会每月去点一遍所有链接，所以放进测试。
"""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = ROOT / "README.md"

# 外链白名单：这些域名在测试环境里不保证可达，只做格式检查
EXTERNAL_OK = ("https://github.com/", "https://img.shields.io/", "https://w3b.pub/",
               "http://", "https://")


def _readme() -> str:
    return README.read_text(encoding="utf-8")


def test_relative_links_point_at_real_files():
    """README 里的相对链接（文档、脚本、目录）必须真的存在。"""
    text = _readme()
    links = re.findall(r"\]\(([^)\s]+)\)", text)
    broken = []
    for link in links:
        if link.startswith(("http://", "https://", "#", "mailto:")):
            continue
        target = link.split("#")[0].strip()
        if not target:
            continue
        path = (ROOT / target).resolve()
        if not path.exists():
            broken.append(link)
    assert not broken, f"README 里有指向不存在路径的链接：{broken}"


def test_code_paths_in_readme_exist():
    """正文里用来指路的路径（`core/xxx.py`、`android/`…）必须存在。"""
    text = _readme()
    cand = set(re.findall(r"`([A-Za-z0-9_./-]+\.(?:py|kt|json|yaml|yml|md|html|css|js))`", text))
    cand |= set(re.findall(r"`((?:android|console|core|ui|docs|tools|tests|assets)/[\w./-]+)`", text))
    missing = [c for c in sorted(cand) if not (ROOT / c).exists()]
    # 允许示例性路径（比如压缩包内的 bin\sing-box.exe 不会被写成 posix 形式）
    missing = [m for m in missing
               if not m.startswith(("bin/", "Relay/", "/"))]  # "/" 开头是 HTTP 路由，不是文件
    assert not missing, f"README 里提到的路径不存在：{missing}"


def test_download_links_are_version_free_and_live():
    """下载直链必须用固定文件名，否则每次发版都会 404。"""
    text = _readme()
    assert "## 下载" in text, "README 开头必须有下载区（用户第一件事是拿安装包）"
    latest = re.findall(r"https://github\.com/x2it/Relay/releases/latest/download/([^\s)\"]+)", text)
    assert latest, "下载区没有指向 latest/download 的直链"
    for name in latest:
        assert not re.search(r"\d+\.\d+\.\d+", name), f"直链文件名带版本号，会随发版失效：{name}"
    assert {"Relay-win64.zip", "Relay-android.apk"} <= set(latest), \
        f"两个平台的固定直链都必须给：{latest}"


def test_version_table_is_a_valid_table():
    """版本表列数必须与表头一致，否则 GitHub 渲染成残行。"""
    lines = _readme().splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("## 版本"))
    block = []
    for line in lines[start + 1:]:
        if line.startswith("###") or line.startswith("## "):
            break
        if line.startswith("|"):
            block.append(line)
    assert len(block) >= 3, "版本表行数不对"
    cols = block[0].count("|")
    bad = [l for l in block[1:] if l.count("|") != cols]
    assert not bad, f"版本表有列数不一致的行：{bad}"


def test_repo_description_matches_what_ships():
    """仓库简介必须提到真正分发的端（Android 曾整个漏掉）。"""
    text = _readme()
    intro = "\n".join(text.splitlines()[2:12])
    for surface in ("Windows", "Android", "Web"):
        assert surface.lower() in intro.lower(), f"README 开篇没提到 {surface}"


def test_docs_index_has_no_dead_entries():
    """docs/README.md（若有）里列出的文件都要在。"""
    idx = ROOT / "docs" / "README.md"
    if not idx.is_file():
        return
    text = idx.read_text(encoding="utf-8")
    refs = set(re.findall(r"`([\w./-]+\.md)`", text))
    missing = [r for r in refs if not (ROOT / "docs" / r).exists() and not (ROOT / r).exists()]
    assert not missing, f"文档索引里列了不存在的文件：{missing}"


def test_changelog_starts_at_current_version_and_has_no_duplicates():
    """更新日志：首条必须是当前版本；同一版本号不许出现两次（README 曾犯过）。"""
    import re
    from config import APP_VERSION
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    versions = re.findall(r"^## v(\d+\.\d+\.\d+)", text, re.M)
    assert versions, "CHANGELOG 里没有任何版本条目"
    assert versions[0] == APP_VERSION, f"CHANGELOG 首条是 {versions[0]}，代码是 {APP_VERSION}"
    dup = [v for v in set(versions) if versions.count(v) > 1]
    assert not dup, f"CHANGELOG 里重复的版本：{dup}"


def test_changelog_is_an_index_not_a_novel():
    """已淘汰版本的细节留在 git 历史，正文不该再长回去。"""
    lines = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) <= 200, f"CHANGELOG 已 {len(lines)} 行，请把旧版压回索引表"


def test_documented_api_routes_exist():
    """文档里写的接口必须真的挂着，过期的路径比没有文档更坑人。"""
    import re
    import tempfile
    import os

    os.environ.setdefault("RELAY_DATA_DIR", tempfile.mkdtemp())
    from console.api import build_default_app

    app = build_default_app()
    live = set()
    for _method, path, _fn in app.router._routes:
        live.add(re.sub(r":[A-Za-z_]+", "*", path))

    texts = [(_p.name, _p.read_text(encoding="utf-8"))
             for _p in ([ROOT / "README.md"] + sorted((ROOT / "docs").glob("*.md")))]
    missing = []
    for name, text in texts:
        for m in re.finditer(r"`(/(?:api|sub|pac|go)[A-Za-z0-9_/:\-?=&*.%:]*)`", text):
            path = m.group(1).split("?")[0]
            if "{" in path or path.endswith("*"):
                continue
            if re.fullmatch(r"/api/v[0-9]+", path):   # 「破坏性变更走 /api/v2」这类未来路径
                continue
            norm = re.sub(r":[A-Za-z_]+", "*", path).rstrip("/")
            if norm and norm not in live and norm + "/" not in live:
                missing.append(f"{name}: {path}")
    assert not missing, "文档写了但服务端没有的接口：\n" + "\n".join(sorted(set(missing)))


def _doc_texts():
    return [(p.name, p.read_text(encoding="utf-8"))
            for p in ([ROOT / "README.md"] + sorted((ROOT / "docs").glob("*.md")))]


def test_capability_ids_in_docs_exist():
    """文档里引用的能力 id 必须在注册表里有定义，改名后文档要跟着改。"""
    import re
    defined = set()
    for path in (ROOT / "console" / "plugins").glob("*.py"):
        for m in re.finditer(r'id="(relay\.[a-z0-9_.]+)"', path.read_text(encoding="utf-8")):
            defined.add(m.group(1))
    assert defined, "没有从 console/plugins 里读到任何能力 id"
    missing = []
    for name, text in _doc_texts():
        for m in re.finditer(r"`(relay\.[a-z0-9_.]+)`", text):
            cid = m.group(1)
            if re.fullmatch(r"relay\.[a-z0-9_.]+\.v\d+", cid):
                continue        # 契约版本号（relay.api.v1 等），不是能力 id
            if cid not in defined:
                missing.append(f"{name}: {cid}")
    assert not missing, "文档引用了不存在的能力 id：\n" + "\n".join(sorted(set(missing)))


def test_doc_resources_exist():
    """文档里出现的仓库路径与测试名都必须存在（含 ::test_x 这种精确到用例的写法）。"""
    import re
    missing = []
    for name, text in _doc_texts():
        for m in re.finditer(r"`((?:tests|core|console|ui|android|assets|tools|docs|relayctl)/[\w./-]+\.(?:py|kt|md|json|css|html|js|kts))`", text):
            if not (ROOT / m.group(1)).exists():
                missing.append(f"{name}: {m.group(1)}")
        for m in re.finditer(r"`(tests/[\w/]+\.py)::(\w+)`", text):
            f, fn = ROOT / m.group(1), m.group(2)
            if not f.is_file():
                missing.append(f"{name}: {m.group(1)}")
            elif f"def {fn}(" not in f.read_text(encoding="utf-8"):
                missing.append(f"{name}: {m.group(1)}::{fn}")
    assert not missing, "文档指向了不存在的文件或用例：\n" + "\n".join(sorted(set(missing)))
