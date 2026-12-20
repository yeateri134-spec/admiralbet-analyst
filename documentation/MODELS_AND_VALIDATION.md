# Modeli, value logika i validacija

## Fudbal
* **Dixon-Coles** (bivarijantni Poisson + korekcija niskih rezultata ρ), vremensko opadanje težina (ξ=0.0019/dan,
  poluživot ≈ 1 godina), **ridge prior** na napad/odbranu (Bayesian MAP — timovi sa malo podataka se skupljaju ka
  proseku lige), analitički gradijent. Iz matrice rezultata: 1X2, dupla šansa, O/U 0.5–5.5, BTTS.
* **Shots-on-target blend za golove (od 20.12.2026):** drugi Dixon-Coles se fituje na šuteve u okvir, a
  očekivani golovi za O/U i BTTS su `exp(0.5·log λ_golovi + 0.5·log(konverzija·λ_SoT))`, gde je konverzija =
  golovi / šutevi u okvir lige u poslednjih 365 dana. 1X2 i dupla šansa i dalje koriste samo golove
  (vidi rezultate niže — za 1X2 poboljšanje nije značajno).
* **Elo** (World Football Elo multiplikator gol-razlike, prednost domaćeg terena 65, regresija 20% između sezona).
* **Forma** (poslednjih 6): golovi, šutevi, šutevi u okvir, bodovi, domaći/gostujući učinak, odmor, broj mečeva.
* **Kandidati za 1X2** u backtestu: `dc`, `dc_cal`, `elo_lr`, `lr` (multinomijalna logistička regresija nad DC+Elo+forma),
  `xgb`. Bira se **najjednostavniji** model osim ako složeniji smanji out-of-sample log loss za > 0.002.
* **Nije modelovano** (nema pouzdanog besplatnog izvora): xG/xGA, povrede, suspenzije, sastavi, motivacija.
  Ovo smanjuje `data_quality`, upisano je u upozorenja svake prognoze, a velika razlika model↔tržište se tretira kao
  znak da model ne zna nešto (npr. povreda) i opklada se odbacuje.

## Tenis
* Elo sa dinamičkim K = 200/(n+5)^0.4 (podešeno na 2013–2018, potvrđeno na 2019+), posebno ukupni i po podlozi
  (blend 50/50), korekcija za best-of-5 preko verovatnoće osvajanja seta, polovičan K za predaje i
  diskvalifikacije, walkover se ignoriše. Umor = broj mečeva u 7 dana.
* Prognoza se daje samo kada oba igrača imaju ≥ 20 rejtingovanih mečeva — samo na toj populaciji je model validiran.
* Serve/return statistike postoje u Sackmann arhivi, ali još nisu uključene u model.

## Košarka (eksperimentalno)
* Elo sa margin-of-victory, back-to-back penalizacija, normalna raspodela margine i totala (σ iz reziduala).
* **Nikada ne kvalifikuje opkladu** dok ne postoji backtest na stvarnim podacima.

## Value logika
```
implied   = 1 / kvota
fer       = de-vig cele ponude (power metoda; Shin i multiplikativna dostupne)
w         = optimalna težina modela iz walk-forward backtesta (min log loss od w·model + (1−w)·tržište;
            za 1X2 multinomijalno, ranije je bilo „one-vs-rest“) × confidence/100
            — koristi se SAMO ako 95% bootstrap interval za w (nedeljni blokovi) isključuje 0, inače w = 0
adjusted  = w·model + (1−w)·fer
EV        = adjusted × kvota − 1          (primer iz specifikacije: 0.58 × 2.00 − 1 = +16%)
```
Opklada se kvalifikuje samo ako važi **sve**: tržište ima backtest dokaz (n ≥ 500, w ≥ 0.05), EV ≥ min, edge ≥ min,
data quality i confidence iznad praga, kvota u opsegu, sirovi model EV > 0, razlika model−tržište ≤ 12 p.p.,
kvota se nije značajno skratila od prvog viđenja, događaj ne počinje za < 10 min, sistem nije zaustavljen.

