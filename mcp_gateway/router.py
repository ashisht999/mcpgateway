"""Dynamic capability-based tool resolution.

Instead of hardcoding tool names, an agent describes what it needs and the
router scores every registered tool against that description. Scoring blends
three signals into a 0..1 score:

  * required capabilities — a hard filter; tools missing any are excluded.
  * preferred capabilities — soft tag overlap.
  * description match      — token (Jaccard) overlap with the tool's text.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field

from .models import ToolSpec
from .registry import ToolRegistry
from .semantic import SemanticIndex

# Common words carry no routing signal; dropping them sharpens token overlap.
_STOPWORDS = frozenset(
    {
        "the", "a", "an", "to", "of", "for", "and", "or", "in", "on", "with",
        "that", "this", "is", "are", "be", "need", "want", "get", "give", "me",
        "my", "it", "as", "by", "from", "can", "you", "please", "tool", "use",
    }
)
_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Weight each scoring signal. The weights sum to 1.0.
_W_REQUIRED = 0.3
_W_PREFERRED = 0.4
_W_DESCRIPTION = 0.3


def _tokenize(text: str) -> set[str]:
    return {
        token
        for token in _TOKEN_RE.findall(text.lower())
        if token not in _STOPWORDS and len(token) > 1
    }


class CapabilityQuery(BaseModel):
    """An agent's description of the tool it is looking for."""

    description: str = Field(default="", max_length=2000)
    required_capabilities: list[str] = Field(default_factory=list)
    preferred_capabilities: list[str] = Field(default_factory=list)
    limit: int = Field(default=5, ge=1, le=50)


class ResolutionMatch(BaseModel):
    """A single scored candidate returned by the router."""

    tool: ToolSpec
    score: float
    reason: str


class CapabilityRouter:
    """Resolves capability queries against the live registry."""

    def __init__(self, registry: ToolRegistry, semantic: SemanticIndex | None = None) -> None:
        self._registry = registry
        self._semantic = semantic

    def resolve(
        self, query: CapabilityQuery, query_embedding: list[float] | None = None
    ) -> list[ResolutionMatch]:
        """Rank tools against a query.

        When ``query_embedding`` (a unit vector for ``query.description``) is
        supplied and a tool has been embedded, the description signal is scored
        by cosine similarity; otherwise it falls back to token overlap.
        """
        required = {c.strip().lower() for c in query.required_capabilities if c.strip()}
        preferred = {c.strip().lower() for c in query.preferred_capabilities if c.strip()}
        query_tokens = _tokenize(query.description)

        matches: list[ResolutionMatch] = []
        for tool in self._registry.list():
            capabilities = set(tool.capabilities)

            # Hard filter: a tool missing any required capability is excluded.
            if required and not required.issubset(capabilities):
                continue

            score = 0.0
            reasons: list[str] = []

            if required:
                score += _W_REQUIRED
                reasons.append(f"satisfies required {sorted(required)}")

            if preferred:
                hits = preferred & capabilities
                if hits:
                    score += _W_PREFERRED * (len(hits) / len(preferred))
                    reasons.append(f"matches preferred {sorted(hits)}")

            if query.description:
                contribution, reason = self._description_score(
                    tool, query_tokens, query_embedding
                )
                if contribution > 0.0:
                    score += contribution
                    reasons.append(reason)

            # Drop tools with no signal at all (only happens with no required tags).
            if score <= 0.0:
                continue

            matches.append(
                ResolutionMatch(
                    tool=tool,
                    score=round(min(score, 1.0), 4),
                    reason="; ".join(reasons),
                )
            )

        matches.sort(key=lambda m: m.score, reverse=True)
        return matches[: query.limit]

    def _description_score(
        self,
        tool: ToolSpec,
        query_tokens: set[str],
        query_embedding: list[float] | None,
    ) -> tuple[float, str]:
        """Score the free-text signal, preferring semantic similarity."""
        if self._semantic is not None and query_embedding is not None:
            similarity = self._semantic.similarity(query_embedding, tool.name)
            if similarity is not None:
                return _W_DESCRIPTION * similarity, f"semantic match ({similarity:.2f})"

        # Fallback: token (Jaccard) overlap.
        if query_tokens:
            tool_tokens = _tokenize(
                f"{tool.name} {tool.description} {' '.join(tool.capabilities)}"
            )
            overlap = query_tokens & tool_tokens
            if overlap:
                jaccard = len(overlap) / len(query_tokens | tool_tokens)
                return _W_DESCRIPTION * jaccard, f"description overlap {sorted(overlap)}"

        return 0.0, ""
