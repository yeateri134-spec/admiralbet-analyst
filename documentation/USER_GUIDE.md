# Uputstvo za korišćenje — AdmiralBet Analyst

AdmiralBet Analyst je **alat za istraživanje**. Verovatnoće računaju statistički modeli koji su provereni na
istorijskim podacima. Aplikacija ih poredi sa AdmiralBet kvotama i preporučuje samo ono što prođe sve provere.
Najčešći ispravan odgovor je **NO BET**.

* Ništa se ne igra automatski. Svaku selekciju pregledate i, ako želite, odigrate ručno kod kladionice.
* Nijedna prognoza nije sigurna. Procene imaju neizvesnost, a gubici su mogući i kod dobrih procena.
* Rezultati na papiru (paper) i backtest **nisu** stvaran novac. Aplikacija ih uvek drži odvojeno.

## Gornja traka

| Element | Funkcija |
|---|---|
| Pretraga (**Ctrl+K**) | Strane, događaji i predikcije. Strelice biraju, Enter otvara. |
| `READ-ONLY` | Podsetnik da aplikacija ne postavlja opklade i ne pomera novac. |
| Status rizika | `RISK LIMITS OK`, broj upozorenja ili `SYSTEM STOPPED` (kill switch). |
| 🔔 (zvonce) | Nepročitana obaveštenja pozadinskih poslova (od faze 5). Klik otvara listu; klik na stavku vodi na stranu na koju se odnosi. Boja: žuto za *warning*, crveno za *critical*. U desktop aplikaciji se svako novo obaveštenje od podešenog nivoa prikaže i kao sistemski pop-up, samo jednom. |
| **RUN FULL AI ANALYSIS** | Pokreće ceo lanac agenata (vidi niže). Otvara panel sa napretkom i dugmetom **Stop run**. |

## Tipičan dan

1. **Odds Intelligence → Import AdmiralBet odds**: uvezite današnje kvote (CSV/JSON; šablon je na istoj strani).
   Prvo kliknite **Preview (no changes)**: ništa se ne upisuje, a dobijate spisak grešaka i upozorenja. Zatim
   **Import valid rows** upisuje samo ispravna tržišta. Odbija se tržište čije kvote zajedno daju sigurnu zaradu
   (skoro sigurno greška pri prepisivanju), nemoguće kvote (npr. 1X duža od 1), dupli redovi sa različitim kvotama i
   mečevi koji su već počeli. Opciona kolona `seen_at` je vreme kada ste kvotu videli na sajtu (podrazumevano: sada).
   Svaki uvoz ostaje u **Import history** sa SHA-256 otiskom sadržaja.
2. **RUN FULL AI ANALYSIS**: izaberite vremenski prozor (npr. 48 h) i pokrenite analizu. Panel prikazuje svakog
   agenta redom. **Stop run** prekida analizu, a delimični rezultat se odbacuje.
3. Na kraju stiže obaveštenje sa rezultatom: broj kvalifikovanih selekcija i tiketa, ili **NO BET**. Ako ponovo
   pokrenete analizu (ručno ili po rasporedu), stariji nepotvrđeni tiketi za iste mečeve dobijaju status
   **superseded**: ne rešavaju se i ne ulaze u statistiku, da se isti predlog ne bi brojao više puta. Tiket koji ste
   prihvatili ostaje.
4. **Value Bets** i **AI Ticket Builder**: pregled. Dugme **Why?** objašnjava svaku selekciju: kvota, procena
   modela, EV, razlozi i izvori podataka.
5. **Pre početka mečeva sa paper opkladom ili kvalifikovanom selekcijom**: otvorite **Odds Intelligence → Closing
   capture** i ponovo uvezite kvote u poslednjih 90 minuta pre početka. Bez toga closing linija i CLV ostaju prazni,
   pa paper strategija ne može da prođe validaciju. Paper Trading strana upozorava kada je to potrebno.
6. Ako odigrate nešto kod kladionice, upišite to ručno: **Record real bet** na tiketu ili **Record a bet I placed** u
   Performance Center-u. Posle utakmice to rešite u
   **Performance Center → Real** (*Won*, *Lost*, *Void*). Ako je tiket dobijen, a jedna noga je vraćena (push/void),
   izaberite **Won (void leg)…** i upišite kvotu koju je kladionica stvarno isplatila.

