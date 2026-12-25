# AI Digest MVP — Anty-hajpowy tygodnik wiedzy o AI

## Cel
Lokalny agregator i syntezator rzetelnej wiedzy o sztucznej inteligencji po polsku (MVP), wzorowany na architekturze [world-digest-mvp](file:///C:/Users/anton/world-digest-mvp/BRIEF.md) i zaprojektowany w sensorycznie bezpiecznym standardzie UX/HCI dla profilu AuDHD.

## Rytm i profil merytoryczny
- **Okno czasowe domyślne:** `168h` (7 dni — wydanie tygodniowe), z możliwością ręcznego uruchomienia w dowolnym momencie (`--hours`).
- **Limity wątków:** do 7 głównych wątków z pełną syntezą + do 30 w domyślnie zwiniętej sekcji „Więcej z tygodnia”.
- **Proporcje tematyczne:** ~65–70% praktyka i narzędzia (modele open-weights/API, narzędzia dev, agenty, SDK, workflow, evals), ~30–35% przełomowe badania, bezpieczeństwo, regulacje i zdrowy sceptycyzm.

## Źródła (zamknięta lista MVP — 18 kanałów)
- **Rola `PRIMARY` (źródła pierwotne labów i narzędzi):** Hugging Face Blog, Google DeepMind Blog, Google Developers Blog, OpenAI News, Anthropic Engineering (mirror RSS), GitHub Blog — AI & ML.
- **Rola `INDEPENDENT` (niezależna inżynieria, praktycy i polskie AI):** Simon Willison's Weblog, Interconnects (Nathan Lambert), Ahead of AI (Sebastian Raschka), Latent Space, Eugene Yan, Rewolucja AI (PL), Just Geek IT — AI (PL).
- **Rola `SKEPTIC` (krytyka, koszty, ograniczenia):** AI Snake Oil, MIT Technology Review — AI, Ars Technica — AI, IEEE Spectrum — AI, The Register — AI & ML.

## Reguły anty-hajpowe i anty-halucynacyjne
- Język wejścia: EN/PL. Język publikacji: zawsze PL.
- **Klasyfikacja dojrzałości (`evidence_tier`):** `SHIPPED` (Wydane), `ANNOUNCED` (Zapowiedź), `ANALYSIS` (Analiza).
- **Weryfikacja źródeł (`source_verification`):**
  - `VERIFIED_MULTI` — potwierdzone przez co najmniej jedno źródło `INDEPENDENT` lub `SKEPTIC`.
  - `VENDOR_ONLY` — wyłącznie źródło `PRIMARY` („Tylko komunikat producenta — brak niezależnej weryfikacji”).
  - `COMMENTARY_ONLY` — wyłącznie komentarz/analiza bez źródła pierwotnego.
- **`reality_check`:** ograniczenia, koszty lub znane błędy wyłącznie z przekazanych źródeł (inaczej `null`).
- **`coverage_status`:** `FULL_TEXT` lub `SNIPPET_ONLY` (zakaz zgadywania z krótkich RSS).
- **Walidacja deterministyczna:** każdy `source_url` musi pochodzić z listy wejściowej; ostrzeżenia dla słów hajpowych, wykrzykników (`!`) i `ALL CAPS` (poza techniczną białą listą akronimów AI).

## Wymagania HCI dla AuDHD
1. Domyślny motyw `#FAF7F2` / `#1F2428` (bez `#FFFFFF`, `#000000` i jaskrawej żółci) + 4 motywy kontrastu + `prefers-reduced-motion`.
2. Typografia WCAG 2.2 SC 1.4.12: maks. 2 kroje bezszeryfowe + monospace, **zero kursywy**, interlinia `>= 1.5`, odstęp akapitów `>= 2×`.
3. Dekryminalizacja czerwieni: statusy (`VENDOR_ONLY`, `SNIPPET_ONLY`, błędy RSS) w *slate blue* (`#36526A`) / *muted amber* (`#9A6B2F`) z lewym paskiem akcentowym, bez `!` i `ALL CAPS`.
4. Progressive disclosure, „Szybki skan”, odhaczanie przeczytanych, „Kopiuj jako Markdown”, rytuał domknięcia (zero infinite scrolla, pushy i serii).

## Architektura
Lokalny pipeline Pythona (`run.py`) → JSON (`output/digest_YYYY-MM-DD.json`) → statyczny HTML + PWA + archiwum `output/index.html` + `output/feed.xml`.
- LLM: Google Gemini API (`google-genai`), `GEMINI_API_KEY` w `.env`.
  - Etap 1 (selekcja): `gemini-3.5-flash-lite`
  - Etap 2 (synteza + JSON Schema): `gemini-3.8-flash` (z fallbackiem).
