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
| **RUN FULL AI ANALYSIS** | Pokreće ceo lanac agenata (vidi niže). Otvara panel sa napretkom i dugmetom **Stop run**. |

## Tipičan dan

1. **Odds Intelligence → Import AdmiralBet odds**: uvezite današnje kvote (CSV/JSON; šablon je na istoj strani).
2. **RUN FULL AI ANALYSIS**: izaberite vremenski prozor (npr. 48 h) i pokrenite analizu. Panel prikazuje svakog
   agenta redom. **Stop run** prekida analizu, a delimični rezultat se odbacuje.
3. Na kraju stiže obaveštenje sa rezultatom: broj kvalifikovanih selekcija i tiketa, ili **NO BET**.
4. **Value Bets** i **AI Ticket Builder**: pregled. Dugme **Why?** objašnjava svaku selekciju: kvota, procena
   modela, EV, razlozi i izvori podataka.
5. Ako odigrate nešto kod kladionice, upišite to ručno: **Record real bet** na tiketu ili **Record a bet I placed** u
   Performance Center-u. Posle utakmice to rešite u
   **Performance Center → Real**.

## Strane (18)

### Overview
* **Dashboard**: sažetak poslednje analize, broj kvalifikovanih selekcija, upozorenja, status modela i podataka.
  Ima i PDF izveštaj poslednjeg run-a.
* **Live Sports**: događaji u toku, uskoro i oni koji čekaju rezultat, iz vaše baze. **Rezultati uživo nisu
  povezani.** Strana to otvoreno kaže i ne izmišlja rezultate.

### Sports
* **Football / Tennis Intelligence**: događaji po sportu, stanje modela i dokaz iz backtesta po tržištu.
* **Basketball Intelligence**: eksperimentalno. Model nije validiran i ne daje preporuke.
* **Other Sports**: prikazuje ponudu, uz oznaku **INSUFFICIENT MODEL DATA**. Za ove sportove ne postoji
  model, pa nema ni procena.

### Analysis
* **AI Predictions**: sve procene, sa filterima po sportu, statusu i kvalifikaciji. Ima CSV izvoz i **Why?** po
  redu.
* **Value Bets**: kartice *Qualified*, *Best singles*, *Best value* i *All evaluated*. Prazna lista *Qualified* je
  normalna.
* **AI Ticket Builder**: profili *Conservative*, *Balanced*, *Higher risk*, *Best singles* i *Best value*.
  Kontrola korelacije dozvoljava najviše jednu selekciju po događaju po tiketu i ograničava izloženost po
  događaju. Predlog uloga koristi frakcioni Kelly, ograničen budžetom i limitima. Ulog se nikad ne povećava
  posle gubitka. Tiket možete prihvatiti ili odbiti, upisati kao odigran, izvesti u CSV ili PDF.
* **Match Research**: pretraga događaja, sačuvani mečevi (☆ Save) i detaljna analiza meča: tržišta,
  objašnjenja i poreklo svakog podatka (izvor, vreme preuzimanja, validacija).
* **Odds Intelligence**: marže po tržištu, kretanje kvota, upozorenja kada vrednost nestane i uvoz AdmiralBet
  kvota.

### Research
* **Quantitative Research Lab**:
  * *Backtests*: walk-forward izveštaji (log loss u odnosu na tržište, kalibracija, CLV, ROI i yield sa CI).
  * *Discovery*: segmenti sa korekcijom za višestruko testiranje (Benjamini-Hochberg q i Bonferroni). Segment
    bez značajnosti posle korekcije nije prednost.
* **Model Intelligence**: skupovi podataka (preuzimanje), trening (football / tennis), rešavanje završenih
  događaja i verzije modela. Verzija se aktivira samo ručno (**Promote**, uz potvrdu), nikad automatski posle
  nekoliko tiketa.

### Tracking
* **Paper Trading**: svaka kvalifikovana selekcija se pre početka utakmice upisuje u nepromenljiv ledger. Ledger
  je hash lanac, a pločica *Ledger integrity* prikazuje proveru tog lanca. Rešava se automatski. Označeno je kao
  **Simulated · not money**.
* **Performance Center**: četiri odvojena dela.
  * **Real**: samo opklade koje ste vi upisali.
  * **Paper**: simulacija.
  * **Backtest**: istorijska provera.
  * **Tracked**: kalibracija i obrasci grešaka svih procena.

  Ispod 30 rešenih stavki prikazuje se **Insufficient Data**. Tvrdnja o profitabilnosti traži najmanje 500
  opklada i 95% CI iznad nule.

### System
* **AI Agents**: poslednji run-ovi i koraci svakog agenta (trajanje, API pozivi, upozorenja). Tu su i *ugovori*
  agenata: šta svaki sme. Samo statistički agent *Value Detection* sme da postavlja verovatnoće. LLM nikad ne
  postavlja verovatnoće.
* **Data Providers**: izvori, uključivanje i isključivanje, provera dostupnosti (1 zahtev) i API ključevi.
  Ključevi se čuvaju u Windows Credential Manager-u i nikad se ne prikazuju. Tu su i podešavanja kvote zahteva za
  The Odds API i API-Football.
* **Settings**:
  * kill switch (**STOP SYSTEM**);
  * rizik: budžet, % po tiketu, dnevni limit gubitka, Kelly frakcija;
  * value filter i završne provere;
  * budžeti agenata (maksimalan broj API poziva i trajanje run-a);
  * AI sažeci;
  * automatizacija;
  * sistem: self-test, logovi, backup/restore, folderi, provera ažuriranja.

## Kill switch i limiti

* **STOP SYSTEM** odmah zaustavlja analizu, automatizaciju i preporuke, uključujući run koji je u toku.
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
