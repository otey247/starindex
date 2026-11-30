"""Implicit promotion, loading documentation during research, the claim-support check and corrected regeneration."""

from __future__ import annotations

import numpy as np
import pytest

from starindex.agent import research as research_flow
from starindex.agent import support
from starindex.agent.ask import run_ask
from starindex.agent.evidence import EvidenceSet
from starindex.agent.revise import can_revise, run_revision
from starindex.agent.tools import ToolState, execute
from starindex.api.schemas import AskRequest, Evidence, ResearchLimitsOverride, ResearchRequest, SearchRequest
from starindex.indexing import tiers
from starindex.library import reports as report_store
from starindex.mcp_server import execute_tool, tool_specs
from starindex.providers.router import ModelRouter
from starindex.testing.fake_llm import FakeLLM
from starindex.testing.harness import make_context

from .conftest import run_jobs
from .fixtures import build_fake


def with_llm(ctx, model="fake-good"):
    fake_llm = FakeLLM()
    cfg = ctx.providers.create("openai_compat", "Local test model", "http://127.0.0.1:9/v1", {}, True, None)
    ctx.settings_store.patch({"routing": {"default": {"provider_id": cfg.id, "model": model}}})
    ctx.__dict__["router"] = ModelRouter(ctx.db, ctx.settings_store, ctx.providers, ctx.chatgpt, transport=fake_llm.transport())
    ctx.fake_llm = fake_llm
    return ctx


@pytest.fixture
def tiered(tmp_path):
    fake = build_fake()
    ctx = make_context(tmp_path / "data", fake, embedding="hashing", settings={"indexing": {"tiering_enabled": True}})
    ctx.fake = fake
    ctx.jobs.enqueue("sync_full", dedupe_key="sync")
    run_jobs(ctx)
    yield ctx
    ctx.close()


def level(ctx, repo_id):
    return ctx.db.scalar("SELECT indexed_level FROM repos WHERE id=?", (repo_id,))


def events(gen) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for name, payload in gen:
        out.setdefault(name, []).append(payload)
    return out


# ---------------------------------------------------------------------------------- implicit promotion


def test_ranking_at_the_top_of_repeated_searches_promotes(tiered):
    ctx = tiered
    assert level(ctx, 101) == "readme"
    for query in ("vector similarity search engine", "payload filtering vectors"):
        res = ctx.search.search(SearchRequest(query=query, mode="hybrid"))
        assert res.results[0].repo.id == 101
    ctx.search.search(SearchRequest(query="vector similarity search engine", mode="hybrid"))      # the same search again is not a new sign
    assert ctx.db.scalar("SELECT count(*) FROM repo_signals WHERE repo_id=101 AND kind='search_hit'") == 2
    run_jobs(ctx)
    assert level(ctx, 101) == "readme" and tiers.interest_reason(ctx, 101) is None                # two distinct searches: below the threshold
    ctx.search.search(SearchRequest(query="quiver vector database", mode="hybrid"))
    run_jobs(ctx)
    assert level(ctx, 101) == "docs"
    assert tiers.interest_reason(ctx, 101) == "keeps ranking at the top of your searches"
    # searches that are not recorded (nested lookups by tools, the evaluation) leave no signal
    before = ctx.db.scalar("SELECT count(*) FROM repo_signals")
    ctx.search.search(SearchRequest(query="agent orchestration crews", mode="hybrid", record=False))
    assert ctx.db.scalar("SELECT count(*) FROM repo_signals") == before


def test_implicit_promotion_can_be_switched_off(tiered):
    ctx = tiered
    ctx.settings_store.patch({"indexing": {"implicit_promotion": False}})
    for query in ("vector similarity search engine", "payload filtering vectors", "quiver vector database"):
        ctx.search.search(SearchRequest(query=query, mode="hybrid"))
    tiers.record_signal(ctx, [101], "cited", "answer:x")
    run_jobs(ctx)
    assert level(ctx, 101) == "readme" and tiers.interest_reason(ctx, 101) is None


