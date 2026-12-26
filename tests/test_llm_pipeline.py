from __future__ import annotations

import json
from datetime import date, datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.llm_pipeline import (
    build_dry_run_summary,
    load_recent_digest_context,
    run_pipeline,
    save_digest_json,
    select_and_group_topics,
    synthesize_digest,
)
from src.models import (
    Article,
    CitedPoint,
    DigestArtifact,
    DigestOutput,
    FeedStatus,
    Stage1Selection,
    TopicCluster,
    TopicSynthesis,
)


def _article(source_id: str, role: str, url: str, language: str = "en") -> Article:
    return Article(
        source_id=source_id,
        source_name=f"Name {source_id}",
        role=role,  # type: ignore[arg-type]
        language=language,
        title=f"Title {source_id}",
        url=url,
        normalized_url=url.rstrip("/"),
        is_recent=True,
        text="Szczegółowy opis techniczny nowego narzędzia.",
        char_len=1200,
        coverage_status="FULL_TEXT",
    )


class _FakeInteractions:
    def __init__(self, handler) -> None:
        self._handler = handler
        self.calls: list[dict[str, Any]] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        result = self._handler(kwargs)
        if isinstance(result, Exception):
            raise result
        return SimpleNamespace(output_text=result)


class _FakeClient:
    def __init__(self, handler) -> None:
        self.interactions = _FakeInteractions(handler)


def test_select_and_group_topics_sanitizes_urls_and_respects_limit() -> None:
    a1 = _article("hf", "PRIMARY", "https://huggingface.co/blog/t1")
    a2 = _article("simon", "INDEPENDENT", "https://simonwillison.net/t2")
    a3 = _article("ars", "SKEPTIC", "https://arstechnica.com/t3")

    payload = {
        "clusters": [
            {
                "working_title_pl": "Klaster 1",
                "rationale_pl": "Ważne narzędzie.",
                "article_urls": [a1.url, "https://fake.example.com/nope"],
            },
            {
                "working_title_pl": "Klaster z samymi fałszywymi URL",
                "rationale_pl": "Powinien odpaść.",
                "article_urls": ["https://fake.example.com/only-fake"],
            },
            {
                "working_title_pl": "Klaster 2",
                "rationale_pl": "Analiza.",
                "article_urls": [a2.url],
            },
            {
                "working_title_pl": "Klaster 3 (ponad limit)",
                "rationale_pl": "Przycięty.",
                "article_urls": [a3.url],
            },
        ]
    }
    client = _FakeClient(lambda _: json.dumps(payload))
    selection = select_and_group_topics([a1, a2, a3], client=client, max_topics=2)

    assert len(selection.clusters) == 2
    assert selection.clusters[0].article_urls == [a1.url]
    assert selection.clusters[1].article_urls == [a2.url]


def test_run_pipeline_splits_primary_secondary_and_validates() -> None:
    a_primary = _article("openai", "PRIMARY", "https://openai.com/news/a")
    a_indep = _article("simon", "INDEPENDENT", "https://simonwillison.net/b")
    a_pl = _article("rewolucjaai_pl", "INDEPENDENT", "https://rewolucjaai.com/c", "pl")

    def handler(kwargs):
        if "Limit wątków" in kwargs["input"]:
            return json.dumps(
                {
                    "clusters": [
                        {
                            "working_title_pl": "Wydanie API",
                            "rationale_pl": "Główny wątek.",
                            "article_urls": [a_primary.url],
                        },
                        {
                            "working_title_pl": "Analiza MCP",
                            "rationale_pl": "Dodatkowy wątek.",
                            "article_urls": [a_indep.url, a_pl.url],
                        },
                    ]
                }
            )
        return json.dumps(
            {
                "topic_headline_pl": "OpenAI udostępnia nowe API",
                "summary_pl": "Firma opublikowała nową wersję endpointu.",
                "category": "NARZEDZIA",
                "evidence_tier": "SHIPPED",
                "source_verification": "VERIFIED_MULTI",  # walidator zmieni na VENDOR_ONLY
                "facts": [
                    {
                        "text": "Endpoint działa od dzisiaj.",
                        "source_url": a_primary.url,
                        "source_name": a_primary.source_name,
                    }
                ],
                "reality_check": None,
                "practical_takeaway_pl": "Można uprościć konfigurację klienta.",
                "quotes": [],
                "timeline": [],
                "is_continuation": False,
                "whats_new_pl": None,
                "coverage_status": "FULL_TEXT",
            }
        )

    client = _FakeClient(handler)
    artifact = run_pipeline(
        [a_primary, a_indep, a_pl],
        client=client,
        max_topics=1,
        max_secondary_topics=10,
        enrich_full_text=False,
        now_utc=datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc),
    )

    assert artifact.is_valid
    assert len(artifact.digest.topics) == 1
    assert artifact.digest.topics[0].source_verification == "VENDOR_ONLY"
    assert len(artifact.digest.secondary_topics) == 1
    assert len(artifact.digest.secondary_topics[0].sources) == 2


