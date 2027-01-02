"""Compile supported request phrases before either planner can see candidates.

Unknown constraints and ambiguous alternatives require clarification. A planner
may narrow the resulting set but can never widen the user's requested scope.
"""
from __future__ import annotations

import re
from collections import defaultdict
from unicodedata import normalize

from app.schemas.assistant import AssistantFilters

# Also recognize common sectors absent from an import. A missing sector means
# zero matches, never an unfiltered fallback to the other sectors.
_SECTORS = (
    "Healthcare", "Real Estate", "SaaS", "Software", "Retail", "Housing",
    "Construction", "Manufacturing", "Finance", "Financial Services", "Education",
    "Insurance", "Technology", "Logistics", "Hospitality", "Marketing", "Ecommerce",
    "Banking", "Consulting", "Transportation", "Energy", "Media", "Telecommunications",
)
_PRIORITY = {"hot": "Hot", "warm": "Warm", "cold": "Cold"}
_COUNTS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
_SUBJECTS = {"leads", "lead", "companies", "company", "prospects", "prospect", "accounts",
             "account", "contacts", "contact", "matches", "candidates", "businesses"}
_FILLER = set("""
    please find list select show give get identify suggest pick choose recommend shortlist
    inspect me my us the a an any all only eligible for outreach to from in at based located
    named called with industry sector sectors location priority and of by ranked ranking
    best highest top strongest match matching this import batch available up
""".split()) | _SUBJECTS
_GUIDANCE = ("Choose one priority (Hot, Warm or Cold), one industry, a location or a company "
             "from this import. For example, try “Find Hot healthcare leads”.")


class ClarificationRequired(ValueError):
    pass


def _tokens(value: str) -> tuple[str, ...]:
    text = normalize("NFKC", value).casefold()
    text = re.sub(r"\bhealth[\s-]+care\b", "healthcare", text)
    return tuple(re.findall(r"[^\W_]+", text))


def _index(records: list[dict], profile) -> dict:
    names: dict[tuple[str, ...], dict[str, str]] = defaultdict(dict)

    def remember(field: str, value: str | None):
        if not value:
            return
        key = _tokens(value)
        if key and not (len(key) == 1 and key[0] in _FILLER):
            names[key].setdefault(field, value)

    for row in records:
        for field in ("industry", "location", "company_name"):
            remember(field, row.get(field))
        for part in (row.get("location") or "").split(","):
            remember("location", part.strip())
    if profile and profile.is_configured:
        for field, targets in (("industry", "industries"), ("location", "locations")):
            for value in profile.targeting[targets]:
                remember(field, value)
    for sector in _SECTORS:
        remember("industry", sector)
    return names


def parse_filters(request: str, maximum: int, records: list[dict], profile) -> AssistantFilters:
    words = _tokens(request)
    if not words or re.search(r"[<>/=+%$]", request):
        raise ClarificationRequired(_GUIDANCE)
    names = _index(records, profile)
    lengths = sorted({len(key) for key in names}, reverse=True)
    selected: dict[str, str] = {}
    count = None
    i = 0
    while i < len(words):
        word = words[i]
        if word in {"or", "except", "exclude", "excluding", "without", "not", "no", "both"}:
            raise ClarificationRequired("Alternatives and exclusions need a more specific request. " + _GUIDANCE)
        if word in _PRIORITY:
            field, value = "priority", _PRIORITY[word]
            i += 1
        elif word in _COUNTS or word.isdecimal():
            value = _COUNTS.get(word) or int(word)
            if value < 1 or value > maximum or count is not None:
                raise ClarificationRequired(f"Choose a single number of leads between 1 and {maximum}.")
            count = value
            i += 1
            continue
        else:
            phrase = next((words[i:i + n] for n in lengths if i + n <= len(words)
                           and words[i:i + n] in names), None)
            if not phrase:
                if word not in _FILLER:
                    raise ClarificationRequired(f"“{word[:40]}” is not a recognized filter. " + _GUIDANCE)
                i += 1
                continue
            options = names[phrase]
            if len(options) != 1:
                raise ClarificationRequired("A phrase matches more than one field. " + _GUIDANCE)
            field, value = next(iter(options.items()))
            i += len(phrase)
        if field in selected and selected[field] != value:
            raise ClarificationRequired("Use just one value for each filter. " + _GUIDANCE)
        selected[field] = value
    if words[-1] in {"in", "at", "with", "from", "and", "named", "called", "located"}:
        raise ClarificationRequired("The request ends before the filter value. " + _GUIDANCE)
    for field in ("priority", "industry", "location"):
        if field in words and field not in selected:
            raise ClarificationRequired(f"Specify a value for {field}. " + _GUIDANCE)
    if not selected and not _SUBJECTS.intersection(words):
        raise ClarificationRequired(_GUIDANCE)
    return AssistantFilters(**selected, max_leads=count or maximum)


def matches_filters(record: dict, filters: AssistantFilters) -> bool:
    if filters.priority and record["priority"] != filters.priority:
        return False
    if filters.company_name and _tokens(record["company_name"]) != _tokens(filters.company_name):
        return False
    for field in ("location", "industry"):
        term = getattr(filters, field)
        if term:
            words, desired = _tokens(record[field] or ""), _tokens(term)
            if not any(words[i:i + len(desired)] == desired for i in range(len(words))):
                return False
    return True
