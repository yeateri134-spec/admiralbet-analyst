# AdmiralBet Analyst 0.5.0: završni izveštaj

Datum: 22.12.2026. Grana: `claude/football-quant-1797941961`. Polazna verzija: 0.4.0. **Dopuna za 0.5.1 je u sekciji 13.**

**Sistem nema dokazanu prednost nad tržištem.** Ispitana su 63 fudbalska modela na 111.169 stvarnih mečeva i nijedan nije
dokazano doneo novac. Zato aktivni model nije zamenjen, pragovi nisu spušteni, a uobičajen rezultat ostaje **NO BET**.

Najviše je obećavalo merenje cene u odnosu na druge kladionice. Takve opklade su u istoriji imale pozitivan CLV, ali prinos nije dokazan ni
na većem uzorku (sekcija 13), i cene nisu bile AdmiralBet. To sada može da se meri na papiru, čim budu unete AdmiralBet kvote.

## 1. Šta je implementirano

Pet statusa se ne mešaju. „Testovi“ znači da funkcija ima automatske testove sa simuliranim podacima.

| Deo | Implementirano | Testovi | Provereno na stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| Samo fudbal u analizi, predlozima i rasporedu | da | da | da | ne odnosi se | ne |
| Studija modela sa registrom (63 modela) | da | da | da, 111.169 mečeva | da: ishod je „bez prednosti“ | istraživanje |
| Tržišta golova iz cena 1X2 i O/U 2,5 | da | da | da | da, kao prognoza; ne kao zarada | ne |
| Očekivana zatvarajuća cena | da | da | da, 41.972 meča | bolja prognoza da; zarada ne | ne |
| Povrede, suspenzije, postave (nivoi Confirmed, Probable, Rumour, Unknown) | da | da | ne: nema unetih stvarnih izveštaja | ne | ne |
| Raspored i umor | da | da | da, samo ligaški mečevi | ne popravlja tržište | ne |
| Evidencija javnih zajednica i kvalitet izvora | da, ručni unos | da | ne: nema unetih stvarnih tipova | ne | ne |
| Signali po meču (šest delova) | da | da | delimično: statistika, tržište, forma, raspored | ne utiče na predloge | ne |
| Tri režima tiketa, razlozi za i protiv, ocena kvaliteta, simulacija | da | da | ne: nema AdmiralBet cena | ne | ne |
| Provera sopstvene kombinacije, i u istom meču | da | da | raspodela golova da | ne | ne |
| Trag podataka po meču (deset koraka) | da | da | da, do koraka za koje postoje podaci | ne odnosi se | ne |
| 12 fudbalskih sekcija | da | da | da | ne odnosi se | ne |

## 2. Šta je unapređeno

* **Tržišta golova** (oba daju gol, 1,5, 3,5, tačan rezultat) više ne zavise od slabijeg modela timova. Računaju se iz tržišta.
* **Tiketi** prikazuju razloge protiv, najslabiju nogu, poređenje sa pojedinačnim opkladama i rizik velikog gubitka.
* **Kombinacije istog meča** se računaju sa stvarnom zavisnošću ili se odbijaju. Builder ih i dalje nikad ne predlaže.
* **Treća papirna strategija** meri cene iznad očekivane zatvarajuće.
* **Povrede i postave** se vide i kad nijedna selekcija nije kvalifikovana.

Zamenjeno ili uklonjeno, sa razlogom:

| Ranije | Sada | Zašto |
|---|---|---|
| režim *Higher risk* | *Research*, bez uloga, odvojen | rizičnije kombinacije nisu dokazano bolje; direktiva traži jasnu oznaku |
| strane za tenis, košarku i ostale sportove | arhiva | fokus je samo fudbal; podaci su sačuvani |
| *Match Research* | *Today's Matches* i strana meča | ista funkcija na jednom mestu |

## 3. Novi izvori koji su stvarno povezani

**U aplikaciju nije povezan nijedan novi automatski izvor.** Povezan ostaje football-data.co.uk, od kog se sada koriste i starije
sezone (od 2012/13) za istraživanje.

Samo za istraživanje je, na stvarnim podacima, korišćen `transfermarkt-datasets` (postave, vrednosti ekipa, treneri; 11 prvih liga, do jula
2026). Ne služi za dnevne predloge.

