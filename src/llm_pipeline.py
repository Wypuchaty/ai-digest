from __future__ import annotations

import json
import os
import re
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FuturesTimeoutError
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Optional, TypeVar

from dotenv import load_dotenv
from pydantic import BaseModel

from src.fetcher import enrich_articles_full_text, normalize_url
from src.models import (
    Article,
    DigestArtifact,
    DigestOutput,
    FeedStatus,
    SecondarySource,
    SecondaryTopic,
    Stage1Selection,
    TopicCluster,
    TopicSynthesis,
)
from src.validator import validate_digest

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUTPUT_DIR = ROOT / "output"
DEFAULT_STAGE1_MODEL = "gemini-3.5-flash-lite"
DEFAULT_STAGE2_MODEL = "gemini-3.8-flash"
DEFAULT_MAX_TOPICS = 7
DEFAULT_MAX_SECONDARY_TOPICS = 30
DEFAULT_WINDOW_HOURS = 168
STAGE1_SNIPPET_CHARS = 400
STAGE2_MAX_ARTICLE_CHARS = 6000
_PLACEHOLDER_API_KEY = "your_gemini_api_key_here"
_DIGEST_JSON_RE = re.compile(r"^digest_(\d{4}-\d{2}-\d{2})\.json$")
_POLISH_DIACRITICS = frozenset("ąćęłńóśźżĄĆĘŁŃÓŚŹŻ")
_DIACRITICS_RETRY_NOTICE = (
    "\n\nUWAGA KOREKCYJNA: Poprzednia odpowiedź nie zawierała polskich znaków "
    "diakrytycznych (ą, ć, ę, ł, ń, ó, ś, ź, ż). Wygeneruj ponownie ten sam wątek "
    "z pełną polską ortografią i znakami diakrytycznymi."
)

T = TypeVar("T", bound=BaseModel)

STAGE1_SYSTEM_INSTRUCTION = (
    "Jesteś redaktorem selekcji dla cotygodniowego przeglądu AI Digest MVP.\n"
    "Twoje zadanie: wybrać najważniejsze, zweryfikowane wątki z ostatnich 7 dni "
    "(okno konfigurowalne) i pogrupować powiązane artykuły (łącząc źródła PRIMARY, "
    "INDEPENDENT oraz SKEPTIC).\n"
    "Zasady krytyczne:\n"
    "- Dąż do zwrócenia pełnej liczby max_topics odrębnych klastrów (o ile pozwala na to "
    "liczba wartościowych wydarzeń w danych wejściowych), uporządkowanych malejąco według wagi: "
    "pierwsze primary_topics to najważniejsze wątki tygodnia (trafią na górę wydania z pełną syntezą), "
    "a kolejne (aż do max_topics) trafią do zwiniętej sekcji „Więcej z tygodnia”.\n"
    "- TWARDA REGUŁA: 1 klaster = 1 konkretne wydanie, narzędzie, badanie lub spójny temat. "
    "Nie łącz niepowiązanych newsów w jeden klaster.\n"
    "- Proporcje tematyczne: ok. 65–70% praktyka i narzędzia (wydane modele open-weights/API, "
    "narzędzia dev, agenty, MCP, SDK, evals, workflow produkcyjny) oraz ok. 30–35% badania, "
    "bezpieczeństwo, regulacje i zdrowy sceptycyzm. Uwzględniaj też wartościowe tematy "
    "z polskich źródeł (language: pl).\n"
    "- Preferuj klastry łączące źródło PRIMARY z co najmniej jednym źródłem INDEPENDENT "
    "lub SKEPTIC (naturalna weryfikacja twierdzeń producenta).\n"
    "- TWARDA FILTRACJA ANTY-PLOTKOWA: odrzucaj przecieki, plotki z niepotwierdzonych źródeł, "
    "wyceny startupów bez produktu, dramy w social media oraz clickbaitowe listy narzędzi.\n"
    "- W polu article_urls umieszczaj wyłącznie dokładne adresy url z danych wejściowych. "
    "Nie wolno wymyślać ani skracać URL-i.\n"
    "- Tytuły robocze i uzasadnienia pisz wyłącznie po polsku, neutralnie i bez clickbaitu.\n"
    "- ZAWSZE używaj pełnych polskich znaków diakrytycznych (ą, ć, ę, ł, ń, ó, ś, ź, ż) — zakaz pisania po polsku w samym ASCII (bez „ogonków”)."
)

