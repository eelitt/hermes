from datetime import datetime
from operator import add
from typing import Annotated, Any, Literal, NotRequired, TypedDict

from pydantic import BaseModel, Field

type Confidence = Literal["low", "medium", "high"]
type AssetType = Literal["crypto", "equity"]
type ToolName = Literal["watchlist_add", "note_save", "export_markdown"]


class PlanStep(BaseModel):
    id: str = Field(min_length=1)
    asset: str | None = None
    objective: str
    tool_names: list[str] = []
    status: Literal["pending", "done", "skipped", "failed"] = "pending"


type Topic = Literal["context", "catalyst", "risk", "valuation", "monitor", "comparison", "news"]
type Intent = Literal["research", "price", "discovery"]


class Plan(BaseModel):
    intent: Intent | None = None
    company_query: str | None = Field(default=None, max_length=100)
    topics: list[Topic] = Field(
        default_factory=list, description="Research objectives. Empty for price only."
    )
    verify_identity: bool = False
    news_query: str | None = Field(default=None, max_length=500)
    steps: list[PlanStep] = Field(max_length=5)
    in_scope: bool
    save_requested: bool = False
    note_requested: bool = False
    exclusions: list[str] = []
    refusal_reason: str | None = None


class ResearchNote(BaseModel):
    step_id: str
    tool: str
    requested_asset: str | None = None
    code: str
    metadata: dict[str, Any] = {}
    claim: str
    source: str
    retrieved_at: datetime
    kind: Literal["fact", "inference", "gap"]


CRYPTO_FIELDS = (
    "price_usd",
    "market_cap",
    "volume_24h",
    "change_24h_pct",
    "change_30d_pct",
    "categories",
    "genesis_date",
    "homepage",
)
EQUITY_FIELDS = (
    "price",
    "currency",
    "market_cap",
    "average_volume",
    "trailing_pe",
    "forward_pe",
    "trailing_eps",
    "forward_eps",
    "revenue_growth",
    "profit_margin",
    "last_earnings_date",
    "sector",
    "industry",
)


class SnapshotFact(BaseModel):
    field: Literal[
        "price_usd",
        "market_cap",
        "volume_24h",
        "change_24h_pct",
        "change_30d_pct",
        "categories",
        "genesis_date",
        "homepage",
        "price",
        "currency",
        "average_volume",
        "trailing_pe",
        "forward_pe",
        "trailing_eps",
        "forward_eps",
        "revenue_growth",
        "profit_margin",
        "last_earnings_date",
        "sector",
        "industry",
    ]
    value: str
    source: str
    as_of: datetime | None = None


class BriefProse(BaseModel):
    source: str
    what_it_is: str = Field(max_length=300)
    disposition: Literal["watch", "pass"]
    flip_if: str = Field(max_length=300)
    confidence: Confidence
    confidence_basis: str = Field(max_length=300)
    thesis: str | None = Field(description="Nonempty investment thesis for watch; null for pass.")
    risks: list[str] = Field(description="For watch, list 1 to 8 concrete risks. For pass, use [].")
    entry_criteria: str | None = Field(
        description="Nonempty entry criteria for watch; null for pass."
    )


class Finding(BaseModel):
    topic: Topic | Literal["bull", "bear", "event"]
    asset: str | None = Field(
        default=None,
        description="Exact asset source ID, or public identifier for web-only research",
    )
    basis: Literal["reported", "interpretation", "speculation"] = "interpretation"
    signal: str | None = Field(default=None, max_length=400)
    event_date: str | None = None
    event_end: str | None = None
    timing: Literal["scheduled", "estimated"] | None = None
    conflict: bool = False
    warning: str | None = None
    text: str = Field(min_length=1, max_length=700)
    sources: list[str] = Field(min_length=1, max_length=6)
    impact: str | None = Field(default=None, max_length=500)


class Article(BaseModel):
    title: str
    url: str
    publisher: str
    category: str = "Unclassified"
    published_at: str | None
    retrieved_at: datetime
    recent: bool


class Draft(BaseModel):
    findings: list[Finding] = []
    identity_conflicts: list[str] = Field(
        default_factory=list, description="Unresolved asset source IDs"
    )
    summary: str = Field(
        description="Conclusion only. Exclude watch/pass decisions, save intent and workflow."
    )
    briefs: list[BriefProse]
    gaps: list[str] = []
    missing_evidence: list[str] = Field(
        default_factory=list,
        description="Unresolved planned asset reads as tool:asset, e.g. equity_quote:NVDA.",
    )
    needs_more_research: bool = False
    export_title: str | None = None


class NoteContent(BaseModel):
    title: str
    body_markdown: str
    tags: list[str]


class DraftWithNote(Draft):
    note: NoteContent | None = None


class AssetBrief(BriefProse):
    identity_checked: bool = False
    asset_type: AssetType
    symbol: str
    name: str
    facts: list[SnapshotFact]
    already_watched: bool | None
    prior_thesis: str | None = None
    prior_risks: list[str] = []
    prior_criteria: str | None = None
    prior_flip: str | None = None


class WatchCandidate(BaseModel):
    asset_type: AssetType
    symbol: str
    name: str
    thesis: str
    risks: list[str]
    entry_criteria: str
    flip_if: str
    confidence: Confidence


class ProposedAction(BaseModel):
    action_id: str
    tool_name: ToolName
    arguments: dict[str, Any]
    reason: str


class Analysis(BaseModel):
    research_quality: Literal["complete", "partial", "insufficient_evidence"] | None = None
    quality_reasons: list[str] = []
    findings: list[Finding] = []
    articles: list[Article] = []
    limitations: list[str] | None = None
    summary: str
    briefs: list[AssetBrief]
    candidates: list[WatchCandidate]
    gaps: list[str]
    needs_more_research: bool
    actions: list[ProposedAction]


class ActionRecord(ProposedAction):
    decided_at: datetime | None = None
    decision: Literal["manual", "automatic"] | None = None
    status: Literal["proposed", "approved", "rejected", "completed", "failed"]
    result: str | None = None


def merge_actions(old: list[ActionRecord], new: list[ActionRecord]) -> list[ActionRecord]:
    return list({item.action_id: item for item in old + new}.values())


class State(TypedDict):
    deep: NotRequired[bool]
    read_limit: NotRequired[int]
    goal: str
    plan: Plan | None
    notes: Annotated[list[ResearchNote], add]
    analysis: Analysis | None
    actions: Annotated[list[ActionRecord], merge_actions]
    actor_step: Literal["prepare", "decide", "execute", "advance"]
    action_index: int
    auto_approve: bool
    artifact_path: str | None
    research_rounds: int
    reads_used: int
    research_turns_used: int
    error: str | None
