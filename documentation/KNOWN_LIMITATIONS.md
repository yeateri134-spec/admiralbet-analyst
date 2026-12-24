# Poznata ograničenja (stanje 24.12.2026, verzija 0.5.4)

Ovaj spisak je deo isporuke. Ništa sa ovog spiska nije prikazano kao završeno u aplikaciji.

## Rezultati i prednost

1. **Nema dokazane prednosti nad tržištem.**
   * Fudbal: 9.918 out-of-sample utakmica, 8 liga. Model je dobro kalibrisan, ali lošiji od Bet365 cena.
     Pošteni (nested) 1X2 log loss je 0.9907 prema 0.9723. Ranije prijavljeni 0.9887 je bio izbor modela na istim
     sezonama na kojima je meren (selekciona pristrasnost, ispravljeno u fazi 1).
   * Težina modela u odnosu na tržište je 0, a njen 95% CI ne isključuje 0.
   * Walk-forward backtest sa podrazumevanim filterom zato **ne postavlja nijednu opkladu**.
   * U 29 manje efikasnih liga posle Holm korekcije nema nijedne lige sa prednošću.
   * Zato je očekivani rezultat analize **NO BET**.
2. **Nema istorijskih AdmiralBet kvota.** Backtest koristi Bet365 i Pinnacle cene kao zamenu. AdmiralBet marža
   **nije izmerena**, jer nijedna njihova cena nije sačuvana. Ako je veća, stvarno stanje je lošije od backtesta.
3. **Paper trading tek treba da skupi uzorak.** Status je „NOT VALIDATED“ dok ne važi sve: ≥ 500 rešenih opklada,
   pozitivan CLV (pokriven na ≥ 80% opklada), yield sa 95% CI iznad nule, bez koncentracije u jednoj ligi, stabilno
   kroz vreme i bolje od tržišnog benchmarka. Ispod 30 stavki aplikacija prikazuje „Insufficient Data“. Do tada je
   svaki predlog uloga označen kao EXPERIMENTAL.
   Uzorak se skuplja sporo: na istorijskim cenama je jedna kladionica po pravilu „iznad proseka ostalih“ davala obično oko 56 opklada
   po sezoni u 22 lige. Za 500 opklada to su godine, ne nedelje. Prag zbog toga nije spušten.
3a. **Tri odvojene evidencije.** TRACKED (praćene predikcije, nije novac), PAPER (simulirane opklade) i REAL
   (korisnikove opklade) se nikad ne sabiraju. Backtest je četvrta, odvojena evidencija.
   * Tabela `predictions` (TRACKED) predstavlja poslednje pre-match stanje. Od faze 2 svako stanje koje se razlikuje
     od prethodnog dopisuje se u `prediction_history`, koju okidači štite od izmene i brisanja. Vreme i kvota prve
     kvalifikacije ne mogu se prepisati, a rešena predikcija je zamrznuta. TRACKED metrike i dalje koriste poslednje
     pre-match stanje; odluka u trenutku kvalifikacije je u istoriji i u paper ledgeru.
3b. **CLV traži stvarnu closing cenu.** Cena važi kao closing samo ako je viđena najviše 90 min pre početka.
   AdmiralBet kvote se unose ručno, pa to zavisi od korisnika: **Market Movement → Closing capture** pokazuje
   kojim mečevima treba ponovni uvoz. Kad automatski izvor prođe test, aplikacija sama čita te cene. Bez toga CLV ostaje prazan, pa paper validacija ne može da prođe.

3c. **Studija 0.5.0 nije našla model koji donosi novac.** Od 63 ispitana fudbalska modela nijedan nije MARKET-VALIDATED.
   * Modeli koji ne vide tržišnu cenu lošiji su od nje u obe faze.
   * Očekivana zatvarajuća cena je malo bolja prognoza od cene pre meča, ali objašnjava samo oko 0,5% kretanja. Prinos
     papirnih pravila je pozitivan, a interval sadrži nulu.
   * Podaci su iz jednog izvora i kvote nisu AdmiralBet. Kontekst (postave, vrednost ekipa) postoji samo za 11 prvih liga i do jula
     2026.
   * **Budući test još nema rezultat.** Prva ocena je u julu 2027. Na prvoj tački je mala šansa da se dokaže i prednost koja
     stvarno postoji (`FUTURE_HOLDOUT_PROTOCOL.md`, odeljak 8). Test ne proverava AdmiralBet kvote ni model koji aplikacija sama obučava.
   * Računar mora bar jednom nedeljno da ima uključenu aplikaciju ili pozadinski rad. Propuštena nedelja nije problem, jer se skida ceo
     fajl sezone. Problem nastaje samo ako izvor prestane da objavljuje fajlove.
   * **Nijedna od 32 pojedinačne osobine nije dodala dokazanu vrednost ceni** (`QUANT_RESEARCH_A_E.md`). Za xG bez penala, velike
     šanse, prekide, povrede sa datumom, putovanje i prve objavljene kvote nema podataka, pa nisu ni ispitani.
