from __future__ import annotations

import calendar
import json
import re
from datetime import datetime, timedelta, timezone
from html import unescape
from pathlib import Path
from typing import Any

import feedparser
import httpx
import trafilatura

ROOT = Path(__file__).resolve().parent
SOURCES_PATH = ROOT / "config" / "sources.json"
OUTPUT_PATH = ROOT / "output" / "poc_rss_report.json"

WINDOW_HOURS = 168  # 7 dni
FULL_TEXT_THRESHOLD = 900

HEADERS = {
    "User-Agent": "AIDigestMVP/0.1 (+personal anti-hype weekly RSS verifier)"
}
BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9,pl;q=0.8",
}


def strip_html(raw: str) -> str:
    if not raw:
        return ""
    text = re.sub(r"<[^>]+>", " ", raw)
    return re.sub(r"\s+", " ", unescape(text)).strip()


def extract_entry_text(entry: Any) -> str:
    parts: list[str] = []
    if entry.get("content"):
        for c in entry.content:
            val = c.get("value", "") if isinstance(c, dict) else ""
            if val:
                parts.append(val)
    if entry.get("summary"):
        parts.append(entry.summary)
    if entry.get("description"):
        parts.append(entry.description)
    cleaned = [strip_html(p) for p in parts if p]
    return max(cleaned, key=len, default="")


def parse_entry_dt(entry: Any) -> datetime | None:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if not parsed:
        return None
    return datetime.fromtimestamp(calendar.timegm(parsed), tz=timezone.utc)


def probe_trafilatura(url: str, html_client: httpx.Client) -> dict[str, Any]:
    if not url:
        return {"ok": False, "chars": 0, "error": "empty_url"}
    try:
        resp = html_client.get(url, timeout=12.0)
        if resp.status_code != 200:
            return {"ok": False, "http_status": resp.status_code, "chars": 0}
        extracted = trafilatura.extract(
            resp.text,
            include_comments=False,
            include_tables=False,
            deduplicate=True,
        ) or ""
        cleaned = re.sub(r"\s+", " ", extracted).strip()
        return {
            "ok": len(cleaned) >= FULL_TEXT_THRESHOLD,
            "http_status": resp.status_code,
            "chars": len(cleaned),
            "status": "FULL_TEXT" if len(cleaned) >= FULL_TEXT_THRESHOLD else "SNIPPET_ONLY",
        }
    except Exception as exc:
        return {"ok": False, "chars": 0, "error": str(exc)}


def main() -> int:
    sources = json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
    now_utc = datetime.now(timezone.utc)
    cutoff = now_utc - timedelta(hours=WINDOW_HOURS)
    report_items: list[dict[str, Any]] = []

    with (
        httpx.Client(headers=HEADERS, follow_redirects=True, timeout=15.0) as rss_client,
        httpx.Client(headers=BROWSER_HEADERS, follow_redirects=True, timeout=12.0) as html_client,
    ):
        for src in sources:
            item: dict[str, Any] = {
                "id": src["id"],
                "name": src["name"],
                "role": src["role"],
                "rss_url": src["rss_url"],
                "http_status": None,
                "total_entries": 0,
                "last_7d": 0,
                "avg_chars_rss": 0,
                "rss_status": "ERROR",
                "trafilatura_sample": None,
                "latest_entry_utc": None,
                "error": None,
            }
            try:
                resp = rss_client.get(src["rss_url"])
                item["http_status"] = resp.status_code
                if resp.status_code != 200:
                    item["error"] = f"HTTP {resp.status_code}"
                    report_items.append(item)
                    print(f"[ERR ] {src['id']:22s} HTTP {resp.status_code}")
                    continue

                feed = feedparser.parse(resp.text)
                entries = feed.entries or []
                item["total_entries"] = len(entries)
                if not entries:
                    item["error"] = "Empty or invalid XML feed"
                    report_items.append(item)
                    print(f"[ERR ] {src['id']:22s} empty XML")
                    continue

                lengths: list[int] = []
                recent_7d = 0
                latest_dt: datetime | None = None
                sample_url = ""

                for entry in entries:
                    body = extract_entry_text(entry)
                    lengths.append(len(body))
                    dt = parse_entry_dt(entry)
                    if dt is not None:
                        if latest_dt is None or dt > latest_dt:
                            latest_dt = dt
                        if dt >= cutoff:
                            recent_7d += 1
                    if not sample_url and entry.get("link"):
                        sample_url = str(entry.get("link")).strip()

                avg_chars = int(sum(lengths) / len(lengths)) if lengths else 0
                rss_status = "FULL_TEXT" if avg_chars >= FULL_TEXT_THRESHOLD else "SNIPPET_ONLY"

                item["last_7d"] = recent_7d
                item["avg_chars_rss"] = avg_chars
                item["rss_status"] = rss_status
                item["latest_entry_utc"] = latest_dt.isoformat() if latest_dt else None

                if rss_status == "SNIPPET_ONLY" and sample_url:
                    item["trafilatura_sample"] = probe_trafilatura(sample_url, html_client)

                traf_info = ""
                if item["trafilatura_sample"]:
                    ts = item["trafilatura_sample"]
                    traf_info = f" | traf={ts.get('status', 'ERR')}({ts.get('chars', 0)})"

                print(
                    f"[OK  ] {src['id']:22s} role={src['role']:11s} "
                    f"entries={item['total_entries']:3d} 7d={recent_7d:2d} "
                    f"avg={avg_chars:5d} {rss_status:12s}{traf_info}"
                )
            except Exception as exc:
                item["error"] = str(exc)
                print(f"[ERR ] {src['id']:22s} {exc}")

            report_items.append(item)

    payload = {
        "checked_at_utc": now_utc.isoformat(),
        "window_hours": WINDOW_HOURS,
        "full_text_threshold": FULL_TEXT_THRESHOLD,
        "summary": {
            "total": len(report_items),
            "ok": sum(1 for x in report_items if x["rss_status"] != "ERROR"),
            "errors": sum(1 for x in report_items if x["rss_status"] == "ERROR"),
            "rss_full_text": sum(1 for x in report_items if x["rss_status"] == "FULL_TEXT"),
            "rss_snippet_only": sum(1 for x in report_items if x["rss_status"] == "SNIPPET_ONLY"),
            "total_entries_7d": sum(x["last_7d"] for x in report_items),
        },
        "sources": report_items,
    }
    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    print(f"\nRaport zapisany: {OUTPUT_PATH}")
    print(f"Podsumowanie: {payload['summary']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
