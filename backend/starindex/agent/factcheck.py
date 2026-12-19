"""Deterministic fact checking of generated answers.

A citation that resolves only proves that a source exists, not that the sentence agrees with
it. Models restate numbers wrongly (2,820 forks becomes 28,200) and reverse comparisons even
when the right values sit in the cited evidence. Everything that can be checked mechanically
is therefore checked in code:

* numbers       every figure in the answer must occur in the evidence (rounded forms allowed);
* comparisons   "A exceeds B", "X has more stars than Y", "the most stars" must hold for the
                numbers written and for the repository metadata in the database;
* licenses      a license attributed to a repository must be the detected one;
* dates         ISO dates must occur in the evidence;
* maintenance   "archived" / "actively maintained" must match the repository's state.

The same module produces the authoritative facts (table and orderings) that prompts tell the
model to copy from, and that the interface renders from the database instead of from model text.
Issues are reported, never silently repaired.
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any

from ..api.schemas import Evidence, FactIssue, RepoFact
from ..library.repos import maintenance_status
from .compare import license_family

if TYPE_CHECKING:
    from ..context import AppContext
    from ..library.image_text import ImageText

_NUM = re.compile(r"(?<![\w.,/#-])(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(\s?(?:[kKmM]|million|thousand)\b|\s?%)?(?![\w/]|\.\d|-\d)")
_CITE = re.compile(r"\[E(\d+)\]")
_ISO_DATE = re.compile(r"\b(20\d{2}-\d{2}-\d{2})\b")
_STRIP = re.compile(r"`[^`]*`|https?://\S+|\[E\d+\]|\[unverified\]|\bL\d+(?:[-–]L?\d+)?\b|\b[0-9a-f]{7,40}\b")
_PORT_IN_URL = re.compile(r"\b(?:https?|wss?)://(?:\[[^\]\s]+\]|[\w.-]+):(\d{1,5})(?!\w)", re.IGNORECASE)
_PORT_PREFIX = r"\bports?(?:\s+number)?(?:\s+(?:is|of))?\s*[:=#]?\s*[`*_]*"
_PORT_SUFFIX = r"[`*_]*\s+(?:(?:as|is)\s+(?:its|the)\s+)?(?:documented\s+)?(?:default\s+)?(?:URL\s+)?ports?\b"
_LABELED_PORTS = (
    re.compile(rf"{_PORT_PREFIX}(\d{{1,5}})(?![\w,])", re.IGNORECASE),
    re.compile(rf"(?<![\w,])(\d{{1,5}}){_PORT_SUFFIX}", re.IGNORECASE),
)
_PORT_BEFORE = re.compile(rf"{_PORT_PREFIX}$", re.IGNORECASE)
_PORT_AFTER = re.compile(rf"^{_PORT_SUFFIX}", re.IGNORECASE)
_SOURCE_BOUNDARY = re.compile(
    r";|\b(?:but|while|whereas)\b|,?\s+and\s+(?=(?:the\s+)?(?:readme|docs?|diagram|image|screenshot|photo|attachment)\b)",
    re.IGNORECASE,
)
_IMAGE_SOURCE = re.compile(r"\b(?:image|diagram|screenshot|photo|sketch|picture|attachment)\b", re.IGNORECASE)
_REPO_SOURCE = re.compile(r"\b(?:readme|docs|documentation|documented default)\b", re.IGNORECASE)
_LIST_MARK = re.compile(r"^\s*(?:\d+[.)]|[-*+•]|#{1,6})\s+")
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[*`])")
_METRICS = {"stars": "stars", "star": "stars", "stargazers": "stars", "forks": "forks", "fork": "forks", "open issues": "open_issues", "issues": "open_issues"}
_MORE = r"(?:more|higher|greater|larger|bigger)"
_LESS = r"(?:fewer|less|lower|smaller)"
_GT_WORDS = re.compile(r"\b(exceed(?:s|ed|ing)?|surpass(?:es|ed|ing)?|outnumber(?:s|ed)?|more than|greater than|higher than|ahead of|above)\b", re.IGNORECASE)
_LT_WORDS = re.compile(r"\b(fewer than|less than|lower than|behind|below|trail(?:s|ed|ing)?)\b", re.IGNORECASE)
_LICENSES = {
    "mit": "MIT", "apache-2.0": "Apache-2.0", "apache 2.0": "Apache-2.0", "apache2": "Apache-2.0", "apache license": "Apache-2.0",
    "gpl-3.0": "GPL-3.0", "gplv3": "GPL-3.0", "gpl-2.0": "GPL-2.0", "gplv2": "GPL-2.0", "agpl-3.0": "AGPL-3.0", "agplv3": "AGPL-3.0", "agpl": "AGPL-3.0",
    "lgpl-3.0": "LGPL-3.0", "lgpl-2.1": "LGPL-2.1", "bsd-3-clause": "BSD-3-Clause", "bsd 3-clause": "BSD-3-Clause", "bsd-2-clause": "BSD-2-Clause",
    "mpl-2.0": "MPL-2.0", "isc": "ISC", "unlicense": "Unlicense", "cc0-1.0": "CC0-1.0", "busl-1.1": "BUSL-1.1", "elastic-2.0": "Elastic-2.0",
}
_LICENSE_RE = re.compile(r"(?<![\w-])(" + "|".join(sorted((re.escape(k) for k in _LICENSES), key=len, reverse=True)) + r")(?![\w.-])", re.IGNORECASE)
_LICENSE_CONTEXT = re.compile(r"licen[sc]e", re.IGNORECASE)


def _value(number: str, suffix: str | None) -> tuple[float, bool]:
    """(value, approximate). '35.6k' -> (35600.0, True)."""
    v = float(number.replace(",", ""))
    s = (suffix or "").strip().lower()
    if s in ("k", "thousand"):
        return v * 1_000, True
    if s in ("m", "million"):
        return v * 1_000_000, True
    return v, False


def _numbers(text: str) -> list[tuple[float, bool, str, int]]:
    out = []
    for m in _NUM.finditer(text):
        if (m.group(2) or "").strip() == "%":
            continue                                   # percentages are compared as plain numbers below
        value, approx = _value(m.group(1), m.group(2))
        out.append((value, approx, m.group(0).strip(), m.start()))
    return out


def _evidence_values(text: str) -> set[float]:
    values: set[float] = set()
    for m in _NUM.finditer(text):
        v, _ = _value(m.group(1), m.group(2) if (m.group(2) or "").strip() != "%" else None)
        values.add(v)
    return values | _port_values(text)


def _port_values(text: str) -> set[float]:
    return {float(match.group(1)) for pattern in (_PORT_IN_URL, *_LABELED_PORTS) for match in pattern.finditer(text)}


def _claim_text(sentence: str, image_names: set[str]) -> str:
    def keep_claim(match: re.Match[str]) -> str:
        value = match.group(0)
        content = value.strip("`")
        if value.startswith("`") and (content.lower() in image_names or _NUM.fullmatch(content)):
            return content
        if port := _PORT_IN_URL.match(content):
            return f" port {port.group(1)} "
        return " "

    return _STRIP.sub(keep_claim, sentence)


def _clause_at(text: str, position: int) -> tuple[str, int]:
    start = 0
    for boundary in _SOURCE_BOUNDARY.finditer(text):
        if boundary.start() > position:
            return text[start:boundary.start()], position - start
        start = boundary.end()
    return text[start:], position - start


def _supported(value: float, approx: bool, raw: str, pool: set[float]) -> bool:
    if value in pool:
        return True
    digits = raw.replace(",", "").split(".")[0].rstrip("kKmM ")
    rounded = approx or (len(digits) >= 3 and digits.rstrip("0") != digits and len(digits.rstrip("0")) <= 3)
    if rounded:                                        # "about 35k", "46,000": allow rounding of a real figure
        return any(e and abs(value - e) / e <= 0.05 for e in pool if e >= 100)
    return False


def _units(text: str) -> list[tuple[str, str]]:
    """(sentence, enclosing line) pairs. Citations may sit at the end of a multi-sentence bullet."""
    out = []
    in_code = False
    for line in text.split("\n"):
        if line.strip().startswith("```"):
            in_code = not in_code
            continue
        if in_code or not line.strip() or set(line.strip()) <= set("|-: "):
            continue
        body = _LIST_MARK.sub("", line)
        for sentence in _SENT_SPLIT.split(body):
            if sentence.strip():
                out.append((sentence.strip(), line))
    return out


def repo_facts(ctx: AppContext, repo_ids: list[int]) -> list[RepoFact]:
    """Metadata straight from the database, in the order given."""
    if not repo_ids:
        return []
    rows = {
        r["id"]: r
        for r in ctx.db.all(
            f"SELECT id, full_name, html_url, stars, forks, open_issues, license_spdx, language, pushed_at, created_at, is_archived, is_fork "
            f"FROM repos WHERE id IN ({','.join(str(int(i)) for i in repo_ids)})"
        )
    }
    return [
        RepoFact(
            repo_id=i, full_name=r["full_name"], html_url=r["html_url"], stars=r["stars"], forks=r["forks"], open_issues=r["open_issues"],
            license=r["license_spdx"], license_family=license_family(r["license_spdx"]), language=r["language"],
            pushed_at=r["pushed_at"], created_at=r["created_at"], archived=bool(r["is_archived"]), fork=bool(r["is_fork"]),
            maintenance=maintenance_status(r["pushed_at"], bool(r["is_archived"])),
        )
        for i in repo_ids if (r := rows.get(i))
    ]


def facts_block(facts: list[RepoFact]) -> str:
    """Prompt block: the only place a model may take metadata figures and orderings from."""
    if not facts:
        return ""
    lines = [
        "Repository facts (authoritative, computed from GitHub metadata by StarIndex):",
        "| repository | stars | forks | open issues | license | last push | status |",
        "|---|---|---|---|---|---|---|",
    ]
    for f in facts:
        lines.append(
            f"| {f.full_name} | {f.stars:,} | {f.forks:,} | {f.open_issues:,} | {f.license or 'none detected'} | "
            f"{(f.pushed_at or 'unknown')[:10]} | {f.maintenance}{', archived' if f.archived else ''} |"
        )
    if len(facts) > 1:
        by_stars = sorted(facts, key=lambda f: f.stars, reverse=True)
        lines.append("Stars, highest first: " + " > ".join(f"{f.full_name} ({f.stars:,})" for f in by_stars))
        by_forks = sorted(facts, key=lambda f: f.forks, reverse=True)
        lines.append("Forks, highest first: " + " > ".join(f"{f.full_name} ({f.forks:,})" for f in by_forks))
        pushed = sorted((f for f in facts if f.pushed_at), key=lambda f: f.pushed_at or "", reverse=True)
        if pushed:
            lines.append("Most recently pushed first: " + ", ".join(f"{f.full_name} ({(f.pushed_at or '')[:10]})" for f in pushed))
    return "\n".join(lines)


FACTS_RULE = (
    "For stars, forks, issue counts, licenses, dates and maintenance status, copy values only from the "
    "'Repository facts' block, digit for digit. Do not calculate, estimate or round them, and when you compare "
    "repositories use the orderings given there."
)


def check_facts(
    ctx: AppContext, text: str, evidence: list[Evidence], *, image_texts: list[ImageText] | None = None,
) -> list[FactIssue]:
    if not text.strip() or not (evidence or image_texts):
        return []
    images = image_texts or []
    image_names = {image.name.lower() for image in images}
    by_ref = {e.ref: e for e in evidence}
    pool_all: set[float] = set()
    pool_by_ref: dict[str, set[float]] = {}
    ports_by_ref: dict[str, set[float]] = {}
    dates_all: set[str] = set()
    for e in evidence:
        vals = _evidence_values(e.text)
        pool_by_ref[e.ref] = vals
        ports_by_ref[e.ref] = _port_values(e.text)
        pool_all |= vals
        dates_all |= set(_ISO_DATE.findall(e.text))
    repo_ids = list(dict.fromkeys(e.repo_id for e in evidence))
    facts = {f.full_name.lower(): f for f in repo_facts(ctx, repo_ids)}
    for f in facts.values():                            # the facts block shown to the model is evidence too
        pool_all |= {float(f.stars), float(f.forks), float(f.open_issues)}
        for d in (f.pushed_at, f.created_at):
            if d:
                dates_all.add(d[:10])
    short = {}
    for full in facts:
        name = full.split("/", 1)[1]
        short[name] = None if name in short else full   # ambiguous short names are not used
    issues: list[FactIssue] = []
    seen: set[tuple[str, str]] = set()

    def add(kind: str, claim: str, detail: str, refs: list[str]) -> None:
        key = (kind, detail)
        if key not in seen:
            seen.add(key)
            issues.append(FactIssue(kind=kind, claim=claim[:400], detail=detail, evidence_refs=refs))  # type: ignore[arg-type]

    def mentioned(unit: str) -> list[tuple[int, RepoFact]]:
        low = unit.lower()
        found: dict[str, int] = {}
        for full in facts:
            pos = low.find(full)
            if pos != -1:
                found[full] = pos
        for name, full in short.items():
            if full and full not in found and len(name) >= 3:
                m = re.search(rf"(?<![\w/-]){re.escape(name)}(?![\w-])", low)
                if m:
                    found[full] = m.start()
        return sorted(((pos, facts[full]) for full, pos in found.items()), key=lambda t: t[0])

    for sentence, line in _units(text):
        refs = [f"E{n}" for n in _CITE.findall(sentence)] or [f"E{n}" for n in _CITE.findall(line)]
        refs = [r for r in dict.fromkeys(refs) if r in by_ref]
        clean = _claim_text(sentence, image_names)
        nums = _numbers(clean)
        repos = mentioned(clean)

        # -- numbers must exist in the evidence -------------------------------------------
        number_pool = set().union(*(pool_by_ref[r] for r in refs)) if refs else pool_all
        port_pool = set().union(*(ports_by_ref[r] for r in (refs or by_ref)))
        for value, approx, raw, pos in nums:
            clause, local_pos = _clause_at(clean, pos)
            is_port = bool(_PORT_BEFORE.search(clause[:local_pos]) or _PORT_AFTER.match(clause[local_pos + len(raw):]))
            if not is_port and ((value < 10 and not approx) or (1990 <= value <= 2100 and value.is_integer() and "," not in raw)):
                continue                               # small prose counts and bare years
            if images and not _REPO_SOURCE.search(clause):
                named = [image for image in images if image.name.lower() in clause.lower()]
                if named or _IMAGE_SOURCE.search(clause):
                    candidates = named or (images if len(images) == 1 else [])
                    if len(candidates) > 1 or not candidates:
                        add("number", sentence, f"Name one attached image so the figure {raw} can be checked.", [])
                    elif not any(value in (_port_values(image.text) if is_port else _evidence_values(image.text))
                                 for image in candidates):
                        add("number", sentence, f"The figure {raw} could not be verified in the readable text of {candidates[0].name}.", [])
                    continue
            metric_window = clean[max(0, pos - 40):pos + len(raw) + 40].lower()
            metric = next((field for word, field in _METRICS.items() if re.search(rf"\b{word}\b", metric_window)), None)
            metadata_pool = {
                float(getattr(f, metric)) for _, f in repos
                if not refs or any(by_ref[r].repo_id == f.repo_id for r in refs)
            } if metric else set()
            if is_port and value in port_pool:
                continue
            if not is_port and _supported(value, approx, raw, number_pool | metadata_pool):
                continue
            where = f"cited {', '.join(refs)}" if refs else "no citation on this statement"
            actual = ""
            if metric and len(repos) == 1:
                fact = repos[0][1]
                actual = f" {fact.full_name} has {getattr(fact, metric):,} {metric.replace('_', ' ')}."
            add("number", sentence, f"The figure {raw} does not appear in the evidence ({where}).{actual}", refs)

        # -- comparisons between two written numbers --------------------------------------
        if len(nums) >= 2:
            for a, b in zip(nums, nums[1:], strict=False):
                between = clean[a[3] : b[3]]
                gt, lt = _GT_WORDS.search(between), _LT_WORDS.search(between)
                if gt and not lt and not a[0] > b[0]:
                    add("comparison", sentence, f"Says {a[2]} {gt.group(1).lower()} {b[2]}, but {a[2]} is not larger.", refs)
                elif lt and not gt and not a[0] < b[0]:
                    add("comparison", sentence, f"Says {a[2]} is {lt.group(1).lower()} {b[2]}, but {a[2]} is not smaller.", refs)

        low = clean.lower()
        metric = next((col for word, col in _METRICS.items() if re.search(rf"\b{word}\b", low)), None)
        if metric is None and re.search(r"\b(popular|starred)\b", low):
            metric = "stars"

        # -- comparisons between two repositories -----------------------------------------
        if metric and len(repos) >= 2:
            (pa, fa), (pb, fb) = repos[0], repos[1]
            span = low[pa:pb]
            va, vb = getattr(fa, metric), getattr(fb, metric)
            label = metric.replace("_", " ")
            says_more = re.search(rf"\b{_MORE}\b", span) or _GT_WORDS.search(span) or re.search(r"\bmore popular\b", span)
            says_less = re.search(rf"\b{_LESS}\b", span) or _LT_WORDS.search(span) or re.search(r"\bless popular\b", span)
            if "than" in span or _GT_WORDS.search(span) or _LT_WORDS.search(span):
                if says_more and not says_less and not va > vb:
                    add("comparison", sentence, f"{fa.full_name} has {va:,} {label} and {fb.full_name} has {vb:,}; the statement has them the wrong way round.", refs)
                elif says_less and not says_more and not va < vb:
                    add("comparison", sentence, f"{fa.full_name} has {va:,} {label} and {fb.full_name} has {vb:,}; the statement has them the wrong way round.", refs)

        # -- superlatives -----------------------------------------------------------------
        if metric and repos and re.search(r"\b(the most|most popular|highest|largest number of|leads?)\b", low) and len(facts) > 1:
            subject = repos[0][1]
            top = max(facts.values(), key=lambda f: getattr(f, metric))
            if getattr(top, metric) > getattr(subject, metric) and (len(repos) == 1 or top.full_name.lower() in {f.full_name.lower() for _, f in repos}):
                add("comparison", sentence, f"{top.full_name} has more {metric.replace('_', ' ')} ({getattr(top, metric):,}) than {subject.full_name} ({getattr(subject, metric):,}).", refs)

        # -- license, maintenance: only when the statement is about exactly one repository --
        if len(repos) == 1:
            fact = repos[0][1]
            if _LICENSE_CONTEXT.search(low):
                named = {_LICENSES[m.group(1).lower()] for m in _LICENSE_RE.finditer(clean)}
                actual = (fact.license or "").removesuffix("-only").removesuffix("-or-later")
                if named and actual and actual != "Other" and not any(n.lower() == actual.lower() for n in named):
                    add("license", sentence, f"{fact.full_name} is detected as {fact.license}, not {', '.join(sorted(named))}.", refs)
                elif named and not fact.license:
                    add("license", sentence, f"No license is detected for {fact.full_name}; the statement names {', '.join(sorted(named))}.", refs)
            negated = re.search(r"\b(not|no longer|isn't|is not|never)\s+(?:been\s+)?(archived|maintained)", low)
            if re.search(r"\barchived\b", low) and not negated and not fact.archived and not re.search(r"archived:\s*no", low):
                add("maintenance", sentence, f"{fact.full_name} is not archived on GitHub.", refs)
            if re.search(r"\b(actively maintained|active maintenance|under active development|actively developed)\b", low) and not negated and fact.maintenance in ("stale", "archived"):
                add("maintenance", sentence, f"{fact.full_name} is {fact.maintenance}: last push {(fact.pushed_at or 'unknown')[:10]}.", refs)

        # -- dates ------------------------------------------------------------------------
        for date in _ISO_DATE.findall(clean):
            if date not in dates_all:
                add("date", sentence, f"The date {date} does not appear in the evidence.", refs)
    return issues[:40]


def issue_warning(issues: list[Any]) -> list[str]:
    if not issues:
        return []
    n = len(issues)
    if n == 1:
        return ["1 statement conflicts with the indexed data or contains a figure that is not in the evidence. See the fact check."]
    return [f"{n} statements conflict with the indexed data or contain figures that are not in the evidence. See the fact check."]
