"""Necessary (not sufficient) checks that generated text stays inside its evidence.

These checks do not prove entailment: a number present in the evidence can still be
attached to the wrong statistic. They do stop links, markup and invented numbers.
"""

import re

NUMERIC_LITERAL = re.compile(r"(?<!\w)(?:\d+(?:\.\d+)?|\.\d+)(?!\w)")
_LINK_OR_MARKUP = re.compile(r"https?://|<[^>]+>", re.IGNORECASE)


def ungrounded_reason(text: str, evidence: str) -> str | None:
    """Return a rejection reason, or None when `text` passes every check."""
    if not text.strip() or _LINK_OR_MARKUP.search(text):
        return "non_plain_text_claim"
    if not set(NUMERIC_LITERAL.findall(text)) <= set(NUMERIC_LITERAL.findall(evidence)):
        return "unsupported_numeric_literal"
    return None
