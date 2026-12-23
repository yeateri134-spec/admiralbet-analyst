# Modeli, value logika i validacija

## Football Quant Engine 0.5.0 (22.12.2026, stvarni podaci)

**Zaključak: nijedan model nema dokazanu prednost koja bi donela novac. Aktivni model se zato nije promenio, a izlaz je i
dalje NO BET.** Prognozu malo bolju od cene pre meča daje samo model očekivane zatvarajuće cene. Prinos takvih opklada nije
statistički dokazan.

* **Podaci:** 111.169 mečeva, 22 lige, od 27.07.2012. do 16.12.2026. (football-data.co.uk, samo za privatnu upotrebu). Za 11
  prvih liga i vrednost ekipa, postave i treneri (transfermarkt-datasets, CC0, do jula 2026).
* **Pravila su zapisana pre rezultata** (`FOOTBALL_QUANT_AUDIT.md`, odeljak 7). Otkrivanje: sezone 2014/15–2020/21, 53.486
  mečeva. Potvrda: 2021/22–2026/27, 42.021 meč. Svaka sezona se predviđa samo iz ranijih. „Bolji“ znači Holm-korigovano
  p < 0,05 **u obe faze**.
* **Kod:** `backend/app/research/quant/` (rejtinzi, raspodele golova, studija, objava). Rezultat:
  `backend/app/research/published/football_quant.json`, u aplikaciji *Model Research*.

### Hipoteze

| # | Tvrdnja | Ishod | Razlika log loss-a (otkrivanje / potvrda) |
|---|---|---|---|
| H1 | dinamički napad i odbrana bolji su od statičkog Dixon-Coles modela | potvrđeno | 1X2 −0,0033 / −0,0090; O/U 2,5 −0,0093 / −0,0115 |
| H2 | napredni Elo bolji je od jednog Elo rejtinga | potvrđeno samo za 1X2 | −0,0045 / −0,0051 |
| H3 | ansambl je bolji od najboljeg pojedinačnog modela | potvrđeno samo za 1X2, mala razlika | slaganje −0,0007 / −0,0005 prema CatBoost-u |
| H4 | bivarijantni Poisson ili negativna binomna bolje opisuju rezultat od Dixon-Coles-a | nije potvrđeno | +0,0005 / +0,0005 (lošije) |
| H5 | raspodela golova izvedena iz tržišnih cena bolja je od modela timova | potvrđeno | oba daju gol −0,0076 / −0,0060; tačan rezultat −0,0385 / −0,0365 |
| H6 | vrednost ekipe, izostanci, raspored i trener dodaju nešto tržišnoj ceni | nije potvrđeno | vrednost ekipe +0,0000 / −0,0006 |
| H7 | objavljena postava dodaje nešto ceni pre meča | nije potvrđeno | −0,0001 / −0,0004 |
| H8 | kretanje do zatvarajuće cene može da se predvidi i to vredi novca | delimično: CLV da, prinos nije dokazan | objašnjeno 1–5% kretanja |
| H9 | ispravka favorita i autsajdera popravlja tržište | nije potvrđeno | 1X2 −0,0000 / −0,0002 |

### Pojedinačne osobine preko tržišne cene (0.5.2, 23.12.2026)

32 osobine iz pet grupa (snaga tima, xG i šutevi, sastavi i izostanci, raspored, tržište) ispitane su zasebno, na 1X2 i na
2,5 gola. Protokol je zapisan i objavljen pre pokretanja. **Nijedna nije prošla obe faze i nijedna ne ulazi u predloge.**
Kontrole su se ponašale kako treba. Ceo protokol, svi rezultati i spisak osobina za koje nema podataka su u
`QUANT_RESEARCH_A_E.md`.

### Modeli bez tržišne cene prema tržištu (1X2, potvrda, manji log loss je bolji)

| Model | Log loss | Razlika prema tržištu |
|---|---|---|
| tržište pre meča (prosek kladionica bez marže) | 0,9975 | — |
| statički Dixon-Coles | 1,0213 | +0,0240 |
| slaganje više modela (najbolji bez tržišta) | 1,0094 | +0,0121 |
| zatvarajuća cena (samo za poređenje) | 0,9940 | −0,0036 |

Svi modeli koji ne vide cenu lošiji su od tržišta: za 1X2 za 0,012 do 0,025, za O/U 2,5 za 0,004 do 0,016. LightGBM, CatBoost
i Random Forest su ispitani, ostaju samo u istraživanju i nisu zavisnost aplikacije.

### Šta je uvedeno u aplikaciju, a šta nije

| Deo | Uvedeno | Zašto |
|---|---|---|
| Tržišta golova iz cena 1X2 i O/U 2,5 (`market_goals.py`) | da, za prikaz i proveru kombinacija | H5; koristi se samo kad postoje obe cene, i kaže se da potiče od tržišta, a ne od modela |
| Očekivana zatvarajuća cena (`closing_model.py`, closing-1) | da, za prikaz i treću **papirnu** strategiju | log loss 0,99750 → 0,99727 na 41.972 meča; objašnjava oko 0,5% kretanja. Premalo za preporuku |
| Dinamički Dixon-Coles, napredni Elo, ansambl | ne | bolji od starog modela, ali lošiji od tržišta. Ostaju CANDIDATE |
| Kontekst (postave, izostanci, vrednost ekipe, umor) | ne | H6 i H7 nisu potvrđeni, ni osobine C i D u 0.5.2 |
| Vremenska prognoza | ne | direktiva traži statistički dokaz; nije ispitano u 0.5.0, pa dokaza nema i ne uvodi se |

