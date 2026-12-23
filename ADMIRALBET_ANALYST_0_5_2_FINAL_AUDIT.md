# AdmiralBet Analyst 0.5.2 — završni izveštaj

Datum: 23.12.2026. Grana: `claude/quant-052-1798024611`. Polazna verzija: 0.5.1 (commit `3b2c953`).

**Odgovor na glavno pitanje: ne postoji dokaz da aplikacija ima prednost nad tržištem.** Ispravan rezultat danas je NO BET. Verzija 0.5.2 to ne
menja. Ona uklanja greške koje bi mogle da naprave *lažnu* prednost kad stignu stvarne AdmiralBet kvote, i uvodi test koji prednost može da dokaže
ili ospori na mečevima koji još nisu odigrani.

| Pitanje | Stanje |
|---|---|
| Implementirano | faze 1–9 iz direktive; izuzeci su u tački 11, stavke 1, 2, 7 i 8 |
| Pokriveno testovima | 625 automatskih testova, od toga 147 novih |
| Provereno stvarnim podacima | istraživanje na 111.169 mečeva, preuzimanje i analiza sa football-data.co.uk |
| Provereno samo simulacijom | svaki put kojim AdmiralBet kvota ulazi u aplikaciju, i sva tri konektora sa ključem |
| Statistički potvrđeno | **ništa** |
| Spremno za produkciju | **ne** (`documentation/RELEASE_CHECKLIST.md`, sekcija 6) |

## 1. Najvažnije pronađene greške

Potpun spisak sa ponovljenim primerima je u `V052_FORENSIC_AUDIT.md` (V1–V23, D1–D5).

| # | Greška | Šta je mogla da izazove |
|---|---|---|
| V1 | starost cene je merena za ceo meč, ne za svako tržište | predlog na ceni koje više nema |
| V2 | kvote iz različitih trenutaka spajane su u jedno tržište | lažni EV; ponovljen primer daje +10,9% i nijedna kapija ne pada |
| V3 | isti meč pod dva imena brojan je kao dva | dve opklade na jedan meč, dve noge istog meča na tiketu |
| V4, V11 | MARKET-VALIDATED se dobijao na starim, mnogo puta gledanim mečevima | model bez pravog dokaza dobija oznaku |
| V5 | noge različitih mečeva smatrane su nezavisnim bez merenja | pogrešna verovatnoća tiketa |
| V6 | cena posle stvarnog početka meča mogla je da postane zatvarajuća | lažno dobar CLV |
| V8 | stara cena iz The Odds API dobijala je vreme preuzimanja | stara cena izgleda sveže |
| V9, V10 | cena nije imala status ni poreklo; stare i test cene su brojane kao stvarne | pogrešni brojevi na tabli |
| V12 | papirna evidencija je proveravana posle svake opklade | bez ikakve prednosti prošla bi u 12,6% slučajeva |
| V13 | H10 je koristio Pinnacle cene i posle upozorenja izvora | rezultat na nepouzdanim cenama |
| V14 | prepisan tip je mogao da važi za original | izvor izgleda bolje nego što jeste |
| faza 8 | test cene su ulazile u prosečnu maržu i evidenciju učinka | ista tabla meša test i stvarno |
| faza 9 | vraćanje starog backupa brisalo je ocenu budućeg testa i papirne opklade, bez traga | drugi pokušaj na „jednokratnom“ testu |
| faza 9 | isti meč upisan dvaput mogao je dvaput da uđe u evidenciju učinka | dupli uzorak |

## 2. Šta je ispravljeno

**Svi nalazi V1–V23 i D1–D5, i sve što je nađeno usput.** Uz svaki postoji test, uključujući i one koji pokušavaju da prekrše pravilo.

