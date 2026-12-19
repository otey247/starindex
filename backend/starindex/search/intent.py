"""Turn common natural-language requirements into retrieval and ranking signals."""

from __future__ import annotations

import re
from dataclasses import dataclass

_NO_HOSTED_SERVICE = re.compile(
    r"\b(?:without\s+(?:(?:relying|depending)\s+on\s+|(?:requiring|using)\s+)?|"
    r"no\s+|(?:does|do)\s+not\s+(?:require|use)\s+)"
    r"(?:(?:a|an|any)\s+)?(?:hosted|cloud|managed)\s+(?:services?|providers?|apis?|accounts?)\b",
    re.IGNORECASE,
)
_ALTERNATIVE = re.compile(r"\b(?:alternatives?|replacements?|substitutes?)\s+(?:to|for)\b", re.IGNORECASE)
_REPLACEMENT_CLAIM = re.compile(r"\b(?:alternatives?|replacements?|substitutes?)\s+(?:to|for)\s*$", re.IGNORECASE)
_GATEWAY_PRODUCTS = (
    re.compile(r"\b(?:microsoft[\s/-]+)?azure[\s/-]+(?:api[\s/-]+management|apim)\b", re.IGNORECASE),
    re.compile(r"\b(?:aws|amazon)[\s/-]+api[\s/-]+gateway\b", re.IGNORECASE),
)
_GATEWAY = re.compile(r"\b(?:api gateway|api management (?:platform|gateway)|gateway for apis)\b", re.IGNORECASE)
_LOCAL = re.compile(
    r"\b(?:self[- ]host(?:ed|ing)?|local[- ]first|on[- ]prem(?:ises?)?|fully offline|"
    r"(?:runs?|running|works?|working|deploy(?:s|ed|ing)?)\s+(?:entirely\s+)?(?:locally|offline|on your own (?:machine|server))|"
    r"(?:no\s+|without\s+(?:any\s+)?)(?:cloud service|network access|internet (?:access|connection)|external server))\b",
    re.IGNORECASE,
)
_EMBEDDED_SEARCH = re.compile(r"\b(?:in[- ]process|embedded (?:vector )?(?:database|search (?:engine|library))|serverless library)\b", re.IGNORECASE)
_HOSTED_DEPENDENCY = re.compile(
    r"\b(?:azure (?:openai|(?:ai|cognitive) search)|(?:aws|amazon) (?:bedrock|opensearch)|"
    r"google (?:cloud|vertex ai)|(?:cloud|hosted)[ -]only|requires? (?:a |an )?(?:cloud account|hosted service))\b",
    re.IGNORECASE,
)
_SEARCH_ENGINE = re.compile(r"\b(?:vector database|vector search engine|search engine|vector search library)\b", re.IGNORECASE)
_LOCAL_INSTALL = re.compile(r"\b(?:docker (?:run|compose)|pip install|npm install|cargo install)\b", re.IGNORECASE)
_SEMANTIC_SEARCH = re.compile(r"\b(?:semantic search|vector search|similarity search)\b", re.IGNORECASE)
_DEPRECATED = re.compile(r"^[^\w]*(?:deprecated|archived)\b", re.IGNORECASE)


@dataclass(frozen=True)
class SearchIntent:
    text: str
    self_hosted: bool
    replace_gateway: re.Pattern[str] | None
    quoted_target: str | None

    def rank(self, full_name: str, description: str, topics: str, readme: str) -> int:
        """Prefer positive evidence and demote clearly conflicting repository descriptions."""
        if _DEPRECATED.match(description):
            return -1
        name = full_name.replace("-", " ").replace("_", " ")
        identity = f"{name}\n{description}\n{topics}"
        evidence = f"{identity}\n{readme}"
        score = 0
        if self.replace_gateway:
            replacement = False
            primary = f"{name}\n{description}"
            for mention in self.replace_gateway.finditer(primary):
                if not _REPLACEMENT_CLAIM.search(primary[:mention.start()]):
                    return -3
                replacement = True
            if replacement or _GATEWAY.search(identity):
                score += 1
        if self.self_hosted:
            if _LOCAL.search(identity) or _EMBEDDED_SEARCH.search(identity):
                score += 2
            elif _HOSTED_DEPENDENCY.search(identity) or _HOSTED_DEPENDENCY.search(readme[:500]):
                score -= 2
            elif _LOCAL.search(evidence) or (_SEARCH_ENGINE.search(identity) and _LOCAL_INSTALL.search(readme)):
                score += 1
        return score


def _mask_quotes(text: str) -> str:
    return re.sub(r'"[^"]*"', lambda match: " " * len(match[0]), text)


def search_intent(text: str) -> SearchIntent | None:
    alternative = _ALTERNATIVE.search(_mask_quotes(text))
    product = None
    quoted_target = None
    if alternative:
        target = text[alternative.end():].lstrip()
        target_start = len(text) - len(target)
        for pattern in _GATEWAY_PRODUCTS:
            match = pattern.match(target.lstrip('"'))
            if match:
                product = pattern
                if target.startswith('"') and target[1 + match.end():].startswith('"'):
                    quoted_target = match[0]
                # Keep other requirements in the question, such as a deployment platform.
                end = target_start + match.end() + (2 if quoted_target else 0)
                text = (text[:alternative.start()] + "API gateway with routing, rate limiting and developer portal"
                        + text[end:])
                break
    local = _NO_HOSTED_SERVICE.search(_mask_quotes(text))
    if local:
        text = (text[:local.start()] + text[local.end():]).strip(" ?.,")
        text = f"self-hosted local {text}"
        if _SEMANTIC_SEARCH.search(text):
            text += " vector database similarity search engine"
    if not product and not local:
        return None
    return SearchIntent(text, bool(local), product, quoted_target)