### Papirna pravila na istorijskim cenama (nije novac, nisu AdmiralBet cene)

| Pravilo | Opklada | Prinos [95% interval] | CLV |
|---|---|---|---|
| cena iznad konsenzusa | 1.290 | +5,8% [−3,8%; +15,8%] | +3,9% |
| cena iznad očekivane zatvarajuće | 1.678 | +5,5% [−1,8%; +13,3%] | +3,7% |

Pravila su izabrana posle studije, pa su ovi brojevi opis, a ne poseban dokaz. Oba intervala sadrže nulu, pa zarada **nije
dokazana**. Dokaz može da dođe samo iz novih mečeva. Pozitivan CLV je razlog da se pravila mere na papiru, ne da se igra.

### H10: cena jedne kladionice iznad ostatka tržišta (0.5.1)

Pravilo je zapisano pre pokretanja (`FOOTBALL_QUANT_AUDIT.md`, sekcija 9). Svaka obična kladionica posmatra se kao da je jedina, sa jednakim ulogom.

| Varijanta (EV od 2% do 15%) | Otkrivanje 2012/13–2018/19 | Potvrda 2019/20–2026/27 | Dokazano |
|---|---|---|---|
| A: prosek ostalih kladionica | 9.676 opklada, +0,5% [−2,7; +4,0], CLV +1,5% | 2.715 opklada, −1,1% [−7,4; +5,3], CLV +2,5% | ne |
| B: Pinnacle | 13.587 opklada, +2,7% [−0,6; +6,1], CLV +2,6% | 5.711 opklada, −0,9% [−5,3; +3,8], CLV +1,6% | ne |
| C: oba, niža verovatnoća | 4.431 opklada, **+8,4%** [+3,4; +14,4], CLV +4,7% | 1.588 opklada, **−2,9%** [−10,8; +6,1], CLV +4,1% | ne |

**Nije dokazano da ovo donosi novac.** Rezultat iz ranijih sezona nije se ponovio. Kvote preko 7 su gubile u obe faze, pa papirna pravila od 0.5.1 ne
uzimaju kvote preko 5,00. Ta granica je izabrana posle rezultata i zato je mera opreza, a ne dokaz.

Uzroci su izmereni u `H10_FORENSIC_ANALYSIS.md` (0.5.2): cene su velikim delom bile neusklađene ili zakasnele, oko polovine CLV-a u
potvrdi dolazi iz cena iznad najviše cene na tržištu u istom fajlu, a rezultat otkrivanja je bio precenjen. Pravilo nije menjano i ostaje
NOT VALIDATED.

### Registar i provere

* Stanja: ACTIVE, CANDIDATE, RETIRED, i odvojeno NOT MARKET-VALIDATED / MARKET-VALIDATED. Od 0.5.2 MARKET-VALIDATED daje samo
  prolaz na zaključanom budućem testu (vidi ispod). Dobar rezultat na starim mečevima nije dovoljan. Od 63 modela: 0.
* Provere protiv varanja sebe: samo ranije sezone, forma i rejting bez istog dana, provera duplih kolona, isti mečevi za
  model i poređenje, zatvarajuća cena samo kao merilo, jedna definicija tržišta. Testovi: `test_football_quant_study.py`.
* Pri pisanju testova nađeno je da je forma tima mogla da vidi raniji meč **istog dana**. Ispravljeno. U podacima nema nijednog
  tima sa dva meča u danu, pa su stare i nove vrednosti iste na svih 111.169 mečeva i rezultati se nisu promenili.
* Prva verzija studije je imala grešku (preklopljena imena kolona izbacila su 57% mečeva). Ti brojevi su odbačeni, a studija
  je ponovljena u celini.

## Zaključan budući test (od 0.5.2)

Ceo opis je u `FUTURE_HOLDOUT_PROTOCOL.md`. Ukratko:

* Protokol `holdout-1` je zaključan 23.12.2026. Ocenjuju se samo mečevi od 24.12.2026. iz 22 lige.
* Porede se cena tržišta, statički Dixon-Coles, Elo, postojeći ansambl, cena ispravljena modelom i cena ispravljena
  razlikama među kladionicama. Merilo je uvek cena tržišta, nikad drugi model.
* Kontrolne tačke su u julu 2027, 2028. i 2029. Svaka se ocenjuje jednom. **Rezultata još nema.**
* Kapija za predloge ima novi status `backtest_only`: tržište je imalo značajan rezultat na starim mečevima, ali nema
  prolaz na budućem testu. Takav model ne može da stvori predlog. Model koji aplikacija sama obučava ostaje u tom stanju.
* Kod: `backend/app/research/holdout/`. API: `GET /api/holdout`. Posao u automatizaciji: `holdout`, jednom nedeljno.

## Aktivni fudbalski model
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

