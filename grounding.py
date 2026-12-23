"""Keep LLM commentary from changing the engine's numbers.

The chat answer has two parts that never mix:

* **data** -- markdown rendered deterministically from the tool results
  (chat_render.py). The LLM never touches it.
* **commentary** -- the LLM's prose, shown under its own heading.

Before commentary is shown, every number in it is checked against the evidence:
the tool results, plus numbers the user wrote themselves. A sentence containing
a number that appears in neither is removed, and the response says how many
were removed. If nothing survives, there is no commentary -- the data alone is
still a complete answer.

"Number" covers integers, decimals and comma-grouped thousands; ordinals such
as "P3" or "3rd" are checked as 3. A few words count as small numbers too
("two wins"), since a model that cannot write "7" will happily write "seven".
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Iterable

_NUM = re.compile(r"(?<![A-Za-z0-9_])[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?|(?<![A-Za-z0-9_.])\d+(?:\.\d+)?")
_ORDINAL = re.compile(r"\b[Pp](\d{1,2})\b|\b(\d{1,2})(?:st|nd|rd|th)\b")
_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
          "eleven": 11, "twelve": 12, "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100}
_SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")

# Small whole numbers that read as language, not data ("one of the", "first").
ALWAYS_OK = {0.0, 1.0}


def _to_float(token: str) -> float | None:
    try:
        return float(token.replace(",", ""))
    except ValueError:
        return None


def numbers_in(text: str) -> set[float]:
    out: set[float] = set()
    for m in _ORDINAL.finditer(text):
        out.add(float(m.group(1) or m.group(2)))
    for tok in _NUM.findall(_ORDINAL.sub(" ", text)):
        v = _to_float(tok)
        if v is not None:
            out.add(abs(v))
    for word in re.findall(r"[a-z]+", text.lower()):
        if word in _WORDS:
            out.add(float(_WORDS[word]))
    return out


def _walk(obj: Any) -> Iterable[str]:
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield str(k)
            yield from _walk(v)
    elif isinstance(obj, (list, tuple)):
        for v in obj:
            yield from _walk(v)
    elif obj is not None:
        yield str(obj)


def evidence_numbers(evidence: Any, user_text: str = "") -> set[float]:
    """Every number the commentary is allowed to use."""
    nums = set(ALWAYS_OK)
    blob = " ".join(_walk(evidence)) if not isinstance(evidence, str) else evidence
    nums |= numbers_in(blob)
    nums |= numbers_in(user_text)
    # Rounded forms of the evidence are fine: 387.5 may be written as 388 or 387.5.
    for v in list(nums):
        nums.add(float(round(v)))
        nums.add(round(v, 1))
    # Differences between two evidence values ("won by 8 points") are derived,
    # not invented. Bounded to keep this cheap on big tool results.
    vals = sorted(v for v in nums if v < 100_000)[:400]
    nums |= {round(abs(a - b), 1) for i, a in enumerate(vals) for b in vals[i + 1:]}
    return nums


@dataclass
class GroundingReport:
    grounded: bool
    unsupported: list[float] = field(default_factory=list)
    removed_sentences: int = 0
    text: str = ""

    def as_dict(self) -> dict:
        return {"grounded": self.grounded, "unsupported_numbers": self.unsupported,
                "removed_sentences": self.removed_sentences}


def check(commentary: str, evidence: Any, user_text: str = "") -> GroundingReport:
    """Drop every sentence with a number the evidence does not contain."""
    allowed = evidence_numbers(evidence, user_text)
    kept, removed, unsupported = [], 0, []
    for sentence in _SENTENCE.split(commentary.strip()):
        if not sentence.strip():
            continue
        bad = sorted(n for n in numbers_in(sentence) if n not in allowed and round(n, 1) not in allowed)
        if bad:
            removed += 1
            unsupported += [b for b in bad if b not in unsupported]
        else:
            kept.append(sentence.strip())
    return GroundingReport(grounded=not unsupported, unsupported=unsupported, removed_sentences=removed,
                           text=" ".join(kept))


def evidence_json(results: list[dict], limit: int = 20_000) -> str:
    return json.dumps(results, default=str)[:limit]
