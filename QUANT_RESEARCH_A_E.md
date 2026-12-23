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
