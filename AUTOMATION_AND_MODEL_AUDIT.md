# Audit automatizacije i modela: 0.3.0 → 1.0

Početak: 22.12.2026. Razvojna grana `claude/quant-engine-1797921914`, polazna tačka `513e000` (kod iz commita
`1c693c5`, Windows CI run 50905882513 prošao). Pre izmena je pokrenut ceo skup testova: **306 passed**.

Ovaj dokument kaže šta stvarno radi, šta ne radi i zašto. Pet statusa se nikada ne mešaju:
**Implementirano · Pokriveno testovima · Provereno na stvarnim podacima · Statistički validirano · Spremno za produkciju.**

## 1. Kratak zaključak

1. **Zvaničan AdmiralBet API ne postoji.** Postoji jedan agregator (OddsPapi) koji prema svojoj dokumentaciji ima
   poseban izvor `admiralbet.rs`, i to u besplatnom paketu. To je tvrdnja dobavljača. Potvrđeno će biti tek kada
   test sa pravim ključem prođe, a korisnik uporedi nekoliko cena sa sajtom.
2. **Fudbalski model ne pobeđuje tržište.** Ovo je sada provereno na 42.067 mečeva iz 22 lige i sa 12 varijanti
   modela na 1X2. Nijedan dodatak (forma, Elo, golovi, Dixon-Coles, raspored, xG, XGBoost, LightGBM, CatBoost)
   ne poboljšava tržišnu cenu posle korekcije za višestruko testiranje. Težina modela ostaje 0.
3. **Jedini pristup sa stalno pozitivnim CLV-om je poređenje cena**: kladionica koja odstupa od konsenzusa drugih.
   Profit ni tu nije dokazan. Zato to može biti samo PAPER strategija sa unapred zapisanim pravilom.
4. **Aplikacija do sada nije sama nalazila mečeve.** Bez ručnog uvoza kvota analiza se nije ni pokretala. To je
   najveći nedostatak u automatizaciji i prvi se rešava.
5. Ispravan izlaz danas ostaje **NO BET**.

## 2. Stanje modula pre ove runde

| Modul | Implementirano | Testovi | Stvarni podaci | Statistički validirano | Nalaz |
|---|---|---|---|---|---|
| Value Detection | ✅ sedam kapija, konzervativna verovatnoća, bez izmišljene marže | ✅ | ✅ 12.881 meč, Bet365 cene | ❌ nema validirane težine | radi ispravno; drugi izvor za konsenzus postoji samo uz plaćen ključ |
| Probability Engine (fudbal) | ✅ Dixon-Coles + Elo | ✅ | ✅ | ❌ lošiji od tržišta | sekcija 4 |
| Tenis | ✅ Elo po podlozi | ✅ | ✅ 57.564 meča bez kvota | ❌ nema poređenja sa tržištem | bez kvota nema preporuka |
| Košarka | ✅ osnovni Elo | ✅ | ❌ nema izvora | ❌ | ostaje eksperimentalna |
| Model Registry | ✅ | ✅ | ✅ | n/p | A3: automatska aktivacija nije ostavljala trag u audit logu |
| Backtesting | ✅ nested walk-forward | ✅ | ✅ | n/p | dobro |
| Uvoz kvota | ✅ ručni, sa proverama | ✅ | ⚠️ zavisi od korisnika | n/p | A1 |
| Provajderi | ✅ The Odds API, API-Football | ✅ simulirani odgovori | ❌ bez pravog ključa | n/p | A5 |
| Paper Trading | ✅ hash lanac, okidači | ✅ | ❌ nijedna stvarna AdmiralBet cena | ❌ NOT VALIDATED | A7 |
| CLV | ✅ closing najviše 90 min pre početka | ✅ | ❌ | ❌ | bez automatskih cena korisnik mora da uveze cene pred meč |
| Ticket Builder | ✅ izmerena korelacija, konzervativni EV | ✅ | ✅ replay | ❌ | A8 |
| Korelacija | ✅ | ✅ | ✅ 42.037 mečeva | ✅ samo 1X2 i O/U 2,5 | dobro |
| Risk Management | ✅ | ✅ | n/p | n/p | A8 |
| Agenti | ✅ deterministički, sa ugovorima | ✅ | ✅ | n/p | dobro |
| Raspored poslova | ✅ trajni poslovi, bez duplikata | ✅ | ✅ | n/p | A2: radi samo dok je aplikacija otvorena |
| Windows aplikacija | ✅ | ✅ CI | ✅ virtuelna mašina | n/p | fizički računar nije testiran |
| Migracije baze | ✅ v10, backup pre migracije | ✅ | ✅ 0.2.0 → 0.3.0 | n/p | dobro |

