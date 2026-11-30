"""How much does two-stage passage retrieval miss?

In embedded mode a large index is not scored whole: the nearest repositories are found
first and only their passages (plus those of repositories the keyword side found) are
scored. A passage in a repository that neither stage reaches is missed. This module
measures that on the installed index, by comparing the staged result with an exhaustive
scan of every passage vector for the same queries.
"""

from __future__ import annotations

import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..context import AppContext

from ..api.schemas import RepoFilters
from . import exact
from .query import parse_query


def sample_queries(ctx: AppContext, limit: int) -> tuple[list[str], str]:
    """The user's own recent searches; failing that, repository descriptions as stand-ins."""
    rows = ctx.db.all("SELECT query FROM search_history GROUP BY query ORDER BY max(id) DESC LIMIT ?", (limit,))
    queries = [r["query"] for r in rows if len(r["query"].strip()) >= 3]
    if len(queries) >= min(10, limit):
        return queries, "search history"
    more = ctx.db.all(
        "SELECT description FROM repos WHERE star_state='starred' AND length(description) BETWEEN 25 AND 160 ORDER BY (id * 2654435761) % 1000003 LIMIT ?",
        (limit - len(queries),),
    )
    return queries + [r["description"] for r in more], "search history and repository descriptions" if queries else "repository descriptions"


def stage_recall(
    ctx: AppContext, queries: list[str], *, k: int = 10, stage_repos: int | None = None, stage_passage_repos: int | None = None,
    lexical_seeds: bool = True,
) -> dict[str, Any]:
    """Overlap of the staged top-k passages with the exhaustive top-k, per query and averaged."""
    search = ctx.search
    emb = ctx.embeddings
    key = emb.model_key
    tuning = ctx.settings.search
    stage_repos = stage_repos or tuning.stage_repos
    stage_passage_repos = min(stage_passage_repos or tuning.stage_passage_repos, stage_repos)
    index = search._vectors()
    repos_name = index.repos_collection(key)
    rows: list[dict[str, Any]] = []
    t_exact = t_staged = 0.0
    for text in queries:
        vec = emb.embed_query(text)
        t0 = time.monotonic()
        whole = [h.id for h in exact.search_all_chunks(ctx.db, key, vec, None, None, k)]
        t_exact += time.monotonic() - t0
        if not whole:
            continue
        t0 = time.monotonic()
        nearest = index.search(repos_name, vec, limit=stage_repos)
        stage = [int(h.payload.get("repo_id", h.id)) for h in nearest[:stage_passage_repos]]
        if lexical_seeds:
            q, filters = parse_query(text, RepoFilters())
            cf = search.compile(filters, q)
            lex_repo, lex_chunk = search._lexical_lists(q, cf, None)
            stage += [h.repo_id for h in lex_repo[:60]] + [h.repo_id for h in lex_chunk[:120]]
        staged = [h.id for h in exact.search_chunks(ctx.db, key, vec, list(dict.fromkeys(stage)), None, k)]
        t_staged += time.monotonic() - t0
        rows.append({"query": text, "overlap": len(set(whole) & set(staged)) / len(whole), "top1": staged[:1] == whole[:1],
                     "top3": len(set(whole[:3]) & set(staged)) / min(3, len(whole))})
    n = len(rows) or 1
    return {
        "queries": len(rows), "k": k, "stage_repos": stage_repos, "stage_passage_repos": stage_passage_repos, "lexical_seeds": lexical_seeds,
        "passages": exact.embedded_chunk_count(ctx.db, key),
        "repositories": ctx.db.scalar("SELECT count(*) FROM repos WHERE embedded_model_key=?", (key,), 0),
        "recall_at_k": round(sum(r["overlap"] for r in rows) / n, 4),
        "top1_kept": round(sum(1 for r in rows if r["top1"]) / n, 4),
        "top3_kept": round(sum(r["top3"] for r in rows) / n, 4),
        "queries_with_a_miss": sum(1 for r in rows if r["overlap"] < 1),
        "exhaustive_ms": round(1000 * t_exact / n, 1), "staged_ms": round(1000 * t_staged / n, 1),
        "worst": sorted(rows, key=lambda r: r["overlap"])[:5],
    }
