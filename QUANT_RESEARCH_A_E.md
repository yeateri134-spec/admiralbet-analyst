# Istraživanje A–E: da li nešto dodaje vrednost preko tržišne cene

## 1. Protokol, zapisan 23.12.2026. pre pokretanja

**Pitanje za svaku osobinu:** da li cena tržišta, ispravljena tom osobinom, bolje predviđa ishod od same cene, na mečevima koje model nije video?

**Ograničenje koje važi za sve rezultate:** sezone 2021/22–2026/27 su već gledane u ranijim studijama. Zato ni najbolji mogući rezultat ovde nije potvrda. Osobina koja prođe postaje **kandidat za nov zaključan budući test** i ne ulazi u predloge.

### Pravila

| Deo | Pravilo |
|---|---|
| Podaci | isti skup kao 0.5.0: 111.169 mečeva, 22 lige; za sastave, trenere i evropske mečeve 11 prvih liga do jula 2026. |
| Polazna tačka | tržišna verovatnoća bez marže (`power`); model može samo da je ispravi, bez slobodnog člana |
| Šta je bilo poznato | osobine poznate pre dana meča porede se sa cenom pre meča. Sastav je poznat oko sat pre početka, pa se poredi sa **zatvarajućom** Pinnacle cenom |
| Učenje | sezona se predviđa modelom iz ranijih sezona; jačina ispravke se bira na poslednjoj sezoni učenja |
| Otkrivanje | 2014/15–2020/21 (za podatke koji počinju 2013/14: od 2015/16) |
| Potvrda | 2021/22–2026/27 (sastavi do 2024/25, jer Pinnacle cena posle 23.07.2025. nije pouzdana) |
| Mera | razlika log loss-a po meču; interval bootstrap po nedeljama |
| Više testova | Holm unutar svakog eksperimenta, preko svih osobina i oba tržišta |
| Prolaz | Holm-korigovano p < 0,05 u otkrivanju **i** u potvrdi |
| Tržišta | 1X2 i više/manje 2,5 (E samo 1X2) |
| Kontrole | po jedna izmešana (besmislena) osobina u svakom eksperimentu; u E i pozitivna kontrola: kretanje cene prema ceni pre meča, koje mora da prođe |
| Uz svaki rezultat | dobitak na podacima za učenje, da se vidi koliko trening vara; najmanja razlika koju test može da otkrije (80% snage); smer povezanosti osobine sa greškom tržišta u obe faze |

### Osobine

| Oznaka | Osobina | Kako se računa |
|---|---|---|
| A1 | snaga napada | rejting postignutih golova, osvežava se posle svakog meča |
| A2 | snaga odbrane | isto, primljeni golovi |
| A3 | prednost domaćeg terena tima | razlika Elo rejtinga sa i bez posebnog domaćeg i gostujućeg dela |
| A4 | učinak prema jačini protivnika | golovi iznad i ispod očekivanih, poslednjih 5 mečeva |
| A5 | jačina rasporeda | prosečan Elo poslednjih 8 protivnika |
| A6 | prelazak u drugu ligu | ušao iz niže ili ispao iz više lige, prvih 10 kola |
| A7 | promena trenera | manje od 5 mečeva sa novim trenerom (11 liga) |
| B1 | xG i xGA | rejting stvorenih i dozvoljenih šansi iz šuteva (procena, nije pravi xG) |
| B2 | pravi xG | samo 2026/27, 18 liga; razlika između rejtinga sa pravim i procenjenim xG |
| B4 | kvalitet šuta | procenjeni xG po šutu, za i protiv, poslednjih 10 mečeva |
| B6 | prekidi | samo posredno, preko kornera |
| B7 | golman | primljeni golovi prema očekivanim iz šuteva u okvir, poslednjih 10 mečeva |
| B8 | golovi minus xG | poslednjih 10 mečeva |
| C1 | potvrđen sastav | vrednost prvih 11 prema uobičajenoj |
| C2 | izostanci | udeo vrednosti standardnih igrača kojih nije bilo na prošlom meču (zamena za povrede) |
| C3 | suspenzije | standardni igrači isključeni na prošlom ligaškom meču |
| C4 | nema prvog golmana | golman sa najviše startova nije u sastavu |
| C5 | nema ključnih napadača | udeo golova i asistencija igrača kojih nema u sastavu |
| C6 | rotacija | udeo promena u sastavu, više od uobičajenog |
| C7 | važnost igrača | izostanci ponderisani brojem startova i vrednošću |
| D1 | dani odmora | svi mečevi, i kupovi i Evropa (11 liga) |
| D2–D4 | mečevi u 7, 14 i 30 dana | isto |
| D5 | evropski meč | odigran najviše 4 dana ranije |
| D7 | gust raspored | odmor do 3 dana protiv rivala koji ima 5 ili više |
| D8 | rizik rotacije | koliko tim obično menja sastav kad ima do 4 dana odmora |
| E3 | konsenzus | prosek prema jednoj kladionici; Pinnacle prema proseku |
| E4 | neslaganje kladionica | rasipanje cena puta jačina favorita |
| E5 | kretanje cene | promena od cene pre meča do zatvarajuće, prema zatvarajućoj |
| E6 | nagla promena | isto, samo za pomak veći od 0,10 (logaritamski) |
| E7 | najbolja prema prosečnoj ceni | odnos najviše i prosečne cene po ishodu |