> **Važno:** football-data.co.uk piše da je namenjen samo privatnim licima, a ne komercijalnim proizvodima ni proizvodima za
> treniranje koji koriste automatske programe. Za javnu ili komercijalnu upotrebu treba dozvola ili drugi izvor. Odluka je vaša.

## 4. Simulirani ili nedostupni izvori

| Izvor | Stanje | Šta treba |
|---|---|---|
| OddsPapi (AdmiralBet cene) | konektor testiran samo **simuliranim** odgovorima | besplatan nalog i ključ |
| API-Football (povrede, postave) | konektor testiran samo **simuliranim** odgovorima | besplatan nalog i ključ |
| The Odds API | konektor testiran samo **simuliranim** odgovorima | ključ; nije neophodan |
| xG i napredna statistika | nije povezano; nema besplatnog izvora sa jasnom licencom | plaćeni izvor, npr. Sportmonks (xG Basic 19–99 € mesečno uz osnovni plan) |
| Telegram, Discord, Reddit, tipsterski sajtovi | ne čitaju se; samo ručni unos | dozvola platforme |
| Vremenska prognoza | nije povezana; korist nije ispitana | novi ogled |

Ceo spisak sa cenom, istorijom, ograničenjima i licencom: `documentation/DATA_SOURCES.md`.

## 5. Rezultati svakog modela

Mera je log loss: manje je bolje. Prvi broj je otkrivanje (2014/15–2020/21, 53.486 mečeva), drugi potvrda (2021/22–2026/27,
42.021 meč). Tržište: 1X2 1,0035 / 0,9975, O/U 2,5 0,6780 / 0,6766. Nijedan model nije MARKET-VALIDATED.

### Modeli bez tržišne cene

| Model | 1X2 log loss | 1X2 prema tržištu | O/U 2,5 log loss | O/U 2,5 prema tržištu |
|---|---|---|---|---|
| statički Dixon-Coles | 1,0235 / 1,0213 | +0,0203 / +0,0240 | 0,6924 / 0,6928 | +0,0145 / +0,0162 |
| Dixon-Coles + šutevi | 1,0223 / 1,0182 | +0,0190 / +0,0209 | 0,6895 / 0,6869 | +0,0116 / +0,0103 |
| dinamički Dixon-Coles | 1,0240 / 1,0185 | +0,0207 / +0,0212 | 0,6885 / 0,6872 | +0,0105 / +0,0106 |
| dinamički Dixon-Coles, prošireni | 1,0203 / 1,0123 | +0,0170 / +0,0150 | 0,6831 / 0,6814 | +0,0051 / +0,0047 |
| Elo, osnovni | 1,0281 / 1,0197 | +0,0248 / +0,0224 | 0,6928 / 0,6928 | +0,0148 / +0,0162 |
| Elo + gol razlika | 1,0257 / 1,0172 | +0,0225 / +0,0199 | 0,6927 / 0,6928 | +0,0148 / +0,0161 |
| Elo, domaći i gostujući | 1,0258 / 1,0175 | +0,0226 / +0,0202 | 0,6927 / 0,6928 | +0,0148 / +0,0161 |
| Elo + učinak | 1,0254 / 1,0162 | +0,0222 / +0,0189 | 0,6927 / 0,6928 | +0,0147 / +0,0162 |
| Elo, sve zajedno | 1,0236 / 1,0147 | +0,0204 / +0,0174 | 0,6922 / 0,6923 | +0,0143 / +0,0157 |
| logistička regresija | 1,0196 / 1,0101 | +0,0164 / +0,0128 | 0,6850 / 0,6831 | +0,0070 / +0,0064 |
| XGBoost | 1,0192 / 1,0103 | +0,0159 / +0,0130 | 0,6829 / 0,6808 | +0,0049 / +0,0041 |
| LightGBM | 1,0194 / 1,0104 | +0,0161 / +0,0131 | 0,6829 / 0,6809 | +0,0049 / +0,0042 |
| CatBoost | 1,0190 / 1,0099 | +0,0157 / +0,0126 | 0,6828 / 0,6808 | +0,0049 / +0,0041 |
| Random Forest | 1,0190 / 1,0106 | +0,0158 / +0,0133 | 0,6831 / 0,6810 | +0,0051 / +0,0044 |
| prosek modela | 1,0183 / 1,0096 | +0,0151 / +0,0123 | 0,6827 / 0,6806 | +0,0047 / +0,0040 |
| slaganje modela | 1,0183 / 1,0094 | +0,0151 / +0,0121 | 0,6826 / 0,6806 | +0,0047 / +0,0039 |