## Value logika (od faze 1, 20.12.2026)
```
implied   = 1 / kvota
fer       = de-vig KOMPLETNE ponude (power podrazumevano, potvrđeno studijom iz faze 3 na 42.066 mečeva; Shin i
            multiplikativna se biraju u podešavanjima, ali su na istorijskim ishodima lošije; metoda se čuva uz
            svaku paper opkladu). Nepotpuna ponuda → nema fer cene → selekcija se ne procenjuje
            (nema pretpostavljene marže). Dupla šansa se izvodi iz kompletne 1X2 ponude istog događaja.
w         = težina modela iz walk-forward backtesta × confidence/100
w_lo      = donja granica 95% CI težine (nedeljni blok-bootstrap) × confidence/100
w_hi      = gornja granica 95% CI težine × confidence/100 (kad nije validirano: tačkasta težina; uz w = 0 to je 0)
adjusted  = w·model + (1−w)·fer
interval  = [min, max] od w'·model + (1−w')·f za w' ∈ [w_lo, w_hi] i f ∈ [najniža, najviša] fer verovatnoća
            tri produkcione de-vig metode (power, Shin, multiplikativni)          (od faze 4)
konzerv.  = donji kraj intervala (obično w_lo·model + (1−w_lo)·najniža fer)
EV        = adjusted × kvota − 1          (primer iz specifikacije: 0.58 × 2.00 − 1 = +16%)
EV_konz.  = konzerv. × kvota − 1;  EV interval = interval × kvota − 1
```
Interval pokriva dve nesigurnosti: koliko verujemo modelu (CI težine iz walk-forward backtesta) i kako je uklonjena
marža (izbor de-viga). Na 12.881 stvarnom meču (Bet365 1X2) raspon fer verovatnoće između tri metode ima medijanu
0,58 p.p., ali 3,18 p.p. kod favorita sa implied ≥ 0,8, pa sam izbor metode može da obriše edge od 3 p.p.
Kapija validacije je **uvek uključena** (prekidač `filter.require_backtest` je uklonjen, stara sačuvana vrednost se
ignoriše). Selekcija se kvalifikuje samo ako važi **sve**:
* tržište ima dokaz sa statusom `validated`: n ≥ 500, `significant = True`, donja granica CI > 0, w ≥ 0.05 **i prolaz na
  zaključanom budućem testu** za tu verziju modela (bez njega je status `backtest_only`);
  dokaz bez intervala (`no_interval`), sa w = 0 (`not_significant`) ili bez dokaza (`no_evidence`) ne kvalifikuje;
* EV i **EV na donjoj granici težine** su pozitivni i iznad praga; edge ≥ min;
* data quality i confidence iznad praga, kvota u opsegu, sirovi model EV > 0, razlika model−tržište ≤ 12 p.p.;
* kvota se nije značajno skratila od prvog viđenja, događaj ne počinje za < 10 min, sistem nije zaustavljen.

### Sedam kapija i ocena dokaza (faza 4, 20.12.2026)
Svaka procenjena selekcija prolazi ili pada na sedam imenovanih kapija (status pass / fail / not evaluated, uz
obrazloženje):

| Kapija | Šta proverava |
|---|---|
| Data quality | data quality i confidence iznad praga; povrede iz izveštaja (Final Decision) |
| Model validation | sport je backtestovan; težina tržišta je validirana van uzorka i w ≥ 0,05 |
| Probability uncertainty | EV na donjem kraju intervala > 0 (vrednost preživljava nesigurnost) |
| Market comparison | razlika model − fer ≤ 12 p.p.; kvota se nije skratila; konsenzus drugih kladionica (Final Decision) |
| EV threshold | sirovi EV > 0, EV ≥ min EV, edge ≥ min edge |
| Freshness | počinje za ≥ 10 min; starost AdmiralBet cene i dataseta (Final Decision) |
| Risk | sistem nije zaustavljen; kvota u dozvoljenom opsegu |

Selekcija je kvalifikovana tačno onda kada nijedna kapija ne padne. Kasnije provere mogu samo da obore kapiju.

**Ocena dokaza** zamenjuje „confidence“ kao oznaku preporuke i nikad se ne izvodi iz visine verovatnoće:

| Ocena | Uslov |
|---|---|
| NOT VALIDATED | težina modela za to tržište nije validirana van uzorka |
| NOT QUALIFIED | validirano, ali je bar jedna kapija pala |
| LOW | sve kapije prošle |
| MEDIUM | + konzervativni EV ≥ min EV, data quality ≥ 75, starost AdmiralBet cene proverena |
| HIGH | + konsenzus drugih kladionica proveren i slaže se, paper strategija validirana |

Uz ocenu se čuva šta nedostaje za višu. Danas je dostižna samo NOT VALIDATED (nijedno tržište nije validirano).

**Rangiranje** (od faze 4): rang = očekivani log-rast pri punom Kelly-ju na konzervativnoj verovatnoći, u bp po
opkladi; zatim konzervativni EV, pa tačkasti EV. Selekcija čija vrednost nestaje na donjem kraju intervala ima rang 0.
Konzervativna verovatnoća i konzervativni EV se čuvaju u `predictions` i `prediction_history` (migracija v8).

Podešavanja imaju tvrde granice (npr. Kelly ≤ 0.5, max ulog ≤ 10% bankrolla, min EV i min edge ≥ 1%, min data quality i
confidence ≥ 40, min kvota < max kvota). Nevažeća vrednost se odbija sa HTTP 400, a svaka izmena ide u `audit_log`.

## Closing line i CLV (od faze 1)
* Closing cena = poslednji snimak kvote **pre početka** meča. Važi samo ako je cena viđena najviše
  `settlement.max_closing_gap_minutes` (90) minuta pre početka; viđenje se meri preko `last_seen_at`, pa
  nepromenjena kvota koja se i dalje nudi ostaje sveža.
* CLV = kvota × fer closing verovatnoća − 1 (fer = de-vig kompletne closing ponude). Bez važeće closing cene CLV ostaje
  prazan, a ne računa se iz zastarele cene.
* Tenis backtest ne prikazuje CLV. Poređenje sa Pinnacle cenom iz istog izvora (tennis-data.co.uk je ne dokumentuje
  kao closing) zove se `edge_vs_pinnacle` = kvota × de-vig Pinnacle verovatnoća − 1, sa definicijom u
  `betting.benchmark_definition` (faza 7, nalaz M10). Tenis izveštaji sačuvani pre 0.3.0 imaju istu vrednost pod
  `clv_mean`; UI je prikazuje pod nazivom „Edge vs Pinnacle“.

