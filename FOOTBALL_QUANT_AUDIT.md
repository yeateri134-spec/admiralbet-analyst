# Audit fudbalskog sistema: polazna tačka za 0.5.0

Datum: 22.12.2026. Polazna verzija: 0.4.0 (commit `075cec6`). Razvojna grana: `claude/football-quant-1797941961`.
Audit je urađen pre bilo kakve izmene modela. Od 0.5.0 fokus je samo fudbal; podaci i istorija drugih sportova ostaju
sačuvani, ali više ne ulaze u aktivne preporuke.

Pet statusa se ne mešaju: **Implementirano · Pokriveno testovima · Provereno na stvarnim podacima · Statistički
validirano · Spremno za produkciju.**

## 1. Zaključak

1. **Fudbalski model je lošiji od tržišta i to nije slučajnost.** Na 24.547 test mečeva log loss modela je 1,0095, a
   tržišta 0,9957. Razlika +0,0139 [0,0121; 0,0160]. Nijedna liga i nijedan segment nisu izuzetak.
2. **Kad se model i tržište ne slažu, greši model.** Zatvarajuća cena potvrđuje samo 3–4% neslaganja. Kod neslaganja
   većeg od 10 procentnih poena model gubi 0,063 po meču.
3. **Zato aplikacija danas ispravno kaže NO BET.** To nije kvar koji treba „popraviti“ spuštanjem pragova.
4. Model ne vidi ono što tržište vidi: postave, povrede, kup i evropske mečeve, promenu trenera i vrednost ekipe.
   To je glavni razlog zaostatka i glavni predmet ove runde.
5. Trag koji nije nula: neslaganje modela sa tržištem ima malu vezu sa kasnijim kretanjem kvote (korelacija 0,07–0,08).
   Do sada je testiran samo ishod meča. Kretanje kvote je nova hipoteza.

## 2. Šta je pregledano

| Deo | Kod | Nalaz |
|---|---|---|
| Fudbalski model | `backend/app/probability_engine/football/model.py`, `backend/app/probability_engine/football/dixon_coles.py` | Dixon-Coles po ligi, sedmično ponovno učenje, linearni dodatak za 1X2; ispravan, ali siromašan ulazima |
| Ulazni podaci modela | `backend/app/probability_engine/football/features.py` | jedan ukupan Elo, prosek poslednjih 6 mečeva bez korekcije za protivnika, odmor samo iz ligaških mečeva |
| Prikupljanje istorije | `backend/app/data_collection/sports_data/football_data_uk.py` | 22 lige, u aplikaciji od 2021/22; starije sezone nisu korišćene |
| Backtest | `backend/app/backtesting/football.py` | ugnježdeni walk-forward po sezonama, bez curenja podataka |
| Kalibracija | `backend/app/probability_engine/calibration.py` | bira se na ranijim sezonama; ispravno |
| Fer cena | `backend/app/value_detection/devig.py`, `backend/app/value_detection/fair.py` | nepotpun market se ne procenjuje; ispravno |
| EV i kapije | `backend/app/value_detection/engine.py` | sedam kapija, konzervativna verovatnoća; ispravno |
| Tiketi i rizik | `backend/app/ticket_builder/builder.py`, `backend/app/risk_management/risk.py` | izmerena zavisnost, limiti izloženosti; nema razloga PROTIV po selekciji, ocene kvaliteta ni verovatnoće velikog gubitka |
| CLV i paper | `backend/app/learning/paper.py`, `backend/app/learning/settlement.py` | nepromenljiv zapis; 0 opklada jer nema AdmiralBet cena |
| Agenti | `backend/app/agents/orchestrator.py`, `backend/app/agents/pipeline.py` | deterministički, sa ugovorima; povrede se čitaju samo za kvalifikovane selekcije, a takvih nema, pa se praktično nikad ne čitaju |
| Raspored | `backend/app/pipeline/automation.py`, `backend/app/pipeline/jobs.py` | trajni poslovi, bez duplikata; ispravno |
| Istraživanje | `backend/app/research/residual_lab.py`, `backend/app/research/lab.py` | dobar protokol; test sezone su više puta korišćene (nalaz F7) |

## 3. Izmereno: šta modelu pomaže, a šta ne

Kod: `backend/app/research/football_audit.py`. Podaci: football-data.co.uk, 42.067 mečeva, 22 lige, SHA-256 počinje sa
`65ffeddc768a`. Model bez kvota, sezona se predviđa samo iz ranijih. „Bez grupe“ je promena log loss-a kad se grupa
izbaci: plus znači da grupa pomaže, minus da smeta.