3d. **Research tiketi nisu predlozi.** Prikazuju se samo da bi se merili i nemaju ulog. Najčešće imaju negativan EV posle ispravki.
3e. **Ocena dokaza tiketa nije verovatnoća.** Težine sedam delova su izabrane, nisu naučene iz podataka. Visok zbir ne zamenjuje deo
    koji ima 0 poena, zato rečenica o dokazima stoji ispred broja.

## Podaci i izvori

4. **Automatske AdmiralBet kvote su potvrđene jednom, ne i kroz duži rad.** 24.12.2026. test ugovora je prošao sa pravim ključem i vlasnik je
   uporedio uzorak sa sajtom. Nije provereno kako se izvor ponaša danima, ni čitanje drugih kladionica pravim ključem (ono je testirano
   simuliranim odgovorima). Na novoj instalaciji piše `ADMIRALBET AUTOMATED FEED UNAVAILABLE` dok test ne prođe sa njenim ključem.
   * Spisak u dokumentaciji izvora nije dokaz. I kad test prođe, samo vi možete uporediti uzorak sa sajtom.
   * Uvoz proverava zbir kvota, nemoguće kvote, konflikte i duplikate. Pogrešno prepisana kvota koja izgleda verovatno
     (npr. 2.10 umesto 2.01) ne može se otkriti bez drugog izvora.
   * Sajt admiralbet.rs se ne čita: uslovi zabranjuju automatizovane alate.
5. **Besplatna kvota je mala.** 250 zahteva mesečno je oko 8 dnevno: dovoljno za nekoliko osvežavanja dnevno i cene pred
   početak mečeva sa otvorenom papirnom opkladom, ne i za praćenje svakog pomaka. Pomaci između dva čitanja se ne vide.
   * Sa četiri druge kladionice i osam liga osvežavanje je moguće oko svakih 37 sati. Između dva osvežavanja AdmiralBet cene zastare i
     tada ne učestvuju u predlozima ni u papirnim opkladama.
5a. **Automatski se nalaze samo fudbalski mečevi**, i to kad football-data.co.uk objavi kolo (oko dva puta nedeljno).
   Drugi sportovi se od 0.5.0 ne analiziraju.
5b. **Konsenzus drugih kladionica može biti star nekoliko dana**, jer potiče iz tog fajla. Vreme cene piše uz njega.
   Konsenzus stariji od 24 h može da obori selekciju, ali se ne računa kao potvrda.
6. **The Odds API** daje samo konsenzus drugih kladionica, bez AdmiralBet-a. Koristi se kao referentna provera
   koja može samo da poništi selekciju, nikad da je kvalifikuje. Nije testiran sa pravim ključem; konektor je
   testiran simuliranim HTTP odgovorima.
7. **API-Football povrede** zavise od paketa koji korisnik plati. Povrede samo šalju selekciju na ručnu proveru i ne
   ulaze u model. Ni ovaj konektor nije testiran sa pravim ključem.
5c. **football-data.co.uk dozvoljava samo privatnu upotrebu.** Izričito isključuje komercijalne proizvode i
   proizvode za treniranje sa automatskim programima. To je jedini povezani izvor rezultata i kvota drugih kladionica. Za
   javnu ili komercijalnu upotrebu aplikacije treba dozvola ili drugi, licencirani izvor.
8. **Nema rezultata uživo.** *Today's Matches* prikazuje samo vremenski status mečeva, uz izvor i vreme podataka, i to jasno
   navodi.