### Za šta nema podataka

| Tražena osobina | Zašto |
|---|---|
| B3 xG bez penala, B5 velike šanse, B6 prekidi | nijedan od naših izvora ih nema |
| povrede sa datumom | otvoreni skup ima samo ko je igrao; C2 je zamena, a ne spisak povreda |
| D6 putovanje | potrebne su koordinate stadiona, kojih nema u podacima |
| E1 početne kvote | izvor daje jednu cenu pre meča i zatvarajuću, a ne prvu objavljenu |

Rezultati se dodaju ispod posle pokretanja. Ovaj deo se posle toga ne menja.

## 2. Dopuna protokola, zapisana 23.12.2026. posle pisanja koda, a pre pokretanja

Do ovog trenutka proveren je samo sadržaj osobina (broj mečeva, prosek, rasipanje). Nijedna osobina nije upoređena sa ishodima.

- Kod je `app/research/quant/experiments.py` i `lineup_features.py`, testovi su `tests/test_quant_experiments.py`.
- Osobina ulazi kao razlika domaćin–gost i kao zbir. Izuzeci su A3 (jedan broj), A6 (dve razlike i dva zbira) i osobine E (po ishodu).
- Zatvarajuća cena za više/manje postoji tek od 2019/20. C1, C4, C5 i C6 na tom tržištu zato imaju **samo fazu potvrde** i ne mogu da prođu. Poredi se sa prosečnom zatvarajućom cenom.
- Osobine koje koriste Pinnacle cenu imaju potvrdu do 2024/25.
- C i D imaju podatke do 2025/26, jer se otvoreni skup više ne osvežava.
- E3 su dva testa (Bet365 prema proseku, Pinnacle prema proseku). Bootstrap ima 4.000 ponavljanja.
- „Najmanja razlika koju test može da otkrije” je računata za prvi Holm korak i za slučaj da je jačina osobine tačno poznata. Stvarna granica je zato nešto viša.
- B2 je samo opisno: učenje do 31.10.2026, provera od 01.11.2026. Nema druge sezone, pa ne može da prođe.
- D5 koristi samo već odigran evropski meč. Naredni evropski meč je izostavljen, jer raspored u skupu nije sačuvan kakav je bio tog dana.
- Suspenzija znači crveni karton ili dva žuta na prošlom ligaškom meču. Zabrane zbog zbira žutih kartona nisu obuhvaćene.

## 2b. Druga dopuna protokola: D6 putovanje, zapisana 23.12.2026. pre preuzimanja podataka

Rezultati ostalih osobina su tada već bili objavljeni. D6 u njima nije bio, jer nije bilo koordinata stadiona. Sva pravila iz odeljaka 1 i 2 važe i ovde, uz sledeće:

