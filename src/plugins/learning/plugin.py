from __future__ import annotations

import threading
from collections.abc import Sequence
from typing import Any

import numpy as np

from core.context import require_user_id
from core.permissions import Decision, PermissionSpec
from core.plugin import Plugin, PluginContext

from .embeddings import EmbeddingClient, EmbeddingError, EmbeddingSettings
from .extensions import register as register_extensions
from .store import Assessment, LearningError, LearningStore, Level, Record, VectorSpace


class _VectorSpaceMismatch(EmbeddingError):
    pass


class LearningService:
    def __init__(self, plugin: LearningPlugin) -> None:
        self._plugin = plugin

    def records(self) -> list[Record]:
        return self._plugin.store.records()

    def search(
        self, query: str, *, keywords: Sequence[str] = (), limit: int = 5
    ) -> list[dict[str, Any]]:
        return self._plugin.search_records(query, keywords=keywords, limit=limit)

    def upsert(
        self,
        topic: str,
        level: str | Level,
        evidence: str,
        *,
        record_id: int | None = None,
    ) -> dict[str, Any]:
        assessment = _assessment(topic, level, evidence)
        saved_id, created = self._plugin.store.upsert(assessment, record_id=record_id)
        return {
            "id": saved_id,
            "created": created,
            "topic": assessment.topic,
            "level": assessment.level.value,
            "evidence": assessment.evidence,
        }

    def delete(self, record_id: int) -> None:
        self._plugin.store.remove(record_id)

    def rebuild(self) -> None:
        self._plugin.store.clear_vectors()


