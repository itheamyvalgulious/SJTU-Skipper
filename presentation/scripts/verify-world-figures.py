#!/usr/bin/env python3
"""world/figures 验证（精简版）：必要截图 + renderer 统计；对高负载机器更宽容。

用法（先启动 vite dev）：
    cd presentation && bun run dev            # 127.0.0.1:5180
    python3 scripts/verify-world-figures.py

环境变量：BASE_URL（默认 http://127.0.0.1:5180）、ONLY（逗号分隔的截图名过滤）
输出：docs/shots/world-figures/*.png + stats.json
"""
from __future__ import annotations

import json
import os
import sys

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE_URL", "http://127.0.0.1:5180")
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.normpath(os.path.join(HERE, "..", "docs", "shots", "world-figures"))
os.makedirs(OUT, exist_ok=True)

# 必交截图在前（任务要求：close-sit / close-type / close-stand / close-walk / teacher /
# crowd / wireframe），其余为补充视角
SHOTS = [
    ("close-sit", "mode=hero&state=sit&view=closeup-seat"),
    ("close-type", "mode=hero&state=sitType&view=closeup-seat"),
    ("close-stand", "mode=hero&state=stand&view=front"),
    ("close-walk", "mode=hero&state=walk&view=seat-side"),
    ("teacher", "mode=hero&state=teacherTalk&view=teacher"),
    ("crowd", "mode=crowd&view=crowd&count=80&aa=0&shadows=0"),
    ("wireframe", "mode=hero&state=sitType&view=closeup-seat&wire=1"),
    ("close-listen", "mode=hero&state=sitListen&view=closeup-seat"),
    ("close-walk-front", "mode=hero&state=walk&view=closeup-stand"),
    ("crowd-front", "mode=crowd&view=crowd-front&count=80&aa=0&shadows=0"),
    ("crowd-hero-lod", "mode=crowd&view=crowd&count=80&lod=hero&aa=0&shadows=0"),
    ("cycle", "mode=cycle&view=cycle&aa=0"),
    # 与 classroom 的真实集成（真实桌椅/座位对齐；hero 座位升级为高模）
    ("classroom-hero", "mode=classroom&view=cl:overShoulder&aa=0"),
    ("classroom-wide", "mode=classroom&view=cl:hallWide&aa=0"),
    ("classroom-teacher", "mode=classroom&view=cl:fromTeacher&aa=0"),
    ("classroom-timelapse", "mode=classroom&view=cl:hallWide&aa=0&timelapse=1"),
]


def main() -> int:
    only = set(os.environ.get("ONLY", "").split(",")) - {""}
    errors: dict[str, list[str]] = {}
    results: list[dict[str, object]] = []
    failures: list[str] = []

    with sync_playwright() as p:
        browser = p.chromium.launch(
            args=[
                "--enable-unsafe-swiftshader",
                "--use-gl=angle",
                "--use-angle=swiftshader",
                "--no-sandbox",
            ]
        )
        for name, query in SHOTS:
            if only and name not in only:
                continue
            errors[name] = []
            ok = False
            for attempt in range(1, 4):
                page = browser.new_page(
                    viewport={"width": 1280, "height": 800}, device_scale_factor=1
                )
                page.on(
                    "console",
                    lambda m, nm=name: errors[nm].append(f"[console.{m.type}] {m.text}")
                    if m.type == "error"
                    else None,
                )
                page.on("pageerror", lambda e, nm=name: errors[nm].append(f"[pageerror] {e}"))
                try:
                    page.goto(f"{BASE}/dev/figures.html?{query}", wait_until="load", timeout=120_000)
                    page.wait_for_function(
                        "() => window.__FIGS && window.__FIGS.ready === true", timeout=300_000
                    )
                    page.wait_for_timeout(1400)  # 场景稳定 / 动画处于循环中段
                    page.screenshot(path=os.path.join(OUT, f"{name}.png"), timeout=240_000)
                    stats = page.evaluate("() => window.__FIGS.stats()")
                    gen = page.evaluate("() => window.__FIGS.generation()")
                    stats["genMs"] = gen.get("totalMs")
                    results.append({"shot": name, **stats})
                    flag = f"  ERRORS: {' | '.join(errors[name])}" if errors[name] else ""
                    print(
                        f"{name:<18} tris={stats['triangles']:>6} calls={stats['calls']:>4} "
                        f"ms/f={stats['msPerFrame']} fps={stats['fps']} figs={stats['figures']} "
                        f"gen={stats['genMs']}ms{flag}",
                        flush=True,
                    )
                    ok = True
                except Exception as exc:  # noqa: BLE001
                    print(f"{name:<18} attempt {attempt} failed: {type(exc).__name__}", flush=True)
                page.close()
                if ok:
                    break
            if not ok:
                failures.append(name)

        browser.close()

    with open(os.path.join(OUT, "stats.json"), "w") as f:
        json.dump({"base": BASE, "results": results, "failures": failures}, f, indent=2, ensure_ascii=False)
    print(f"\nshots -> {OUT}")
    if failures:
        print(f"FAILED shots: {', '.join(failures)}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
