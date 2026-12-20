# AdmiralBet Analyst — AI Sports Betting Research & Ticket Building System

Read-only sistem za istraživanje sportskih događaja: statistički modeli → realne verovatnoće → poređenje sa
AdmiralBet kvotama → value bets → tiketi po profilu rizika → praćenje rezultata. Optimizovan da prepozna kada
**ne treba igrati** („NO QUALIFIED BETS TODAY.“).

> Sistem **ne postavlja opklade, ne uplaćuje i ne isplaćuje novac** i ne čuva lozinke. Tikete pregledate i
> igrate ručno. Nijedna prognoza nije sigurna. 18+.

## Brzi start

```bash
# backend
cd backend
pip install -r requirements.txt
python -m pytest -q                       # 90+ testova

# frontend (jednom)
cd ../frontend && npm install && npm run build

# server: API + dashboard na http://127.0.0.1:8000
cd ../backend && python -m app.cli serve
```

ili `docker compose up --build` (podaci u `./data`).

## Redosled rada

1. **Settings → Risk**: postavite maksimalni budžet, % po tiketu, dnevni limit.
2. **Settings → Data & Models → Train football / Train tennis**: preuzima istoriju, radi walk-forward backtest,
   bira model, registruje verziju. *Dok ovo ne prođe, preporuke su zaključane.*
3. **Settings → Import AdmiralBet odds**: unesite kvote sa admiralbet.rs (format: `GET /api/import/template`).
4. **Overview → Run Daily Analysis**.
5. Pregled: Today's Matches → Match Analysis → Value Bets → Ticket Builder.
6. Posle utakmica: **Settle finished events** (ili automatski na 6 h kada je automatizacija uključena).
7. **Performance Analytics**: live praćenje + izveštaji backtesta (log loss vs tržište, kalibracija, CLV, ROI/yield sa CI).
8. **Paper Trading**: svaka kvalifikovana selekcija se pre početka utakmice upisuje u nepromenljiv ledger
   (hash-chain + SQLite trigeri) i automatski rešava. Prati flat i frakcioni Kelly ulog i CLV prema
   poslednjoj AdmiralBet kvoti. Ništa se ne igra kod kladionice.

CLI: `python -m app.cli {download,train,import-odds,analyze,settle,serve}`.

## Struktura

```
backend/app/
  data_collection/   admiralbet/ (provideri, srpske oznake tržišta), sports_data/ (football-data, tennis-data, imena), http.py (robots.txt, rate limit)
  probability_engine/ football/ (Dixon-Coles, Elo, forma, stacking), tennis/ (surface Elo), basketball/ (eksperimentalno), calibration, monte_carlo
  value_detection/   de-vig, EV, shrinkage, filter, skorovi
  ticket_builder/    Conservative / Balanced / Higher risk
  risk_management/   budžet, limiti, kill switch
  odds_monitor/      kretanje kvota, nestanak vrednosti
  backtesting/       walk-forward fudbal/tenis, metrike
  learning/          model registry, settlement, paper trading ledger, izveštaji i obrasci grešaka
  research/          istraživanja na istim OOS redovima (football_lab, tennis_lab) — ne menja produkciju
  pipeline/          daily analysis, training, poslovi i scheduler
  api/               FastAPI
backend/tests/       testovi (simulirani podaci poznate istine — nikad se ne prikazuju kao stvarni)
frontend/src/        dashboard, matches, analysis, tickets, analytics, settings
documentation/       ARCHITECTURE, DEVELOPMENT_PLAN, ADMIRALBET_INTEGRATION, DATA_SOURCES, MODELS_AND_VALIDATION, RISKS_AND_LIMITATIONS
```

## Šta je implementirano, a šta nije

Vidi `documentation/DEVELOPMENT_PLAN.md`. Ukratko:

* **Stvarni backtest fudbala** (8 liga, 9.918 OOS utakmica): model je dobro kalibrisan, ali **ne pobeđuje tržište**
  (1X2 log loss 0.9887 prema Bet365 0.9723; O/U 2.5 0.6774 prema 0.6688). Zato sistem sa podrazumevanim
  podešavanjima trenutno **ne preporučuje fudbalske opklade**. To je pošten rezultat, ne greška.
* Testirane su i 29 manje efikasnih liga (niže evropske + vanevropske): **ni u jednoj nije dokazana prednost**.
* AdmiralBet ponuda se prikazuje u iframe-u eksternog provajdera, pa automatsko čitanje **nije implementirano**.
  Ručni uvoz radi.
* Tenis je validiran na stvarnim rezultatima (Sackmann arhiva, 2010–jun 2026), ali ta arhiva **nema kvote**,
  pa tenis ne daje preporuke dok ne postoji tržišni dokaz (tennis-data.co.uk sa mreže koja nije blokirana).
* xG, povrede i sastavi **nisu** modelovani. Košarka je eksperimentalna i ne daje preporuke.
