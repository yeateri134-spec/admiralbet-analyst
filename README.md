# AdmiralBet Analyst — desktop aplikacija za istraživanje fudbalskih mečeva

Read-only sistem za istraživanje. Od verzije 0.5.0 radi samo sa fudbalom. Tok rada:
1. statistički modeli procenjuju verovatnoće;
2. procene se porede sa AdmiralBet kvotama;
3. kvalifikuju se samo selekcije koje prođu sve provere;
4. od njih se prave tiketi (Conservative i Balanced); režim Research je odvojen i eksperimentalan;
5. rezultati se prate odvojeno: stvarno, papir i backtest.

Optimizovan je da prepozna kada **ne treba igrati** (**NO BET**).

> Sistem **ne postavlja opklade, ne uplaćuje i ne isplaćuje novac** i ne čuva lozinke kladionice. Tikete pregledate
> i igrate ručno. Nijedna prognoza nije sigurna. Nije povezan sa AdmiralBet-om. 18+.

## Desktop aplikacija (Windows)

* **Instalacija:** [documentation/INSTALL.md](documentation/INSTALL.md). Instaler pravi GitHub Actions
  (`.github/workflows/desktop-windows.yml`): testovi → PyInstaller backend → NSIS instaler → tiha instalacija i
  provera pokretanja na Windows-u → artifact **AdmiralBet-Analyst-Windows-installer** sa SHA-256.