Ispravke iz prethodnih faza (C1–C3, H1–H10, M1–M11, L2–L6) su proverene kroz njihove testove i drže. Nisu ponovo otvarane.

## 3. Novi nalazi

| # | Nalaz | Posledica | Rešenje u ovoj rundi |
|---|---|---|---|
| A1 | Mečevi ulaze samo kroz ručni uvoz kvota | bez korisnika sistem ne radi ništa | automatsko otkrivanje mečeva iz `fixtures.csv` (football-data.co.uk, bez ključa) i konektor za AdmiralBet cene |
| A2 | Raspored radi samo dok je aplikacija otvorena | propušteni poslovi | **rešeno:** pozadinski ciklus kroz Windows Task Scheduler (uključuje ga korisnik) |
| A3 | Prva ili bolja verzija modela se aktivira bez zapisa u `audit_log` | aktivacija se ne može rekonstruisati | zapis u audit log; zakazano treniranje pravi samo kandidata |
| A4 | `odds_snapshots` ne pamti provajdera, kladionicu ni vreme sa izvora | arhiva ne može da razlikuje izvore | migracija v11; cene drugih kladionica idu u posebnu tabelu |
| A5 | Status provajdera nema potrošnju, poslednji uspeh ni poslednju grešku | ne vidi se da li izvor stvarno radi | dnevnik zahteva i prošireni registar |
| A6 | Prepoznavanje lige traži deo imena: „2. Bundesliga“ i „Austrian Bundesliga“ postaju D1, „La Liga 2“ postaje SP1, „Brazil Serie A“ postaje I1 | meč može dobiti model pogrešne lige ako se klubovi preklapaju (npr. klub koji je ispao) | strogo prepoznavanje, uz zemlju i rang |
| A7 | Paper opklada čiji rezultat nikad ne stigne ostaje „open“ bez objašnjenja | netačna slika uzorka | stanje AWAITING VERIFIED RESULT |
| A8 | Izloženost po ligi i danu se sabira samo unutar jednog run-a | dva run-a istog dana mogu preći limit | sabiranje sa otvorenim predlozima iz ranijih run-ova |
| A9 | Nema detekcije drift-a ni zakazanog istraživanja | pad kvaliteta modela se ne primećuje | drift provera i zakazani Research Lab |
| A10 | Dve greške u rasporedu na 1440 px: tabela „Models & data“ prelazi ivicu, a kolona „Status“ na strani Value Bets je odsečena | podaci se ne vide | ispravka rasporeda |
| A11 | Opis izvora „AdmiralBet public web“ savetuje da se uključi posle provere uslova | uslovi sajta ne dozvoljavaju automatizovane alate koji bi mu smetali ili davali prednost | opis se menja, čitanje sajta ostaje isključeno |

## 4. Zašto fudbalski model gubi

Kod: `backend/app/research/residual_lab.py` i `backend/app/research/residual_data.py`. Podaci: football-data.co.uk,
42.067 mečeva, 22 lige, 23.7.2021–16.12.2026, SHA-256 skupa počinje sa `65ffeddc768a`. Svaka test sezona (23/24–26/27)
se ocenjuje modelom koji je treniran samo na ranijim sezonama. Tržište je prosečna cena pre meča bez marže. Ovo je
**istorijski test, ne AdmiralBet cene**.

### 4.1 1X2 (24.547 mečeva)

Negativna razlika znači bolje od tržišta. Tržište: log loss 0,99567, ECE 0,0087.

| Model | Razlika u log loss-u | Zaključak |
|---|---|---|
| Closing cena | −0,00366 [−0,0046; −0,0027] | bolja: tržište uči do početka meča |
| Tržište, ponovo kalibrisano | −0,00026 [−0,00058; +0,00007], p = 0,063 | nije značajno |
| Tržište + svi podaci (CatBoost) | −0,00016, p = 0,137 | nije značajno |
| Tržište + Elo | −0,00012 | nije značajno |
| Tržište + statistika timova | −0,00010 | nije značajno |
| Tržište + golovi | −0,00008 | nije značajno |
| Tržište + svi podaci (LightGBM) | −0,00007 | nije značajno |
| Nested izbor najboljeg | −0,00005 [−0,00039; +0,00028] | nije značajno |
| Tržište + Dixon-Coles | 0,00000 | bez efekta |
| Tržište + svi podaci (XGBoost) | +0,00004 | bez efekta |
| Tržište + raspored i odmor | +0,00004 | bez efekta |
| Tržište + procenjeni xG | +0,00022 | bez koristi |
| **Bez tržišta**: najbolji (logit, svi podaci) | +0,0139 | značajno lošiji |
| Bez tržišta: Dixon-Coles | +0,0218 | značajno lošiji |
| Bez tržišta: Elo | +0,0251 | značajno lošiji |