### Modeli koji vide tržišnu cenu

Ovde je razlika prema samoj tržišnoj ceni na istim mečevima. Kontekst i kretanje cene su mereni na manje liga ili sezona, pa se njihov
log loss ne poredi sa ostalima.

| Model | 1X2: razlika prema ceni | O/U 2,5: razlika prema ceni | Bolji od cene u obe faze |
|---|---|---|---|
| rekalibrisana cena | 0,0000 / −0,0002 | 0,0000 / 0,0000 | nije dokazano |
| cena + Elo | 0,0000 / −0,0001 | +0,0001 / 0,0000 | nije dokazano |
| cena + forma | −0,0001 / −0,0001 | 0,0000 / 0,0000 | nije dokazano |
| cena + procenjeni xG | 0,0000 / −0,0001 | 0,0000 / −0,0001 | nije dokazano |
| cena + šutevi | −0,0001 / −0,0002 | 0,0000 / 0,0000 | nije dokazano |
| cena + raspored | 0,0000 / −0,0002 | +0,0001 / 0,0000 | nije dokazano |
| cena + sve | −0,0001 / −0,0003 | 0,0000 / −0,0001 | nije dokazano |
| cena + sve, rekalibrisano | −0,0001 / −0,0004 | 0,0000 / −0,0001 | nije dokazano |
| cena + sve, XGBoost | −0,0002 / −0,0002 | 0,0000 / −0,0001 | nije dokazano |
| cena + sve, LightGBM | −0,0002 / −0,0001 | 0,0000 / 0,0000 | nije dokazano |
| cena + sve, CatBoost | −0,0002 / −0,0003 | 0,0000 / 0,0000 | nije dokazano |
| cena + vrednost ekipe | 0,0000 / −0,0006 | — | nije dokazano |
| cena + izostanci | +0,0001 / −0,0003 | — | nije dokazano |
| cena + raspored u svim takmičenjima | +0,0005 / −0,0004 | — | nije dokazano |
| cena + novi trener | +0,0001 / 0,0000 | — | nije dokazano |
| cena + ceo kontekst | +0,0004 / −0,0008 | — | nije dokazano |
| očekivana zatvarajuća: model timova | −0,0005 / −0,0001 | — | nije dokazano |
| očekivana zatvarajuća: kladionice | −0,0003 / −0,0002 | — | da |
| očekivana zatvarajuća: oba | −0,0007 / −0,0001 | — | nije dokazano |
| očekivana zatvarajuća: rekalibracija | −0,0001 / −0,0001 | — | da |

### Hipoteze

| # | Pitanje | Odgovor |
|---|---|---|
| H1 | Dinamički napad i odbrana bolji od starog Dixon-Coles modela? | da, ali i dalje lošiji od tržišta |
| H2 | Napredni Elo bolji od običnog? | da za 1X2, ne za golove |
| H3 | Ansambl bolji od najboljeg modela? | da za 1X2, vrlo malo; ne za golove |
| H4 | Bivarijantni Poisson ili negativna binomna bolji od Dixon-Coles raspodele? | ne |
| H5 | Golovi izvedeni iz tržišta bolji od modela timova? | da, na svim ispitanim tržištima golova |
| H6 | Vrednost ekipe, izostanci, raspored ili trener dodaju nešto ceni? | nije dokazano |
| H7 | Objavljena postava dodaje nešto ceni? | nije dokazano |
| H8 | Kretanje cene može da se predvidi i vredi novca? | delimično se predviđa; novac nije dokazan |
| H9 | Ispravka favorita i autsajdera popravlja tržište? | nije dokazano |

## 6. Poređenje sa tržištem

* **Bez tržišne cene:** svih 16 modela za 1X2 i svih 16 za O/U 2,5 lošiji su od tržišta u obe faze.
* **Sa tržišnom cenom:** statistika, forma, umor, postave i vrednost ekipe ne popravljaju je dokazano u obe faze.
* **Bolja prognoza od tržišta:** dve varijante očekivane zatvarajuće cene. Poboljšanje je malo (0,0001 do 0,0003), a verzija u
  aplikaciji objašnjava oko 0,5% kretanja cene.
