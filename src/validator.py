from __future__ import annotations

import re

from src.fetcher import normalize_url
from src.models import (
    Article,
    CitedPoint,
    DigestOutput,
    SecondarySource,
    SourceVerification,
    TopicSynthesis,
    ValidationIssue,
    ValidationResult,
)

MAX_TOPICS = 7
MAX_SECONDARY_TOPICS = 30

_ALL_CAPS_RE = re.compile(r"\b[A-ZĄĆĘŁŃÓŚŹŻ]{5,}\b")
_ACRONYM_ALLOWLIST = {
    "OPENAI",
    "LLAMA",
    "OLLAMA",
    "PYTORCH",
    "GITHUB",
    "NVIDIA",
    "DEEPSEEK",
    "GEMINI",
    "CLAUDE",
    "MISTRAL",
    "BIELIK",
    "PLLUM",
    "PYTHON",
    "HTTPS",
    "JSONL",
    "UNESCO",
    "UNICEF",
    "OECD",
}

_HYPE_RE = re.compile(
    r"\b("
    r"rewolucyjn\w*|"
    r"przełomow\w*|"
    r"game[- ]changer|"
    r"zmienia wszystko|"
    r"szokując\w*|"
    r"niesamowit\w*"
    r")",
    flags=re.IGNORECASE,
)


def compute_source_verification(matched_articles: list[Article]) -> SourceVerification:
    if not matched_articles:
        return "COMMENTARY_ONLY"
    roles = {a.role for a in matched_articles}
    unique_sources = {a.source_id for a in matched_articles}
    if roles == {"PRIMARY"}:
        return "VENDOR_ONLY"
    if ("PRIMARY" in roles and ("INDEPENDENT" in roles or "SKEPTIC" in roles)) or len(
        unique_sources
    ) >= 2:
        return "VERIFIED_MULTI"
    return "COMMENTARY_ONLY"


def _check_microcopy(
    text: str,
    topic_index: int | None,
    issues: list[ValidationIssue],
    *,
    label: str | None = None,
) -> None:
    prefix = label if label is not None else f"Wątek {topic_index}"
    if "!" in text:
        issues.append(
            ValidationIssue(
                severity="warning",
                code="MICROCOPY_EXCLAMATION",
                message=f"{prefix}: wykryto wykrzyknik w tekście (zasada AuDHD).",
                topic_index=topic_index,
            )
        )
    for match in _ALL_CAPS_RE.findall(text):
        if match not in _ACRONYM_ALLOWLIST:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="MICROCOPY_ALL_CAPS",
                    message=(
                        f"{prefix}: wykryto słowo ALL CAPS ({match}) "
                        "w tekście (zasada AuDHD)."
                    ),
                    topic_index=topic_index,
                )
            )
            break
    hype_match = _HYPE_RE.search(text)
    if hype_match is not None:
        issues.append(
            ValidationIssue(
                severity="warning",
                code="HYPE_LANGUAGE",
                message=(
                    f"{prefix}: wykryto słowo hajpowe „{hype_match.group(0)}” "
                    "(zasada anty-hajpowa)."
                ),
                topic_index=topic_index,
            )
        )


