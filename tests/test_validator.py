from __future__ import annotations

from src.models import (
    Article,
    CitedPoint,
    DigestOutput,
    SecondarySource,
    SecondaryTopic,
    TopicSynthesis,
)
from src.validator import validate_digest


def _make_article(
    source_id: str,
    role: str,
    url: str,
    coverage_status: str = "FULL_TEXT",
) -> Article:
    return Article(
        source_id=source_id,
        source_name=f"Name {source_id}",
        role=role,  # type: ignore[arg-type]
        language="en",
        title=f"Title {source_id}",
        url=url,
        normalized_url=url.rstrip("/"),
        is_recent=True,
        text="Treść artykułu testowego.",
        char_len=1000 if coverage_status == "FULL_TEXT" else 200,
        coverage_status=coverage_status,  # type: ignore[arg-type]
    )


def test_vendor_only_and_verified_multi_are_computed_deterministically() -> None:
    a_primary = _make_article("openai", "PRIMARY", "https://openai.com/p1")
    a_indep = _make_article("simon", "INDEPENDENT", "https://simonwillison.net/p1")
    a_skeptic = _make_article("ars", "SKEPTIC", "https://arstechnica.com/p1")

    digest = DigestOutput(
        topics=[
            TopicSynthesis(
                topic_headline_pl="Zapowiedź modelu lokalnego",
                summary_pl="Producent opublikował wstępne wyniki benchmarków.",
                evidence_tier="ANNOUNCED",
                source_verification="VERIFIED_MULTI",  # powinno zostać skorygowane
                facts=[
                    CitedPoint(
                        text="Model ma działać lokalnie.",
                        source_url=a_primary.url,
                        source_name=a_primary.source_name,
                    )
                ],
                coverage_status="FULL_TEXT",
            ),
            TopicSynthesis(
                topic_headline_pl="Wydanie serwera MCP",
                summary_pl="Projekt open-source trafił na GitHub.",
                evidence_tier="SHIPPED",
                source_verification="VENDOR_ONLY",  # powinno zostać skorygowane
                facts=[
                    CitedPoint(
                        text="Narzędzie uruchamia testy lokalnie.",
                        source_url=a_primary.url,
                        source_name=a_primary.source_name,
                    )
                ],
                reality_check=[
                    CitedPoint(
                        text="Testy na CPU są wolniejsze.",
                        source_url=a_indep.url,
                        source_name=a_indep.source_name,
                    )
                ],
                coverage_status="FULL_TEXT",
            ),
            TopicSynthesis(
                topic_headline_pl="Komentarz o kosztach wdrożeń",
                summary_pl="Jedno źródło sceptyczne opisuje koszty API.",
                evidence_tier="ANALYSIS",
                source_verification="VERIFIED_MULTI",  # powinno zostać skorygowane
                facts=[
                    CitedPoint(
                        text="Koszty rosną przy długim kontekście.",
                        source_url=a_skeptic.url,
                        source_name=a_skeptic.source_name,
                    )
                ],
                coverage_status="FULL_TEXT",
            ),
        ]
    )

    res = validate_digest(digest, [a_primary, a_indep, a_skeptic])
    assert res.is_valid
    assert res.digest.topics[0].source_verification == "VENDOR_ONLY"
    assert res.digest.topics[1].source_verification == "VERIFIED_MULTI"
    assert res.digest.topics[2].source_verification == "COMMENTARY_ONLY"
    assert sum(1 for i in res.issues if i.code == "SOURCE_VERIFICATION_ADJUSTED") == 3


def test_unknown_urls_and_empty_reality_check_are_rejected() -> None:
    a_primary = _make_article("hf", "PRIMARY", "https://huggingface.co/blog/x")
    digest = DigestOutput(
        topics=[
            TopicSynthesis(
                topic_headline_pl="Nowy pakiet ewaluacji",
                facts=[
                    CitedPoint(
                        text="Poprawny fakt.",
                        source_url=a_primary.url,
                        source_name=a_primary.source_name,
                    ),
                    CitedPoint(
                        text="Zmyślony fakt.",
                        source_url="https://fake.example.com/nope",
                        source_name="Fake",
                    ),
                ],
                reality_check=[
                    CitedPoint(
                        text="Zmyślone ograniczenie.",
                        source_url="https://fake.example.com/rc",
                        source_name="Fake",
                    )
                ],
                quotes=[
                    CitedPoint(
                        text="Zmyślony cytat.",
                        source_url="https://fake.example.com/q",
                        source_name="Fake",
                    )
                ],
                coverage_status="FULL_TEXT",
            )
        ],
        secondary_topics=[
            SecondaryTopic(
                topic_headline_pl="Wątek dodatkowy",
                summary_pl="Opis.",
                sources=[
                    SecondarySource(
                        source_name="HF",
                        source_url=a_primary.url,
                        role="PRIMARY",
                    ),
                    SecondarySource(
                        source_name="Fake",
                        source_url="https://fake.example.com/sec",
                        role="SKEPTIC",
                    ),
                ],
            )
        ],
    )

    res = validate_digest(digest, [a_primary])
    assert not res.is_valid
    assert len(res.digest.topics[0].facts) == 1
    assert res.digest.topics[0].reality_check is None
    assert res.digest.topics[0].quotes == []
    assert len(res.digest.secondary_topics[0].sources) == 1
    codes = {i.code for i in res.issues}
    assert "UNKNOWN_SOURCE_URL" in codes
    assert "REALITY_CHECK_EMPTY_AFTER_FILTER" in codes


