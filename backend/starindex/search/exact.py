"""Exact (brute-force) vector search over the embedding cache in SQLite.

Used for semantic search restricted to a subset of repositories when the vector engine cannot
filter efficiently (embedded Qdrant evaluates payload filters point by point in Python).
Vectors are L2-normalised, so the dot product is the cosine similarity.
"""

from __future__ import annotations

import threading

import numpy as np

from ..db import Database, placeholders
from .vector import VectorHit


def search_repos(db: Database, model_key: str, vector: np.ndarray, repo_ids: list[int], limit: int) -> list[VectorHit]:
    ids: list[int] = []
    blobs: list[bytes] = []
    for start in range(0, len(repo_ids), 900):
        part = repo_ids[start : start + 900]
        for row in db.all(
            f"SELECT r.id, e.vector FROM repos r JOIN embeddings e ON e.content_hash=r.embed_text_hash AND e.model_key=? "
            f"WHERE r.embedded_model_key=? AND r.id IN ({placeholders(len(part))})",
            (model_key, model_key, *part),
        ):
            ids.append(row["id"])
            blobs.append(row["vector"])
    return _top(ids, blobs, vector, limit, lambda i: {"repo_id": i})


def count_chunks(db: Database, model_key: str, repo_ids: list[int], kinds: list[str] | None) -> int:
    total = 0
    kind_sql = f" AND kind IN ({placeholders(len(kinds))})" if kinds else ""
    for start in range(0, len(repo_ids), 900):
        part = repo_ids[start : start + 900]
        total += db.scalar(
            f"SELECT count(*) FROM chunks WHERE embedded_model_key=? AND repo_id IN ({placeholders(len(part))}){kind_sql}",
            (model_key, *part, *(kinds or [])), 0,
        )
    return total


def embedded_chunk_count(db: Database, model_key: str) -> int:
    return db.scalar("SELECT count(*) FROM chunks WHERE embedded_model_key=?", (model_key,), 0)


class _PassageMatrix:
    """Every embedded passage vector of one model, in memory, kept in step with the database.

    Scoring the whole index exactly is the most accurate retrieval there is and, as one matrix
    product, fast: 72,000 passages of 384 dimensions are 110 MB and take a few milliseconds.
    The matrix is updated incrementally -- only passages embedded or removed since the last
    query are read -- so searching stays cheap while indexing is running.
    """

    def __init__(self) -> None:
        self.stamp: tuple | None = None
        self.ids = np.zeros(0, dtype=np.int64)
        self.repo_ids = np.zeros(0, dtype=np.int64)
        self.kinds: list[str] = []
        self.paths: list[str] = []
        self.matrix: np.ndarray | None = None

    def refresh(self, db: Database, model_key: str) -> None:
        stamp = tuple(db.one("SELECT count(*), COALESCE(max(id),0), COALESCE(sum(id),0) FROM chunks WHERE embedded_model_key=?", (model_key,)))
        if stamp == self.stamp:
            return
        current = np.fromiter((r["id"] for r in db.all("SELECT id FROM chunks WHERE embedded_model_key=?", (model_key,))), dtype=np.int64)
        keep = np.isin(self.ids, current, assume_unique=True)
        if not keep.all():
            self.ids, self.repo_ids = self.ids[keep], self.repo_ids[keep]
            self.kinds = [k for k, ok in zip(self.kinds, keep, strict=True) if ok]
            self.paths = [p for p, ok in zip(self.paths, keep, strict=True) if ok]
            self.matrix = self.matrix[keep] if self.matrix is not None else None
        added = np.setdiff1d(current, self.ids, assume_unique=True)
        new_ids: list[int] = []
        new_repo: list[int] = []
        blobs: list[bytes] = []
        for start in range(0, len(added), 900):
            part = [int(i) for i in added[start : start + 900]]
            for row in db.all(
                f"SELECT c.id, c.repo_id, c.kind, c.path, e.vector FROM chunks c JOIN embeddings e ON e.content_hash=c.embed_hash AND e.model_key=? "
                f"WHERE c.embedded_model_key=? AND c.id IN ({placeholders(len(part))})",
                (model_key, model_key, *part),
            ):
                new_ids.append(row["id"])
                new_repo.append(row["repo_id"])
                self.kinds.append(row["kind"])
                self.paths.append(row["path"])
                blobs.append(row["vector"])
        if blobs:
            fresh = np.frombuffer(b"".join(blobs), dtype=np.float32).reshape(len(blobs), -1)
            if self.matrix is not None and self.matrix.shape[1] != fresh.shape[1]:
                raise ValueError("embedding dimension changed without a new model key")
            self.matrix = fresh.copy() if self.matrix is None or not len(self.matrix) else np.concatenate([self.matrix, fresh])
            self.ids = np.concatenate([self.ids, np.asarray(new_ids, dtype=np.int64)])
            self.repo_ids = np.concatenate([self.repo_ids, np.asarray(new_repo, dtype=np.int64)])
        self.stamp = stamp