def test_citation_in_an_answer_promotes(tiered):
    ctx = with_llm(tiered)
    ev = events(run_ask(ctx, AskRequest(question="Which repositories offer vector similarity search?")))
    report = ev["done"][0]["report"]
    cited = {f"E{n}" for n in research_flow.CITATION.findall(report["answer_md"])}
    cited_repos = {e["repo_id"] for e in report["evidence"] if e["ref"] in cited}
    assert cited_repos and all(level(ctx, r) == "readme" for r in cited_repos)
    assert {r["repo_id"] for r in ctx.db.all("SELECT repo_id FROM repo_signals WHERE kind='cited'")} == cited_repos
    run_jobs(ctx)
    assert all(level(ctx, r) == "docs" for r in cited_repos)
    assert tiers.interest_reason(ctx, next(iter(cited_repos))) == "cited in a generated answer"
    from starindex.library import annotations as ann

    first = next(iter(cited_repos))
    ann.record_opened(ctx.db, first)                                           # looking at the page does not replace the reason
    assert tiers.interest_reason(ctx, first) == "cited in a generated answer"
    ann.record_opened(ctx.db, 110)
    assert tiers.interest_reason(ctx, 110) in ("opened in the app", "cited in a generated answer")
    untouched = ctx.db.scalar(f"SELECT count(*) FROM repos WHERE indexed_level='readme' AND id NOT IN ({','.join(str(i) for i in cited_repos)})")
    assert untouched > 0                                                       # only what was cited was promoted


def test_an_agent_reading_a_repository_over_mcp_promotes_it(tiered):
    ctx = tiered
    out = execute_tool(ctx, "search_repositories", {"query": "vector similarity"})
    assert out["ok"] and ctx.db.scalar("SELECT count(*) FROM repo_signals") == 0          # a search listing is not a read
    out = execute_tool(ctx, "get_repository_details", {"repo": "vectordb-co/quiver"})
    assert out["ok"] and "README only" not in out["summary"]                             # no load tool over MCP, so no hint to use it
    run_jobs(ctx)
    assert level(ctx, 101) == "docs" and tiers.interest_reason(ctx, 101) == "read by an agent over MCP"
    names = {t["name"] for t in tool_specs()}
    assert "load_repository_documentation" not in names and "get_repository_details" in names
    assert execute_tool(ctx, "load_repository_documentation", {"repo": "embedlabs/chromatic"})["ok"] is False


# ---------------------------------------------------------------------------------- loading documentation on demand


def test_load_repository_documentation_tool(tiered):
    ctx = tiered
    state = ToolState(ctx, EvidenceSet(ctx), question="how do I create a collection with a vector size", deepen_budget=1)
    details, ok = execute(state, "get_repository_details", {"repo": "vectordb-co/quiver"})
    assert ok and "README only; load_repository_documentation fetches the rest" in details.summary
    assert ctx.db.scalar("SELECT count(*) FROM documents WHERE repo_id=101 AND path LIKE 'docs/%'") == 0
    result, ok = execute(state, "load_repository_documentation", {"repo": "vectordb-co/quiver"})
    assert ok, result.summary
    assert "docs/quickstart.md" in result.summary and level(ctx, 101) == "docs"
    added = [e for e in state.evidence.items if e.ref in result.evidence_refs]
    assert any(e.path == "docs/quickstart.md" for e in added)                 # passages for the question are evidence at once
    assert ctx.db.scalar("SELECT count(*) FROM jobs WHERE type='embed_pending' AND status IN ('queued','running')") == 1
    assert tiers.interest_reason(ctx, 101) == "documentation loaded during research"
    # the documentation tier sticks: a later re-index does not shrink it back to the README
    from starindex.indexing.pipeline import index_repo

    assert index_repo(ctx, 101, force=True).level == "docs"
    again, ok = execute(state, "load_repository_documentation", {"repo": "vectordb-co/quiver"})
    assert ok and "already indexed" in again.summary                          # free: nothing fetched, no budget used
    refused, ok = execute(state, "load_repository_documentation", {"repo": "embedlabs/chromatic"})
    assert not ok and "limit" in refused.summary and level(ctx, 102) == "readme"


