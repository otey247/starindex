"""Local chat history, attachment access, and grounded conversation streams."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Depends, Query, Request, Response
from starlette.concurrency import run_in_threadpool

from ...context import AppContext
from ...library import chat_uploads, conversations
from ..deps import ApiError, get_ctx, not_found
from ..schemas import (
    ConversationAttachment, ConversationCreate, ConversationDetail, ConversationRestart, ConversationSummary,
    ConversationTurnRequest,
)
from .agent import sse

router = APIRouter(prefix="/conversations", tags=["conversations"])


@router.get("", response_model=list[ConversationSummary])
def list_threads(ctx: AppContext = Depends(get_ctx)):
    return conversations.list_conversations(ctx.db)


@router.post("", response_model=ConversationDetail, status_code=201)
def create_thread(body: ConversationCreate, ctx: AppContext = Depends(get_ctx)):
    return conversations.detail(ctx.db, conversations.create(ctx.db, body.repo_id))


@router.get("/{thread_id}", response_model=ConversationDetail)
def get_thread(thread_id: int, ctx: AppContext = Depends(get_ctx)):
    return conversations.detail(ctx.db, thread_id)


@router.post("/{thread_id}/restart", response_model=ConversationRestart, status_code=201)
def restart(thread_id: int, ctx: AppContext = Depends(get_ctx)):
    return conversations.restart(ctx.db, thread_id)


@router.post("/{thread_id}/turns")
def turn(thread_id: int, body: ConversationTurnRequest, ctx: AppContext = Depends(get_ctx)):
    conversations.thread(ctx.db, thread_id)
    return sse(conversations.run(ctx, thread_id, body))


@router.post("/{thread_id}/attachments", response_model=ConversationAttachment, status_code=201)
async def upload(request: Request, thread_id: int, name: str = Query(min_length=1, max_length=255), ctx: AppContext = Depends(get_ctx)):
    content = bytearray()
    async for part in request.stream():
        if len(content) + len(part) > chat_uploads.MAX_UPLOAD_BYTES:
            raise ApiError(413, "validation", "Choose a file up to 5 MB.")
        content.extend(part)
    media_type = request.headers.get("content-type", "").partition(";")[0].lower()
    return await run_in_threadpool(chat_uploads.store, ctx.db, thread_id, name, bytes(content), media_type)


@router.get("/{thread_id}/attachments/{attachment_id}")
def attachment(thread_id: int, attachment_id: int, ctx: AppContext = Depends(get_ctx)):
    row = ctx.db.one(
        "SELECT name,media_type,data FROM conversation_uploads WHERE id=? AND conversation_id=?", (attachment_id, thread_id),
    )
    if row is None:
        raise not_found("Attachment")
    disposition = "inline" if row["media_type"].startswith("image/") else "attachment"
    return Response(row["data"], media_type=row["media_type"], headers={
        "Content-Disposition": f"{disposition}; filename*=UTF-8''{quote(row['name'], safe='')}",
    })


@router.delete("/{thread_id}/attachments/{attachment_id}", status_code=204)
def remove_draft(thread_id: int, attachment_id: int, ctx: AppContext = Depends(get_ctx)):
    with ctx.db.tx() as c:
        removed = c.execute("DELETE FROM conversation_uploads WHERE id=? AND conversation_id=? AND turn_id IS NULL",
                            (attachment_id, thread_id)).rowcount
        if not removed:
            raise not_found("Draft attachment")
    return Response(status_code=204)