class LearningPlugin(Plugin):
    id = "learning"
    permissions = (
        PermissionSpec("learning.record.read", "查看学情记录", Decision.ALLOW),
        PermissionSpec("learning.record.write", "修改学情记录", Decision.ALLOW),
        PermissionSpec("learning.record.delete", "删除学情记录", Decision.ALLOW),
        PermissionSpec("learning.index.rebuild", "重建学情索引", Decision.ALLOW),
    )
    requires = ("settings", "agent")
    optional_requires = ("ask", "notes")
    provides = ("learning",)

    def setup(self, ctx: PluginContext) -> None:
        self.ctx = ctx
        self._stores_lock = threading.RLock()
        self._stores: dict[str, LearningStore] = {}
        self._embedding_settings = EmbeddingSettings(ctx)
        self._encoder = EmbeddingClient()
        self._service = LearningService(self)
        ctx.register_service(self.id, self._service)
        register_extensions(self)

    @property
    def store(self) -> LearningStore:
        uid = require_user_id()
        with self._stores_lock:
            existing = self._stores.get(uid)
            if existing is None:
                db_path = self.ctx.user_dir(uid) / self.id / "assessments.sqlite3"
                existing = LearningStore(db_path)
                self._stores[uid] = existing
            return existing

    def teardown(self) -> None:
        self._encoder.close()
        with self._stores_lock:
            stores = list(self._stores.values())
            self._stores.clear()
        for store in stores:
            store.close()

    def search_records(
        self,
        query: str,
        *,
        keywords: Sequence[str] = (),
        limit: int = 5,
    ) -> list[dict[str, Any]]:
        if type(limit) is not int or limit < 1:
            raise LearningError("搜索结果数量必须是正整数．")
        store = self.store
        generation = store.begin_search()
        if generation is None:
            return []

        def keyword_results():
            records = store.all_records(generation)
            scores = _substring_scores(records, query, keywords)
            indices = (idx for idx, score in enumerate(scores) if score > 0.0)
            order = sorted(indices, key=lambda idx: -scores[idx])[:limit]
            return [_result(records[idx], float(scores[idx])) for idx in order]

        config = self._embedding_settings.optional_snapshot()
        if config is None or not query.strip():
            return keyword_results()

        try:
            query_batch = self._encoder.embed(config, [query])
            query_vector = query_batch.vectors[0]
            space = VectorSpace(
                config.base_url, config.model, query_batch.model, len(query_vector)
            )
            indexed = store.indexed_records(space, generation)
            missing = [record for record, blob in indexed if blob is None]
            if missing:
                batch = self._encoder.embed(
                    config, [record.assessment.topic for record in missing]
                )
                if (
                    batch.model != space.response_model
                    or batch.vectors.shape[1] != space.dimensions
                ):
                    raise _VectorSpaceMismatch(
                        "搜索失败：向量端点返回的模型或维数不一致．"
                    )
                store.save_vectors(
                    space,
                    generation,
                    (
                        (
                            record.id,
                            record.assessment.topic,
                            vector.astype("<f4", copy=False).tobytes(),
                        )
                        for record, vector in zip(missing, batch.vectors, strict=True)
                    ),
                )
                indexed = store.indexed_records(space, generation)
        except _VectorSpaceMismatch:
            raise
        except EmbeddingError:
            if not keywords:
                raise
            return keyword_results()

        matched = [(record, blob) for record, blob in indexed if blob is not None]
        if not matched:
            return []
        matrix = np.empty((len(matched), space.dimensions), dtype=np.float32)
        for index, (_, blob) in enumerate(matched):
            matrix[index] = np.frombuffer(blob, dtype="<f4")
        dense_scores = (matrix @ query_vector).astype(np.float64)
        records = [record for record, _ in matched]
        keyword_scores = _substring_scores(records, query, keywords)
        if np.any(keyword_scores > 0.0):
            ranks = np.arange(len(matched), dtype=np.float64)
            dense_rank = np.empty_like(ranks)
            dense_rank[np.argsort(-dense_scores, kind="stable")] = ranks
            keyword_rank = np.empty_like(ranks)
            keyword_rank[np.argsort(-keyword_scores, kind="stable")] = ranks
            rrf = 1.0 / (60.0 + dense_rank) + np.where(
                keyword_scores > 0.0, 1.2 / (60.0 + keyword_rank), 0.0
            )
            scores = (
                0.5 * dense_scores
                + 0.5 * np.minimum(1.0, keyword_scores / 2.5)
                + 10.0 * rrf
            )
        else:
            scores = dense_scores
        order = np.argsort(-scores, kind="stable")[:limit]
        return [_result(records[idx], float(scores[idx])) for idx in order]


def _assessment(topic: str, level: str | Level, evidence: str) -> Assessment:
    topic = topic.strip() if isinstance(topic, str) else ""
    evidence = evidence.strip() if isinstance(evidence, str) else ""
    if not topic or not evidence:
        raise LearningError("知识点和判断依据不能为空．")
    try:
        parsed_level = Level(level)
    except ValueError:
        raise LearningError("掌握程度无效．") from None
    return Assessment(topic, parsed_level, evidence)


def _result(record: Record, score: float) -> dict[str, Any]:
    return {
        "id": record.id,
        "topic": record.assessment.topic,
        "level": record.assessment.level.value,
        "evidence": record.assessment.evidence,
        "score": score,
    }


def _substring_scores(
    records: Sequence[Record], query: str, keywords: Sequence[str]
) -> np.ndarray:
    needles = dict.fromkeys(
        stripped.casefold() for text in (query, *keywords) if (stripped := text.strip())
    )
    scores = np.zeros(len(records), dtype=np.float64)
    for index, record in enumerate(records):
        topic = record.assessment.topic.strip().casefold()
        evidence = record.assessment.evidence.casefold()
        for needle in needles:
            if needle == topic:
                scores[index] += 3.0
            elif needle in topic:
                scores[index] += 2.0 + 0.5 * (len(needle) / len(topic))
            elif len(topic) >= 2 and topic in needle:
                scores[index] += 1.6
            if needle in evidence:
                scores[index] += 0.8
    return scores


__all__ = ["LearningPlugin", "LearningService"]