- Svaka cena ima jedan status: VERIFIED, MANUAL, UNVERIFIED, STALE, SIMULATED ili MISSING. U predlog ulaze samo prva dva, i to sveža.
- Cene jednog tržišta moraju biti viđene u razmaku do 30 minuta. Inače tržište nema fer verovatnoću.
- Oznaka MARKET-VALIDATED traži prolaz zaključanog budućeg testa, za tačno tu verziju modela i to tržište.
- Papirna evidencija se ocenjuje samo na 500, 1.000, 2.000 i 4.000 opklada. Lažni prolaz bez prednosti je pao sa 12,6% na 0,5% (simulacija, 4.000 ponavljanja).
- Restore više ne briše rezultat budućeg testa. Ako papirne opklade posle njega nedostaju, to piše i evidencija ne može da prođe proveru dok se ne vrate.

Nijedan prag nije spušten, nijedna zaštita nije uklonjena, i stara baza i rezultati su sačuvani.

## 3. Nova funkcionalnost

| Oblast | Šta je novo |
|---|---|
| Kvote | modul ODDS_DATA_QUALITY, kartica *Price quality*, poređenje sačuvane cene sa sajtom (gledate vi, aplikacija ne čita sajt) |
| Budući test | protokol `holdout-1`, 11 hipoteza, zaključani modeli sa SHA-256, kartica *Test on future matches* |
| Istraživanje | 58 ogleda A–E u kartici *Features A–E*, i neuspeli |
| H10 | forenzička analiza `H10_FORENSIC_ANALYSIS.md` |
| Tiketi | merenje zavisnosti i za različite dane, ocena dokaza iz sedam delova, provera vaše kombinacije, NO QUALIFIED TICKET |
| Informacije | potpuna evidencija izvora i tipstera, treneri i vesti uz nivo pouzdanosti, pravi xG u prikazu forme |
| Kontrolna tabla | 21 broj u šest grupa prema poreklu, svaki sa definicijom |
| Zaštita dokaza | restore čuva rezultat budućeg testa i beleži opklade koje nedostaju |

## 4. Stvarno povezani izvori

| Izvor | Šta daje | Provereno stvarnim podacima |
|---|---|---|
| football-data.co.uk | rezultati, statistika, xG od 2026/27 (18 od 22 lige), cene drugih kladionica za predstojeće mečeve | **da** |
| ručni unos i CSV | AdmiralBet kvote, povrede, vesti, tipovi | mehanizam da; do sada nije uneta nijedna stvarna AdmiralBet kvota |
| transfermarkt-datasets | sastavi i treneri do jula 2026. | da, samo za istraživanje |

football-data.co.uk dozvoljava **samo privatnu upotrebu**.

## 5. Simulirani i nepotvrđeni izvori

| Izvor | Stanje |
|---|---|
| OddsPapi (`admiralbet.rs`) | konektor postoji; **nikad nije proveren pravim ključem**. Ne zna se da li stvarno daje AdmiralBet Srbija kvote |
| API-Football | isto; povrede i sastavi |
| The Odds API | isto; nema AdmiralBet Srbija |
| Telegram, Discord, Reddit, sajtovi sa tipovima | samo ručni unos; automatsko čitanje nije dozvoljeno ili uslovi nisu potvrđeni |

Testovi konektora koriste simulirane odgovore. Oni dokazuju kako se aplikacija ponaša, ne da servis radi. **Stvarnih AdmiralBet kvota u bazi: 0.**

## 6. Rezultati modela

111.169 stvarnih mečeva, 22 lige. Log loss za 1X2, manji je bolji:

| Prognoza | Log loss |
|---|---|
| Dixon-Coles | 1,0213 |
| Najbolji ansambl bez cene | 1,0094 |
| **Tržište pre meča** | **0,9975** |
| **Zatvarajuća cena** | **0,9940** |

Ispitana su 63 modela. Ti rezultati nisu menjani niti drugačije protumačeni.

Novo u 0.5.2 je 58 ogleda sa pojedinačnim podacima, po protokolu upisanom pre pokretanja:

- **Nijedan podatak nije dokazano popravio tržišnu cenu u obe faze**: ni snaga tima, ni xG iz šuteva, ni sastavi, ni povrede, ni odmor, ni neslaganje kladionica.
- Izmešani podaci nisu prošli nijednom, a kontrola za koju se zna da nosi informaciju jeste. Dakle, sam postupak radi.
- Vrlo mala korist nije isključena. Najmanja razlika koju test vidi je 0,0004–0,0020, zavisno od podatka.
- Pravi xG postoji samo za jednu sezonu, pa se o njemu još ne može ništa zaključiti.

