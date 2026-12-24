# AdmiralBet integracija: šta postoji, šta radi i šta nije potvrđeno

Stanje 24.12.2026. Pun pregled izvora, sa cenama i uslovima, je u `AUTOMATION_AND_MODEL_AUDIT.md` (odeljak 5).

## Zaključak

| Put | Status |
|---|---|
| Zvanični API AdmiralBet-a | Ne postoji javno. |
| Sajt admiralbet.rs | **Ne čita se.** Uslovi korišćenja zabranjuju automatizovane alate, a ponuda je u iframe-u trećeg lica. U aplikaciji nema scraper-a i izvor se ne može uključiti. |
| OddsPapi (licencirani agregator) | Jedini nađeni izvor čija dokumentacija navodi `admiralbet.rs`. **24.12.2026. test ugovora je prošao sa pravim ključem vlasnika** (aplikacija 0.5.3): 8 od 8 liga prepoznato, 49 mečeva sa kompletnim 1X2 pod imenom `admiralbet.rs`, marža 5,6% do 8,1%. Vlasnik je uzorak uporedio sa sajtom i potvrdio. Višednevni rad još nije proveren. Na svakoj novoj instalaciji piše `ADMIRALBET AUTOMATED FEED UNAVAILABLE` dok test ne prođe sa ključem te instalacije. |
| odds-api.io | Navodi AdmiralBet BA/DE/ES/IT, ne i RS. Plaćen. Ne koristi se. |
| The Odds API | Nema AdmiralBet. Služi samo kao referenca drugih kladionica. |
| Ručni uvoz | Radi, bez ključa. |

Kvote AdmiralBet-a za BiH, Crnu Goru ili Italiju nisu kvote za Srbiju i ne prihvataju se kao zamena.

## Kako se uključuje automatski izvor

1. Otvorite besplatan nalog na oddspapi.io (250 zahteva mesečno, bez kartice, prema njihovoj dokumentaciji).
2. U aplikaciji: *Data Providers → API keys* sačuvajte ključ. Ključ ide u Windows Credential Manager.
3. *Data Providers → AdmiralBet prices → Run contract test*. Test troši najviše 6 zahteva i proverava:
   nalog i kvotu, da li plan sadrži `admiralbet.rs`, tržišta, mečeve, prepoznate lige, da li kvote **stvarno stižu
   pod imenom `admiralbet.rs`** i da li je marža verovatna.
4. Uporedite prikazani uzorak (do 5 mečeva) sa sajtom i kliknite da li se kvote slažu.

| Stanje | Značenje |
|---|---|
| UNAVAILABLE | nema ključa, isključeno, test nije prošao ili ste javili da se kvote ne slažu |
| CONNECTED | test je prošao, a vi još niste uporedili uzorak sa sajtom |
| CONFIRMED | test je prošao i uporedili ste uzorak |
| DEGRADED | radilo je, ali poslednje osvežavanje nije uspelo ili je staro. Čekanje na raspored mesečne kvote nije kvar: stanje ostaje isto, a piše od kada je moguće sledeće osvežavanje |

## Kako radi osvežavanje

* Mesečna kvota se ravnomerno deli na preostale dane. Rezerva (30 zahteva) čuva se za cene pred početak mečeva sa
  otvorenom papirnom opkladom, jer bez njih nema CLV.
* Osvežavanje koje košta više od celog dnevnog dela (više kladionica i liga) pokreće se kad potrošnja nije ispred ravnomernog
  plana za mesec. Za 11 zahteva to je oko svakih 37 sati, od prvog dana u mesecu, najviše 20 puta mesečno (0.5.4). Do 0.5.3 takvo
  osvežavanje u januaru ne bi krenulo pre 12. dana.
* `/account` i `/historical-odds` se ne naplaćuju iz kvote. Zahtevi koje potrošite van aplikacije se takođe računaju.
* Kvota se koristi samo ako su kladionica, tržište i ishod aktivni i nisu suspendovani. Povučena kvota se označava, ne briše.
* Kvote koje su same sa sobom u sukobu (npr. siguran dobitak) ne ulaze u arhivu; čuvaju se kao odbijene, sa razlogom.
* Greška jednog izvora ne zaustavlja analizu. Ona se vidi u statusu, u obaveštenju i u evidenciji zahteva.
* Ključ se nikad ne upisuje u bazu, log ili poruku o grešci. Preusmeravanja se odbijaju.
* Uslovi izvora zabranjuju dalju distribuciju podataka: AdmiralBet kvote ostaju u lokalnoj bazi i ne idu u repozitorijum.

## Druge kladionice iz istog minuta

*Data Providers → Advanced* prikazuje kladionice koje vaš ključ pokriva (spisak iz `/account`). Klik na ime uključuje ili isključuje čitanje,
zatim **Save**. Cena: svaka dodatna kladionica troši isto koliko i AdmiralBet, jedan zahtev na pet liga. Primer: osam liga i
četiri druge kladionice su 2 × 5 = 10 zahteva, i još 1 za spisak mečeva kad je stariji od 20 sati.

