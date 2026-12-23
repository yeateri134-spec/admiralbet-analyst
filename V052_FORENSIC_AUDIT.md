# V052 — Forenzički audit (AdmiralBet Analyst 0.5.1 → 0.5.2)

Datum: 23.12.2026. Polazna verzija: 0.5.1, commit `3b2c953`. Pregledan je izvorni kod, a dokumentacija je upoređena sa njim.
Produkcioni kod u ovoj fazi **nije menjan**.

**Kako čitati.** Uz svaki nalaz piše kako je potvrđen:
* **ponovljeno** — greška je izazvana malom skriptom na SIMULIRANIM podacima u posebnoj bazi;
* **izmereno** — izračunato na stvarnim istorijskim podacima (111.169 mečeva);
* **iz koda** — vidi se čitanjem, nije posebno pokretano.

Kratka polja za svaki nalaz: *Gde*, *Sada*, *Zašto je problem*, *Uticaj na rezultate*, *Predlog*, *Test koji to dokazuje*.

## 1. Zatečeno stanje (ne menja se i ne ulepšava)

| Činjenica | Vrednost |
|---|---|
| Stvarni mečevi u istraživanju | 111.169, 22 lige, 2012/13–16.12.2026. |
| Ispitani modeli | 63, nijedan dokazano bolji od tržišta |
| 1X2 log loss | Dixon-Coles 1,0213; ansambl 1,0094; tržište 0,9975; zatvarajuća cena 0,9940 |
| H10 | plus u otkrivanju, minus u potvrdi: **nije potvrđena** |
| Pozitivan CLV | postoji, ali sam nije dokaz zarade |
| Stvarne AdmiralBet kvote u bazi | 0; nisu automatski povezane |
| OddsPapi, API-Football, The Odds API | testirani samo SIMULIRANIM odgovorima |
| Rešene papirne opklade na stvarnim AdmiralBet cenama | 0 od potrebnih 500 |
| Očekivani ishod analize | NO BET |

Nijedan nalaz ispod ne menja zaključak da **prednost nad tržištem nije dokazana**. Nalazi V1–V6 su greške koje bi, kad stvarne kvote stignu,
mogle da naprave *lažnu* prednost. Zato se rešavaju prve.

## 2. Kritični nalazi

### V1. Starost cene se meri za ceo meč, ne za tržište
* **Gde:** `backend/app/agents/pipeline.py`, `data_quality`; posledica u `contradiction_items` i `_final_checks`.
* **Sada:** uzima najnoviji `last_seen_at` među svim tržištima meča, uključujući povučene kvote.
* **Zašto je problem:** jedna osvežena kvota (npr. O/U) čini da stara 1X2 cena izgleda sveže.
* **Uticaj:** predlog na ceni koja više ne postoji. *Ponovljeno:* 1X2 stara 60 h, O/U stara 1 h, granica 24 h → aplikacija vidi „1,0 h“, `stale_odds = false`.
* **Predlog:** starost po selekciji; tržište je staro koliko njegova najstarija selekcija; povučene kvote se ne računaju.
* **Test:** meč sa jednim svežim i jednim starim tržištem: staro tržište mora pasti na kapiji svežine.

### V2. Kvote iz različitih trenutaka se spajaju u jedno tržište
* **Gde:** `backend/app/data_collection/store.py`, `latest_odds`; `backend/app/value_detection/engine.py`, `evaluate_event`; isto u
  `backend/app/learning/consensus_strategy.py`, `evaluate`, i `backend/app/data_collection/archive.py`, `latest_market` i `consensus`.
* **Sada:** poslednja cena svake selekcije ulazi u uklanjanje marže bez provere da su viđene u isto vreme. Uvoz odbija siguran dobitak unutar
  jednog uvoza, ali niko ne proverava zbir preko više uvoza.
* **Zašto je problem:** marža se računa sa tržišta koje nikad nije postojalo.
* **Uticaj:** lažni EV. *Ponovljeno:* „1“ stara 40 h na 2,60, „X“ i „2“ sveže → zbir 0,9565, marža **−4,35%**, EV **+10,9%**, i **nijedna kapija nije pala**
  (uz simuliran dokaz modela).