## Strane (19)

### Overview
* **Dashboard**: sažetak poslednje analize, broj kvalifikovanih selekcija, upozorenja, status modela i podataka.
  Ima i PDF izveštaj poslednjeg run-a.
* **Event Board** (pre 0.3.0 „Live Sports“, putanja `/events`; stara `/live` preusmerava): uvezeni događaji u toku
  (po rasporedu), uskoro i oni koji čekaju rezultat. Svaki red pokazuje izvor događaja, vreme uvoza i vreme
  poslednjeg uvoza kvota. **Rezultati uživo nisu povezani.** Strana to otvoreno kaže i ne izmišlja rezultate.

### Sports
* **Football / Tennis Intelligence**: događaji po sportu, stanje modela i dokaz iz backtesta po tržištu.
* **Basketball Intelligence**: eksperimentalno. Model nije validiran i ne daje preporuke.
* **Other Sports**: prikazuje ponudu, uz oznaku **INSUFFICIENT MODEL DATA**. Za ove sportove ne postoji
  model, pa nema ni procena.

### Analysis
* **AI Predictions**: sve procene, sa filterima po sportu, statusu i kvalifikaciji. Ima CSV izvoz i **Why?** po
  redu.
* **Value Bets**: kartice *Qualified*, *Best singles*, *Best value* i *All evaluated*. Prazna lista *Qualified* je
  normalna. Od faze 4:
  * kolona **Conservative** je donji kraj intervala nesigurnosti verovatnoće (nesigurnost težine modela i izbora
    de-viga); **Cons. EV (range)** je EV na toj verovatnoći, a ispod je ceo EV interval. Lista je sortirana po
    konzervativnom EV, ne po tačkastom;
  * **Evidence** je ocena dokaza: NOT VALIDATED, NOT QUALIFIED, LOW, MEDIUM ili HIGH. Ne zavisi od toga koliko je
    verovatnoća visoka, nego od toga koji dokazi postoje (validirana težina, vrednost koja preživljava nesigurnost,
    sveža cena, slaganje drugih kladionica, validirana paper strategija). Danas je svaka selekcija NOT VALIDATED;
  * dugme **7 gates** otvara red sa svih sedam kapija (Data quality, Model validation, Probability uncertainty,
    Market comparison, EV threshold, Freshness, Risk), statusom svake i obrazloženjem, i šta nedostaje za višu
    ocenu. Selekcija je kvalifikovana samo kad nijedna kapija ne padne;
  * **Why?** prikazuje i tačku *Uncertainty*, ocenu i kapije.
* **AI Ticket Builder**: profili *Conservative*, *Balanced*, *Higher risk*, *Best singles* i *Best value*.
  Kontrola korelacije dozvoljava najviše jednu selekciju po događaju po tiketu i ograničava izloženost po
  događaju. Od faze 3: dve noge sa istim timom se nikad ne kombinuju; dve noge iz iste lige istog dana samo kada
  postoji izmerena korelacija za taj par (fudbal, 1X2 i O/U 2,5); izmerena korelacija se koristi konzervativno i
  može samo da smanji procenu tiketa. Svaki tiket u *Assumptions* navodi koja je pretpostavka korišćena za svaki par
  nogu. Predlog uloga koristi frakcioni Kelly, ograničen budžetom i limitima. Ulog se nikad ne povećava
  posle gubitka. Tiket možete prihvatiti ili odbiti, upisati kao odigran, izvesti u CSV ili PDF. Od faze 4:
  * tiketi su rangirani po rastu na **konzervativnoj** verovatnoći; tiket sa više nogu postoji samo ako je bolji od
    svakog manjeg tiketa u sebi. Više nogu ne znači bolji tiket;
  * svaki tiket ima **Why this ticket** (verovatnoća i konzervativna verovatnoća, EV i konzervativni EV, mesto u
    rangu, poređenje sa manjim tiketom), **Stake basis** (zašto baš taj ulog ili zašto ga nema) i **Exposure**
    (koliko % bankrolla je predloženo po događaju, ligi i danu posle tog tiketa);
  * kada je zavisnost između nogu samo pretpostavljena (nije izmerena), tiket se prikazuje, ali ulog je **none**;
  * ispod liste je **Why other combinations were rejected**: po profilu, koliko kombinacija je razmatrano i zašto
    su odbijene, sa primerima, i parovi selekcija koji se nikad ne kombinuju.
