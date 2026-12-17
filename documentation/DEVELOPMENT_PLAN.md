# Plan razvoja i status

Legenda: ✅ radi i testirano · 🟡 radi uz navedeno ograničenje · ⛔ nije implementirano (namerno ili blokirano)

## Faza 1 — MVP (ova verzija)

| Oblast | Status | Napomena |
|---|---|---|
| Arhitektura, SQLite šema, podešavanja | ✅ | `backend/app/db.py`, `config.py` |
| Fudbal: Dixon-Coles + Elo + forma + stacking (LR/XGB) | ✅ | Trenirano na **stvarnim** podacima, 9.918 OOS utakmica |
| Fudbal: kalibracija (Platt/izotonična), reliability, ECE | ✅ | Kalibracija se uključuje samo ako smanji log loss |
| Tenis: surface Elo, best-of-5 | 🟡 | Testirano na simulaciji; stvarni podaci blokirani (Cloudflare) u razvojnom okruženju |
| Košarka: Elo MOV | 🟡 | Eksperimentalno, nikad ne daje preporuke |
| De-vig (power/Shin/multiplikativno), EV, edge, skorovi | ✅ | |
| Filter + „NO QUALIFIED BETS TODAY.“ | ✅ | Preporuka samo uz backtest dokaz po tržištu |
| Ticket builder (3 profila, pesimistični EV, korelacija) | ✅ | |
| Risk management (budžet, % po tiketu, dnevni limit, kill switch) | ✅ | Bez Martingale, bez jurenja gubitaka |
| Odds monitor (kretanje, nestanak vrednosti, alarmi) | ✅ | Radi nad uvezenim snimcima kvota |
| Walk-forward backtest (log loss, Brier, ECE, ROI, yield+CI, drawdown, CLV) | ✅ | |
| Learning: istorija predikcija, settlement, obrasci grešaka, registry gate | ✅ | Settlement preko football-data/tennis-data rezultata |
| API (FastAPI) + dashboard (React, dark) | ✅ | 9 stranica, „Insufficient Data“ ispod praga |
| Automatsko osvežavanje (APScheduler) | ✅ | Isključeno po defaultu; ≥ 15 min |
| AdmiralBet: ručni uvoz CSV/JSON | ✅ | Srpske oznake tržišta podržane |
| AdmiralBet: automatsko čitanje sajta | ⛔ | Ponuda je u iframe-u eksternog provajdera; vidi ADMIRALBET_INTEGRATION.md |
| Postavljanje opklada, uplate, isplate | ⛔ | Namerno: sistem je read-only |
| xG, povrede, sastavi, suspenzije | ⛔ | Nema pouzdanog besplatnog izvora |
| Docker | ✅ | `docker compose up --build`, port samo na 127.0.0.1 |

## Stvarni rezultat (17.12.2026)
Fudbal 1X2 log loss: model 0.9887, Bet365 0.9723, closing 0.9686. Težina modela = 0 → nema preporuka.
Detalji: MODELS_AND_VALIDATION.md.

## Faza 2 — sledeći koraci (po prioritetu)
1. **Licencirani izvor AdmiralBet kvota** (agregator koji navodi AdmiralBet RS), posle provere licence i šeme.
2. **Tenis na stvarnim podacima**: pokrenuti `train tennis` sa mreže gde tennis-data.co.uk nije blokiran.
3. **Dodatne informacije za fudbal**: xG (licencirani izvor), potvrđeni sastavi pred utakmicu. Tek uz njih
   je realno da model doda nešto tržištu.
4. **Manje efikasne lige** (npr. E2/E3, SC1, B1, T1 iz istog izvora): ista validacija, posebna evidencija po ligi.
5. Košarka: izvor istorijskih rezultata i kvota, pa backtest; do tada ostaje eksperimentalna.
6. Live prikupljanje sopstvenih AdmiralBet snimaka kvota → backtest na stvarnim AdmiralBet kvotama i CLV.

## Pravila koja ostaju i u fazi 2
Read-only; nema lozinki u kodu; nema zaobilaženja CAPTCHA, prijave ili blokada; retrening samo kroz
walk-forward i registry gate; bez tvrdnji o profitabilnosti ispod 500 opklada i bez 95% CI iznad nule.