* **Predlog:** cene jednog tržišta moraju biti viđene u razmaku do 30 minuta i zbir inverznih kvota mora biti najmanje 1; inače tržište nema fer cenu.
* **Test:** isti primer mora dati razlog odbijanja umesto EV-a; poravnato tržište i dalje radi.

### V3. Isti meč može da postoji dva puta
* **Gde:** `backend/app/data_collection/admiralbet/importer.py`, `_match_existing` i `commit`; `backend/app/learning/paper.py`, `insert_bet`;
  `backend/app/ticket_builder/builder.py`, `pair_dependence`.
* **Sada:** ako se imena razlikuju, pravi se novi meč. Papirna opklada je jedinstvena po broju meča, a zabrana „isti meč / isti tim“ poredi imena.
* **Zašto je problem:** jedan stvarni meč se broji kao dva.
* **Uticaj:** dupli uzorak u papirnoj evidenciji i **dve noge istog meča na jednom tiketu**. *Ponovljeno:* „Wolverhampton Wanderers“ i „Wolverhampton W.“ → 2 meča,
  0 upozorenja, 2 papirne opklade, a par je dozvoljen kao „measured“.
* **Predlog:** identitet meča preko povezanih imena iz skupa rezultata i datuma; drugi zapis se označava kao duplikat i ne učestvuje u analizi, tiketima ni
  papirnim opkladama. Zapis se ne briše.
* **Test:** dva zapisa istog meča daju najviše jednu papirnu opkladu, nijedan zajednički tiket i jedan meč u brojanju.

### V4. Oznaka MARKET-VALIDATED se dobija prelako
* **Gde:** `backend/app/learning/registry.py`, `market_validation`, `register`, `promote`; `backend/app/value_detection/engine.py`, `model_weight`;
  `backend/app/backtesting/metrics.py`, `blend_evidence`.
* **Sada:** dovoljno je da **jedno** tržište u walk-forward testu ima 95% interval težine iznad nule i 500 mečeva.
* **Zašto je problem:** ista istorija se koristi pri svakom treniranju; nema korekcije za više tržišta i više pokušaja; poredi se samo sa Bet365 cenom; nema
  nezavisnog budućeg skupa. Dokumentacija tvrdi strože (vidi D1).
* **Uticaj:** model koji je imao sreće otvorio bi kapiju za predloge. *Ponovljeno:* 1X2 i DC bez dokaza, O/U 2,5 sa 600 mečeva → status **MARKET-VALIDATED**.
* **Predlog:** oznaku i težinu daje samo položen zaključan budući test za tačno tu verziju modela i to tržište. Istorijski rezultat postaje „istorijski
  signal“, ne validacija.
* **Test:** model bez položenog budućeg testa ne može dobiti oznaku ni težinu, bez obzira na istorijske brojeve.

### V5. Nezavisnost nogu se pretpostavlja bez merenja
* **Gde:** `backend/app/ticket_builder/builder.py`, `pair_dependence`; `backend/app/research/correlation_study.py`.
* **Sada:** različiti dani i neizmereni parovi dobijaju korelaciju 0. Jedina posledica je da nema predloga uloga.
* **Zašto je problem:** direktiva izričito zabranjuje pretpostavku nezavisnosti kad nema podataka.
* **Uticaj:** previsoka verovatnoća tiketa. *Ponovljeno:* bez ijedne studije, par iz dve lige istog dana je `ok`, `phi = 0`, osnova „assumed“.
* **Predlog:** izmeriti i različite dane (ista liga i različite lige) na istoj istoriji; neizmeren par se u Conservative i Balanced odbija; u Research se
  prikazuje najgora granica i jasna oznaka.
* **Test:** bez studije nema kombinacije u Conservative i Balanced; sa merenjem se koristi donja granica intervala.

### V6. Zatvarajuća cena posle pravog početka meča
* **Gde:** `backend/app/learning/paper.py`, `settle_paper`; `backend/app/data_collection/admiralbet/importer.py`, `commit`.
* **Sada:** za zatvarajuću cenu se koristi vreme početka zapisano u opkladi, iako je početak u međuvremenu pomeren. Uz to, ručni uvoz sme da pomeri početak
  meča koji je dao zvaničan izvor.
