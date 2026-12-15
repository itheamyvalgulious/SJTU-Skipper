import json
import math
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager

from core.class_material import read_log
from core.scheduler import FileSpec, StepGroupSpec, StepSpec
from core.scheduler.models import ProcessError
from plugins.input.download import MediaDownloader
from plugins.input.remote_url import (
    REMOTE_VIDEO_FAILURE_MESSAGE,
    friendly_remote_media_error,
)

from .streams import has_material


def overlaps(left, right):
    return left[0] < right[1] and right[0] < left[1]


def build_recording(context, media, meta, stt, vlm, download_lanes):
    groups = []
    downloads = _downloads(context, media, meta, download_lanes, groups)
    recognition = _recognition(
        meta, stt, vlm, downloads, groups, context.service("quota")
    )
    _chunks(context.service("notes"), meta, recognition, groups)
    groups.append(
        _merge(context, recognition, downloads, vlm, "stt" in meta["services"])
    )
    # Release early recognition work before later downloads consume its slots.
    return sorted(
        groups,
        key=lambda group: max(
            (step.meta.get("end", math.inf) for step in group.steps),
            default=math.inf,
        ),
    )


def _downloads(context, media, meta, download_lanes, groups):
    downloads = []
    connections = next(
        pool["limit"]
        for pool in context.scheduler.list_pools()
        if pool["id"] == "download"
    )
    downloader = MediaDownloader(connections=connections)
    download_progress = {}
    progress_lock = threading.Lock()
    last_progress = 0.0
    remote_count = sum(
        part["url"].startswith(("http://", "https://")) for part in meta["parts"]
    )

    def report_download(uid, index, completed, total):
        nonlocal last_progress
        with progress_lock:
            if index in download_progress and completed < download_progress[index][0]:
                return
            download_progress[index] = (completed, total)
            terminal = len(download_progress) == remote_count and all(
                total and completed >= total
                for completed, total in download_progress.values()
            )
            now = time.monotonic()
            if now - last_progress < 0.5 and not terminal:
                return
            last_progress = now
            progress = {
                "completed": sum(value[0] for value in download_progress.values()),
                "unit": "bytes",
            }
            if len(download_progress) == remote_count and all(
                value[1] for value in download_progress.values()
            ):
                progress["total"] = sum(
                    value[1] for value in download_progress.values()
                )
            context.scheduler.report_phase_progress(
                meta["class_id"], "prepare", "download", progress, user_id=uid
            )

    @contextmanager
    def cache_resource(resources, part, uid):
        path = media.cache_path(meta, part["index"], part["url"], user_id=uid)
        handle = downloader.start(
            part["url"],
            path,
            stop_event=resources.cancel_event,
            on_progress=lambda completed, total: report_download(
                uid, part["index"], completed, total
            ),
        )
        remove_cancel = resources.cancel_event.on_cancel(handle.close)
        try:
            yield handle
            handle.set_prefetch(True)
            result = handle.wait()
            if not result.ok:
                message = result.error or "Unknown media download error"
                if part["url"].startswith(("http://", "https://")) and (
                    REMOTE_VIDEO_FAILURE_MESSAGE not in message
                ):
                    message = friendly_remote_media_error("远程视频下载失败", message)
                raise OSError(message)
        finally:
            remove_cancel()
            handle.close()

    def cached_source(ctx, part):
        if not part["url"].startswith(("http://", "https://")):
            return part["url"]
        return ctx.resources.acquire(
            ("prepare.recording", part["index"]),
            lambda: cache_resource(ctx.resources, part, ctx.user_id),
        ).input_url

    for index, (start, end) in enumerate(meta["download_intervals"]):
        step_id = f"download_{index:04d}"
        sources = [
            part
            for part in meta["parts"]
            if overlaps((start, end), (part["start"], part["end"]))
        ]
        estimate = sum(
            (min(end, part["end"]) - max(start, part["start"])) * part["bit_rate"] / 8
            for part in sources
        )
        manifest_name = f"chunks/media_{index:04d}.json"
        media_names = tuple(
            f"chunks/media_{index:04d}_{part_index}_{lane}.mp4"
            for part_index in range(len(sources))
            for lane in range(connections)
        )

        def quota(ctx, estimate=estimate):
            lanes = min(connections, download_lanes(estimate))
            return {"download": lanes}

        def download(
            ctx,
            sources=sources,
            start=start,
            end=end,
            index=index,
            manifest_name=manifest_name,
        ):
            lanes = ctx.quota["download"]
            jobs = []
            for part_index, part in enumerate(sources):
                lo, hi = max(start, part["start"]), min(end, part["end"])
                for lane in range(lanes):
                    a, b = (
                        lo + (hi - lo) * lane / lanes,
                        lo + (hi - lo) * (lane + 1) / lanes,
                    )
                    name = f"chunks/media_{index:04d}_{part_index}_{lane}.mp4"
                    jobs.append((part, a, b, name))

            def fetch(job):
                part, a, b, name = job
                target = ctx.workspace.path(name)
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    ctx.run_process(
                        [
                            "ffmpeg",
                            "-v",
                            "error",
                            "-y",
                            "-copyts",
                            "-start_at_zero",
                            "-ss",
                            str(a - part["start"]),
                            "-i",
                            cached_source(ctx, part),
                            "-to",
                            str(b - part["start"]),
                            "-map",
                            "0:v:0?",
                            "-map",
                            "0:a:0?",
                            "-c",
                            "copy",
                            "-avoid_negative_ts",
                            "disabled",
                            str(target),
                        ]
                    )
                except ProcessError as exc:
                    part_url = part.get("url", "")
                    if isinstance(part_url, str) and part_url.startswith(
                        ("http://", "https://")
                    ):
                        detail = (exc.stderr or "").strip() or str(exc)
                        raise RuntimeError(
                            friendly_remote_media_error(
                                "远程视频读取或下载失败", detail
                            )
                        ) from exc
                    raise
                return {
                    "path": name,
                    "start": a,
                    "end": b,
                    "media_start": a - part["start"],
                }

            with ThreadPoolExecutor(max_workers=lanes) as pool:
                parts = list(pool.map(fetch, jobs))
            ctx.workspace.path(manifest_name).write_text(
                json.dumps({"parts": parts}), encoding="utf-8"
            )

        groups.append(
            StepGroupSpec(
                step_id,
                (
                    StepSpec(
                        step_id,
                        download,
                        writes=(manifest_name, *media_names),
                        quota_fn=quota,
                        meta={"start": start, "end": end},
                    ),
                ),
            )
        )
        downloads.append((step_id, (start, end), manifest_name, media_names))
    return downloads