- **Podatak:** koordinate domaćeg stadiona kluba sa Wikidata (licenca CC0). Stadion se ne traži na osnovu rezultata ili kvota.
- **Osobina:** jedan broj, `log(1 + km)`, gde je km vazdušna udaljenost od stadiona gosta do stadiona domaćina. Drugi oblici (kilometri bez logaritma, granice, posebne lige) se neće isprobavati.
- **Hipoteza:** što je put gosta duži, to je domaćin jači nego što cena kaže. Test je isti kao za ostale osobine i prihvata oba smera.
- **Spajanje klubova:** po imenu, u okviru zemlje. Ime koje se ne spoji jednoznačno ostaje bez podatka. Spajanje se pregleda ručno **pre** poređenja sa ishodima i posle toga se ne menja.
- **Više stadiona:** uzima se onaj bez datuma završetka; ako ih ostane više, najnoviji. Klub koji se selio ima sadašnju adresu i za ranije sezone. Selidbe su najčešće u istom gradu.
- **Faze:** otkrivanje 2014/15–2020/21, potvrda 2021/22–2026/27, sve lige koje imaju podatak. Tržišta: 1X2 i 2,5 gola. Cena: prosečna cena pre meča.
- **Više testova:** Holm preko cele grupe D, sada 16 testova umesto 14. Raniji redovi se ne menjaju.
- **Kontrola:** ista osobina izmešana među mečevima iste sezone ne sme da prođe.

**Izmena izvora, zapisana 23.12.2026. pre preuzimanja podataka.** Wikidata je odbijala sve zahteve sa servera na kom se radi (odgovor 429, i posle sat vremena), pa odatle nije pročitan nijedan podatak. Koristi se javni spisak stadiona sa www.doogal.co.uk. On pokriva samo Englesku i Škotsku, pa se D6 ispituje na 9 liga (E0–E3, EC, SC0–SC3), a ne na svih 22. Umesto pravila o više stadiona važi: jedan red spiska po klubu. Sve ostalo iz ove dopune ostaje isto.

**Ishod, 23.12.2026: D6 nije ispitan.** Drugi sajt automatskom čitanju postavlja proveru da je posetilac čovek (Cloudflare), a takva zaštita se ne zaobilazi. Nijedna koordinata nije preuzeta i nijedan rezultat za D6 ne postoji. Pravila iznad važe ako podatak jednom stigne na dozvoljen način. Broj testova u grupi D ostaje 14.

## 3. Rezultati

Pokrenuto 23.12.2026. na zapisanom protokolu, bez izmene posle gledanja rezultata. Broj je promena log loss-a po meču kad se osobina doda ceni: **negativan je bolje od tržišta**. „Prošlo” znači p < 0,05 posle Holm korekcije.

### Zaključak

**Nijedna osobina nije prošla obe faze. Nijedna ne ulazi u predloge i nijedna nije kandidat za nov budući test.**

- **Test radi.** Izmešane osobine nisu prošle nijednom. Kretanje cene prema ranijoj ceni prošlo je obe faze (−0,00285 i −0,00358), dakle postupak vidi stvarnu informaciju kad postoji.
- **Neslaganje kladionica (E4)** je prošlo samo potvrdu. U otkrivanju je razlika bila nula, a pravilo traži obe faze, pa se ne računa.
- **Izostanci (C2 i C7)** imaju isti smer u obe faze: tržište malo precenjuje tim sa više izostanaka. U potvrdi je razlika oko −0,00025, ali u otkrivanju nula, i ništa ne prolazi korekciju. To je oko 14 puta manje od onoga što sama cena nauči od objave do početka meča.
- **Potvrđen sastav (C1, C4–C6)** nije dodao ništa merljivo zatvarajućoj ceni na 1X2. To se slaže sa tim da ga je tržište do početka meča već ugradilo. Na 2,5 gola je C1 malo bolji (p 0,024), ali postoji samo jedna faza i ne prolazi korekciju.
- **Golovi minus xG (B8)** na 2,5 gola su najbliži ponovljenom rezultatu: −0,00010 i −0,00012 (p 0,025 i 0,045). Ni to ne prolazi korekciju za 10 testova, a razlika je premala da bi pokrila maržu.
- **Kretanje cene (E5, E6)** nije dodalo ništa merljivo zatvarajućoj ceni. Vredi samo onome ko ga zna unapred.
- **Trening vara.** Na podacima iz kojih uči svaka osobina izgleda korisno. Od 54 testa sa obe faze, u narednoj fazi je 28 postalo gubitak ili nula, a samo 11 je zadržalo više od pola dobitka.