* **Preuzimanje i ažuriranje:** [strana izdanja](https://github.com/yeateri134-spec/admiralbet-analyst/releases/latest). Od 0.5.3
  aplikacija sama nalazi novu verziju i instalira je posle klika.
* **Korišćenje:** [documentation/USER_GUIDE.md](documentation/USER_GUIDE.md) opisuje 12 fudbalskih strana, RUN FULL AI ANALYSIS,
  kill switch, izvoze i AI sažetak.
* **Ograničenja:** [documentation/KNOWN_LIMITATIONS.md](documentation/KNOWN_LIMITATIONS.md). Obavezno pročitati.
* **Testiranje:** [documentation/TESTING_REPORT.md](documentation/TESTING_REPORT.md).
* **Spremnost za izdanje:** [documentation/RELEASE_CHECKLIST.md](documentation/RELEASE_CHECKLIST.md). Verzija 0.5.4
  **nije spremna za produkciju**: nema fizičkog Windows testa ni potpisa, a nijedan model nema dokazanu prednost.
* **Završni izveštaj za 0.5.2:** [ADMIRALBET_ANALYST_0_5_2_FINAL_AUDIT.md](ADMIRALBET_ANALYST_0_5_2_FINAL_AUDIT.md). Raniji, za 0.5.0 i 0.5.1:
  [FOOTBALL_QUANT_V0_5_REPORT.md](FOOTBALL_QUANT_V0_5_REPORT.md).
* **Raniji audit svih komponenti:** [ELITE_AUDIT_REPORT.md](ELITE_AUDIT_REPORT.md), sekcija 19.

## Razvoj

```bash
cd backend && pip install -r requirements.txt && python -m pytest -q     # 632 testa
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
  providers/         OddsPapi, The Odds API (referentni konsenzus), API-Football (povrede, postave), poreklo podataka, health
  intelligence/      izveštaji o igračima, raspored, izvori i tipovi iz zajednica (ručni unos), signali po meču
  pipeline/          dnevni poslovi i trag podataka po meču (`trail.py`)
  data_collection/   AdmiralBet (ručni uvoz, srpske oznake tržišta), football-data, tennis-data, mapiranje imena
  probability_engine/ fudbal (Dixon-Coles, Elo, stacking, tržišta golova, očekivana zatvarajuća cena), kalibracija;
                     tenis i košarka su sačuvani, ali se ne koriste
  value_detection/   de-vig, EV, shrinkage ka tržištu prema dokazu iz backtesta, filter, skorovi
  ticket_builder/    Conservative / Balanced / Research, zavisnost nogu, ocena kvaliteta, provera kombinacije
  risk_management/   budžet, limiti, kill switch
  backtesting/       walk-forward, CLV, metrike
  learning/          registry modela, settlement, paper ledger (hash lanac), izveštaji
  research/          OOS istraživanja (`quant/` = studija 0.5.0) — ne menjaju produkciju
  api/               FastAPI (`main.py` i `routes_*.py`)
frontend/src/        React + TypeScript, 12 fudbalskih sekcija, sistemske strane i arhiva
documentation/       INSTALL, USER_GUIDE, KNOWN_LIMITATIONS, TESTING_REPORT, RELEASE_CHECKLIST, ARCHITECTURE,
                     MODELS_AND_VALIDATION, DATA_SOURCES, ADMIRALBET_INTEGRATION, DEVELOPMENT_PLAN, RISKS_AND_LIMITATIONS
AUDIT_REPORT.md      audit pre ove faze razvoja i status nalaza
ELITE_AUDIT_REPORT.md  audit faza 0–7, nalazi, ispravke i tabela pet kategorija
FOOTBALL_QUANT_AUDIT.md      audit i unapred zapisan plan studije 0.5.0
FOOTBALL_QUANT_V0_5_REPORT.md  završni izveštaj 0.5.0
ADMIRALBET_ANALYST_0_5_2_FINAL_AUDIT.md  završni izveštaj 0.5.2
V052_FORENSIC_AUDIT.md       nalazi V1–V23 i D1–D5, i kako je svaki ispravljen
FUTURE_HOLDOUT_PROTOCOL.md   zaključan test na budućim mečevima
H10_FORENSIC_ANALYSIS.md     zašto pravilo cene nije potvrđeno
QUANT_RESEARCH_A_E.md        58 ogleda sa pojedinačnim podacima, i neuspeli
tools/audit_phase7/  nezavisne skripte za statističku proveru (faza 7)
```

## Najvažnije činjenice

* **Nema dokazane prednosti.** Studija 0.5.0 (111.169 mečeva, 22 lige) ispitala je 63 modela. Nijedan nema dokazanu prednost koja
  donosi novac, i nijedan nije uključen u aktivni model. Modeli koji ne vide cenu lošiji su od tržišta.
* **Cena jedne kladionice iznad ostatka tržišta** (0.5.1) donosila je dobit do 2019, a posle toga ne. Nije dokazana.
* **58 novih ogleda** (0.5.2: snaga tima, xG, sastavi, raspored, tržište) nije našlo nijedan podatak koji dokazano popravlja cenu.
* **Budući test** (0.5.2) počinje 24.12.2026, a prva ocena je u julu 2027. Do tada nijedan model ne može da bude MARKET-VALIDATED.
* **Autopilot** (0.5.1) jednim dugmetom pokreće sve osim klađenja. AdmiralBet cene traže vaš besplatan OddsPapi ključ.
* **Zato je uobičajen rezultat NO BET**, odnosno *NO QUALIFIED TICKET*.
* **Očekivana zatvarajuća cena** je jedina dala malo bolju prognozu od cene pre meča. Koristi se samo za prikaz i papirnu strategiju.
* **Tenis, košarka i ostali sportovi** više se ne analiziraju. Stari podaci su sačuvani.
* **Izvor rezultata i kvota drugih kladionica** (football-data.co.uk) dozvoljava samo privatnu upotrebu.
* **AdmiralBet kvote** stižu preko OddsPapi (vaš besplatan ključ) ili ručnim uvozom. Sajt se ne čita. Test ugovora je prošao pravim
  ključem 24.12.2026; višednevni rad još nije proveren.
* **LLM** nikad ne daje verovatnoće. Postoji samo opcioni tekstualni sažetak sa zaštitom od izmišljenih brojeva.