def test_load_is_refused_offline_and_for_pinned_levels(tiered):
    ctx = tiered
    from starindex.indexing.pipeline import enqueue_index

    enqueue_index(ctx, 102, "readme")                                         # the user pinned this repository to README only
    run_jobs(ctx)
    state = ToolState(ctx, EvidenceSet(ctx), deepen_budget=3)
    refused, ok = execute(state, "load_repository_documentation", {"repo": "embedlabs/chromatic"})
    assert not ok and "set by the user" in refused.summary
    ctx.settings_store.patch({"privacy": {"offline_mode": True}})
    requests = len(ctx.fake.requests)
    refused, ok = execute(state, "load_repository_documentation", {"repo": "vectordb-co/quiver"})
    assert not ok and "Offline" in refused.summary and len(ctx.fake.requests) == requests and state.deepen_budget == 3


def test_research_loads_documentation_of_top_candidates_within_limits(tiered):
    ctx = with_llm(tiered)
    req = ResearchRequest(question="How do I create a collection with a vector size in a vector database?", limits=ResearchLimitsOverride(max_tool_calls=9))
    ev = events(research_flow.run_research(ctx, req))
    report = ev["done"][0]["report"]
    loads = [s for s in report["trace"] if s["tool"] == "load_repository_documentation"]
    assert 1 <= len(loads) <= 2 and all(s["ok"] for s in loads)
    assert loads[0]["title"].startswith("Loaded the documentation of ")
    loaded_ids = {i for s in loads for i in s["repo_ids"]}
    assert all(level(ctx, i) == "docs" for i in loaded_ids)
    assert report["data"]["limits"]["tool_calls_used"] <= 9                    # loads count against the tool-call limit
    assert any(e["path"] and e["path"].startswith("docs/") for e in report["evidence"])
    # switched off: the run works from what is indexed
    ctx.settings_store.patch({"research": {"auto_deepen": False, "max_deepen_repos": 0}})
    ev = events(research_flow.run_research(ctx, ResearchRequest(question="Which agent orchestration frameworks support tools?")))
    assert not [s for s in ev["done"][0]["report"]["trace"] if s["tool"] == "load_repository_documentation"]


# ---------------------------------------------------------------------------------- claim support


class FakeJudge:
    """Stands in for the entailment model: entails when every content word of the sentence is in the passage."""

    enabled = True

    def __init__(self):
        self.pairs: list[tuple[str, str]] = []

    def status(self):
        return True, "fake judge"

    def classify(self, pairs, batch_size=16):
        self.pairs += pairs
        rows = []
        for premise, hyp in pairs:
            words = [w.strip(".,").lower() for w in hyp.split() if len(w) > 3]
            if "never" in hyp.lower() and "never" not in premise.lower():
                rows.append([0.97, 0.01, 0.02])
            elif all(w in premise.lower() for w in words):
                rows.append([0.01, 0.97, 0.02])
            else:
                rows.append([0.05, 0.03, 0.92])
        return np.asarray(rows, dtype=np.float32)


def evidence(ref, text, kind="readme"):
    return Evidence(ref=ref, evidence_class="documented", kind=kind, repo_id=101, repo_full_name="vectordb-co/quiver", title="README.md", text=text)


def test_sentence_splitting_and_windows():
    text = (
        "## Answer\n\n- **vectordb-co/quiver** stores vectors with a payload [E1]. It is fast.\n"
        "- The engine is written in Rust. [E2]\n\n| a | b |\n|---|---|\n| x [E1] | y |\n\n```\ncode [E1]\n```\nNothing is cited here."
    )
    assert support.split_sentences(text) == [
        ("**vectordb-co/quiver** stores vectors with a payload [E1].", ["E1"]),
        ("The engine is written in Rust. [E2]", ["E2"]),
    ]
    assert support.hypothesis("**vectordb-co/quiver** stores `vectors` with a [payload](http://x) [E1].") == "vectordb-co/quiver stores vectors with a payload ."
    wins = support.windows("# Title\n\nFirst sentence here. Second sentence here.\n\n- a list item\n- another item")
    assert "First sentence here." in wins and "First sentence here. Second sentence here." in wins and "a list item" in wins
    many = [f"filler line number {i} about nothing" for i in range(40)] + ["the engine supports payload filtering"]
    near = support.nearest_windows("It supports payload filtering.", many, limit=5)
    assert len(near) == 5 and "the engine supports payload filtering" in near
    assert support.clauses("Caddy obtains certificates automatically and supports HTTP/3 by default.") == [
        "Caddy obtains certificates automatically.", "Caddy supports HTTP/3 by default."]
    assert support.clauses("It supports RabbitMQ and Redis.") == [] and support.clauses("Quiver is fast.") == []
    assert support.verdict(0.6, 0.99) == "supported" and support.verdict(0.1, 0.95) == "contradicted" and support.verdict(0.1, 0.5) == "unsupported"