| Grupa podataka | 1X2: bez grupe | Zaključak | O/U 2,5: bez grupe | Zaključak |
|---|---|---|---|---|
| Dixon-Coles | +0,00260 [0,0016; 0,0038] | pomaže | +0,00105 [0,0006; 0,0014] | pomaže |
| Šutevi, šutevi u okvir, korneri | +0,00206 [0,0012; 0,0029] | pomaže | +0,00014 | ne doprinosi |
| Elo | +0,00038 [0,0001; 0,0007] | pomaže malo | +0,00011 | ne doprinosi |
| Golovi (dinamički rejting) | −0,00005 | **ne doprinosi** uz ostale | +0,00009 | ne doprinosi |
| Raspored i odmor (samo liga) | −0,00009 | **ne doprinosi** | −0,00005 | ne doprinosi |
| Procenjeni xG i „sreća“ | −0,00038 [−0,0007; −0,0001] | **smeta** | 0,00000 | ne doprinosi |

### Gde se gubi (1X2, razlika prema tržištu; veće je gore)

| Segment | Razlika |
|---|---|
| Prvih 5 kola | +0,0176 |
| Kola 16–25 | +0,0062 |
| Kola 26+ | +0,0151 |
| Favorit ispod 40% | +0,0118 |
| Favorit iznad 70% | +0,0222 |
| Nova ekipa u ligi | +0,0162 (bez nove: +0,0124) |
| Najbolje lige: N1, D2, P1 | +0,005 do +0,007 |
| Najgore lige: EC, T1, SP2 | +0,020 do +0,029 |

Početak i kraj sezone, ekipe koje su promenile ligu i veliki favoriti traže upravo podatke koje model nema: sastav,
prelazni rok, vrednost ekipe, rotaciju, motiv.

## 4. Slabosti i ispravke

| # | Slabost | Posledica | Plan |
|---|---|---|---|
| F1 | Nema postava, povreda, vrednosti ekipe, trenera ni mečeva van lige | model kasni za tržištem | istorijski test na otvorenom skupu (sekcija 6), H6 i H7 |
| F2 | Forma je prosek 6 mečeva bez korekcije za protivnika | nepotreban šum | dinamički napad/odbrana, H1 |
| F3 | Jedan Elo za sve | ne razlikuje domaći/gostujući nivo ni napad/odbranu | varijante Elo rejtinga, H2 |
| F4 | Za tržišta bez referentne cene (BTTS, druge linije, tačan rezultat) postoji samo Dixon-Coles | fer kvota nosi celu grešku modela | raspodela golova izvedena iz tržišta, H5 |
| F5 | Kretanje kvote se prati, ali nije ispitano kao cilj predviđanja | propuštena jedina poznata veza sa CLV-om | H8 |
| F6 | Povrede se proveravaju samo za kvalifikovane selekcije | korisnik ih nikad ne vidi | modul Football Intelligence |
| F7 | Iste test sezone su korišćene u više istraživanja | rizik da se „pobednik“ prilagodi testu | nove hipoteze se prvo mere na 2014/15–2020/21, što do sada niko nije koristio |
| F8 | Tiket nema razloge PROTIV, najslabiju nogu ni verovatnoću velikog gubitka | teže je odbiti loš tiket | Ticket Intelligence |
| F9 | Tenis i košarka su i dalje u aktivnom toku | rasipanje fokusa | samo fudbal u aktivnim preporukama |
| F10 | Tri pogrešna natpisa u aplikaciji (broj mečeva sa AdmiralBet kvotama, poreklo mečeva, prazan prozor) | korisnik dobija netačnu sliku | ispravka |
| F11 | Pinnacle cene su od 23.7.2025. zastarele (piše u opisu izvora) | tvrd benchmark ne važi za 25/26 i 26/27 | benchmark je prosek tržišta, ne Pinnacle |

### Rizik od curenja budućih podataka

| Rizik | Stanje |
|---|---|
| Mečevi istog dana | bezbedno: svi se čitaju pre nego što ijedan promeni rejting |
| Koeficijenti procenjenog xG | bezbedno: uče se na prvoj sezoni koja se ne ocenjuje |
| Zatvarajuća cena kao ulaz | bezbedno: koristi se samo kao poređenje i CLV |
| Postave | **novi rizik:** poznate su oko sat pre početka. Ne smeju da se porede sa cenom od petka kao da su tada bile poznate |
| Tržišna vrednost igrača | **novi rizik:** sme da se koristi samo procena sa datumom pre meča |
| Trener | **novi rizik:** upisan je uz odigran meč; promena se računa tek od sledećeg meča |
| Promena definicije cene | prosek je do 2018/19 iz jednog izvora, posle iz drugog; zato se tržište procenjuje po sezonama, a ne spaja u jednu tvrdnju |

