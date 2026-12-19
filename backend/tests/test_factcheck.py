"""Automatic fact checking of generated text against evidence and repository metadata."""

from __future__ import annotations

import pytest

from starindex.agent.evidence import EvidenceSet
from starindex.agent.factcheck import check_facts, facts_block, repo_facts
from starindex.library.image_text import ImageText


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


def test_ports_are_extracted_from_urls_in_the_cited_readme(ev):
    ctx, items = ev
    readme = items[0].model_copy(update={"kind": "readme", "text": "Run `curl http://localhost:11434/api/chat` with 128 MB of RAM."})
    unrelated = items[1].model_copy(update={"text": "Our server listens on port 31479."})
    evidence = [readme, unrelated]
    assert not check_facts(ctx, "The README uses **11434** as its default URL port [E1].", evidence)
    assert not check_facts(ctx, "It listens at `http://localhost:11434/api/chat` [E1].", evidence)
    assert not check_facts(ctx, "Use port 11434 with 128 MB of RAM [E1].", evidence)
    prose = readme.model_copy(update={"text": "The default port is 11434."})
    assert not check_facts(ctx, "The README documents port 11434 [E1].", [prose])
    for port in (31479, 11400):
        issues = check_facts(ctx, f"The README documents port {port} [E1].", evidence)
        assert kinds(issues) == ["number"] and issues[0].evidence_refs == ["E1"]


def test_image_numbers_use_the_named_attachment_and_do_not_support_readme_claims(ev):
    ctx, items = ev
    readme = items[0].model_copy(update={"kind": "readme", "text": "Use http://localhost:11434/api/chat."})
    images = [ImageText("deployment.png", "Ollama\nHost port 31479"), ImageText("other.png", "Port 42420")]
    cases = [
        "The diagram (`deployment.png`) shows port **31479**.",
        "The README uses **11434** as its documented default URL port; substituting `31479` here applies the diagram's port in `deployment.png` [E1].",
        "The diagram `deployment.png` shows port 31479 and the README uses port 11434 [E1].",
    ]
    for sentence in cases:
        assert not check_facts(ctx, sentence, [readme], image_texts=images)
    wrong_image = check_facts(ctx, "The diagram `deployment.png` shows port 42420.", [readme], image_texts=images)
    assert kinds(wrong_image) == ["number"] and "deployment.png" in wrong_image[0].detail
    wrong_readme = check_facts(ctx, "The README says the default port is 31479 [E1].", [readme], image_texts=images)
    assert kinds(wrong_readme) == ["number"] and wrong_readme[0].evidence_refs == ["E1"]
    assert not check_facts(ctx, "The screenshot shows port 31479.", [], image_texts=images[:1])
    unreadable = check_facts(ctx, "The diagram shows port 31479.", [], image_texts=[ImageText("unreadable.png", "")])
    assert kinds(unreadable) == ["number"] and "could not be verified" in unreadable[0].detail


def test_facts_block_gives_orderings(ev):
    ctx, _ = ev
    facts = repo_facts(ctx, [102, 101, 105])
    assert [f.full_name for f in facts] == ["embedlabs/chromatic", "vectordb-co/quiver", "crewlabs/crewkit"]
    block = facts_block(facts)
    assert "| vectordb-co/quiver | 21,000 | 2,100 |" in block
    assert "Stars, highest first: crewlabs/crewkit (30,000) > vectordb-co/quiver (21,000) > embedlabs/chromatic (15,000)" in block
    assert facts_block([]) == ""