def test_synthesize_digest_switches_to_fallback_model() -> None:
    a_primary = _article("hf", "PRIMARY", "https://huggingface.co/blog/fb")
    selection = Stage1Selection(
        clusters=[
            TopicCluster(
                working_title_pl="Nowy model open-weights",
                rationale_pl="Test fallbacku.",
                article_urls=[a_primary.url],
            )
        ]
    )

    def handler(kwargs):
        if kwargs["model"] == "gemini-3.8-flash":
            return RuntimeError("Model temporarily unavailable")
        return json.dumps(
            {
                "topic_headline_pl": "Opublikowano wagi modelu",
                "summary_pl": "Wagi są dostępne na Hugging Face.",
                "category": "MODELE",
                "evidence_tier": "SHIPPED",
                "source_verification": "VENDOR_ONLY",
                "facts": [
                    {
                        "text": "Licencja pozwala na użytek komercyjny.",
                        "source_url": a_primary.url,
                        "source_name": a_primary.source_name,
                    }
                ],
                "coverage_status": "FULL_TEXT",
            }
        )

    client = _FakeClient(handler)
    out = synthesize_digest(
        selection,
        [a_primary],
        client=client,
        model="gemini-3.8-flash",
        fallback_model="gemini-3.5-flash-lite",
    )
    assert len(out.topics) == 1
    assert [c["model"] for c in client.interactions.calls] == [
        "gemini-3.8-flash",
        "gemini-3.5-flash-lite",
    ]


def test_load_recent_digest_context_filters_by_date(tmp_path: Path) -> None:
    def _save(d: str, headline: str) -> None:
        art = DigestArtifact(
            generated_at_utc=datetime.fromisoformat(f"{d}T10:00:00+00:00"),
            stage1_model="m1",
            stage2_model="m2",
            input_article_count=5,
            selected_cluster_count=1,
            is_valid=True,
            digest=DigestOutput(
                topics=[
                    TopicSynthesis(
                        topic_headline_pl=headline,
                        summary_pl="Krótki opis.",
                        facts=[
                            CitedPoint(
                                text="Fakt.",
                                source_url="https://example.com/1",
                                source_name="Ex",
                            )
                        ],
                        coverage_status="FULL_TEXT",
                    )
                ]
            ),
        )
        (tmp_path / f"digest_{d}.json").write_text(
            art.model_dump_json(), encoding="utf-8"
        )

    _save("2026-12-11", "Tydzień 1")
    _save("2026-12-18", "Tydzień 2")
    _save("2026-12-25", "Bieżący")

    ctx = load_recent_digest_context(tmp_path, before_date=date(2026, 12, 25), max_editions=2)
    assert [item["date"] for item in ctx] == ["2026-12-18", "2026-12-11"]


def test_dry_run_summary_and_save_digest_json(tmp_path: Path) -> None:
    a1 = _article("openai", "PRIMARY", "https://openai.com/x")
    a2 = _article("rewolucjaai_pl", "INDEPENDENT", "https://rewolucjaai.com/y", "pl")
    statuses = [
        FeedStatus(
            id="openai",
            name="OpenAI",
            role="PRIMARY",
            language="en",
            rss_url="https://openai.com/rss",
            coverage_status="FULL_TEXT",
        ),
        FeedStatus(
            id="broken",
            name="Broken",
            role="SKEPTIC",
            language="en",
            rss_url="https://broken.example.com/rss",
            coverage_status="ERROR",
        ),
    ]
    summary = build_dry_run_summary([a1, a2], statuses)
    assert summary["article_count"] == 2
    assert summary["feed_errors"] == 1
    assert summary["by_role"] == {"PRIMARY": 1, "INDEPENDENT": 1}
    assert summary["by_language"] == {"en": 1, "pl": 1}

    artifact = DigestArtifact(
        generated_at_utc=datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc),
        stage1_model="m1",
        stage2_model="m2",
        input_article_count=2,
        selected_cluster_count=0,
        is_valid=True,
        digest=DigestOutput(topics=[]),
    )
    saved = save_digest_json(artifact, output_dir=tmp_path)
    assert saved == tmp_path / "digest_2026-12-25.json"
    assert saved.exists()


