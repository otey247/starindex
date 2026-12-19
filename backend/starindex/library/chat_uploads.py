"""Validate uploads and build bounded evidence for a chat turn."""

from __future__ import annotations

import base64
import re
from io import BytesIO
from pathlib import PurePath

from PIL import Image
from pypdf import PdfReader

from ..agent.safety import wrap_untrusted
from ..api.deps import ApiError, not_found
from ..api.schemas import ConversationAttachment
from ..db import Database
from .image_text import ImageText, recognize

MAX_UPLOAD_BYTES = 5 * 1024 * 1024
MAX_ATTACHMENTS = 4
MAX_EXCERPT = 24_000
MAX_PDF_PAGES = 20
IMAGE_FORMATS = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp"}
TEXT_EXTENSIONS = {
    ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".xml", ".html",
    ".toml", ".ini", ".log", ".py", ".js", ".jsx", ".ts", ".tsx", ".css", ".rs", ".go", ".java",
    ".rb", ".sh", ".ps1", ".sql", ".c", ".cpp", ".h", ".cs", ".diff", ".patch", ".rst",
}
METADATA = "id, turn_id, name, media_type, size, truncated"


def summarize(row) -> ConversationAttachment:
    return ConversationAttachment.model_validate(dict(row))


def parse_upload(name: str, data: bytes, content_type: str) -> tuple[str, str, str | None, bool]:
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r"[\x00-\x1f\x7f]", "", name).strip()[:200] or "Attachment"
    ext = PurePath(name).suffix.lower()
    if not data or len(data) > MAX_UPLOAD_BYTES:
        raise ApiError(413, "validation", "Choose a non-empty file up to 5 MB.")
    if ext in {".png", ".jpg", ".jpeg", ".webp"} or content_type in IMAGE_FORMATS.values():
        try:
            with Image.open(BytesIO(data)) as image:
                if image.format not in IMAGE_FORMATS or image.width * image.height > 16_000_000 or getattr(image, "is_animated", False):
                    raise ValueError("unsupported image")
                media = IMAGE_FORMATS[image.format]
                image.verify()
        except (OSError, ValueError, Image.DecompressionBombError) as exc:
            raise ApiError(422, "validation", "Choose a valid PNG, JPEG, or WebP image under 16 megapixels.") from exc
        return name, media, None, False
    if ext == ".pdf" or content_type == "application/pdf":
        try:
            pdf = PdfReader(BytesIO(data))
            if pdf.is_encrypted:
                raise ValueError("encrypted PDF")
            parts: list[str] = []
            remaining = MAX_EXCERPT + 1
            page_count = len(pdf.pages)
            for page in pdf.pages[:MAX_PDF_PAGES]:
                contents = page.get_contents()
                if contents is not None and len(contents.get_data()) > 2_000_000:
                    raise ValueError("expanded PDF page is too large")
                part = page.extract_text()[:remaining]
                parts.append(part)
                remaining -= len(part)
                if remaining <= 0:
                    break
            text = "\n".join(parts).strip()
        except Exception as exc:
            raise ApiError(422, "validation", "Choose a readable, unencrypted PDF.") from exc
        if not text:
            raise ApiError(422, "validation", "This PDF has no readable text. Attach a screenshot for an image-capable model.")
        return name, "application/pdf", text[:MAX_EXCERPT], len(text) > MAX_EXCERPT or page_count > MAX_PDF_PAGES
    if ext not in TEXT_EXTENSIONS and not content_type.startswith("text/"):
        raise ApiError(415, "validation", "Supported attachments are PDF, UTF-8 text and code, PNG, JPEG, and WebP.")
    try:
        text = data.decode("utf-8-sig").strip()
        if not text or "\x00" in text:
            raise ValueError("empty or binary file")
    except ValueError as exc:
        raise ApiError(422, "validation", "Choose a non-empty UTF-8 text file.") from exc
    return name, "text/plain", text[:MAX_EXCERPT], len(text) > MAX_EXCERPT


def store(db: Database, thread_id: int, name: str, data: bytes, content_type: str) -> ConversationAttachment:
    name, media, excerpt, truncated = parse_upload(name, data, content_type)
    with db.tx() as c:
        if c.execute("SELECT 1 FROM conversations WHERE id=?", (thread_id,)).fetchone() is None:
            raise not_found("Conversation")
        pending = c.execute(
            "SELECT count(*) FROM conversation_uploads WHERE conversation_id=? AND turn_id IS NULL", (thread_id,),
        ).fetchone()[0]
        if pending >= MAX_ATTACHMENTS:
            raise ApiError(422, "validation", "Attach up to four files per message.")
        upload_id = c.execute(
            "INSERT INTO conversation_uploads(conversation_id,name,media_type,size,data,excerpt,truncated) VALUES (?,?,?,?,?,?,?)",
            (thread_id, name, media, len(data), data, excerpt, int(truncated)),
        ).lastrowid
    return ConversationAttachment(id=int(upload_id), name=name, media_type=media, size=len(data), truncated=truncated)


def prompt(db: Database, thread_id: int, turn_id: int) -> tuple[str, list[str], list[ImageText]]:
    texts = db.all(
        "SELECT name, excerpt, truncated FROM conversation_uploads WHERE conversation_id=? AND turn_id<=? "
        "AND media_type NOT LIKE 'image/%' AND excerpt IS NOT NULL ORDER BY turn_id DESC,id LIMIT ?",
        (thread_id, turn_id, MAX_ATTACHMENTS),
    )
    images = db.all(
        "SELECT id, name, media_type, data, excerpt FROM conversation_uploads WHERE conversation_id=? AND turn_id<=? "
        "AND media_type LIKE 'image/%' ORDER BY turn_id DESC,id LIMIT ?", (thread_id, turn_id, MAX_ATTACHMENTS),
    )
    limit = MAX_EXCERPT // max(len(texts), 1)
    blocks = [wrap_untrusted(row["excerpt"][:limit], label="attachment", attrs={
        "name": row["name"], "excerpt": "yes" if row["truncated"] or len(row["excerpt"]) > limit else "no",
    }) for row in texts]
    readings = []
    for i, row in enumerate(images, start=1):
        blocks.append(wrap_untrusted(f"Image {i}", label="attachment", attrs={"name": row["name"]}))
        text = row["excerpt"]
        if text is None and (read := recognize(row["data"])) is not None:
            text = read[:MAX_EXCERPT]
            db.execute("UPDATE conversation_uploads SET excerpt=? WHERE id=? AND excerpt IS NULL", (text, row["id"]))
        readings.append(ImageText(row["name"], text or ""))
    return "\n\n".join(blocks), [
        f"data:{row['media_type']};base64,{base64.b64encode(row['data']).decode('ascii')}" for row in images
    ], readings