* AdmiralBet se čita prvi za sve lige. Ako se dostigne granica, može da nedostaje samo neka druga kladionica.
* Za kladionicu koje nema u vašem planu ne troši se zahtev, a na strani piše upozorenje.
* Te cene se čuvaju u `market_odds` pod imenom kladionice i nikad se ne prikazuju kao AdmiralBet.
* **Papirna pravila (verzija 3)** porede AdmiralBet samo sa kladionicama pročitanim najviše 6 sati pre ili posle njega; treba ih najmanje tri.
  U verziji 2 jedna cena iz starog fajla odbijala je ceo meč. Granice (EV 2% do 15%, kvota do 5,00) su iste. Glavna analiza i
  tiketi i dalje koriste sve sačuvane cene, uz prikazanu starost.
* Treća papirna strategija (očekivana zatvarajuća cena) traži prosek tržišta koji postoji samo u fajlu football-data.co.uk, pa i dalje može da upiše
  opkladu samo kad je taj fajl svež (oko dva puta nedeljno).

## Bez automatskog izvora

Aplikacija sama nalazi mečeve i kvote drugih kladionica (football-data.co.uk), pravi **referentnu analizu** (model pored
konsenzusa tržišta) i javlja jednom dnevno za koje mečeve nema AdmiralBet cene. Takav meč nikad ne može biti preporuka.
Kvote možete uneti ručno (*Market Movement → Import AdmiralBet odds*).

## Dve odvojene arhive

| Tabela | Sadržaj | Zaštita |
|---|---|---|
| `odds_snapshots` | samo AdmiralBet: svaka promena, izvor, vreme izvora, vreme prikupljanja, poslednji put viđeno, povučeno | baza odbija red sa drugom kladionicom, izmenu i brisanje |
| `market_odds` | druge kladionice i proseci | baza odbija red sa imenom AdmiralBet-a, izmenu i brisanje |

Pregled po meču: *Today's Matches → meč → Odds archive* (početna, sadašnja i closing kvota, marža, verovatnoće bez marže).

## ODDS_DATA_QUALITY: status svake cene

Modul `backend/app/data_collection/odds_quality.py` svakoj AdmiralBet ceni daje tačno jedan status. Status se računa pri svakom
čitanju: cena koja je juče bila sveža danas je zastarela, a u bazi se ništa ne prepravlja.

| Status | Značenje | Sme u preporuku, tiket i papirnu opkladu |
|---|---|---|
| VERIFIED | iz API-ja čiji je najnoviji test ugovora prošao sa vašim ključem; sveža, bez uočenog problema | da |
| MANUAL | uneli ste je vi; sveža, bez uočenog problema | da |
| UNVERIFIED | izvor nije potvrđen, ili je cena u sukobu sa ostatkom ponude | ne |
| STALE | starija od granice, povučena, demantovana vašom proverom, ili je meč počeo | ne |
| SIMULATED | probni podatak; zauvek ostaje tako označen, baza odbija izmenu | ne |
| MISSING | nema cene | ne |

Status je jedan od uslova, ne dozvola: i cena sa oznakom VERIFIED ili MANUAL mora da prođe sve ostale provere.

Uz cenu se čuvaju: meč, takmičenje, timovi, tržište, ishod, kvota, kladionica, izvor, poreklo (`origin`), oznaka odgovora izvora
(`response_id`), vreme prve i poslednje potvrde, vreme izvora, početak meča i dostupnost.

Uočeni problemi:

* **zastarela cena**: starost se gleda za svaki ishod posebno, ne za ceo meč;
* **cene iz različitog vremena**: ishodi jednog tržišta viđeni sa više od 30 minuta razmaka nemaju fer verovatnoću;
* **nemoguće kvote**: zbir recipročnih kvota ispod 1, ili sukob između tržišta;
* **nepotpuno tržište**;
* **zamenjene strane**: cene odgovaraju tržištu samo kad se domaćin i gost zamene;
* **isti meč više puta**: analizira se jedan red, drugi ostaje u bazi sa oznakom `duplicate_of`;
* **mogući isti meč pod sličnim imenima**: ne spaja se sam, ali dva takva para nikad ne idu na isti tiket;
* **cena viđena posle početka** i **pomeren početak meča**;
* **objavljena prema stvarno dostupnoj ceni**: upišete šta ste zaista videli na sajtu (`POST /api/odds/price-check`).

Uvoz ne menja početak meča koji je poznat iz automatskog izvora. Uvoz može da se označi kao probni (`simulated`); jedan tako
označen red čini ceo uvoz probnim. Pregled: `GET /api/odds/quality`, po meču `GET /api/odds/quality/{event_id}`.

**Šta je dokazano.** Ceo put od unosa do tiketa pokriven je testovima sa simuliranim cenama. Status VERIFIED još nijednom nije
dodeljen pravoj ceni, jer nijedan izvor nije proveren pravim ključem.

## Istorijske AdmiralBet kvote

OddsPapi navodi istoriju završenih mečeva od januara 2026, bez trošenja kvote. Preuzimanje istorije pravim ključem još nije isprobano; do tada
backtest koristi Bet365 i Pinnacle cene kao zamenu i ne važi kao backtest na AdmiralBet kvotama.

## Šta aplikacija nikad ne radi

Nema prijave na nalog, čuvanja lozinke, zaobilaženja zaštite, uplate, isplate ni postavljanja opklade.