Detalji: `QUANT_RESEARCH_A_E.md`.

## 7. Poređenje sa tržištem

- Bez cene, svaki model je lošiji od tržišta.
- Uz cenu, najbolja ispravka (razlike među kladionicama) popravlja prognozu za oko 0,0002. To je mnogo manje od marže kladionice i **nije dalo zaradu**.
- Modela sa oznakom MARKET-VALIDATED: **0**. Oznaku može da donese samo budući test.

**Budući test:** zaključan 23.12.2026, broji mečeve od 24.12.2026. Prva ocena je najranije 10.7.2027. i traži najmanje 3.000 mečeva. Do tada aplikacija
prikazuje samo broj sakupljenih mečeva, jer bi gledanje rezultata potrošilo test. Šansa da se tako mala prednost dokaže već na prvoj tački je
oko 3%, a do treće (2029) oko 48%. Detalji: `FUTURE_HOLDOUT_PROTOCOL.md`.

## 8. H10

**Status ostaje NOT VALIDATED.** Pravilo i granica kvote 5,00 nisu menjani.

| Varijanta | Otkrivanje | Potvrda |
|---|---|---|
| A: prosek ostalih | +0,5% | −1,1% |
| B: Pinnacle | +2,7% | −0,9% |
| C: oba | +8,4% | −2,9% |

- CLV je bio pozitivan najviše zato što je jedna kladionica imala zastarelu ili neusklađenu cenu. Do početka meča se ona vraćala ka tržištu, a tržište nije išlo ka njoj.
- U potvrdi 41–56% CLV-a dolazi iz cena koje su više od najviše cene na tržištu u istom fajlu.
- Polovina opklada varijante C u otkrivanju je sa jedne kladionice, koje od 2024/25. više nema u podacima.
- Kvote preko 7 gube u obe faze. To je uočeno na već gledanim podacima, pa nije pretvoreno u novi filter.

„Nije potvrđeno“ ne znači „dokazano je da ne radi“. Detalji: `H10_FORENSIC_ANALYSIS.md`.

## 9. Ticket Engine

- **Kvalifikovanih tiketa danas: 0.** Bez dokazanog modela i stvarnih AdmiralBet kvota tako i treba da bude. Piše NO QUALIFIED TICKET.
- Zavisnost je izmerena na stvarnim rezultatima: 7.468.298 parova iz različitih liga u razmaku 1–7 dana i 1.308.419 istog dana. Praktično je nula. Najveća
  je −0,0076, kad isti tim igra dva puta.
- Kombinacija bez merenja se odbija u svim režimima. Merenje može samo da smanji verovatnoću tiketa, nikad da je poveća.
- Zajednička verovatnoća se računa tačno, a Monte Carlo je samo prikaz raspona ishoda. Test proverava da se slažu.
- Nezavisnost ne daje prednost. Ako svaka noga ima negativan EV, tiket ima još gori.

## 10. Rezultati testova

| Provera | Rezultat |
|---|---|
| Backend testovi, Linux | **625 prošlo, 0 palo** (23 dela paralelno); u 0.5.1 ih je bilo 478 |
| Backend testovi, Windows | **625 prošlo, 0 palo** (run [51339416787](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51339416787), commit `d5a10e2`) |
| Instaler na Windows-u | **45 od 45 provera**; nadogradnja 0.5.1 → 0.5.2 čuva podatke (baza v12 → v15) |
| Klik-provera instalirane aplikacije | **39 prošlo, 0 palo, 1 nije izvršena** (obaveštenje na ekranu: ta virtuelna mašina ga ne crta) |
| Autopilot u instaliranoj aplikaciji, stvarna preuzimanja | prvi krug za 3,7 minuta, rezultat NO BET |
| Instaler | `AdmiralBet Analyst_0.5.2_x64-setup.exe`, SHA-256 `d5355af57d5b7126c9302daedb41f8eb8915ca7174507efe45f4cd105d3a77e8`, nije potpisan |
| `pyflakes`, `tsc`, build frontenda | bez grešaka |
| Samoprovera aplikacije | prolazi; zaključani modeli daju ista predviđanja kao na dan zaključavanja |
| Pravi OddsPapi, API-Football i The Odds API | **nije testirano**, nema ključeva |
| Fizički Windows računar | **nije testirano** |