## Tiketi
Profili (Conservative / Balanced / Higher risk) imaju pragove za verovatnoću noge, ukupnu verovatnoću, maksimalnu
kvotu i **pesimistični EV** (svaka noga umanjena za svoju nesigurnost). Tiket sa k nogu se prihvata samo ako ima veći
očekivani log-rast od svakog svog (k−1) podskupa — noge se ne dodaju da bi se veštački podigla kvota. Jedna noga po
događaju; nezavisnost različitih događaja je navedena pretpostavka; za korelisane noge postoji Gaussian-copula Monte Carlo.

Od 20.12.2026:
* **Ulog = frakcioni Kelly na pesimističnoj verovatnoći** (ne na tačkastoj). Nesiguran edge → manji ili nulti ulog.
* Rangiranje po očekivanom log-rastu pri tom robusnom ulogu.
* **Limit izloženosti po događaju preko svih profila:** događaj je u najviše `tickets.max_tickets_per_event` (2) tiketa,
  a zbir predloženih uloga na tiketima sa tim događajem ≤ `risk.max_stake_pct`.
* Pretpostavka nezavisnosti je **proverena**: korelacija reziduala (ishod − verovatnoća) između utakmica iste lige
  istog dana je −0.006 (pobeda domaćina) i −0.002 (over 2.5) na 18.980 parova (9.918 OOS utakmica). Nema
  merljive korelacije, pa se proizvod verovatnoća zadržava.

## Backtest (anti-leakage)
* DC se refituje svake nedelje samo na mečevima **pre** prozora; Elo/forma dan po dan.
* Stacker, kalibrator i težina blend-a za sezonu S uče se samo iz out-of-sample predikcija sezona < S
  (ugnježdeni walk-forward); prva test sezona je samo zagrevanje.
* Težina blend-a za sezonu S se računa iz verovatnoća **izabranog** modela (ranije je greškom korišćen Dixon-Coles,
  a klađeno na verovatnoće stackera).
* Klađenje po pre-match kvotama; closing kvote se koriste **samo** za CLV.
* Metrike: log loss, Brier, ECE + reliability tabele, ROI, yield sa bootstrap 95% CI, win rate, max drawdown, CLV.
* Ispod 500 opklada izveštaj piše „INSUFFICIENT SAMPLE … nije dokaz profitabilnosti“.

## Test „poštenja“ sistema
`tests/test_backtesting.py` simulira tržište koje zna **tačne** verovatnoće: sistem mora da dodeli modelu težinu
≈ 0 i da ne nađe „vrednost“. Kada je tržište namerno šumovito, sistem mora da prepozna da model ima prednost.

## Rezultati na stvarnim podacima (walk-forward, pokrenuto 17.12.2026)

Izvor: football-data.co.uk, 8 liga (E0, E1, SP1, D1, I1, F1, N1, P1), sezone 2021/22–2026/27 (tekuća do 14.12.2026).
2021/22 služi samo za početni fit, 2022/23 je zagrevanje za stacker/kalibraciju, a ocenjuju se sezone
2023/24–2026/27: **9.918 utakmica out-of-sample**.

| 1X2, log loss (niže = bolje) | vrednost |
|---|---|
| Dixon-Coles | 0.9936 |
| Dixon-Coles + kalibracija | 0.9950 |
| Elo + logistička regresija | 0.9938 |
| XGBoost (stacker) | 0.9931 |
| **Logistička regresija nad DC+Elo+forma (izabrano)** | **0.9887** |
| Bet365 pre-match (de-vig) | 0.9723 |
| Closing linija (Pinnacle za 7.260 meč., Bet365 closing za 2.658 gde Pinnacle više nije u izvoru) | 0.9686 |

O/U 2.5: model 0.6787 (kalibrisan) prema Bet365 0.6688. ECE kalibracije modela: 0.008–0.013.