* **Zatvarajuća cena** je bolja od svega (0,9940 za 1X2) i služi samo za poređenje.

Istorijski rezultat papirnih pravila. **Ovo nije novac i nisu AdmiralBet cene:**

| Pravilo | Opklada | Prinos [95% interval] | CLV |
|---|---|---|---|
| cena iznad konsenzusa kladionica | 1.290 | +5,8% [−3,8%; +15,8%] | +3,9% |
| cena iznad očekivane zatvarajuće | 1.678 | +5,5% [−1,8%; +13,3%] | +3,7% |

Oba intervala sadrže nulu. Pravila su izabrana posle studije, pa ni to nije poseban dokaz.

## 7. Rezultati ticket engine-a

| Podaci | Mečeva | Kvalifikovanih selekcija | Conservative i Balanced tiketa | Research tiketa |
|---|---|---|---|---|
| Stvarni, 22.12.2026. | 69 | 0 (nijedan meč nema AdmiralBet cenu) | 0 | 0 |
| **Simulirane** AdmiralBet cene, za proveru prikaza | 14 | 0 od 68 | 0 | 2 |

Ispravan odgovor u oba slučaja je **NO QUALIFIED TICKET**. Research tiketi u simulaciji imaju negativan EV posle ispravki i nose oznaku da nisu
predlog za stvaran novac.

Kvalitet tiketa u praksi se zato još ne može oceniti. Istorijski test kvalifikacije takođe nije postavio nijednu opkladu.

## 8. Rezultati paper trading-a

**Nema rezultata.** Na stvarnim AdmiralBet cenama upisano je 0 opklada, jer nijedna cena nije uneta. Status svih strategija je NOT VALIDATED.
Potrebno je najmanje 500 rešenih opklada, pozitivan CLV i prinos čiji je ceo 95% interval iznad nule.

Simulirane papirne opklade postoje samo u testovima i u mojoj probnoj bazi. Nisu u isporuci.

## 9. Poznate greške

Trenutno nema poznate otvorene greške u računanju. Nađeno i ispravljeno u ovoj rundi:

| Greška | Posledica | Ispravka |
|---|---|---|
| Prva verzija studije je zbog istih imena kolona izbacila 57% mečeva | prvi brojevi su bili pogrešni | studija ponovljena u celini; prvi brojevi nisu nigde korišćeni |
| H2 i H3 prvo bez testa značajnosti | zaključak bez dokaza | dodat test i korekcija, ponovo objavljeno |
| Forma tima je mogla da vidi raniji meč istog dana | moguće curenje podataka | ispravljeno; na stvarnim podacima se takav slučaj ne javlja, pa su vrednosti ostale iste |
| Tržišta golova se nisu računala na stvarnim mečevima | prazna sekcija | koristi se i objavljen tržišni prosek |

Ograničenja koja nisu greške: `documentation/KNOWN_LIMITATIONS.md`.

## 10. Preostali rizici

1. **Cene:** bez AdmiralBet kvota ne može da se proveri nijedna vrednost. Njihova marža može da poništi i ono što izgleda dobro kod drugih
   kladionica.
2. **Uslovi korišćenja** glavnog izvora podataka (odeljak 3).
3. **Jedan izvor istorije.** Greška u njemu bi uticala na sve rezultate.
4. **Test sezone posle 2021. su već korišćene** u ranijim istraživanjima. Zato je dodata faza otkrivanja na starijim sezonama, ali pravi
   dokaz su samo novi mečevi.
5. **Ručni unos** povreda i tipova zavisi od tačnosti i potpunosti.
6. **Windows:** aplikacija nije proverena na fizičkom računaru, instaler nije potpisan.

## 11. Rezultati testova

| Provera | Rezultat |
|---|---|
| Backend testovi, Linux | **459 prošlo, 0 palo** |
| Backend testovi, Windows | **459 prošlo, 0 palo** (run 51074591197) |
| Instaler na Windows-u, sa nadogradnjom 0.4.0 → 0.5.0 | **palo**: 44 od 45 provera prošlo, početna strana nije radila (sekcija 13) |
| Korisnički prolaz klikanjem na čistoj Windows mašini | nije pokrenut za 0.5.0, jer je provera instalera pala |
| `pyflakes`, `tsc`, build interfejsa, `npm audit`, `pip-audit` | bez nalaza |