def test_synthesize_digest_retries_when_polish_diacritics_missing() -> None:
    article = _article("openai", "PRIMARY", "https://openai.com/news/diacritics")
    selection = Stage1Selection(
        clusters=[
            TopicCluster(
                working_title_pl="Test polskich znaków",
                rationale_pl="Weryfikacja ortografii.",
                article_urls=[article.url],
            )
        ]
    )
    ascii_topic = {
        "topic_headline_pl": "Anthropic wydaje nowe modele przy restrykcjach dotyczacych badan nad LLM",
        "summary_pl": (
            "Udostepniono modele przy nizszym koszcie uniemozliwiajacym naduzycia "
            "oraz zachowaniu cen bazowych za milion tokenow."
        ),
        "category": "MODELE",
        "evidence_tier": "SHIPPED",
        "source_verification": "VENDOR_ONLY",
        "facts": [
            {
                "text": "Model osiagnal lepszy wynik w benchmarku.",
                "source_url": article.url,
                "source_name": article.source_name,
            }
        ],
        "coverage_status": "FULL_TEXT",
    }
    fixed_topic = {
        **ascii_topic,
        "topic_headline_pl": "Anthropic wydaje nowe modele przy restrykcjach dotyczących badań nad LLM",
        "summary_pl": (
            "Udostępniono modele przy niższym koszcie uniemożliwiającym nadużycia "
            "oraz zachowaniu cen bazowych za milion tokenów."
        ),
    }

    responses = [json.dumps(ascii_topic), json.dumps(fixed_topic)]
    call_idx = 0

    def handler(_kwargs):
        nonlocal call_idx
        resp = responses[call_idx]
        call_idx += 1
        return resp

    client = _FakeClient(handler)
    digest = synthesize_digest(selection, [article], client=client)

    assert len(client.interactions.calls) == 2
    assert "UWAGA KOREKCYJNA" in client.interactions.calls[1]["input"]
    assert "ż" in digest.topics[0].summary_pl
    assert "ą" in digest.topics[0].topic_headline_pl


def test_select_and_group_topics_retries_when_polish_diacritics_missing() -> None:
    article = _article("openai", "PRIMARY", "https://openai.com/news/stage1-diacritics")
    ascii_selection = {
        "clusters": [
            {
                "working_title_pl": "Nowe narzedzie do testowania agentow AI w srodowisku lokalnym",
                "rationale_pl": "Wazne wydanie ulatwiajace uruchamianie badan regresji bez zaleznosci od chmury.",
                "article_urls": [article.url],
            }
        ]
    }
    fixed_selection = {
        "clusters": [
            {
                "working_title_pl": "Nowe narzędzie do testowania agentów AI w środowisku lokalnym",
                "rationale_pl": "Ważne wydanie ułatwiające uruchamianie badań regresji bez zależności od chmury.",
                "article_urls": [article.url],
            }
        ]
    }
    responses = [json.dumps(ascii_selection), json.dumps(fixed_selection)]
    call_idx = 0

    def handler(_kwargs):
        nonlocal call_idx
        resp = responses[call_idx]
        call_idx += 1
        return resp

    client = _FakeClient(handler)
    selection = select_and_group_topics(
        [article], client=client, max_topics=5, primary_topics=2
    )

    assert len(client.interactions.calls) == 2
    assert "Liczba wątków głównych (primary_topics): 2" in client.interactions.calls[0]["input"]
    assert "UWAGA KOREKCYJNA" in client.interactions.calls[1]["input"]
    assert "ę" in selection.clusters[0].working_title_pl


def test_synthesize_digest_retries_when_facts_lack_polish_diacritics() -> None:
    article = _article("openai", "PRIMARY", "https://openai.com/news/facts-diacritics")
    selection = Stage1Selection(
        clusters=[
            TopicCluster(
                working_title_pl="Test znaków w faktach",
                rationale_pl="Weryfikacja ortografii w ciele wątku.",
                article_urls=[article.url],
            )
        ]
    )
    ascii_facts_topic = {
        "topic_headline_pl": "Nowe narzędzie do ewaluacji",
        "summary_pl": "Opublikowano pakiet ułatwiający lokalne badania jakości modeli.",
        "category": "NARZEDZIA",
        "evidence_tier": "SHIPPED",
        "source_verification": "VENDOR_ONLY",
        "practical_takeaway_pl": "Zespoly moga uruchamiac testy bez zewnetrznej chmury.",
        "facts": [
            {
                "text": "Biblioteka wspiera zapisywanie wynikow oraz porownywanie wersji promptow w lokalnym pliku.",
                "source_url": article.url,
                "source_name": article.source_name,
            }
        ],
        "coverage_status": "FULL_TEXT",
    }
    fixed_topic = {
        **ascii_facts_topic,
        "practical_takeaway_pl": "Zespoły mogą uruchamiać testy bez zewnętrznej chmury.",
        "facts": [
            {
                "text": "Biblioteka wspiera zapisywanie wyników oraz porównywanie wersji promptów w lokalnym pliku.",
                "source_url": article.url,
                "source_name": article.source_name,
            }
        ],
    }
    responses = [json.dumps(ascii_facts_topic), json.dumps(fixed_topic)]
    call_idx = 0

    def handler(_kwargs):
        nonlocal call_idx
        resp = responses[call_idx]
        call_idx += 1
        return resp

    client = _FakeClient(handler)
    digest = synthesize_digest(selection, [article], client=client)

    assert len(client.interactions.calls) == 2
    assert "UWAGA KOREKCYJNA" in client.interactions.calls[1]["input"]
    assert "ł" in digest.topics[0].practical_takeaway_pl
    assert "ó" in digest.topics[0].facts[0].text