## Paper ledger i validacija strategije (od faze 1)
* Najviše jedna paper opklada po događaju (najbolja po rangu); SQLite okidač odbija drugu.
* Upis je dozvoljen samo ≥ 10 min pre početka (provera u kodu i okidač u bazi).
* Originalni zapis je zamrznut (hash lanac v2 sa konzervativnom verovatnoćom, de-vig metodom i fer kvotom); okidač
  odbija izmenu. Rešenje opklade ide u zasebnu tabelu `paper_settlements` sa sopstvenim hash lancem, jednom po opkladi.
* Status strategije je **NOT VALIDATED** dok ne važi sve: ≥ 500 rešenih opklada, CLV pokriven na ≥ 80% opklada i
  prosečan CLV > 0 i donja granica njegovog intervala > 0, yield > 0 i donja granica njegovog intervala > 0, nijedna liga nema > 50% opklada i
  yield ostaje pozitivan bez najbolje lige, obe hronološke polovine imaju pozitivan yield, strategija je bolja od
  tržišnog benchmarka. Tek tada status postaje „PASSED MINIMUM CRITERIA“, što i dalje nije garancija.
* Od 0.5.2 se to proverava samo na 500, 1.000, 2.000 i 4.000 rešenih opklada, uvek na prvih toliko opklada, sa intervalom od 99,6%
  (nedeljni blok-bootstrap ili t-interval po nedeljama, širi od ta dva). Ranije se proveravalo posle svake opklade sa 95%, pa je pravilo
  bez vrednosti u simulaciji nekad „prošlo“ u 12,6% slučajeva; sada u 0,5%.
* Dok strategija nije validirana, svaki predlog uloga nosi oznaku **EXPERIMENTAL**.

## Model registry (od faze 1)
* Prvi model sporta postaje aktivna istraživačka osnova.
* Novi model postaje aktivan samo ako je **značajno bolji** od aktivnog: upareni nedeljni blok-bootstrap razlike
  log loss-a po meču na zajedničkim mečevima (≥ 1.000), gornja granica 95% CI < 0.
* Uz model se čuva oznaka `MARKET-VALIDATED` / `NOT MARKET-VALIDATED`. Od 0.5.2 je daje samo zaključan budući test. Stari zapis
  bez njega se prikazuje kao NOT MARKET-VALIDATED.
* Ručna aktivacija traži obrazloženje (≥ 10 znakova) i upisuje se u `audit_log`.
* Od 22.12.2026. **svaka** registracija ostavlja zapis u `audit_log` (`model.activate` ili `model.candidate`): kriterijumi,
  poređenje, broj mečeva, ko je pokrenuo i SHA-256 fajla modela.
* Model koji napravi Research Lab ne može sam da postane aktivan, ni kad prođe kriterijume. Ostaje kandidat, a vlasnik
  dobija obaveštenje i sam odlučuje.

## Research Lab (od 22.12.2026)

Kod: `backend/app/research/lab.py`, `backend/app/research/drift.py`, `backend/app/research/residual_lab.py`. Stranica:
Model Research, kartica Experiments.

| Eksperiment | Pitanje | Kada se pokreće sam |
|---|---|---|
| `drift` | Da li je aktivni model na novim mečevima lošiji nego u svom testu? | najviše jednom u 7 dana, uz ≥ 200 mečeva posle poslednjeg koji je model video i nove rezultate |
| `market_residual` | Da li išta poboljšava tržišnu cenu? Da li je cena jedne kladionice previsoka? | najviše jednom u 7 dana, uz ≥ 100 novih mečeva |
| `candidate` | Da li je ponovo treniran model bolji od aktivnog? | najviše jednom u 30 dana, uz ≥ 300 novih mečeva |

* **Pravilo za slabljenje modela je zapisano unapred.** Meri se razlika log loss-a modela i tržišta na istim mečevima.
  DEGRADED samo ako je ceo 95% interval promene iznad nule. Ispod 200 novih mečeva odgovor je INSUFFICIENT DATA. Model
  koji je DEGRADED blokira kapiju „Model validation“ za sve fudbalske selekcije dok novi rezultat ne bude bolji ili dok
  se ne aktivira druga verzija.
* **Izbor hiperparametara ne vidi test sezonu.** L2 i broj stabala se biraju na poslednjoj trening sezoni. Holm korekcija
  važi za sve modele i sve lige.
* **Ponovljivost:** uz svaki rezultat se čuvaju hash podataka, verzija feature-a i modela, periodi treninga, validacije i
  testa, parametri, metrike i intervali, commit, hash izvornog koda, trajanje i ko je pokrenuo. Tabela
  `research_studies` dozvoljava samo dodavanje, a uz svaki red stoji SHA-256 rezultata.
* **Loši rezultati se ne sakrivaju.** Svako pokretanje ostaje u istoriji.
* Poslovi koriste najviše dve niti procesora za račun sa matricama i ne šalju spoljne zahteve.

### Provera slabljenja na stvarnim podacima (22.12.2026)

Model je treniran na sezonama 21/22–25/26 (8 liga), pa proveren na 1.206 mečeva sezone 26/27 koje nije video:

| | Log loss modela | Log loss tržišta (Bet365) | Razlika |
|---|---|---|---|
| Test (8.712 mečeva, 23/24–25/26) | | | +0,0190 |
| Novi mečevi (7.8–14.12.2026) | 0,9990 | 0,9858 | +0,0132 |

