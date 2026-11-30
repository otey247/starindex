"""Tiered indexing: how much of each repository is indexed.

A library of thousands of stars cannot index every repository's full documentation at a
useful speed on a desktop, and most starred repositories are never opened again. So the
level of a repository is chosen by policy unless the user set it by hand:

* repositories the user has shown interest in (favorite, priority, note, tag, member of a
  manual collection, or opened in the app) get the full documentation level;
* the long tail gets the README level: the README and root manifests, a handful of passages,
  one GitHub API request.

Interest is also inferred from use (``repo_signals``): a repository that keeps ranking at the
top of the user's searches, is cited in a generated answer, is read by an agent over MCP, or
had its documentation loaded by a research run is treated like one the user marked.

Showing interest later promotes a repository and re-indexes it at interactive priority.
Levels chosen explicitly (per repository or in a batch) are never changed by the policy.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..context import AppContext

LEVEL_RANK = {"metadata": 0, "readme": 1, "docs": 2, "deep": 3}


SIGNAL_LABELS = {
    "search_hit": "keeps ranking at the top of your searches",
    "cited": "cited in a generated answer",
    "agent_read": "read by an agent over MCP",
    "deepened": "documentation loaded during research",
}


def explicit_interest(db, repo_id: int, *, opened: bool = True) -> str | None:
    """Why the user's own marks put a repository in the documentation tier, or None."""
    row = db.one("SELECT favorite, priority, note, open_count FROM repo_annotations WHERE repo_id=?", (repo_id,))
    if row:
        for flag, label in ((row["favorite"], "favorite"), (row["priority"], "priority set"), (row["note"], "has a note")):
            if flag:
                return label
    if db.one("SELECT 1 FROM repo_tags WHERE repo_id=? LIMIT 1", (repo_id,)):
        return "tagged"
    if db.one("SELECT 1 FROM collection_repos WHERE repo_id=? LIMIT 1", (repo_id,)):
        return "in a collection"
    return "opened in the app" if opened and row and row["open_count"] else None


def implicit_interest(db, settings, repo_id: int) -> str | None:
    """Why use of the library put a repository in the documentation tier, or None."""
    if not settings.implicit_promotion:
        return None
    counts = {r["kind"]: r["n"] for r in db.all("SELECT kind, count(*) AS n FROM repo_signals WHERE repo_id=? GROUP BY kind", (repo_id,))}
    for kind in ("deepened", "cited", "agent_read"):
        if counts.get(kind):
            return SIGNAL_LABELS[kind]
    if counts.get("search_hit", 0) >= settings.promote_search_hits:
        return SIGNAL_LABELS["search_hit"]
    return None


def interest_reason(ctx: AppContext, repo_id: int) -> str | None:
    # Deliberate marks first, then what use of the library showed; merely having opened the page last,
    # because looking at this reason is itself an opening.
    db = ctx.db
    return explicit_interest(db, repo_id, opened=False) or implicit_interest(db, ctx.settings.indexing, repo_id) or explicit_interest(db, repo_id)


def is_prioritized(db, repo_id: int, settings=None) -> bool:
    if explicit_interest(db, repo_id):
        return True
    return bool(settings is not None and implicit_interest(db, settings, repo_id))


def record_signal(ctx: AppContext, repo_ids: list[int], kind: str, key: str = "", *, promote_now: bool = True) -> list[int]:
    """Note a sign of interest and promote the repositories it tips over. Returns the ids queued.

    Never raises: this runs on the search and answer paths, which must not fail because of it.
    """
    ids = list(dict.fromkeys(int(i) for i in repo_ids))
    if not ids:
        return []
    try:
        from ..db import utcnow

        now = utcnow()
        with ctx.db.tx() as c:
            c.executemany(
                "INSERT OR IGNORE INTO repo_signals(repo_id, kind, key, created_at) SELECT id, ?, ?, ? FROM repos WHERE id=?",
                [(kind, key[:200], now, i) for i in ids],
            )
        return promote(ctx, ids) if promote_now and ctx.settings.indexing.tiering_enabled else []
    except Exception:
        import logging

        logging.getLogger(__name__).debug("could not record interest signal", exc_info=True)
        return []


def target_level(ctx: AppContext, repo: Any) -> str:
    """The level a repository should be indexed at right now."""
    if repo["index_level_source"] == "user":
        return repo["index_level"]
    settings = ctx.settings.indexing
    if not settings.tiering_enabled:
        return settings.default_level
    if is_prioritized(ctx.db, repo["id"], settings):
        return settings.default_level
    tail = settings.tail_level
    return tail if LEVEL_RANK[tail] <= LEVEL_RANK[settings.default_level] else settings.default_level


def promote(ctx: AppContext, repo_ids: list[int]) -> list[int]:
    """Re-index repositories whose policy level is now above what is indexed. Returns the ids queued."""
    from .pipeline import enqueue_index

    queued = []
    for repo_id in dict.fromkeys(repo_ids):
        repo = ctx.db.one("SELECT id, index_level, index_level_source, indexed_level, star_state, access_state FROM repos WHERE id=?", (repo_id,))
        if repo is None or repo["index_level_source"] == "user" or repo["access_state"] != "ok":
            continue
        want = target_level(ctx, repo)
        have = repo["indexed_level"]
        if have is None or LEVEL_RANK[want] > LEVEL_RANK[have]:
            ctx.db.execute("UPDATE repos SET index_level=? WHERE id=?", (want, repo_id))      # show the target while queued
            enqueue_index(ctx, repo_id, priority=20)
            queued.append(repo_id)
    return queued


def apply_tiers(ctx: AppContext, job=None, *, downgrade: bool = False) -> dict[str, int]:
    """Bring policy-managed repositories to their tier.

    Upgrades are always queued. With ``downgrade``, repositories indexed above their tier are
    re-indexed at the lower level, which deletes their extra passages; without it they are left alone.
    """
    from .pipeline import enqueue_index

    rows = ctx.db.all(
        "SELECT id, index_level, index_level_source, indexed_level FROM repos WHERE star_state='starred' AND access_state='ok' AND index_level_source='auto'"
    )
    up = down = 0
    for i, repo in enumerate(rows):
        want = target_level(ctx, repo)
        have = repo["indexed_level"]
        if have is None or LEVEL_RANK[want] > LEVEL_RANK[have]:
            enqueue_index(ctx, repo["id"])
            up += 1
        elif downgrade and LEVEL_RANK[want] < LEVEL_RANK[have]:
            enqueue_index(ctx, repo["id"], force=True)
            down += 1
        if job is not None and i % 200 == 0:
            job.progress(i, len(rows), "Applying index tiers")
    return {"examined": len(rows), "upgrades_queued": up, "downgrades_queued": down}