### Šta ovo ne dokazuje

Mala korist ispod praga merenja nije isključena. Prag je oko 0,0004–0,0007 za A, B i E, a oko 0,0012–0,0020 za C i D, koji imaju manje mečeva. Ispitan je i samo jednostavan oblik veze, svaka osobina posebno. Kombinacije i stabla odlučivanja ispitani su u verziji 0.5.0 (H9) i takođe nisu pobedili tržište.

### A. Snaga tima

| Osobina | Tržište | Otkrivanje | Potvrda | Ishod |
|---|---|---|---|---|
| A1 snaga napada | 1X2 | −0,00003 (p 0,354) | +0,00002 (p 0,872) | nije dokazano |
| kontrola: izmešane vrednosti | 1X2 | +0,00001 (p 0,633) | −0,00001 (p 0,341) | nije prošla, kako treba |
| A2 snaga odbrane | 1X2 | +0,00006 (p 0,877) | −0,00001 (p 0,409) | nije dokazano |
| A3 prednost domaćeg terena tima | 1X2 | +0,00003 (p 0,935) | +0,00000 (p 0,542) | nije dokazano |
| A4 učinak prema protivniku | 1X2 | +0,00007 (p 0,946) | −0,00000 (p 0,431) | nije dokazano |
| A5 jačina rasporeda | 1X2 | +0,00001 (p 0,619) | +0,00003 (p 0,832) | nije dokazano |
| A6 prelazak u drugu ligu | 1X2 | +0,00001 (p 0,620) | −0,00001 (p 0,350) | nije dokazano |
| A7 nov trener | 1X2 | +0,00001 (p 0,559) | +0,00005 (p 0,901) | nije dokazano |
| A1 snaga napada | 2,5 gola | +0,00002 (p 0,813) | −0,00002 (p 0,160) | nije dokazano |
| kontrola: izmešane vrednosti | 2,5 gola | +0,00005 (p 0,996) | +0,00001 (p 0,899) | nije prošla, kako treba |
| A2 snaga odbrane | 2,5 gola | −0,00001 (p 0,456) | +0,00000 (p 0,512) | nije dokazano |
| A3 prednost domaćeg terena tima | 2,5 gola | +0,00001 (p 0,698) | +0,00000 (p 0,646) | nije dokazano |
| A4 učinak prema protivniku | 2,5 gola | −0,00002 (p 0,246) | −0,00002 (p 0,208) | nije dokazano |
| A5 jačina rasporeda | 2,5 gola | +0,00004 (p 0,834) | +0,00001 (p 0,662) | nije dokazano |
| A6 prelazak u drugu ligu | 2,5 gola | +0,00003 (p 0,918) | −0,00000 (p 0,465) | nije dokazano |
| A7 nov trener | 2,5 gola | +0,00007 (p 0,781) | +0,00007 (p 0,835) | nije dokazano |

Test može da otkrije razliku od 0,0005 do 0,0015, zavisno od broja mečeva.

### B. xG i šutevi

| Osobina | Tržište | Otkrivanje | Potvrda | Ishod |
|---|---|---|---|---|
| B1 xG i xGA iz šuteva | 1X2 | +0,00006 (p 0,806) | −0,00006 (p 0,084) | nije dokazano |
| kontrola: izmešane vrednosti | 1X2 | +0,00005 (p 0,861) | +0,00000 (p 0,573) | nije prošla, kako treba |
| B4 kvalitet šuta | 1X2 | +0,00000 (p 0,565) | −0,00001 (p 0,318) | nije dokazano |
| B6 korneri | 1X2 | +0,00003 (p 0,645) | −0,00015 (p 0,044) | nije dokazano |
| B7 golman | 1X2 | −0,00003 (p 0,315) | −0,00000 (p 0,477) | nije dokazano |
| B8 golovi minus xG | 1X2 | −0,00006 (p 0,201) | −0,00011 (p 0,079) | nije dokazano |
| B1 xG i xGA iz šuteva | 2,5 gola | +0,00007 (p 0,858) | −0,00004 (p 0,141) | nije dokazano |
| kontrola: izmešane vrednosti | 2,5 gola | +0,00002 (p 0,887) | +0,00000 (p 0,674) | nije prošla, kako treba |
| B4 kvalitet šuta | 2,5 gola | +0,00002 (p 0,682) | +0,00002 (p 0,842) | nije dokazano |
| B6 korneri | 2,5 gola | +0,00001 (p 0,547) | −0,00001 (p 0,419) | nije dokazano |
| B7 golman | 2,5 gola | +0,00000 (p 0,493) | −0,00016 (p 0,008) | nije dokazano |
| B8 golovi minus xG | 2,5 gola | −0,00010 (p 0,025) | −0,00012 (p 0,045) | nije dokazano |