def test_claim_support_flags_what_the_passage_does_not_say(ctx):
    ctx.settings_store.patch({"checks": {"support_check": True}})
    judge = FakeJudge()
    ctx.__dict__["support"] = judge
    items = [
        evidence("E1", "Quiver is a vector database written in Rust. It stores vectors with a payload and filters on the payload."),
        evidence("E2", "stars: 21000\nlicense: Apache-2.0", kind="metadata"),
    ]
    text = (
        "Quiver is a vector database written in Rust [E1]. Quiver supports distributed sharding across regions [E1]. "
        "Quiver never stores a payload with vectors [E1]. Quiver has 21,000 stars under Apache-2.0 [E2]. "
        "The evidence does not say whether Quiver supports sharding [E1]. Short one [E1]."
    )
    out = support.check_support(ctx, text, items)
    assert out["support_check"] == "issues" and out["support_checked"] == 3          # metadata-only, hedged and tiny sentences are skipped
    verdicts = {i["verdict"]: i for i in out["support_issues"]}
    assert set(verdicts) == {"unsupported", "contradicted"}
    assert "sharding" in verdicts["unsupported"]["claim"] and verdicts["unsupported"]["evidence_refs"] == ["E1"]
    assert "opposite" in verdicts["contradicted"]["detail"]
    assert support.support_warning(out) == ["2 cited statements of 3 checked are not backed by the cited passage (1 contradicted)."]
    assert all(h and "[E" not in h for _, h in judge.pairs)
    fine = support.check_support(ctx, "Quiver is a vector database written in Rust [E1].", items)
    assert fine == {"support_check": "passed", "support_issues": [], "support_checked": 1}


def test_claim_support_off_or_unavailable_is_not_a_pass(ctx):
    items = [evidence("E1", "Quiver is a vector database written in Rust.")]
    off = support.check_support(ctx, "Quiver is a vector database written in Rust [E1].", items)             # off in the test harness
    assert off["support_check"] == "not_run" and "support_note" not in off

    class Broken(FakeJudge):
        def classify(self, pairs, batch_size=16):
            return None

        def status(self):
            return False, "Entailment model x unavailable: model is not downloaded and offline mode is on"

    ctx.settings_store.patch({"checks": {"support_check": True}})
    ctx.__dict__["support"] = Broken()
    out = support.check_support(ctx, "Quiver is a vector database written in Rust [E1].", items)
    assert out["support_check"] == "not_run" and "offline mode" in out["support_note"]


def test_real_checker_reports_failure_instead_of_downloading_in_offline_mode(ctx):
    ctx.settings_store.patch({"checks": {"support_check": True}, "privacy": {"offline_mode": True}})
    assert ctx.support.classify([("premise", "hypothesis")]) is None
    ok, why = ctx.support.status()
    assert not ok and "unavailable" in why


# ---------------------------------------------------------------------------------- corrected regeneration


def test_revision_is_a_linked_report_that_goes_through_the_checks_again(synced):
    ctx = with_llm(synced, model="fake-wrongfacts")
    ev = events(run_ask(ctx, AskRequest(question="Which repositories offer vector similarity search?")))
    original = report_store.get_report(ctx.db, ev["done"][0]["report"]["id"])
    assert original.fact_check == "issues" and "987,654,321" in original.fact_issues[0].detail
    assert " stars." in original.fact_issues[0].detail and "has " in original.fact_issues[0].detail      # names the real value
    assert original.warnings[-1].startswith("1 statement conflicts with")
    assert can_revise(original) is None
    rev = events(run_revision(ctx, original, None, False))
    assert "error" not in rev
    revised = report_store.get_report(ctx.db, rev["done"][0]["report"]["id"])
    assert revised.id != original.id and revised.revision_of == original.id and revised.kind == "ask"
    assert revised.fact_check == "passed" and "987,654,321" not in revised.answer_md
    assert [e.ref for e in revised.evidence] == [e.ref for e in original.evidence]            # same evidence, nothing new retrieved
    prompt = ctx.fake_llm.requests[-1]["messages"][-1]["content"]
    assert "987,654,321" in prompt and "Correction:" in prompt and "<draft>" in prompt
    original = report_store.get_report(ctx.db, original.id)
    assert original.revised_by == revised.id and "987,654,321" in original.answer_md          # the original is kept as written
    assert "already exists" in can_revise(original) and "not regenerated again" in can_revise(revised)
    assert events(run_revision(ctx, original, None, False))["error"][0]["error"]["kind"] == "invalid_request"
    assert "corrected regeneration of report" in report_store.export_markdown(revised)