9. **Pravi xG postoji samo od sezone 2026/27, u 18 od 22 lige.** Prikazuje se u formi tima, a ne ulazi u model: jedna sezona je premalo
   za dokaz. xG bez penala, velike šanse i prekidi nemaju besplatan izvor sa jasnim uslovima.
9a. **Povrede, suspenzije i postave zavise od vas ili od vašeg ključa.** Bez API-Football ključa unose se ručno. Meč bez izveštaja
   znači da ništa nije javljeno, a ne da su svi igrači spremni. Studija nije dokazala da ti podaci popravljaju tržišnu cenu, pa
   ne menjaju verovatnoću.
9b. **Zajednice tipstera se ne čitaju automatski.** Telegram i Discord to zabranjuju, Reddit traži odobrenje, a Blogabet, Tipstrr i
   Forebet su odbili zahtev, pa im uslovi nisu pročitani. Tipovi se unose ručno ili kao CSV, i kvalitet izvora zavisi od toga da unesete
   **sve** njegove tipove. Potpunost se može proveriti samo ako izvor prikazuje ukupan broj tipova. Tip na tržištu koje aplikacija nema
   (korneri, hendikep) ne može da se upiše, pa takav izvor ostaje UNVERIFIED. Trenutno nema nijednog unetog izvora.
9c. **Prepisani tipovi se prepoznaju samo među izvorima koje ste uneli.** Tip prepisan sa mesta koje niste uneli izgleda kao
   nezavisan. Vreme objave upisujete vi, pa je tačno koliko i vaš unos.
9d. **Vremenska prognoza i motivacija nisu ulaz.** Vreme nije ispitano u ovoj studiji, a motivacija se ne može pouzdano izmeriti.
9e. **Raspored i umor se računaju samo iz mečeva u bazi.** Kup i evropske utakmice nisu u povezanom izvoru, pa odmor može biti kraći
   nego što piše. Takav meč možete da unesete ručno (*Injury & Lineup Intelligence → Add news about a team*); glasina se ne računa.
9f. **Promene trenera i vesti stižu samo ručnim unosom.** Prazno polje ne znači da promene nije bilo.
10. **Tenis** (od 0.5.0 van upotrebe; ovo važi za sačuvane podatke):
    * validiran je na Sackmann arhivi (57.564 OOS meča, log loss 0.617, ECE 0.027; ponovljeno i nezavisno
      provereno u fazi 7), ali ta arhiva nema kvote, pa tenis ne daje preporuke;
    * poređenje sa Pinnacle cenom iz tennis-data.co.uk zove se `edge_vs_pinnacle`, a ne CLV, jer izvor ne kaže
      kada je cena zabeležena (faza 7, M10);
    * izmene iz faze 1 (nested kalibracija, kapija značajnosti, prag dokaza n ≥ 500) pokrivene su testovima, ali
      tenis backtest sa kvotama nije ponovljen jer lokalno nema tennis-data.co.uk fajlova;
    * tennis-data.co.uk blokira pristup iz cloud mreža i to se ne zaobilazi;
    * Sackmann arhiva se završava u junu 2026 i ima licencu CC BY-NC-SA (samo nekomercijalno);
    * studija od 22.12.2026. pokazuje da servis i riter, rang, umor, protivnici i forma poboljšavaju Elo prognozu, ali
      to **nije** uvedeno u aktivni model: nema svežih servis statistika ni kvota za proveru prema tržištu.

## Modeli i tržišta

11. **Košarka i ostali sportovi su van upotrebe od 0.5.0.** Stari podaci su sačuvani i vide se u arhivi.
12. **Kombinacije istog meča** se samo proveravaju (*Check your own*), nikad ne predlažu. Provera koristi raspodelu golova iz
    tržišnih cena. Bez potpunih cena 1X2 i O/U 2,5 (tri kladionice ili objavljen tržišni prosek) nema računa.
13. **Nemodelovana tržišta**:
    * korneri, kartoni, prvo poluvreme, golovi tima, igrači.

    Aplikacija ih ne nudi kao procene.
