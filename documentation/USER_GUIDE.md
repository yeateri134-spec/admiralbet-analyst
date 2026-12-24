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

## Autopilot (od 0.5.1)

Kartica **Autopilot** je prva na strani Football Dashboard. Pokazuje šta radi samo, šta čeka i šta možete samo vi.

1. Kliknite **Start Autopilot**. Redom se preuzimaju mečevi, uči se model ako ga nema (nekoliko minuta), čitaju se AdmiralBet cene ako su povezane i pokreće
   se analiza. U Windows aplikaciji se uključuje i rad dok je aplikacija zatvorena.
2. **Connect AdmiralBet prices**: otvorite besplatan nalog na oddspapi.io, nalepite ključ i kliknite **Save and test**. Ovo ne može niko umesto vas. Cene se
   koriste samo ako test prođe. Ključ ostaje na vašem računaru.
3. Dalje sve ide po rasporedu: cene, analiza, papirne opklade, zatvarajuće cene, rezultati i dnevni izveštaj.

Autopilot **ne postavlja opklade**, ne menja nijedan prag ni limit i ne isključuje kill switch. Ako je kill switch uključen, ne može da se pokrene. Red
**Proof that the bets make money** pokazuje da li postoji dokaz. Dok piše *not proven*, nema razloga da se igra stvarnim novcem.

## Tipičan dan

1. Mečevi i cene drugih kladionica stižu sami (posao *Match discovery*). Vidite ih na strani **Today's Matches**.
2. **Market Movement → Import AdmiralBet odds**: unesite AdmiralBet kvote (CSV/JSON; šablon je na istoj strani). Bez njih
   aplikacija prikazuje prognozu i tržište, ali ne može da proceni vrednost.
   Prvo kliknite **Preview (no changes)**: ništa se ne upisuje, a dobijate spisak grešaka i upozorenja. Zatim
   **Import valid rows** upisuje samo ispravna tržišta. Odbija se tržište čije kvote zajedno daju sigurnu zaradu
   (skoro sigurno greška pri prepisivanju), nemoguće kvote (npr. 1X duža od 1), dupli redovi sa različitim kvotama i
   mečevi koji su već počeli. Opciona kolona `seen_at` je vreme kada ste kvotu videli na sajtu (podrazumevano: sada).
   Svaki uvoz ostaje u **Import history** sa SHA-256 otiskom sadržaja.
3. **RUN FULL AI ANALYSIS**: izaberite vremenski prozor (npr. 48 h) i pokrenite analizu. Panel prikazuje svakog
   agenta redom. **Stop run** prekida analizu, a delimični rezultat se odbacuje.
4. Na kraju stiže obaveštenje sa rezultatom: broj kvalifikovanih selekcija i tiketa, ili **NO BET**. Ako ponovo
   pokrenete analizu (ručno ili po rasporedu), stariji nepotvrđeni tiketi za iste mečeve dobijaju status
   **superseded**: ne rešavaju se i ne ulaze u statistiku, da se isti predlog ne bi brojao više puta. Tiket koji ste
   prihvatili ostaje.
5. **Value Research** i **Ticket Intelligence**: pregled. Dugme **Why?** objašnjava svaku selekciju: kvota, procena
   modela, EV, razlozi i izvori podataka.
6. **Pre početka mečeva sa paper opkladom ili kvalifikovanom selekcijom**: otvorite **Market Movement → Closing
   capture** i ponovo uvezite kvote u poslednjih 90 minuta pre početka. Bez toga closing linija i CLV ostaju prazni,
   pa paper strategija ne može da prođe validaciju. Paper Trading strana upozorava kada je to potrebno.
7. Ako odigrate nešto kod kladionice, upišite to ručno: **Record real bet** na tiketu ili **Record a bet I placed** u
   Performance Center-u. Posle utakmice to rešite u
   **Performance Center → Real** (*Won*, *Lost*, *Void*). Ako je tiket dobijen, a jedna noga je vraćena (push/void),
   izaberite **Won (void leg)…** i upišite kvotu koju je kladionica stvarno isplatila.

## Strane (12 fudbalskih, 4 sistemske i arhiva)