* **Match Research**: pretraga događaja, sačuvani mečevi (☆ Save) i detaljna analiza meča: tržišta,
  objašnjenja i poreklo svakog podatka (izvor, vreme preuzimanja, validacija).
* **Odds Intelligence**: marže po tržištu, kretanje kvota, upozorenja kada vrednost nestane, **Closing capture**
  (kojim mečevima treba sveža kvota pred početak) i uvoz AdmiralBet kvota sa pregledom i istorijom.
* Na stranici meča tabela **Sources** poredi AdmiralBet fer verovatnoću sa konsenzusom drugih kladionica (ako je
  The Odds API uključen) i označava razliku veću od 5 procentnih poena. To je znak za proveru prepisa ili
  mapiranja meča, a ne signal vrednosti.

### Research
* **Quantitative Research Lab**:
  * *Backtests*: walk-forward izveštaji (log loss u odnosu na tržište, kalibracija, CLV, ROI i yield sa CI).
  * *Discovery*: segmenti sa korekcijom za višestruko testiranje (Benjamini-Hochberg q i Bonferroni). Segment
    bez značajnosti posle korekcije nije prednost.
* **Model Intelligence**: skupovi podataka (preuzimanje), trening (football / tennis), rešavanje završenih
  događaja i verzije modela. Verzija se aktivira samo ručno (**Promote**, uz potvrdu), nikad automatski posle
  nekoliko tiketa. *Research studies* prikazuje dve studije na preuzetoj fudbalskoj istoriji: poređenje de-vig
  metoda (koja metoda daje najbolje fer verovatnoće; promena podrazumevane samo po unapred upisanom pravilu) i
  korelaciju ishoda različitih mečeva istog dana (koristi je AI Ticket Builder). Pokreću se posle svakog treninga
  fudbala ili dugmetom **Run research studies**.

### Tracking
* **Paper Trading**: svaka kvalifikovana selekcija se pre početka utakmice upisuje u nepromenljiv ledger. Ledger
  je hash lanac, a pločica *Ledger integrity* prikazuje proveru tog lanca. Rešava se automatski. Označeno je kao
  **Simulated · not money**.
* **Performance Center**: četiri odvojena dela.
  * **Real**: samo opklade koje ste vi upisali.
  * **Paper**: simulacija.
  * **Backtest**: istorijska provera.
  * **Tracked**: kalibracija i obrasci grešaka svih procena. Obrazac greške se prikazuje samo ako ostane značajan
    posle Benjamini-Hochberg korekcije za broj testiranih segmenata (q ≤ 0,05).

  Ispod 30 rešenih stavki prikazuje se **Insufficient Data**. Tvrdnja o profitabilnosti traži najmanje 500
  opklada i 95% CI iznad nule.

