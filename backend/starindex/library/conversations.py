"""Persist conversation turns and hand bounded thread memory to the Ask workflow."""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import closing
from threading import Lock

from ..agent.ask import ConversationContext, Event, run_ask
from ..api.deps import ApiError, not_found
from ..api.schemas import (
    AskRequest, ConversationDetail, ConversationRestart, ConversationSummary, ConversationTurn, ConversationTurnRequest,
)
from ..context import AppContext
from ..db import Database, dumps, loads, placeholders, utcnow
from . import chat_uploads, reports

_active: set[tuple[str, int]] = set()
_lock = Lock()
_FOLLOW_UP = re.compile(r"\b(?:it|its|those|these|them|that|the (?:first|second|third|latter|former) one)\b", re.I)


def list_conversations(db: Database) -> list[ConversationSummary]:
    return [ConversationSummary.model_validate(dict(row)) for row in db.all(
        "SELECT id,title,repo_id,updated_at FROM conversations ORDER BY updated_at DESC,id DESC"
    )]


def thread(db: Database, thread_id: int):
    row = db.one("SELECT id,title,repo_id,updated_at FROM conversations WHERE id=?", (thread_id,))
    if row is None:
        raise not_found("Conversation")
    return row


def detail(db: Database, thread_id: int) -> ConversationDetail:
    row = thread(db, thread_id)
    attachments = {}
    for upload in db.all(f"SELECT {chat_uploads.METADATA} FROM conversation_uploads WHERE conversation_id=? ORDER BY id", (thread_id,)):
        attachments.setdefault(upload["turn_id"], []).append(chat_uploads.summarize(upload))
    turns = []
    for turn in db.all("SELECT * FROM conversation_turns WHERE conversation_id=? ORDER BY id", (thread_id,)):
        report = reports.get_report(db, turn["report_id"]) if turn["report_id"] is not None else None
        turns.append(ConversationTurn(
            key=turn["turn_key"], question=turn["question"], attachments=attachments.get(turn["id"], []),
            report=report, error=loads(turn["error"], None), evidence=loads(turn["evidence"], []),
        ))
    return ConversationDetail(**dict(row), turns=turns, drafts=attachments.get(None, []))


def create(db: Database, repo_id: int | None) -> int:
    with db.tx() as c:
        if repo_id and not c.execute("SELECT 1 FROM repos WHERE id=?", (repo_id,)).fetchone():
            raise not_found("Repository")
        now = utcnow()
        return int(c.execute("INSERT INTO conversations(repo_id,created_at,updated_at) VALUES (?,?,?)", (repo_id, now, now)).lastrowid)


def restart(db: Database, thread_id: int) -> ConversationRestart:
    with db.tx() as c:
        original = thread(db, thread_id)
        first = c.execute("SELECT id,question FROM conversation_turns WHERE conversation_id=? ORDER BY id LIMIT 1", (thread_id,)).fetchone()
        new_id = create(db, original["repo_id"])
        if first:
            c.execute(
                "INSERT INTO conversation_uploads(conversation_id,name,media_type,size,data,excerpt,truncated) "
                "SELECT ?,name,media_type,size,data,excerpt,truncated FROM conversation_uploads WHERE conversation_id=? AND turn_id=?",
                (new_id, thread_id, first["id"]),
            )
    return ConversationRestart(conversation=detail(db, new_id), question=first["question"] if first else "")