Promena −0,0059, 95% CI [−0,0144; +0,0028]: **pogoršanje nije dokazano**. Model je i dalje **lošiji od tržišta**. Broj
golova po meču (3,05 prema 2,80) i marža kladionice (6,1% prema 5,8%) su se značajno promenili. Aktivni model
`football-dc-lr-202612201437` je napravljen pre nego što su se čuvali rezultati po meču, pa se za njega provera ne može
uraditi: zato Lab prvo predlaže treniranje kandidata.

## Tiketi
Od 0.5.0 postoje tri režima: *Conservative*, *Balanced* i *Research*. Ranije *Higher risk* je uklonjen po direktivi 0.5.0:
rizičnije kombinacije nisu dokazano bolje, pa su sada u režimu *Research*, bez predloga uloga i odvojene od kvalifikovanih
(stari tiketi ostaju u bazi pod starim imenom). *Research* uzima selekcije koje su pale samo na proverama dokaza; *Best singles*
i *Best value* su pregledi istih kvalifikovanih selekcija.

**Ocena dokaza tiketa** (`ticket_builder/quality.py`) ima od 0 do 100 poena i nije verovatnoća dobitka. Od 0.5.2 delovi su:

| Deo | Težina | Kad ima 0 poena |
|---|---|---|
| Model validation | 20% | model nije prošao zaključani test za to tržište, niti ima bolji istorijski rezultat od tržišta |
| Strategy validation | 20% | papirna provera nije položena |
| Conservative EV | 20% | konzervativni EV je nula ili negativan (100 poena od +10%) |
| Data reliability | 12% | cena je stara, simulirana ili nepoznatog porekla; ručno uneta cena vredi najviše 75 |
| Market disagreement | 12% | nema svežih kvota drugih kladionica, one ne vide vrednost, ili je procena 10 poena od njih |
| Correlation risk | 8% | zavisnost nije izmerena ili jako obara verovatnoću |
| Sample size | 8% | nema testa van uzorka (100 poena od 5.000 mečeva) |

Prvo se prikazuje rečenica, na primer `EVIDENCE INCOMPLETE: nothing supports strategy validation`, pa tek onda broj. Ono što nije
mereno nikad ne dobija srednju ocenu. Težine su izabrane, nisu naučene iz podataka.

**Više selekcija istog meča** builder nikad ne spaja. *Check your own* računa njihovu zajedničku verovatnoću iz raspodele golova
koju daje tržište, a bez dovoljno cena odbija da računa. Primer iz testa: *preko 2,5* i *oba daju gol* idu zajedno, pa bi
množenje verovatnoća dalo pogrešan broj.

Conservative i Balanced imaju pragove za verovatnoću noge, ukupnu verovatnoću, maksimalnu
kvotu i **pesimistični EV**. Od faze 1 pesimistična verovatnoća noge je konzervativna verovatnoća iz value engine-a
(donja granica težine modela), a ne heuristička nesigurnost; oba traže pesimistični EV > 0. Tiket sa k nogu se prihvata samo ako ima veći
očekivani log-rast od svakog svog (k−1) podskupa — noge se ne dodaju da bi se veštački podigla kvota. Jedna noga po
događaju. Zavisnost različitih događaja (od faze 3) — vidi „Zavisnost nogu u tiketu“ ispod.

Od 20.12.2026:
* **Ulog = frakcioni Kelly na konzervativnoj verovatnoći** (ne na tačkastoj). Nesiguran edge → manji ili nulti ulog.
  Dok paper validacija nije prošla, ulog je označen kao EXPERIMENTAL.
* Rangiranje po očekivanom log-rastu pri tom robusnom ulogu.
* **Limit izloženosti po događaju preko svih profila:** događaj je u najviše `tickets.max_tickets_per_event` (2) tiketa,
  a zbir predloženih uloga na tiketima sa tim događajem ≤ `risk.max_stake_pct`.
* **Od faze 4:** limiti izloženosti važe i po ligi i po danu meča (vidi ispod), rangiranje i dodavanje nogu koriste
  konzervativnu zajedničku verovatnoću, a svaki tiket nosi objašnjenje.
* ~~Pretpostavka nezavisnosti je proverena (−0.006 i −0.002 na 18.980 parova)~~ — ta brojka iz istraživanja nije
  imala skriptu u repozitorijumu; zamenjena je studijom iz faze 3 (ispod).

### Zavisnost nogu u tiketu (faza 3, 20.12.2026; dopunjeno u 0.5.2)
Studija `backend/app/research/correlation_study.py` meri korelaciju standardizovanih reziduala
z = (y − p)/√(p(1 − p)) između **različitih** mečeva; p je de-vig closing cena (Pinnacle, inače Bet365,
power). Statistika za par tipova selekcija (a, b) je prosek z_a(i)·z_b(j) preko svih parova mečeva i ≠ j u odnosu
(ista liga / različite lige, isti dan / 1 do 7 dana razmaka), 95% CI blok-bootstrapom (2.000 ponavljanja; blok je nedelja za isti
dan, a četiri nedelje za različite dane). Tipovi: H, D, A (1X2), O25 i njihove tačne suprotnosti U25, X2, 12 i 1X.

Rezultat (42.037 mečeva, 2021–2026, 22 lige):

| Odnos | Parova | Najveća korelacija | Svi 95% intervali su između |
|---|---|---|---|
| ista liga, isti dan | 100.332 | −0,0044 | −0,0104 i +0,0104 |
| različite lige, isti dan | 1.308.419 | +0,0015 | −0,0034 i +0,0034 |
| ista liga, 1–7 dana | 341.577 | +0,0015 | −0,0049 i +0,0049 |
| različite lige, 1–7 dana | 7.468.298 | −0,0006 | −0,0012 i +0,0012 |
| isti tim, 1–7 dana (samo informacija) | 66.804 | −0,0076 | −0,0158 i +0,0158 |

