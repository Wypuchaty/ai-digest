from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from pathlib import Path

import pytest

import run as run_cli
from src.llm_pipeline import save_digest_json
from src.models import (
    Article,
    CitedPoint,
    DigestArtifact,
    DigestOutput,
    FeedStatus,
    SecondarySource,
    SecondaryTopic,
    TopicSynthesis,
    ValidationIssue,
)
from src.renderer import (
    render_digest_html,
    render_from_json_file,
    render_newsletter_html,
    sanitize_url,
    save_digest_html,
    scan_digest_issues,
    sync_archive_and_navigation,
)

FIXED_NOW = datetime(2026, 12, 25, 8, 30, 0, tzinfo=timezone.utc)


def _sample_artifact(
    *,
    topics: list[TopicSynthesis] | None = None,
    feed_statuses: list[FeedStatus] | None = None,
    issues: list[ValidationIssue] | None = None,
) -> DigestArtifact:
    if topics is None:
        topics = [
            TopicSynthesis(
                topic_headline_pl="OpenAI publikuje nowy zestaw narzędzi do ewaluacji agentów",
                summary_pl=(
                    "Nowa biblioteka pozwala uruchamiać powtarzalne testy regresji dla agentów "
                    "w środowisku lokalnym. Narzędzie jest dostępne na licencji MIT."
                ),
                category="NARZEDZIA",
                evidence_tier="SHIPPED",
                source_verification="VERIFIED_MULTI",
                practical_takeaway_pl=(
                    "Zespoły mogą wpiąć deterministyczne evals do CI bez zależności od płatnej chmury."
                ),
                facts=[
                    CitedPoint(
                        text="Pakiet obsługuje lokalne uruchamianie zestawów testów dla modeli przez API.",
                        source_url="https://openai.test/evals",
                        source_name="OpenAI News",
                    ),
                    CitedPoint(
                        text="Niezależne testy potwierdziły stabilność wyników na małych zbiorach.",
                        source_url="https://simonwillison.test/evals",
                        source_name="Simon Willison's Weblog",
                    ),
                ],
                reality_check=[
                    CitedPoint(
                        text="Brakuje wbudowanych metryk dla długich sesji wielokrokowych i kosztów tokenów.",
                        source_url="https://aisnakeoil.test/evals",
                        source_name="AI Snake Oil",
                    )
                ],
                coverage_status="FULL_TEXT",
            )
        ]
    if feed_statuses is None:
        feed_statuses = [
            FeedStatus(
                id="openai",
                name="OpenAI News",
                role="PRIMARY",
                rss_url="https://openai.test/rss",
                http_status=200,
                total_entries=10,
                recent_count=3,
                avg_chars=1400,
                coverage_status="FULL_TEXT",
            ),
            FeedStatus(
                id="simon",
                name="Simon Willison's Weblog",
                role="INDEPENDENT",
                rss_url="https://simonwillison.test/rss",
                http_status=200,
                total_entries=12,
                recent_count=5,
                avg_chars=1600,
                coverage_status="FULL_TEXT",
            ),
            FeedStatus(
                id="aisnakeoil",
                name="AI Snake Oil",
                role="SKEPTIC",
                rss_url="https://aisnakeoil.test/rss",
                http_status=200,
                total_entries=4,
                recent_count=2,
                avg_chars=2200,
                coverage_status="FULL_TEXT",
            ),
        ]
    return DigestArtifact(
        generated_at_utc=FIXED_NOW,
        window_hours=168,
        stage1_model="gemini-3.5-flash-lite",
        stage2_model="gemini-3.8-flash",
        input_article_count=10,
        selected_cluster_count=len(topics),
        is_valid=not any(i.severity == "error" for i in (issues or [])),
        issues=issues or [],
        feed_statuses=feed_statuses,
        digest=DigestOutput(topics=topics),
    )


def _extract_style_block(html_text: str) -> str:
    match = re.search(r"<style>(.*?)</style>", html_text, flags=re.DOTALL | re.IGNORECASE)
    assert match is not None, "Brak sekcji <style> w wyrenderowanym HTML."
    return match.group(1)