### System
* **Automation** (od faze 5): zakazani poslovi i njihovo stanje.
  * Traka stanja: **ACTIVE**, **PAUSED** ili **SYSTEM STOPPED** (kill switch). **Pause automation** zaustavlja
    pokretanje zakazanih poslova (oni koji rade se završe); ručno pokretanje i dalje radi. **Resume** ih vraća.
  * **Schedule**: devet zadataka.
    * *Match discovery* (na 6 h): sledeće kolo i cene drugih kladionica za poređenje, sa football-data.co.uk.
    * *AdmiralBet prices* (na 8 h i pred početak mečeva sa otvorenom paper opkladom): samo sa vašim OddsPapi ključem i
      posle uspešnog testa na strani *Data Providers*.
    * *Results and statistics* (na 24 h): rezultati iz kojih fudbalski model uči.
    * *Analysis* (na 4 h, samo ako se nešto promenilo).
    * *Results and settlement* (na 6 h; preuzima rezultate samo kad neki meč čeka rešenje).
    * *Odds and event monitoring* (na 15 min; samo lokalne provere): closing capture, nestanak vrednosti, pomaci cena,
      zastarele cene na tiketima, gubitak izvora kvota, limit izloženosti i dnevni limit gubitka.
    * *Provider checks* (na 24 h; samo provajderi koje ste uključili sa ključem).
    * *Research Lab* (na 7 dana ako ima novih mečeva): nikad ne aktivira model.
    * *Daily report* (jednom dnevno, u podešeni sat po beogradskom vremenu).

     Za svaki: sledeće pokretanje, poslednja provera i razlog ako posao nije
    pokrenut, poslednji posao, greške u 24 h i **Run now**.
  * Pre svakog zakazanog posla proverava se redom: kill switch, pauza, dnevni limit spoljnih poziva, ima li posla.
    Isti vremenski slot se ne izvršava dva puta, ni posle restarta.
  * **Schedule & notification settings**: intervali (0 = isključeno), sat dnevnog izveštaja, dnevni limit spoljnih
    poziva zakazanih poslova (100), desktop pop-up i najniži nivo pop-up-a (*warning*).
  * **Job history**: svi poslovi (i analiza, preuzimanja i trening) sa statusom (*done*, *skipped*, *failed*,
    *timeout*, *cancelled*, *interrupted*, *retry wait*), pokušajem i logom. **Cancel** zaustavlja posao na
    sledećem koraku ili otkazuje čekanje na ponovni pokušaj.
  * **Daily reports**: jedan izveštaj dnevno (analiza, TRACKED, PAPER i REAL odvojeno, closing capture, poslovi,
    spoljni pozivi, šta traži pažnju). Izveštaj se ne može menjati (proverava se kontrolna suma). **Save as
    Markdown** ga čuva u folder exports.
  * Automatizacija se završava pripremljenim tiketima i izveštajima. Nikad ne postavlja opkladu.
  * **When the app is closed** (Windows): dugme **Turn on background runs** pravi zadatak u Windows Task Scheduler-u.
    Windows tada na svakih 30 minuta (može 15 do 720) pokreće aplikaciju bez prozora, ona uradi šta je na redu, pošalje
    obaveštenja i ugasi se. Važe iste provere kao u otvorenoj aplikaciji: kill switch, pauza i dnevni limit. Vidi se
    poslednji ciklus i šta je urađeno. **Turn off background runs** briše zadatak, a briše ga i deinstalacija.
    * Radi samo dok je računar upaljen, budan i dok ste prijavljeni. Ne traži administratorska prava ni lozinku.
    * Bez toga raspored radi samo dok je aplikacija otvorena. Nedovršeni settlement i izveštaj se nastave pri sledećem
      pokretanju; prekinuta analiza se ne nastavlja.
  * Obaveštenja: pripremljena analiza za pregled ili analiza bez kvalifikovanog tiketa, promena kvote, nestanak
    vrednosti, zastarele kvote na tiketu, gubitak izvora kvota, greška provajdera ili zakazanog posla, settlement, dnevni
    izveštaj, slabljenje modela i limiti rizika. Isto obaveštenje stiže najviše jednom dnevno.
* **AI Agents**: poslednji run-ovi i koraci svakog agenta (trajanje, API pozivi, upozorenja). Tu su i *ugovori*
  agenata: šta svaki sme. Samo statistički agent *Value Detection* sme da postavlja verovatnoće. LLM nikad ne
  postavlja verovatnoće.
* **Data Providers**: izvori, uključivanje i isključivanje, provera dostupnosti (1 zahtev) i API ključevi.
  Ključevi se čuvaju u Windows Credential Manager-u i nikad se ne prikazuju. Tu su i podešavanja kvote zahteva za
  The Odds API i API-Football.
* **Settings**:
  * kill switch (**STOP SYSTEM**);
  * rizik: budžet, % po tiketu (= limit po događaju), dnevni limit gubitka, Kelly frakcija; od faze 4 i limit
    izloženosti po ligi (4%) i po danu meča (6%), broj tiketa sa istim događajem (2) i broj nogu iste lige u
    jednom tiketu (2);
  * value filter i završne provere;
  * budžeti agenata (maksimalan broj API poziva i trajanje run-a);
  * AI sažeci;
  * izvori podataka (raspored automatizacije je na strani **Automation**);
  * sistem: self-test, logovi, backup/restore, folderi, provera ažuriranja.