* **Zašto je problem:** cena uživo može da postane „zatvarajuća“.
* **Uticaj:** izmišljen CLV. *Ponovljeno:* meč pomeren 4 h ranije, cena viđena 1,5 h posle početka → **CLV +72%**. *Ponovljeno:* uvoz pomera početak meča iz izvora
  `oddspapi` za 110 minuta.
* **Predlog:** koristi se raniji od dva poznata početka; ručni uvoz ne menja početak meča iz automatskog izvora, nego upozorava.
* **Test:** oba primera; CLV mora ostati prazan.

## 3. Ozbiljni nalazi

### V7. Referentne cene bez ijedne provere
* **Gde:** `backend/app/data_collection/archive.py`, `store_market`, `latest_market`, `consensus`.
* **Sada:** cene drugih kladionica se upisuju bez provere vremena početka i zbira. Provere (`_market_checks`) važe samo za AdmiralBet.
* **Zašto je problem:** pogrešna ili cena uživo ulazi u konsenzus.
* **Uticaj:** konsenzus određuje papirna pravila i „fer“ poređenje. *Ponovljeno:* meč počeo pre 1 h, kladionica sa zbirom 0,617 → upisano i **ušlo u konsenzus**.
* **Predlog:** cena posle početka se odbija; nemoguće tržište se čuva kao neispravno sa razlogom i ne koristi se.
* **Test:** oba slučaja ne ulaze u konsenzus, a trag o odbijanju ostaje.

### V8. The Odds API: stara cena označena kao nova
* **Gde:** `backend/app/agents/pipeline.py`, `reference_odds` i `_live_reference`; `backend/app/providers/the_odds_api.py`, `normalize_event`.
* **Sada:** odgovor iz keša (do 60 min star) dobija `age_hours = 0,0`. Vreme koje kladionica šalje uz cenu se odbacuje pri čitanju.
* **Zašto je problem:** pravilo o najviše 6 h razmaka i kapija svežine gledaju pogrešno vreme.
* **Uticaj:** stara referenca potvrđuje selekciju ili pravi papirnu opkladu. *Ponovljeno:* `last_update` od pre više dana nestaje iz zapisa.
* **Predlog:** vreme je stvarno vreme preuzimanja, a ako odgovor sadrži vreme cene, koristi se ono (starije od ta dva). Ako je polje neispravno, status je
  UNVERIFIED.
* **Test:** keširan i zastareo odgovor dobija pravu starost. (Simulirano: pravi ključ ne postoji.)

### V9. Cena nema status ni poreklo
* **Gde:** `backend/app/db.py`, tabele `odds_snapshots` i `market_odds`; `backend/app/core/migrations.py`.
* **Sada:** postoje izvor, vreme, povlačenje i oznaka ispravnosti. Nema statusa VERIFIED / UNVERIFIED / STALE / MISSING / SIMULATED / MANUAL, ni oznake simuliranih
  podataka, ni broja odgovora izvora.
* **Zašto je problem:** simulirana cena u bazi izgleda isto kao stvarna.
* **Uticaj:** simulirani podaci mogu da uđu u analizu i statistiku. *Iz koda.*
* **Predlog:** nove kolone (samo dodavanje, migracija v13) i modul ODDS_DATA_QUALITY koji računa status svake cene. SIMULATED nikad ne može da se kvalifikuje,
  uđe u papirnu evidenciju ili broj stvarnih kvota.
* **Test:** ceo put od unosa cene do modela i tiketa, za svih šest statusa.

### V10. Stara cena se broji kao AdmiralBet kvota
* **Gde:** `backend/app/api/dashboard.py`, `football_counts`; `backend/app/agents/pipeline.py`, `odds_ingestion`; `backend/app/pipeline/tasks.py`, `upcoming_priced_events`.
* **Sada:** broji se svaka cena koja nije povučena, bez obzira na starost.
* **Zašto je problem:** kontrolna tabla kaže da ima kvota kad ih zapravo nema.
* **Uticaj:** pogrešna slika o spremnosti sistema. *Ponovljeno:* cena stara 200 h → „1 meč sa AdmiralBet kvotom“ na oba mesta.
* **Predlog:** odvojeni brojevi: sveže, stare, ručne, simulirane; definicija uz svaki broj.
* **Test:** stara i simulirana cena ne povećavaju broj stvarnih kvota.

