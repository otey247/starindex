"""Read text from user-uploaded images with the bundled local OCR models."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from threading import Lock
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from rapidocr import RapidOCR

log = logging.getLogger(__name__)
_lock = Lock()
_engine: RapidOCR | None = None
_MIN_CONFIDENCE = 0.85


@dataclass(frozen=True)
class ImageText:
    name: str
    text: str


def recognize(data: bytes) -> str | None:
    """Return readable text, an empty string for no confident text, or None on engine failure."""
    global _engine
    try:
        with _lock:
            if _engine is None:
                from rapidocr import RapidOCR

                _engine = RapidOCR(params={
                    "Global.log_level": "error",
                    "EngineConfig.onnxruntime.intra_op_num_threads": 2,
                    "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                })
            result = _engine(data)
        return "\n".join(
            text for text, confidence in zip(result.txts or (), result.scores or (), strict=True)
            if confidence >= _MIN_CONFIDENCE
        )
    except Exception:
        log.warning("Local attachment OCR could not read the image.", exc_info=True)
        return None
