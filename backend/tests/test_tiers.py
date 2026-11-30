"""Tiered indexing, passage caps and passage retrieval that does not depend on index size."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from starindex.api.app import create_app
from starindex.api.schemas import AnnotationPatch, SearchRequest
from starindex.indexing import tiers
from starindex.indexing.pipeline import enqueue_index
from starindex.library import annotations as ann
from starindex.testing.harness import make_context

from .conftest import run_jobs
from .fixtures import build_fake


@pytest.fixture
def tiered(tmp_path):
    fake = build_fake()
    ctx = make_context(tmp_path / "data", fake, embedding="hashing", settings={"indexing": {"tiering_enabled": True}})
    ctx.fake = fake
    yield ctx
    ctx.close()


def sync(ctx):
    ctx.jobs.enqueue("sync_full", dedupe_key="sync")
    run_jobs(ctx)
    assert ctx.db.scalar("SELECT count(*) FROM jobs WHERE status='failed'") == 0


def api_calls(fake, full_name: str) -> list[str]:
    return [p for _, p in fake.requests if p.startswith(f"/repos/{full_name}")]


def test_long_tail_is_indexed_at_readme_level_with_one_api_request(tiered):
    sync(tiered)
    db = tiered.db
    levels = {r["v"]: r["n"] for r in db.all("SELECT indexed_level v, count(*) n FROM repos GROUP BY v")}
    assert levels == {"readme": len(tiered.fake.repos)}
    paths = {r["path"] for r in db.all("SELECT path FROM documents WHERE repo_id=101")}
    assert paths == {"README.md", "Cargo.toml"}                       # README and root manifest; no docs folder
    assert api_calls(tiered.fake, "vectordb-co/quiver") == ["/repos/vectordb-co/quiver/commits/main"]     # one API request
    assert db.scalar("SELECT max(chunk_count) FROM repos") <= tiered.settings.indexing.max_chunks_readme
    assert {(r["ecosystem"], r["name"]) for r in db.all("SELECT ecosystem, name FROM repo_dependencies WHERE repo_id=101")} >= {("cargo", "tokio")}
    row = db.one("SELECT indexed_commit_sha, index_level_source FROM repos WHERE id=101")
    assert row["indexed_commit_sha"] == tiered.fake.repos[101].sha and row["index_level_source"] == "auto"
    res = tiered.search.search(SearchRequest(query="payload filtering", mode="hybrid", record=False))
    assert res.results[0].repo.full_name == "vectordb-co/quiver" and res.results[0].matches[0].path == "README.md"


def test_interest_promotes_a_repository_to_full_documentation(tiered):
    sync(tiered)
    with TestClient(create_app(tiered, start_worker=False)) as client:
        assert client.post("/api/repos/101/opened").status_code == 200           # opening it is interest
        client.patch("/api/repos/104/annotation", json={"favorite": True})
    assert tiered.db.scalar("SELECT count(*) FROM jobs WHERE type='index_repo' AND status='queued' AND priority=20") == 2
    run_jobs(tiered)
    assert tiered.db.one("SELECT indexed_level FROM repos WHERE id=101")["indexed_level"] == "docs"
    assert tiered.db.one("SELECT 1 FROM documents WHERE repo_id=101 AND path='docs/quickstart.md'")
    assert tiered.db.one("SELECT indexed_level FROM repos WHERE id=104")["indexed_level"] == "docs"
    assert tiered.db.one("SELECT indexed_level FROM repos WHERE id=102")["indexed_level"] == "readme"       # untouched
    assert tiers.promote(tiered, [101]) == []                                  # already there: nothing queued


def test_explicit_level_is_pinned_and_policy_never_overrides_it(tiered):
    sync(tiered)
    enqueue_index(tiered, 102, "metadata")
    run_jobs(tiered)
    ann.patch_annotation(tiered.db, 102, AnnotationPatch(favorite=True))
    assert tiers.promote(tiered, [102]) == []
    row = tiered.db.one("SELECT indexed_level, index_level_source FROM repos WHERE id=102")
    assert (row["indexed_level"], row["index_level_source"]) == ("metadata", "user")


def test_apply_tiers_upgrades_and_downgrades_only_on_request(tmp_path):
    fake = build_fake()
    ctx = make_context(tmp_path / "data", fake, embedding="hashing")           # tiering off: everything at docs
    sync(ctx)
    assert ctx.db.scalar("SELECT count(*) FROM repos WHERE indexed_level='docs'") == len(fake.repos)
    ctx.settings_store.patch({"indexing": {"tiering_enabled": True}})
    ann.patch_annotation(ctx.db, 101, AnnotationPatch(note="keep the full docs"))
    assert tiers.apply_tiers(ctx)["downgrades_queued"] == 0                    # never deletes passages unasked
    ctx.jobs.enqueue("apply_index_tiers", {"downgrade": True})
    run_jobs(ctx)
    assert ctx.db.one("SELECT indexed_level FROM repos WHERE id=101")["indexed_level"] == "docs"
    assert ctx.db.scalar("SELECT count(*) FROM repos WHERE indexed_level='readme'") == len(fake.repos) - 1
    assert ctx.db.scalar("SELECT count(*) FROM documents WHERE path LIKE 'docs/%' AND repo_id<>101") == 0
    assert ctx.db.scalar("SELECT count(*) FROM chunks WHERE embedded_model_key IS NULL") == 0
    ctx.close()


def test_passage_cap_keeps_the_most_important_files(tmp_path):
    fake = build_fake()
    fake.repos[101].files["docs/long.md"] = ("# Long\n\n" + "\n\n".join(f"## Section {i}\n\n" + "Text about section. " * 40 for i in range(30))).encode()
    ctx = make_context(tmp_path / "data", fake, embedding="hashing", settings={"indexing": {"max_chunks_docs": 6}})
    sync(ctx)
    row = ctx.db.one("SELECT chunk_count, chunks_truncated FROM repos WHERE id=101")
    assert row["chunk_count"] <= 6 and row["chunks_truncated"] == 1
    assert ctx.db.scalar("SELECT count(*) FROM chunks WHERE repo_id=101 AND path='README.md'") >= 1        # README comes first
    assert ctx.db.one("SELECT chunks_truncated FROM repos WHERE id=103")["chunks_truncated"] == 0
    from starindex.api.routes.jobs import index_progress

    assert index_progress(ctx).capped_repos >= 1
    ctx.close()


def test_two_stage_passage_retrieval_matches_whole_index_search(synced, monkeypatch):
    from starindex.search import service

    def top(scope, **kw):
        res = synced.search.search(SearchRequest(query="create a collection with the vector size", mode="semantic", scope=scope, record=False, **kw))
        return [(r.repo.full_name, r.matches[0].path if r.matches else None) for r in res.results[:3]]

    whole_repos, whole_docs = top("repos"), top("docs")
    monkeypatch.setattr(service, "SMALL_INDEX_CHUNKS", 0)                     # force the large-library path
    assert top("repos")[0] == whole_repos[0] and top("docs")[0] == whole_docs[0]
    from starindex.api.schemas import RepoFilters

    filtered = synced.search.search(SearchRequest(query="vector similarity", mode="hybrid", filters=RepoFilters(languages=["Python"]), record=False))
    assert filtered.results and all(r.repo.language == "Python" for r in filtered.results)
    # Embedded mode keeps passage vectors in SQLite only: the vector engine holds repositories.
    names = synced.vectors.collections()
    assert any(n.startswith("repos__") for n in names) and not any(n.startswith("chunks__") for n in names)
    assert synced.db.scalar("SELECT count(*) FROM chunks WHERE embed_hash IS NULL") == 0


def test_embedding_progress_reports_rate_and_eta(synced):
    from starindex.api.routes.jobs import index_progress

    synced.settings_store.set_value("embedding.rate", {"passages_per_s": 50.0, "device": "cuda", "updated_at": "now"})
    with synced.db.tx() as c:
        c.execute("UPDATE chunks SET embedded_model_key=NULL WHERE id IN (SELECT id FROM chunks LIMIT 10)")
    p = index_progress(synced)
    assert p.chunks_pending_embedding == 10 and p.embed_device == "cuda" and p.embed_rate_per_s == 50.0 and p.embed_eta_seconds == 0
