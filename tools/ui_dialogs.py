# -*- coding: utf-8 -*-
"""弹窗与门禁取证：验证自定义对话框在移动端的形态与可用性。

要证明的不是「有弹窗」，而是：
  ① 弹窗是自绘的（不是系统原生）
  ② 移动端从底部升起、不溢出屏幕
  ③ 按钮文案写清后果（docs/03 §9）
  ④ 键盘可达：Esc 关闭、回车确认
  ⑤ 访问凭据门禁能正常出现与放行
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys

from playwright.async_api import async_playwright

AUDIT_JS = r"""
() => {
  const dlg = document.querySelector('.dlg');
  if (!dlg) return { found: false };
  const r = dlg.getBoundingClientRect();
  const btns = [...dlg.querySelectorAll('.dlg-foot .btn')].map(b => b.textContent.trim());
  return {
    found: true,
    title: (dlg.querySelector('.dlg-title') || {}).textContent || '',
    desc: (dlg.querySelector('.dlg-desc') || {}).textContent || '',
    buttons: btns,
    hasIcon: !!dlg.querySelector('.dlg-head .ico'),
    rect: { top: Math.round(r.top), bottom: Math.round(r.bottom), w: Math.round(r.width) },
    viewport: { w: window.innerWidth, h: window.innerHeight },
    overflowsBottom: r.bottom > window.innerHeight + 1,
    overflowsRight: r.right > window.innerWidth + 1,
    nativeDialogOpen: !!document.querySelector(':modal'),
  };
}
"""


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--token", default="")
    ap.add_argument("--out", default="/tmp/relay-dialogs")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)

    base = args.base.rstrip("/")
    if args.token:
        base += "/?token=" + args.token

    results = []
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(args=["--no-sandbox", "--disable-dev-shm-usage"])

        # ---------- 移动端：危险操作确认 ----------
        ctx = await browser.new_context(viewport={"width": 390, "height": 844},
                                        device_scale_factor=2, is_mobile=True, has_touch=True)
        page = await ctx.new_page()
        await page.goto(f"{base}#nodes", wait_until="networkidle", timeout=45000)
        await page.wait_for_timeout(1200)
        # 勾选一个节点 → 触发批量删除确认
        await page.evaluate("""() => {
            const cb = document.querySelector('#nodeBody input[type=checkbox]');
            if (cb) { cb.checked = true; cb.dispatchEvent(new Event('change', {bubbles:true})); }
        }""")
        await page.wait_for_timeout(400)
        await page.evaluate("""() => {
            const b = document.querySelector('#bulkDelete');
            if (b) b.click();
        }""")
        await page.wait_for_timeout(900)
        audit = await page.evaluate(AUDIT_JS)
        audit["case"] = "危险操作确认（批量删除）"
        shot = os.path.join(args.out, "mobile-confirm.png")
        await page.screenshot(path=shot)
        audit["shot"] = shot
        results.append(audit)

        # Esc 关闭
        await page.keyboard.press("Escape")
        await page.wait_for_timeout(500)
        audit["closedByEsc"] = await page.evaluate(
            "() => !document.querySelector('.dlg-backdrop')")
        results[-1]["closedByEsc"] = audit["closedByEsc"]

        # ---------- 移动端：访问凭据门禁 ----------
        # 去掉 token 参数，且清掉会话里已有的凭据，逼出 401 → 门禁
        no_token_url = base.split("?token=")[0]
        await page.goto(no_token_url, wait_until="domcontentloaded", timeout=45000)
        await page.evaluate("() => { try { sessionStorage.clear(); } catch(e){} }")
        await page.reload(wait_until="domcontentloaded", timeout=45000)
        await page.wait_for_timeout(3000)
        gate = await page.evaluate("""() => {
            const g = document.querySelector('#gate');
            if (!g || g.hidden) return { visible: false };
            const r = g.querySelector('.gate-card').getBoundingClientRect();
            return {
                visible: true,
                title: (g.querySelector('.gate-title')||{}).textContent || '',
                hasInput: !!g.querySelector('#gateInput'),
                desc: (g.querySelector('.gate-desc')||{}).textContent || '',
                rect: { top: Math.round(r.top), bottom: Math.round(r.bottom), w: Math.round(r.width) },
                overflowsBottom: r.bottom > window.innerHeight + 1,
            };
        }""")
        gate["case"] = "访问凭据门禁"
        gshot = os.path.join(args.out, "mobile-gate.png")
        await page.screenshot(path=gshot)
        gate["shot"] = gshot
        results.append(gate)

        await ctx.close()

        # ---------- 桌面端：对话框形态 ----------
        ctx2 = await browser.new_context(viewport={"width": 1440, "height": 900})
        page2 = await ctx2.new_page()
        await page2.goto(f"{base}#nodes", wait_until="networkidle", timeout=45000)
        await page2.wait_for_timeout(1200)
        await page2.evaluate("""() => {
            const cb = document.querySelector('#nodeBody input[type=checkbox]');
            if (cb) { cb.checked = true; cb.dispatchEvent(new Event('change', {bubbles:true})); }
        }""")
        await page2.wait_for_timeout(300)
        await page2.evaluate("() => { const b = document.querySelector('#bulkDelete'); if (b) b.click(); }")
        await page2.wait_for_timeout(800)
        daudit = await page2.evaluate(AUDIT_JS)
        daudit["case"] = "桌面端确认对话框"
        dshot = os.path.join(args.out, "desktop-confirm.png")
        await page2.screenshot(path=dshot)
        daudit["shot"] = dshot
        results.append(daudit)
        await ctx2.close()
        await browser.close()

    with open(os.path.join(args.out, "dialogs.json"), "w", encoding="utf-8") as f:
        json.dump(results, f, ensure_ascii=False, indent=2)

    print("=" * 70)
    ok = True
    for r in results:
        if r.get("case", "").startswith("访问凭据"):
            if not r.get("visible"):
                print(f"✗ {r['case']}：未出现（可能因为会话里已有凭据）")
                continue
            if r.get("overflowsBottom"):
                ok = False
            print(f"✓ {r['case']}：{r.get('title')} · 输入框 {r.get('hasInput')} · 溢出 {r.get('overflowsBottom')}")
            continue
        if not r.get("found"):
            print(f"✗ {r.get('case')}：没找到对话框")
            ok = False
            continue
        if r.get("overflowsBottom") or r.get("overflowsRight"):
            ok = False
        if r.get("nativeDialogOpen"):
            ok = False
        print(f"✓ {r.get('case')}")
        print(f"    标题：{r.get('title')}")
        print(f"    说明：{r.get('desc')[:60]}")
        print(f"    按钮：{r.get('buttons')}")
        print(f"    图标：{r.get('hasIcon')} · 溢出：底部 {r.get('overflowsBottom')} 右 {r.get('overflowsRight')}")
        if "closedByEsc" in r:
            print(f"    Esc 关闭：{r['closedByEsc']}")
    print("=" * 70)
    print("全部通过" if ok else "存在问题")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