**Zaključak:** najbolji model je dobro kalibrisan, ali je **lošiji od tržišta** na svim validiranim tržištima.
Optimalna težina modela u blend-u je **0.00** za 1X2, DC i O/U 2.5, pa backtest strategija **nije postavila nijednu
opkladu** i sistem sa podrazumevanim podešavanjima za fudbal prikazuje „NO QUALIFIED BETS TODAY.“
To je očekivan i ispravan ishod za model koji koristi samo javne rezultate i šuteve protiv tržišta glavnih
evropskih liga. Ne prikazuje se nikakav ROI jer opklada nije bilo.

`confidence` u prognozi meri koliko podataka i stabilnosti model ima za taj meč; **ne znači** da model pobeđuje
tržište. Da li model nešto dodaje tržištu određuje isključivo backtest dokaz (težina w).

Šta bi realno moglo da promeni ovaj rezultat (nije implementirano): xG podaci, sastavi i povrede pre početka
utakmice, manje efikasne lige, i rano uhvaćene kvote pre nego što se tržište pomeri.

## Unapređenja i rezultati (20.12.2026)

Svaka izmena je upoređena sa prethodnom verzijom **na istim out-of-sample redovima**: razlika log loss-a po
utakmici, 95% interval iz bootstrap-a po nedeljnim blokovima. Hiperparametri su birani samo na periodu za
podešavanje (fudbal: sezona 2022/23; tenis: 2013–2018), a ocenjivani na kasnijem periodu.
Reprodukcija: `python -m app.research.football_lab rates|report|leagues`, `python -m app.research.tennis_lab`.

### Fudbal (8 glavnih liga, 9.918 OOS utakmica 2023/24–2026/27)

| Eksperiment | Δ log loss (novo − staro) | 95% CI | Odluka |
|---|---|---|---|
| SoT blend β=0.5, **O/U 2.5** | −0.0052 | [−0.0073, −0.0031] | ✅ uvedeno |
| SoT blend, O/U 1.5 | −0.0038 | [−0.0053, −0.0022] | ✅ uvedeno |
| SoT blend, O/U 3.5 | −0.0053 | [−0.0074, −0.0033] | ✅ uvedeno |
| SoT blend, BTTS | −0.0035 | [−0.0051, −0.0019] | ✅ uvedeno |
| SoT blend, 1X2 | −0.0008 | [−0.0032, +0.0016] | ❌ nije značajno, 1X2 ostaje samo na golovima |
| Prior za promovisane timove (zajednički procenjen) | +0.0007 (1X2), +0.0007 (O/U) | [+0.0003, +0.0011] | ❌ **lošije**, nije uvedeno |

Produkcijski retrening posle izmena: 1X2 0.9887 (nepromenjeno), O/U 2.5 0.6787 → **0.6774**; Bet365 O/U 2.5 0.6688.
Model je i dalje **lošiji od tržišta** na svim tržištima, a težina modela je w = 0 sa 95% CI [0, 0] (1X2)
i [0, 0.15] (O/U 2.5), dakle bez preporuka.

**Zašto model ne pobeđuje tržište (dijagnostika):**
* Log-pool test (logistička regresija nad log(tržište) i log(model), trenirana samo na ranijim sezonama):
  dodavanje modela tržištu menja log loss za +0.0004, CI [−0.0014, +0.0021]. Model **ne sadrži informaciju koju
  kvota već nema** — nije problem kalibracija, nego sadržaj.
* Zaostatak za tržištem je najveći na početku sezone (+0.029 u prvom mesecu prema ~+0.015 kasnije): tržište
  odmah zna za transfere, trenere i sastave, a model uči samo iz rezultata.
* Model koristi samo javne rezultate i šuteve; tržište cene i ljudi sa sastavima, povredama, xG i novcem
  profesionalaca. Bez takvih informacija realno je očekivati da model zaostaje.
