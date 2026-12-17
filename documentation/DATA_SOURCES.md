# Izvori podataka

| Izvor | Šta daje | Upotreba | Ograničenja |
|---|---|---|---|
| football-data.co.uk (`mmz4281/{sezona}/{liga}.csv`, `fixtures.csv`) | Rezultati, šutevi, šutevi u okvir, kvote (Bet365 pre-match i closing, Pinnacle pre-match i closing, prosek/max) za 8 glavnih evropskih liga | Trening, backtest, CLV, settlement | Nema xG, sastava, povreda; rezultati se ažuriraju par puta nedeljno |
| tennis-data.co.uk (`{godina}/{godina}.xlsx`, WTA `{godina}w/`) | ATP/WTA mečevi, podloga, rang, Bet365 i Pinnacle kvote | Tenis Elo, backtest, settlement | Nema serve/return statistika. Cloudflare može da odbije automatski pristup (vidi niže) |
| AdmiralBet (ručni uvoz) | Aktuelne kvote koje korisnik prepiše | Value detekcija, monitoring | Tačnost zavisi od prepisa |
| AdmiralBet (web) | — | Isključeno dok se ne verifikuje (vidi ADMIRALBET_INTEGRATION.md) | — |
| Košarka (CSV `data/raw/basketball/games.csv`) | date, league, home, away, home_pts, away_pts | Eksperimentalni model | Nema ugrađenog besplatnog izvora |

Lige (podesivo): E0 Premier League, E1 Championship, SP1 La Liga, D1 Bundesliga, I1 Serie A, F1 Ligue 1,
N1 Eredivisie, P1 Primeira Liga.

Aliasi imena: `data/aliases.json` → `{"teams": {"ime na AdmiralBet-u": "ime u skupu podataka"}}`.

## Ručno preuzimanje (kada izvor odbije automatski pristup)

Sistem ne zaobilazi Cloudflare, CAPTCHA ni 401/403/429. Na takav odgovor prijavljuje `SOURCE BLOCKED` i staje.
Tokom razvoja tennis-data.co.uk je cloud IP adresi vraćao Cloudflare „Attention Required“, pa je tenis model
**istreniran samo na simuliranim podacima u testovima**, ne na stvarnim. Sa kućne mreže sajt obično radi normalno.
Ako ne radi:

1. U pregledaču preuzmite `https://www.tennis-data.co.uk/2025/2025.xlsx` (ATP) i `.../2025w/2025.xlsx` (WTA),
   za svaku godinu koju želite.
2. Sačuvajte ih kao `data/raw/tennis/atp_2025.xlsx` i `data/raw/tennis/wta_2025.xlsx`.
3. `python -m app.cli train tennis --no-download`.

Isto važi za fudbal: `data/raw/football/{LIGA}_{SEZONA}.csv`, npr. `E0_2526.csv`.
