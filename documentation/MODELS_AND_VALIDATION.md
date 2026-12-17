# Modeli, value logika i validacija

## Fudbal
* **Dixon-Coles** (bivarijantni Poisson + korekcija niskih rezultata ρ), vremensko opadanje težina (ξ=0.0019/dan,
  poluživot ≈ 1 godina), **ridge prior** na napad/odbranu (Bayesian MAP — timovi sa malo podataka se skupljaju ka
  proseku lige), analitički gradijent. Iz matrice rezultata: 1X2, dupla šansa, O/U 0.5–5.5, BTTS.
* **Elo** (World Football Elo multiplikator gol-razlike, prednost domaćeg terena 65, regresija 20% između sezona).
* **Forma** (poslednjih 6): golovi, šutevi, šutevi u okvir, bodovi, domaći/gostujući učinak, odmor, broj mečeva.
* **Kandidati za 1X2** u backtestu: `dc`, `dc_cal`, `elo_lr`, `lr` (multinomijalna logistička regresija nad DC+Elo+forma),
  `xgb`. Bira se **najjednostavniji** model osim ako složeniji smanji out-of-sample log loss za > 0.002.
* **Nije modelovano** (nema pouzdanog besplatnog izvora): xG/xGA, povrede, suspenzije, sastavi, motivacija.
  Ovo smanjuje `data_quality`, upisano je u upozorenja svake prognoze, a velika razlika model↔tržište se tretira kao
  znak da model ne zna nešto (npr. povreda) i opklada se odbacuje.

## Tenis
* Elo sa dinamičkim K (FiveThirtyEight), posebno ukupni i po podlozi (blend 50/50), korekcija za best-of-5 preko
  verovatnoće osvajanja seta, polovičan K za predaje, walkover se ignoriše. Umor = broj mečeva u 7 dana.
* Serve/return statistike nisu u izvoru (tennis-data.co.uk) → nisu modelovane (eksplicitno navedeno).

## Košarka (eksperimentalno)
* Elo sa margin-of-victory, back-to-back penalizacija, normalna raspodela margine i totala (σ iz reziduala).
* **Nikada ne kvalifikuje opkladu** dok ne postoji backtest na stvarnim podacima.

## Value logika
```
implied   = 1 / kvota
fer       = de-vig cele ponude (power metoda; Shin i multiplikativna dostupne)
w         = optimalna težina modela iz walk-forward backtesta (min log loss od w·model + (1−w)·tržište) × confidence/100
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

## Backtest (anti-leakage)
* DC se refituje svake nedelje samo na mečevima **pre** prozora; Elo/forma dan po dan.
* Stacker, kalibrator i težina blend-a za sezonu S uče se samo iz out-of-sample predikcija sezona < S
  (ugnježdeni walk-forward); prva test sezona je samo zagrevanje.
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

Tenis: tennis-data.co.uk je iz cloud okruženja vratio Cloudflare blokadu, pa tenis model **nije treniran na
stvarnim podacima** (vidi DATA_SOURCES.md → ručno preuzimanje). Bez toga tenis nema dokaz i ne daje preporuke.
