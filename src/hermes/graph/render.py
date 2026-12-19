import json

from hermes.graph.state import ActionRecord, Analysis


def render_export(title: str, goal: str, analysis: Analysis, actions: list[ActionRecord]) -> str:
    evidence, candidates, risks = [], [], []
    for brief in analysis.briefs:
        heading = f"### {brief.symbol}"
        evidence.extend([heading, f"What it is: {brief.what_it_is}", f"Source: {brief.source}"])
        for fact in brief.facts:
            date = f", as of {fact.as_of.isoformat()}" if fact.as_of else ""
            evidence.append(f"{fact.field}: {json.loads(fact.value)} ({fact.source}){date}")
        watched = {True: "yes", False: "no", None: "unknown"}[brief.already_watched]
        evidence.append(f"Already watched: {watched}")
        if brief.already_watched:
            evidence.append(f"Prior thesis: {brief.prior_thesis}")
        candidates.extend(
            [
                heading,
                f"Disposition: {brief.disposition}",
                f"Flip if: {brief.flip_if}",
                f"Confidence: {brief.confidence}. {brief.confidence_basis}",
            ]
        )
        if brief.disposition == "watch":
            lines = [f"- {risk}" for risk in brief.risks]
            candidates.extend(
                [f"Thesis: {brief.thesis}", *lines, f"Entry criteria: {brief.entry_criteria}"]
            )
            risks.extend([heading, *lines])
    results = [f"- {a.tool_name}: {a.status} {a.result or ''}".rstrip() for a in actions]
    return "\n".join(
        [
            f"# {title}",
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
            *candidates,
            "",
            "## Risks",
            *risks,
            "",
            "## Actions taken",
            *results,
            "",
            "## Gaps",
            *(f"- {gap}" for gap in analysis.gaps),
            "",
        ]
    )