def _recognition(meta, stt, vlm, downloads, groups, quota):
    def stt_available(ctx):
        return quota is None or quota.check_stt_available(
            user_id=ctx.user_id, is_byok=stt.is_byok(), min_seconds=1
        )

    recognition = []
    for kind, service in (("stt", stt), ("vlm", vlm)):
        if service is None or kind not in meta["services"]:
            continue
        for index, (start, end) in enumerate(meta[f"{kind}_intervals"]):
            step_id = f"{kind}_{index:04d}"
            media_end = (
                min(end, start + meta["vlm_window_seconds"]) if kind == "vlm" else end
            )
            inputs = [
                item for item in downloads if overlaps((start, media_end), item[1])
            ]
            reads = tuple(
                FileSpec(phase="prepare", path=name)
                for item in inputs
                for name in (item[2], *item[3])
            )
            runner = service.run_stt_chunk if kind == "stt" else service.run_vlm_chunk
            dependencies = tuple(item[0] for item in inputs)

            def recognition_quota(ctx, kind=kind):
                if kind == "stt":
                    return {"stt": 1} if stt_available(ctx) else {}
                return {"llm": 1}

            if kind == "stt":
                decode_id = f"audio_{index:04d}"
                output_name = f"audio/{step_id}.pcm"

                def decode(ctx, inputs=inputs, start=start, end=end, name=output_name):
                    from plugins.input.sources import read_audio

                    target = ctx.workspace.path(name)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if not stt_available(ctx):
                        target.write_bytes(b"")
                        ctx.report_progress(end - start, end - start, "seconds")
                        return
                    completed = 0.0
                    ctx.report_progress(0, end - start, "seconds")
                    with target.open("wb") as output:
                        for item in inputs:
                            parts = json.loads(
                                ctx.workspace.path(item[2]).read_text("utf-8")
                            )["parts"]
                            for part in sorted(parts, key=lambda part: part["start"]):
                                lo, hi = (
                                    max(start, part["start"]),
                                    min(end, part["end"]),
                                )
                                if ctx.is_cancelled():
                                    return
                                if hi <= lo:
                                    continue
                                with closing(
                                    read_audio(
                                        str(ctx.workspace.path(part["path"])),
                                        part["media_start"] + lo - part["start"],
                                        hi - lo,
                                        ctx=ctx,
                                    )
                                ) as audio:
                                    for block in audio:
                                        output.write(block)
                                        completed += len(block) / 32000
                                        ctx.report_progress(
                                            completed, end - start, "seconds"
                                        )
            else:
                decode_id = f"video_{index:04d}"
                output_name = f"vlm/{step_id}"

                def decode(
                    ctx,
                    inputs=inputs,
                    start=start,
                    window_end=media_end,
                    prepare=service.prepare_vlm_chunk,
                ):
                    parts = []
                    for item in inputs:
                        for part in json.loads(
                            ctx.workspace.path(item[2]).read_text("utf-8")
                        )["parts"]:
                            parts.append(
                                {
                                    **part,
                                    "path": str(ctx.workspace.path(part["path"])),
                                }
                            )
                    ctx.workspace.path("media.json").write_text(
                        json.dumps({"parts": parts}),
                        encoding="utf-8",
                    )
                    prepare(ctx, start, window_end)

            groups.append(
                StepGroupSpec(
                    decode_id,
                    (
                        StepSpec(
                            decode_id,
                            decode,
                            reads=reads,
                            writes=(output_name,),
                            quota_fn=lambda ctx: {"ffmpeg": 1},
                            meta={"start": start, "end": end},
                        ),
                    ),
                    depends_on=dependencies,
                )
            )

            def recognize(ctx, start=start, end=media_end, runner=runner):
                runner(ctx, start, end)

            writes = (f"{kind}/{step_id}.jsonl",)
            if kind == "stt":
                writes += (f"stt/{step_id}.status.json",)
            groups.append(
                StepGroupSpec(
                    step_id,
                    (
                        StepSpec(
                            step_id,
                            recognize,
                            reads=(FileSpec(phase="prepare", path=output_name),),
                            writes=writes,
                            quota_fn=recognition_quota,
                            meta={"start": start, "end": end},
                        ),
                    ),
                    depends_on=(decode_id,),
                )
            )
            recognition.append((step_id, (start, end), writes))
    return recognition


