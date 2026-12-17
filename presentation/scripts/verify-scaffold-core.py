#!/usr/bin/env python3
"""scaffold-core 冒烟验证：截图 + console 报错检查 + 交互语义断言。

用法（先启动 preview）：
    cd presentation
    bun run build && bun run preview   # 127.0.0.1:5181
    python3 scripts/verify-scaffold-core.py

环境变量：BASE_URL（默认 http://127.0.0.1:5181）
输出：docs/shots/scaffold-core/*.png
"""
from __future__ import annotations

import json
import os
import sys

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:5181")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.normpath(os.path.join(HERE, "..", "docs", "shots", "scaffold-core"))
os.makedirs(OUT, exist_ok=True)

EXPECTED_STEPS = 18


def main() -> int:
    errors: list[str] = []
    checks: dict[str, object] = {}

    with sync_playwright() as p:
        browser = p.chromium.launch(
            args=[
                "--enable-unsafe-swiftshader",
                "--use-gl=angle",
                "--use-angle=swiftshader",
                "--no-sandbox",
            ]
        )
        page = browser.new_page(viewport={"width": 1600, "height": 900})
        page.on(
            "console",
            lambda m: errors.append(f"[console.{m.type}] {m.text}")
            if m.type == "error"
            else None,
        )
        page.on("pageerror", lambda e: errors.append(f"[pageerror] {e}"))

        page.goto(BASE + "/", wait_until="networkidle")
        page.wait_for_timeout(1600)
        page.screenshot(path=os.path.join(OUT, "01-cover.png"))
        checks["hash_cover"] = page.evaluate("location.hash")

        # 第 1 次右方向键 → ui-intro
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(1300)
        checks["hash_after_1"] = page.evaluate("location.hash")

        # 第 2 次右方向键后 60ms 再按一次：应只快进（停在 ui-need）、不跳步
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(60)
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(120)
        checks["hash_after_fastforward"] = page.evaluate("location.hash")
        page.wait_for_timeout(1200)

        # 第 3 次右方向键 → ui-cycle
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(1400)
        checks["hash_after_3"] = page.evaluate("location.hash")
        page.screenshot(path=os.path.join(OUT, "02-after-3-next.png"))

        # ← 后退应直接到完成态（ui-need）
        page.keyboard.press("ArrowLeft")
        page.wait_for_timeout(500)
        checks["hash_after_prev"] = page.evaluate("location.hash")
        page.keyboard.press("ArrowRight")
        page.wait_for_timeout(500)
        checks["hash_back_to_cycle"] = page.evaluate("location.hash")

        # G 跳转菜单
        page.keyboard.press("g")
        page.wait_for_timeout(350)
        checks["menu_visible"] = page.evaluate(
            "() => { const m = document.getElementById('jump-menu'); return !!m && !m.hidden; }"
        )
        checks["menu_items"] = page.evaluate(
            "() => document.querySelectorAll('#jump-menu .jm-item').length"
        )
        page.screenshot(path=os.path.join(OUT, "03-jump-menu.png"))
        page.keyboard.press("Escape")
        page.wait_for_timeout(250)
        checks["menu_closed"] = page.evaluate(
            "() => { const m = document.getElementById('jump-menu'); return !!m && m.hidden; }"
        )

        # 菜单项点击 → 直达 full-notes 完成态
        page.keyboard.press("g")
        page.wait_for_timeout(250)
        page.click('#jump-menu .jm-item[data-step-id="full-notes"]')
        page.wait_for_timeout(900)
        checks["hash_menu_click"] = page.evaluate("location.hash")
        checks["menu_closed_after_click"] = page.evaluate(
            "() => { const m = document.getElementById('jump-menu'); return !!m && m.hidden; }"
        )

        # 真实鼠标点击空白处（虚拟鼠标层 pointer-events:none，不应吞点击）→ 下一步
        page.mouse.click(400, 800)
        page.wait_for_timeout(900)
        checks["hash_mouse_click_next"] = page.evaluate("location.hash")

        # 深链直达
        page.goto(BASE + "/#step=earth", wait_until="networkidle")
        page.wait_for_timeout(1200)
        checks["hash_deeplink"] = page.evaluate("location.hash")
        checks["deeplink_overlay"] = page.evaluate(
            "() => (document.querySelector('#overlay .ph-title')?.textContent ?? '')"
        )
        page.screenshot(path=os.path.join(OUT, "04-deeplink-earth.png"))

        browser.close()

    checks["console_errors"] = errors
    ok = (
        not errors
        and checks.get("hash_after_3") == "#step=ui-cycle"
        and checks.get("hash_after_fastforward") == "#step=ui-need"
        and checks.get("hash_after_prev") == "#step=ui-need"
        and checks.get("menu_visible") is True
        and checks.get("menu_items") == EXPECTED_STEPS
        and checks.get("hash_menu_click") == "#step=full-notes"
        and checks.get("menu_closed_after_click") is True
        and checks.get("hash_mouse_click_next") == "#step=supplement"
        and checks.get("hash_deeplink") == "#step=earth"
    )
    print(json.dumps(checks, ensure_ascii=False, indent=2))
    print("\nRESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