## 5. Šta je već probano i nije uspelo

| Pristup | Rezultat |
|---|---|
| Opklade na „vrednost“ po modelu bez tržišta (EV ≥ 3%) | 16.708 opklada, prinos **−10,8%** [−13,0; −8,1] |
| Tržište + Elo / golovi / šutevi / xG / odmor / Dixon-Coles / sve | nijedna razlika nije dokazana posle korekcije |
| Tržište + XGBoost, LightGBM, CatBoost | nijedna razlika nije dokazana |
| Ispravka favorita i autsajdera | −0,00026 [−0,0006; +0,0001], nije dokazano na 24.547 mečeva |
| Cena jedne kladionice naspram konsenzusa | CLV pozitivan, **profit nije dokazan** |
| Niže lige kao „slabije“ tržište | nijedna od 22 lige nije bolja od tržišta |

Ništa od ovoga se ne ponavlja u istom obliku. Ponovni test ima smisla samo sa novim podacima ili većim uzorkom.

## 6. Podaci: šta je dostupno i pod kojim uslovima

Status je proveren 22.12.2026. čitanjem zvaničnih strana. „Odbijeno“ znači da je sajt odbio automatsko čitanje; to se
ne zaobilazi, a uslovi se ne prepričavaju napamet.

| Izvor | Sadržaj | Cena | Uslovi | Odluka |
|---|---|---|---|---|
| football-data.co.uk | rezultati, šutevi, kvote od 2000/01, zatvarajuće od 2019/20, xG od 2026/27 | besplatno | „intended for private individuals only, NOT commerical or data training products using automated bots/scrapers/AI“; namena „league match prediction only“ | ostaje za **privatnu** upotrebu. **Za prodaju ili javnu distribuciju aplikacije treba dozvola ili drugi izvor** |
| transfermarkt-datasets (GitHub) | 88.958 mečeva 2012–jul 2026: 11 naših liga, kupovi, Evropa, treneri, startne postave, minuti, vrednosti igrača | besplatno | objavljen kao CC0; uslovi samog Transfermarkt-a nisu mogli da se pročitaju; ažuriranje zaustavljeno u julu 2026. | **samo istorijsko istraživanje**; ne ulazi u aplikaciju i ne služi za dnevne preporuke |
| API-Football | povrede, postave, xG po planu | besplatan plan i plaćeni planovi; tačne granice nisu potvrđene | strane odbile čitanje (403) | konektor postoji, **nije testiran sa pravim ključem** |
| football-data.org | raspored i tabele besplatno; postave od 29 €/mes. | 0 / 29 / 49 € | 10 zahteva/min besplatno | nije potreban dok korisnik ne odluči drugačije |
| StatsBomb Open Data | detaljni događaji za izabrana takmičenja | besplatno uz navođenje izvora | istraživanje; klađenje i komercijalna upotreba nisu potvrđeni | ne pokriva tekuće lige; ne koristi se |
| Understat | xG za velike lige | – | sajt trenutno prikazuje „We will come back soon“ | nedostupan |
| FBref | napredna statistika | – | xG uklonjen u januaru 2026. (sekundarni izvor) | ne koristi se |
| Open-Meteo | istorijsko i prognozirano vreme | besplatno za nekomercijalno, 10.000 poziva dnevno, CC BY 4.0 | potrebno navođenje izvora | tek ako se pokaže da vreme nešto dodaje |

### Zajednice i tipsteri

| Platforma | Automatsko čitanje | Odluka |
|---|---|---|
| Telegram | zabranjeno: „Telegram additionally prohibits data scraping“ | samo ručni unos onoga što korisnik sam pročita |
| Discord | zabranjeno bez pisane saglasnosti: „scraping our services without our written consent“ | samo ručni unos |
| Reddit | strana sa pravilima je odbila čitanje; po sekundarnim izvorima traži prethodno odobrenje | samo ručni unos |
| OLBG | robots.txt dozvoljava pretragu, zabranjuje učenje AI modela („ai-train=no“); uslovi nisu nađeni | ne povezuje se automatski |
| Blogabet, Tipstrr | uslovi odbili čitanje (403) | ne povezuje se automatski |
| bettingexpert | strana sa uslovima nema čitljiv tekst bez pregledača | ne povezuje se automatski |

Zato modul za zajednice počinje kao **evidencija koju korisnik puni ručno ili iz CSV fajla**, sa proverom kvaliteta svakog
izvora. Aplikacija neće glumiti da automatski prati kanale.

