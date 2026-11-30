"""Does the cited passage actually say that?

A citation that resolves proves a source exists; the fact check proves figures and metadata
agree with it. Neither notices a sentence that generalises beyond its excerpt. This module
judges each cited sentence against the passages it cites with a small local entailment
(natural language inference) model, run through ONNX Runtime.

Method: the cited passages are cut into windows of a few sentences; the sentence, with its
citation marks and Markdown removed, is the hypothesis. A sentence is

* **contradicted** when some window contradicts it with high confidence and none entails it;
* **unsupported** when no window entails it at all;
* otherwise accepted.

Thresholds were set on a hand-labelled set (``eval/support_set.json``; numbers in
docs/EVALUATION.md). The model is a judge with a measurable error rate, so its findings are
reported separately from the deterministic fact check and never rewrite an answer.

Sentences that cite only metadata are skipped: those are key-value records the fact check
already verifies exactly, and an entailment model reads them poorly.
"""

from __future__ import annotations

import json
import logging
import re
import threading
from typing import TYPE_CHECKING, Any

import numpy as np

from ..api.schemas import Evidence, SupportIssue

if TYPE_CHECKING:
    from ..context import AppContext

log = logging.getLogger(__name__)

ENTAIL_MIN = 0.25           # below this in every window: unsupported
CONTRA_MIN = 0.90           # at or above this in some window, with entailment below ENTAIL_MIN: contradicted
WINDOW_CHARS = 700
MAX_WINDOWS_PER_SENTENCE = 12
MIN_WORDS = 5
SKIP_KINDS = {"metadata", "dependency", "activity"}