Jedan par (nerešeno i preko 2,5 u različitim ligama) ima interval iznad nule: +0,0006 [+0,00005; +0,0012]. Među četrdeset
izmerenih parova to se očekuje i slučajno, a uticaj na tiket je zanemarljiv.

Pravila u `ticket_builder/builder.py`, ista za sva tri režima:
1. dve noge istog događaja → nikad;
2. dve noge sa istim timom (posle normalizacije imena) → nikad;
3. sve ostalo → samo ako postoji sačuvana studija sa dovoljno parova (≥ 1.000) za taj odnos i taj par selekcija;
4. **bez merenja nema kombinacije.** To važi za BTTS, druge O/U linije, razmak veći od 7 dana, bazu u kojoj studija još nije
   pokrenuta i studiju iz starije verzije. Izveštaj tada prikazuje granice koje važe za bilo kakvu zavisnost: od
   max(0, Σp − (k − 1)) do najmanje verovatnoće noge.

Do 0.5.1 su različiti dani i neizmereni parovi iz različitih liga smatrani nezavisnim (nalaz V5). Studija se sama pokreće kad u
bazi nema ovog oblika merenja (Model Research → Experiments, „Dependence between matches“).

Izmerena vrednost ulazi kao **donja granica CI, najviše 0**, pretvorena u Gaussian-copula korelaciju pri
verovatnoćama nogu (rešava P(obe) = p_a·p_b + phi·√(p_a(1−p_a)p_b(1−p_b))). Zajednička verovatnoća i konzervativna
zajednička verovatnoća se računaju tačno (Genz, scipy), ne Monte Carlom. Zavisnost zato može samo da smanji
procenu tiketa. Studija se čuva u tabeli `research_studies` (samo dopisivanje, SHA-256); studija čiji heš ne
odgovara se ne koristi.

### Rangiranje, izloženost i objašnjenja tiketa (faza 4, 20.12.2026)
* **Rang tiketa** = očekivani log-rast na konzervativnoj zajedničkoj verovatnoći, pri konzervativnom Kelly ulogu.
  Tiket sa k nogu mora na tom merilu da bude bolji od svakog (k−1) podskupa. Tiket sa pet nogu zato nije automatski
  bolji od singla. U proveri prikaza na simuliranim podacima (QA, faza 4) dva tročlana tiketa su odbijena: 18,7 bp
  prema 22,2 bp najboljeg dubla u njima.
* **Osnova zavisnosti** za svaki par nogu: `rule` (isti događaj ili isti tim: nikad), `measured` (izmereno: dozvoljeno) ili
  `unmeasured` (nije izmereno: odbijeno). Osnove `assumed` i `supported_indirectly` ne postoje od 0.5.2.
* **Dva nezavisna računa:** zajednička verovatnoća se računa numeričkom integracijom, a zatim proverava simulacijom od 100.000
  pokušaja. Ako se razlikuju više od četiri standardne greške, to piše na tiketu. Prikazuju se i dva raspona: kad su noge na krajevima
  svojih intervala i kad je korelacija na krajevima svog intervala.
* **Niz od 100 opklada** se prikazuje dvaput: kao nezavisne opklade i u strožem slučaju kad se 10 opklada iste nedelje dobija i gubi
  zajedno (korelacija 0,1; izabrana za proveru, nije izmerena).
* **Limiti izloženosti** (zbir predloženih uloga novih tiketa i otvorenih tiketa iz ranijih run-ova, % bankrolla):

  | Podešavanje | Podrazumevano | Granice | Na šta se odnosi |
  |---|---|---|---|
  | `risk.max_stake_pct` | 2 | 0–10 | jedan događaj |
  | `risk.max_league_exposure_pct` | 4 | 0–20 | jedna liga |
  | `risk.max_daily_exposure_pct` | 6 | 0–30 | jedan dan meča (dan prve noge) |
  | `risk.max_open_exposure_pct` | 10 | 0–50 | svi otvoreni tiketi, preko svih dana (od 22.12.2026) |
  | `tickets.max_tickets_per_event` | 2 | 1–5 | broj tiketa sa istim događajem |
  | `tickets.max_legs_per_league` | 2 | 1–6 | noge iste lige u jednom tiketu |

  Limit postavljen ispod užeg se podiže na uži (liga ≥ događaj, dan ≥ liga, ukupno ≥ dan). Otvoren tiket je predložen ili prihvaćen tiket
  bez rezultata, do 4 sata posle poslednjeg početka; zamenjeni i odbijeni se ne računaju. Ulog tiketa se smanjuje na najmanji
  preostali prostor preko svih njegovih događaja, liga i dana; kad prostora nema, ulog je 0 i to piše na tiketu.
* **Osnova uloga** na tiketu: frakcioni Kelly na konzervativnoj verovatnoći, uz razlog kad je ulog 0 (pretpostavljena
  zavisnost, nema konzervativne vrednosti, limit izloženosti, zaustavljen sistem). Dok paper strategija nije
  validirana, ulog je EXPERIMENTAL.
* **Objašnjenje** („Why this ticket“): verovatnoća i konzervativna verovatnoća, EV i konzervativni EV, mesto u rangu
  među kombinacijama koje su prošle limite profila, poređenje sa najboljim manjim tiketom; zatim izloženost posle
  tiketa i rizici.
