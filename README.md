# AI Digest

Anty-hajpowy tygodnik wiedzy o AI (narzędzia, modele, badania, bezpieczeństwo) po polsku, wzorowany na architekturze [world-digest-mvp](file:///C:/Users/anton/world-digest-mvp/BRIEF.md) i zaprojektowany w standardzie AuDHD UI.

- **Kategoria:** aktywne
- **Typ:** python
- **Utworzono:** 2026-12-25
- **Specyfikacja i plan:** [BRIEF.md](BRIEF.md), [PLAN.md](PLAN.md)
- **Źródła (18 kanałów RSS/Atom):** [config/sources.json](config/sources.json)

## Jak uruchomić

### 1. Testy jednostkowe (offline)
```powershell
.\.venv\Scripts\python.exe -m pytest -v
```

### 2. Żywy test źródeł RSS (PoC)
```powershell
.\.venv\Scripts\python.exe poc_verify.py
```
Raport zapisuje się w `output/poc_rss_report.json`.

### 3. Konfiguracja API Gemini (do pełnych przebiegów)
Skopiuj `.env.example` do `.env` i uzupełnij `GEMINI_API_KEY`.

### 4. Generowanie przeglądu lokalnie
```powershell
# Podgląd pobranych artykułów bez wywoływania LLM
.\.venv\Scripts\python.exe run.py --dry-run

# Pełny przebieg (pobieranie RSS + selekcja/synteza Gemini + render HTML/PWA/RSS)
.\.venv\Scripts\python.exe run.py

# Tryb offline: ponowny render HTML z istniejącego pliku JSON
.\.venv\Scripts\python.exe run.py --from-json output/digest_2026-12-25.json
```

## Wdrożenie na GitHub Pages

1. Wypchnij repozytorium na GitHub (gałąź główna `master` lub `main`).
2. W repozytorium wejdź w **Settings → Secrets and variables → Actions** i dodaj sekret `GEMINI_API_KEY` ze swoim kluczem Gemini API.
3. Przejdź do **Actions → AI Digest Weekly → Run workflow** i uruchom pierwsze wydanie ręcznie (utworzy gałąź `gh-pages`; opcjonalnie możesz nadpisać okno czasowe `hours`, domyślnie `168`).
4. W **Settings → Pages** ustaw źródło jako **Deploy from a branch**, gałąź `gh-pages`, katalog `/ (root)`.

Po konfiguracji workflow uruchamia się automatycznie w każdy poniedziałek o **06:00 CET** (07:00 CEST w czasie letnim), z oknem `168h` (7 dni), i dopisuje nowe wydanie do archiwum na `gh-pages`.
