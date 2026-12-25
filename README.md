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

### 3. Konfiguracja API Gemini (do pełnych przebiegów od Fazy 3)
Skopiuj `.env.example` do `.env` i uzupełnij `GEMINI_API_KEY`.