STAGE2_SYSTEM_INSTRUCTION = (
    "Jesteś syntezatorem rzetelnej wiedzy dla przeglądu AI Digest MVP.\n"
    "Zasady krytyczne:\n"
    "- Pisz wyłącznie po polsku, stylem dosłownym, rzeczowym i neutralnym (ergonomia AuDHD).\n"
    "- ZAWSZE używaj pełnych polskich znaków diakrytycznych (ą, ć, ę, ł, ń, ó, ś, ź, ż) — zakaz pisania po polsku w samym ASCII (bez „ogonków”).\n"
    "- Zero clickbaitu, metafor, wykrzykników (!) oraz słów ALL CAPS "
    "(poza technicznymi akronimami typu LLM, RAG, MCP, API, SDK, GPU, TPU, OPENAI, PYTORCH, "
    "OLLAMA, LLAMA, GITHUB, NVIDIA, DEEPSEEK, GEMINI, CLAUDE, MISTRAL, BIELIK, PLLUM, PYTHON).\n"
    "- Zakaz słów hajpowych (np. „rewolucyjny”, „przełomowy”, „game-changer”, „szokujący”, "
    "„niesamowity”, „zmienia wszystko”). Opisy mają być spokojne i konkretne.\n"
    "- Pole summary_pl: obowiązkowe, 2–3 konkretne zdania po polsku: co się wydarzyło, "
    "co realnie wydano/zapowiedziano i jakie są główne parametry lub skutki ze źródeł.\n"
    "- Pole category: wybierz jedną wartość z MODELE, NARZEDZIA, BADANIA, "
    "BEZPIECZENSTWO_I_PRAWO, RYNEK_I_PRACA.\n"
    "- Pole evidence_tier: SHIPPED (dostępne już dziś: kod, API, wagi, opublikowany paper), "
    "ANNOUNCED (zapowiedź, preview, waitlist), ANALYSIS (badanie, porównanie, post-mortem, esej).\n"
    "- Pole facts: 2–4 odrębne punkty faktograficzne z exact source_url i source_name "
    "z przekazanych artykułów (nie powtarzaj dosłownie summary_pl).\n"
    "- Pole reality_check: konkretne ograniczenia, koszty, znane błędy lub głosy krytyczne "
    "wyłącznie na podstawie przekazanych źródeł (z exact source_url i source_name). "
    "Jeśli źródła nie zawierają żadnych ograniczeń ani krytyki, ustaw null — nie zmyślaj.\n"
    "- Pole practical_takeaway_pl: 1–2 rzeczowe zdania „Co to realnie zmienia w praktyce” "
    "wyłącznie z faktów w źródłach (lub null, jeśli brak konkretu).\n"
    "- Pole quotes: 1–2 krótkie, dosłowne cytaty ze źródeł z exact source_url i source_name "
    "(albo pusta lista []).\n"
    "- Pole timeline: 2–3 krótkie chronologiczne punkty przebiegu sprawy ze źródeł "
    "(albo pusta lista []).\n"
    "- Ciągłość wątków (is_continuation, whats_new_pl): jeśli w danych wejściowych obecne jest "
    "pole recent_digests_context i obecny wątek jest wyraźną kontynuacją wcześniejszego tematu, "
    "ustaw is_continuation na true oraz whats_new_pl na 1 spokojne zdanie o nowościach. "
    "W przeciwnym razie ustaw is_continuation: false i whats_new_pl: null.\n"
    "- Jeśli artykuł ma coverage_status równy SNIPPET_ONLY, zakaz zgadywania brakujących "
    "faktów — opisuj wyłącznie to, co jest w przekazanym tekście. Jeśli wszystkie artykuły "
    "w wątku mają SNIPPET_ONLY, ustaw coverage_status wątku na SNIPPET_ONLY."
)


@dataclass(frozen=True)
class PipelineConfig:
    api_key: str
    stage1_model: str
    stage2_model: str