Od verzije 0.5.0 aplikacija radi samo sa fudbalom. Stare adrese (npr. `/odds`, `/lab`, `/sports/tennis`) vode na novu stranu.

### Football
* **Football Dashboard**: Autopilot, zatim četiri glavna broja, odgovor na pitanje da li postoji dokazana prednost, izvori koji ne rade i
  odvojene evidencije. Ispod je šest kartica prema poreklu podatka, i uz svaki broj piše šta tačno znači:
  * **Real**: preuzeto iz povezanog izvora i provereno. **Manual**: uneli ste vi. **Simulated**: test podaci.
  * **Historical**: završeni mečevi i prestare cene. **Unverified**: izvor nije potvrđen ili je cena u sukobu sa ostatkom ponude.
  * **What the app decided**: provereno, kvalifikovano, tiketi i rešene papirne opklade. Kvalifikovana selekcija i tiket se broje samo dok
    važe: meč nije počeo, a AdmiralBet cena je i dalje upotrebljiva i nije pala.
  * Broj mečeva **nije** broj mečeva sa AdmiralBet kvotom. Crta umesto broja znači da se ne zna, a ne da je nula.
  Ima i PDF izveštaj poslednje analize.
* **Today's Matches**: predstojeći mečevi i oni koji čekaju rezultat, sa izvorom i vremenom podataka. Rezultati uživo nisu
  povezani, i strana to kaže. Klik otvara **stranu meča**:
  * prognoza, tržište, tržišta golova (iz raspodele koju daje samo tržište), arhiva kvota i poreklo podataka;
  * *What is known about this match*: statistika, tržište, igrači, forma, raspored i javno mišljenje jedno pored drugog;
  * *Data trail*: deset koraka od preuzimanja meča do izveštaja o učinku. Svaki ima stanje, vreme, izvor i broj redova u
    bazi koji to dokazuju. *Missing* znači da podatka nema, a *nothing* da je korak urađen i da nije bilo šta da se uradi.
* **Football Predictions**: procene za mečeve koji dolaze pored tržišta, i sve proverene selekcije sa rezultatima i CSV izvozom.
* **Value Research** (ranije *Value Bets*): kartice *Qualified*, *Best singles*, *Best value*, *All evaluated (with reasons)* i
  *Prices to compare* (od koje kvote bi AdmiralBet bio iznad fer cene ostalih kladionica). Prazna lista *Qualified* je
  normalna.
  * kolona **Conservative** je donji kraj intervala nesigurnosti verovatnoće; **Cons. EV (range)** je EV na toj
    verovatnoći. Lista je sortirana po konzervativnom EV, ne po tačkastom;
  * **Evidence** je ocena dokaza: NOT VALIDATED, NOT QUALIFIED, LOW, MEDIUM ili HIGH. Ne zavisi od toga koliko je
    verovatnoća visoka, nego od toga koji dokazi postoje. Danas je svaka selekcija NOT VALIDATED;
  * dugme **7 gates** otvara sedam provera (Data quality, Model validation, Probability uncertainty, Market comparison, EV
    threshold, Freshness, Risk) i šta nedostaje. Selekcija je kvalifikovana samo kad nijedna provera ne padne.
