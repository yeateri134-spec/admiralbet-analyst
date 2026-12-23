# Zaključan budući test (FUTURE HOLDOUT)

Protokol `holdout-1`, zaključan **23.12.2026**. Prvi dan koji se ocenjuje: **24.12.2026**.
SHA-256 protokola: `9eb88fc5c6494b4b1196f39c9bfd531f9397687e66d36bfffde67e16fc3713d7`

Ovaj dokument je opis. Pravila koja program izvršava su u fajlu `backend/app/research/holdout/locked/holdout-1/protocol.json`. Ako se bilo koji broj u njemu promeni, program odbija da radi.

## 1. Zašto je potreban

Modeli iz verzije 0.5.0 su isprobani na 111.169 starih mečeva. Isti stari mečevi su korišćeni za mnogo provera (63 modela, H1–H10), pa više ne mogu da posluže kao nezavisan dokaz. Dobar rezultat na njima sada znači samo „vredi proveriti dalje”.

Nezavisan dokaz mogu da daju samo mečevi koji u trenutku zaključavanja nisu bili odigrani.

**Do prve kontrolne tačke nijedan model nema status MARKET-VALIDATED.** Rezultata budućeg testa još nema i ovaj dokument ih ne nagoveštava.

## 2. Pitanje

Da li neki zaključan model bolje predviđa ishod od tržišne cene koja je bila dostupna u istom trenutku?

Merilo (benchmark) je prosečna kvota kladionica pre meča sa football-data.co.uk, iz koje je marža uklonjena (power metoda). Zatvarajuća kvota se prikazuje uz to, ali nije merilo, jer u trenutku klađenja nije poznata.

## 3. Modeli i hipoteze

Svi modeli su zaključani: koeficijenti, stabla, težine i početno stanje rejtinga su snimljeni u fajlove. Stabla su snimljena kao brojevi, pa nova verzija neke biblioteke ne može da promeni predviđanje.

| Oznaka | Model | Tržište | Grupa |
|---|---|---|---|
| F1 | `market_plus_information`: cena ispravljena razlikama među kladionicama (`closing-1`) | 1X2 | glavna |
| F2 | `market_plus_model`: cena ispravljena svim podacima o timovima | 1X2 | glavna |
| F3 | isto | više/manje 2,5 | glavna |
| F4, F5 | `ensemble`: postojeći ansambl iz 0.5.0 (log loss 1,0094), bez cene | 1X2 i 2,5 | sporedna |
| F6, F7 | `elo`: četiri Elo rejtinga i jačina rasporeda, bez cene | 1X2 i 2,5 | sporedna |
| F8, F9 | `dixon_coles`: statički Dixon-Coles, bez cene | 1X2 i 2,5 | sporedna |

Tvrdnja je svuda ista: manji log loss od tržišta na istim mečevima.

`market_plus_information` je jedina informacija koja je u studiji 0.5.0 popravila tržišnu prognozu u obe faze. Zato je samo ona u ulozi „potvrđenih informacija”. Sastavi i povrede nisu u testu, jer za njih nema izvora koji se redovno osvežava (skup transfermarkt-datasets je stao u julu 2026).

Statički Dixon-Coles se po svojoj definiciji računa ponovo svake nedelje, samo iz mečeva pre tog ponedeljka. Podešavanja su mu zaključana.

### Pravilo cene (H10)

| Oznaka | Pravilo |
|---|---|
| P1 | H10, varijanta A, tačno kako je zapisana u `FOOTBALL_QUANT_AUDIT.md`, odeljak 9 |
| P2 | isto, sa kvotom najviše 5,00 |

Varijante B i C ne mogu da se proveravaju iz ovog izvora. Traže Pinnacle cenu pre meča, a izvor je svoje Pinnacle cene označio kao nepouzdane od 23.07.2025. i u sezoni 2026/27 ih uopšte nema.

## 4. Podaci

- 22 lige iz fajlova football-data.co.uk (iste kao u studiji). Rezultati, statistika i kvote.
- Ocenjuju se samo mečevi od 24.12.2026. Mečevi između 13–16.12. i tog dana samo pomeraju rejtinge.
- Podaci za obučavanje se završavaju 16.12.2026. Jačina regularizacije i broj stabala su izabrani na sezoni 2025/26, poslednjoj celoj sezoni.
- Svi modeli jednog tržišta se porede na istim mečevima.
- Predviđanje za neki dan koristi samo ranije dane.

## 5. Kontrolne tačke

| Tačka | Mečevi do | Ocena od | Najmanje mečeva | Deo dozvoljene greške |
|---|---|---|---|---|
| 1 | 30.06.2027. | 10.07.2027. | 3.000 | 10% |
| 2 | 30.06.2028. | 10.07.2028. | 9.500 | 30% |
| 3 | 30.06.2029. | 10.07.2029. | 16.000 | 60% |

Potrebno je i najmanje 18 liga. Pre kontrolne tačke program prikazuje samo broj prikupljenih mečeva. Svaka tačka se ocenjuje jednom. Rezultat se upisuje u tabelu koja ne dozvoljava izmenu ni brisanje. Neuspele i odbijene ocene se takođe čuvaju.

## 6. Statistika

- Razlika log loss-a po meču, model minus tržište.
- 95% interval: bootstrap po nedeljama (20.000 ponavljanja).
- p-vrednost: jednostrana, i to **veća** od dve (bootstrap po nedeljama i t-test po nedeljama). Kad ima malo nedelja, sam bootstrap je previše optimističan.
- Više hipoteza: Holm unutar grupe. Dozvoljena greška je 4,5% za glavnu i 0,5% za sporednu grupu, pomnožena delom kontrolne tačke. Pravila cene imaju svojih 5%.
- Računa se i: Brier, kalibracija, ECE, tačnost (samo kao pomoćni podatak), rezultat po ligama i po tržištima.