def load_pipeline_config(
    *,
    env_path: Optional[Path] = ROOT / ".env",
    require_api_key: bool = True,
) -> PipelineConfig:
    if env_path is not None and env_path.exists():
        load_dotenv(env_path, override=False)

    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    stage1_model = os.getenv("GEMINI_STAGE1_MODEL", "").strip() or DEFAULT_STAGE1_MODEL
    stage2_model = os.getenv("GEMINI_STAGE2_MODEL", "").strip() or DEFAULT_STAGE2_MODEL

    if require_api_key and (not api_key or api_key == _PLACEHOLDER_API_KEY):
        raise RuntimeError(
            "Brak poprawnego klucza GEMINI_API_KEY w środowisku lub pliku .env."
        )

    return PipelineConfig(
        api_key=api_key,
        stage1_model=stage1_model,
        stage2_model=stage2_model,
    )


def create_gemini_client(api_key: str) -> Any:
    from google import genai
    from google.genai import types

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(
            timeout=45_000,
            retry_options=types.HttpRetryOptions(
                attempts=2,
                initial_delay=1.0,
                max_delay=5.0,
            ),
        ),
    )


def _lacks_polish_diacritics(topic: TopicSynthesis) -> bool:
    header_text = f"{topic.topic_headline_pl} {topic.summary_pl}".strip()
    body_text = " ".join(
        [topic.practical_takeaway_pl or "", *(pt.text for pt in topic.facts)]
    ).strip()
    for segment in (header_text, body_text):
        if len(segment) >= 80 and not any(ch in _POLISH_DIACRITICS for ch in segment):
            return True
    return False


def _selection_lacks_polish_diacritics(selection: Stage1Selection) -> bool:
    combined = " ".join(
        f"{cluster.working_title_pl} {cluster.rationale_pl}".strip()
        for cluster in selection.clusters
    ).strip()
    return len(combined) >= 80 and not any(ch in _POLISH_DIACRITICS for ch in combined)


def _retry_for_polish_diacritics(
    topic: TopicSynthesis,
    *,
    client: Any,
    model: str,
    user_input: str,
    call_timeout_sec: Optional[float],
    idx: int,
    total_clusters: int,
) -> TopicSynthesis:
    if not _lacks_polish_diacritics(topic):
        return topic
    print(
        f"Ostrzeżenie Etapu 2 [{idx}/{total_clusters}]: brak polskich znaków diakrytycznych "
        f"— wykonuję próbę korekcyjną ({model}).",
        file=sys.stderr,
        flush=True,
    )
    try:
        retried = _call_structured_interaction(
            client,
            model=model,
            system_instruction=STAGE2_SYSTEM_INSTRUCTION,
            user_input=user_input + _DIACRITICS_RETRY_NOTICE,
            response_model=TopicSynthesis,
            temperature=0.1,
            call_timeout_sec=call_timeout_sec,
        )
        if not _lacks_polish_diacritics(retried):
            return retried
    except Exception as exc:
        print(
            f"Ostrzeżenie Etapu 2 [{idx}/{total_clusters}]: próba korekcyjna nie powiodła się "
            f"({exc}) — zachowuję pierwotną odpowiedź.",
            file=sys.stderr,
            flush=True,
        )
    return topic


def _index_articles_by_url(articles: list[Article]) -> dict[str, Article]:
    by_url: dict[str, Article] = {}
    for article in articles:
        by_url[article.url] = article
        by_url[article.normalized_url] = article
    return by_url


def _call_structured_interaction(
    client: Any,
    *,
    model: str,
    system_instruction: str,
    user_input: str,
    response_model: type[T],
    temperature: float = 0.1,
    call_timeout_sec: Optional[float] = None,
) -> T:
    def _invoke() -> Any:
        return client.interactions.create(
            model=model,
            system_instruction=system_instruction,
            input=user_input,
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": response_model.model_json_schema(),
            },
            generation_config={"temperature": temperature},
            store=False,
        )

    if call_timeout_sec is not None and call_timeout_sec > 0:
        executor = ThreadPoolExecutor(max_workers=1)
        future = executor.submit(_invoke)
        try:
            interaction = future.result(timeout=call_timeout_sec)
        except FuturesTimeoutError as exc:
            future.cancel()
            executor.shutdown(wait=False, cancel_futures=True)
            raise TimeoutError(
                f"Przekroczono limit czasu ({call_timeout_sec:.0f}s) dla modelu {model}."
            ) from exc
        else:
            executor.shutdown(wait=False)
    else:
        interaction = _invoke()

    output_text = getattr(interaction, "output_text", None)
    if not isinstance(output_text, str) or not output_text.strip():
        raise RuntimeError(
            f"Model {model} zwrócił pustą odpowiedź w Interactions API."
        )

    return response_model.model_validate_json(output_text)


