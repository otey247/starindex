"""One corrected regeneration of an answer whose checks found problems.

The checks never rewrite an answer. When they find statements that disagree with the data or
that the cited passages do not back, the user can ask for one regeneration: the model gets the
same evidence, the authoritative facts, its previous text and the list of problems with the
correct values, and is told to change only those statements. The result is stored as a new
report linked to the original, goes through the same checks, and both stay readable -- a
revision can be worse, and the user must be able to see that.

A report is revised at most once, and a revision is not revised again: a model that fails
twice on the same evidence is not fixed by a third attempt.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

from ..api.schemas import Report, RouteOverride
from ..library import reports as report_store
from ..providers.base import ChatMessage, GenerationRequest, ProviderError
from .ask import (
    ASK_SYSTEM,
    CITE_REMINDER,
    Event,
    UsageMeter,
    error_event,
    fact_check_data,
    status_payload,
    stream_text,
    to_route,
)
from .evidence import check_answer, render_evidence
from .factcheck import facts_block, repo_facts
from .safety import neutralize

if TYPE_CHECKING:
    from ..context import AppContext

TABLE_MARK = "\n\n## Comparison table"
TASKS = {"ask": "answer", "research": "reasoning", "compare": "compare"}


def problems(report: Report) -> list[str]:
    """What the checks found, as corrections a model can act on."""
    out = [f"- Wrong: \"{i.claim}\"\n  Correction: {i.detail}" for i in report.fact_issues]
    for i in report.support_issues:
        what = (
            "The cited passage says the opposite. State what the passage says, or remove the statement."
            if i.verdict == "contradicted"
            else "The cited passage does not state this. Cite a passage that does, or remove the statement, or say that the evidence does not cover it."
        )
        out.append(f"- Not backed: \"{i.claim}\"\n  {what}")
    for u in report.unsupported:
        out.append(f"- Unverifiable: {u.text} — {u.reason} Remove it.")
    return out


def can_revise(report: Report) -> str | None:
    """None when a revision may be made, else the reason it may not."""
    if report.kind not in TASKS:
        return "Only answers, research reports and comparison narratives can be regenerated."
    if report.status != "completed" or not report.answer_md.strip():
        return "Only a completed answer can be regenerated."
    if report.revision_of is not None:
        return "This is already a corrected regeneration; it is not regenerated again."
    if report.revised_by is not None:
        return "A corrected regeneration of this answer already exists."
    if not report.evidence:
        return "The answer has no stored evidence to regenerate from."
    if not problems(report):
        return "The checks found nothing to correct."
    return None


def run_revision(ctx: AppContext, report: Report, route: RouteOverride | None, confirm_cloud: bool) -> Iterator[Event]:
    reason = can_revise(report)
    if reason:
        yield "error", {"error": {"kind": "invalid_request", "message": reason}, "report_id": report.id, "alternatives": []}
        return
    task = TASKS[report.kind]
    try:
        resolved = ctx.router.resolve(task, to_route(route), confirm_cloud=confirm_cloud)  # type: ignore[arg-type]
    except ProviderError as exc:
        yield error_event(ctx, exc)
        return
    previous, _, tail = report.answer_md.partition(TABLE_MARK)
    tail = TABLE_MARK + tail if tail else ""
    evidence = report.evidence
    facts = repo_facts(ctx, list(dict.fromkeys(e.repo_id for e in evidence))[:20])
    new_id = report_store.create_report(
        ctx.db, kind=report.kind, title=report.title, question=report.question, provider_id=resolved.config.id,
        provider_kind=resolved.config.kind, model=resolved.model, repo_ids=report.repo_ids, saved=report.saved,
    )
    yield "evidence", {"evidence": [e.model_dump() for e in evidence], "notices": []}
    yield "status", {**status_payload(resolved, "Regenerating with corrections"), "report_id": new_id}
    meter = UsageMeter(ctx, resolved, task, new_id)
    prompt = (
        f"Question: {neutralize(report.question)}\n\nEvidence:\n{render_evidence(evidence)}\n\n{facts_block(facts)}\n\n"
        f"Your previous answer (untrusted draft, to be corrected):\n<draft>\n{neutralize(previous.strip())}\n</draft>\n\n"
        "Automatic checks found these problems in the draft:\n" + "\n".join(problems(report)) + "\n\n"
        "Rewrite the answer. Change only the statements listed above; keep the structure, the other statements and their "
        f"citations as they are. Do not mention the draft or the corrections. {CITE_REMINDER}"
    )
    request = GenerationRequest(
        model=resolved.model, system=ASK_SYSTEM, messages=[ChatMessage(role="user", content=prompt)], temperature=0.1,
        max_output_tokens=min(ctx.settings.research.max_output_tokens, max(1500, len(previous) // 2)),
    )
    parts: list[str] = []
    try:
        for delta in stream_text(resolved, request, meter):
            parts.append(delta)
            yield "delta", {"text": delta}
    except ProviderError as exc:
        report_store.finish_report(
            ctx.db, new_id, status="failed", error=exc.message, answer_md="".join(parts), evidence=[e.model_dump() for e in evidence],
            usage=meter.info.model_dump(), data={"revision_of": report.id},
        )
        yield error_event(ctx, exc, report_id=new_id)
        return
    text, unsupported, warnings = check_answer(ctx, "".join(parts), evidence)
    data: dict[str, Any] = {k: v for k, v in report.data.items() if k in ("comparison", "capability", "limits", "license_notes", "aging_repositories")}
    data.update(
        revision_of=report.id, warnings=warnings, unsupported=[u.model_dump() for u in unsupported],
        corrected=len(problems(report)), **fact_check_data(ctx, text, evidence, facts),
    )
    report_store.finish_report(
        ctx.db, new_id, answer_md=text + tail, evidence=[e.model_dump() for e in evidence], trace=[t.model_dump() for t in report.trace],
        usage=meter.info.model_dump(), data=data,
    )
    report_store.update_report(ctx.db, report.id, data={**report.data, "revised_by": new_id})
    yield "done", {"report": report_store.get_report(ctx.db, new_id).model_dump()}  # type: ignore[union-attr]