def _extract_visible_body_text(html_text: str) -> str:
    body_match = re.search(r"<body\b[^>]*>(.*?)</body>", html_text, flags=re.DOTALL | re.IGNORECASE)
    assert body_match is not None
    body = body_match.group(1)
    body = re.sub(r"<script.*?</script>", "", body, flags=re.DOTALL | re.IGNORECASE)
    body = re.sub(r"<style.*?</style>", "", body, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", body)
    return re.sub(r"\s+", " ", text).strip()


def _artifact_for_date(date_iso: str, topic_count: int) -> DigestArtifact:
    year, month, day = (int(part) for part in date_iso.split("-"))
    dt = datetime(year, month, day, 8, 30, 0, tzinfo=timezone.utc)
    topics = [
        TopicSynthesis(
            topic_headline_pl=f"Wątek {idx} z wydania {date_iso}",
            summary_pl=" ".join(["słowo"] * (180 if idx == 1 else 20)),
            category="MODELE",
            evidence_tier="SHIPPED",
            source_verification="VENDOR_ONLY",
            facts=[
                CitedPoint(
                    text="Fakt testowy.",
                    source_url=f"https://openai.test/{date_iso}/{idx}",
                    source_name="OpenAI News",
                )
            ],
            reality_check=None,
            coverage_status="FULL_TEXT",
        )
        for idx in range(1, topic_count + 1)
    ]
    return DigestArtifact(
        generated_at_utc=dt,
        window_hours=168,
        stage1_model="gemini-3.5-flash-lite",
        stage2_model="gemini-3.8-flash",
        input_article_count=max(1, topic_count),
        selected_cluster_count=topic_count,
        is_valid=True,
        issues=[],
        feed_statuses=[
            FeedStatus(
                id="openai",
                name="OpenAI News",
                role="PRIMARY",
                rss_url="https://openai.test/rss",
                http_status=200,
                total_entries=10,
                recent_count=4,
                avg_chars=1200,
                coverage_status="FULL_TEXT",
            )
        ],
        digest=DigestOutput(topics=topics),
    )


def test_render_digest_and_roundtrip_from_json(tmp_path: Path) -> None:
    artifact = _sample_artifact()
    json_path = save_digest_json(artifact, output_dir=tmp_path)
    html_path = render_from_json_file(json_path, output_dir=tmp_path)

    assert html_path.name == "digest_2026-12-25.html"
    assert html_path.exists()

    content = html_path.read_text(encoding="utf-8")
    assert "AI Digest" in content
    assert "2026-12-25" in content
    assert "ostatnie 168 godzin" in content
    assert "OpenAI publikuje nowy zestaw narzędzi do ewaluacji agentów" in content
    assert "Zespoły mogą wpiąć deterministyczne evals do CI" in content
    assert '<article class="story" id="story-1" data-story-id="story-1">' in content
    assert "https://openai.test/evals" in content
    assert "https://simonwillison.test/evals" in content
    assert "https://aisnakeoil.test/evals" in content

    embedded = re.search(
        r'<script id="digest-data" type="application/json">(.*?)</script>',
        content,
        flags=re.DOTALL,
    )
    assert embedded is not None
    parsed = json.loads(embedded.group(1))
    assert parsed["schema_version"] == "1.0"
    assert parsed["window_hours"] == 168
    assert len(parsed["digest"]["topics"]) == 1


def test_audhd_hci_invariants_in_rendered_html() -> None:
    artifact = _sample_artifact()
    rendered = render_digest_html(artifact)
    css = _extract_style_block(rendered)

    assert "#F4EFE6" in css
    assert "#FAF7F2" in css
    assert "#1F2428" in css
    assert "--shadow-card:" in css
    assert "data-theme-choice" not in rendered
    assert 'class="theme-panel"' not in rendered
    for removed_theme in ("light-high", "dark-soft", "dark-high"):
        assert removed_theme not in css

    assert re.search(r"#(?:fff(?:fff)?|000(?:000)?)\b", css, flags=re.IGNORECASE) is None
    assert re.search(r"font-style\s*:\s*italic", css, flags=re.IGNORECASE) is None
    assert "prefers-reduced-motion" in css
    assert "line-height: 1.6" in css
    assert "font-size: 100%;" in css
    assert "--fs-body: 1.125rem;" in css
    assert "font-size: 23px;" not in css
    assert "Plus Jakarta Sans" in css
    assert "fonts.googleapis.com" in rendered
    assert 'media="(min-width: 900px)"' in rendered
    assert "Google Sans" in css

    for summary in re.findall(r"<summary>(.*?)</summary>", rendered, flags=re.DOTALL | re.IGNORECASE):
        assert re.search(r"<h[23]\b", summary, flags=re.IGNORECASE) is None

    visible_text = _extract_visible_body_text(rendered)
    assert "!" not in visible_text

    assert "<footer" in rendered
    assert "Zakończ przegląd na dziś" in rendered
    assert "Cofnij" in rendered


def test_evidence_tiers_categories_and_vendor_only_label() -> None:
    vendor_topic = TopicSynthesis(
        topic_headline_pl="Zapowiedź nowego modelu chmurowego",
        summary_pl="Producent przedstawił zapowiedź modelu planowanego na kolejny kwartał.",
        category="MODELE",
        evidence_tier="ANNOUNCED",
        source_verification="VENDOR_ONLY",
        facts=[
            CitedPoint(
                text="Model ma być dostępny przez API po zakończeniu testów.",
                source_url="https://openai.test/preview",
                source_name="OpenAI News",
            )
        ],
        reality_check=None,
        coverage_status="FULL_TEXT",
    )
    analysis_topic = TopicSynthesis(
        topic_headline_pl="Przegląd kosztów wnioskowania w systemach RAG",
        summary_pl="Analiza porównuje opóźnienia i koszty pamięci dla popularnych silników.",
        category="BADANIA",
        evidence_tier="ANALYSIS",
        source_verification="COMMENTARY_ONLY",
        facts=[
            CitedPoint(
                text="Kwantytyzacja ogranicza zużycie VRAM kosztem niewielkiej straty jakości.",
                source_url="https://simonwillison.test/rag-cost",
                source_name="Simon Willison's Weblog",
            )
        ],
        reality_check=None,
        coverage_status="SNIPPET_ONLY",
    )
    policy_topic = TopicSynthesis(
        topic_headline_pl="Nowe wytyczne dla dokumentacji modeli",
        category="BEZPIECZENSTWO_I_PRAWO",
        evidence_tier="SHIPPED",
        source_verification="VERIFIED_MULTI",
        facts=[],
        reality_check=None,
        coverage_status="FULL_TEXT",
    )
    market_topic = TopicSynthesis(
        topic_headline_pl="Zmiany w zespołach inżynierskich",
        category="RYNEK_I_PRACA",
        evidence_tier="ANALYSIS",
        source_verification="VERIFIED_MULTI",
        facts=[],
        reality_check=None,
        coverage_status="FULL_TEXT",
    )

    rendered = render_digest_html(
        _sample_artifact(topics=[vendor_topic, analysis_topic, policy_topic, market_topic])
    )

    assert "badge-tier--announced" in rendered
    assert "Zapowiedź" in rendered
    assert "badge-tier--analysis" in rendered
    assert "Analiza" in rendered
    assert "badge-tier--shipped" in rendered
    assert "Wydane" in rendered

    for cat_label in ("Modele", "Badania", "Bezpieczeństwo i prawo", "Rynek i praca"):
        assert f'<span class="badge-category">{cat_label}</span>' in rendered

    assert "Tylko komunikat producenta — brak niezależnej weryfikacji" in rendered
    assert "badge-verification--vendor" in rendered
    assert "badge-verification--commentary" in rendered
    assert "Tylko skrót RSS" in rendered
    assert "Ten wątek powstał wyłącznie na podstawie krótkich opisów RSS." in rendered
    assert "Przekazane źródła nie wskazują dodatkowych ograniczeń ani głosów krytycznych." in rendered


def test_verified_multi_hides_vendor_only_label_and_shows_three_role_coverage() -> None:
    rendered = render_digest_html(_sample_artifact())
    assert 'class="badge-verification badge-verification--vendor"' not in rendered
    assert "Tylko komunikat producenta — brak niezależnej weryfikacji" not in rendered
    assert "coverage-segment--primary" in rendered
    assert "coverage-segment--independent" in rendered
    assert "coverage-segment--skeptic" in rendered
    assert "Pierwotne: 1" in rendered
    assert "Niezależne: 1" in rendered
    assert "Sceptyczne: 1" in rendered
    assert "<h3>Reality check</h3>" in rendered
    assert "W praktyce" in rendered


def test_empty_topics_and_amber_status_panel() -> None:
    feed_error = FeedStatus(
        id="the-register",
        name="The Register — AI & ML",
        role="SKEPTIC",
        rss_url="https://theregister.test/rss",
        http_status=503,
        recent_count=0,
        coverage_status="ERROR",
        error="HTTP 503",
    )
    issue = ValidationIssue(
        severity="warning",
        code="HYPE_LANGUAGE",
        message="Wątek 0: wykryto słowo hajpowe.",
        topic_index=0,
    )
    rendered = render_digest_html(
        _sample_artifact(topics=[], feed_statuses=[feed_error], issues=[issue])
    )

    assert "Brak wybranych wątków w tym oknie czasowym." in rendered
    assert "status-panel notice-amber" in rendered
    assert "The Register — AI &amp; ML" in rendered
    assert "HTTP 503" in rendered
    assert "HYPE_LANGUAGE" in rendered
    assert "Kanały: 0 aktywnych, 1 z błędem" in rendered


def test_security_xss_and_url_sanitization() -> None:
    assert sanitize_url("javascript:alert(1)") is None
    assert sanitize_url("data:text/html,<script>") is None
    assert sanitize_url("https://example.org/ai") == "https://example.org/ai"
    assert sanitize_url("http://example.org/ai") == "http://example.org/ai"

    malicious_topic = TopicSynthesis(
        topic_headline_pl="<script>alert(1)</script> Tytuł",
        facts=[
            CitedPoint(
                text="Tekst z </script><img src=x onerror=alert(2)>",
                source_url="javascript:alert(3)",
                source_name="Złe źródło",
            )
        ],
        reality_check=None,
        coverage_status="FULL_TEXT",
    )
    rendered = render_digest_html(_sample_artifact(topics=[malicious_topic]))

    assert "<script>alert(1)</script>" not in rendered
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in rendered
    assert 'href="javascript:' not in rendered

    embedded = re.search(
        r'<script id="digest-data" type="application/json">(.*?)</script>',
        rendered,
        flags=re.DOTALL,
    )
    assert embedded is not None
    assert "<\\/script>" in embedded.group(1)
    parsed = json.loads(embedded.group(1))
    assert "<script>alert(1)</script>" in parsed["digest"]["topics"][0]["topic_headline_pl"]


def test_density_read_toggle_copy_markdown_and_shortcuts() -> None:
    topic = _sample_artifact().digest.topics[0].model_copy(
        update={
            "quotes": [
                CitedPoint(
                    text="Deterministyczne testy ułatwiają ocenę zmian promptów.",
                    source_url="https://simonwillison.test/evals",
                    source_name="Simon Willison's Weblog",
                ),
                CitedPoint(
                    text="„Niebezpieczny cytat.”",
                    source_url="javascript:alert(1)",
                    source_name="Niepewne źródło",
                ),
            ],
            "timeline": [
                "Opublikowano specyfikację formatu zadań.",
                "Wydano pierwszą wersję pakietu.",
            ],
            "is_continuation": True,
            "whats_new_pl": "Dodano obsługę lokalnych modeli.",
        }
    )
    rendered = render_digest_html(_sample_artifact(topics=[topic]))
    css = _extract_style_block(rendered)

    assert "aid_density" in rendered
    assert "Szybki skan" in rendered
    assert "aid_read_" in rendered
    assert 'data-action="toggle-read"' in rendered
    assert 'command="--copy-markdown"' in rendered
    assert 'commandfor="story-1"' in rendered
    assert "Kopiuj jako Markdown" in rendered
    assert 'id="audio-bar"' not in rendered
    assert 'id="mute-panel"' not in rendered
    assert "story-mute-shield" not in rendered
    assert "speechSynthesis" not in rendered
    assert "aid_muted_keywords" not in rendered
    assert "Skróty klawiszowe" in rendered
    assert "<kbd>j</kbd>" in rendered
    assert "<kbd>k</kbd>" in rendered
    assert "<kbd>Enter</kbd>" in rendered
    assert "<kbd>r</kbd>" in rendered
    assert '.story[data-active="true"]' in css
    assert 'tag === "INPUT"' in rendered
    assert 'tag === "TEXTAREA"' in rendered
    assert 'tag === "SELECT"' in rendered
    assert "isComposing" in rendered
    assert "Kontynuacja" in rendered
    assert "Dodano obsługę lokalnych modeli." in rendered
    assert "Kluczowe cytaty" in rendered
    assert "Jak do tego doszło" in rendered
    assert "„„" not in rendered
    assert 'href="javascript:' not in rendered

    md_match = re.search(
        r'<script id="digest-markdown" type="application/json">(.*?)</script>',
        rendered,
        flags=re.DOTALL,
    )
    assert md_match is not None
    md = json.loads(md_match.group(1))["story-1"]
    assert "## OpenAI publikuje nowy zestaw narzędzi do ewaluacji agentów" in md
    assert "Poziom: Wydane | Kategoria: Narzędzia | Weryfikacja: Zweryfikowane wieloźródłowo" in md
    assert "### W praktyce" in md
    assert "### Fakty" in md
    assert "### Reality check" in md
    assert "### Kluczowe cytaty" in md
    assert "### Jak do tego doszło" in md
    assert "1. Opublikowano specyfikację formatu zadań." in md
    assert "javascript:" not in md


def test_more_from_the_week_section_and_newsletter_audhd() -> None:
    artifact = _sample_artifact()
    artifact.digest.secondary_topics = [
        SecondaryTopic(
            topic_headline_pl="Nowa wersja narzędzia do lokalnego uruchamiania modeli",
            summary_pl="Aktualizacja poprawia obsługę pamięci na kartach z 8 GB VRAM.",
            category="NARZEDZIA",
            evidence_tier="SHIPPED",
            sources=[
                SecondarySource(
                    source_name="Hugging Face Blog",
                    source_url="https://hf.test/local",
                    role="PRIMARY",
                ),
                SecondarySource(
                    source_name="Rewolucja AI",
                    source_url="javascript:alert(1)",
                    role="INDEPENDENT",
                ),
            ],
        )
    ]

    rendered = render_digest_html(artifact)
    assert '<details class="more-stories-panel" id="more-stories-panel">' in rendered
    assert '<details class="more-stories-panel" id="more-stories-panel" open' not in rendered
    assert "Więcej z tygodnia: +1" in rendered
    more_section_match = re.search(
        r'<details class="more-stories-panel" id="more-stories-panel">(.*?)</details>',
        rendered,
        flags=re.DOTALL,
    )
    assert more_section_match is not None
    more_section_html = more_section_match.group(1)
    assert "badge-tier" not in more_section_html
    assert "badge-category" not in more_section_html
    assert "secondary-source-role--primary" in rendered
    assert "secondary-source-role--independent" in rendered
    assert "Pierwotne" in rendered
    assert "Niezależne" in rendered
    assert 'href="https://hf.test/local"' in rendered
    assert 'href="javascript:' not in rendered
    assert "!" not in _extract_visible_body_text(rendered)

    newsletter = render_newsletter_html(artifact)
    assert "<script" not in newsletter.lower()
    assert "#FAF7F2" in newsletter
    assert "#1F2428" in newsletter
    assert re.search(r"#(?:fff(?:fff)?|000(?:000)?)\b", newsletter, flags=re.IGNORECASE) is None
    assert "Więcej z tygodnia" in newsletter
    assert "Reality check" in newsletter
    assert "W praktyce:" in newsletter
    assert 'href="javascript:' not in newsletter
    assert "!" not in _extract_visible_body_text(newsletter)


def test_time_travel_navigation_archive_rss_and_pwa(tmp_path: Path) -> None:
    (tmp_path / "poc_rss_report.json").write_text("{}", encoding="utf-8")
    (tmp_path / "digest_bad-date.html").write_text("<html></html>", encoding="utf-8")

    save_digest_html(_artifact_for_date("2026-12-11", 1), output_dir=tmp_path)
    save_digest_html(_artifact_for_date("2026-12-25", 3), output_dir=tmp_path)
    save_digest_html(_artifact_for_date("2026-12-18", 2), output_dir=tmp_path)

    issues = scan_digest_issues(tmp_path)
    assert [item.date_iso for item in issues] == ["2026-12-11", "2026-12-18", "2026-12-25"]

    html_11 = (tmp_path / "digest_2026-12-11.html").read_text(encoding="utf-8")
    html_18 = (tmp_path / "digest_2026-12-18.html").read_text(encoding="utf-8")
    html_25 = (tmp_path / "digest_2026-12-25.html").read_text(encoding="utf-8")

    assert 'rel="prev"' not in html_11
    assert html_11.count('href="digest_2026-12-18.html" rel="next"') == 2
    assert html_18.count('href="digest_2026-12-11.html" rel="prev"') == 2
    assert html_18.count('href="digest_2026-12-25.html" rel="next"') == 2
    assert html_25.count('href="digest_2026-12-18.html" rel="prev"') == 2
    assert 'rel="next"' not in html_25

    index_html = (tmp_path / "index.html").read_text(encoding="utf-8")
    assert "Zapisane wydania: 3" in index_html
    assert "!" not in _extract_visible_body_text(index_html)
    assert index_html.index("digest_2026-12-25.html") < index_html.index("digest_2026-12-18.html")
    assert index_html.index("digest_2026-12-18.html") < index_html.index("digest_2026-12-11.html")

    feed_path = tmp_path / "feed.xml"
    assert feed_path.is_file()
    root = ET.fromstring(feed_path.read_text(encoding="utf-8"))
    assert root.tag == "rss"
    items = root.findall("./channel/item")
    assert len(items) == 3
    assert items[0].findtext("title") == "AI Digest — 2026-12-25"
    assert items[0].findtext("link", "").endswith("digest_2026-12-25.html")

    for asset in (
        "manifest.webmanifest",
        "sw.js",
        "icon.svg",
        "icon-192.png",
        "icon-512.png",
        ".nojekyll",
    ):
        assert (tmp_path / asset).is_file(), f"Brak pliku PWA: {asset}"

    manifest = json.loads((tmp_path / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "AI Digest"
    assert manifest["background_color"] == "#F4EFE6"

    sw_js = (tmp_path / "sw.js").read_text(encoding="utf-8")
    assert 'url.pathname.endsWith(".xml")' in sw_js
    assert 'url.pathname.endsWith(".webmanifest")' in sw_js


def test_archive_index_empty_state_audhd(tmp_path: Path) -> None:
    index_path = sync_archive_and_navigation(tmp_path)
    content = index_path.read_text(encoding="utf-8")
    css = _extract_style_block(content)

    assert "#F4EFE6" in css
    assert "#FAF7F2" in css
    assert "#1F2428" in css
    assert "--shadow-card:" in css
    assert re.search(r"#(?:fff(?:fff)?|000(?:000)?)\b", css, flags=re.IGNORECASE) is None
    assert re.search(r"font-style\s*:\s*italic", css, flags=re.IGNORECASE) is None
    assert "font-size: 100%;" in css
    assert "--fs-body: 1.125rem;" in css
    assert "font-size: 23px;" not in css
    assert "Plus Jakarta Sans" in css
    assert "fonts.googleapis.com" in content
    assert 'media="(min-width: 900px)"' in content
    assert "Google Sans" in css
    assert "Brak zapisanych wydań w tym katalogu." in content
    assert "Zapisane wydania: 0" in content
    assert "!" not in _extract_visible_body_text(content)


def test_run_cli_dry_run_skips_llm(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    called_llm = False

    def _fail_pipeline(*_args, **_kwargs):
        nonlocal called_llm
        called_llm = True
        raise AssertionError("LLM pipeline nie powinien być wywoływany w --dry-run")

    sample_article = Article(
        source_id="openai",
        source_name="OpenAI News",
        role="PRIMARY",
        language="en",
        title="Sample release note",
        url="https://openai.test/release",
        normalized_url="https://openai.test/release",
        is_recent=True,
        text="Release notes.",
        char_len=14,
        coverage_status="SNIPPET_ONLY",
    )
    sample_status = FeedStatus(
        id="openai",
        name="OpenAI News",
        role="PRIMARY",
        rss_url="https://openai.test/rss",
        http_status=200,
        recent_count=1,
        coverage_status="SNIPPET_ONLY",
    )

    captured_hours: dict[str, int] = {}
    monkeypatch.setattr(run_cli, "load_sources", lambda _path: [])

    def _fake_fetch(_sources, **kwargs):
        captured_hours["hours"] = kwargs["hours"]
        return [sample_status], [sample_article]

    monkeypatch.setattr(run_cli, "fetch_all_feeds", _fake_fetch)
    monkeypatch.setattr(run_cli, "run_pipeline", _fail_pipeline)

    exit_code = run_cli.main(["--dry-run", "--output-dir", str(tmp_path), "--no-open"])
    assert exit_code == 0
    assert not called_llm
    assert captured_hours["hours"] == 168
    out = capsys.readouterr().out
    assert "Dry-run zakończony" in out
    assert "Sample release note" in out
    assert not (tmp_path / "index.html").exists()


def test_run_cli_from_json_and_export_email(tmp_path: Path) -> None:
    artifact = _sample_artifact()
    json_path = save_digest_json(artifact, output_dir=tmp_path)
    out_dir = tmp_path / "rendered"

    exit_code = run_cli.main(
        [
            "--from-json",
            str(json_path),
            "--output-dir",
            str(out_dir),
            "--no-open",
            "--export-email",
        ]
    )
    assert exit_code == 0
    assert (out_dir / "digest_2026-12-25.html").is_file()
    assert (out_dir / "index.html").is_file()
    assert (out_dir / "feed.xml").is_file()
    assert (out_dir / "newsletter_2026-12-25.html").is_file()


def test_run_cli_full_flow_defaults(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    artifact = _sample_artifact()
    captured: dict[str, object] = {}
    sample_article = Article(
        source_id="openai",
        source_name="OpenAI News",
        role="PRIMARY",
        language="en",
        title="Sample release note",
        url="https://openai.test/evals",
        normalized_url="https://openai.test/evals",
        is_recent=True,
        text="Release notes.",
        char_len=14,
        coverage_status="SNIPPET_ONLY",
    )

    monkeypatch.setattr(run_cli, "load_sources", lambda _path: [])

    def _fake_fetch(_sources, **kwargs):
        captured["hours"] = kwargs["hours"]
        return artifact.feed_statuses, [sample_article]

    def _fake_pipeline(_articles, **kwargs):
        captured["max_topics"] = kwargs["max_topics"]
        captured["window_hours"] = kwargs["window_hours"]
        return artifact

    monkeypatch.setattr(run_cli, "fetch_all_feeds", _fake_fetch)
    monkeypatch.setattr(run_cli, "run_pipeline", _fake_pipeline)

    exit_code = run_cli.main(["--output-dir", str(tmp_path), "--no-open"])
    assert exit_code == 0
    assert captured["hours"] == 168
    assert captured["window_hours"] == 168
    assert captured["max_topics"] == 7
    assert (tmp_path / "digest_2026-12-25.json").is_file()
    assert (tmp_path / "digest_2026-12-25.html").is_file()
    assert (tmp_path / "index.html").is_file()
    assert (tmp_path / "feed.xml").is_file()


def test_run_cli_aborts_on_empty_articles(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(run_cli, "load_sources", lambda _path: [])
    monkeypatch.setattr(run_cli, "fetch_all_feeds", lambda *_a, **_kw: ([], []))

    def _fail_pipeline(*_args, **_kwargs):
        raise AssertionError("LLM pipeline nie powinien uruchomić się bez artykułów.")

    monkeypatch.setattr(run_cli, "run_pipeline", _fail_pipeline)

    exit_code = run_cli.main(["--output-dir", str(tmp_path), "--no-open"])
    assert exit_code == 1
    assert "brak artykułów" in capsys.readouterr().err
    assert not list(tmp_path.glob("digest_*.json"))
    assert not list(tmp_path.glob("digest_*.html"))


def test_run_cli_aborts_on_empty_topics(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    empty_artifact = _sample_artifact(topics=[])
    sample_article = Article(
        source_id="openai",
        source_name="OpenAI News",
        role="PRIMARY",
        language="en",
        title="Sample",
        url="https://openai.test/sample",
        normalized_url="https://openai.test/sample",
        is_recent=True,
        text="Body",
        char_len=4,
        coverage_status="SNIPPET_ONLY",
    )
    monkeypatch.setattr(run_cli, "load_sources", lambda _path: [])
    monkeypatch.setattr(
        run_cli,
        "fetch_all_feeds",
        lambda *_a, **_kw: (empty_artifact.feed_statuses, [sample_article]),
    )
    monkeypatch.setattr(run_cli, "run_pipeline", lambda *_a, **_kw: empty_artifact)

    exit_code = run_cli.main(["--output-dir", str(tmp_path), "--no-open"])
    assert exit_code == 1
    assert "nie wygenerował żadnego wątku" in capsys.readouterr().err
    assert not list(tmp_path.glob("digest_*.json"))
    assert not list(tmp_path.glob("digest_*.html"))