* **Ticket Intelligence** (ranije *AI Ticket Builder*): tri odvojena režima, pojedinačne selekcije i provera vaše kombinacije.
  * **Conservative**: najviše 2 noge, samo dobro podržane selekcije. **Balanced**: do 3 noge, umeren rizik.
  * **Research**: eksperimentalne kombinacije selekcija **bez dokazane vrednosti**. Služe za merenje, nemaju predlog uloga,
    ne mogu da se prihvate ni upišu kao stvarna opklada i ne ulaze u kvalifikovane tikete.
  * Kad nijedna selekcija ne prođe, piše **NO QUALIFIED TICKET**.
  * Svaki tiket ima tabelu selekcija: verovatnoća modela i tržišta, fer kvota, AdmiralBet kvota sa statusom i vremenom, EV,
    konzervativni EV, kvalitet podataka, nesigurnost i kretanje cene. Ispod su razlozi **za** i **protiv** svake noge.
  * Prikazuju se i izmerena zavisnost, najslabija noga, isti novac na pojedinačne opklade, simulacija (100.000 pokušaja) i rizik
    velikog gubitka u nizu od 100 takvih opklada, i kad gubici dolaze zajedno.
  * **Ocena dokaza** prvo rečima kaže šta nije dokazano (`EVIDENCE INCOMPLETE: …`), pa prikazuje sedam delova i zbir. To **nije
    verovatnoća dobitka**.
  * Najviše jedna selekcija po meču. Dve noge sa istim timom se nikad ne kombinuju. Ostale noge samo
    kad je njihova zavisnost izmerena; inače se kombinacija odbija, a prikazuju se granice njene verovatnoće.
  * Predlog uloga koristi frakcioni Kelly u okviru budžeta i limita. Nikad se ne povećava posle gubitka.
  * *Why other combinations were rejected*: koliko kombinacija je razmatrano i zašto su odbijene.
  * **Check your own**: tržišna verovatnoća kombinacije koju sami izaberete, i za više selekcija istog meča. Za njih se zavisnost
    računa iz raspodele golova; ako tržište nema dovoljno cena za to, kombinacija se odbija. Rezultat nije preporuka.

### Information
* **Football Intelligence**: ista poređenja kao na strani meča, za sve mečeve. Služe da se vidi ima li razlika između modela i
  tržišta razlog koji može da se proveri. Mišljenje zajednice nikad ne podiže ocenu. Tabela **What the app knows** kaže za svaku
  vrstu informacije odakle stiže, za koliko mečeva postoji i da li je u studiji popravila cenu tržišta.
* **Injury & Lineup Intelligence**: povrede, suspenzije i postave. Pouzdanost zavisi od izvora, ne od toga koliko sigurno zvuči:
  klub, liga i objavljena postava = *confirmed*; agencija ili novine = *probable*; forum i društvene mreže = *rumour*; bez
  izvora = *unknown*. Glasina ne može da postane potvrđena, ni kad je ponovi više ljudi. Izveštaj unosite sami ili stiže
  preko API-Football uz vaš ključ. Meč bez izveštaja znači da niko ništa nije javio, a ne da su svi zdravi.
* **Betting Sources**: javne zajednice i tipsteri. Aplikacija ih **ne čita sama** (vidi [DATA_SOURCES.md](DATA_SOURCES.md)):
  tipove unosite ručno ili kao CSV. Svaki izvor je na početku **UNVERIFIED**. Meri se po svim svojim tipovima (prinos, CLV,
  interval), a tipovi upisani posle početka meča, ponovljeni i prepisani od drugog izvora se ne računaju. Klik na izvor pokazuje
  koliko je evidencija pouzdana; tu upisujete i broj tipova koji izvor sam prikazuje. *All data sources* je spisak svih
  ispitanih izvora sa cenom, pokrivenošću i licencom.
* **Market Movement** (ranije *Odds Intelligence*): cene drugih kladionica i očekivana zatvarajuća cena, AdmiralBet marže, pomaci
  i upozorenja, **Closing capture** i uvoz AdmiralBet kvota.
  * **Price quality**: koliko mečeva i cena ima svaki od šest statusa, svi nađeni problemi, i poređenje sačuvane cene sa sajtom. Sajt
    otvarate vi; aplikacija ga ne čita. Cena koju označite kao drugačiju ili povučenu više se ne koristi.
  * Pri uvozu postoji oznaka **These are test data**. Tako uvezene cene su zauvek SIMULATED i ne ulaze ni u jedan stvarni broj.
* Na strani meča tabela **Sources** poredi AdmiralBet fer verovatnoću sa konsenzusom drugih kladionica i označava razliku veću
  od 5 procentnih poena. To je znak za proveru prepisa ili mapiranja meča, a ne signal vrednosti.

