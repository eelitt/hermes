"""Conservative evidence checks. Source labels describe provenance, not truth."""

import calendar
import math
import re
from datetime import date
from urllib.parse import urlsplit

from hermes.graph.state import Article, Finding, ResearchNote

OFFICIAL = {
    "sec.gov",
    "investor.gov",
    "federalreserve.gov",
    "fca.org.uk",
    "europa.eu",
    "spacex.com",
    "apple.com",
    "nvidia.com",
    "microsoft.com",
    "tesla.com",
    "ethereum.org",
    "bitcoin.org",
    "solana.com",
}
REPORTING = {"reuters.com", "apnews.com", "bloomberg.com", "wsj.com", "ft.com", "cnbc.com"}
COMMENTARY = {"seekingalpha.com", "fool.com", "substack.com"}
AUTOMATIC = {"recent-news", "background", "events", "primary"}


def category(host: str, url: str, title: str) -> str:
    def matches(domains: set[str]) -> bool:
        return any(host == d or host.endswith("." + d) for d in domains)

    if matches(OFFICIAL):
        return "Official"
    if (
        matches(COMMENTARY)
        or re.search(r"\b(opinion|commentary|editorial)\b", title, re.I)
        or "/opinion/" in urlsplit(url).path
    ):
        return "Commentary"
    if matches(REPORTING):
        return "Reporting"
    return "Unclassified"


def listing(
    notes: list[ResearchNote], symbol: str, name: str, articles: dict[str, Article] | set[str]
) -> bool:
    # A ticker, issuer and listing reference must occur in the same planned excerpt.
    words = [
        w
        for w in re.findall(r"\w+", name.casefold())
        if w
        not in {"inc", "the", "corp", "ltd", "plc", "unknown", "corporation", "company", "class"}
    ]
    if not words:
        return False
    for note in notes:
        if (
            note.step_id in AUTOMATIC
            or note.step_id == "unplanned"
            or note.source not in articles
            or note.metadata.get("news")
        ):
            continue
        text = f"{note.metadata.get('title') or ''} {note.claim}".casefold()
        if (
            re.search(rf"(?<!\w){re.escape(symbol.casefold())}(?!\w)", text)
            and all(re.search(rf"\b{re.escape(w)}\b", text) for w in words[:2])
            and re.search(r"\b(nasdaq|nyse|lse|tsx|listed|trading symbol|ticker|exchange)\b", text)
            and not re.search(
                r"\b(not listed|unlisted|delisted|private company|privately held|"
                r"proposed|rumored|expected to list)\b",
                text,
            )
        ):
            return True
    return False


def priced(notes: list[ResearchNote], tool: str, field: str) -> bool:
    for note in notes:
        if note.tool == tool and note.metadata.get("field") == field:
            try:
                price = float(note.metadata["value"])
            except (TypeError, ValueError):
                continue
            if math.isfinite(price) and price > 0:
                return True
    return False


def _mentions(text: str, day: date) -> bool:
    month = f"(?:{calendar.month_name[day.month]}|{calendar.month_abbr[day.month]})"
    d = f"0?{day.day}(?:st|nd|rd|th)?"
    return day.isoformat() in text or bool(
        re.search(rf"\b(?:{month}\.?\s+{d}|{d}\s+{month}\.?)[,\s]+{day.year}\b", text, re.I)
    )


def dated_event(item: Finding, evidence: list[dict], today: date) -> bool:
    if not item.timing or not (item.impact or "").strip() or not item.event_date:
        return False
    try:
        start = date.fromisoformat(item.event_date)
        end = date.fromisoformat(item.event_end or item.event_date)
    except ValueError:
        return False
    if end < start or end < today:
        return False
    item.event_date = start.isoformat()
    item.event_end = end.isoformat() if end != start else None
    for row in evidence:
        if "article" not in row or row["source"] not in item.sources:
            continue
        excerpt = row["article"]["title"] + " " + row["claim"]
        if _mentions(excerpt, start) and _mentions(excerpt, end):
            if re.search(
                r"\b(expected|forecast|tentative|estimated|projected|targeting)\b", excerpt, re.I
            ):
                item.timing = "estimated"
            return True
    return False


def warning(item: Finding, articles: dict[str, Article]) -> str | None:
    if item.conflict:
        return "Sources disagree"

    refs = [articles[s] for s in item.sources if s in articles]
    if refs and len(refs) == len(item.sources):
        if all(a.category == "Commentary" for a in refs):
            return "Commentary only"
        if len({a.publisher for a in refs}) == 1 and refs[0].category != "Official":
            return "Single publisher - uncorroborated"
    return None