def validate_digest(
    digest: DigestOutput,
    articles: list[Article],
    *,
    max_topics: int = MAX_TOPICS,
    max_secondary_topics: int = MAX_SECONDARY_TOPICS,
) -> ValidationResult:
    cleaned = digest.model_copy(deep=True)
    issues: list[ValidationIssue] = []

    by_url: dict[str, Article] = {}
    for article in articles:
        by_url[article.url] = article
        by_url[article.normalized_url] = article

    if len(cleaned.topics) > max_topics:
        issues.append(
            ValidationIssue(
                severity="error",
                code="TOO_MANY_TOPICS",
                message=(
                    f"Liczba wątków ({len(cleaned.topics)}) przekracza limit {max_topics} "
                    f"— przycięto do {max_topics}."
                ),
            )
        )
        cleaned.topics = cleaned.topics[:max_topics]

    kept_topics: list[TopicSynthesis] = []
    for idx, topic in enumerate(cleaned.topics):
        matched_articles: list[Article] = []

        valid_facts: list[CitedPoint] = []
        for point in topic.facts:
            art = by_url.get(point.source_url) or by_url.get(normalize_url(point.source_url))
            if art is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="UNKNOWN_SOURCE_URL",
                        message=f"Wątek {idx}: nieznany source_url w facts: {point.source_url}",
                        topic_index=idx,
                    )
                )
                continue
            valid_facts.append(point)
            matched_articles.append(art)
        topic.facts = valid_facts

        if topic.reality_check is not None:
            valid_rc: list[CitedPoint] = []
            for point in topic.reality_check:
                art = by_url.get(point.source_url) or by_url.get(normalize_url(point.source_url))
                if art is None:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="UNKNOWN_SOURCE_URL",
                            message=(
                                f"Wątek {idx}: nieznany source_url w reality_check: "
                                f"{point.source_url}"
                            ),
                            topic_index=idx,
                        )
                    )
                    continue
                valid_rc.append(point)
                matched_articles.append(art)

            if not valid_rc:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="REALITY_CHECK_EMPTY_AFTER_FILTER",
                        message=(
                            f"Wątek {idx}: brak poprawnych źródeł w reality_check "
                            "— ustawiono null."
                        ),
                        topic_index=idx,
                    )
                )
                topic.reality_check = None
            else:
                topic.reality_check = valid_rc

        if topic.quotes:
            valid_quotes: list[CitedPoint] = []
            for point in topic.quotes:
                art = by_url.get(point.source_url) or by_url.get(normalize_url(point.source_url))
                if art is None:
                    issues.append(
                        ValidationIssue(
                            severity="error",
                            code="UNKNOWN_SOURCE_URL",
                            message=(
                                f"Wątek {idx}: nieznany source_url w quotes: "
                                f"{point.source_url}"
                            ),
                            topic_index=idx,
                        )
                    )
                    continue
                valid_quotes.append(point)
                matched_articles.append(art)
            topic.quotes = valid_quotes

        if not matched_articles:
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="TOPIC_NO_VERIFIED_SOURCES",
                    message=(
                        f"Wątek {idx}: brak zweryfikowanych źródeł po filtracji "
                        "— usunięto wątek z wydania."
                    ),
                    topic_index=idx,
                )
            )
            continue

        expected_verification = compute_source_verification(matched_articles)
        if topic.source_verification != expected_verification:
            issues.append(
                ValidationIssue(
                    severity="warning",
                    code="SOURCE_VERIFICATION_ADJUSTED",
                    message=(
                        f"Wątek {idx}: skorygowano source_verification z "
                        f"{topic.source_verification} na {expected_verification}."
                    ),
                    topic_index=idx,
                )
            )
            topic.source_verification = expected_verification

        if (
            matched_articles
            and all(a.coverage_status == "SNIPPET_ONLY" for a in matched_articles)
            and topic.coverage_status == "FULL_TEXT"
        ):
            issues.append(
                ValidationIssue(
                    severity="error",
                    code="COVERAGE_STATUS_OVERSTATED",
                    message=(
                        f"Wątek {idx}: wszystkie źródła mają SNIPPET_ONLY "
                        "— obniżono coverage_status z FULL_TEXT na SNIPPET_ONLY."
                    ),
                    topic_index=idx,
                )
            )
            topic.coverage_status = "SNIPPET_ONLY"

        _check_microcopy(topic.topic_headline_pl, idx, issues)
        if topic.summary_pl:
            _check_microcopy(topic.summary_pl, idx, issues)
        if topic.practical_takeaway_pl:
            _check_microcopy(topic.practical_takeaway_pl, idx, issues)
        for pt in topic.facts:
            _check_microcopy(pt.text, idx, issues)
        if topic.reality_check:
            for pt in topic.reality_check:
                _check_microcopy(pt.text, idx, issues)
        for pt in topic.quotes:
            _check_microcopy(pt.text, idx, issues)
        for step in topic.timeline:
            _check_microcopy(step, idx, issues)
        if not topic.is_continuation and topic.whats_new_pl is not None:
            topic.whats_new_pl = None
        if topic.whats_new_pl:
            _check_microcopy(topic.whats_new_pl, idx, issues)
        kept_topics.append(topic)

    cleaned.topics = kept_topics

    if len(cleaned.secondary_topics) > max_secondary_topics:
        issues.append(
            ValidationIssue(
                severity="error",
                code="TOO_MANY_SECONDARY_TOPICS",
                message=(
                    f"Liczba wątków dodatkowych ({len(cleaned.secondary_topics)}) przekracza "
                    f"limit {max_secondary_topics} — przycięto do {max_secondary_topics}."
                ),
            )
        )
        cleaned.secondary_topics = cleaned.secondary_topics[:max_secondary_topics]

    for sec_idx, sec_topic in enumerate(cleaned.secondary_topics):
        valid_sources: list[SecondarySource] = []
        for src in sec_topic.sources:
            art = by_url.get(src.source_url) or by_url.get(normalize_url(src.source_url))
            if art is None:
                issues.append(
                    ValidationIssue(
                        severity="error",
                        code="UNKNOWN_SOURCE_URL",
                        message=(
                            f"Wątek dodatkowy {sec_idx}: nieznany source_url w sources: "
                            f"{src.source_url}"
                        ),
                        topic_index=None,
                    )
                )
                continue
            valid_sources.append(src)
        sec_topic.sources = valid_sources

        sec_label = f"Wątek dodatkowy {sec_idx}"
        _check_microcopy(sec_topic.topic_headline_pl, None, issues, label=sec_label)
        if sec_topic.summary_pl:
            _check_microcopy(sec_topic.summary_pl, None, issues, label=sec_label)

    is_valid = not any(issue.severity == "error" for issue in issues)
    return ValidationResult(digest=cleaned, issues=issues, is_valid=is_valid)