### 4.2 Over/Under 2,5 (24.546 mečeva)

Tržište: log loss 0,67555. Najbolji dodatak (Elo): −0,00008 [−0,0002; +0,00005], p = 0,127. Statistika timova je
značajno pogoršala rezultat (+0,00029). Modeli bez tržišta gube 0,0054–0,0167.

### 4.3 Po ligi

22 lige, oba tržišta: posle Holm korekcije **nijedna liga nije bolja od tržišta**. Zato nijedan mali segment ne
aktivira model.

### 4.4 Analiza grešaka modela bez tržišta

* Potcenjuje favorite: na kvotama 1,2–1,5 stvarno je 73,1%, model kaže 67,3%, tržište 72,2%.
* Precenjuje autsajdere: na kvotama preko 3 stvarno je 23,5%, model kaže 24,5%.
* Kad je model iznad tržišta za više od 3 procentna poena, stvarno je 29,6%, model kaže 36,2%, tržište 30,0%.
  **Neslaganje sa tržištem je dakle greška modela, a ne prednost.**
* „Vrednosne“ opklade takvog modela (EV ≥ 3%): 16.708 opklada, obećani EV +15,5%, stvarni yield
  **−10,8% [−13,0; −8,1]**, CLV −7,2%. Kapije koje to blokiraju rade ispravno.

### 4.5 Stvarni xG (samo sezona 26/27)

Trening 1.108, test 1.662 meča: razlika +0,00015 [−0,0021; +0,0021]. Uzorak je mali; ovo nije dokaz ni u jednom smeru.

### 4.6 Poređenje cene jedne kladionice sa konsenzusom ostalih (1X2)

| Pravilo | Opklada | Yield (95% CI) | CLV (95% CI) |
|---|---|---|---|
| EV ≥ 0 | 7.859 | +2,1% [−0,9; +5,2] | +0,55% [0,34; 0,76] |
| EV ≥ 2% | 1.771 | −1,4% [−9,4; +6,5] | +2,5% [1,95; 3,08] |
| EV ≥ 5% | 431 | −3,4% [−18; +12] | +6,6% [5,2; 8,0] |

17 testova yield-a sa Holm korekcijom: nijedan nije značajan. CLV je pozitivan i dosledan, ali slabi u poslednje dve
sezone (EV ≥ 0). **Dokazana prednost u novcu ne postoji.** Pravilo može da se prati samo kao simulacija, sa AdmiralBet
cenama i pragom zapisanim unapred.

### 4.7 Šta iz ovoga sledi

* LightGBM i CatBoost se **ne dodaju** u aplikaciju: ne donose merljivo poboljšanje, a povećavaju instaler.
* Pragovi se ne spuštaju. Produkcioni model se ne menja. Težina prema tržištu ostaje 0.
* Kada se skupi istorija AdmiralBet cena, isti test se ponavlja na njima.

## 5. Izvori AdmiralBet kvota

„Prema dokumentaciji“ znači da podatak navodi dobavljač i da još nije proveren ključem.