* **Izveštaj odbijanja** (čuva se u koraku Ticket Optimization i vraća u `/api/tickets` kao `report`): po profilu
  broj prihvatljivih nogu, razmatranih kombinacija, kombinacija koje su prošle limite i napravljenih tiketa; broj
  odbijenih po razlogu (zavisnost, koncentracija lige, verovatnoća ili kvota van profila, EV ili konzervativni EV
  ≤ 0, nije bolji od manjeg, događaj već iskorišćen, limit tiketa po događaju, profil pun) sa najviše 3 primera;
  spisak parova koji se nikad ne kombinuju.

## Tenis: šta poboljšava prognozu (22.12.2026)

Podaci: 57.564 stvarna ATP/WTA meča iz Sackmann arhive (bez kvota), test 2019–2026, 28.733 meča. Godina Y se predviđa
modelom naučenim na ranijim godinama. Kod: `backend/app/research/tennis_features.py`, u aplikaciji *Research Lab*.

Svaka varijanta usput popravlja i preterano samopouzdanje Elo-a. Zato se grupa ulaza poredi sa **popravljenim** Elo-om, a
ne sa sirovim; u prvoj verziji studije poređenje je bilo sa sirovim i sve grupe su lažno izgledale korisno. U prvoj
verziji je i boosting kretao od sirovog Elo-a (ECE 0,027); to je ispravljeno pre objave, a oba rezultata su viđena na
istom test periodu.

| Varijanta | Log loss | Δ prema popravljenom Elo-u | 95% CI | Posle Holm korekcije |
|---|---|---|---|---|
| Elo + sve | 0,6116 | −0,0104 | [−0,0119, −0,0089] | bolje |
| Elo + sve (XGBoost) | 0,6123 | −0,0097 | [−0,0111, −0,0084] | bolje |
| Elo + servis i riter | 0,6151 | −0,0069 | [−0,0080, −0,0057] | bolje |
| Elo + rang | 0,6194 | −0,0026 | [−0,0034, −0,0018] | bolje |
| Elo + umor i odmor | 0,6196 | −0,0023 | [−0,0031, −0,0016] | bolje |
| Elo + snaga protivnika i iskustvo na podlozi | 0,6202 | −0,0017 | [−0,0024, −0,0010] | bolje |
| Elo + forma | 0,6216 | −0,0004 | [−0,0006, −0,0001] | bolje, zanemarljivo |
| Elo + brejk lopte | 0,6217 | −0,0003 | [−0,0006, +0,0000] | nije dokazano |
| Elo + predaja u prošlom meču | 0,6218 | −0,0001 | [−0,0003, +0,0001] | nije dokazano |
| Elo + format | 0,6219 | −0,0001 | [−0,0003, +0,0002] | nije dokazano |
| Popravljen Elo (merilo) | 0,6220 | −0,0047 prema sirovom | [−0,0061, −0,0034] | bolje od sirovog |
| Sirov Elo | 0,6267 | | | |
| Samo rang | 0,6381 | +0,0162 | [+0,0132, +0,0189] | lošije |

**Šta ovo ne znači:** bolja prognoza od Elo-a nije prednost nad kladionicom. Kladionice servis statistiku imaju odavno.
Dok ne postoje istorijske kvote za iste mečeve, tenis ne daje preporuke, a aktivni teniski model nije menjan.

## De-vig studija (faza 3, 20.12.2026)
`backend/app/research/devig_study.py` poredi multiplikativni, aditivni, power i Shin de-vig na istorijskim
ishodima: isti mečevi za sve metode, razlika log loss-a po meču prema power, 95% CI nedeljnim blok-bootstrapom.
Vektorizovana implementacija daje iste brojeve kao produkcija (razlika < 1e-12, test), uključujući rezervne metode.

Pravilo odluke, upisano u kod pre pokretanja: podrazumevana metoda se menja samo ako nova metoda ima najmanji 1X2
log loss na Bet365 pre-match cenama, CI razlike prema power je ceo ispod 0, i nije značajno lošija na O/U 2,5.

| Cene (1X2) | n | power | Shin − power | multiplikativni − power | aditivni − power |
|---|---|---|---|---|---|
| Bet365 pre-match (odlučuje) | 41.973 | **0,99795** | +0,00014 [+0,00002; +0,00026] | +0,00084 [+0,00048; +0,00117] | +0,00001 [−0,00006; +0,00007] |
| Pinnacle closing | 34.065 | 0,99435 | +0,00004 [−0,00005; +0,00012] | +0,00036 [+0,00012; +0,00059] | −0,00003 [−0,00009; +0,00002] |

Odluka: **power ostaje**. Multiplikativni je značajno lošiji na svih pet izvora cena za 1X2 (precenjuje autsajdere,
potcenjuje favorite). Efekat na kapiju dokaza: težina Dixon-Coles modela prema Bet365 1X2 je 0 [0; 0] uz power, Shin i
multiplikativni — izbor de-viga ne menja zaključak da model ne dodaje informaciju tržištu.
Ograničenje: istorija postoji za Bet365/Pinnacle, ne za AdmiralBet.

## Metrike klađenja (od faze 3)
`betting_summary` (backtest, TRACKED): yield i CLV CI su nedeljni blok-bootstrap kada sve opklade imaju datum (inače
iid, i to piše u `yield_ci_method`); `yield_p_value` je jednostrana p-vrednost (H0: yield ≤ 0) iz istog bootstrapa;
`profit_factor` = bruto dobitak / bruto gubitak; `avg_edge` = prosečan procenjeni EV u trenutku odluke (procena,
ne rezultat). Error patterns: dvostrani z-test po segmentu i Benjamini-Hochberg preko svih testiranih segmenata
(prijava samo za q ≤ 0,05).

