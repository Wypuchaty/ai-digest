# AI Digest MVP — Plan wdrożenia

## Status faz
- **Faza 0 — Szkielet i PoC źródeł:** `[x]` repozytorium, `BRIEF.md`, `PLAN.md`, `config/sources.json`, `.venv` i żywy test 13 kanałów RSS (`poc_verify.py` → `13/13 OK`, `52` wpisy z 7 dni, `output/poc_rss_report.json`) + ekran podglądowy w Stitchu.
- **Faza 1 — Modele danych, Fetcher i Walidator anty-hajpowy:** `[x]` `src/models.py`, `src/fetcher.py`, `src/validator.py` + testy `pytest` (`9 passed`).
- **Faza 2 — Dwuetapowy lejek LLM:** `[x]` `src/llm_pipeline.py` (prompty anty-plotkowe, `evidence_tier`, `reality_check`, okno 168h, `build_dry_run_summary`) + testy `pytest` (`14 passed`).
- **Faza 3 — Renderer HTML AuDHD i CLI:** `[x]` `src/renderer.py`, `templates/*` (4 motywy, badge’e `Wydane`/`Zapowiedź`/`Analiza`, etykieta `Tylko komunikat producenta`, blok `Reality check` i `W praktyce`, archiwum Time Travel, `feed.xml`, newsletter HTML i PWA), `run.py` + testy `pytest` (`27 passed`).
- **Faza 4 — Automatyzacja:** `[x]` `.github/workflows/ai-digest.yml` (cron tygodniowy + `workflow_dispatch`) + instrukcja wdrożenia na GitHub Pages w `README.md`.

## Decyzje projektowe
1. **Rytm wydań:** 1× w tygodniu (okno `168h` / 7 dni) + możliwość ręcznego uruchomienia z dowolnym `--hours`.
2. **Profil merytoryczny:** ~70% praktyka i narzędzia (modele open-weights/API, agenty, SDK, workflow, evals) + ~30% badania, bezpieczeństwo i sceptycyzm.
3. **Zakres MVP:** najpierw lokalny MVP (Fazy 0–3) gotowy strukturalnie pod PWA/GitHub Pages; automat Fazy 4 po weryfikacji pierwszych wydań.
4. **Źródła danych:** 18 wyselekcjonowanych kanałów w rolach `PRIMARY` (6) / `INDEPENDENT` (7, w tym 2 PL) / `SKEPTIC` (5) zweryfikowanych w `output/poc_rss_report.json`.

## Narzędzia (skille i wtyczki)
- **Użyję:** `new-project`, `gemini-api-dev`, `audhd-ui-standard`, `modern-web-guidance`, `pre-commit-audit`.
- **Opcjonalnie:** Stitch MCP (ekran podglądowy UI przed kodowaniem Fazy 3).