Testovi koji namerno pokušavaju da prekrše pravilo:

| Pravilo | Test |
|---|---|
| zastarela kvota nije aktuelna, simulirana nije stvarna | `test_every_status_from_entry_to_ticket`, `test_simulated_prices_never_become_real` |
| model bez validacije ne postaje MARKET-VALIDATED | `test_a_backtest_alone_never_validates_a_model`, `test_an_old_market_validated_record_is_shown_as_not_validated` |
| potvrdni podaci ne utiču na izbor modela | `test_results_of_the_confirmation_period_change_no_choice` |
| dupliran meč ne povećava broj opklada | `test_a_match_stored_twice_gives_one_paper_bet_and_one_ticket_leg`, `test_a_match_stored_twice_counts_once_in_the_tracked_record` |
| povezane selekcije nisu nezavisne bez dokaza | `test_nothing_is_combined_without_a_measurement_in_any_mode` |
| budući test se ocenjuje jednom | `test_no_result_before_the_checkpoint_and_only_one_after_it`, `test_an_older_backup_gives_no_second_try_of_the_future_test` |
| buduće informacije ne ulaze u prognozu | `test_later_results_do_not_change_an_earlier_prediction`, `test_no_rating_or_form_value_uses_the_same_day_or_later` |
| papirna opklada ne nestaje neprimećeno | `test_bets_missing_after_a_restore_are_named_and_stop_the_validation` |

## 11. Preostali rizici

1. **Nema AdmiralBet kvota.** Bez njih se ne može ni postaviti pravo pitanje: da li je cena koju vi vidite bolja od poštene. Potreban je vaš OddsPapi ključ ili ručni unos.
2. **OddsPapi možda ne daje AdmiralBet Srbija.** To se zna tek posle testa sa vašim ključem.
3. **Dokaz je spor.** Papirna provera traži 500 rešenih opklada, a budući test ima ocene 2027, 2028. i 2029.
4. **AdmiralBet marža nije izmerena.** Ako je veća nego kod kladionica iz istraživanja, stvarno stanje je teže od prikazanog.
5. **Ručno unetu cenu** aplikacija ne može da uporedi sa sajtom. Samo nalazi protivrečnosti.
6. **Vreme cena** iz football-data.co.uk se ne zna tačno, samo vreme objave fajla.
7. **Povrede i sastavi** nemaju automatski izvor bez vašeg API-Football ključa.
8. **Putovanje (D6)** nije ispitano, jer nema koordinata stadiona. Wikidata je odbijala zahteve, a drugi sajt ima zaštitu od automatskog čitanja koju ne zaobilazimo.
   Nisu ispitani ni xG bez penala, velike šanse, prekidi (osim preko kornera), povrede sa datumom i prve objavljene kvote: nema izvora.
9. **Instaler nije potpisan** i nije proban na fizičkom računaru, samo na virtuelnom Windows-u.
10. **Licenca podataka** dozvoljava samo privatnu upotrebu.

## 12. Da li postoji dokaz o prednosti nad tržištem?

**Ne.**

- Nijedan od 63 modela nije dokazano bolji od tržišta uz zaradu.
- Nijedan od 58 novih ogleda nije prošao.
- H10 nije potvrđen.
- Budući test još nema nijedan rezultat.
- Papirnih opklada na stvarnim AdmiralBet kvotama: 0 od potrebnih 500.

Zato aplikacija danas ne treba da predlaže opklade, i ne predlaže ih. Ako se to ikad promeni, razlog će biti prolaz unapred zaključanog testa, a ne bolji
izgled ili blaži prag.