### V11. Potvrdni skup je potrošen
* **Gde:** `backend/app/research/quant/study.py`, `backend/app/research/quant/price_rule.py`, `backend/app/research/residual_lab.py`.
* **Sada:** sezone od 2019/20 (H10) i od 2021/22 (H1–H9 i ranije studije) su već gledane više puta.
* **Zašto je problem:** svako novo „potvrđivanje“ na njima je ponovni pokušaj na istom ispitu.
* **Uticaj:** lažno pozitivni rezultati, i kad je svaka pojedinačna analiza ispravna.
* **Predlog:** zaključan budući skup sa mečevima posle datuma zaključavanja; stara istorija od sada služi samo za razvoj.
* **Test:** ocena odbija mečeve pre datuma zaključavanja i odbija drugi pokušaj sa istom hipotezom.

### V12. Papirna validacija se proverava stalno
* **Gde:** `backend/app/learning/paper.py`, `validation_status` i `strategy_validated`.
* **Sada:** posle 500 opklada uslov se proverava pri svakom otvaranju. Prosečan CLV mora biti iznad nule, a njegov interval se samo prikazuje.
* **Zašto je problem:** pri stalnom gledanju i pravilo bez vrednosti nekad „prođe“.
* **Uticaj:** *Izmereno simulacijom (samo uslov prinosa, 1.500 ponavljanja):* pravilo sa nultom vrednošću prolazi u 2,7% slučajeva na 500 opklada, a u **14,2%** bar jednom između
  500 i 3.000.
* **Predlog:** provera samo na unapred određenim brojevima opklada, sa strožim nivoom, i interval CLV-a iznad nule. Nijedan postojeći uslov se ne ublažava.
* **Test:** između dve tačke provere status se ne menja; simulacija pokazuje da ukupna greška ostaje ispod 5%.

### V13. H10 koristi Pinnacle cene i posle upozorenja izvora
* **Gde:** `backend/app/research/quant/price_rule.py`, `references` i `collect` (konstanta `PIN_UNRELIABLE` u `backend/app/research/quant/study.py` se tu ne primenjuje).
* **Sada:** varijante B i C i CLV koriste Pinnacle i posle 23.7.2025, kad izvor kaže da su te cene zastarele. FOOTBALL_QUANT_AUDIT.md (F11) to zna, a H10 ne primenjuje.
* **Zašto je problem:** zastarela referenca pravi lažne prilike i pogrešan CLV.
* **Uticaj:** *Izmereno:* pogođeno je 482 od 5.711 opklada B i 50 od 1.588 opklada C u potvrdi. Bez njih je prinos B −0,5% umesto −0,9%, a C −1,6% umesto −2,9%.
  **Zaključak je isti: nije potvrđena.**
* **Predlog:** objavljeni rezultat H10 se ne menja; detalji idu u H10_FORENSIC_ANALYSIS.md, a zaključani budući test od početka isključuje Pinnacle.
* **Test:** budući skup nema Pinnacle ni u referenci ni u merilu.

### V14. Prepisan tip se pogrešno označava i broji dva puta
* **Gde:** `backend/app/intelligence/sources.py`, `_original` i `quality`.
* **Sada:** „original“ je tip koji je ranije **unet**, ne koji je ranije objavljen. Ponovljen tip istog izvora računa se kao novi rešen tip.
* **Zašto je problem:** izvor koji ponavlja iste tipove brže stiže do 200 tipova i sužava interval.
* **Uticaj:** nepouzdan izvor može da izgleda provereno. *Ponovljeno:* original objavljen 8 h ranije označen je kao kopija; jedan meč → 2 rešena tipa istog izvora.
* **Predlog:** poredi se vreme objave; isti izvor, meč i selekcija = jedan tip u statistici (prvi objavljen).
* **Test:** oba primera.

## 4. Srednji i manji nalazi