13a. **Zavisnost nogu u tiketu je izmerena samo za fudbal: 1X2, dupla šansa i O/U 2,5, mečevi do 7 dana razmaka** (42.037 mečeva,
     intervali oko 0).
    * Za BTTS, druge O/U linije i veći razmak nema merenja, pa se takve noge **ne kombinuju**. Od 0.5.2 se nezavisnost nikad ne
      pretpostavlja, ni u režimu Research.
    * Meri se povezanost po parovima. Za tri noge se zajednička verovatnoća dobija iz parova (Gaussova kopula); posebna zavisnost tri
      meča odjednom nije merena.
    * Merenje koristi closing cene Pinnacle/Bet365 kao „tačnu“ verovatnoću. Zavisnost koju ni tržište ne vidi
      (npr. vreme) ulazi u reziduale; zavisnost koju tržište već uračunava ne ulazi.
    * Greška samog modela nije isto što i zavisnost mečeva: ako model precenjuje sve domaćine, sve noge greše zajedno. To pokriva samo
      konzervativna verovatnoća.
13d. **Limiti izloženosti računaju i otvorene tikete iz ranijih run-ova (od 22.12.2026).** Tiket sačuvan u starijoj
    verziji nema zapisan udeo uloga, pa se računa kao najveći dozvoljeni po tiketu. Stvarne opklade unete bez tiketa ne
    ulaze u limit lige i dana; njih pokriva RiskManager (budžet, dnevni limit gubitka, kill switch).
13e. **Ocene MEDIUM i HIGH danas nisu dostižne.** Nijedno tržište nema validiranu težinu modela, pa je svaka
    selekcija NOT VALIDATED; HIGH traži i validiranu paper strategiju (≥ 500 rešenih opklada i ostali uslovi). To je
    ispravno stanje, ne greška.
13f. **Interval nesigurnosti ne pokriva sve.** Uključuje CI težine modela i raspon tri de-vig metode, ali ne i grešku
    samog modela unutar te težine, pogrešno prepisanu kvotu ili informacije koje model nema (povrede, sastavi).
    Replay na 12.881 stvarnom meču je urađen na Bet365 cenama, ne AdmiralBet cenama.
13b. **De-vig izbor je potvrđen na Bet365/Pinnacle cenama, ne na AdmiralBet cenama** (istorija AdmiralBet kvota ne
    postoji). Ako AdmiralBet raspoređuje maržu drugačije, fer cena može biti pristrasna.
13c. **Isplata tiketa sa push nogom:** sistem je računa iz kvota nogu; za stvarnu opkladu korisnik unosi kvotu koju je
    kladionica stvarno isplatila („Won (void leg)…“). Tiketi iz verzija pre faze 3 nemaju kvote nogu, pa im je
    isplatna kvota posle push-a nepoznata (prazno), ne procenjena.
14. LightGBM, CatBoost i ansambli su testirani samo u istraživanju. U studiji 0.5.0 su bolji od starog modela, ali lošiji od
    tržišta, pa nisu u aplikaciji. Neuronske mreže nisu testirane. Provera slabljenja modela postoji samo za fudbal
    i samo za 1X2. Za tenis je nema: nema dostupnih novih kvota sa kojima bi se model uporedio.
14h. **Zakazani eksperimenti se izvršavaju u istom procesu kao i aplikacija.** Traju od pola minuta do nekoliko minuta.
    Stranice tada mogu sporije da odgovaraju. Eksperiment prekinut zatvaranjem aplikacije se ne nastavlja, nego se
    pokreće ponovo kada dođe na red. Isto važi u pozadinskom ciklusu, koji traje najviše 110 minuta.

## Automatizacija (faza 5)

14a. **Rad u pozadini nije rad 24/7.** Kada je uključen (*Automation → When the app is closed*, podrazumevano isključeno),
    Windows Task Scheduler pokreće aplikaciju bez prozora na svakih 30 minuta (15 do 720). Radi samo dok je računar
    upaljen, budan i dok ste prijavljeni u Windows. Ne budi računar. Kad je isključen, raspored radi samo dok je
    aplikacija otvorena.
    * Posle gašenja ili spavanja sledeće pokretanje radi ono što je tada na redu. Propušteni slotovi se ne ponavljaju
      jedan po jedan. Propušteni dnevni izveštaj za raniji dan se ne pravi naknadno.
    * Kvota koja nije pročitana pre početka meča ne može da se pročita kasnije: za taj meč nema closing cene ni CLV-a.
    * Bez interneta se rade samo lokalni poslovi. Preuzimanja se ponove do tri puta, pa opet u sledećem slotu.
    * Aplikacija ima prednost: ako je otvorite dok pozadinski ciklus radi, ciklus prekida svoj posao i gasi se, a posao
      preuzima aplikacija. Otvaranje tada može da traje nekoliko sekundi duže (najviše 45).
    * Nedovršeni settlement i dnevni izveštaj se nastavljaju pri sledećem pokretanju; prekinuta analiza ostaje
      „interrupted“ i radi se ponovo kada dođe na red.