## 7. Kriterijumi uspeha

MARKET-VALIDATED se dobija samo ako je ispunjeno **sve**:

1. p-vrednost prolazi Holm na toj kontrolnoj tački,
2. ceo 95% interval razlike je ispod nule,
3. Brier je manji od tržišnog,
4. ECE je najviše 0,005 veći od tržišnog,
5. model je bolji u obe polovine perioda,
6. model ostaje bolji kad se izbaci bilo koja pojedinačna liga,
7. bez predviđanja je najviše 10% mečeva.

Status važi samo za tu verziju modela i to tržište. Ako model na kasnijoj tački više nije bolji od tržišta, status se gubi.

Pravilo cene je potvrđeno samo ako ima najmanje 500 opklada, prinos značajno iznad nule posle Holm korekcije, ceo 95% interval prinosa iznad nule i ceo 95% interval CLV-a iznad nule.

**Nije uspeh:** bolji rezultat od Dixon-Coles modela, od Elo rejtinga ili od prethodne verzije; veći procenat pogodaka; samo pozitivan CLV; dobar rezultat u jednoj ligi, na jednom tržištu ili u jednoj polovini; bilo šta pre kontrolne tačke.

## 8. Kolika je šansa da test nešto dokaže

Procena iz rasipanja u staroj studiji, za najstroži korak Holm korekcije:

| Hipoteza | Stvarna prednost (log loss) | Tačka 1 | Tačka 2 | Tačka 3 |
|---|---|---|---|---|
| F1 | 0,0002 (približno kao u staroj studiji) | 3% | 21% | 48% |
| F1 | 0,0003 | 9% | 53% | 86% |
| F2 | 0,0005 | 2% | 15% | 37% |
| F2 | 0,0010 | 14% | 71% | 96% |
| F3 | 0,0002 | 2% | 15% | 36% |
| F3 | 0,0005 | 25% | 90% | ~100% |

- Male prednosti traže više sezona mečeva. Test može da ostane bez dokaza i kada mala prednost postoji.
- Pravilo cene P1 daje oko 285 opklada godišnje. Do treće tačke to je oko 700 opklada, pa se sa sigurnošću može primetiti tek prinos od oko 20%. Realna prednost od 2–3% **neće** moći da se potvrdi ovim putem.
- Bolja prognoza nije isto što i zarada. Prednost od 0,0002 u log loss-u je mnogo manja od marže kladionice.

## 9. Pravila protiv podešavanja

| Pravilo iz zadatka | Kako je sprovedeno |
|---|---|
| Zaključani modeli i parametri | SHA-256 svakog fajla je u protokolu; promena = odbijanje |
| Hipoteze unapred | F1–F9, P1 i P2 u protokolu |
| Zaključane promenljive | spisak kolona je u fajlu modela |
| Zaključano merilo | `market` u protokolu |
| Zaključani kriterijumi | program ih čita samo iz protokola |
| Bez budućih informacija | datumi se proveravaju pri svakoj oceni; test menja buduće rezultate i traži isto predviđanje |
| Pragovi se ne menjaju | SHA-256 protokola je upisan i u kod i u ovaj dokument |
| Isti skup se ne koristi više puta | jedna ocena po kontrolnoj tački, zabranjena i u bazi |
| Čuvaju se svi pokušaji | tabela `holdout_runs`, samo dodavanje; rezultat ostaje i kad se vrati stariji backup baze |
| Promena modela = nova verzija | novi protokol sa novim imenom i novim mečevima |

Pre svake ocene program ponovo izračuna predviđanja za izmišljene probne mečeve i uporedi ih sa zaključanim. Ako se kod ili biblioteka ponašaju drugačije, ocena se odbija.

## 10. Šta se promenilo u aplikaciji

- Do 0.5.1 je model mogao da dobije MARKET-VALIDATED samo na osnovu starih mečeva. Sada mu treba prolaz na ovom testu, za tačno tu verziju i to tržište. Stari status u bazi se prikazuje kao NOT MARKET-VALIDATED.
- Model koji je dobar samo na starim mečevima ima oznaku `backtest_only` i ne može da stvori preporuku.
- Aplikacija jednom nedeljno sama skida rezultate 22 lige u poseban folder (`data/raw/holdout`) i na dan kontrolne tačke sama ocenjuje test. Može da se isključi u podešavanjima automatizacije.
- **Papirne opklade:** kriterijumi se više ne proveravaju posle svake opklade, nego samo na 500, 1.000, 2.000 i 4.000 rešenih opklada, sa strožim intervalom (99,6%) i uz uslov da je i CLV značajno iznad nule. Izmereno u simulaciji: strategija bez ikakve prednosti je ranije „prošla” u nekom trenutku u 12,6% slučajeva, sada u 0,5%.

## 11. Šta test ne može

- Ne proverava AdmiralBet kvote. Izvor ih nema.
- Ne proverava model koji aplikacija obučava na računaru korisnika. Taj model zato ostaje NOT MARKET-VALIDATED.
- Zavisi od toga da izvor nastavi da objavljuje fajlove u istom obliku.
- Tuđa pravila korišćenja: podaci sa football-data.co.uk su za ličnu upotrebu. U repozitorijumu su samo parametri modela, ne i sami podaci.

## 12. Komande

```
cd backend
python -m app.research.holdout status     # broj mečeva i sledeća tačka
python -m app.research.holdout verify     # provera zaključanih fajlova i ponašanja koda
python -m app.research.holdout run        # isto što i nedeljni posao u aplikaciji
```
