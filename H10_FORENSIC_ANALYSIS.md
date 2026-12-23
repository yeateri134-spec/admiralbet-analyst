# H10: zašto pravilo nije potvrđeno

Datum: 23.12.2026. Podaci: 111.169 stvarnih mečeva iz 22 lige (football-data.co.uk), isti kao u objavljenom rezultatu.

**Status: NOT VALIDATED.** Pravilo i pragovi nisu menjani. Granica kvote 5,00 nije ponovo podešavana. Objavljeni rezultat ostaje isti.

Sve u ovom izveštaju je opis starih mečeva, koji su već gledani. Zato nijedan nalaz ispod ne može da potvrdi H10, ni ovako ni sa novim filterom.

## 1. Kratak odgovor

H10 kaže: igraj kod jedne kladionice kad je njena 1X2 cena 2–15% bolja od fer cene ostatka tržišta.

1. **Cene su velikim delom bile neusklađene ili zakasnele.** Kladionica je do početka meča sama ispravila cenu ka tržištu. Tržište se nije pomerilo ka njoj.
2. **Pozitivan CLV nije nezavisan dokaz.** U potvrdi oko polovine CLV-a dolazi iz cena koje su više od najviše cene na tržištu u istom fajlu. Takva cena nije uzeta u isto vreme ili je pogrešna.
3. **Rezultat otkrivanja je bio previše dobar.** Najbolja od tri varijante imala je +8,4%. To je više i od njenog CLV-a (+4,7%).
4. **Kvote preko 7 prave gubitak u obe faze.** Bez njih bi potvrda bila blizu nule, a ne jasno u plusu.
5. **Potvrda je premala za siguran zaključak.** Njen interval dozvoljava i gubitak i malu zaradu. „Nije potvrđeno“ ne znači „dokazano je da ne radi“.

## 2. Objavljeni rezultat, ponovo izračunat

| Varijanta | Otkrivanje 2012/13–2018/19 | Potvrda 2019/20–2026/27 |
|---|---|---|
| A: prosek ostalih | 9.676 opklada, +0,5%, CLV +1,5% | 2.715 opklada, −1,1%, CLV +2,5% |
| B: Pinnacle | 13.587 opklada, +2,7%, CLV +2,6% | 5.711 opklada, −0,9%, CLV +1,6% |
| C: oba | 4.431 opklada, +8,4%, CLV +4,7% | 1.588 opklada, −2,9%, CLV +4,1% |

Prinosi i broj opklada su isti kao u `FOOTBALL_QUANT_AUDIT.md`, odeljak 9.

## 3. Pitanja iz zadatka

### 3.1 Da li je CLV posledica zastarelih cena?

**Velikim delom da.** Od 2019/20 postoji i zatvarajuća cena svake kladionice, pa može da se izmeri ko se pomerio.

| Potvrda | A | B | C |
|---|---|---|---|
| Koliko je cena bila iznad uobičajene cene te kladionice | 12,2% | 8,3% | 12,7% |
| Koliko je od toga ostalo na zatvaranju | 6,2% | 3,9% | 6,9% |
| Kladionica je snizila svoju cenu za | 4,5% | 4,1% | 4,5% |
| Uobičajeno pomeranje iste kladionice | −0,4% | −0,4% | −0,4% |
| Tržište se pomerilo ka kladionici | ne (−1,6%) | ne (−0,1%) | ne (−1,2%) |
| Prinos po zatvarajućoj ceni iste kladionice | −5,4% | −5,3% | −7,3% |

Vrednosti u prva četiri reda i pomeranje tržišta su logaritamske razlike. Minus kod tržišta znači pomeranje na suprotnu stranu.

Šta to znači: kladionica nije znala nešto što tržište ne zna. Njena cena je odudarala, pa je oko polovine razlike nestalo. CLV je pozitivan pre svega zato što je tržište ostalo na mestu. On ponavlja razliku izmerenu na početku i nije drugi, nezavisan dokaz.

Šta se ne zna: da li je igrač stvarno mogao da uzme tu cenu. Izvor to ne beleži. Za sezone pre 2019/20 nema zatvarajućih cena pojedinačnih kladionica, pa tamo ova provera nije moguća.

### 3.2 Da li su kvote vremenski usklađene?

**Ne uvek, i pravilo bira baš takve slučajeve.** Fajl sadrži i najvišu cenu na tržištu. Cena jedne kladionice ne može da bude viša od nje ako su uzete istovremeno.

| | Sve cene | Opklade A | Opklade B | Opklade C |
|---|---|---|---|---|
| Iznad najviše cene, otkrivanje | 0,25% | 4,9% | 3,8% | 4,6% |
| Iznad najviše cene, potvrda | 0,18% | 20,3% | 11,0% | 30,9% |
| Deo CLV-a iz tih opklada, potvrda | | 56% | 41% | 51% |

