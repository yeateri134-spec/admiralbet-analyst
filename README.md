# AdmiralBet Analyst — desktop aplikacija za istraživanje sportskih događaja

Read-only sistem za istraživanje. Tok rada:
1. statistički modeli procenjuju verovatnoće;
2. procene se porede sa AdmiralBet kvotama;
3. kvalifikuju se samo selekcije koje prođu sve provere;
4. od njih se prave tiketi po profilu rizika;
5. rezultati se prate odvojeno: stvarno, papir i backtest.

Optimizovan je da prepozna kada **ne treba igrati** (**NO BET**).

> Sistem **ne postavlja opklade, ne uplaćuje i ne isplaćuje novac** i ne čuva lozinke kladionice. Tikete pregledate
> i igrate ručno. Nijedna prognoza nije sigurna. Nije povezan sa AdmiralBet-om. 18+.

## Desktop aplikacija (Windows)

* **Instalacija:** [documentation/INSTALL.md](documentation/INSTALL.md). Instaler pravi GitHub Actions
  (`.github/workflows/desktop-windows.yml`): testovi → PyInstaller backend → NSIS instaler → tiha instalacija i
  provera pokretanja na Windows-u → artifact **AdmiralBet-Analyst-Windows-installer** sa SHA-256.
* **Korišćenje:** [documentation/USER_GUIDE.md](documentation/USER_GUIDE.md) opisuje 19 strana, RUN FULL AI ANALYSIS,
  kill switch, izvoze i AI sažetak.
* **Ograničenja:** [documentation/KNOWN_LIMITATIONS.md](documentation/KNOWN_LIMITATIONS.md). Obavezno pročitati.
* **Testiranje:** [documentation/TESTING_REPORT.md](documentation/TESTING_REPORT.md).
* **Spremnost za izdanje:** [documentation/RELEASE_CHECKLIST.md](documentation/RELEASE_CHECKLIST.md). Verzija 0.3.0
  **nije spremna za produkciju**: nema fizičkog Windows testa ni potpisa, a nijedan model nema dokazanu prednost.
* **Audit i status svih komponenti:** [ELITE_AUDIT_REPORT.md](ELITE_AUDIT_REPORT.md), sekcija 19.

## Razvoj

```bash
cd backend && pip install -r requirements.txt && python -m pytest -q     # 306 testova
cd ../frontend && npm ci && npm run build
cd ../backend && python -m app.cli serve        # API + UI na http://127.0.0.1:8000 (bez desktop ljuske)
cd ../desktop && npm ci && ABA_DEV_BACKEND="$(pwd)/../backend" npm run dev   # Tauri ljuska nad izvornim kodom
```

CLI: `python -m app.cli {download,train,import-odds,analyze,settle,serve}`. Docker: `docker compose up --build`.

## Struktura

```
desktop/src-tauri/   Tauri 2 ljuska (Rust):
                       - pokreće i nadgleda backend, slučajan port i token pri svakom pokretanju;
                       - ekran učitavanja, Retry, jedna instanca, obaveštenja, folderi podataka.
backend/app/
  core/              putanje (app-data), JSON logovi, bezbednost (token, Host allow-list, cross-site),
                     ključevi (OS keyring), migracije šeme, backup, PDF
  agents/            ugovori agenata, orkestrator (rokovi, budžeti, Stop, kill switch), pipeline agenata,
                     opcioni LLM sažetak (samo tekst)
  providers/         The Odds API (referentni konsenzus), API-Football (povrede), poreklo podataka, health
  data_collection/   AdmiralBet (ručni uvoz, srpske oznake tržišta), football-data, tennis-data, mapiranje imena
  probability_engine/ fudbal (Dixon-Coles, Elo, stacking), tenis (surface Elo), košarka (eksperimentalno), kalibracija
  value_detection/   de-vig, EV, shrinkage ka tržištu prema dokazu iz backtesta, filter, skorovi
  ticket_builder/    Conservative / Balanced / Higher risk, kontrola korelacije
  risk_management/   budžet, limiti, kill switch
  backtesting/       walk-forward, CLV, metrike
  learning/          registry modela, settlement, paper ledger (hash lanac), izveštaji
  research/          OOS istraživanja (football_lab, tennis_lab) — ne menjaju produkciju
  api/               FastAPI (main, routes_agents, routes_ui)
frontend/src/        React + TypeScript, 19 strana (Dashboard … Settings)
documentation/       INSTALL, USER_GUIDE, KNOWN_LIMITATIONS, TESTING_REPORT, RELEASE_CHECKLIST, ARCHITECTURE,
                     MODELS_AND_VALIDATION, DATA_SOURCES, ADMIRALBET_INTEGRATION, DEVELOPMENT_PLAN, RISKS_AND_LIMITATIONS
AUDIT_REPORT.md      audit pre ove faze razvoja i status nalaza
ELITE_AUDIT_REPORT.md  audit faza 0–7, nalazi, ispravke i tabela pet kategorija
tools/audit_phase7/  nezavisne skripte za statističku proveru (faza 7)
```

## Najvažnije činjenice

* **Fudbal** (8 liga, 9.918 OOS utakmica) je dobro kalibrisan, ali **ne pobeđuje tržište**: 1X2 log loss 0.9887
  prema Bet365 0.9723. Zato sistem sa podrazumevanim podešavanjima ne preporučuje fudbalske opklade.
* **29 manje efikasnih liga:** ni u jednoj nije dokazana prednost (Holm korekcija).
* **Tenis** je validiran na stvarnim rezultatima, ali bez kvota, pa ne daje preporuke.
* **Košarka** je eksperimentalna, a ostali sportovi su označeni **INSUFFICIENT MODEL DATA**.
* **AdmiralBet kvote** se unose ručnim uvozom. Automatsko čitanje sajta nije implementirano.
* **LLM** nikad ne daje verovatnoće. Postoji samo opcioni tekstualni sažetak sa zaštitom od izmišljenih brojeva.
