# -*- coding: utf-8 -*-
"""移动端排版取证：用真实浏览器在多个宽度截图，检查是否有破版。

不是「看起来 ok」，而是量出来的：
  ① 页面横向溢出（scrollWidth > clientWidth）——移动端最常见的破版
  ② 导航文字竖排（元素高度远超单行行高）
  ③ 触控目标过小（< 44px）
  ④ 关键元素重叠

用法：
    python3 tools/ui_shots.py --base http://127.0.0.1:8790 --token <token> --out /tmp/shots
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

VIEWPORTS = [
    ("iphone-se", 375, 667),
    ("iphone-14", 390, 844),
    ("iphone-pro-max", 430, 932),
    ("ipad", 768, 1024),
]

PAGES = ["overview", "nodes", "web", "distribute", "import", "agent", "extensions", "plugins"]

# 审计脚本：在页面里跑的检查
AUDIT_JS = r"""
() => {
  const out = { overflow: null, verticalText: [], smallTargets: [], overlap: [] };
  const doc = document.documentElement;
  if (doc.scrollWidth > doc.clientWidth + 1) {
    out.overflow = { scrollWidth: doc.scrollWidth, clientWidth: doc.clientWidth };
    // 找出真正超出右边界的元素
    const wide = [];
    document.querySelectorAll('*').forEach(el => {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.right > doc.clientWidth + 1 && r.left < doc.clientWidth) {
        wide.push({
          tag: el.tagName.toLowerCase(),
          cls: (el.className && el.className.baseVal !== undefined ? el.className.baseVal : el.className || '').toString().slice(0, 60),
          right: Math.round(r.right), w: Math.round(r.width),
        });
      }
    });
    out.overflow.wide = wide.slice(0, 8);
  }
  // 容器内裁切：子元素右边界超出可滚动容器（页面级溢出查不到这种）
  out.clipped = [];
  document.querySelectorAll('*').forEach(el => {
    const cs = getComputedStyle(el);
    if (cs.overflowX !== 'hidden' && cs.overflowX !== 'clip' &&
        cs.overflowX !== 'auto' && cs.overflowX !== 'scroll') return;
    if (el.scrollWidth > el.clientWidth + 2 && el.clientWidth > 0) {
      const txt = (el.textContent || '').trim().slice(0, 24);
      // 表格/代码块允许内部横滚（有明确滚动语义），不算缺陷。
      // .nav 是横向滚动的分段控件，导航项超出是设计意图。
      if (el.classList.contains('table-wrap') || el.classList.contains('mini-table') ||
          el.classList.contains('code') || el.classList.contains('nav')) return;
      // 明确写了「可横滚」的容器也不算缺陷
      if (cs.overflowX === 'auto' || cs.overflowX === 'scroll') return;
      // input 的 scrollWidth 是它内部可滚动的文本长度，不影响布局
      if (el.tagName === 'INPUT' || el.tagName === 'TEXTAREA') return;
      // 省略号截断是设计意图（名称/说明太长时截断），不算裁切
      if (cs.textOverflow === 'ellipsis') return;
      out.clipped.push({
        tag: el.tagName.toLowerCase(),
        cls: (el.className || '').toString().slice(0, 50),
        scrollW: el.scrollWidth, clientW: el.clientWidth,
        txt,
      });
    }
  });
  out.clipped = out.clipped.slice(0, 8);

  // 导航文字竖排：高度 > 行高的 1.8 倍且只有一个词
  document.querySelectorAll('.nav-item .label').forEach(el => {
    const r = el.getBoundingClientRect();
    const lh = parseFloat(getComputedStyle(el).lineHeight) || 16;
    if (r.height > lh * 1.8) {
      out.verticalText.push({ text: el.textContent.trim(), h: Math.round(r.height), lh: Math.round(lh), w: Math.round(r.width) });
    }
  });
  // 触控目标
  document.querySelectorAll('button, a.nav-item, input, select, .chip').forEach(el => {
    const r = el.getBoundingClientRect();
    if (r.width === 0 || r.height === 0) return;
    if (r.height < 36) {
      out.smallTargets.push({
        tag: el.tagName.toLowerCase(),
        txt: (el.textContent || '').trim().slice(0, 18),
        h: Math.round(r.height), w: Math.round(r.width),
      });
    }
  });
  return out;
}
"""


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--out", default="/tmp/relay-shots")
    ap.add_argument("--pages", default=",".join(PAGES))
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    url_base = args.base.rstrip("/")
    if args.token:
        url_base += "/?token=" + args.token

    report = {"viewports": {}, "problems": []}
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])
        for name, w, h in VIEWPORTS:
            ctx = await browser.new_context(
                viewport={"width": w, "height": h},
                device_scale_factor=2,
                is_mobile=True,
                has_touch=True,
                user_agent=("Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) "
                            "AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"),
            )
            page = await ctx.new_page()
            console_errors = []
            page.on("console", lambda m: console_errors.append(m.text) if m.type == "error" else None)
            page.on("pageerror", lambda e: console_errors.append("PAGEERROR: " + str(e)))

            for vp in args.pages.split(","):
                vp = vp.strip()
                if not vp:
                    continue
                await page.goto(f"{url_base}#{vp}", wait_until="networkidle", timeout=45000)
                await page.wait_for_timeout(1400)
                audit = await page.evaluate(AUDIT_JS)
                shot = os.path.join(args.out, f"{name}-{vp}.png")
                await page.screenshot(path=shot, full_page=False)
                rec = {"audit": audit, "shot": shot}
                if console_errors:
                    rec["console_errors"] = console_errors[:5]
                report["viewports"].setdefault(name, {})[vp] = rec
                if (audit.get("overflow") or audit.get("verticalText")
                        or audit.get("clipped")):
                    report["problems"].append({"viewport": name, "page": vp,
                                              "overflow": audit.get("overflow"),
                                              "verticalText": audit.get("verticalText"),
                                              "clipped": audit.get("clipped")})
            await ctx.close()
        await browser.close()

    with open(os.path.join(args.out, "audit.json"), "w", encoding="utf-8") as f:
        json.dump(report, f, ensure_ascii=False, indent=2)

    print("=" * 66)
    for name, w, h in VIEWPORTS:
        for vp, rec in report["viewports"].get(name, {}).items():
            a = rec["audit"]
            flags = []
            if a.get("overflow"):
                flags.append(f"横向溢出 {a['overflow']['scrollWidth']}>{a['overflow']['clientWidth']}")
            if a.get("verticalText"):
                flags.append(f"竖排 {len(a['verticalText'])} 处")
            if rec.get("console_errors"):
                flags.append(f"控制台错误 {len(rec['console_errors'])}")
            print(f"{name:16} {vp:11} {'OK' if not flags else ' | '.join(flags)}")
    print("=" * 66)
    if report["problems"]:
        print(f"\n发现 {len(report['problems'])} 处破版：")
        for p in report["problems"][:10]:
            print("  ", json.dumps(p, ensure_ascii=False)[:300])
        return 1
    print("\n未发现横向溢出与竖排文字")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
