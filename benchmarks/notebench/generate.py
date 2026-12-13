"""Run the application note phase in a dedicated benchmark data directory."""

import argparse
import json
from collections import Counter
from pathlib import Path
from threading import Event

from app import build_default_runtime
from config import AppConfig
from core.agent_types import AgentEventType
from core.context import user_context
from core.runtime import Runtime


def generate(runtime: Runtime, class_id: str) -> dict:
    notes = runtime.services.require("notes")
    settings = runtime.services.require("settings")
    output = runtime.config.classes_dir / class_id / "phases" / "note"
    if output.exists():
        raise FileExistsError(output)
    done = Event()
    tools = Counter()
    turns = 0

    def on_state(event):
        if notes.status(class_id)["generation_state"] == "finished":
            done.set()

    def on_tool(event):
        tools[event.get("name")] += 1

    def on_finish(event):
        nonlocal turns
        turns = event.get("step")

    subscriptions = [
        runtime.bus.on("scheduler.updated", on_state),
        runtime.bus.on(AgentEventType.TOOL_RESULT, on_tool),
        runtime.bus.on(AgentEventType.RUN_FINISHED, on_finish),
    ]
    try:
        notes.generate(class_id)
        done.wait()
        runtime.bus.flush()
    finally:
        for subscription in subscriptions:
            subscription.cancel()
    if turns < 2 or not tools:
        raise RuntimeError(
            "The writer must complete a tool call and continue to another turn."
        )
    for filename in (
        "lecture_source.md",
        "note_knowledge.md",
        "note_gossip.md",
        "note_notice.md",
    ):
        if not (output / filename).is_file():
            raise FileNotFoundError(output / filename)
    return {
        "output": str(output),
        "turns": turns,
        "tools": dict(tools),
        "generation_mode": settings.get("notes.generation_mode"),
        "supplement_level": settings.get("notes.supplement_level"),
    }


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate notes from a prepared class in an isolated benchmark account."
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        required=True,
        help="Use a dedicated application data directory with one prepared class and no other jobs.",
    )
    parser.add_argument("--user-id", required=True)
    parser.add_argument("--class-id", required=True)
    args = parser.parse_args()
    if args.data_dir.resolve() == AppConfig().data_dir.resolve():
        parser.error("Use a separate benchmark directory.")
    config = AppConfig(data_dir=args.data_dir)
    if not config.central_db_path.is_file():
        parser.error("Configure the benchmark account before generation.")
    runtime = build_default_runtime(config)
    runtime.start()
    try:
        with user_context(args.user_id):
            print(json.dumps(generate(runtime, args.class_id), ensure_ascii=False))
    finally:
        runtime.stop()


if __name__ == "__main__":
    main()
