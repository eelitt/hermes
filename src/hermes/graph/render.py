import json

from hermes.graph.state import ActionRecord, Analysis


def render_export(title: str, goal: str, analysis: Analysis, actions: list[ActionRecord]) -> str:
    evidence, candidates, risks = [], [], []
    for brief in analysis.briefs:
        heading = f"### {brief.symbol}"
        evidence.append(heading)
        if brief.what_it_is != "unknown" and not any(
            f.topic == "context" and f.text == brief.what_it_is for f in analysis.findings
        ):
            evidence.append(f"What it is: {brief.what_it_is}")
        evidence.append(f"Market data: {brief.source}")
        for fact in brief.facts:
            date = f", as of {fact.as_of.isoformat()}" if fact.as_of else ""
            evidence.append(f"{fact.field}: {json.loads(fact.value)} ({fact.source}){date}")
        if brief.prior_thesis:
            evidence.append(f"Prior thesis: {brief.prior_thesis}")
        if brief.disposition == "watch":
            candidates.extend(
                [
                    heading,
                    f"Reassess if: {brief.flip_if}",
                    f"Confidence: {brief.confidence}",
                ]
            )
            lines = [f"- {risk}" for risk in brief.risks]
            candidates.extend(
                [f"Thesis: {brief.thesis}", *lines, f"Entry criteria: {brief.entry_criteria}"]
            )
            risks.extend([heading, *lines])
    labels = {
        "watchlist_add": "Watchlist save",
        "note_save": "Note save",
        "export_markdown": "Report export",
    }
    results = [f"- {labels[a.tool_name]}: {a.status}" for a in actions]
    topics = {
        "context": "Overview",
        "bull": "Bull case",
        "bear": "Bear case",
        "event": "Upcoming events",
        "catalyst": "Catalysts",
        "valuation": "Valuation",
        "comparison": "Comparison",
        "monitor": "What to monitor",
        "news": "Recent developments",
        "risk": "Key risks",
    }
    for topic, heading in topics.items():
        items = [f for f in analysis.findings if f.topic == topic]
        if items:
            section = risks if topic == "risk" else evidence
            section.append(f"### {heading}")
            for item in items:
                label = item.basis.title()
                if item.topic == "event":
                    span = f" to {item.event_end}" if item.event_end else ""
                    label = f"{item.event_date}{span} ({item.timing})"
                if item.asset and len(analysis.briefs) > 1:
                    label = f"{item.asset} / {label}"
                section.append(f"- {label}: {item.text} ({', '.join(item.sources)})")
                if item.warning:
                    section.append(f"  Evidence: {item.warning}")
                if item.signal:
                    section.append(f"  Watch for: {item.signal}")
                if item.impact:
                    section.append(f"  Why it matters: {item.impact}")
    for source in analysis.articles:
        date = source.published_at or "Publication date unavailable"
        evidence.append(
            f"- [{source.category}] {source.title} · {source.publisher} · {date} · {source.url}"
        )
    limitations = analysis.limitations
    if limitations is None:
        limitations = ["Some research evidence was unavailable."] if analysis.gaps else []
    return "\n".join(
        [
            f"# {title}",
            *(
                ["", "**Partial research**", *[f"- {r}" for r in analysis.quality_reasons]]
                if analysis.research_quality == "partial"
                else []
            ),
            "",
            "## Goal",
            goal,
            "",
            "## Summary",
            analysis.summary,
            "",
            "## Evidence",
            *(evidence or [analysis.summary]),
            "",
            "## Candidates",
            *(candidates or ["No changes proposed."]),
            "",
            "## Risks",
            *(risks or ["No supported risks recorded."]),
            "",
            "## Actions taken",
            *results,
            "",
            "## Gaps",
            *(f"- {gap}" for gap in limitations),
            "",
        ]
    )