| Izvor | Postoji | AdmiralBet Srbija | Tačne cene | Sportovi i tržišta | Osvežavanje | Istorija | Cena | Odluka |
|---|---|---|---|---|---|---|---|---|
| Zvaničan API kladionice | ❌ | n/p | n/p | n/p | n/p | n/p | n/p | nema ga |
| Čitanje sajta admiralbet.rs | sajt postoji | ✅ | ✅ | sve | n/p | ❌ | n/p | **odbijeno**: uslovi zabranjuju automatizovane alate koji ugrožavaju sistem, remete rad sajta ili donose neovlašćenu pogodnost, a ponuda je u iframe-u drugog dobavljača |
| **OddsPapi** v4 | ✅ | prema dokumentaciji da, poseban slug `admiralbet.rs`, samo pre-match | prema dokumentaciji da, sa vremenom promene | fudbal, košarka, tenis; 1X2, dupla šansa, golovi, oba tima daju gol, hendikep | cena nosi `changedAt` | od januara 2026, za završene mečeve | besplatno 250 zahteva mesečno, bez kartice | **implementira se**, uz test sa pravim ključem |
| The Odds API | ✅ | ❌ | drugih kladionica | više sportova | da | da (plaćeno) | besplatan paket postoji | samo referenca |
| odds-api.io | ✅ | ❌ (ima BA, DE, ES, IT) | n/p | više sportova | da | n/p | od 49 £ mesečno, novi besplatni ključevi pauzirani | ne koristi se |
| Skreperi na Apify | ✅ | navodno | nepoznato | nepoznato | nepoznato | ❌ | po upotrebi | odbijeno: nije licenciran izvor |
| football-data.co.uk | ✅ | ❌ | cene drugih kladionica i prosek | fudbal, 22 lige; 1X2, O/U 2,5, azijski hendikep | više puta nedeljno | od 1993 | besplatno, bez ključa | mečevi, rezultati i referentne cene |
| tennis-data.co.uk | ✅ | ❌ | cene drugih kladionica | tenis | nedeljno | od 2001 | besplatno | sajt iz ovog okruženja vraća 403 (Cloudflare) i za robots.txt; ne zaobilazi se |

Ograničenja OddsPapi izvora: ključ je lični, podaci se ne smeju preprodavati niti redistribuirati, tačnost nije
garantovana. Zato njegovi podaci **nikada ne ulaze u javni repozitorijum**.

Dok test sa pravim ključem ne prođe, aplikacija prikazuje **ADMIRALBET AUTOMATED FEED UNAVAILABLE**. Cene drugih
kladionica se nikada ne prikazuju kao AdmiralBet cene.

## 6. Tenis i košarka

* **Tenis:** Elo model je dobro kalibrisan (log loss 0,6251, ECE 0,027), ali nema istorijskih kvota za poređenje.
  Korisnik može fajlove sa tennis-data.co.uk da preuzme kod kuće iz browser-a (`documentation/DATA_SOURCES.md`). Do
  tada tenis **nema vrednosne preporuke**.
* **Istraživanje 22.12.2026:** servis i riter, rang, umor, protivnici i forma stvarno poboljšavaju Elo (log loss 0,6220 →
  0,6116, 28.733 test meča), brejk lopte, format i predaja ne. Bez kvota to nije dokaz prednosti nad tržištem.
* **Košarka:** nema legalnog besplatnog izvora istorijskih rezultata i kvota. Ostaje eksperimentalna.

## 7. Plan ove runde

| Korak | Sadržaj | Rizik |
|---|---|---|
| 1 | Migracija v11, OddsPapi konektor, test ugovora, budžet zahteva, dnevnik zahteva, arhiva kvota | izmena šeme baze: backup se pravi pre migracije |
| 2 | Automatsko otkrivanje mečeva, referentne cene, strogo prepoznavanje liga | pogrešno spajanje mečeva: spaja se samo jednoznačan par |
| 3 | Zakazani Research Lab, drift, audit zapis aktivacije | nijedan model se ne aktivira automatski iz rasporeda |
| 4 | PAPER strategija „cena prema konsenzusu“, AWAITING VERIFIED RESULT, izloženost kroz run-ove | nova strategija se nikada ne sabira sa postojećom |
| 5 | Pozadinski rad u Windows-u | dva procesa nad istom bazom: zaključavanje |
| 6 | Dashboard, raspored, bezbednosna provera, Windows CI, dokumentacija | nema |

Stanje svakog koraka je u sekciji 8.

## 8. Status po koracima

