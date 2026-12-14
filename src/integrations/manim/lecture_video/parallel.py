"""Bounded scene workers with private state and a single shared API ledger."""

from concurrent.futures import ThreadPoolExecutor, as_completed
from contextvars import copy_context
from copy import copy, deepcopy

from .llm import Client
from .progress import report_stage


def render_scenes(pipeline, variant, scenes, workers):
    from .render import generate_scene

    if workers < 1:
        raise ValueError("At least one scene worker is required")

    def execute(scene):
        key = variant + "/" + scene["id"]
        with Client.ledger_lock:
            child = copy(pipeline)
            child.manifest = deepcopy(pipeline.manifest)
            child.manifest["calls"] = pipeline.manifest["calls"]
            child.manifest["scenes"] = {
                key: deepcopy(pipeline.manifest.get("scenes", {}).get(key, {}))
            }

        def save():
            with Client.ledger_lock:
                pipeline.manifest.setdefault("scenes", {})[key] = deepcopy(
                    child.manifest["scenes"][key]
                )
                pipeline.save()

        child.save = save
        child.client = Client(
            child.settings,
            child.run / "cache",
            pipeline.manifest["calls"],
            save,
            **child.client_options,
        )
        try:
            if not generate_scene(
                child, variant, scene["id"], preview=False, reuse_only=True
            ):
                generate_scene(child, variant, scene["id"], preview=True)
                generate_scene(child, variant, scene["id"], preview=False)
        finally:
            save()

    total = len(scenes)
    concurrency = min(workers, total)
    report_stage(f"分镜并行处理（{concurrency} 路），已完成 0/{total} 个镜头")
    with ThreadPoolExecutor(
        max_workers=workers, thread_name_prefix="manim-scene"
    ) as pool:
        # A scene can issue billed requests through the web transport.
        pending = [pool.submit(copy_context().run, execute, scene) for scene in scenes]
        try:
            for completed, future in enumerate(as_completed(pending), 1):
                future.result()
                report_stage(
                    f"分镜并行处理（{concurrency} 路），已完成 {completed}/{total} 个镜头"
                )
        except BaseException:
            for future in pending:
                future.cancel()
            # Running workers finish/checkpoint under the same remaining call budget.
            raise
