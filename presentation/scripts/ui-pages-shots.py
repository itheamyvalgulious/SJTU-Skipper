#!/usr/bin/env python3
"""ui-pages 预览截图（Playwright，1920×1080）。

用法：python3 scripts/ui-pages-shots.py [name ...]
不加参数时截全部；输出到 docs/shots/ui-pages/。
"""
import sys
import pathlib
from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:5180/dev/ui.html?worker=ui-pages"
OUT = pathlib.Path(__file__).resolve().parent.parent / "docs" / "shots" / "ui-pages"

SHOTS = [
    ("cover", "cover.png", {"view": "cover", "state": "start"}),
    ("cover-play", "cover-play.png", {"view": "cover", "play": "1"}),
    ("intro-1", "intro-1.png", {"view": "intro", "state": "start"}),
    ("intro-2", "intro-2.png", {"view": "intro", "state": "end"}),
    ("need-1", "need-1.png", {"view": "need", "state": "start"}),
    ("need-2", "need-2.png", {"view": "need", "state": "end"}),
    ("cycle-1", "cycle-1.png", {"view": "cycle", "state": "start"}),
    ("cycle", "cycle.png", {"view": "cycle", "state": "end"}),
    ("teacher-slide", "teacher-slide.png", {"view": "teacher", "state": "end"}),
    ("teacher-canvas", "teacher-canvas.png", {"view": "teacher-canvas", "state": "end"}),
    ("manim-idle", "manim-idle.png", {"view": "manim", "state": "idle"}),
    ("manim-generating", "manim-generating.png", {"view": "manim", "state": "generating"}),
    ("manim-preview", "manim-preview.png", {"view": "manim", "state": "preview"}),
    ("stt-dark", "stt-dark.png", {"view": "stt", "state": "end"}),
    ("stt-light", "stt-light.png", {"view": "stt", "state": "end", "theme": "light"}),
    ("review-top", "review-top.png", {"view": "review", "state": "start"}),
    ("review-mid", "review-mid.png", {"view": "review", "state": "mid"}),
    ("thanks", "thanks.png", {"view": "thanks", "state": "end"}),
]


def main() -> int:
    wanted = set(sys.argv[1:])
    OUT.mkdir(parents=True, exist_ok=True)
    failed = []
    with sync_playwright() as p:
        browser = p.chromium.launch(args=["--force-device-scale-factor=1"])
        page = browser.new_page(viewport={"width": 1920, "height": 1080})
        errors: list[str] = []
        page.on("console", lambda msg: errors.append(f"[console.{msg.type}] {msg.text}") if msg.type == "error" else None)
        page.on("pageerror", lambda err: errors.append(f"[pageerror] {err}"))
        for name, filename, params in SHOTS:
            if wanted and name not in wanted:
                continue
            query = "&".join(f"{k}={v}" for k, v in params.items())
            url = f"{BASE}&{query}"
            errors.clear()
            page.goto(url, wait_until="load")
            try:
                page.wait_for_function("window.__uiReady === true", timeout=15000)
            except Exception as exc:  # noqa: BLE001
                failed.append(f"{name}: not ready ({exc})")
                continue
            page.wait_for_timeout(900)
            page.screenshot(path=str(OUT / filename))
            if errors:
                failed.append(f"{name}: " + " | ".join(errors[:4]))
            print(f"✓ {name} -> {OUT / filename}")
        browser.close()
    if failed:
        print("\n!! 问题：")
        for item in failed:
            print(" -", item)
        return 1
    print("\n全部截图完成，无 console 报错。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