def select_and_group_topics(
    articles: list[Article],
    *,
    client: Any,
    model: str = DEFAULT_STAGE1_MODEL,
    max_topics: int = DEFAULT_MAX_TOPICS,
    primary_topics: Optional[int] = None,
    call_timeout_sec: Optional[float] = 90.0,
    max_retries: int = 0,
    retry_delay_sec: float = 3.0,
) -> Stage1Selection:
    if not articles or max_topics <= 0:
        return Stage1Selection(clusters=[])

    resolved_primary = (
        min(DEFAULT_MAX_TOPICS, max_topics)
        if primary_topics is None
        else max(0, min(primary_topics, max_topics))
    )
    compact_articles = [
        {
            "source_name": article.source_name,
            "role": article.role,
            "language": article.language,
            "title": article.title,
            "url": article.url,
            "coverage_status": article.coverage_status,
            "snippet": article.text[:STAGE1_SNIPPET_CHARS],
        }
        for article in articles
    ]
    user_input = (
        f"Liczba wątków głównych (primary_topics): {resolved_primary}\n"
        f"Limit wątków (max_topics): {max_topics}\n\n"
        f"ARTYKUŁY WEJŚCIOWE (JSON):\n"
        f"{json.dumps(compact_articles, ensure_ascii=False, indent=2)}"
    )

    attempts = max(1, 1 + max_retries)
    raw_selection: Optional[Stage1Selection] = None
    last_exc: Optional[Exception] = None
    for attempt in range(attempts):
        try:
            raw_selection = _call_structured_interaction(
                client,
                model=model,
                system_instruction=STAGE1_SYSTEM_INSTRUCTION,
                user_input=user_input,
                response_model=Stage1Selection,
                temperature=0.1,
                call_timeout_sec=call_timeout_sec,
            )
            break
        except Exception as exc:
            last_exc = exc
            if attempt + 1 < attempts:
                print(
                    f"Ostrzeżenie Etapu 1: próba {attempt + 1}/{attempts} nie powiodła się ({exc}) "
                    f"— ponawiam za {retry_delay_sec:.0f}s.",
                    file=sys.stderr,
                    flush=True,
                )
                if retry_delay_sec > 0:
                    time.sleep(retry_delay_sec)
    if raw_selection is None:
        assert last_exc is not None
        raise last_exc

    if _selection_lacks_polish_diacritics(raw_selection):
        print(
            f"Ostrzeżenie Etapu 1: brak polskich znaków diakrytycznych "
            f"— wykonuję próbę korekcyjną ({model}).",
            file=sys.stderr,
            flush=True,
        )
        try:
            retried = _call_structured_interaction(
                client,
                model=model,
                system_instruction=STAGE1_SYSTEM_INSTRUCTION,
                user_input=user_input + _DIACRITICS_RETRY_NOTICE,
                response_model=Stage1Selection,
                temperature=0.1,
                call_timeout_sec=call_timeout_sec,
            )
            if not _selection_lacks_polish_diacritics(retried):
                raw_selection = retried
        except Exception as exc:
            print(
                f"Ostrzeżenie Etapu 1: próba korekcyjna nie powiodła się ({exc}) "
                "— zachowuję pierwotną odpowiedź.",
                file=sys.stderr,
                flush=True,
            )

    by_url = _index_articles_by_url(articles)
    sanitized_clusters: list[TopicCluster] = []
    for cluster in raw_selection.clusters:
        canonical_urls: list[str] = []
        seen: set[str] = set()
        for raw_url in cluster.article_urls:
            matched = by_url.get(raw_url) or by_url.get(normalize_url(raw_url))
            if matched is None or matched.url in seen:
                continue
            seen.add(matched.url)
            canonical_urls.append(matched.url)

        if not canonical_urls:
            continue

        sanitized_clusters.append(
            TopicCluster(
                working_title_pl=cluster.working_title_pl,
                rationale_pl=cluster.rationale_pl,
                article_urls=canonical_urls,
            )
        )
        if len(sanitized_clusters) >= max_topics:
            break

    return Stage1Selection(clusters=sanitized_clusters)


