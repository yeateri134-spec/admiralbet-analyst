# Arhitektura

```
                ┌──────────────────────────── React dashboard (frontend/) ───────────────────────────┐
                │ Overview · Today's Matches · Match Analysis · Value Bets · Ticket Builder ·        │
                │ Odds Monitor · Prediction History · Performance Analytics · Settings               │
                └───────────────────────────────────────┬────────────────────────────────────────────┘
                                                        │ REST /api (FastAPI, backend/app/api)
 ┌──────────────────────────────────────────────────────┴───────────────────────────────────────────────┐
 │ pipeline/  daily.py  (Daily Analysis)   training.py (download → backtest → registry)   jobs.py (APScheduler)│
 └───┬──────────────┬───────────────┬───────────────┬────────────────┬─────────────────┬─────────────────┘
     │              │               │               │                │                 │
 data_collection  probability_   value_          ticket_         risk_            odds_monitor
  admiralbet/      engine/        detection/      builder/        management/
  sports_data/     football/      devig, EV,      profili,        budžet, limiti,   kretanje kvota,
  http.py          tennis/        shrinkage,      korelacija,     kill switch       nestanak vrednosti
  store.py         basketball/    filter, rang    Monte Carlo
                   calibration
     │
 backtesting/ (walk-forward, CLV, metrike)      learning/ (registry, settlement, reports)
     │
 SQLite (data/analyst.sqlite3): events, odds_snapshots, event_mapping, predictions, tickets,
 analysis_runs, model_versions, backtest_runs, alerts, user_bets, settings
```

## Tok Daily Analysis (`pipeline/daily.py`)

1. **Ponude**: AdmiralBet događaji i kvote iz baze (ručni uvoz ili, kada bude verifikovan, web izvor). Svaka cena
   se čuva kao vremenski označen snapshot (osnova za praćenje kretanja kvota).
2. **Mapiranje**: imena timova/igrača/liga se mapiraju na statističke skupove (`sports_data/names.py`). Ako mapiranje
   nije jednoznačno → događaj se **preskače** uz razlog (bolje bez opklade nego opklada na statistiku pogrešnog tima).
3. **Modeli** (`probability_engine/`) daju verovatnoće za svako tržište + `confidence` i `data_quality` (0–100) sa
   komponentama koje objašnjavaju ocenu.
4. **Value detekcija** (`value_detection/engine.py`): implied, fer (de-vig) verovatnoća, shrinkage modela ka tržištu
   težinom dokazanom u backtestu, EV, edge, svi kriterijumi filtera, skorovi (probability/value/data quality/risk/confidence).
5. **Rangiranje** i najviše jedna selekcija po događaju.
6. **Tiketi** (`ticket_builder/builder.py`) za tri profila rizika; ako ništa ne prolazi → `NO QUALIFIED BETS TODAY.`
7. **Rizik**: predlog uloga = frakcioni Kelly, ograničen budžetom, % po tiketu i dnevnim limitom.
8. **Monitoring**: promene kvota i upozorenja kada vrednost nestane.
9. **Izveštaj** se čuva u `analysis_runs` (uključujući sve preskočene događaje i najčešće razloge odbijanja).

## Proširivost (novi sport / tržište)

* Novi sport: model sa `prepare(as_of)` i `predict(...) -> ModelPrediction | None`, mapper metoda u `daily.Mapper`,
  (opciono) backtest modul. Ništa drugo se ne menja: value engine, tiketi, rizik i UI rade nad kanonskim tržištima.
* Novo tržište: ključ u `domain.MARKETS`, mapiranje naziva u `admiralbet/markets.py`, izvođenje verovatnoće u modelu
  i ishod u `learning/settlement.outcome_won`. Tržište ne može da kvalifikuje opkladu dok nema backtest dokaz
  (`evidence["TRŽIŠTE:linija"]`).

## Ključne odluke

| Odluka | Razlog |
|---|---|
| SQLite (WAL) | Jedan korisnik, nula administracije; SQL je prenosiv na PostgreSQL. |
| Dixon-Coles kao osnova za fudbal | Dokazano dobar za sva golovska tržišta iz jedne matrice rezultata; brz walk-forward. |
| Stacking (LR / XGBoost) samo ako pobedi | Specifikacija: složen ML samo uz dokazivu korist na istorijskim podacima. |
| Kalibracija samo ako poboljša log loss | Na malim uzorcima kalibracija ume da pogorša prognoze — i to smo izmerili. |
| Shrinkage ka tržištu | Tržište je najjači pojedinačni prediktor; težina modela se uči iz out-of-sample podataka. |
| Zaključavanje preporuka bez backtesta | Specifikacija: agent mora biti testiran pre davanja preporuka. |
| Bez dva para iz istog događaja | Ishodi su korelisani; množenje verovatnoća bi bilo pogrešno. |