| Korak | Implementirano | Testovi | Stvarni podaci | Statistički validirano |
|---|---|---|---|---|
| Istraživanje fudbala | ✅ | ✅ `backend/tests/test_residual_research.py` | ✅ 42.067 mečeva | rezultat: nema prednosti |
| Izvori kvota, registar, arhiva, otkrivanje mečeva | ✅ | ✅ `backend/tests/test_quant_feed.py` (simulirani odgovori) | delimično: fajl sa mečevima da, OddsPapi **ne** (nema ključa) | nije primenljivo |
| Research Lab: provera slabljenja, studija tržišta, kandidat, raspored, audit aktivacije | ✅ | ✅ `backend/tests/test_quant_lab.py` | ✅ 42.067 mečeva; provera slabljenja na 1.206 novih | rezultat: nema prednosti, nema dokazanog slabljenja |
| Izloženost preko run-ova, vidljiv razlog zastarele cene, objašnjenje rezultata koji nedostaje, provera papirnog zapisa | ✅ | ✅ `backend/tests/test_quant_risk.py` | ne (treba AdmiralBet cena) | nije primenljivo |
| Papirna strategija „cena iznad konsenzusa“ | ✅ | ✅ | ne (treba AdmiralBet cena) | ne: 0 rešenih opklada |
| Istraživanje tenisa | ✅ | ✅ `backend/tests/test_quant_tennis.py` | ✅ 57.564 meča, bez kvota | bolje od Elo modela; prema tržištu nije merljivo |
| Rad u pozadini: zaključavanje foldera, pozadinski ciklus, Windows Task Scheduler, prekid i nastavak | ✅ | ✅ `backend/tests/test_quant_background.py` i provera instalera na Windows mašini | ✅ ciklus sa stvarnim fajlovima (football-data.co.uk) | nije primenljivo |
| Obaveštenja: greška zakazanog posla, gubitak izvora kvota, zastarele kvote na tiketu, limit izloženosti, analiza bez tiketa | ✅ | ✅ `backend/tests/test_quant_background.py` | delimično: bez AdmiralBet cena | nije primenljivo |

### 8.1 Bezbednosna provera (22.12.2026)

| Oblast | Nalaz |
|---|---|
| CSP, Tauri dozvole, token, Host i Origin provera | nepromenjeni; isti testovi prolaze. Pozadinski ciklus nema web server, pa nema ni novu ulaznu tačku |
| Task Scheduler | zapis je po korisniku, `LeastPrivilege`, samo dok je korisnik prijavljen, bez lozinke. Putanje se upisuju kao XML vrednosti, a `schtasks` dobija listu argumenata bez ljuske |
| Ključevi | ostaju u Windows Credential Manager-u; ciklus ih čita istim putem kao aplikacija i ne prima ih kroz argumente |
| Logovanje | **ispravljeno:** tekst greške i log posla sada prolaze kroz isto maskiranje ključeva kao i log fajlovi, pre upisa u bazu i pre obaveštenja (`test_a_key_in_an_error_reaches_neither_the_job_nor_the_notification`) |
| Baza | dva procesa više ne mogu istovremeno da vode poslove nad istim folderom |
| Backup i migracija | **ispravljeno:** nijedan posao više ne može da počne između provere i zamene baze (`test_no_job_can_start_between_the_check_and_the_restore`); pozadinski ciklus prvo zaključava folder, pa tek onda otvara bazu |
| Instaler | pre zamene fajlova prekida ciklus u toku; deinstalacija briše zadatak |
| Nova zavisnost | nijedna nova: `notify-rust` je već bio deo Tauri dodatka za obaveštenja |

### 8.2 Testovi po oblastima iz direktive (faza 13)

| Oblast | Gde |
|---|---|
| Ugovor sa provajderom, svežina kvota, pad provajdera | `backend/tests/test_quant_feed.py`, `backend/tests/test_quant_background.py`. **Odgovori su simulirani:** to nije dokaz da pravi OddsPapi radi. Test sa pravim ključem korisnik pokreće na strani *Data Providers* |
| Ponovni pokušaj, prekid i nastavak posla, obaveštenja | `backend/tests/test_phase5_automation.py`, `backend/tests/test_quant_background.py` |
| Dupli mečevi, mapiranje podataka | `backend/tests/test_quant_feed.py`, `backend/tests/test_phase2_data.py`, `backend/tests/test_data_collection.py` |
| Verovatnoća, kalibracija | `backend/tests/test_probability_engine.py`, `backend/tests/test_statistical_fixes.py` |
| Curenje budućih podataka, poređenje modela | `backend/tests/test_residual_research.py`, `backend/tests/test_quant_tennis.py`, `backend/tests/test_quant_lab.py` |
| Value engine, korelacija, izloženost | `backend/tests/test_phase4_value_tickets.py`, `backend/tests/test_value_tickets_risk.py`, `backend/tests/test_quant_risk.py` |
| Rešavanje papirnih opklada | `backend/tests/test_paper.py`, `backend/tests/test_quant_risk.py` |
| Rad u pozadini na Windows-u | `desktop/scripts/windows-qa.ps1`, `desktop/scripts/windows-user-test.ps1` na Windows mašini u oblaku |