def _chunks(notes, meta, recognition, groups):
    if notes is not None and meta["chunks_enabled"]:
        for index, interval in enumerate(meta["note_intervals"]):
            inputs = [
                item
                for item in recognition
                if overlaps((interval["context_start"], interval["end"]), item[1])
            ]
            groups.append(
                notes.chunk_group(
                    index,
                    interval["start"],
                    interval["end"],
                    interval["context_start"],
                    tuple(
                        FileSpec(phase="prepare", path=item[2][0]) for item in inputs
                    ),
                    tuple(item[0] for item in inputs),
                )
            )


def _merge(context, recognition, downloads, vlm, stt_enabled):
    def merge(ctx):
        available = {}
        for kind, filename in (
            ("stt", "transcript.jsonl"),
            ("vlm", "visual.jsonl"),
        ):
            records = [
                record
                for item in recognition
                if item[0].startswith(kind + "_")
                for record in read_log(ctx.workspace.path(item[2][0]))
            ]
            records.sort(key=lambda item: float(item.get("start") or 0))
            if kind == "vlm" and vlm is not None:
                records = vlm.merge_records(records)
            available[kind] = has_material(records)
            with ctx.workspace.path(filename).open("w", encoding="utf-8") as handle:
                for item in records:
                    handle.write(json.dumps(item, ensure_ascii=False) + "\n")
        has_transcript = available["stt"]
        has_visual = available["vlm"]
        visual_only = has_visual and not has_transcript
        reason = "" if stt_enabled else "stt_disabled"
        for _, _, outputs in recognition:
            if len(outputs) == 1:
                continue
            path = ctx.workspace.path(outputs[1])
            if path.is_file():
                status = json.loads(path.read_text("utf-8"))
                if status.get("degraded") and status.get("reason"):
                    reason = status["reason"]
                    break
        ctx.workspace.path("stream_status.json").write_text(
            json.dumps(
                {
                    "has_transcript": has_transcript,
                    "has_visual": has_visual,
                    "visual_only": visual_only,
                    "stt_degraded": bool(reason),
                    "reason": reason or ("no_speech" if visual_only else ""),
                }
            ),
            encoding="utf-8",
        )
        context.events.emit(
            "reader.updated", user_id=ctx.user_id, class_id=ctx.class_id
        )

    return StepGroupSpec(
        "merge",
        (
            StepSpec(
                "merge",
                merge,
                reads=tuple(
                    FileSpec(phase="prepare", path=name)
                    for _, _, outputs in recognition
                    for name in outputs
                ),
                writes=("transcript.jsonl", "visual.jsonl", "stream_status.json"),
            ),
        ),
        depends_on=tuple(item[0] for item in recognition)
        or tuple(item[0] for item in downloads),
    )