def test_nothing_to_correct_means_no_revision(synced):
    ctx = with_llm(synced)
    ev = events(run_ask(ctx, AskRequest(question="Which repositories offer vector similarity search?")))
    report = report_store.get_report(ctx.db, ev["done"][0]["report"]["id"])
    assert report.fact_check == "passed" and can_revise(report) == "The checks found nothing to correct."


def test_revise_endpoint(synced):
    from fastapi.testclient import TestClient

    from starindex.api.app import create_app

    ctx = with_llm(synced, model="fake-wrongfacts")
    with TestClient(create_app(ctx, start_worker=False)) as client:
        with client.stream("POST", "/api/ask", json={"question": "Which repositories offer vector similarity search?"}) as r:
            body = "".join(r.iter_text())
        report_id = int(body.split('"report": {"id": ')[1].split(",")[0])
        with client.stream("POST", f"/api/reports/{report_id}/revise", json={}) as r:
            assert r.status_code == 200
            body = "".join(r.iter_text())
        assert "event: done" in body and f'"revision_of": {report_id}' in body
        again = client.post(f"/api/reports/{report_id}/revise", json={})
        assert again.status_code == 409 and "already exists" in again.json()["error"]["message"]
        assert client.get(f"/api/reports/{report_id}").json()["revised_by"] is not None
        assert client.post("/api/reports/999999/revise", json={}).status_code == 404


# ---------------------------------------------------------------------------------- passage retrieval


def test_passage_matrix_follows_the_index(synced):
    from starindex.search import exact

    ctx = synced
    key = ctx.embeddings.model_key
    vec = ctx.embeddings.embed_query("create a collection with the vector size")
    first = exact.search_all_chunks(ctx.db, key, vec, None, None, 5)
    assert first and first[0].payload["repo_id"] == 101
    only_docs = exact.search_all_chunks(ctx.db, key, vec, None, ["doc"], 5)
    assert only_docs and all(h.payload["kind"] == "doc" for h in only_docs)
    assert all(h.payload["repo_id"] == 102 for h in exact.search_all_chunks(ctx.db, key, vec, {102}, None, 5))
    # passages that lose their embedding leave the matrix; they come back when embedded again
    ctx.db.execute("UPDATE chunks SET embedded_model_key=NULL WHERE repo_id=101")
    assert all(h.payload["repo_id"] != 101 for h in exact.search_all_chunks(ctx.db, key, vec, None, None, 50))
    ctx.db.execute("UPDATE chunks SET embedded_model_key=? WHERE repo_id=101", (key,))
    assert [h.id for h in exact.search_all_chunks(ctx.db, key, vec, None, None, 5)] == [h.id for h in first]


def test_stage_recall_measures_staged_against_exhaustive(synced):
    from starindex.search.stage_check import sample_queries, stage_recall

    ctx = synced
    queries, source = sample_queries(ctx, 12)
    assert queries and source == "repository descriptions"
    full = stage_recall(ctx, queries, stage_repos=50, stage_passage_repos=50)
    assert full["recall_at_k"] == 1.0 and full["top1_kept"] == 1.0 and full["queries_with_a_miss"] == 0      # every repository staged: nothing missed
    tight = stage_recall(ctx, queries, stage_repos=20, stage_passage_repos=1, lexical_seeds=False)
    assert tight["recall_at_k"] < 1.0 and tight["queries_with_a_miss"] > 0
    assert tight["queries"] == len(queries) and len(tight["worst"]) <= 5