_matrices: dict[str, _PassageMatrix] = {}
_all_lock = threading.Lock()


def reset_cache() -> None:
    with _all_lock:
        _matrices.clear()


def search_all_chunks(db: Database, model_key: str, vector: np.ndarray, allowed: set[int] | None, kinds: list[str] | None, limit: int) -> list[VectorHit]:
    with _all_lock:
        cache_key = f"{db.path}|{model_key}"
        if set(_matrices) - {cache_key}:
            _matrices.clear()                          # another model (or database): drop the old vectors
        pm = _matrices.setdefault(cache_key, _PassageMatrix())
        pm.refresh(db, model_key)
        if pm.matrix is None or not len(pm.ids):
            return []
        scores = pm.matrix @ np.asarray(vector, dtype=np.float32)
        if allowed is not None:
            scores = np.where(np.isin(pm.repo_ids, np.fromiter(allowed, dtype=np.int64, count=len(allowed))), scores, -np.inf)
        if kinds:
            kind_set = set(kinds)
            scores = np.where(np.fromiter((k in kind_set for k in pm.kinds), dtype=bool, count=len(pm.kinds)), scores, -np.inf)
        k = min(limit, len(scores))
        order = np.argpartition(-scores, k - 1)[:k] if k < len(scores) else np.arange(len(scores))
        order = order[np.argsort(-scores[order], kind="stable")]
        return [
            VectorHit(int(pm.ids[i]), float(scores[i]), {"chunk_id": int(pm.ids[i]), "repo_id": int(pm.repo_ids[i]), "kind": pm.kinds[i], "path": pm.paths[i]})
            for i in order if scores[i] != -np.inf
        ]


def search_chunks(db: Database, model_key: str, vector: np.ndarray, repo_ids: list[int], kinds: list[str] | None, limit: int) -> list[VectorHit]:
    meta: list[tuple[int, int, str, str]] = []
    blobs: list[bytes] = []
    kind_sql = f" AND c.kind IN ({placeholders(len(kinds))})" if kinds else ""
    for start in range(0, len(repo_ids), 900):
        part = repo_ids[start : start + 900]
        for row in db.all(
            f"SELECT c.id, c.repo_id, c.kind, c.path, e.vector FROM chunks c JOIN embeddings e ON e.content_hash=c.embed_hash AND e.model_key=? "
            f"WHERE c.embedded_model_key=? AND c.repo_id IN ({placeholders(len(part))}){kind_sql}",
            (model_key, model_key, *part, *(kinds or [])),
        ):
            meta.append((row["id"], row["repo_id"], row["kind"], row["path"]))
            blobs.append(row["vector"])
    return _top(meta, blobs, vector, limit, lambda m: {"chunk_id": m[0], "repo_id": m[1], "kind": m[2], "path": m[3]})


def _top(keys: list, blobs: list[bytes], vector: np.ndarray, limit: int, payload) -> list[VectorHit]:
    if not blobs:
        return []
    matrix = np.frombuffer(b"".join(blobs), dtype=np.float32).reshape(len(blobs), -1)
    scores = matrix @ np.asarray(vector, dtype=np.float32)
    k = min(limit, len(scores))
    order = np.argpartition(-scores, k - 1)[:k] if k < len(scores) else np.arange(len(scores))
    order = order[np.argsort(-scores[order])]
    return [VectorHit(keys[i] if not isinstance(keys[i], tuple) else keys[i][0], float(scores[i]), payload(keys[i])) for i in order]