#### Backup i vraćanje (od 0.3.0)

* Automatski backup se pravi jednom dnevno, a pre svake promene šeme baze i poseban `pre-migrate` backup. Čuva se
  14 običnih i 3 `pre-migrate` kopije. **Create backup** pravi backup odmah i prikazuje njegov SHA-256.
* Uz svaki backup je manifest: SHA-256, verzija šeme, provera integriteta i glava paper lanca (sa brojem paper
  opklada). Glava lanca se može uporediti sa *Paper Trading → Verify chain*.
* Kolona **Check**: *ok* (proveren i ispravan), *unverified* (još nije proveren u ovoj sesiji), *legacy* (stariji
  backup bez manifesta; proverava se samo SQLite integritet), *checksum mismatch* (fajl je izmenjen posle pravljenja)
  ili *damaged*. **Verify** proverava jedan backup, **Verify all** sve.
* **Restore** je onemogućen za izmenjen ili oštećen backup, a odbija se i backup iz novije verzije aplikacije i
  vraćanje dok neki posao radi (na primer pola minuta posle pokretanja, kada aplikacija sama traži mečeve): sačekaj
  nekoliko sekundi i klikni ponovo. Pre vraćanja se automatski pravi sigurnosna kopija trenutne baze, a posle vraćanja
  se primenjuju migracije. Vraćanje zamenjuje celu bazu, i audit log; samo vraćanje se upisuje u audit log.

#### Ažuriranje (od 0.3.0)

Automatskog ažuriranja nema. **Check for updates** proverava izdanja ovog GitHub repozitorijuma i nudi samo link na
njihovu stranu, sa imenima i veličinama fajlova. Koraci: preuzmite instaler i `.sha256` fajl, proverite sumu
(`Get-FileHash .\<instaler>.exe -Algorithm SHA256`), pa instalirajte preko postojeće verzije. Podaci ostaju, a pre
migracije šeme pravi se backup. Detaljno: [INSTALL.md](INSTALL.md).

## Kill switch i limiti

* **STOP SYSTEM** odmah zaustavlja analizu, automatizaciju i preporuke, uključujući run koji je u toku. Otkazuje i
  sve pozadinske poslove koji rade ili čekaju ponovni pokušaj.
* Kada se dostigne dnevni limit gubitka, nema novih predloga uloga tog dana, a gornja traka prikazuje
  upozorenje.
* Nema Martingale sistema, nema jurenja gubitaka, nema automatskih uplata ni opklada.

## Opcioni AI sažetak

U prozoru **Why?** postoji deo *AI summary*. Po defaultu je isključen. Uključuje se u **Settings → AI summaries**
i traži Anthropic API ključ na strani **Data Providers**.

* Šalje se samo već izračunato objašnjenje te selekcije: meč, tržište, kvota, procene, EV, razlozi i nazivi
  izvora. Ne šalju se nalog, ulozi, opklade ni ključevi.
* Sažetak se odbacuje ako sadrži ijedan broj kojeg nema u izračunatom objašnjenju, ili ako selekciju naziva
  sigurnom, garantovanom ili bez rizika.
* Sažetak je samo tekst. Ne menja nijednu verovatnoću, EV, ulog ni preporuku.
* Postoji dnevni limit zahteva. Sažetak koji je već napravljen ponovo se prikazuje bez novog zahteva.

## Izvozi

CSV izvozi postoje za predikcije, value bets, tikete, paper i real opklade i run-ove agenata. PDF izveštaj postoji
za analizu. U desktop aplikaciji fajlovi idu u `%APPDATA%\com.admiralbetanalyst.desktop\exports\`, a link
**Open folder** otvara taj folder.

## Kada aplikacija kaže NO BET

To nije greška. Znači da nijedna selekcija nije prošla sve provere:
* model mora imati dokazanu out-of-sample vrednost za to tržište;
* EV mora biti iznad praga posle uzimanja neizvesnosti u obzir;
* kvota mora biti dovoljno sveža;
* model ne sme previše da odstupa od tržišta.

Sa trenutnim podacima nijedan model ne pobeđuje tržište. Vidi [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).
