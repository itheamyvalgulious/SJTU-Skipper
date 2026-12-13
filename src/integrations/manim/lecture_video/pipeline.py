import json
import re
import time
from dataclasses import asdict, replace
from pathlib import Path

from . import contracts
from .ingest import inspect, numbered
from .llm import Client, IncompleteResponse
from .policy import QUALITY_REVISIONS
from .progress import report
from .storage import digest, read, write


class Pipeline:
    def variants(self):
        return tuple(self.manifest.get("planning_variants", ("concise", "detailed")))

    def repair_requirements(self):
        return read(self.project / "prompts" / "content-repair.md")

    @staticmethod
    def coverage_summary(parsed):
        # Storyboard prose already appears in storyboard_md; do not send it twice.
        return {
            v: {k: value for k, value in p.items() if k != "scenes"}
            for v, p in parsed.items()
        }

    def approval_context(self):
        return digest(
            {
                "source_id": self.context["source_id"],
                "settings": self.settings.generation_config(),
                "prompts": [
                    self.prompt(s, visual)
                    for s, visual in [
                        ("course-understanding", False),
                        ("concise-director", True),
                        ("detailed-director", True),
                        ("content-review", False),
                    ]
                ],
            }
        )

    def approved_current(self):
        if (
            self.manifest.get("content_policy") == "review"
            and self.manifest.get("content_verdict") == "NOT_RUN"
        ):
            return False
        if (
            self.manifest.get("status")
            not in ("planned", "planned_with_warnings", "mock_validated")
            or self.manifest.get("approval_context") != self.approval_context()
        ):
            return False
        expected = dict(self.manifest.get("approved_hashes", {}))
        return (
            set(expected) == set(self.variants())
            and digest((self.run / "outline.md").read_bytes())
            == self.manifest.get("approved_outline")
            and all(
                digest((self.run / v / "storyboard.md").read_bytes()) == h
                for v, h in expected.items()
            )
        )

    def publish_plan(self, outline, boards, parsed, review, verdict, review_file):
        write(self.run / "outline.md", outline)
        for variant, board in boards.items():
            write(self.run / variant / "storyboard.md", board)
            write(self.run / variant / "review.md", review)
        self.manifest.update(
            approved_outline=digest(outline.encode()),
            approved_hashes={v: digest(t.encode()) for v, t in boards.items()},
            coverage=self.coverage_summary(parsed),
            approval_context=self.approval_context(),
            content_verdict=verdict,
            quality_policy="bounded_delivery_v1",
            status="mock_validated"
            if self.settings.mock
            else ("planned" if verdict == "PASS" else "planned_with_warnings"),
        )
        self.manifest.pop("error", None)
        if verdict == "PASS":
            self.manifest.pop("content_warning", None)
        else:
            self.manifest["content_warning"] = {
                "scope": "content",
                "verdict": verdict,
                "review": str((self.run / review_file).resolve()),
                "details": review,
                "reason": "Quality revision limit reached; delivered for review, not a quality PASS",
            }

    def review_candidates(self, previous_reviews=None, allow_warnings=False):
        """One independent audit of an externally edited candidate; no revision loop."""
        outline = read(self.run / "outline.candidate.md")
        course = contracts.outline(outline, self.lines)
        boards = {v: read(self.run / v / "candidate.md") for v in self.variants()}
        parsed = {
            v: contracts.storyboard(t, self.lines, course, v) for v, t in boards.items()
        }
        fingerprint = digest({"outline": outline, "boards": boards})
        self.manifest.pop("candidate_review", None)
        self.manifest.update(status="candidate_reviewing", candidate_hash=fingerprint)
        self.save()
        try:
            data = dict(
                self.context,
                outline_md=outline,
                storyboard_md=boards,
                contract_errors=[],
                coverage=self.coverage_summary(parsed),
            )
            if previous_reviews:
                data["previous_reviews"] = previous_reviews
            review, verdict = self.artifact(
                f"reviews/candidate-{fingerprint[:16]}.md",
                "content-review",
                data,
                contracts.review,
            )
            self.manifest["candidate_review"] = {
                "verdict": verdict,
                "file": f"reviews/candidate-{fingerprint[:16]}.md",
            }
            if verdict != "PASS" and not allow_warnings:
                self.manifest["status"] = "candidate_rejected"
                raise RuntimeError(
                    f"Candidate review {verdict}; see {self.manifest['candidate_review']['file']}. No automatic revision performed."
                )
            # Preserve the former canonical artifacts before publishing the reviewed snapshot.
            for relative in [
                "outline.md",
                "concise/storyboard.md",
                "detailed/storyboard.md",
            ]:
                prior = self.run / relative
                if prior.exists():
                    write(
                        self.run
                        / "history"
                        / digest(prior.read_bytes())[:16]
                        / relative,
                        prior.read_bytes(),
                    )
            self.publish_plan(
                outline,
                boards,
                parsed,
                review,
                verdict,
                f"reviews/candidate-{fingerprint[:16]}.md",
            )
        except Exception as exc:
            if self.manifest["status"] == "candidate_reviewing":
                self.manifest["status"] = "failed"
            self.manifest["error"] = str(exc)
            raise
        finally:
            self.save()

    def __init__(self, run, settings, project, *, transport=None):
        self.run, self.settings, self.project = Path(run), settings, Path(project)
        self.manifest = json.loads(read(self.run / "manifest.json"))
        self.client_options = {"transport": transport} if transport is not None else {}
        self.manifest["settings"] = asdict(settings)
        self.manifest["mode"] = "mock" if settings.mock else "live"
        self.save()
        try:
            self.client = Client(
                settings,
                self.run / "cache",
                self.manifest["calls"],
                self.save,
                **self.client_options,
            )
        except RuntimeError as exc:
            self.manifest.update(status="environment_blocked", error=str(exc))
            self.save()
            raise
        self.source = read(self.run / "source.md").lstrip("\ufeff")
        if (
            digest((self.run / "source.md").read_bytes())
            != self.manifest["source"]["source_id"]
        ):
            raise RuntimeError(
                "Source hash changed; original source must remain immutable"
            )
        self.lines = len(self.source.splitlines())
        self.context = {
            "source_text_numbered": numbered(self.source),
            "source_id": self.manifest["source"]["source_id"],
            "lecture_title": self.manifest["source"]["title"],
        }

    @classmethod
    def create(cls, source, out, settings, project, **client_options):
        info = inspect(source)
        # One run per source/config mode; stage hashes invalidate changed prompts and dependencies.
        run = Path(out) / info["source_id"][:16] / ("mock" if settings.mock else "live")
        if not (run / "manifest.json").exists():
            write(run / "source.md", Path(source).read_bytes())
            write(
                run / "source.numbered.md",
                numbered(Path(source).read_text(encoding="utf-8-sig")),
            )
            write(
                run / "manifest.json",
                {
                    "version": 1,
                    "source": info,
                    "explicit_input": True,
                    "calls": [],
                    "stages": {},
                    "status": "created",
                    "human_review": "not_run",
                    "visual_review": "not_run",
                    "videos": "not_generated",
                },
            )
        return cls(run, settings, project, **client_options)

    def save(self):
        write(self.run / "manifest.json", self.manifest)

    def prompt(self, skill, visual=False):
        names = ["common", skill] + (["visual-style"] if visual else [])
        parts = [
            re.sub(
                r"\A---\r?\n.*?\r?\n---\r?\n",
                "",
                read(self.project / "skills" / name / "SKILL.md"),
                count=1,
                flags=re.DOTALL,
            )
            for name in names
        ]
        parts.append(read(self.project / "contracts.md"))
        return "\n\n".join(parts)

    def artifact(self, name, skill, data, validate, visual=False):
        system = self.prompt(skill, visual)

        def artifact_key(settings):
            return digest(
                {
                    "version": 1,
                    "skill": skill,
                    "system": system,
                    "data": data,
                    "settings": settings.generation_config(),
                }
            )

        base_key = artifact_key(self.settings)
        limits = self.manifest.setdefault("artifact_token_limits", {})
        prior = self.manifest["stages"].get(name, {})
        if (
            self.settings.auto_recover
            and self.settings.max_tokens < 131072
            and prior.get("key") == base_key
            and prior.get("status") == "failed"
            and prior.get("failure_reason") == "length"
        ):
            limits[base_key] = 131072
        settings = replace(
            self.settings, max_tokens=limits.get(base_key, self.settings.max_tokens)
        )
        if settings.max_tokens != self.settings.max_tokens:
            settings = replace(settings, timeout=max(settings.timeout, 1800))
        key = artifact_key(settings)
        path = self.run / name
        if (
            prior.get("key") == key
            and path.exists()
            and digest(path.read_bytes()) == prior.get("hash")
        ):
            text = read(path)
            return text, validate(text)
        # Never leave an old successful stage eligible after a failed replacement.
        self.manifest["stages"][name] = {"key": key, "status": "running"}
        self.save()

        def request():
            client = (
                self.client
                if settings == self.settings
                else Client(
                    settings,
                    self.run / "cache",
                    self.manifest["calls"],
                    self.save,
                    **self.client_options,
                )
            )
            return client.call(skill, system, data)

        try:
            text = request()
        except IncompleteResponse as exc:
            self.manifest["stages"][name]["failure_reason"] = exc.reason
            if not (
                self.settings.auto_recover
                and exc.reason == "length"
                and settings.max_tokens < 131072
            ):
                raise
            limits[base_key] = 131072
            settings = replace(
                settings, max_tokens=131072, timeout=max(settings.timeout, 1800)
            )
            key = artifact_key(settings)
            self.manifest["stages"][name].update(key=key, status="running")
            self.save()
            report(f"{skill}: automatic token recovery to 131072 for {name} only")
            text = request()
        for attempt in range(3):
            write(self.run / "attempts" / f"{name}.{key[:12]}.{attempt}.md", text)
            try:
                parsed = validate(text)
                break
            except contracts.ContractError as exc:
                if attempt == 2:
                    raise
                text = self.client.call(
                    "format-repair",
                    self.prompt("format-repair"),
                    {
                        "artifact_type": skill,
                        "original_md": text,
                        "contract_errors": str(exc),
                        "contract_excerpt": read(self.project / "contracts.md"),
                    },
                )
                if text.startswith("BLOCKED:"):
                    raise RuntimeError(text)
        write(path, text)
        self.manifest["stages"][name] = {
            "key": key,
            "hash": digest(text.encode()),
            "status": "complete",
        }
        self.save()
        return text, parsed

    def repair_content(self, feedback=None):
        """Route rendered evidence back to the directors, then independently audit."""
        if self.manifest.get("content_policy") == "first-draft":
            self.manifest["content_warning"] = {
                "scope": "content",
                "verdict": "REVISE",
                "details": feedback or "Review deferred",
                "reason": "First draft retained by policy",
            }
            self.save()
            return
        used = self.manifest.get("content_revisions_used", 0)
        state = self.manifest.get("content_repair", {})
        if state.get("status") == "pending":
            if state["context"] != self.approval_context():
                raise RuntimeError(
                    "Pending content repair configuration changed; original checkpoint preserved"
                )
            inputs = json.loads(read(self.run / state["input"]))
            used = state["round"]
        else:
            if used >= QUALITY_REVISIONS:
                if feedback is None:
                    raise RuntimeError("No pending content repair")
                self.manifest["content_warning"] = {
                    "scope": "content",
                    "verdict": "REVISE",
                    "details": feedback,
                    "reason": "Content repair limit reached; continuing with warnings",
                }
                if not self.settings.mock:
                    self.manifest["status"] = "planned_with_warnings"
                self.save()
                return
            if feedback is None:
                raise RuntimeError("No pending content repair")
            used += 1
            inputs = {
                "reviews": [feedback],
                "outline": read(self.run / "outline.md"),
                "boards": {
                    v: read(self.run / v / "storyboard.md") for v in self.variants()
                },
            }
        while used <= QUALITY_REVISIONS:
            folder = f"content-repairs/{used}"
            write(self.run / folder / "input.json", inputs)
            state = {
                "status": "pending",
                "round": used,
                "input": folder + "/input.json",
                "context": self.approval_context(),
            }
            self.manifest.update(content_repair=state, content_revisions_used=used)
            self.save()
            feedback = "\n\n".join(inputs["reviews"])
            write(self.run / folder / "feedback.md", feedback)
            outline, course = self.artifact(
                folder + "/outline.md",
                "course-understanding",
                dict(
                    self.context,
                    outline_md=inputs["outline"],
                    review_md=feedback,
                    repair_requirements=self.repair_requirements(),
                ),
                lambda t: contracts.outline(t, self.lines),
            )
            write(self.run / "outline.candidate.md", outline)
            boards = {}
            for variant in self.variants():
                candidate = self.run / variant / "candidate.md"
                board, _ = self.artifact(
                    folder + "/" + variant + ".md",
                    variant + "-director",
                    dict(
                        self.context,
                        outline_md=outline,
                        storyboard_md=inputs["boards"][variant],
                        review_md=feedback,
                        repair_requirements=self.repair_requirements(),
                        variant=variant,
                        target_seconds=240 if variant == "concise" else 600,
                    ),
                    lambda t, v=variant, course=course: contracts.storyboard(
                        t, self.lines, course, v
                    ),
                    True,
                )
                write(candidate, board)
                boards[variant] = board
            try:
                self.review_candidates(
                    inputs["reviews"], allow_warnings=used >= QUALITY_REVISIONS
                )
                state["status"] = (
                    "complete_with_warnings"
                    if self.manifest.get("content_warning")
                    else "complete"
                )
                self.save()
                return
            except RuntimeError:
                verdict = self.manifest.get("candidate_review", {}).get("verdict")
                if verdict not in ("REVISE", "BLOCKED"):
                    raise
                inputs = {
                    "reviews": inputs["reviews"]
                    + [read(self.run / self.manifest["candidate_review"]["file"])],
                    "outline": outline,
                    "boards": boards,
                }
                used += 1

    def plan(self, until="review"):
        if self.manifest.get("content_repair", {}).get("status") == "pending":
            if not self.settings.auto_recover:
                raise RuntimeError("Pending content repair requires --auto-recover")
            self.repair_content()
            return
        if until == "review" and self.approved_current():
            return
        if self.manifest.get("candidate_review") and self.manifest.get("status") in (
            "candidate_rejected",
            "failed",
        ):
            raise RuntimeError(
                "Edited candidate exists; use review to audit it, rather than regenerating the old plan."
            )
        start = time.monotonic()
        self.manifest["status"] = "planning"
        self.manifest.pop("error", None)
        try:
            outline, course = self.artifact(
                "outline.md",
                "course-understanding",
                self.context,
                lambda text: contracts.outline(text, self.lines),
            )
            if until == "outline":
                self.manifest["status"] = "outline_ready"
                return
            boards, parsed = {}, {}
            base = dict(self.context, outline_md=outline)
            for variant in self.variants():
                data = dict(
                    base,
                    variant=variant,
                    target_seconds=240 if variant == "concise" else 600,
                )
                boards[variant], parsed[variant] = self.artifact(
                    f"{variant}/storyboard.md",
                    variant + "-director",
                    data,
                    lambda text, v=variant: contracts.storyboard(
                        text, self.lines, course, v
                    ),
                    True,
                )
            if until == "storyboard":
                self.manifest["status"] = "storyboards_unreviewed"
                return
            if self.manifest.get("content_policy") == "first-draft":
                review = "# Review\nVerdict: NOT_RUN\n\n## Findings\nIndependent mathematical review skipped by policy; first draft retained.\n"
                write(self.run / "reviews/first-draft.md", review)
                self.publish_plan(
                    outline, boards, parsed, review, "NOT_RUN", "reviews/first-draft.md"
                )
                self.manifest["content_warning"]["reason"] = (
                    "First-draft policy; not a mathematical PASS"
                )
                return
            review_history = []
            for revision in range(QUALITY_REVISIONS + 1):
                review_data = dict(
                    base,
                    storyboard_md=boards,
                    contract_errors=[],
                    coverage=self.coverage_summary(parsed),
                )
                if review_history:
                    review_data.update(
                        previous_reviews=review_history,
                        review_scope="核对历史问题是否落实并完整检查当前版本；不能只确认上轮问题，也不能重复误报已修复项。",
                    )
                review, verdict = self.artifact(
                    f"reviews/review-{revision}.md",
                    "content-review",
                    review_data,
                    contracts.review,
                )
                for variant in boards:
                    write(self.run / variant / "review.md", review)
                if verdict == "PASS" or revision == QUALITY_REVISIONS:
                    self.publish_plan(
                        outline,
                        boards,
                        parsed,
                        review,
                        verdict,
                        f"reviews/review-{revision}.md",
                    )
                    return
                review_history.append(review)
                feedback = "\n\n".join(
                    f"审核 {i}:\n{r}" for i, r in enumerate(review_history)
                )
                self.manifest["content_revisions_used"] = max(
                    self.manifest.get("content_revisions_used", 0), revision + 1
                )
                self.save()
                outline, course = self.artifact(
                    f"outline-revisions/{revision + 1}.md",
                    "course-understanding",
                    dict(
                        self.context,
                        outline_md=outline,
                        review_md=feedback,
                        repair_requirements=self.repair_requirements(),
                    ),
                    lambda t: contracts.outline(t, self.lines),
                )
                base = dict(self.context, outline_md=outline)
                for variant, board in boards.items():
                    boards[variant], parsed[variant] = self.artifact(
                        f"{variant}/revisions/{revision + 1}.md",
                        variant + "-director",
                        dict(
                            base,
                            variant=variant,
                            target_seconds=240 if variant == "concise" else 600,
                            storyboard_md=board,
                            review_md=feedback,
                            repair_requirements=self.repair_requirements(),
                        ),
                        lambda text, v=variant, course=course: contracts.storyboard(
                            text, self.lines, course, v
                        ),
                        True,
                    )
        except Exception as exc:
            for state in self.manifest["stages"].values():
                if state.get("status") == "running":
                    state.update(status="failed", error=str(exc))
            if self.manifest["status"] == "planning":
                self.manifest["status"] = "failed"
            self.manifest["error"] = str(exc)
            raise
        finally:
            self.manifest["last_elapsed_seconds"] = round(time.monotonic() - start, 3)
            self.save()
