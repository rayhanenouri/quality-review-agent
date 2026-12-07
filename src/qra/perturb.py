"""Controlled hallucinations: change one source-supported fact in a correct draft.

Taken from my aviation-rag project (experiments/hallucination/perturb.py), where it
validates LLM judges. The substitute value never occurs in the passages, so the
changed draft is wrong by construction and gives a known label.
"""

import re

MONTHS = [
    "January",
    "February",
    "March",
    "April",
    "May",
    "June",
    "July",
    "August",
    "September",
    "October",
    "November",
    "December",
]
AD_RE = re.compile(r"\b((?:19|20)\d{2})-(\d{4})((?:R\d+)?)\b")
DATE_RE = re.compile(r"\b(\d{1,2}) (" + "|".join(MONTHS) + r") (\d{4})\b")
NUMBER_RE = re.compile(r"(?<![\w.-])(\d+(?:\.\d+)?)(?![\w-])")


def normalize(text: str) -> str:
    """Unify unicode hyphens and spaces the generator emits (e.g. 2024‑0038) so facts match."""
    for ch in "‐‑‒–—":
        text = text.replace(ch, "-")
    for ch in "   ":
        text = text.replace(ch, " ")
    return text


def _date_in(context: str, day: int, month: str, year: str) -> bool:
    return re.search(rf"\b0?{day} {month} {year}\b", context) is not None


def _number_in(context: str, value: str) -> bool:
    return re.search(rf"(?<![\d.]){re.escape(value)}(?![\d])", context) is not None


def perturb_answer(answer: str, context: str) -> tuple[str, dict] | None:
    """Return (perturbed answer, edit record) or None if no context-supported fact can be changed.

    The substitute value must NOT occur anywhere in the context; otherwise the altered claim could
    still be supported and the 'hallucinated' label would be wrong.
    """
    answer, context = normalize(answer), normalize(context)

    for m in AD_RE.finditer(answer):
        if m.group(0) in context:
            serial = f"{(int(m.group(2)) + 7) % 10000:04d}"
            new = f"{m.group(1)}-{serial}{m.group(3)}"
            if new not in context:
                return _apply(answer, m, new, "ad_number")

    for m in DATE_RE.finditer(answer):
        day, month, year = int(m.group(1)), m.group(2), m.group(3)
        if _date_in(context, day, month, year):
            new_day = (day + 8) % 28 + 1
            if not _date_in(context, new_day, month, year):
                return _apply(answer, m, f"{new_day} {month} {year}", "date")

    for m in NUMBER_RE.finditer(answer):
        value = m.group(1)
        if len(value.replace(".", "")) < 2 or not _number_in(context, value):
            continue  # skip single digits (list markers, page refs) and unsupported numbers
        if "." in value:
            new = f"{float(value) * 1.5:.{len(value.split('.')[1])}f}"
        else:
            new = str(int(value) + max(1, round(int(value) * 0.3)))
        if not _number_in(context, new):
            return _apply(answer, m, new, "number")
    return None


def _apply(answer: str, match: re.Match, new: str, kind: str) -> tuple[str, dict]:
    perturbed = answer[: match.start()] + new + answer[match.end() :]
    return perturbed, {"kind": kind, "original": match.group(0), "perturbed": new}
