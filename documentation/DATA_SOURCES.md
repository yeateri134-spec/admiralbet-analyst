# Izvori podataka

Od 0.5.0 aplikacija koristi samo fudbal. Potpun spisak ispitanih izvora je i u aplikaciji: *Betting Sources → All data sources*
(`backend/app/intelligence/catalogue.json`, stanje decembar 2026).

## Pregled za 0.5.0 (cena, pokrivenost, ograničenja, licenca)

| Izvor | Stanje | Cena | Istorija i pokrivenost | Ograničenja API-ja | Licenca ili uslovi |
|---|---|---|---|---|---|
| football-data.co.uk | **povezano, stvarni podaci** | besplatno | 22 lige sa statistikom, još 15 sa rezultatima i zatvarajućim cenama | fajlovi, dva puta nedeljno | **samo privatna lica**; izričito ne za komercijalne proizvode ni za proizvode za treniranje sa automatskim programima |
| transfermarkt-datasets | **samo istraživanje, stvarni podaci** | besplatno | 11 prvih liga, stalo 6.7.2026. | fajlovi | CC0 prema repozitorijumu |
| API-Football | konektor postoji, **nije proveren pravim ključem** | besplatno 100 zahteva dnevno ([cenovnik](https://www.api-football.com/pricing)) | zavisi od lige i plana | limit po analizi u aplikaciji | nalog i uslovi izvora |
| OddsPapi | konektor postoji, **nije proveren pravim ključem** | besplatan plan | tekući mečevi | mesečni budžet u aplikaciji | nalog i uslovi izvora |
| The Odds API | konektor postoji, **nije proveren pravim ključem** | besplatan plan, veći se plaća | tekući mečevi, bez AdmiralBet Srbija | limit po analizi | nalog i uslovi izvora |
| Sportmonks xG | nije povezano | xG Basic 19–99 € mesečno uz osnovni plan ([opis](https://www.sportmonks.com/blogs/xg-pricing-explained/)) | od 2024/25 ([pokrivenost](https://docs.sportmonks.com/v3/tutorials-and-guides/tutorials/expected/coverage)) | po planu | ugovor sa izvorom |
| StatsBomb open data | nije povezano | besplatno | izabrane sezone, bez tekućih | — | istraživanje uz navođenje; klađenje nije jasno dozvoljeno |
| Understat, FBref | nedostupno | — | — | — | uslovi nisu nađeni, odnosno napredni podaci su uklonjeni |
| football-data.org | nije povezano | postave od 29 € mesečno | 12 takmičenja besplatno | 10 zahteva u minutu | nalog i uslovi izvora |
| Open-Meteo | nije povezano | besplatno za nekomercijalnu upotrebu | ceo svet, i istorija | do 10.000 zahteva dnevno | CC BY 4.0 |
| Telegram, Discord, Reddit | **samo ručni unos** | — | — | — | automatsko čitanje zabranjeno ili traži odobrenje |
| bettingexpert, Blogabet, Tipstrr, OLBG, Forebet | **samo ručni unos** | delom se plaća | — | — | uslovi nisu potvrđeni ili ne dozvoljavaju automatsko čitanje |

**Vaši ključevi:** za automatske AdmiralBet cene OddsPapi, za povrede i postave API-Football. Oba imaju besplatan plan. xG se plaća i nije
potreban da bi aplikacija radila. Nijedan plaćeni nalog nije otvoren.

**Vremenska prognoza:** direktiva dozvoljava vreme samo uz statistički dokaz. Taj ogled nije urađen, pa vreme nije ulaz.

## Izvori u detalje

| Izvor | Šta daje | Upotreba | Ograničenja |
|---|---|---|---|
| football-data.co.uk (`mmz4281/{sezona}/{liga}.csv`, `fixtures.csv`) | Rezultati, šutevi, šutevi u okvir, kvote (Bet365 pre-match i closing, Pinnacle pre-match i closing, prosek/max) za 8 glavnih evropskih liga | Trening, backtest, CLV, settlement | Nema xG, sastava, povreda; rezultati se ažuriraju par puta nedeljno |
| tennis-data.co.uk (`{godina}/{godina}.xlsx`, WTA `{godina}w/`) | ATP/WTA mečevi, podloga, rang, Bet365 i Pinnacle kvote | Tenis Elo, backtest, settlement | Nema serve/return statistika. Cloudflare može da odbije automatski pristup (vidi niže) |
| Jeff Sackmann tennis_atp / tennis_wta (preko Hugging Face arhive `Aneeshers/tennis-sackmann-archive`) | ATP/WTA mečevi 2010–jun 2026, podloga, rang, serve statistike, ishod (W/O, RET, DEF) | Tenis Elo trening i backtest kad tennis-data.co.uk nije dostupan (`data_collection/sports_data/tennis_sackmann.py`) | **Nema kvota** → nema poređenja sa tržištem, tenis ne daje preporuke. Licenca **CC BY-NC-SA 4.0** (samo nekomercijalno, uz navođenje autora). Arhiva se završava u junu 2026 → nije sveža za tekuće mečeve |
| football-data.co.uk niže lige (E2, E3, EC, SC0–SC3, B1, G1, T1, SP2, D2, I2, F2) | Isto kao glavne lige (rezultati, šutevi gde postoje, Bet365 pre-match i closing) | Istraživanje manje efikasnih liga (`app/research/football_lab.py`) | Ne koristi se u produkciji dok liga ne prođe validaciju |
| football-data.co.uk „extra“ lige (`new/{KOD}.csv`: ARG, AUT, BRA, CHN, DNK, FIN, IRL, JPN, MEX, NOR, POL, ROU, SWE, SWZ, USA) | Rezultati + **samo closing** kvote (Pinnacle, Bet365, prosek, max) | Istraživanje | Nema šuteva ni pre-match kvota → poređenje samo sa closing tržištem |
| AdmiralBet (ručni uvoz) | Aktuelne kvote koje korisnik prepiše | Value detekcija, monitoring | Tačnost zavisi od prepisa |
| OddsPapi (`admiralbet.rs`) | AdmiralBet kvote pre meča, ako vaš ključ prođe test ugovora | Arhiva AdmiralBet kvota, value detekcija | **Nije testirano sa pravim ključem.** 250 zahteva mesečno u besplatnom planu (vidi ADMIRALBET_INTEGRATION.md) |
| football-data.co.uk `fixtures.csv` | Mečevi sledećeg kola, vreme početka, 1X2 kvote 6 kladionica, prosek i maksimum | Automatsko otkrivanje mečeva, konsenzus tržišta | Objavljuje se oko dva puta nedeljno pred kolo; O/U 2,5 ima samo jedna kladionica, pa nema O/U konsenzusa |
| AdmiralBet (sajt) | — | Ne čita se: uslovi sajta zabranjuju automatizovane alate | — |
| Košarka (CSV `data/raw/basketball/games.csv`) | date, league, home, away, home_pts, away_pts | Eksperimentalni model | Nema ugrađenog besplatnog izvora |

Lige (podesivo): E0 Premier League, E1 Championship, SP1 La Liga, D1 Bundesliga, I1 Serie A, F1 Ligue 1,
N1 Eredivisie, P1 Primeira Liga.

Aliasi imena: `data/aliases.json` → `{"teams": {"ime na AdmiralBet-u": "ime u skupu podataka"}}`.

## Ručno preuzimanje (kada izvor odbije automatski pristup)

Sistem ne zaobilazi Cloudflare, CAPTCHA ni 401/403/429. Na takav odgovor prijavljuje `SOURCE BLOCKED` i staje.
Tokom razvoja tennis-data.co.uk je cloud IP adresi vraćao Cloudflare „Attention Required“. Tenis je zato
treniran na Sackmann arhivi (stvarni rezultati, bez kvota). Sa kućne mreže tennis-data.co.uk obično radi;
tada `train tennis` automatski koristi njega i dobija poređenje sa tržištem. Ako ne radi:

1. U pregledaču preuzmite `https://www.tennis-data.co.uk/2025/2025.xlsx` (ATP) i `.../2025w/2025.xlsx` (WTA),
   za svaku godinu koju želite.
2. Sačuvajte ih kao `data/raw/tennis/atp_2025.xlsx` i `data/raw/tennis/wta_2025.xlsx`.
3. `python -m app.cli train tennis --no-download`.

Isto važi za fudbal: `data/raw/football/{LIGA}_{SEZONA}.csv`, npr. `E0_2526.csv`.

## Kako se svaki izvor prati

*Data Providers* za svaki izvor pokazuje: status, da li ključ postoji, stanje, pokrivene kladionice, sportove i tržišta,
ograničenja, istoriju, cenu, broj zahteva u mesecu, poslednji uspešan odgovor, poslednju grešku i svežinu podataka.
Evidencija zahteva je u tabeli `provider_requests` (bez ključeva i bez sadržaja odgovora).

## Sportski podaci: šta postoji, a šta ne (22.12.2026)

| Podatak | Izvor u aplikaciji | Vreme i pouzdanost | Poznato pre meča | Ulazi u model |
|---|---|---|---|---|
| Raspored | football-data.co.uk `fixtures.csv`, OddsPapi (uz ključ) | vreme uvoza na svakom događaju | da | da |
| Rezultati i statistika timova | football-data.co.uk | datum fajla; provera sukoba izvora | samo mečevi pre dana procene | da |
| Tabela | računa se iz istih rezultata | kao rezultati | da | posredno (Elo, golovi) |
| Povrede i suspenzije | ručni unos (*Injury & Lineup Intelligence*) ili API-Football (uz vaš ključ) | izvor i nivo pouzdanosti uz svaki izveštaj; API **nije testiran sa pravim ključem** | da | ne: samo zaustavlja predlog radi ručne provere |
| Sastavi | ručni unos ili API-Football (uz vaš ključ) | kao gore | tek oko sat pre početka | ne |
| xG | nema dozvoljenog besplatnog izvora | — | — | ne; pseudo-xG iz šuteva je ispitan i ne pobeđuje tržište |
| Događaji uživo | nema | — | — | ne |
| Vremenska prognoza | nije uvedena | — | da | ne: nijedna dodatna grupa ulaza nije poboljšala tržišnu cenu, pa novi izvor sada nije opravdan |
| Tipovi iz zajednica | ručni unos (*Betting Sources*) | izvor je UNVERIFIED dok nema potpunu i dovoljno dugu istoriju | da | ne: nikad ne proizvode preporuku |
| Tenis: servis, riter, brejk lopte, umor | Sackmann arhiva | datumi mečeva su približni; arhiva staje u junu 2026 | da | ne: samo ranije istraživanje; van upotrebe od 0.5.0 |

Licenca je uslov, ne formalnost: Sackmann arhiva sme samo za nekomercijalnu upotrebu. Za komercijalnu upotrebu
aplikacije teniski model mora da se trenira na drugom, licenciranom izvoru.

## Istraživanje kvalitetnijih izvora (decembar 2026)

Ništa od ovoga **nije** integrisano: nijedan izvor nije istovremeno besplatan, dozvoljen za ovu upotrebu i
proveren. Konektor se piše tek kada se uslovi i šema mogu proveriti na stvarnom odgovoru.

| Potreba | Izvor | Nalaz |
|---|---|---|
| xG | FBref | Od januara 2026 više nema Opta naprednih statistika ni xG ([Awful Announcing](https://awfulannouncing.com/soccer/sports-reference-pulls-advanced-data-agreement-violation-dispute.html)) |
| xG | Understat | Nema zvaničnog API-ja; postoje samo scraperi trećih strana; uslovi korišćenja nisu potvrđeni → ne koristi se |
| xG | Sportmonks | xG je plaćeni dodatak (od ~29 €/mesec, [cenovnik](https://www.sportmonks.com/football-api/plans-pricing)) — najrealnija licencirana opcija |
| Sastavi, povrede | API-Football (api-sports) | Besplatno 100 zahteva/dan, endpointi za sastave i povrede ([api-football.com](https://api-football.com)); xG nije potvrđen |
| Sastavi, povrede | football-data.org | Besplatno za 12 takmičenja; povrede/sastavi samo u plaćenim paketima |
| Statistika igrača | KickoffAPI, OpenFoot ([sportsapis.dev](https://sportsapis.dev)) | Mlađi servisi, pokrivenost i licenca neprovereni |
| Tenis sa kvotama | tennis-data.co.uk | Najbolji besplatni izvor (Bet365 + Pinnacle), ali iz cloud okruženja vraća Cloudflare 403 — ne zaobilazi se |

**Preporuka:** jedan plaćeni licencirani izvor (npr. Sportmonks sa xG ili API-Football za sastave/povrede),
pa test istom paired walk-forward procedurom kao SoT blend. Uvodi se samo ako out-of-sample poboljšanje
ima CI koji isključuje nulu.