## Backtest (anti-leakage)
* DC se refituje svake nedelje samo na mečevima **pre** prozora; Elo/forma dan po dan.
* Stacker, kalibrator i težina blend-a za sezonu S uče se samo iz out-of-sample predikcija sezona < S
  (ugnježdeni walk-forward); prva test sezona je samo zagrevanje.
* Težina blend-a za sezonu S se računa iz verovatnoća **izabranog** modela (ranije je greškom korišćen Dixon-Coles,
  a klađeno na verovatnoće stackera).
* **Od faze 1:** izbor 1X2 modela i O/U kalibracije za sezonu S radi se samo na sezonama < S (nested selection).
  Izveštaj prikazuje i pošteni nested log loss i stari izbor preko svih sezona; artefakt koristi nested vrednost.
* **Od faze 1:** simulacija klađenja koristi istu politiku kao produkcija: težina po sezoni važi samo ako je njen
  bootstrap CI (200 nedeljnih blokova, iz ranijih sezona) iznad 0, a EV mora ostati pozitivan na donjoj granici
  težine; inače se u tom tržištu ne kladi.
* Klađenje po pre-match kvotama; closing kvote se koriste **samo** za CLV.
* Metrike: log loss, Brier, ECE + reliability tabele, ROI, yield sa bootstrap 95% CI, win rate, max drawdown, CLV.
* Ispod 500 opklada izveštaj piše „INSUFFICIENT SAMPLE … nije dokaz profitabilnosti“.

## Ponovljeni fudbalski backtest posle faze 1 (20.12.2026, stvarni podaci)

Isti podaci i lige kao backtest #3 (football-data.co.uk, E0, E1, SP1, D1, I1, F1, N1, P1; 15.952 meča; ocenjene
sezone 2023/24–2026/27, n = 9.918). Pokrenuto skriptom van aplikacije, model nije registrovan.

| 1X2 | Log loss | Brier |
|---|---|---|
| Dixon-Coles | 0,9936 | 0,5927 |
| LR stacker (izbor preko svih sezona, pristrasan) | 0,9887 | 0,5899 |
| **Nested izbor (pošten; dc, dc, lr, lr po sezonama)** | **0,9907** | **0,5910** |
| Bet365 pre-match | 0,9723 | 0,5789 |
| Closing line | 0,9686 | 0,5767 |

* O/U 2,5: nested 0,6774 (kalibracija nijednom nije izabrana), Bet365 0,6688.
* Težina prema tržištu: 1X2 i DC w = 0, CI [0; 0]; O/U 2,5 w = 0, CI [0; 0,15]; nijedna nije značajna. Po sezonama
  gornja granica CI je najviše 0,15 (1X2) i 0,25 (O/U), donja uvek 0.
* Simulacija klađenja: **0 opklada**. Ispravan izlaz je NO BET.
* Zaključak: ispravka selekcione pristrasnosti je pokazala da je stvarna razlika prema Bet365 veća nego što je ranije
  prijavljeno (0,0184 umesto 0,0164). Model nije poboljšan; poboljšano je merenje.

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
| Ranking logistički benchmark (bez intercepta, faza 7) | 0.6387 | 63.0% |
| Elo samo ukupni | 0.6298 | — |
| Surface Elo (stari K) | 0.6266 | 64.6% |
| **Surface Elo, K=200 (podešeno na 2013–2018)** | **0.6251** | — |

Surface Elo (stari K) prema rangiranju: Δ −0.0121, CI [−0.0158, −0.0082] (faza 7; ranije prijavljeno −0.0131 sa
benchmarkom čiji je intercept zavisio od nasumične orijentacije redova, vidi `tools/audit_phase7/README.md`).
Podešeni K prema starom: Δ −0.0015,
CI [−0.0021, −0.0010]. Finija pretraga (K=125, težina podloge 0.4) bila je malo bolja na periodu za podešavanje,
ali na 2019+ nije značajno bolja (CI [−0.0029, +0.0001]), pa je zadržan K=200. Poboljšanje je malo (~0.2%).
ECE 0.027 (produkcijski backtest 2012–2026, n = 57.564 meča, obe strane; ponovljeno i nezavisno izračunato u fazi 7;
ranije navedenih 0.016 nije ponovljivo sa trenutnim kodom i podacima). Kalibracija bi smanjila log loss sa 0.6170
na 0.6154, odnosno za 0.0016, što je ispod praga od 0.002, pa nije uključena (nested izbor ni za jednu godinu).

**Ograničenje:** arhiva **nema kvote**, pa ne postoji poređenje sa tržištem ni dokaz w > 0. Tenis zato ne daje
preporuke. Arhiva se završava u junu 2026. Licenca CC BY-NC-SA: samo nekomercijalno.

### Ispravljene statističke greške
1. Težina blend-a u backtest simulaciji računata je iz Dixon-Coles verovatnoća, a primenjivana na verovatnoće stackera.
2. 1X2 težina je računata „one-vs-rest“ binarno (pogrešna metrika, 0.569 umesto 0.972) — sada multinomijalno.
3. Težina w je bila tačkasta procena bez nesigurnosti — sada ima bootstrap CI, a koristi se samo ako CI isključuje 0.
4. Tenis je davao prognoze i za igrače sa 1–19 mečeva, iako je validiran samo na ≥ 20 — sada nema prognoze.
5. Produkcija je mogla da učita i istraživačke (niže) lige — sada samo lige na kojima je aktivni model validiran.

`paper_bets` (vidi README) je sada izvor istine za buduću ocenu na stvarnim AdmiralBet kvotama.