| # | Gde (fajl i funkcija) | Sada | Zašto je problem i uticaj | Predlog | Test | Potvrda |
|---|---|---|---|---|---|---|
| V15 | `backend/app/ticket_builder/quality.py`, `quality_score` i `analyse` | sedam delova, nijedan ne meri neslaganje sa tržištem; rizik korelacije je „low“ i kad ništa nije mereno | ocena tiketa krije najvažniji znak upozorenja | dodati neslaganje sa tržištem; „nije mereno“ nikad nije nizak rizik | delovi ocene i oznaka rizika | iz koda |
| V16 | `backend/app/ticket_builder/builder.py`, `research_pool` | prihvata konsenzus nepoznate starosti | research tiket na staroj referenci | nepoznata starost = odbijeno | nepoznata starost ne prolazi | iz koda |
| V17 | `backend/app/db.py`, `add_odds_snapshot`; `backend/app/data_collection/store.py`, `store_offers` | upis bez provera; u aplikaciji ih više niko ne poziva, samo testovi | budući kod bi mogao da ih upotrebi i zaobiđe sve provere | iste provere kao uvoz; podaci bez izvora su UNVERIFIED | nemoguća cena i cena posle početka se odbijaju | ponovljeno |
| V18 | `backend/app/learning/paper.py`, `settle_paper` | `result_source` uvek kaže da rezultat dolazi iz predikcija | pogrešan trag porekla | upisati pravi izvor | oba puta settlementa | ponovljeno |
| V19 | `backend/app/probability_engine/monte_carlo.py`, `bankroll_paths` | putanje bankrolla pretpostavljaju nezavisne opklade | rizik deluje manji | opklade iste nedelje zajedno, i jasna oznaka na ekranu | širi raspon kad su opklade povezane | iz koda |
| V20 | `backend/app/agents/pipeline.py`, `_live_reference` | cene iz The Odds API ne ulaze u arhivu kvota | nema istorije ni kretanja iz tog izvora | arhivirati uz broj odgovora i pravo vreme | odgovor završava u arhivi | iz koda |
| V21 | `backend/app/data_collection/discovery.py`, `discover_football` | vreme cene je vreme objave fajla; izvor kaže da su cene skupljene ranije | stvarna starost je veća od prikazane | označiti kao „najviše toliko sveže“, status UNVERIFIED za vreme | status referentnih cena iz fajla | iz koda |
| V22 | `backend/app/research/quant/context.py`, `club_context` | `europe_after` koristi sledeći odigran meč iz istorije | odložen meč se tada nije znao; mali rizik curenja | u budući skup ne ulazi osobina koja zavisi od budućeg rasporeda | test curenja: promena budućih redova ne menja osobine | iz koda |
| V23 | `backend/app/odds_monitor/monitor.py`, `check_value_changes` | poslednja kvota se čita i kad je povučena iz ponude | povučena kvota se vodi kao sadašnja, a obaveštenje izostane | povučena kvota znači da vrednosti više nema | obaveštenje „Selection withdrawn from the offer“ | iz koda, nađeno tokom faze 2 |

## 5. Dokumentacija prema kodu

| # | Dokument kaže | Kod radi | Ispravka |
|---|---|---|---|
| D1 | documentation/MODELS_AND_VALIDATION.md, „Registar i provere“: MARKET-VALIDATED traži bolju prognozu od tržišta u obe faze **i dokazan prinos** | registar traži samo jedno tržište sa intervalom težine iznad nule (V4) | kod postaje strog koliko i dokument, i stroži |
| D2 | documentation/RISKS_AND_LIMITATIONS.md: izvor od sredine 2025/26. **više ne objavljuje** Pinnacle kvote | od 23.7.2025. 2.931 od 10.935 mečeva i dalje ima Pinnacle cenu (izmereno), samo je zastarela | tekst ispraviti |
| D3 | documentation/DEVELOPMENT_PLAN.md: nezavisnost nogu „empirijski proverena“ | izmerena je samo za isti dan i pet tipova selekcija | tekst ispraviti posle V5 |
| D4 | documentation/KNOWN_LIMITATIONS.md, tačka 5b: vreme cene piše uz konsenzus | za The Odds API to vreme je pogrešno (V8) | rešava se kodom |
| D5 | *Overview*: „With an AdmiralBet price“ | broji i cene stare više dana (V10) | nova definicija uz broj |

## 6. Pregledano i ispravno