Bez tih opklada CLV u potvrdi pada na +1,4% (A), +1,0% (B) i +2,9% (C). Prinos ostalih opklada je −2,2%, −1,4% i −5,0%. Neusklađene cene su dakle ulepšale CLV, ali nisu uzrok lošeg prinosa.

Po danu u nedelji nema jasnog obrasca.

**Pinnacle posle upozorenja izvora (23.07.2025):** pogođeno je 482 opklade B i 50 opklada C. Bez njih je prinos B −0,5%, a C −1,6%. Zaključak je isti.

### 3.3 Da li su pojedine kladionice previše zastupljene?

**Da, u otkrivanju.** Interwetten daje 50% opklada varijante C i oko 63% njenog dobitka (235 od 372 jedinice). Bez njega je prinos C +6,2% umesto +8,4%.

U varijanti A razlika među kladionicama u otkrivanju je veća od slučajne (p = 0,001): Interwetten +10,4%, a BetVictor −9,5%. U potvrdi se to nije ponovilo: Interwetten 0,0%, i ima samo 351 opkladu. Od 2024/25. ga u fajlovima više nema.

Kada se gledaju samo kladionice koje postoje u obe faze, potvrda je i dalje u minusu: A −2,3%, B −0,8%, C −2,5%. Promena sastava kladionica dakle nije uzrok.

### 3.4 Da li zavisi od određenih liga?

**Nema dokaza za to.** Razlike među ligama nisu veće od slučajnih (p između 0,15 i 0,64 u svim varijantama i fazama). Lige koje su bile dobre u otkrivanju nisu bile dobre i u potvrdi (korelacija ranga za C: 0,09). Izbor „dobrih liga“ bi bio podešavanje prema šumu.

### 3.5 Da li zavisi od određenih tržišta?

H10 je zapisana samo za 1X2. Po ishodima (domaćin, nerešeno, gost) razlike u potvrdi nisu veće od slučajnih.

Za više/manje 2,5 pravilo A ne može da se računa, jer fajl ima samo jednu običnu kladionicu. Kao opis, Bet365 prema Pinnacle od 2019/20. do jula 2025: 189 opklada, prinos +16,1% [−0,5; +32,7], CLV +2,3%. Uzorak je premali, interval sadrži nulu, a ovo je naknadno pogledan deo podataka. **To nije dokaz.** Iz ovog izvora se ne može ni proveriti ubuduće, jer Pinnacle cena više nema.

### 3.6 Da li postoji problem sa visokim kvotama?

**Da, u obe faze i u sve tri varijante.**

| Kvote preko 7 | A otkrivanje | A potvrda | B otkrivanje | B potvrda | C otkrivanje | C potvrda |
|---|---|---|---|---|---|---|
| Opklada | 1.051 | 244 | 1.018 | 567 | 425 | 147 |
| Očekivano dobitnih | 10,3% | 11,0% | 9,7% | 10,6% | 9,9% | 11,0% |
| Stvarno dobitnih | 8,1% | 6,6% | 7,7% | 7,6% | 7,5% | 6,1% |
| Prinos | −16% | −42% | −20% | −24% | −12% | −48% |

Dva uzroka se sabiraju:
- **Fer cena je malo previsoka na autsajderima.** Na svih 13.092 ishoda sa prosečnom kvotom preko 7 metoda `power` očekuje 8,3%, a stvarno je 7,8%. Shin (8,7%) i multiplikativna metoda (9,7%) su još lošije, pa promena metode ne bi pomogla.
- **Pravilo bira greške.** Kod visoke kvote i mala greška u verovatnoći izgleda kao velika vrednost.

Visoke kvote ipak ne objašnjavaju ceo pad. Bez njih je C pala sa +10,6% na +1,8%, a B sa +4,5% na +1,7%. A je ostala skoro ista (+2,6% i +3,0%).

### 3.7 Da li je rezultat posledica malog broja događaja?

**Delimično.** U otkrivanju je C imala 1.764 dobitnih opklada. Bez 25 najvećih dobitaka prinos je +1,7%, a bez 50 je −1,7%. Kod ovakvih kvota to je očekivano, ali pokazuje koliko je prinos osetljiv.

U potvrdi je 2022/23 izrazito loša (C −37%, A −22%). Pet od osam sezona je u plusu kod A, a tri od sedam kod B i C.

Broj prilika je opao: na 1.000 cena pravilo C je davalo 13,9 opklada u otkrivanju, a 5,7 u potvrdi. Kladionice su postale usklađenije. Zato se i dokaz skuplja sporo.