Test od početka do kraja prolazi svih deset koraka, od preuzimanja meča do izveštaja, uključujući backup i vraćanje baze. **Odgovori sajta i
AdmiralBet cene su u njemu simulirani**, pa on dokazuje da tok radi, a ne da stvarni izvori rade.

Nije testirano: nijedan konektor sa pravim ključem, fizički računar sa Windows 10/11, višednevni rad u pozadini.

## 12. Da li postoji dokazana prednost?

**Ne.** Ni model, ni tržišne varijante, ni informacije o igračima, ni zajednice tipstera nemaju dokazanu prednost koja donosi novac.
Aplikacija to piše na prvoj strani.

Šta bi moglo da promeni odgovor, po redu:

1. **AdmiralBet cene:** besplatan OddsPapi nalog, ili ručni uvoz pre meča i pred početak.
2. **Vreme:** najmanje 500 rešenih papirnih opklada po istim, nepromenjenim pravilima.
3. **xG izvor** kao novi ogled. Plaća se, i nema garancije da će pomoći.

## 13. Dopuna: verzija 0.5.1

### Greška nađena u 0.5.0

Windows paket verzije 0.5.0 nije sadržao dva nova fajla. Zbog toga početna strana nije radila, a papirna strategija po očekivanoj zatvarajućoj
ceni nikad se ne bi pokrenula, bez ikakve poruke. Na Linux-u se to nije videlo; otkrila je Windows provera instalera (run 51074591197). U 0.5.1 u paket
idu svi JSON fajlovi programa, a samoprovera i Windows provera ih traže. **Verziju 0.5.0 ne treba koristiti.**

### Autopilot

Jedno dugme na početnoj strani pokreće raspored, preuzimanje mečeva, prvi model, čitanje AdmiralBet cena (kad postoji ključ), analizu i rad dok je
aplikacija zatvorena. Provereno na praznoj instalaciji sa stvarnim podacima (Linux): prvi krug je završen za 6 i po minuta. Autopilot ne postavlja opklade, ne
menja pragove i ne isključuje kill switch.

Na Windows-u je prvi pokušaj otkrio još jednu grešku: učenje modela je stalo usred preuzimanja, a Autopilot je pisao da je gotov. Sada neuspeo korak
obara ceo krug i piše zašto, a prekid veze se pokušava do tri puta.

### Rezultati testova za 0.5.1

| Provera | Rezultat |
|---|---|
| Backend testovi, Linux i Windows | **478 prošlo, 0 palo** |
| Instaler na Windows-u, sa nadogradnjom 0.4.0 → 0.5.1 | **45 od 45** |
| Korisnički prolaz klikanjem na čistoj Windows mašini | **37 prošlo, 0 palo**, 1 nije izvršena (obaveštenje na ekranu) |
| Autopilot u instaliranoj aplikaciji, stvarni podaci | prvi krug za 3,6 minuta |

Nije testirano: nijedan konektor sa pravim ključem, fizički računar sa Windows 10/11, višednevni rad u pozadini.

### Test H10: da li cena iznad ostatka tržišta donosi novac

Pravilo je zapisano pre pokretanja (`FOOTBALL_QUANT_AUDIT.md`, sekcija 9).

| Varijanta | 2012/13–2018/19 | 2019/20–2026/27 | Dokazano |
|---|---|---|---|
| iznad proseka ostalih | +0,5% (9.676 opklada) | −1,1% (2.715) | ne |
| iznad Pinnacle cene | +2,7% (13.587) | −0,9% (5.711) | ne |
| iznad oba | **+8,4%** (4.431) | **−2,9%** (1.588) | ne |

Ono što je radilo do 2019. nije se ponovilo. Kvote preko 7 gubile su u obe faze, pa papirna pravila više ne uzimaju kvote preko 5,00. To je stroži uslov
i mera opreza, a ne dokaz. **Odgovor iz sekcije 12 ostaje: dokazane prednosti nema.**

Dokaz na papiru će trajati dugo: jedna kladionica je po ovom pravilu davala obično oko 56 opklada po sezoni, a potrebno je 500.
