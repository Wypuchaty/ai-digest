from __future__ import annotations

from datetime import datetime, timezone

import httpx

from src.fetcher import (
    SOURCES_PATH,
    UNDATED_FEED_MAX_ITEMS,
    enrich_articles_full_text,
    fetch_all_feeds,
    load_sources,
    normalize_url,
)
from src.models import Article, SourceConfig


def test_load_sources_has_18_entries() -> None:
    sources = load_sources(SOURCES_PATH)
    assert len(sources) == 18
    roles = {s.role for s in sources}
    assert roles == {"PRIMARY", "INDEPENDENT", "SKEPTIC"}
    assert any(s.language == "pl" for s in sources)


def test_normalize_url_strips_tracking_and_trailing_slash() -> None:
    raw = "https://Example.COM/post/?utm_source=rss&utm_medium=feed&fbclid=123&id=42"
    assert normalize_url(raw) == "https://example.com/post?id=42"
    assert normalize_url("https://example.com/article/") == "https://example.com/article"


def test_fetch_all_feeds_window_dedup_and_http_error() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0"><channel><title>Test Feed</title>
      <item>
        <title>Recent Item 1</title>
        <link>https://example.com/a/?utm_source=x</link>
        <pubDate>Thu, 24 Dec 2026 10:00:00 GMT</pubDate>
        <description>Short summary</description>
      </item>
      <item>
        <title>Duplicate Item 1</title>
        <link>https://example.com/a</link>
        <pubDate>Thu, 24 Dec 2026 11:00:00 GMT</pubDate>
        <description>Duplicate entry</description>
      </item>
      <item>
        <title>Old Item</title>
        <link>https://example.com/old</link>
        <pubDate>Mon, 01 Dec 2026 10:00:00 GMT</pubDate>
        <description>Too old for 168h</description>
      </item>
    </channel></rss>"""

    def handler(request: httpx.Request) -> httpx.Response:
        if "ok.xml" in str(request.url):
            return httpx.Response(200, text=rss_xml)
        return httpx.Response(500, text="Server error")

    sources = [
        SourceConfig(
            id="ok_src",
            name="OK Feed",
            role="PRIMARY",
            language="en",
            rss_url="https://example.com/ok.xml",
        ),
        SourceConfig(
            id="err_src",
            name="Broken Feed",
            role="SKEPTIC",
            language="en",
            rss_url="https://example.com/err.xml",
        ),
    ]
    now_utc = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        statuses, articles = fetch_all_feeds(
            sources,
            hours=168,
            only_recent=True,
            client=client,
            now_utc=now_utc,
        )

    assert len(statuses) == 2
    assert statuses[0].coverage_status == "SNIPPET_ONLY"
    assert statuses[0].recent_count == 2
    assert statuses[1].coverage_status == "ERROR"
    assert statuses[1].error == "HTTP 500"
    assert [a.normalized_url for a in articles] == ["https://example.com/a"]


def test_fetch_all_feeds_limits_undated_items() -> None:
    items_xml = "".join(
        f"""
        <item>
          <title>Undated {i}</title>
          <link>https://developers.example.com/post-{i}</link>
          <description>No pubDate entry {i}</description>
        </item>"""
        for i in range(UNDATED_FEED_MAX_ITEMS + 3)
    )
    rss_xml = f'<?xml version="1.0"?><rss version="2.0"><channel>{items_xml}</channel></rss>'

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=rss_xml)

    sources = [
        SourceConfig(
            id="gdev",
            name="Google Dev Test",
            role="PRIMARY",
            language="en",
            rss_url="https://developers.example.com/rss/",
        )
    ]
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        statuses, articles = fetch_all_feeds(
            sources,
            hours=168,
            only_recent=True,
            include_undated_top=True,
            client=client,
        )

    assert len(articles) == UNDATED_FEED_MAX_ITEMS
    assert statuses[0].recent_count == UNDATED_FEED_MAX_ITEMS
    assert all(a.published_utc is None and a.is_recent for a in articles)


def test_enrich_articles_full_text() -> None:
    long_body = (
        "Ten akapit zawiera szczegółowy opis techniczny nowego serwera MCP "
        "do lokalnej ewaluacji agentów kodujących bez zależności od chmury. "
    ) * 12
    html_page = f"<html><body><article><p>{long_body}</p></article></body></html>"

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text=html_page)

    article = Article(
        source_id="src1",
        source_name="Source 1",
        role="PRIMARY",
        language="pl",
        title="Test",
        url="https://example.com/full",
        normalized_url="https://example.com/full",
        is_recent=True,
        text="Krótki skrót",
        char_len=12,
        coverage_status="SNIPPET_ONLY",
    )
    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        result = enrich_articles_full_text([article], client=client)

    assert len(result) == 1
    assert result[0].coverage_status == "FULL_TEXT"
    assert result[0].char_len >= 900