### 3.8 Da li je otkrivanje bilo previše optimistično?

**Da, kod C.** Mečevi su „odigrani“ još 4.000 puta u simulaciji, jednom sa verovatnoćama iz zatvarajuće Pinnacle cene, a jednom tako da nijedna opklada nema vrednost. Koristi se deo opklada koje imaju tu cenu (C: +7,6% i −2,9%).

| Varijanta C | Ako je zatvarajuća cena tačna | Ako vrednosti nema |
|---|---|---|
| Očekivan prinos u otkrivanju | +4,6% | 0,0% |
| Šansa za bar ovako dobro otkrivanje | 13% | 0,35% |
| Očekivan prinos u potvrdi | +4,1% | 0,0% |
| Šansa za bar ovako lošu potvrdu | 5,5% | 26% |
| Šansa za bar ovoliki pad između faza | 2,8% | 2,0% |

- Otkrivanje se teško objašnjava samo srećom. U ranijim sezonama je kod nekih kladionica verovatno bilo pogrešnih cena.
- Potvrda se bolje slaže sa „vrednosti nema“ nego sa „CLV je zarada“, ali nijedno od ta dva nije isključeno na uobičajenom nivou od 5%.
- Najverovatnije je da je prednost bila manja nego što je izgledala i da se vremenom smanjila. To je tumačenje, a ne dokaz.

### 3.9 Da li postoji selection bias?

**Da, i ugrađen je u samo pravilo.**
- Pravilo uzima najveće odstupanje. Odstupanje je zbir prave razlike i greške, pa je obećana vrednost obično previsoka. Od obećanih oko 4% na zatvaranju ostaje: A 37% i 60%, B 67% i 37% (otkrivanje i potvrda). Kod C ostaje skoro sve (118% i 93%), jer C od početka računa sa nižom od dve verovatnoće, ali se ni ona nije pretvorila u prinos.
- C je izabrana kao najbolja od tri varijante. Holm korekcija je to uzela u obzir, ali sam broj +8,4% ostaje precenjen.
- Izbačene „greške“ (EV preko 15%) su 168 slučajeva, a polovina (51%) je iznad najviše cene na tržištu. Granica od 15% je dakle opravdana. Ista vrsta greške postoji i ispod nje, samo se ne vidi.
- Referenca zavisi od toga koje kladionice izvor te sezone objavljuje. Sastav se menjao gotovo svake sezone od 2023/24.

## 4. Šta je zaključak

- H10 ostaje **NOT VALIDATED**, sve tri varijante.
- CLV se u aplikaciji i dalje ne tretira kao dokaz zarade.
- Najviše što stari podaci dozvoljavaju da se kaže: odstupanja su postojala, velikim delom su bila neusklađene cene, i nema dokaza da bi igrač na njima zaradio.

## 5. Šta se ne menja

- Uslov EV 2–15%, najmanje tri druge kladionice, `power` metoda, faze i varijante.
- Granica kvote 5,00 u papirnim pravilima. Ostaje mera opreza, a ne dokaz.
- Nije uveden filter po ligi, kladionici, danu ili ishodu. Svaki od njih bi na ovim podacima „popravio“ rezultat, i svaki bi bio podešavanje posle pogleda na odgovor.

## 6. Kako može pošteno da se proveri

1. **Zaključan budući test** (`FUTURE_HOLDOUT_PROTOCOL.md`): P1 je H10-A bez izmena, P2 isto sa kvotom do 5,00. Najranije u julu 2027. Uslov su i prinos i CLV značajno iznad nule. Realno, ni do 2029. neće biti dovoljno opklada da se potvrdi prednost od 2–3%.
2. **Papirne opklade na stvarnim AdmiralBet cenama.** To je jedina provera koja odgovara na pravo pitanje: da li je cena mogla da se uzme. Modul ODDS_DATA_QUALITY od verzije 0.5.2 beleži vreme cene, a zastarelu cenu ne prihvata kao trenutnu. Do sada je sakupljeno **0** takvih opklada, jer AdmiralBet izvor nije povezan.

## 7. Ponavljanje

```
cd backend
python -m app.research.quant.h10_forensics --features ../data/research/quant_features.pkl --out ../data/research/h10_forensics.json
```

Intervali: bootstrap po nedeljama, 4.000 ponavljanja. Razlike među grupama: 2.000 mešanja oznaka. Testovi: `backend/tests/test_h10_forensics.py`. Oni na simuliranim cenama, gde je uzrok poznat, proveravaju da merenje razlikuje zakasnelu cenu od cene koja nosi informaciju.