def _begin(db: Database, thread_id: int, req: ConversationTurnRequest):
    question = req.question.strip()
    if not question:
        raise ApiError(422, "validation", "Enter a question.")
    with db.tx() as c:
        existing = c.execute("SELECT * FROM conversation_turns WHERE conversation_id=? AND turn_key=?", (thread_id, req.key)).fetchone()
        if existing:
            if existing["question"] != question:
                raise ApiError(409, "conflict", "Start a new message to change the question.")
            if existing["report_id"] is None and c.execute(
                "SELECT 1 FROM conversation_turns WHERE conversation_id=? AND id>?", (thread_id, existing["id"]),
            ).fetchone():
                raise ApiError(409, "conflict", "Only the last unfinished message can be retried.")
            return existing["id"], existing["report_id"]
        attachments = list(dict.fromkeys(req.attachment_ids))
        prior = c.execute("SELECT 1 FROM conversation_turns WHERE conversation_id=? LIMIT 1", (thread_id,)).fetchone()
        turn_id = c.execute(
            "INSERT INTO conversation_turns(conversation_id,turn_key,question) VALUES (?,?,?)", (thread_id, req.key, question),
        ).lastrowid
        if attachments:
            linked = c.execute(
                "UPDATE conversation_uploads SET turn_id=? WHERE conversation_id=? AND turn_id IS NULL "
                f"AND id IN ({placeholders(len(attachments))})", (turn_id, thread_id, *attachments),
            ).rowcount
            if linked != len(attachments):
                raise ApiError(422, "validation", "An attachment is missing or belongs to another message.")
        c.execute("UPDATE conversations SET title=COALESCE(?,title),updated_at=? WHERE id=?",
                  (None if prior else " ".join(question.split())[:80], utcnow(), thread_id))
        return int(turn_id), None


def _memory(db: Database, thread_id: int, turn_id: int, question: str) -> tuple[list[dict[str, str]], str]:
    rows = db.all(
        "SELECT t.question,r.answer_md FROM conversation_turns t JOIN reports r ON r.id=t.report_id "
        "WHERE t.conversation_id=? AND t.id<? AND r.status='completed' ORDER BY t.id DESC LIMIT 3", (thread_id, turn_id),
    )
    history = [message for row in reversed(rows) for message in (
        {"role": "user", "content": row["question"]}, {"role": "assistant", "content": row["answer_md"] or ""},
    )]
    retrieval = question if not rows or len(question) > 240 or not _FOLLOW_UP.search(question) else f"{rows[0]['question'][:480]}\n{question}"
    return history, retrieval


def run(ctx: AppContext, thread_id: int, req: ConversationTurnRequest) -> Iterator[Event]:
    db = ctx.db
    identity = (db.path, thread_id)
    with _lock:
        busy = identity in _active
        if not busy:
            _active.add(identity)
    if busy:
        yield "error", {"error": {"kind": "conflict", "message": "An answer is already running in this conversation."}}
        return
    try:
        try:
            repo_id = thread(db, thread_id)["repo_id"]
            turn_id, report_id = _begin(db, thread_id, req)
        except ApiError as exc:
            yield "error", {"error": exc.detail}
            return
        if report_id is not None and (report := reports.get_report(db, report_id)):
            yield "done", {"report": report.model_dump()}
            return
        history, retrieval = _memory(db, thread_id, turn_id, req.question.strip())
        attachments, images, readings = chat_uploads.prompt(db, thread_id, turn_id)
        request = AskRequest(question=req.question.strip(), repo_ids=[repo_id] if repo_id is not None else [],
                             history=history, route=req.route, reasoning_effort=req.reasoning_effort,
                             confirm_cloud=req.confirm_cloud)
        evidence = []
        with closing(run_ask(ctx, request, conversation=ConversationContext(retrieval, attachments, images, readings))) as events:
            for event, payload in events:
                if event == "evidence":
                    evidence = payload["evidence"]
                if event in {"done", "error"}:
                    with db.tx() as c:
                        c.execute(
                            "UPDATE conversation_turns SET report_id=?,error=?,evidence=? WHERE id=?",
                            (payload["report"]["id"] if event == "done" else None,
                             dumps(payload["error"]) if event == "error" else None,
                             dumps(evidence) if event == "error" else None, turn_id),
                        )
                        c.execute("UPDATE conversations SET updated_at=? WHERE id=?", (utcnow(), thread_id))
                yield event, payload
    finally:
        with _lock:
            _active.discard(identity)
