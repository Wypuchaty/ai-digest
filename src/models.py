from __future__ import annotations

from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field

Role = Literal["PRIMARY", "INDEPENDENT", "SKEPTIC"]
EvidenceTier = Literal["SHIPPED", "ANNOUNCED", "ANALYSIS"]
TopicCategory = Literal[
    "MODELE",
    "NARZEDZIA",
    "BADANIA",
    "BEZPIECZENSTWO_I_PRAWO",
    "RYNEK_I_PRACA",
]
SourceVerification = Literal["VERIFIED_MULTI", "VENDOR_ONLY", "COMMENTARY_ONLY"]
CoverageStatus = Literal["FULL_TEXT", "SNIPPET_ONLY"]
FeedCoverageStatus = Literal["FULL_TEXT", "SNIPPET_ONLY", "ERROR"]


class SourceConfig(BaseModel):
    id: str
    name: str
    role: Role
    language: str
    rss_url: str
    fallback_note: Optional[str] = None


class Article(BaseModel):
    source_id: str
    source_name: str
    role: Role
    language: str = "en"
    title: str
    url: str
    normalized_url: str
    published_utc: Optional[datetime] = None
    is_recent: bool
    text: str
    char_len: int
    coverage_status: CoverageStatus


class FeedStatus(BaseModel):
    id: str
    name: str
    role: Role
    language: str = "en"
    rss_url: str
    http_status: Optional[int] = None
    total_entries: int = 0
    recent_count: int = 0
    avg_chars: int = 0
    coverage_status: FeedCoverageStatus = "ERROR"
    error: Optional[str] = None


class CitedPoint(BaseModel):
    text: str
    source_url: str
    source_name: str


class TopicSynthesis(BaseModel):
    topic_headline_pl: str = Field(
        ..., description="Neutralny tytuł bez clickbaitu i słów hajpowych po polsku"
    )
    summary_pl: str = Field(
        default="",
        description="Zwięzły lead 2–3 zdania po polsku: co się stało, co wydano i jakie są konkrety",
    )
    category: TopicCategory = Field(
        default="NARZEDZIA",
        description="Kategoria tematyczna wątku",
    )
    evidence_tier: EvidenceTier = Field(
        default="ANALYSIS",
        description="Poziom dojrzałości: SHIPPED (Wydane), ANNOUNCED (Zapowiedź), ANALYSIS (Analiza)",
    )
    source_verification: SourceVerification = Field(
        default="VERIFIED_MULTI",
        description="Status weryfikacji źródeł (wyliczany deterministycznie przez walidator)",
    )
    facts: list[CitedPoint]
    reality_check: Optional[list[CitedPoint]] = Field(
        default=None,
        description="Ograniczenia, koszty, znane błędy lub krytyka wyłącznie ze źródeł (inaczej null)",
    )
    practical_takeaway_pl: Optional[str] = Field(
        default=None,
        description="1–2 rzeczowe zdania: co to realnie zmienia w praktyce (lub null)",
    )
    quotes: list[CitedPoint] = Field(
        default_factory=list,
        description="1–2 krótkie, dosłowne cytaty ze źródeł z exact source_url i source_name",
    )
    timeline: list[str] = Field(
        default_factory=list,
        description="2–3 krótkie chronologiczne punkty przebiegu sprawy wyłącznie na podstawie źródeł",
    )
    is_continuation: bool = Field(
        default=False,
        description="Czy wątek jest kontynuacją tematu z ostatnich wydań",
    )
    whats_new_pl: Optional[str] = Field(
        default=None,
        description="Jedno spokojne zdanie po polsku opisujące, co się zmieniło od poprzedniego wydania",
    )
    coverage_status: CoverageStatus


class SecondarySource(BaseModel):
    source_name: str
    source_url: str
    role: Role


class SecondaryTopic(BaseModel):
    topic_headline_pl: str
    summary_pl: str
    category: TopicCategory = "NARZEDZIA"
    evidence_tier: EvidenceTier = "ANALYSIS"
    sources: list[SecondarySource] = Field(default_factory=list)


class DigestOutput(BaseModel):
    topics: list[TopicSynthesis]
    secondary_topics: list[SecondaryTopic] = Field(default_factory=list)


class ValidationIssue(BaseModel):
    severity: Literal["error", "warning"]
    code: str
    message: str
    topic_index: Optional[int] = None


class ValidationResult(BaseModel):
    digest: DigestOutput
    issues: list[ValidationIssue]
    is_valid: bool


class TopicCluster(BaseModel):
    working_title_pl: str = Field(..., description="Roboczy neutralny tytuł wątku po polsku")
    rationale_pl: str = Field(
        ...,
        description="Krótkie uzasadnienie wartości merytorycznej i praktycznej wątku",
    )
    article_urls: list[str] = Field(
        default_factory=list,
        description="Dokładne adresy URL artykułów w wątku",
    )


class Stage1Selection(BaseModel):
    clusters: list[TopicCluster] = Field(default_factory=list)


class DigestArtifact(BaseModel):
    schema_version: str = "1.0"
    generated_at_utc: datetime
    window_hours: int = 168
    stage1_model: str
    stage2_model: str
    input_article_count: int
    selected_cluster_count: int
    is_valid: bool
    issues: list[ValidationIssue] = Field(default_factory=list)
    feed_statuses: list[FeedStatus] = Field(default_factory=list)
    digest: DigestOutput
