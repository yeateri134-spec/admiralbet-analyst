# Plan razvoja i status

Legenda: ✅ radi i testirano · 🟡 radi uz navedeno ograničenje · ⛔ nije implementirano (namerno ili blokirano)

## Faza 1 — MVP (ova verzija)

| Oblast | Status | Napomena |
|---|---|---|
| Arhitektura, SQLite šema, podešavanja | ✅ | `backend/app/db.py`, `config.py` |
| Fudbal: Dixon-Coles + Elo + forma + stacking (LR/XGB) | ✅ | Trenirano na **stvarnim** podacima, 9.918 OOS utakmica |
| Fudbal: kalibracija (Platt/izotonična), reliability, ECE | ✅ | Kalibracija se uključuje samo ako smanji log loss |
| Tenis: surface Elo, best-of-5 | 🟡 | Validiran na **stvarnim** podacima (Sackmann, 57.564 OOS meča); nema kvota → nema preporuka |
| Košarka: Elo MOV | 🟡 | Eksperimentalno, nikad ne daje preporuke |
| De-vig (power/Shin/multiplikativno), EV, edge, skorovi | ✅ | |
| Filter + „NO QUALIFIED BETS TODAY.“ | ✅ | Preporuka samo uz backtest dokaz po tržištu |
| Ticket builder (3 profila, pesimistični EV, korelacija) | ✅ | Kelly na pesimističnoj verovatnoći, limit izloženosti po događaju; noge se spajaju samo kad je zavisnost izmerena (isti dan i 1–7 dana; 1X2, dupla šansa, O/U 2,5) |
| Paper trading (nepromenljiv hash-chain ledger, CLV, flat + Kelly) | ✅ | Strana „Paper Trading“, `/api/paper`, `/api/paper/verify` |
| Istraživački modul (`app/research`) | ✅ | Paired OOS poređenja, log-pool test, studija 29 liga sa Holm korekcijom |
| Risk management (budžet, % po tiketu, dnevni limit, kill switch) | ✅ | Bez Martingale, bez jurenja gubitaka |
| Odds monitor (kretanje, nestanak vrednosti, alarmi) | ✅ | Radi nad uvezenim snimcima kvota |
| Walk-forward backtest (log loss, Brier, ECE, ROI, yield+CI, drawdown, CLV) | ✅ | |
| Learning: istorija predikcija, settlement, obrasci grešaka, registry gate | ✅ | Settlement preko football-data/tennis-data rezultata |
| API (FastAPI) + dashboard (React, dark) | ✅ | 9 stranica, „Insufficient Data“ ispod praga |
| Automatsko osvežavanje (APScheduler) | ✅ | Isključeno po defaultu; ≥ 15 min |
| AdmiralBet: ručni uvoz CSV/JSON | ✅ | Srpske oznake tržišta podržane |
| AdmiralBet: automatsko čitanje sajta | ⛔ | Ponuda je u iframe-u eksternog provajdera; vidi ADMIRALBET_INTEGRATION.md |
| Postavljanje opklada, uplate, isplate | ⛔ | Namerno: sistem je read-only |
| Povrede, sastavi, suspenzije | 🟡 | Ručno ili API-Football uz ključ (nije proveren pravim ključem) |
| xG | 🟡 | Samo prikaz, od sezone 2026/27 u 18 od 22 lige; ne ulazi u model |
| Docker | ✅ | `docker compose up --build`, port samo na 127.0.0.1 |

## Stvarni rezultat (17.12.2026)
Fudbal 1X2 log loss: model 0.9887, Bet365 0.9723, closing 0.9686. Težina modela = 0 → nema preporuka.
Detalji: MODELS_AND_VALIDATION.md.

## Stanje 20.12.2026
* Urađeno: SoT blend za O/U/BTTS (značajno bolje OOS), CI za težinu modela, ispravke backtesta, tenis na stvarnim
  podacima, paper trading, studija 29 manje efikasnih liga (bez dokazane prednosti), ticket builder sa robusnim ulogom.
* I dalje: **nijedan model ne pobeđuje tržište**; sistem ispravno prikazuje „NO QUALIFIED BETS TODAY.“

## Verzija 0.2 — desktop (20.12.2026)
Urađeno:
* Windows desktop aplikacija (Tauri 2, NSIS instaler proveren u CI-ju) i 18 strana UI-ja;
* agenti sa ugovorima, rokovima, budžetima i Stop dugmetom;
* poreklo podataka i health provajdera;
* The Odds API i API-Football konektori;
* Performance Center sa odvojenim real, paper i backtest rezultatima;
* izvozi (CSV/PDF), pretraga, migracije, backup, ključevi u OS keyring-u, zaštita lokalnog API-ja;
* opcioni AI sažetak (samo tekst).

Šta nije urađeno: [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md). Kako je testirano:
[TESTING_REPORT.md](TESTING_REPORT.md).

## Faza 2 — sledeći koraci (po prioritetu)
1. **Licencirani izvor AdmiralBet kvota** (OddsPapi navodi admiralbet.rs), posle provere licence i šeme.
   Bez toga nema backtesta na stvarnim AdmiralBet kvotama.
2. **Paper trading 3–6 meseci** na ručno uvezenim AdmiralBet kvotama. Tvrdnja tek posle ≥ 500 rešenih opklada,
   uz CI yield-a iznad 0 i pozitivan CLV.
3. **Informacije koje tržište ima a model nema**: potvrđeni sastavi i povrede (API-Football), xG (Sportmonks).
   Ista paired OOS procedura; uvodi se samo uz CI koji isključuje 0.
4. **Tenis sa kvotama**: tennis-data.co.uk sa mreže gde nije blokiran (tada `train tennis` dobija tržišni dokaz),
   plus svež izvor rezultata posle juna 2026.
5. Uvođenje serve/return statistika u tenis model (postoje u Sackmann arhivi).
6. Košarka: izvor istorijskih rezultata i kvota, pa backtest; do tada ostaje eksperimentalna.
7. Produkcija: potpisivanje instalera (code signing) i potpisana automatska ažuriranja, perzistentni poslovi
   preuzimanja i treninga, šifrovanje baze (opciono). Autentifikacija API-ja, backup i CI su urađeni u v0.2.

## Pravila koja ostaju i u fazi 2
Read-only; nema lozinki u kodu; nema zaobilaženja CAPTCHA, prijave ili blokada; retrening samo kroz
walk-forward i registry gate; bez tvrdnji o profitabilnosti ispod 500 opklada i bez 95% CI iznad nule.