14b. **Praćenje kvota je samo lokalno.** Automatsko osvežavanje AdmiralBet kvota nije moguće (nema dozvoljenog
    automatskog izvora) bez korisnikovog OddsPapi ključa i položenog contract testa. Posao „Odds and event monitoring“ samo podseća kada treba ručno uvesti cene (closing capture),
    javlja nestanak vrednosti posle uvoza i pomake na praćenim selekcijama.
14c. **Prekid posla je kooperativan.** Python nit ne može da se ubije: posao se zaustavlja na sledećem koraku. Ako
    visi u mrežnom pozivu, staje tek posle timeout-a tog poziva; red je već zatvoren kao `timeout`/`cancelled`, a kasni
    rezultat se odbacuje.
14d. **Dnevni limit spoljnih poziva važi za zakazane poslove.** Ručna pokretanja se broje, ali ih limit ne blokira
    (njih ograničavaju limiti po run-u i po provajderu).
14e. **Automatizacija trenira samo kandidate.** Aktivaciju potvrđuje vlasnik, uz obrazloženje (pravilo: nijedan model ne
    postaje produkcioni samo zbog dobrog backtesta, i parametri se ne menjaju na osnovu nekoliko tiketa).
14f. **Zamena starijih predloga.** Stariji nepotvrđeni tiket postaje „superseded“ samo ako je nova analiza ponovo
    procenila sve njegove mečeve, a nijedan ne počinje za manje od 10 minuta. Ostali stari predlozi ostaju i rešavaju
    se normalno.
14g. **Desktop pop-up obaveštenja:** do faze 6 nisu radila u desktop aplikaciji, jer je Tauri ACL odbijao komandu sa
    dashboard-a (ispravljeno u 0.3.0). Na virtuelnoj Windows mašini obaveštenje, i iz otvorene aplikacije i iz pozadinskog
    ciklusa, stiže u Windows (vidi se u istoriji obaveštenja). Da se pojavljuje na ekranu nije viđeno, jer ta mašina ne crta
    nijedno obaveštenje, ni kontrolno iz samog Windows-a.

## AI (LLM)

15. **LLM se ne koristi za verovatnoće.** Jedina LLM funkcija je opcioni tekstualni sažetak u prozoru *Why?*.
    * Po defaultu je isključen.
    * Ima dnevni limit.
    * Sažetak se odbacuje ako sadrži broj kojeg nema u izračunatom objašnjenju.
16. **AI sažetak nije proveren sa pravim Anthropic ključem.**
    * Proveren je jediničnim testovima sa lažnim klijentom.
    * Proveren je i stvarnim pozivom bez važećeg ključa: API je odbio ključ i aplikacija je to ispravno prikazala.
    * Uspešan sažetak sa pravim ključem nije viđen.
17. **Ne postoji autonomni „istraživački“ LLM agent** koji sam pretražuje web ili vesti. Agenti u analizi su
    deterministički kod sa ugovorima, rokovima i budžetima.

## Desktop aplikacija

18. **Instaler nije potpisan** (nema Authenticode sertifikata). Windows SmartScreen upozorava pri instalaciji.
    Proverite SHA-256 sumu (INSTALL.md). Potpisivanje traži sertifikat koji vlasnik projekta mora da obezbedi.
19. **Ažuriranje (od 0.5.3).** Aplikacija sama nalazi novu verziju i instalira je posle klika (INSTALL.md, tačka 7). Ograničenja:
    * Verzije pre 0.5.3 to nemaju, pa se 0.5.3 instalira ručno.
    * Potpis ažuriranja dokazuje da je fajl iz ovog projekta. Nije isto što i Windows sertifikat (stavka 18), pa SmartScreen i dalje
      upozorava kad se instaler ručno preuzme.
    * Ako se izgubi ključ za potpis, instalirane aplikacije ne mogu da prihvate novu verziju i sledeća se instalira ručno.
    * Povratka na stariju verziju iz aplikacije nema. Baza iz novije verzije sa novijom šemom ne može da se koristi u starijoj.
    * Radi samo na Windows-u.