_CITE = re.compile(r"\[E(\d+)\]")
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[*`(])")
_LIST_MARK = re.compile(r"^\s*(?:\d+[.)]|[-*+•]|>)\s+")
_MARKUP = re.compile(r"\*\*|__|`|\[unverified\]")
_LINK = re.compile(r"\[([^\]]+)\]\([^)]+\)")
_HEDGE = re.compile(
    r"\b(not (?:documented|stated|mentioned|specified|verified|covered|clear|shown)|does not (?:say|state|mention|specify|document|cover)|"
    r"no (?:evidence|information|mention|documentation)|unknown|unclear|unverified|cannot be (?:determined|confirmed)|"
    r"the evidence does not|is not (?:known|stated))\b",
    re.IGNORECASE,
)


def split_sentences(text: str) -> list[tuple[str, list[str]]]:
    """(sentence as written, cited refs) for every prose sentence that carries a citation."""
    out: list[tuple[str, list[str]]] = []
    in_code = False
    for raw in text.split("\n"):
        line = raw.strip()
        if line.startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line or line.startswith("#") or line.startswith("|"):
            continue
        line = _LIST_MARK.sub("", line)
        prev: str | None = None            # the previous sentence on this line
        prev_cited = False
        for part in _SENT_SPLIT.split(line):
            part = part.strip()
            if not part:
                continue
            refs = list(dict.fromkeys(f"E{n}" for n in _CITE.findall(part)))
            if refs and _CITE.sub("", part).strip(" .;:,") == "" and prev is not None:
                # "Sentence. [E3]" -- the citation trails the sentence it belongs to.
                if prev_cited:
                    text_, refs_ = out[-1]
                    out[-1] = (f"{text_} {part}", list(dict.fromkeys(refs_ + refs)))
                else:
                    out.append((f"{prev} {part}", refs))
                    prev_cited = True
                continue
            if refs:
                out.append((part, refs))
            prev, prev_cited = part, bool(refs)
    return out


def hypothesis(sentence: str) -> str:
    s = _CITE.sub("", sentence)
    s = _LINK.sub(r"\1", s)
    s = _MARKUP.sub("", s)
    return re.sub(r"\s+", " ", s).strip(" :;-")


_WORD = re.compile(r"[a-z0-9][a-z0-9+#.-]*")
_STOP = frozenset("a an the of to in on for with and or is are was be it its that this as by from at can has have not no".split())


def _units(text: str) -> list[str]:
    """Sentences and list items of a passage, Markdown marks removed."""
    out: list[str] = []
    for line in text.split("\n"):
        line = line.strip().lstrip("-*#>| ").strip()
        if not line or line.startswith("```"):
            continue
        out.extend(p[i : i + WINDOW_CHARS] for p in re.split(r"(?<=[.!?])\s+", line) if p for i in range(0, len(p), WINDOW_CHARS))
    return out


def windows(text: str, size: int = WINDOW_CHARS) -> list[str]:
    """Premises cut from a passage: every sentence, every pair of neighbours, and larger blocks.

    Entailment models are trained on premises of a sentence or two; a statement is recognised far
    more reliably against the sentence that makes it than against a 700-character block. The
    blocks stay in because some statements are only true of several lines read together.
    """
    units = _units(text)
    out = list(units)
    out += [f"{a} {b}" for a, b in zip(units, units[1:], strict=False) if len(a) + len(b) < size]
    i = 0
    while i < len(units):
        cur, n, j = [], 0, i
        while j < len(units) and (not cur or n + len(units[j]) + 1 <= size):
            cur.append(units[j])
            n += len(units[j]) + 1
            j += 1
        if len(cur) > 2:
            out.append(" ".join(cur))
        if j >= len(units):
            break
        i = max(i + 1, j - 1)
    return list(dict.fromkeys(out))


def _terms(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP}


def nearest_windows(hyp: str, wins: list[str], limit: int = MAX_WINDOWS_PER_SENTENCE) -> list[str]:
    """The windows sharing most words with the sentence: the only ones that could entail or contradict it."""
    if len(wins) <= limit:
        return wins
    want = _terms(hyp)
    scored = sorted(range(len(wins)), key=lambda i: (-len(want & _terms(wins[i])) / (1 + len(wins[i]) / 400), i))
    return [wins[i] for i in sorted(scored[:limit])]


class SupportChecker:
    """Lazy holder of the entailment model. ``classify`` returns (contradiction, entailment, neutral) per pair."""

    def __init__(self, ctx: AppContext):
        self.ctx = ctx
        self._lock = threading.Lock()
        self._session: Any = None
        self._tokenizer: Any = None
        self._order: tuple[int, int, int] = (0, 1, 2)
        self._name: str | None = None
        self._failed: str | None = None

    @property
    def enabled(self) -> bool:
        return self.ctx.settings.checks.support_check

    def status(self) -> tuple[bool, str]:
        if not self.enabled:
            return False, "The claim-support check is turned off."
        if self._failed:
            return False, self._failed
        if self._session is not None:
            return True, f"{self._name} loaded"
        return True, "Loads on first use."

    def _load(self) -> bool:
        checks = self.ctx.settings.checks
        name = f"{checks.support_model}:{checks.support_model_file}"
        with self._lock:
            if self._session is not None and self._name == name:
                return True
            if self._failed and self._name == name:
                return False
            self._name, self._session = name, None
            try:
                import onnxruntime as ort
                from huggingface_hub import hf_hub_download
                from tokenizers import Tokenizer

                cache_dir = str(self.ctx.config.paths.models_dir)

                def fetch(filename: str) -> str:
                    try:
                        return hf_hub_download(checks.support_model, filename, cache_dir=cache_dir, local_files_only=True)
                    except Exception:
                        if self.ctx.settings.privacy.offline_mode:
                            raise RuntimeError("model is not downloaded and offline mode is on") from None
                        return hf_hub_download(checks.support_model, filename, cache_dir=cache_dir)

                with open(fetch("config.json"), encoding="utf-8") as fh:
                    labels = {str(v).lower(): int(k) for k, v in json.load(fh).get("id2label", {}).items()}
                self._order = (labels["contradiction"], labels["entailment"], labels["neutral"])
                tok = Tokenizer.from_file(fetch("tokenizer.json"))
                tok.enable_truncation(max_length=512)
                tok.enable_padding()
                self._tokenizer = tok
                opts = ort.SessionOptions()
                opts.log_severity_level = 3
                self._session = ort.InferenceSession(fetch(checks.support_model_file), sess_options=opts, providers=["CPUExecutionProvider"])
                self._inputs = {i.name for i in self._session.get_inputs()}
                self._failed = None
                return True
            except Exception as exc:
                self._session = None
                self._failed = f"Entailment model {checks.support_model} unavailable: {type(exc).__name__}: {str(exc)[:160]}"
                log.warning(self._failed)
                return False

    def classify(self, pairs: list[tuple[str, str]], batch_size: int = 16) -> np.ndarray | None:
        """Probabilities, one row per (premise, hypothesis): contradiction, entailment, neutral. None if unavailable."""
        if not pairs:
            return np.zeros((0, 3), dtype=np.float32)
        if not self.enabled or not self._load():
            return None
        rows: list[np.ndarray] = []
        order = sorted(range(len(pairs)), key=lambda i: len(pairs[i][0]) + len(pairs[i][1]))      # similar lengths per batch
        try:
            for start in range(0, len(order), batch_size):
                idx = order[start : start + batch_size]
                enc = self._tokenizer.encode_batch([pairs[i] for i in idx])
                feed = {"input_ids": np.array([e.ids for e in enc], dtype=np.int64), "attention_mask": np.array([e.attention_mask for e in enc], dtype=np.int64)}
                if "token_type_ids" in self._inputs:
                    feed["token_type_ids"] = np.array([e.type_ids for e in enc], dtype=np.int64)
                logits = self._session.run(None, feed)[0]
                p = np.exp(logits - logits.max(axis=1, keepdims=True))
                rows.append((p / p.sum(axis=1, keepdims=True))[:, list(self._order)])
        except Exception as exc:
            log.warning("claim-support check failed: %s", exc)
            return None
        out = np.concatenate(rows)
        return out[np.argsort(np.array(order))]


def judge(checker: Any, items: list[tuple[str, list[str]]]) -> list[tuple[float, float]] | None:
    """(best entailment, strongest contradiction) for each (hypothesis, premise windows). None if the model is unavailable."""
    pairs: list[tuple[str, str]] = []
    spans: list[tuple[int, int]] = []
    for hyp, wins in items:
        start = len(pairs)
        pairs.extend((w, hyp) for w in nearest_windows(hyp, wins))
        spans.append((start, len(pairs)))
    probs = checker.classify(pairs)
    if probs is None:
        return None
    out: list[tuple[float, float]] = []
    for a, b in spans:
        if a == b:
            out.append((0.0, 0.0))
        else:
            out.append((float(probs[a:b, 1].max()), float(probs[a:b, 0].max())))
    return out


_CLAUSE_SPLIT = re.compile(r",? and (?=[a-z])|; ")


def clauses(hyp: str) -> list[str]:
    """'X does A and does B' -> ['X does A', 'X does B']; [] when the sentence is not a simple conjunction.

    A sentence that joins two statements made in different places of a passage is entailed by
    neither place alone. Each half is judged on its own, with the subject of the first carried
    over to the second.
    """
    parts = [p.strip(" ,.") for p in _CLAUSE_SPLIT.split(hyp) if p and p.strip(" ,.")]
    if len(parts) != 2 or min(len(p.split()) for p in parts) < 2:
        return []
    first, second = parts
    subject = first.split()[0]
    if not second[0].isupper() and len(first.split()) >= 3:
        second = f"{subject} {second}"
    return [first + ".", second + "."]


def judge_sentences(checker: Any, items: list[tuple[str, list[str]]]) -> list[tuple[float, float]] | None:
    """Like ``judge``, but a conjunction that fails whole is accepted when both halves are entailed."""
    scores = judge(checker, items)
    if scores is None:
        return None
    retry = [(i, c) for i, ((hyp, _), (entail, _)) in enumerate(zip(items, scores, strict=True)) if entail < ENTAIL_MIN for c in [clauses(hyp)] if c]
    if retry:
        parts = judge(checker, [(c, items[i][1]) for i, cs in retry for c in cs])
        if parts is not None:
            for n, (i, _) in enumerate(retry):
                a, b = parts[2 * n], parts[2 * n + 1]
                if min(a[0], b[0]) >= ENTAIL_MIN:
                    scores[i] = (min(a[0], b[0]), max(a[1], b[1]))
    return scores


def verdict(entail: float, contra: float) -> str:
    if entail >= ENTAIL_MIN:
        return "supported"
    return "contradicted" if contra >= CONTRA_MIN else "unsupported"


def check_support(ctx: AppContext, text: str, evidence: list[Evidence]) -> dict[str, Any]:
    """Report fields: ``support_check`` (passed | issues | not_run), ``support_issues``, ``support_checked``."""
    not_run = {"support_check": "not_run", "support_issues": [], "support_checked": 0}
    checker = ctx.support
    if not text.strip() or not evidence or not checker.enabled:
        return not_run
    by_ref = {e.ref: e for e in evidence}
    work: list[tuple[str, list[str], str, list[str]]] = []          # sentence, refs, hypothesis, windows
    for sentence, refs in split_sentences(text):
        cited = [by_ref[r] for r in refs if r in by_ref and by_ref[r].kind not in SKIP_KINDS]
        hyp = hypothesis(sentence)
        if not cited or len(hyp.split()) < MIN_WORDS or _HEDGE.search(hyp):
            continue
        wins: list[str] = []
        for ev in cited:
            wins.extend(windows(ev.text))
        work.append((sentence, [e.ref for e in cited], hyp, wins))
        if len(work) >= ctx.settings.checks.support_max_sentences:
            break
    if not work:
        return {**not_run, "support_check": "passed"} if checker.status()[0] else not_run
    scores = judge_sentences(checker, [(hyp, wins) for _, _, hyp, wins in work])
    if scores is None:
        # Enabled but the model could not be loaded: say so, do not look like a pass.
        return {**not_run, "support_note": checker.status()[1]}
    issues: list[SupportIssue] = []
    for (sentence, refs, _hyp, _), (entail, contra) in zip(work, scores, strict=True):
        v = verdict(entail, contra)
        if v == "supported":
            continue
        cites = " ".join(f"[{r}]" for r in refs)
        detail = (
            f"The cited passage {cites} appears to say the opposite." if v == "contradicted"
            else f"The cited passage {cites} does not state this; it may be an inference or come from the model's own knowledge."
        )
        issues.append(SupportIssue(verdict=v, claim=sentence[:400], detail=detail, evidence_refs=refs, entailment=round(entail, 3), contradiction=round(contra, 3)))  # type: ignore[arg-type]
    return {"support_check": "issues" if issues else "passed", "support_issues": [i.model_dump() for i in issues], "support_checked": len(work)}


def support_warning(data: dict[str, Any]) -> list[str]:
    issues = data.get("support_issues") or []
    if not issues:
        return []
    contradicted = sum(1 for i in issues if i["verdict"] == "contradicted")
    n = len(issues)
    extra = f" ({contradicted} contradicted)" if contradicted else ""
    return [f"{n} cited statement{'s' if n != 1 else ''} of {data.get('support_checked', n)} checked {'are' if n != 1 else 'is'} not backed by the cited passage{extra}."]