def test_coverage_status_downgraded_and_max_topics_trimmed() -> None:
    a_snip = _make_article("simon", "INDEPENDENT", "https://simon.net/s", "SNIPPET_ONLY")
    topics = [
        TopicSynthesis(
            topic_headline_pl=f"Wątek {i}",
            facts=[
                CitedPoint(
                    text="Fakt.",
                    source_url=a_snip.url,
                    source_name=a_snip.source_name,
                )
            ],
            coverage_status="FULL_TEXT",
        )
        for i in range(9)
    ]
    res = validate_digest(DigestOutput(topics=topics), [a_snip])
    assert not res.is_valid
    assert len(res.digest.topics) == 7
    assert res.digest.topics[0].coverage_status == "SNIPPET_ONLY"
    codes = {i.code for i in res.issues}
    assert "TOO_MANY_TOPICS" in codes
    assert "COVERAGE_STATUS_OVERSTATED" in codes


def test_microcopy_and_hype_warnings_with_allowlist() -> None:
    a_primary = _make_article("openai", "PRIMARY", "https://openai.com/x")
    digest = DigestOutput(
        topics=[
            TopicSynthesis(
                topic_headline_pl="Rewolucyjny model OPENAI i PYTORCH!",
                summary_pl="To absolutny game-changer oraz BARDZO duży sukces.",
                is_continuation=False,
                whats_new_pl="Nie powinno zostać.",
                facts=[
                    CitedPoint(
                        text="Spokojny opis bez krzyku.",
                        source_url=a_primary.url,
                        source_name=a_primary.source_name,
                    )
                ],
                coverage_status="FULL_TEXT",
            )
        ]
    )
    res = validate_digest(digest, [a_primary])
    assert res.is_valid  # same ostrzeżenia
    assert res.digest.topics[0].whats_new_pl is None
    codes = {i.code for i in res.issues}
    assert "MICROCOPY_EXCLAMATION" in codes
    assert "MICROCOPY_ALL_CAPS" in codes
    assert "HYPE_LANGUAGE" in codes
    all_caps_msgs = [i.message for i in res.issues if i.code == "MICROCOPY_ALL_CAPS"]
    assert all("OPENAI" not in m and "PYTORCH" not in m for m in all_caps_msgs)
    assert any("BARDZO" in m for m in all_caps_msgs)


def test_topic_with_no_verified_sources_is_removed() -> None:
    a_primary = _make_article("openai", "PRIMARY", "https://openai.com/real")
    digest = DigestOutput(
        topics=[
            TopicSynthesis(
                topic_headline_pl="Wątek wyłącznie z halucynacjami",
                facts=[
                    CitedPoint(
                        text="Zmyślony fakt.",
                        source_url="https://fake.example.com/1",
                        source_name="Fake",
                    )
                ],
                reality_check=[
                    CitedPoint(
                        text="Zmyślona krytyka.",
                        source_url="https://fake.example.com/2",
                        source_name="Fake",
                    )
                ],
                quotes=[
                    CitedPoint(
                        text="Zmyślony cytat.",
                        source_url="https://fake.example.com/3",
                        source_name="Fake",
                    )
                ],
                coverage_status="FULL_TEXT",
            ),
            TopicSynthesis(
                topic_headline_pl="Poprawny wątek",
                facts=[
                    CitedPoint(
                        text="Prawdziwy fakt.",
                        source_url=a_primary.url,
                        source_name=a_primary.source_name,
                    )
                ],
                coverage_status="FULL_TEXT",
            ),
        ]
    )
    res = validate_digest(digest, [a_primary])
    assert not res.is_valid
    assert len(res.digest.topics) == 1
    assert res.digest.topics[0].topic_headline_pl == "Poprawny wątek"
    assert any(i.code == "TOPIC_NO_VERIFIED_SOURCES" for i in res.issues)
