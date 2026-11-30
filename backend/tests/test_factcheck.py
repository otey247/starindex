"""Automatic fact checking of generated text against evidence and repository metadata."""

from __future__ import annotations

import pytest

from starindex.agent.evidence import EvidenceSet
from starindex.agent.factcheck import check_facts, facts_block, repo_facts


@pytest.fixture
def ev(synced):
    es = EvidenceSet(synced)
    for repo_id in (101, 102, 105, 107, 111):
        es.add_metadata(repo_id)
    es.add_dependencies(101)
    return synced, es.items


def kinds(issues):
    return sorted(i.kind for i in issues)


def test_correct_statements_pass(ev):
    ctx, items = ev
    text = (
        "vectordb-co/quiver has 21,000 stars and 2,100 forks [E1]. embedlabs/chromatic has 15,000 stars [E2], so quiver has "
        "more stars than chromatic [E1][E2]. vectordb-co/quiver is licensed under Apache-2.0 [E1]. "
        "It is roughly 21k stars [E1]. oldtools/legacy-gateway is archived; its last push was 2022-03-01 [E5]. "
        "There are 3 good options and version 2.5 of Python 3.12 is unrelated."
    )
    assert check_facts(ctx, text, items) == []


def test_wrong_and_shifted_numbers_are_flagged(ev):
    ctx, items = ev
    issues = check_facts(ctx, "vectordb-co/quiver has 21,000 stars and 21,000 forks... actually 28,200 forks [E1].", items)
    assert kinds(issues) == ["number"] and "28,200" in issues[0].detail and issues[0].evidence_refs == ["E1"]
    assert kinds(check_facts(ctx, "crewlabs/crewkit has about 90k stars [E3].", items)) == ["number"]
    assert check_facts(ctx, "crewlabs/crewkit has about 30k stars [E3].", items) == []


def test_reversed_comparisons_are_flagged(ev):
    ctx, items = ev
    # the live failure: both numbers are right, the comparison is backwards
    issues = check_facts(ctx, "embedlabs/chromatic's 15,000 stars exceeded vectordb-co/quiver's 21,000 [E1][E2].", items)
    assert "comparison" in kinds(issues)
    issues = check_facts(ctx, "embedlabs/chromatic has more stars than vectordb-co/quiver [E1][E2].", items)
    assert kinds(issues) == ["comparison"] and "wrong way round" in issues[0].detail
    assert check_facts(ctx, "embedlabs/chromatic has fewer stars than vectordb-co/quiver [E1][E2].", items) == []
    issues = check_facts(ctx, "vectordb-co/quiver has the most stars of all of them [E1].", items)
    assert kinds(issues) == ["comparison"] and "crewlabs/crewkit" in issues[0].detail          # 30,000 > 21,000
    assert check_facts(ctx, "crewlabs/crewkit is the most popular, with the most stars [E3].", items) == []


def test_license_date_and_maintenance_claims(ev):
    ctx, items = ev
    assert kinds(check_facts(ctx, "vectordb-co/quiver is released under the MIT license [E1].", items)) == ["license"]
    assert kinds(check_facts(ctx, "pdfworks/pdfsmith uses the MIT license [E4].", items)) == ["license"]       # it is AGPL-3.0
    assert check_facts(ctx, "pdfworks/pdfsmith is AGPL-3.0 licensed [E4].", items) == []
    assert kinds(check_facts(ctx, "vectordb-co/quiver was last pushed on 2019-01-01 [E1].", items)) == ["date"]
    assert kinds(check_facts(ctx, "vectordb-co/quiver is archived [E1].", items)) == ["maintenance"]
    assert check_facts(ctx, "vectordb-co/quiver is not archived [E1].", items) == []
    assert kinds(check_facts(ctx, "oldtools/legacy-gateway is actively maintained [E5].", items)) == ["maintenance"]


def test_code_citations_and_small_numbers_are_ignored(ev):
    ctx, items = ev
    text = "Run `pip install quiver==99.77` on port 6333? See [E1] and lines L120-L188.\n```\nx = 123456\n```\n1. First step\n2. Second step"
    issues = check_facts(ctx, text, items)
    assert all("123456" not in i.detail and "99.77" not in i.detail and "188" not in i.detail for i in issues)


def test_facts_block_gives_orderings(ev):
    ctx, _ = ev
    facts = repo_facts(ctx, [102, 101, 105])
    assert [f.full_name for f in facts] == ["embedlabs/chromatic", "vectordb-co/quiver", "crewlabs/crewkit"]
    block = facts_block(facts)
    assert "| vectordb-co/quiver | 21,000 | 2,100 |" in block
    assert "Stars, highest first: crewlabs/crewkit (30,000) > vectordb-co/quiver (21,000) > embedlabs/chromatic (15,000)" in block
    assert facts_block([]) == ""