Test može da otkrije razliku od 0,0005 do 0,0006, zavisno od broja mečeva.

### C. Sastavi i izostanci

| Osobina | Tržište | Otkrivanje | Potvrda | Ishod |
|---|---|---|---|---|
| C2 izostanci | 1X2 | +0,00000 (p 0,516) | −0,00024 (p 0,027) | nije dokazano |
| kontrola: izmešane vrednosti | 1X2 | +0,00003 (p 0,751) | −0,00003 (p 0,219) | nije prošla, kako treba |
| C3 suspenzije | 1X2 | +0,00000 (p 0,557) | +0,00006 (p 0,907) | nije dokazano |
| C7 važnost igrača | 1X2 | +0,00002 (p 0,695) | −0,00026 (p 0,031) | nije dokazano |
| C2 izostanci | 2,5 gola | +0,00008 (p 0,749) | +0,00004 (p 0,915) | nije dokazano |
| kontrola: izmešane vrednosti | 2,5 gola | +0,00008 (p 0,936) | +0,00002 (p 0,736) | nije prošla, kako treba |
| C3 suspenzije | 2,5 gola | +0,00000 (p 0,537) | +0,00001 (p 0,625) | nije dokazano |
| C7 važnost igrača | 2,5 gola | +0,00002 (p 0,618) | +0,00001 (p 0,666) | nije dokazano |
| C1 vrednost sastava | 1X2 | +0,00003 (p 0,622) | −0,00013 (p 0,184) | nije dokazano |
| kontrola: izmešane vrednosti | 1X2 | +0,00007 (p 0,871) | +0,00008 (p 0,750) | nije prošla, kako treba |
| C4 nema prvog golmana | 1X2 | +0,00006 (p 0,881) | −0,00002 (p 0,335) | nije dokazano |
| C5 nema ključnih napadača | 1X2 | +0,00000 (p 1,000) | −0,00002 (p 0,362) | nije dokazano |
| C6 rotacija | 1X2 | +0,00027 (p 0,998) | +0,00006 (p 0,896) | nije dokazano |
| C1 vrednost sastava | 2,5 gola | nema podataka | −0,00023 (p 0,024) | samo jedna faza, ne može da prođe |
| kontrola: izmešane vrednosti | 2,5 gola | nema podataka | +0,00022 (p 0,996) | nije prošla, kako treba |
| C4 nema prvog golmana | 2,5 gola | nema podataka | −0,00002 (p 0,388) | samo jedna faza, ne može da prođe |
| C5 nema ključnih napadača | 2,5 gola | nema podataka | +0,00002 (p 0,831) | samo jedna faza, ne može da prođe |
| C6 rotacija | 2,5 gola | nema podataka | −0,00004 (p 0,129) | samo jedna faza, ne može da prođe |

Test može da otkrije razliku od 0,0012 do 0,0020, zavisno od broja mečeva.

### D. Raspored

