"""
Optional model-written narrative for preview storylines.

The template narrative is always available. A model narrative replaces it only
when the provider answers in time, the answer is complete, and every number in
it appears in the storyline facts. Accepted narratives are cached by their
evidence, so a game costs one generation per change in its underlying facts.
"""

import hashlib
import json
import logging

from cachetools import TTLCache

from app.config import get_settings
from app.constants import DEFAULT_ANTHROPIC_MODEL
from app.models.preview_story import PreviewStory
from app.services.copilot_diagnostics import exception_metadata
from app.services.grounding import ungrounded_reason
from app.services.llm_gateway import LLMGateway, LLMUnavailable
from app.services.preview_storylines import render_evidence, template_narrative
from app.services.rate_limiter import get_rate_limiter

logger = logging.getLogger(__name__)

NARRATIVE_TIMEOUT_MS = 15000
NARRATIVE_MAX_TOKENS = 300
_narratives: TTLCache = TTLCache(maxsize=512, ttl=6 * 60 * 60)

SYSTEM = (
    "You write short pre-game previews for baseball fans. Use only the facts provided. "
    "Copy every number exactly as it appears in the facts and introduce no other numbers. "
    "Lead with the highest-stakes storyline. Write 2-3 sentences of plain text: "
    "no markdown, no lists, no links."
)


async def narrate(story: PreviewStory, identity: str) -> tuple[str | None, str | None]:
    """Return (narrative, source); falls back to the template on any failure."""
    template = template_narrative(story.storylines)
    if not story.storylines:
        return None, None

    evidence = render_evidence(story.away.team_name, story.home.team_name, story.storylines)
    key = hashlib.sha256(evidence.encode()).hexdigest()
    if key in _narratives:
        return _narratives[key], "model"

    allowed, _ = get_rate_limiter().is_allowed(f"preview-story:{identity}")
    if not allowed:
        return template, "template"

    settings = get_settings()
    diagnostics: dict = {}
    try:
        async with LLMGateway(settings, timeout_ms=NARRATIVE_TIMEOUT_MS) as llm:
            generation = await llm.generate(
                f"{evidence}\n\nWrite the preview.",
                system=SYSTEM,
                max_tokens=NARRATIVE_MAX_TOKENS,
                models=[settings.copilot_model or DEFAULT_ANTHROPIC_MODEL, settings.copilot_fallback_model],
                retries=settings.copilot_model_retries,
                backoff_ms=settings.copilot_model_retry_backoff_ms,
                diagnostics=diagnostics,
            )
    except LLMUnavailable as exc:
        logger.warning("Preview narrative unavailable code=%s game=%s", exc.code, story.game_id)
        return template, "template"
    except Exception as exc:
        diagnostics.update(exception_metadata(exc))
        logger.warning("Preview narrative failed diagnostics=%s", json.dumps(diagnostics, sort_keys=True))
        return template, "template"

    text = " ".join(generation.text.split())
    reason = "truncated_output" if generation.truncated else ungrounded_reason(text, evidence)
    if reason:
        logger.info("Preview narrative rejected reason=%s game=%s", reason, story.game_id)
        return template, "template"

    _narratives[key] = text
    return text, "model"