### Research and tracking
* **Model Research**:
  * *Model registry*: 63 ispitana fudbalska modela sa stanjem ACTIVE, CANDIDATE ili RETIRED i razlikom prema tržištu. Nijedan
    nije MARKET-VALIDATED;
  * *Test on future matches*: zaključan test na mečevima od 24.12.2026. Prikazuje pravila i broj sakupljenih mečeva; rezultat se vidi tek
    na kontrolnoj tački (prva od 10.7.2027.), jer bi ranije gledanje potrošilo test;
  * *Features A–E*: svih 58 ogleda sa pojedinačnim podacima (snaga tima, šutevi, igrači, raspored, tržište), i neuspeli. Nijedan nije prošao;
  * *Football study 0.5.0*: devet hipoteza i šta je od njih potvrđeno;
  * *Experiments*: ogledi koji se pokreću po rasporedu ili dugmetom. Nijedan ne aktivira model;
  * *Backtests* i *Segments (corrected)*: istorijska provera i korekcija za broj testiranih segmenata;
  * *Data & training*: preuzimanje, trening i verzije modela. Verzija se aktivira samo ručno (**Promote**, uz obrazloženje).
* **Paper Trading**: tri odvojene strategije (model, cena iznad konsenzusa, cena iznad očekivane zatvarajuće cene). Opklade se
  upisuju pre početka meča u nepromenljiv ledger. Ledger je hash lanac, a pločica *Ledger integrity* prikazuje proveru tog
  lanca. Označeno je kao **Simulated · not money**.
* **Performance Center**: odvojeni delovi koji se nikad ne sabiraju.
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
      posle uspešnog testa na strani *Data Providers*. Ako se čita više kladionica, razmak je duži jer se mesečna kvota deli
      ravnomerno; na strani *Data Providers* piše **Next automatic refresh**.
    * *Results and statistics* (na 24 h): rezultati iz kojih fudbalski model uči.
    * *Analysis* (na 4 h, samo ako se nešto promenilo).
    * *Results and settlement* (na 6 h; preuzima rezultate samo kad neki meč čeka rešenje).
    * *Odds and event monitoring* (na 15 min; samo lokalne provere): closing capture, nestanak vrednosti, pomaci cena,
      zastarele cene na tiketima, gubitak izvora kvota, limit izloženosti i dnevni limit gubitka.
    * *Provider checks* (na 24 h; samo provajderi koje ste uključili sa ključem).
    * *Research Lab* (na 7 dana ako ima novih mečeva; rezultati su na strani *Model Research*): nikad ne aktivira model.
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
* **Other sports (archive)**: tenis, košarka i ostali sportovi se više ne analiziraju i ne preporučuju. Sve što je ranije
  sačuvano ostalo je u bazi i vidi se ovde.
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
* **Šta vraćanje ne briše (0.5.2):** rezultat budućeg testa ostaje, da se isti test ne bi ocenjivao dvaput. Ako backup nema neke
  papirne opklade, poruka kaže koliko ih fali, i isto piše na *Paper Trading*. Dok fale, evidencija ne može da prođe proveru. Vraća ih
  sigurnosna kopija napravljena pre vraćanja.

#### Ažuriranje (od 0.5.3)

Aplikacija sama proverava da li postoji nova verzija. Kada je ima, na vrhu ekrana piše *Version … is available*. Kliknite
**Update now**: aplikacija preuzme fajl, proveri potpis, napravi rezervnu kopiju, zatvori se, instalira novu verziju i ponovo
se otvori. Podaci ostaju. **Later** sakriva poruku do sledećeg pokretanja. Bez klika se ništa ne instalira. Ako ažuriranje ne
uspe, poruka kaže zašto, a stara verzija nastavlja da radi. Detaljno: [INSTALL.md](INSTALL.md), tačka 7.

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

CSV izvozi postoje za predikcije, vrednosne selekcije, tikete, paper i real opklade i run-ove agenata. PDF izveštaj postoji
za analizu. U desktop aplikaciji fajlovi idu u `%APPDATA%\com.admiralbetanalyst.desktop\exports\`, a link
**Open folder** otvara taj folder.

## Kada aplikacija kaže NO BET

To nije greška. Znači da nijedna selekcija nije prošla sve provere:
* model mora imati dokazanu out-of-sample vrednost za to tržište;
* EV mora biti iznad praga posle uzimanja neizvesnosti u obzir;
* kvota mora biti dovoljno sveža;
* model ne sme previše da odstupa od tržišta.

Sa trenutnim podacima nijedan model ne pobeđuje tržište. Vidi [KNOWN_LIMITATIONS.md](KNOWN_LIMITATIONS.md).