| Osobina | Tržište | Otkrivanje | Potvrda | Ishod |
|---|---|---|---|---|
| D1 dani odmora | 1X2 | +0,00013 (p 0,819) | −0,00027 (p 0,029) | nije dokazano |
| kontrola: izmešane vrednosti | 1X2 | +0,00002 (p 0,763) | +0,00010 (p 0,975) | nije prošla, kako treba |
| D2 mečevi u 7 dana | 1X2 | +0,00001 (p 0,530) | −0,00011 (p 0,116) | nije dokazano |
| D3 mečevi u 14 dana | 1X2 | +0,00004 (p 0,627) | −0,00013 (p 0,136) | nije dokazano |
| D4 mečevi u 30 dana | 1X2 | −0,00001 (p 0,442) | −0,00006 (p 0,246) | nije dokazano |
| D5 evropski meč | 1X2 | +0,00006 (p 0,819) | +0,00007 (p 0,967) | nije dokazano |
| D7 gust raspored | 1X2 | +0,00010 (p 0,891) | +0,00003 (p 0,769) | nije dokazano |
| D8 rizik rotacije | 1X2 | +0,00006 (p 0,709) | +0,00022 (p 0,993) | nije dokazano |
| D1 dani odmora | 2,5 gola | +0,00015 (p 0,932) | +0,00000 (p 1,000) | nije dokazano |
| kontrola: izmešane vrednosti | 2,5 gola | −0,00000 (p 0,476) | +0,00003 (p 0,896) | nije prošla, kako treba |
| D2 mečevi u 7 dana | 2,5 gola | +0,00012 (p 0,803) | +0,00011 (p 0,938) | nije dokazano |
| D3 mečevi u 14 dana | 2,5 gola | +0,00011 (p 0,877) | +0,00000 (p 0,510) | nije dokazano |
| D4 mečevi u 30 dana | 2,5 gola | +0,00001 (p 0,578) | +0,00001 (p 0,590) | nije dokazano |
| D5 evropski meč | 2,5 gola | +0,00007 (p 0,942) | +0,00002 (p 0,681) | nije dokazano |
| D7 gust raspored | 2,5 gola | +0,00001 (p 0,694) | +0,00002 (p 0,747) | nije dokazano |
| D8 rizik rotacije | 2,5 gola | +0,00009 (p 0,879) | +0,00000 (p 0,541) | nije dokazano |

Test može da otkrije razliku od 0,0012 do 0,0015, zavisno od broja mečeva.

### E. Tržište

| Osobina | Tržište | Otkrivanje | Potvrda | Ishod |
|---|---|---|---|---|
| E3 Bet365 prema proseku | 1X2 | +0,00001 (p 0,575) | +0,00000 (p 0,590) | nije dokazano |
| kontrola: izmešane vrednosti | 1X2 | −0,00000 (p 0,493) | +0,00003 (p 0,817) | nije prošla, kako treba |
| E3 Pinnacle prema proseku | 1X2 | −0,00003 (p 0,363) | −0,00009 (p 0,165) | nije dokazano |
| E4 neslaganje kladionica | 1X2 | −0,00000 (p 0,399) | −0,00015 (p < 0,001, prošlo) | nije dokazano |
| E7 najbolja prema prosečnoj ceni | 1X2 | −0,00005 (p 0,231) | −0,00004 (p 0,272) | nije dokazano |
| E5 kretanje cene | 1X2 | +0,00006 (p 0,977) | +0,00001 (p 0,697) | nije dokazano |
| E6 nagla promena cene | 1X2 | +0,00002 (p 0,845) | +0,00001 (p 0,599) | nije dokazano |
| kontrola: kretanje prema ranijoj ceni | 1X2 | −0,00285 (p < 0,001) | −0,00358 (p < 0,001) | prošla, kako treba |

Test može da otkrije razliku od 0,0004 do 0,0007, zavisno od broja mečeva.

### B2. Pravi xG (samo opisno)

Pravi xG postoji samo za 2026/27. Ispravka je učena na 917 mečeva do 31.10.2026. i proverena na 988 kasnijih. Bila je lošija od cene: +0,0025 na 1X2 [−0,0002; +0,0057] i +0,0009 na 2,5 gola [−0,0011; +0,0027]. Uzorak može da otkrije tek razliku od 0,0125, pa se iz njega ne može zaključiti ni da xG pomaže ni da ne pomaže.

### Gde su podaci

Svi rezultati, i neuspešni, sačuvani su u `backend/app/research/published/experiments_ae.json`, sa izborom po sezoni, intervalima i otiskom podataka.