def load_recent_digest_context(
    output_dir: Path,
    *,
    before_date: date,
    max_editions: int = 4,
) -> list[dict[str, Any]]:
    if not output_dir.is_dir() or max_editions <= 0:
        return []

    candidates: list[tuple[date, Path]] = []
    for path in output_dir.iterdir():
        if not path.is_file():
            continue
        match = _DIGEST_JSON_RE.match(path.name)
        if match is None:
            continue
        try:
            file_date = date.fromisoformat(match.group(1))
        except ValueError:
            continue
        if file_date >= before_date:
            continue
        candidates.append((file_date, path))

    candidates.sort(key=lambda item: item[0], reverse=True)
    context: list[dict[str, Any]] = []
    for file_date, path in candidates:
        if len(context) >= max_editions:
            break
        try:
            artifact = DigestArtifact.model_validate_json(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not artifact.digest.topics:
            continue
        context.append(
            {
                "date": file_date.isoformat(),
                "topics": [
                    {
                        "headline": topic.topic_headline_pl,
                        "summary": topic.summary_pl[:240],
                    }
                    for topic in artifact.digest.topics
                ],
            }
        )
    return context


def synthesize_digest(
    selection: Stage1Selection,
    articles: list[Article],
    *,
    client: Any,
    model: str = DEFAULT_STAGE2_MODEL,
    fallback_model: Optional[str] = DEFAULT_STAGE1_MODEL,
    max_retries_per_cluster: int = 0,
    retry_delay_sec: float = 1.5,
    call_timeout_sec: Optional[float] = 60.0,
    previous_context: Optional[list[dict[str, Any]]] = None,
) -> DigestOutput:
    if not selection.clusters:
        return DigestOutput(topics=[])

    by_url = _index_articles_by_url(articles)
    payload_clusters: list[dict[str, Any]] = []
    for cluster in selection.clusters:
        matched_articles: list[Article] = []
        seen: set[str] = set()
        for raw_url in cluster.article_urls:
            matched = by_url.get(raw_url) or by_url.get(normalize_url(raw_url))
            if matched is None or matched.url in seen:
                continue
            seen.add(matched.url)
            matched_articles.append(matched)

        if not matched_articles:
            continue

        cluster_payload: dict[str, Any] = {
            "working_title_pl": cluster.working_title_pl,
            "rationale_pl": cluster.rationale_pl,
            "roles_present": sorted({a.role for a in matched_articles}),
            "articles": [
                {
                    "source_name": a.source_name,
                    "role": a.role,
                    "language": a.language,
                    "title": a.title,
                    "url": a.url,
                    "coverage_status": a.coverage_status,
                    "text": a.text[:STAGE2_MAX_ARTICLE_CHARS],
                }
                for a in matched_articles
            ],
        }
        if previous_context:
            cluster_payload["recent_digests_context"] = previous_context
        payload_clusters.append(cluster_payload)

    if not payload_clusters:
        return DigestOutput(topics=[])

    topics: list[TopicSynthesis] = []
    last_error: Optional[Exception] = None
    attempts = max(1, 1 + max_retries_per_cluster)
    active_model = model

    total_clusters = len(payload_clusters)
    for idx, cluster_payload in enumerate(payload_clusters, start=1):
        title = cluster_payload.get("working_title_pl", "")
        user_input = (
            "WĄTEK DO SYNTEZY (JSON):\n"
            f"{json.dumps(cluster_payload, ensure_ascii=False, indent=2)}"
        )
        print(
            f"Etap 2 [{idx}/{total_clusters}]: synteza '{title}' ({active_model})...",
            file=sys.stderr,
            flush=True,
        )
        started = time.monotonic()
        cluster_error: Optional[Exception] = None
        for attempt in range(attempts):
            try:
                topic = _call_structured_interaction(
                    client,
                    model=active_model,
                    system_instruction=STAGE2_SYSTEM_INSTRUCTION,
                    user_input=user_input,
                    response_model=TopicSynthesis,
                    temperature=0.1,
                    call_timeout_sec=call_timeout_sec,
                )
                topic = _retry_for_polish_diacritics(
                    topic,
                    client=client,
                    model=active_model,
                    user_input=user_input,
                    call_timeout_sec=call_timeout_sec,
                    idx=idx,
                    total_clusters=total_clusters,
                )
                topics.append(topic)
                cluster_error = None
                elapsed = time.monotonic() - started
                print(
                    f"Etap 2 [{idx}/{total_clusters}]: gotowe w {elapsed:.1f}s ({active_model}).",
                    file=sys.stderr,
                    flush=True,
                )
                break
            except Exception as exc:
                cluster_error = exc
                if attempt + 1 < attempts and retry_delay_sec > 0:
                    time.sleep(retry_delay_sec)

        if (
            cluster_error is not None
            and fallback_model
            and active_model != fallback_model
        ):
            print(
                f"Ostrzeżenie Etapu 2: model '{active_model}' niedostępny ({cluster_error}) "
                f"— przełączam na fallback '{fallback_model}' dla bieżącego i kolejnych wątków.",
                file=sys.stderr,
                flush=True,
            )
            active_model = fallback_model
            fb_started = time.monotonic()
            try:
                topic = _call_structured_interaction(
                    client,
                    model=active_model,
                    system_instruction=STAGE2_SYSTEM_INSTRUCTION,
                    user_input=user_input,
                    response_model=TopicSynthesis,
                    temperature=0.1,
                    call_timeout_sec=call_timeout_sec,
                )
                topic = _retry_for_polish_diacritics(
                    topic,
                    client=client,
                    model=active_model,
                    user_input=user_input,
                    call_timeout_sec=call_timeout_sec,
                    idx=idx,
                    total_clusters=total_clusters,
                )
                topics.append(topic)
                cluster_error = None
                elapsed = time.monotonic() - fb_started
                print(
                    f"Etap 2 [{idx}/{total_clusters}]: gotowe z fallbacku w {elapsed:.1f}s ({active_model}).",
                    file=sys.stderr,
                    flush=True,
                )
            except Exception as exc:
                cluster_error = exc

        if cluster_error is not None:
            last_error = cluster_error
            print(
                f"Ostrzeżenie Etapu 2: pominięto wątek '{title}' po błędzie: {cluster_error}",
                file=sys.stderr,
                flush=True,
            )

    if not topics and last_error is not None:
        raise last_error

    return DigestOutput(topics=topics)


def _build_secondary_topics(
    clusters: list[TopicCluster],
    articles: list[Article],
) -> list[SecondaryTopic]:
    if not clusters:
        return []
    by_url = _index_articles_by_url(articles)
    secondary: list[SecondaryTopic] = []
    for cluster in clusters:
        sources: list[SecondarySource] = []
        seen: set[str] = set()
        for raw_url in cluster.article_urls:
            matched = by_url.get(raw_url) or by_url.get(normalize_url(raw_url))
            if matched is None or matched.url in seen:
                continue
            seen.add(matched.url)
            sources.append(
                SecondarySource(
                    source_name=matched.source_name,
                    source_url=matched.url,
                    role=matched.role,
                )
            )
        if not sources:
            continue
        secondary.append(
            SecondaryTopic(
                topic_headline_pl=cluster.working_title_pl,
                summary_pl=cluster.rationale_pl,
                sources=sources,
            )
        )
    return secondary


def build_dry_run_summary(
    articles: list[Article],
    feed_statuses: Optional[list[FeedStatus]] = None,
) -> dict[str, Any]:
    by_role = dict(Counter(a.role for a in articles))
    by_language = dict(Counter(a.language for a in articles))
    by_coverage = dict(Counter(a.coverage_status for a in articles))
    statuses = list(feed_statuses or [])
    return {
        "feed_count": len(statuses),
        "feed_errors": sum(1 for fs in statuses if fs.coverage_status == "ERROR"),
        "article_count": len(articles),
        "by_role": by_role,
        "by_language": by_language,
        "by_coverage": by_coverage,
        "sample_titles": [
            {
                "source_name": a.source_name,
                "role": a.role,
                "language": a.language,
                "title": a.title,
                "url": a.url,
            }
            for a in articles[:10]
        ],
    }


def run_pipeline(
    articles: list[Article],
    *,
    client: Optional[Any] = None,
    feed_statuses: Optional[list[FeedStatus]] = None,
    stage1_model: Optional[str] = None,
    stage2_model: Optional[str] = None,
    max_topics: int = DEFAULT_MAX_TOPICS,
    max_secondary_topics: int = DEFAULT_MAX_SECONDARY_TOPICS,
    window_hours: int = DEFAULT_WINDOW_HOURS,
    now_utc: Optional[datetime] = None,
    enrich_full_text: bool = True,
    http_client: Optional[Any] = None,
    output_dir: Optional[Path] = None,
    previous_context: Optional[list[dict[str, Any]]] = None,
) -> DigestArtifact:
    if client is None:
        cfg = load_pipeline_config(require_api_key=True)
        active_client = create_gemini_client(cfg.api_key)
    else:
        cfg = load_pipeline_config(require_api_key=False)
        active_client = client

    resolved_stage1 = stage1_model or cfg.stage1_model
    resolved_stage2 = stage2_model or cfg.stage2_model
    generated_at = now_utc or datetime.now(timezone.utc)
    primary_limit = max(0, max_topics)
    secondary_limit = max(0, max_secondary_topics)
    total_limit = primary_limit + secondary_limit

    selection = select_and_group_topics(
        articles,
        client=active_client,
        model=resolved_stage1,
        max_topics=total_limit,
        primary_topics=primary_limit,
        max_retries=2 if client is None else 0,
    )
    primary_clusters = selection.clusters[:primary_limit]
    secondary_clusters = selection.clusters[primary_limit:total_limit]
    print(
        f"Etap 1 zakończony: wybrano {len(selection.clusters)} klastrów "
        f"(główne: {len(primary_clusters)}, dodatkowe: {len(secondary_clusters)}).",
        file=sys.stderr,
        flush=True,
    )

    pipeline_articles = articles
    if enrich_full_text and (client is None or http_client is not None) and primary_clusters:
        by_url = _index_articles_by_url(articles)
        selected_urls: list[str] = []
        seen_urls: set[str] = set()
        for cluster in primary_clusters:
            for raw_url in cluster.article_urls:
                matched = by_url.get(raw_url) or by_url.get(normalize_url(raw_url))
                if matched is None or matched.url in seen_urls:
                    continue
                seen_urls.add(matched.url)
                selected_urls.append(matched.url)

        selected_articles = [by_url[u] for u in selected_urls]
        enriched_selected = enrich_articles_full_text(selected_articles, client=http_client)
        enriched_by_url = {a.url: a for a in enriched_selected}
        pipeline_articles = [enriched_by_url.get(a.url, a) for a in articles]
        print("Full-text enrichment zakończony.", file=sys.stderr, flush=True)

    resolved_previous_context = previous_context
    if resolved_previous_context is None and output_dir is not None:
        resolved_previous_context = load_recent_digest_context(
            output_dir,
            before_date=generated_at.date(),
        )

    raw_digest = synthesize_digest(
        Stage1Selection(clusters=primary_clusters),
        pipeline_articles,
        client=active_client,
        model=resolved_stage2,
        fallback_model=resolved_stage1,
        previous_context=resolved_previous_context,
    )
    raw_digest.secondary_topics = _build_secondary_topics(
        secondary_clusters,
        pipeline_articles,
    )
    print(
        f"Etap 2 zakończony: zsyntetyzowano {len(raw_digest.topics)} wątków głównych, "
        f"dodatkowe z Etapu 1: {len(raw_digest.secondary_topics)}.",
        file=sys.stderr,
        flush=True,
    )
    validation = validate_digest(
        raw_digest,
        pipeline_articles,
        max_topics=primary_limit,
        max_secondary_topics=secondary_limit,
    )

    return DigestArtifact(
        generated_at_utc=generated_at,
        window_hours=window_hours,
        stage1_model=resolved_stage1,
        stage2_model=resolved_stage2,
        input_article_count=len(articles),
        selected_cluster_count=len(selection.clusters),
        is_valid=validation.is_valid,
        issues=validation.issues,
        feed_statuses=list(feed_statuses or []),
        digest=validation.digest,
    )


def save_digest_json(
    artifact: DigestArtifact,
    *,
    output_path: Optional[Path] = None,
    output_dir: Path = DEFAULT_OUTPUT_DIR,
) -> Path:
    target = output_path or (
        output_dir / f"digest_{artifact.generated_at_utc.date().isoformat()}.json"
    )
    target.parent.mkdir(parents=True, exist_ok=True)
    serialized = (
        json.dumps(artifact.model_dump(mode="json"), ensure_ascii=False, indent=2)
        + "\n"
    )
    target.write_text(serialized, encoding="utf-8")
    return target