Provere uvoza po redu i tržištu; dnevnik uvoza koji se ne može menjati; AdmiralBet i referentne cene u odvojenim tabelama; OddsPapi čita samo blok
kladionice `admiralbet.rs`; hash lanac papirne evidencije i rešavanje opklade samo jednom; provera SHA-256 modela pre učitavanja; upareno poređenje
pri zameni modela; ugnežden walk-forward i zatvarajuća cena samo kao merilo; osobine bez podataka istog dana; nemerene linije nemaju pretpostavljenu
maržu; kombinacija istog meča se ne predlaže; NO BET put; prekidač za zaustavljanje; nijedan deo koda ne postavlja opklade.

## 7. Plan implementacije

Redosled prati direktivu. Posle svake faze idu testovi i kratak izveštaj.

| Faza | Šta se pravi | Nalazi |
|---|---|---|
| 2. Kvote | modul ODDS_DATA_QUALITY: status svake cene, detektori (stare, duplikati, pogrešno spojen meč ili selekcija, nepotpuno tržište, nemoguće kvote, neporediva vremena, promena posle početka, objavljena prema stvarno dostupnoj ceni); migracija v13 samo dodaje kolone i tabele | V1, V2, V3, V6–V10, V17, V20, V21 |
| 3. Budući test | FUTURE_HOLDOUT_PROTOCOL.md, zaključan fajl modela sa SHA-256, ocena samo na mečevima posle zaključavanja, jednom po hipotezi, evidencija koja se ne briše; oznaka MARKET-VALIDATED samo iz tog testa; papirna provera u unapred određenim tačkama | V4, V11, V12, V13, V22 |
| 4. H10 | H10_FORENSIC_ANALYSIS.md: uzroci, bez promene pravila i pragova | V13 |
| 5. Istraživanje | odvojeni eksperimenti A–E (snaga tima, xG, sastavi, raspored, tržište), svaki prema tržištu; rezultati su istraživački dok ih budući test ne potvrdi | V11 |
| 6. Tiketi | merenje zavisnosti za različite dane, zajednička verovatnoća i Monte Carlo, prošireni prikaz i ocena, NO QUALIFIED TICKET | V5, V15, V16, V19 |
| 7. Informacije | evidencija izvora po direktivi, ispravka kopija i ponavljanja | V14 |
| 8. Kontrolna tabla | odvojeno Real, Manual, Simulated, Historical, Unverified; definicija uz svaki broj | V10 |
| 9. Testovi i dokumentacija | novi jedinični, integracioni i e2e testovi, Windows provera, završni izveštaj | sve, V18, D1–D5 |

### Stanje posle faze 3

| Nalaz | Šta je urađeno | Provera |
|---|---|---|
| V4 | MARKET-VALIDATED i težina u kapiji traže prolaz zaključanog testa za tu verziju i to tržište; stari zapis se prikazuje kao NOT | testovi u `backend/tests/test_future_holdout.py` |
| V11 | protokol `holdout-1` sa SHA-256; ocenjuju se samo mečevi od 24.12.2026; jedna ocena po kontrolnoj tački | isti fajl |
| V12 | papirna provera samo na 500, 1.000, 2.000 i 4.000 opklada, interval 99,6%, CLV interval iznad nule | simulacija sa nultom vrednošću: 12,6% → 0,5% (4.000 ponavljanja) |
| V13 | Pinnacle nije ni referenca ni merilo budućeg testa; varijante B i C su označene kao neproverljive | protokol, `price_rules.not_testable` |
| V22 | u zaključanim modelima nema osobine iz `context.py`; raspored gleda samo unazad | test promene budućih rezultata |

### Stanje posle faza 4, 5 i 6

| Nalaz | Šta je urađeno | Provera |
|---|---|---|
| H10 | forenzička analiza bez promene pravila: `H10_FORENSIC_ANALYSIS.md` | `backend/tests/test_h10_forensics.py` |
| A–E | 32 osobine ispitane po protokolu, nijedna nije dokazano bolja od cene: `QUANT_RESEARCH_A_E.md` | `backend/tests/test_quant_experiments.py` |
| V5 | zavisnost izmerena i za različite dane (7,8 miliona parova, praktično nula); neizmeren par se odbija u svim režimima i u *Check your own* | ručni račun na malom uzorku i podmetnuta zavisnost u `backend/tests/test_ticket_dependence.py` |
| V15 | delovi ocene iz direktive, sa neslaganjem sa tržištem; neizmereno = 0 poena; rečenica o dokazima ispred broja | isti fajl |
| V16 | Research ne koristi referencu nepoznate starosti (urađeno u fazi 2) | `test_research_pool_uses_prices_above_the_consensus_without_the_model` |
| V19 | niz opklada se prikazuje i kad gubici iste nedelje dolaze zajedno; pretpostavka piše na ekranu | isti fajl |
| D3 | tekst u `documentation/DEVELOPMENT_PLAN.md` ispravljen | |