## 7. Hipoteze, zapisane pre novih rezultata

Zajednička pravila:
* **Otkrivanje:** test sezone 2014/15–2020/21, do sada nekorišćene. **Potvrda:** 2021/22–2026/27, samo za ono što je
  prošlo otkrivanje. Sezona se uvek predviđa iz ranijih sezona, a parametri se biraju na poslednjoj trening sezoni.
* **Dokaz da je nešto bolje od tržišta** traži oba: Holm-korigovano p < 0,05 u otkrivanju i ponovo u potvrdi.
* Intervali: nedeljni blok-bootstrap. Prinos se računa sa jednakim ulogom. Zatvarajuća cena je samo poređenje.
* Svi rezultati se objavljuju, i loši.

| # | Hipoteza | Kako se meri |
|---|---|---|
| H1 | Dinamički napad i odbrana su bolji od Dixon-Coles modela koji se uči sedmično | log loss bez tržišta |
| H2 | Napredni Elo (domaći/gostujući, razlika golova, učinak po šutevima) bolji je od jednog Elo rejtinga | log loss bez tržišta |
| H3 | Ansambl (LR, XGBoost, LightGBM, CatBoost, Random Forest, slaganje) bolji je od najboljeg pojedinačnog modela | log loss bez tržišta, svaki model posebno |
| H4 | Bivarijantni Poisson ili negativna binomna raspodela bolje opisuju golove od Dixon-Coles korekcije | log loss tačnog rezultata, O/U, BTTS |
| H5 | Raspodela golova izvedena iz tržišnih cena bolja je od modela za tržišta bez referentne cene | log loss BTTS, tačnog rezultata, drugih linija |
| H6 | Vrednost ekipe, odmor sa kupovima i Evropom i promena trenera dodaju nešto tržišnoj ceni | log loss sa tržištem kao polaznom tačkom |
| H7 | Objavljena postava nosi informaciju koju cena pre meča nema, ali zatvarajuća ima | ista mera, posebno prema ceni pre meča i prema zatvarajućoj |
| H8 | Kretanje cene do početka meča može delimično da se predvidi, i takve opklade imaju pozitivan CLV i prinos | objašnjen deo kretanja van uzorka; CLV; prinos po cenama pojedinačnih kladionica |
| H9 | Ispravka favorita i autsajdera postaje dokaziva na većem uzorku | log loss sa tržištem |

**Očekivanje:** većina će verovatno biti odbačena. H5 je korisna i bez prednosti nad tržištem, jer popravlja fer kvote.
H7 bi mogla da pokaže koliko vredi brza informacija o postavi, ali ne daje prednost bez izvora postava uživo.

## 8. Plan arhitekture

| Sloj | Novo | Ne menja se |
|---|---|---|
| Istraživanje | poseban paket za kandidate, sa zapisanim eksperimentima | postojeći Research Lab i njegovi rezultati |
| Verovatnoća | raspodela golova po meču; kandidati ostaju kandidati | aktivni model dok novi ne prođe pravila |
| Obaveštenja | povrede i postave sa statusom Confirmed / Probable / Rumour / Unknown, izvori i njihov kvalitet | kapije: obaveštenje može samo da obori selekciju |
| Tiketi | razlozi za i protiv, najslabija noga, Monte Carlo, ocena kvaliteta, poređenje, tri režima | limiti rizika i konzervativni EV |
| Baza | samo nove tabele, uz kopiju pre migracije | postojeće tabele i istorija |
| Interfejs | 12 fudbalskih sekcija | vizuelni identitet |

Stvarno korisne promene, po redu: (1) bolja fer cena za sporedna tržišta, (2) kretanje kvote kao cilj, (3) stvaran prikaz
povreda i postava, (4) stroži i jasniji tiketi. Zamena aktivnog modela je na redu samo ako rezultati to opravdaju.

## 9. Dopuna: H10, zapisano 22.12.2026. pre pokretanja

**Pitanje:** da li opklada kod jedne kladionice donosi novac kad je njena cena viša od fer cene ostatka tržišta?

**Zašto opet:** pravilo je do sada mereno samo od 2021/22, na malom broju opklada. CLV je bio pozitivan, a prinos nedokazan. Sezone 2012/13–
2018/19 (oko 54.000 mečeva, po 5–7 kladionica) nikad nisu korišćene za novac. Pinnacle kao jedina referenca do sada nije ispitan.