20. **Fizičko testiranje na Windows računaru nije urađeno.** Windows build se proverava samo u CI-ju (GitHub Actions,
    `windows-latest`) skriptom `desktop/scripts/windows-qa.ps1`, posle svakog build-a (rezultati: TESTING_REPORT): nadogradnja
    sa prethodne verzije, instalacija, WebView2 smoke test instalirane aplikacije (sve strane, CSP, token, ACL), zatvaranje,
    prinudno gašenje, neuspelo pokretanje, deinstalacija, ponovna instalacija. Druga skripta,
    `desktop/scripts/windows-user-test.ps1`, na novoj virtuelnoj mašini bez WebView2 prolazi korake korisnika
    klikanjem: čarobnjak instalacije, Start meni, Credential Manager, backup, analiza, deinstalacija
    (TESTING_REPORT 0g). SmartScreen upozorenje je tu viđeno; obaveštenje na ekranu nije (14g). Aplikacija se ne proglašava spremnom za produkciju dok sve to ne prođe na
    fizičkom računaru sa Windows 10/11.
21. **Zaustavljanje run-a** čeka do 5 s. Ako se agent ne zaustavi na vreme, run se označava kao prekinut, a rezultat
    se odbacuje. Od faze 6 nit koja je prekoračila rok ne može da menja stanje run-a, a svaki njen sledeći pristup bazi
    se odbija. **SQL naredba koja je već počela se ipak završi** (npr. upis preuzetih kvota sa oznakom izvora).
22. Normalno zatvaranje, prinudno gašenje i neuspelo pokretanje provereni su na Linux build-u (Xvfb) i u Windows CI-ju
    (instalirana aplikacija, i klikanjem na novoj virtuelnoj mašini). Na fizičkom Windows računaru nisu.
22a. **Izolacija stanja agenata (M3) ima cenu:** jedna duboka kopija kandidata po koraku, izmereno 28 ms za 500,
    93 ms za 2.000 i 241 ms za 5.000 kandidata. Za današnji obim (desetine do stotine) zanemarljivo.
22b. **Backup:** stariji backup-ovi (pre 0.3.0) i model artefakti nemaju zabeležen SHA-256. Prikazuju se kao
    „legacy“ / „unverified (legacy)“: proverava se samo integritet SQLite fajla. Glava paper lanca u manifestu služi za
    poređenje, ali nije spoljno sidro: ko menja fajlove može promeniti i manifest.
22c. **Vraćanje backup-a zamenjuje celu bazu, i audit log.** Pre vraćanja se automatski pravi sigurnosna kopija
    trenutne baze, a samo vraćanje se upisuje u audit log vraćene baze. Vraćanje se odbija dok neki posao radi.

## Bezbednost

23. Backend sluša samo na 127.0.0.1 i traži token koji se pravi pri svakom pokretanju. Ključevi su u OS
    credential store-u. Lozinke kladionice se ne prihvataju.
    * Ostali lokalni procesi istog korisnika mogu da čitaju bazu u `%APPDATA%`. To je uobičajeno za desktop
      aplikacije.
    * Baza nije šifrovana.
    * Upis, provera i brisanje ključa provereni su i u pravom Windows Credential Manager-u, na virtuelnoj mašini i
      sa izmišljenim ključem. 11 zaključanih fajlova WebView2 profila tom prilikom nije pročitano.
24. Audit zavisnosti (21.12.2026, faza 6; ponovljen u fazi 7 sa istim rezultatom):
    * `npm audit` (frontend i desktop): 0 ranjivosti;
    * `pip-audit -r backend/requirements.txt`: 0 ranjivosti;
    * `cargo audit` (437 paketa): 0 ranjivosti i 3 upozorenja „unmaintained“ (zbus_names, zvariant, zvariant_derive),
      koja dolaze sa Linux D-Bus zavisnostima Tauri-ja. Ispravka još ne postoji.