* „Naivno“ klađenje (model EV ≥ 3% po Bet365 pre-match kvoti, 1 opklada po meču) daje yield od −5% do −25% po ligi.
  Zato filter sa obaveznim dokazom (w > 0) postoji.

### Manje efikasne lige (bez pretpostavke da prednost postoji)

29 liga, isti model i β (ništa nije podešavano po ligi), Holm-Bonferroni korekcija preko liga:

| Grupa | Tržište za poređenje | n | Lige gde je model bolji od tržišta | Log-pool (model dodaje info) posle Holm-a | Pozitivan yield posle Holm-a |
|---|---|---|---|---|---|
| 14 nižih evropskih (E2, E3, EC, SC0–3, B1, G1, T1, SP2, D2, I2, F2) | Bet365 pre-match | 16.244 | 0 / 14 | 0 / 14 (zbirno Δ +0.0005, CI [−0.0003, +0.0013]) | 0 / 14 |
| 15 vanevropskih/manjih (ARG, AUT, BRA, CHN, DNK, FIN, IRL, JPN, MEX, NOR, POL, ROU, SWE, SWZ, USA) | Pinnacle closing | 12.148 | 0 / 15 | 0 / 15 (zbirno **lošije**: Δ +0.0012, CI [+0.0001, +0.0022]) | 0 / 15 |

Nekoliko liga ima pozitivan tačkasti yield (POL +5.6%, SWZ +6.9%, JPN +0.7%, sve uz closing kvote), ali svi
intervali obuhvataju nulu, a posle korekcije za 15 testova ništa ne ostaje. **Statistički dokazana prednost
nije pronađena ni u jednoj ligi.** Niže lige ostaju samo istraživački podaci; produkcija koristi samo lige na
kojima je aktivni model validiran.

### Tenis (stvarni podaci, Sackmann arhiva, ATP+WTA)

| Model (ocena 2019–2026, 28.733 meča, oba igrača ≥ 20 mečeva) | log loss | tačnost |
|---|---|---|
| Ranking logistički benchmark | 0.6397 | 63.0% |
| Elo samo ukupni | 0.6298 | — |
| Surface Elo (stari K) | 0.6267 | 64.6% |
| **Surface Elo, K=200 (podešeno na 2013–2018)** | **0.6251** | — |

Surface Elo prema rangiranju: Δ −0.0131, CI [−0.0168, −0.0091]. Podešeni K prema starom: Δ −0.0015,
CI [−0.0021, −0.0010]. Finija pretraga (K=125, težina podloge 0.4) bila je malo bolja na periodu za podešavanje,
ali na 2019+ nije značajno bolja (CI [−0.0029, +0.0001]), pa je zadržan K=200. Poboljšanje je malo (~0.2%).
ECE 0.016 (produkcijski backtest 2012–2026, n = 57.564). Kalibracija nije uključena jer nije smanjila log loss
za > 0.002.

**Ograničenje:** arhiva **nema kvote**, pa ne postoji poređenje sa tržištem ni dokaz w > 0. Tenis zato ne daje
preporuke. Arhiva se završava u junu 2026. Licenca CC BY-NC-SA: samo nekomercijalno.

### Ispravljene statističke greške
1. Težina blend-a u backtest simulaciji računata je iz Dixon-Coles verovatnoća, a primenjivana na verovatnoće stackera.
2. 1X2 težina je računata „one-vs-rest“ binarno (pogrešna metrika, 0.569 umesto 0.972) — sada multinomijalno.
3. Težina w je bila tačkasta procena bez nesigurnosti — sada ima bootstrap CI, a koristi se samo ako CI isključuje 0.
4. Tenis je davao prognoze i za igrače sa 1–19 mečeva, iako je validiran samo na ≥ 20 — sada nema prognoze.
5. Produkcija je mogla da učita i istraživačke (niže) lige — sada samo lige na kojima je aktivni model validiran.

`paper_bets` (vidi README) je sada izvor istine za buduću ocenu na stvarnim AdmiralBet kvotama.