| Deo | Pravilo |
|---|---|
| Tržište | 1X2, cena pre meča |
| Kladionice | svaka obična kladionica posebno, kao da je jedina; najviše jedna opklada po meču i kladionici, na najveći EV |
| Varijante | **A** prosek ostalih kladionica bez one koja se proverava (najmanje 3); **B** Pinnacle; **C** oba, računa se niža verovatnoća |
| Fer cena | bez marže, metoda `power`, ista kao u aplikaciji |
| Uslov | EV od 2% do 15%; iznad 15% se tretira kao greška u podacima, kao i u aplikaciji |
| Otkrivanje | 2012/13–2018/19 |
| Potvrda | 2019/20–2026/27. Za varijantu A sezone od 2021/22 su već viđene, i to se navodi uz rezultat |
| Dokaz | prinos iznad nule, Holm-korigovano p < 0,05 za tri varijante, **u obe faze** |
| Intervali | nedeljni blok-bootstrap, jednak ulog |

Samo opisno, bez uticaja na odluku: pragovi 0% i 5%, svaka kladionica, sezona i raspon kvota, CLV prema zatvarajućoj Pinnacle ceni, i prinos kada
je stvarno dobijena cena 1% ili 2% niža od zapisane.

**Poznata slabost:** izvor ne garantuje da su sve cene uzete u istom trenutku. Deo razlike može biti zastarela cena koju igrač ne bi dobio. Zato
ni pozitivan ishod nije dokaz za AdmiralBet: tada pravilo i dalje mora da prođe papirnu proveru na stvarnim AdmiralBet cenama.

### Rezultat H10 (22.12.2026, stvarni podaci)

| Varijanta (EV od 2% do 15%) | Otkrivanje 2012/13–2018/19 | Potvrda 2019/20–2026/27 | Dokazano |
|---|---|---|---|
| A: prosek ostalih kladionica | 9.676 opklada, +0,5% [−2,7; +4,0], CLV +1,5% | 2.715 opklada, −1,1% [−7,4; +5,3], CLV +2,5% | ne |
| B: Pinnacle | 13.587 opklada, +2,7% [−0,6; +6,1], CLV +2,6% | 5.711 opklada, −0,9% [−5,3; +3,8], CLV +1,6% | ne |
| C: oba, niža verovatnoća | 4.431 opklada, **+8,4%** [+3,4; +14,4], CLV +4,7% | 1.588 opklada, **−2,9%** [−10,8; +6,1], CLV +4,1% | ne |

**H10 nije potvrđena.** Varijanta C je prošla otkrivanje (Holm-korigovano), a u potvrdi je bila u minusu. CLV je pozitivan svuda, ali sam CLV nije
novac. Sa cenom lošijom za 1% varijanta C u potvrdi pada na −3,8%.

**Nađena slabost:** opklade po ovom pravilu sa kvotom preko 7 dobijaju ređe nego što cena obećava, u obe faze i u sve tri varijante (npr. varijanta
C u potvrdi: očekivano 11,0% dobitnih, stvarno 6,1%, prinos −48%). Bez kvota preko 5,00 prinosi su: A +3,2% i +3,1%, B +4,5% i +0,8%, C +10,5% i
+2,7% (otkrivanje i potvrda). Interval u potvrdi i dalje sadrži nulu, a granica je izabrana **posle** pogleda na rezultate. Zato ovo nije dokaz.

**Šta je promenjeno u 0.5.1:** obe papirne strategije bez modela dobile su gornju granicu kvote 5,00, istu koju aplikacija već ima za predloge, i nove
oznake verzije (`consensus-2`, `predicted-close-2`). Pravilo je time strože. Nijedna opklada po starom pravilu nije bila upisana na stvarnoj AdmiralBet ceni.

**Šta je promenjeno u 0.5.4** (`consensus-3`, `predicted-close-3`): porede se samo kladionice pročitane najviše 6 sati pre ili posle AdmiralBet-a. Ranije je
jedna starija cena odbijala ceo meč, i kad su tri druge kladionice pročitane u istom minutu. Sve granice su iste. Izmena je napravljena pre bilo kakvog rezultata:
u jedinoj instalaciji sa stvarnim AdmiralBet cenama bilo je 0 upisanih opklada.

**Koliko traje dokaz:** po pravilu A sa tom granicom jedna kladionica je u poslednjih pet punih sezona davala obično oko 56 opklada po sezoni, u sve 22
lige. Za 500 rešenih opklada tim tempom treba više godina. AdmiralBet može da odstupa češće ili ređe; to se zna tek kad cene stignu.

Ponavljanje: `python -m app.research.quant.price_rule --features ../data/research/quant_features.pkl --out ../data/research/price_rule.json`