### Stanje posle faze 7

| Nalaz | Šta je urađeno | Provera |
|---|---|---|
| V14 | original je tip koji je ranije objavljen, bez obzira na redosled unosa; jedan meč i selekcija = jedan tip po izvoru; prepisan tip se ne računa prepisivaču | oba primera iz nalaza u `backend/tests/test_source_tracking.py` |
| Novo: potpuna istorija | uz vašu potvrdu traži se i slaganje sa brojem tipova koji izvor prikazuje, i najviše 5% kasnih unosa | isti fajl |
| Novo: xG | preuzeti fajlovi imaju pravi xG od 2026/27 u 18 liga, a aplikacija ga je odbacivala i pisala da izvor ne postoji; sada se prikazuje i ne ulazi u model | isti fajl i brojanje u stvarnim fajlovima (2.770 mečeva) |
| Novo: treneri i vesti | ručni unos sa nivoom pouzdanosti; prijavljen evropski meč skraćuje prikazani odmor | isti fajl |

### Stanje posle faze 8

| Nalaz | Šta je urađeno | Provera |
|---|---|---|
| V10, D5 | broj mečeva sa AdmiralBet kvotom računa samo svežu, stvarnu ili ručno unetu cenu; isto važi za Autopilot i automatiku; dupliran meč se broji jednom | `backend/tests/test_dashboard_numbers.py` |
| Novo: poreklo i definicije | 21 broj u šest odvojenih grupa, svaki sa definicijom i vezom ka strani | isti fajl |
| Novo: test cene u proseku | prosečna AdmiralBet marža je računala i test cene; sada samo upotrebljive | isti fajl |
| Novo: test cene u evidenciji | broj proverenih selekcija, kalibracija i evidencija učinka više ne uključuju selekcije na test ceni | isti fajl |
| Novo: „kvalifikovano“ | selekcija i tiket se broje samo dok meč nije počeo i cena je upotrebljiva i nije pala | isti fajl |
| Novo: migracija v13 | poreklo starih referentnih cena se posle nadogradnje nije prepoznavalo zbog pogrešnog imena izvora | `backend/tests/test_odds_quality.py` |
| D2 | tekst o Pinnacle kvotama ispravljen prema merenju | `documentation/RISKS_AND_LIMITATIONS.md` |

### Stanje posle faze 9

Pregledani su svi nalazi V1–V23 i D1–D5. Svaki ima ispravku i test.

| Nalaz | Šta je urađeno | Provera |
|---|---|---|
| V20, V21 | ispravke iz faze 2 su dobile svoj test: cene iz The Odds API se arhiviraju sa svojim vremenom, cena iz fajla nikad nije mlađa od fajla | `backend/tests/test_odds_quality.py`, `backend/tests/test_quant_feed.py` |
| Novo: restore i budući test | vraćanje starijeg backupa je brisalo ocenu budućeg testa, pa je druga ocena bila moguća. Rezultat sada ostaje | `backend/tests/test_negative_cases.py` |
| Novo: restore i papirna evidencija | opklade koje backup nema se imenuju. Dok nedostaju, evidencija ne može da prođe proveru; vraća ih sigurnosna kopija | isti fajl |
| Novo: dupliran meč u evidenciji učinka | selekcija istog meča sa dva zapisa broji se jednom | isti fajl |
| Novo: potvrdni podaci i izbor modela | drugačiji rezultati u potvrdi ne menjaju nijedan izbor ni prognozu pre nje | isti fajl |
| Novo: tvrdnja bez merenja | pisalo je da je AdmiralBet marža „obično veća“, a nije izmerena | `documentation/RISKS_AND_LIMITATIONS.md` |

**Pravila izmena:** postojeća baza i rezultati se ne brišu; nijedan prag se ne spušta; svaka izmena ima test; nema novih zavisnosti; nema plaćenih izvora bez
odobrenja vlasnika.