24a. **CSP i zaglavlja (faza 6).** API i UI šalju strogu CSP (samo `'self'`, bez inline koda) i `nosniff`,
    `no-referrer`, `X-Frame-Options: DENY`, COOP/CORP, Permissions-Policy; `/api` odgovori se ne keširaju. Ekran
    učitavanja ima sopstvenu CSP u `tauri.conf.json`. CSP nije `null` nigde. Logovi uklanjaju vrednosti ključeva i
    tokena, i u traceback-u.
24b. **QA prekidač za WebView2 udaljeno debagovanje.** Ako onaj ko pokreće aplikaciju postavi
    `ABA_WEBVIEW_REMOTE_DEBUGGING_PORT=<port>` (samo broj ≥ 1024, samo Windows), WebView2 otvara CDP port na
    127.0.0.1, a to se upisuje u `desktop.log`. Na taj port može da se poveže svaki lokalni proces. Prekidač postoji
    samo za QA skriptu instalera: aplikacija i instaler ga nikad ne postavljaju. To je isti prekidač koji WebView2 inače
    nudi svojom promenljivom `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS`; ona ovde ne deluje, jer Tauri (wry) zadaje
    sopstvene argumente.
24c. **Šema API-ja (faza 7).** `/docs` i `/redoc` ne postoje; OpenAPI šema je na `/api/openapi.json` i u desktop
    režimu traži token kao i ostatak API-ja. Host zaglavlje se proverava na svakoj putanji, i za statičke fajlove.
24d. **Keš istraživačkih studija (faza 7).** Uz svaki fajl keša čuva se SHA-256, a fajl bez sume ili sa pogrešnom
    sumom se ne učitava. Keš napravljen pre faze 7 zato se ne koristi: deo de-vig studije „gate effect“ se tada ne
    pokreće, a izveštaj navodi razlog i komandu `python -m app.research.football_lab rates --name main8` za ponovno
    pravljenje. Odluka o de-vig metodi od keša ne zavisi.
25. **Audit trag:** izmene podešavanja, ručna aktivacija modela i ispravke korisničkih opklada upisuju se u
    `audit_log`, koji okidači štite od izmene i brisanja kroz aplikaciju. Ko ima pristup fajlu baze može ga
    menjati; spoljno sidrenje lanca još nije urađeno.
26. **Nepromenljivost u bazi.** Okidači štite paper ledger, rešenja, audit log, import log, istoriju predikcija i
    zabeležene kvote od izmene i brisanja kroz aplikaciju. Ko može direktno da menja fajl baze može ih zaobići
    (npr. brisanjem okidača); to se otkriva samo za paper ledger, preko hash lanca.
27. **Kvalitet kvota (0.5.2).**
    * Referentne cene sa football-data.co.uk nemaju vreme po ceni. Zna se samo kad je fajl objavljen, a cene su skupljene ranije.
      Prikazana starost je zato najmanja moguća, ne tačna.
    * Isti meč pod sasvim različitim imenima („Crvena zvezda“ i „Red Star Belgrade“) prepoznaje se samo preko spiska alijasa ili
      preko povezivanja sa istorijom rezultata. Prag sličnosti 0,70 izmeren je na 530.920 parova različitih stvarnih mečeva istog
      dana i pogrešno je spojio jedan par.
    * Zamenjene strane i cena daleko od tržišta mogu da se uoče samo kad za meč postoje cene najmanje tri druge kladionice.
    * Status MANUAL znači da ste cenu uneli vi. Aplikacija ne može da proveri da li je dobro prepisana, osim preko navedenih provera.
    * Meč uvezen kao test podatak vidi se u listama sa oznakom SIMULATED, ali se ne broji. Automatska analiza se ne pokreće samo zbog
      test mečeva.
    * „Kvalifikovana, još važi“ se proverava pri svakom otvaranju table prema poslednjoj sačuvanoj ceni. Ako cenu niste osvežili, aplikacija
      ne zna da je na sajtu već promenjena.
    * Ako je isti meč upisan dvaput, a opklada je vezana za jedan zapis dok nove cene stižu na drugi, zatvarajuća cena te opklade može da
      izostane. Tada nema CLV-a; nikad se ne izmišlja.
28. **Vraćanje backupa (0.5.2).** Vraća celu bazu na staro stanje. Ostaju samo rezultati budućeg testa i spisak papirnih opklada kojih u
    backupu nema. Ko ručno obriše ili izmeni samu datoteku baze, može da zaobiđe i to.
