# ELITE AUDIT REPORT: AdmiralBet Analyst

Datum: 20.12.2026 · Grana: `claude/quant-audit-1797775683` (odvojena od `claude/elite-desktop-1797775683`, commit
`c88b30a`) · Rezervna kopija: grana `claude/elite-desktop-1797775683` na GitHub-u ostaje nepromenjena na `c88b30a`
(lokalni tag `backup/pre-quant-audit-20261220` nije mogao da se pošalje na GitHub).

Sekcije 0–12 opisuju stanje **pre** izmena. Stanje posle svake faze je u sekciji 13 i dalje.

Ovaj izveštaj je napisan pre bilo kakve izmene produkcionog koda. Svaki nalaz ima fajl i liniju, objašnjenje,
ozbiljnost, način reprodukcije, predlog popravke i način da se dokaže da je popravka uspela. Nalazi označeni sa
**[potvrđeno]** su ponovljeni skriptom nad simuliranim test ulazima (ne nad stvarnim kvotama), ostali su utvrđeni
čitanjem koda.

## 0. Polazno stanje

| Stavka | Stanje |
|---|---|
| Backend testovi | `pytest`: **130 passed** (42,7 s), ponovljeno na ovoj grani |
| Lokalna baza | 0 događaja, 0 kvota, 0 predikcija, 0 paper opklada, 0 korisničkih opklada |
| Fudbal backtest (poslednji, 20.12.2026) | 9.918 OOS utakmica, 8 liga; izabran model `lr` |
| Istorijski podaci | football-data.co.uk i tennis-data.co.uk lokalno (117 MB) |

**Sistem nikad nije radio nad stvarnim AdmiralBet kvotama u ovoj bazi.** Sve što se tiče value betova, tiketa,
paper tradinga i CLV-a uživo testirano je samo na test podacima.

### Statistička istina o fudbalskom modelu (iz baze, `backtest_runs` id 3)

| Model / tržište | 1X2 log loss (n = 9.918) |
|---|---|
| Dixon-Coles | 0,9936 |
| Dixon-Coles + kalibracija | 0,9950 |
| Elo logistička regresija | 0,9938 |
| XGBoost stacker | 0,9931 |
| **LR stacker (izabran)** | **0,9887** |
| Bet365 pre-match (de-vig) | **0,9723** |
| Closing line (Pinnacle, gde postoji, inače Bet365) | **0,9686** |

Težina modela u odnosu na tržište (blok-bootstrap, 300 ponavljanja):

| Tržište | w | 95% CI | Značajno |
|---|---|---|---|
| 1X2 | 0,00 | [0,00; 0,00] | ne |
| Dupla šansa | 0,00 | [0,00; 0,00] | ne |
| O/U 2,5 | 0,00 | [0,00; 0,15] | ne |

**Zaključak:** model ne dodaje informaciju iznad tržišne cene ni na jednom tržištu. Simulacija klađenja je dala
0 opklada. Ispravan izlaz sistema za fudbal danas je **NO BET**. To nije greška u kodu, nego stvarno stanje modela.

### Status po pet kategorija

✅ da · ⚠️ delimično · ❌ ne · — ne primenjuje se

| Komponenta | Implementirano | Pokriveno testovima | Testirano sa stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| Fudbal (Dixon-Coles + LR stacker) | ✅ | ✅ | ✅ istorija 2023–2027 | ❌ gubi od tržišta | ❌ |
| Tenis (surface Elo) | ✅ | ✅ | ⚠️ ranije laboratorijski, nema backtesta u bazi | ❌ | ❌ |
| Košarka | ✅ | ✅ | ❌ | ❌ | ❌ |
| De-vig (power, Shin, multiplikativni) | ✅ | ✅ | ✅ na Bet365 istoriji | ⚠️ izbor metode nije validiran | ⚠️ |
| Value engine i kapije | ✅ | ✅ | ❌ | ❌ | ❌ (C1) |
| Ticket builder | ✅ | ✅ | ❌ | ❌ | ❌ |
| Korelacija (Gaussian copula) | ✅ kod | ✅ jedinični test | ❌ nikad se ne poziva sa matricom | ❌ | ❌ |
| Paper ledger | ✅ | ✅ | ❌ 0 opklada | ❌ | ⚠️ (H6, H7) |
| CLV | ✅ | ⚠️ | ⚠️ samo u backtestu | ❌ | ❌ (H4) |
| Risk management | ✅ | ✅ | ❌ | — | ⚠️ (H9, C3) |
| Model registry | ✅ | ✅ | ✅ | ❌ pogrešna kapija | ❌ (H3) |
| The Odds API, API-Football | ✅ | ✅ simuliran HTTP | ❌ nema pravog ključa | — | ❌ |
| AdmiralBet ručni uvoz | ✅ | ✅ | ⚠️ | — | ❌ (C1 pri DC kvotama) |
| AdmiralBet web | ❌ namerno ugašen | ✅ | ❌ | — | ❌ |
| Agenti i orkestrator | ✅ | ✅ | ⚠️ samo test podaci | — | ⚠️ |
| AI sažetak (LLM) | ✅ | ✅ lažni klijent | ❌ nema pravog ključa | — | ❌ |
| Desktop instaler | ✅ | ✅ CI | ✅ Windows VM u CI-ju | — | ❌ nepotpisan, nije testiran na fizičkom Windows-u |
| Automatizacija i poslovi | ⚠️ samo u memoriji | ⚠️ | ❌ | — | ❌ |

---

## 1. CRITICAL

### C1. Svako nepotpuno tržište ruši Value Detection, a time i celu analizu [potvrđeno]
* **Gde:**
  * `backend/app/value_detection/engine.py:99`: `build_rationale` formatira `c.market_margin`, koji je `None` kad
    tržište nije kompletno (`engine.py:149-153`);
  * `backend/app/domain.py:21`: DC (dupla šansa) nikad nije u `COMPLETE_MARKETS`.
* **Zašto je problem:** `TypeError` izlazi iz `evaluate_event`.
  * Agent `value_detection` pada, pa kritični agent `final_decision` nema ulaz `candidates`.
  * Orkestrator prekida run (`agents/orchestrator.py:105-112`) i analiza za **sve** mečeve završava greškom.
  * Dupla šansa je jedno od najčešćih tržišta kod srpskih kladionica, a uvoz je podržava
    (`admiralbet/markets.py:49`).
  * Isto se dešava kad korisnik unese samo deo 1X2 ili samo „3+“.
* **Ozbiljnost:** kritično. Normalan uvoz ruši ceo proizvod. Ishod je doduše „NO BET“, ali iz pogrešnog razloga.
* **Reprodukcija:** `evaluate_event(ev, [OfferedOdd("DC","1X",None,1.30)], pred, DEFAULT_SETTINGS)` →
  `TypeError: unsupported format string passed to NoneType.__format__`. Isto važi za 1X2 bez „X“ i za O/U samo sa „O“.
* **Popravka:**
  * `build_rationale` ne sme da formatira `None`;
  * nepotpuno tržište se nikad ne kvalifikuje (vidi M1);
  * jedan meč sa lošim podacima ne sme da obori ostale: greška se hvata po meču, beleži kao preskočen meč sa
    razlogom, a ostali se analiziraju.
* **Dokaz popravke:**
  * regresioni testovi za DC, delimičan 1X2 i jednostrani O/U: nema izuzetka, selekcija nije kvalifikovana, razlog
    je naveden;
  * test orkestratora: jedan neispravan meč ne prekida run.

### C2. Kapija validacije modela može da se isključi iz podešavanja [potvrđeno]
* **Gde:**
  * `value_detection/engine.py:166-175`;
  * podešavanje `filter.require_backtest` (`config.py`);
  * prekidač u UI-ju `frontend/src/pages/settings/Settings.tsx:21`.
* **Zašto je problem:** kad je prekidač isključen, selekcija bez ikakvog out-of-sample dokaza postaje
  **kvalifikovana**.
  * Ide u tikete, dobija predlog uloga i upisuje se u paper ledger.
  * Težina modela je tada proizvoljni prior (`filter.prior_model_weight` = 0,35), ne izmerena vrednost.
  * Direktiva zahteva obaveznu kapiju validacije modela i zabranjuje da se nevalidiran model prikazuje kao
    pouzdan.
* **Ozbiljnost:** kritično.
* **Reprodukcija:** model 42% na kvoti 3,00 (fer tržište ≈ 31%), bez dokaza.
  * `require_backtest=True` → 0 kvalifikovanih.
  * `require_backtest=False` → 1X2 „1“ kvalifikovan, EV +3,9%, težina 0,315.
* **Popravka:**
  * kapija se ne može isključiti;
  * nevalidirana tržišta mogu da se prikažu samo kao „UNVALIDATED · research only“, nikad kao kvalifikovana, bez
    uloga i bez upisa u ledger.
* **Dokaz popravke:** test sa `require_backtest=False` u bazi i dalje daje 0 kvalifikovanih, sa razlogom
  „market not validated“.

### C3. Rizična podešavanja nemaju granice [potvrđeno]
* **Gde:** `api/main.py:482-502` proverava samo tip i da vrednost nije negativna.
* **Zašto je problem:** API prihvata, na primer:
  * `risk.kelly_fraction = 5,0` (5× pun Kelly);
  * `risk.max_stake_pct = 100` (ceo budžet na jedan tiket);
  * `filter.min_ev = 0` i `filter.min_edge = 0`;
  * `filter.prior_model_weight = 1,0` (model bez dokaza dobija punu težinu);
  * `filter.max_odds = 1000`.
  
  Svaka od ovih vrednosti ruši pravila o konzervativnom ulogu i kapije.
* **Ozbiljnost:** kritično. Postoji zaštita od Martingale-a, ali ne i od jednog klika u podešavanjima.
* **Reprodukcija:** `PUT /api/settings` sa navedenim vrednostima → 200 i vrednosti se čuvaju.
* **Popravka:** dozvoljeni opseg za svako numeričko podešavanje; vrednost van opsega daje 400 sa porukom. Primeri:
  * `kelly_fraction` ≤ 0,5;
  * `max_stake_pct` ≤ 10;
  * `min_ev` ≥ 0,01 i `min_edge` ≥ 0,01;
  * `prior_model_weight` ≤ 0,5.
* **Dokaz popravke:** API testovi: svaka granica +1 korak daje 400; podrazumevane vrednosti prolaze.

---

## 2. HIGH

### H1. Backtest simulira drugačiju politiku od produkcije
* **Gde:**
  * fudbal: `backtesting/football.py:270` i `:279` koriste `blend_evidence(..., n_boot=0)`, odnosno tačkastu
    procenu w bez provere značajnosti;
  * tenis: `backtesting/tennis.py:65`, isto;
  * produkcija (`value_detection/engine.py:80-85`) postavlja w = 0 kad CI uključuje 0.
* **Zašto je problem:**
  * simulacija klađenja meri strategiju koju produkcija ne bi izvršila;
  * ROI iz backtesta zato nije dokaz za produkcijsku politiku;
  * na šumu je tačkasta procena w > 0 česta, pa backtest može da prikaže „opklade“ koje produkcija nikad ne bi dala.
* **Ozbiljnost:** visoko (pogrešno merenje performansi).
* **Reprodukcija:** u backtestu sa slabim modelom w za sezonu S je > 0, iako bootstrap CI istih podataka uključuje 0.
* **Popravka:** u simulaciji primeniti istu funkciju kao produkcija: w iz prethodnih sezona sa bootstrap CI; ako CI
  uključuje 0, onda w = 0.
* **Dokaz popravke:**
  * test koji poredi odluku backtesta i `model_weight` za iste dokaze;
  * ponovljen backtest na stvarnim podacima, sa brojem opklada pre i posle.

### H2. Izbor modela se radi na istim sezonama na kojima se meri
* **Gde:**
  * `backtesting/football.py:227-232`: izbor `dc` / `dc_cal` / `lr` / `xgb` po log loss-u na svim eval
    sezonama;
  * `:238`: kalibracija O/U, isto;
  * `backtesting/tennis.py:113`: tenis, isto.
* **Zašto je problem:** look-ahead u izboru modela.
  * Prijavljeni log loss izabranog modela je optimistički pristrasan, jer je izbor napravljen gledajući rezultat.
  * Kandidata je malo (4), pa je pristrasnost verovatno mala, ali nije nula.
  * Direktiva traži nested validaciju.
* **Ozbiljnost:** visoko.
* **Reprodukcija:** u kodu: `chosen` zavisi od `model_scores`, koji su izračunati na `ev`, a `ev` je ceo test skup.
* **Popravka:** nested izbor: model za sezonu S bira se samo na sezonama < S; prijavljuje se performansa tako
  izabranog niza.
* **Dokaz popravke:**
  * test sa veštačkim podacima gde izbor „vidi budućnost“;
  * ponovljen backtest: prijavljeni log loss se ne poboljšava u odnosu na ne-nested izbor.

### H3. Model registry pušta lošiji model i model koji gubi od tržišta [potvrđeno]
* **Gde:**
  * `learning/registry.py:56`: `ll_new <= ll_cur + 0.001` dozvoljava model **lošiji** za do 0,001;
  * `:52-53`: prvi model postaje `active` bez poređenja sa tržištem;
  * poređenje nije na istim utakmicama;
  * ručno unapređenje `api/main.py:467-473` zaobilazi sve.
* **Zašto je problem:**
  * aktuelni „active“ model gubi od Bet365 (0,9887 prema 0,9723), a status u UI-ju sugeriše produkcijsku
    spremnost;
  * baza pokazuje 3 registracije istog modela, svaka je „unapređena“.
* **Ozbiljnost:** visoko.
* **Reprodukcija:** `register(v1, ll=0.9887)` → active; `register(v2, ll=0.9896)` → active, iako je lošiji.
* **Popravka:**
  * statusi: `candidate` → `champion` samo ako je model statistički bolji od trenutnog na **istim** utakmicama
    (upareni bootstrap Δ log loss, CI < 0);
  * odvojen status validacije prema tržištu: `MARKET_VALIDATED` samo ako model dodaje informaciju (w CI > 0);
  * ručno unapređenje mora da prikaže dokaze i upiše razlog u audit log.
* **Dokaz popravke:** testovi za lošiji, jednak i bolji model; status validacije za aktuelni fudbalski model je
  „NOT MARKET-VALIDATED“.

### H4. CLV meša dve definicije i ne proverava da li je „closing“ stvarno zatvaranje
* **Gde:**
  * `learning/paper.py:129`: kad nema kompletne cene na zatvaranju, CLV = `odds_taken/close - 1` (sirov odnos sa
    maržom); inače CLV = `odds_taken × fer_verovatnoća - 1`. Obe definicije idu u isti prosek;
  * `learning/reports.py:38`: treća varijanta;
  * `learning/paper.py:98-115` i `learning/settlement.py:67`: „closing“ je poslednji snimak pre početka, ma koliko
    star bio. Ako je poslednji uvoz bio pre 2 dana, to nije closing.
* **Zašto je problem:** CLV je glavni rani dokaz prednosti, a ovako izmerena brojka nema jasno značenje.
* **Ozbiljnost:** visoko.
* **Reprodukcija:** paper opklada na DC (nikad kompletno tržište) dobija sirov CLV; 1X2 opklada dobija fer CLV;
  `paper_stats` ih usrednjava zajedno.
* **Popravka:**
  * jedna definicija: CLV = kvota × fer verovatnoća na zatvaranju − 1 (de-vig, cela tržišta); bez fer cene,
    CLV = nepoznat;
  * closing važi samo ako je poslednje *viđenje* kvote najviše N minuta pre početka (podešavanje, podrazumevano
    90). Inače: „no closing line“;
  * čuvaju se izvor i vreme closing cene.
* **Dokaz popravke:** testovi za staru closing cenu, nepotpuno tržište i ispravan closing.

### H5. Starost kvote se meri od poslednje *promene*, ne od poslednjeg *viđenja* [potvrđeno]
* **Gde:** `data_collection/store.py:21-26` preskače nepromenjenu kvotu, a `agents/pipeline.py:140` računa starost
  kao `MAX(captured_at)`.
* **Zašto je problem:**
  * ponovni uvoz iste ponude ne osvežava starost, pa se sveža kvota tretira kao zastarela;
  * obrnuto, ne postoji zapis da je kvota još bila u ponudi;
  * kapija svežine i closing cena (H4) zato ne znaju kad je kvota poslednji put potvrđena.
* **Ozbiljnost:** visoko (kapija svežine i CLV).
* **Reprodukcija:** uvoz pre 30 h, isti uvoz sada → i dalje 1 snimak sa vremenom od pre 30 h.
* **Popravka:** posebno se beleži poslednje viđenje svake cene (`odds_observations` ili `last_seen_at`). Starost i
  closing se računaju od poslednjeg viđenja.
* **Dokaz popravke:** test ponovnog uvoza (starost ≈ 0, broj snimaka cene isti); test za closing.

### H6. Paper ledger upisuje međusobno zavisne selekcije istog meča kao nezavisne opklade
* **Gde:** `agents/pipeline.py:507` poziva `record_qualified(ctx.db, final, ...)`. `final` sadrži **sve**
  kvalifikovane selekcije, na primer 1X2 „1“ i DC „1X“ istog meča. Tiketi koriste `best_per_event`, ledger ne.
* **Zašto je problem:**
  * `paper_stats` (`learning/paper.py:148-152`) i bootstrap tretiraju te opklade kao nezavisne, pa je uzorak
    veštački veći, a CI preuzak;
  * prag od 500 opklada može da se „dostigne“ duplim brojanjem.
* **Ozbiljnost:** visoko (pristrasan dokaz).
* **Reprodukcija:** meč sa kvalifikovanim 1X2 „1“ i DC „1X“ → 2 paper opklade.
* **Popravka:** najviše jedna paper opklada po meču (najbolja po istom rangu kao tiketi); bootstrap po meču i nedelji.
* **Dokaz popravke:** test sa dve kvalifikovane selekcije istog meča → 1 opklada.

### H7. Ne postoji status „NOT VALIDATED / VALIDATED“ po pragovima iz direktive
* **Gde:** `learning/paper.py:178-186` daje tekst presude samo na osnovu yield CI-a.
* **Zašto je problem:** direktiva zahteva sve sledeće:
  * najmanje 500 rešenih opklada;
  * pozitivan CLV;
  * pozitivan yield sa CI > 0;
  * nekoncentrisanost na jednu ligu ili kratak period;
  * stabilnost kroz periode;
  * poređenje sa benchmarkom.
  
  Sistem danas ne proverava CLV, koncentraciju ni stabilnost.
* **Ozbiljnost:** visoko.
* **Popravka:** funkcija `validation_status(paper)` vraća `NOT VALIDATED` sa listom neispunjenih uslova ili
  `PASSED MINIMUM CRITERIA (not a guarantee)`; prikazuje se na Dashboard-u i u Performance Center-u.
* **Dokaz popravke:** testovi za svaki uslov pojedinačno (svaki može sam da obori status).

### H8. Dashboard predstavlja praćene predikcije kao „stvarne“, a one se prepisuju
* **Gde:**
  * `frontend/src/pages/dashboard/Overview.tsx:25-26`: „Historical win rate“ i „Historical ROI (flat stakes)“ sa
    napomenom „Real tracked predictions only“;
  * `pipeline/daily.py:95-116`: red u `predictions` se **prepisuje** pri svakom runu do početka meča (kvota,
    verovatnoća, `qualified`).
* **Zašto je problem:**
  * reč „Real“ meša se sa stvarnim novcem;
  * pošto se redovi prepisuju, „qualified“ i kvota su stanje iz poslednjeg runa, ne iz trenutka odluke;
  * metrike su pristrasne: kvota iz poslednjeg runa je blizu closing-a, pa je CLV veštački ≈ 0;
  * jedini zamrznut zapis odluke je paper ledger.
* **Ozbiljnost:** visoko (obmanjujući prikaz).
* **Popravka:**
  * Dashboard prikazuje paper rezultate iz zamrznutog ledgera, sa oznakom PAPER;
  * praćene predikcije se označavaju „TRACKED (last pre-match state, not money)“;
  * reč „Real“ koristi se samo za korisnikove stvarne opklade.
* **Dokaz popravke:** UI provera teksta i API test da Dashboard metrike dolaze iz ledgera.

### H9. Greške u risk engine-u [potvrđeno]
* **Gde:**
  * `risk_management/risk.py:30`: dnevni gubitak se računa po datumu **kreiranja** opklade, ne rešavanja.
    Opklada uneta juče i izgubljena danas ne ulazi u današnji limit;
  * `risk_management/risk.py:75-80` i `api/main.py:390-395`: već rešena opklada može ponovo da se reši, sa drugim
    P&L-om, bez traga;
  * limit gleda UTC dan, a korisnik je u Beogradu.
* **Zašto je problem:**
  * dnevni limit gubitka ne štiti;
  * istorija stvarnog novca može da se prepravi bez traga.
* **Ozbiljnost:** visoko.
* **Reprodukcija:**
  * limit 5, opklada od 10 kreirana juče, izgubljena danas → `daily_limit_reached = False`;
  * `lost` pa `won` na istoj opkladi → P&L −10 pa +10.
* **Popravka:**
  * kolona `settled_at`, a limit se računa po danu rešavanja u zoni Europe/Belgrade;
  * rešena opklada ne može ponovo da se reši (409); ispravka ide kao poseban zapis u audit logu.
* **Dokaz popravke:** testovi za oba scenarija.

### H10. Predlog uloga počiva na heurističkoj nesigurnosti i nije označen kao eksperimentalan
* **Gde:**
  * `ticket_builder/builder.py:79-81`: `leg_sd = 0,02 + 0,05·(1−conf) + 0,03·(1−dq)` su ručno izabrane
    konstante, a ne izmerena nesigurnost;
  * `learning/paper.py:76`: Kelly u paper ledgeru koristi `adjusted_prob`, a ne konzervativnu verovatnoću.
* **Zašto je problem:** direktiva traži Kelly nad konzervativnom i validiranom verovatnoćom i jasnu oznaku
  „experimental“ dok model nije validiran.
* **Ozbiljnost:** visoko.
* **Popravka:**
  * konzervativna verovatnoća = donja granica intervala iz bootstrap nesigurnosti težine w (iz dokaza), umesto
    ručnih konstanti;
  * Kelly u ledgeru i tiketima nad konzervativnom verovatnoćom;
  * svaki predlog uloga nosi oznaku „EXPERIMENTAL · model not validated“ dok paper status (H7) nije prošao.
* **Dokaz popravke:** testovi: konzervativna ≤ prilagođena; uz w = 0 ulog je 0; oznaka je prisutna.

---

## 3. MEDIUM

### M1. Nepotpuno tržište koristi izmišljenu „tipičnu“ maržu od 6%
* **Gde:** `value_detection/engine.py:23` i `:152`.
* **Zašto je problem:** fer verovatnoća se *pretpostavlja* (1/kvota ÷ 1,06), a ne meri. Direktiva zabranjuje tiho
  zamenjivanje nedostajućih vrednosti.
* **Popravka:** bez kompletnog tržišta nema fer verovatnoće ni kvalifikacije. Selekcija se prikazuje sa razlogom
  „market incomplete“. Za DC fer cena može da se izvede iz kompletnog 1X2 istog meča (de-vig 1X2 → zbir), što je
  izmereno, a ne pretpostavljeno.
* **Dokaz:** testovi: DC sa kompletnim 1X2 ima izvedenu fer cenu; DC bez 1X2 → nije kvalifikovan.

### M2. Korelacija u tiketima se nikad ne računa
* **Gde:**
  * `ticket_builder/builder.py:148`: `evaluate_combo(list(combo))` se uvek poziva bez matrice, pa se Gaussian
    copula nikad ne koristi;
  * `builder.py:20-25`: tvrdnja o rezidualnoj korelaciji (−0,006 na 18.980 parova) **nema koda u repozitorijumu**
    koji je reprodukuje.
* **Zašto je problem:** nema dokaza za pretpostavku nezavisnosti, a direktiva traži da se testiraju korelacije istog
  tima, iste lige i različitih tržišta.
* **Popravka:**
  * skripta i test koji iz OOS podataka računaju korelaciju reziduala istog dana i iste lige, sa CI;
  * kad CI isključuje 0, ili kad podataka nema, konzervativna kazna ili odbijanje kombinacije;
  * isti tim u dva meča u prozoru se odbija.
* **Dokaz:** reproduktivna brojka u `documentation/`, testovi za isti tim i istu ligu.

### M3. Invarijante orkestratora ne pokrivaju nove kandidate i zakasnele niti
* **Gde:**
  * `agents/orchestrator.py:52-66` proverava samo kandidate koji su postojali pre koraka. Agent koji ne sme da
    postavlja verovatnoće može da *doda* kvalifikovanog kandidata;
  * `:175-179`: nit koja prekorači vreme nastavlja da radi i deli `state` sa ostalima.
* **Popravka:**
  * proveravati i nove objekte: novi kvalifikovani kandidat izvan `value_detection` je kršenje ugovora;
  * agentu davati kopiju stanja; izlaz zakasnele niti se odbacuje.
* **Dokaz:** test sa „lošim“ agentom koji dodaje kvalifikovanog kandidata → korak pada, kandidat se uklanja.

### M4. Error patterns bez korekcije za višestruko testiranje
* **Gde:** `learning/reports.py:63-87`: |z| ≥ 2 kroz desetine segmenata, bez korekcije.
* **Zašto je problem:** očekivano ~5% lažnih „nalaza“.
* **Popravka:** Benjamini-Hochberg (već postoji u `api/routes_ui.py:257`) ili Holm; prikazati q-vrednost.
* **Dokaz:** test sa čistim šumom → 0 nalaza.

### M5. Nema CSP-a ni bezbednosnih zaglavlja
* **Gde:** `desktop/src-tauri/tauri.conf.json:13` ima `"csp": null`; backend ne šalje ni
  `Content-Security-Policy`, ni `X-Content-Type-Options`, ni `Referrer-Policy`.
* **Zašto je problem:** nema druge linije odbrane ako se u UI ubaci tuđi sadržaj (nazivi timova iz uvoza, tekst
  provajdera).
* **Popravka:**
  * backend šalje CSP: `default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; object-src 'none'; frame-ancestors 'none'; base-uri 'none'`;
  * Tauri dobija CSP za lokalni ekran za učitavanje;
  * `nosniff` i `no-referrer`.
* **Dokaz:** API test zaglavlja; ručna provera UI-ja i desktop smoke test u CI-ju.

### M6. Uvoz AdmiralBet kvota nema pregled, duplikate, proveru nemogućih kvota ni audit trag
* **Gde:** `data_collection/admiralbet/providers.py:91-134`, `api/main.py:631-639`.
* **Zašto je problem:**
  * isti meč sa drugačijim nazivom tima postaje drugi događaj;
  * zbir inverznih kvota manji od 1 (verovatna greška pri prepisivanju) se prihvata;
  * nema zapisa ko je šta i kad uvezao.
* **Popravka:**
  * režim „preview“ bez upisa;
  * provere: zbir inverznih kvota po tržištu (< 1,0 ili > 1,25 → greška ili upozorenje), mečevi u prošlosti,
    duplikati unutar uvoza i prema postojećim događajima (± 2 h, slični nazivi);
  * tabela `import_log` sa hash-om sadržaja.
* **Dokaz:** testovi za svaku proveru.

### M7. Poslovi i automatizacija nisu trajni
* **Gde:** `pipeline/jobs.py`: poslovi su samo u memoriji.
* **Zašto je problem:** gašenje aplikacije briše status; nema politike ponavljanja ni idempotentnosti na nivou
  posla. Direktiva, odeljak 9, traži trajni status, retry, timeout, otkazivanje i idempotentnost.
* **Popravka:** tabela `jobs`, retry sa backoff-om, ključ idempotentnosti. Paper i settlement su već idempotentni na
  nivou reda.
* **Dokaz:** test restarta (posao „running“ → „interrupted“, ponovo pokrenut bez duplikata).

### M8. Rezultat paper opklade nije zaštićen hash-om
* **Gde:** `learning/paper.py:29-31`: `FROZEN` ne sadrži rezultat, closing cenu, CLV ni P&L.
* **Zašto je problem:** originalna predikcija je zaštićena, ali rezultat može da se izmeni bez traga.
* **Popravka:** rešavanje se upisuje kao poseban zapis u lanac (`paper_settlements`, sa prethodnim hash-om).
* **Dokaz:** test: izmena rezultata u bazi → `verify` prijavljuje prekid.

### M9. Paper ledger nema eksplicitnu proveru „pre početka“
* **Gde:** `learning/paper.py:55-82`.
* **Zašto je problem:** danas se oslanja na to da `evaluate_event` odbija mečeve koji počinju za manje od 10 min.
  Druga putanja poziva (npr. budući posao) mogla bi da upiše opkladu posle početka.
* **Popravka:** `record_qualified` odbija svaki meč koji je već počeo ili počinje za manje od 10 min.
* **Dokaz:** test.

### M10. Tenis: „CLV“ je zapravo poređenje sa Pinnacle cenom iz istog trenutka
* **Gde:** `backtesting/tennis.py:76-88`; tennis-data.co.uk ne dokumentuje vreme snimanja kvota.
* **Popravka:** preimenovati u „edge vs Pinnacle (same source)“, ne CLV; prag dokaza za tenis podići na 500
  (`tennis.py:119` sada traži 100).
* **Dokaz:** izveštaj backtesta više ne koristi reč CLV za tenis.

### M11. De-vig: samo power metoda, a tiho se prelazi na multiplikativni
* **Gde:** `value_detection/devig.py:50-63`; `engine.py:139` uvek koristi podrazumevanu metodu.
* **Zašto je problem:** izbor metode nije validiran. Shin i tržišni konsenzus postoje, ali se ne porede. Kad se
  pređe na drugu metodu, to se nigde ne beleži.
* **Popravka:**
  * u backtestu uporediti power, Shin i multiplikativni prema ishodima (log loss na istim mečevima) i izabrati
    dokazano;
  * metoda se beleži uz svaku selekciju.
* **Dokaz:** tabela poređenja u izveštaju; test zapisa metode.

---

## 4. LOW

| ID | Gde | Problem | Popravka |
|---|---|---|---|
| L1 | `requirements.txt:6`, `probability_engine/calibration.py:33`, `football/model.py:58` | Kod koristi `LogisticRegression(alpha=…)`, a instalirana verzija je 1.10. Nisam proverio od koje verzije taj parametar postoji, a `requirements` dozvoljava ≥ 1.6. | Podići donju granicu na testiranu verziju. |
| L2 | `learning/registry.py` | Artefakti se čuvaju kao `pickle` u lokalnom folderu. Učitavanje tuđeg fajla izvršava kod. | Uz pickle čuvati SHA-256 u bazi i proveriti ga pre učitavanja. |
| L3 | `learning/settlement.py:110` | Tiket sa „push“ nogom se označava kao dobijen, ali ukupna kvota ostaje ista. | Isplatna kvota bez push nogu. |
| L4 | `backtesting/metrics.py:47-54` | Yield CI je iid bootstrap; opklade istog vikenda su zavisne. | Blok bootstrap po nedelji (već postoji u `blend_evidence`). |
| L5 | `learning/paper.py` | Hash lanac nije usidren izvan baze, pa ga napadač sa pristupom bazi može ponovo izračunati. | Izvoz glave lanca uz svaki backup i prikaz u UI-ju. Dokumentovati ograničenje. |
| L6 | UI „Live Sports“ | Ime sugeriše podatke uživo, a to je tabla uvezenih mečeva. | Preimenovati u „Event Board“ sa oznakom izvora i vremena uvoza. |
| L7 | `pipeline/training.py:90`, `probability_engine/tennis/model.py:11,15` | Neiskorišćeni importi (pyflakes). | Ukloniti. |

---

## 5. Statističke slabosti

1. **Nema signala iznad tržišta.** Model gubi 0,0164 log loss-a od Bet365 pre-match-a i 0,0201 od closing-a; w = 0
   na svim tržištima. Ovo je ključni nalaz i ne sme se sakriti novim algoritmima.
2. Nested izbor modela nije urađen (H2), a simulacija ne prati produkcijsku politiku (H1).
3. Nema uparenog testa između verzija modela na istim mečevima u registry-ju (H3). U `research/football_lab.py`
   postoji upareni bootstrap, ali se ne koristi za unapređenje.
4. CLV je nekonzistentan (H4); paper uzorak može biti duplo brojan (H6).
5. Nesigurnost verovatnoće je heuristička (H10).
6. Korelacija u tiketima nije izmerena (M2).
7. Nedostaju metrike koje direktiva traži uz svaki rezultat: profit factor, prosečan edge, p-vrednost yield-a,
   ECE po tržištu na jednom mestu.
8. Nedostaju objašnjive karakteristike koje bi mogle da nose signal: xG, postave i povrede, motivacija.
   Bez njih je teško pobediti closing liniju.

## 6. Slabosti izvora podataka

* **Nema istorijskih AdmiralBet kvota.** Backtest koristi Bet365 kao zamenu; marža i brzina AdmiralBet-a nisu
  poznate.
* The Odds API i API-Football nisu testirani sa pravim ključem; OddsPapi i Sportmonks nisu implementirani.
* tennis-data.co.uk ne dokumentuje vreme snimanja kvota (M10).
* Nedostaju provenance polja koja direktiva traži: vreme snimanja i vreme prikupljanja postoje za provajdere
  (`providers/provenance.py`), ali ne i za ručni uvoz kvota. Nema statusa validacije, poverenja ni poslednjeg
  viđenja (H5).
* Ne postoji prikaz konflikta kad se izvori ne slažu (AdmiralBet prema konsenzusu se samo koristi za degradaciju u
  `final_decision`).

## 7. Bezbednost

| Oblast | Stanje |
|---|---|
| Lokalni API | Samo 127.0.0.1, Host allow-list, odbijanje cross-site upisa, token po pokretanju u desktop režimu. U dev režimu bez tokena svaki lokalni proces može da poziva API (dokumentovano). |
| Tauri dozvole | Samo `core:default` i `notification:default`; bez pristupa fajlovima i shell-u. ✅ |
| CSP | ❌ nema (M5) |
| Tajne | Windows Credential Manager (keyring); nema ključeva u kodu ni u bundle-u (provereno ranije). ✅ |
| Zavisnosti | npm 0, pip-audit 0, cargo-audit 0 ranjivosti (3 upozorenja „unmaintained“) – mereno 20.12.2026. |
| Logovi | Token se ne loguje; nije urađena sistematska provera da logovi ne sadrže ključeve provajdera. |
| Backup | Dnevni; pre vraćanja se proverava `PRAGMA integrity_check` i pravi se sigurnosna kopija (`core/backup.py:44-66`). ✅ Nema SHA-256 zapisa koji bi otkrio izmenu fajla posle pravljenja. |
| Migracije | Verzionisane (v4); test nadogradnje sa početne šeme postoji (`tests/test_core.py:47`). ✅ |
| Instaler | Nepotpisan; bez auto-update-a; testiran samo na Windows VM-u u CI-ju. Nije spreman za produkciju. |

## 8. Pregled 16 agenata

| # | Agent | Šta stvarno radi | Ulazi i svežina | Ocena |
|---|---|---|---|---|
| 1 | `risk_gate` | kill switch, budžet, limiti | baza, sveže | ✅ (ali vidi H9) |
| 2 | `odds_ingestion` | čita AdmiralBet ponudu iz baze; web izvor je namerno ugašen | ručni uvoz | ⚠️ svežina meri promenu, ne viđenje (H5) |
| 3 | `model_loader` | učitava skupove i aktivne artefakte | lokalni CSV | ✅ |
| 4 | `data_quality` | starost kvota i skupova | odds_snapshots | ⚠️ pogrešna starost (H5); samo upozorava, a degradaciju radi `final_decision` |
| 5–7 | `football_intel`, `tennis_intel`, `basketball_intel` | isti kod parametrizovan sportom: mapiranje i predikcija | modeli | ✅ podela je opravdana (različiti modeli), nije dupliranje |
| 8 | `other_sports` | spisak mečeva bez modela → INSUFFICIENT MODEL DATA | događaji | ⚠️ trivijalan; može ostati kao zaseban jer je jasan |
| 9 | `value_detection` | jedini postavlja verovatnoće i kvalifikuje | predikcije, kvote | ❌ pada na nepotpunom tržištu (C1); kapija se isključuje (C2) |
| 10 | `reference_odds` | konsenzus drugih kladionica (The Odds API) | samo sa ključem | ⚠️ nikad testiran sa pravim ključem |
| 11 | `injury_check` | broj odsutnih igrača (API-Football) | samo sa ključem | ⚠️ nikad testiran sa pravim ključem; samo broji odsutne |
| 12 | `market_intel` | anotacija marže, pomeranja i konsenzusa | kandidati | ✅ nema odluka, samo podaci |
| 13 | `final_decision` | degradira zbog svežine, konsenzusa i povreda | kvalitet, povrede, tržište | ✅ može samo da degradira |
| 14 | `ticket_optimizer` | tiketi **i** upis u paper ledger | final | ⚠️ meša dve odgovornosti; ledger dobija zavisne opklade (H6) |
| 15 | `model_evaluation` | sažetak praćenih predikcija | predictions | ⚠️ čita prepisive redove (H8); duplira Performance Center |
| 16 | `report` | izveštaj runa | sve | ✅ |

**Kontradikcije:** `value_detection` može da kvalifikuje selekciju koju konsenzus tržišta (agent 10) ne podržava.
Rešenje je ugrađeno: kasniji agenti mogu samo da degradiraju, nikad da kvalifikuju, a orkestrator to proverava
(uz rupu M3).

**Preporuka:**
* ne dodavati agente radi broja;
* izdvojiti upis u paper ledger iz `ticket_optimizer` u zaseban korak „Paper Trading“, jer je to druga odgovornost
  sa trajnim efektom;
* `model_evaluation` preusmeriti na zamrznut ledger.

Kalibracija i korelacija ostaju funkcije u kodu, a ne zasebni agenti: to je deterministička matematika.

## 9. Odgovori na kontrolna pitanja iz direktive

| Pitanje | Odgovor |
|---|---|
| Rade li svih 16 agenata ono što im je dodeljeno? | Da, osim `value_detection` pri nepotpunom tržištu (C1). |
| Dobijaju li validne i sveže podatke? | Svežina se meri pogrešno (H5). |
| Ima li agenata koji samo ponavljaju informacije? | `model_evaluation` delimično duplira Performance Center. |
| Mogu li zaključci biti kontradiktorni? | Mogu, ali se razrešavaju pravilom „samo degradacija“ (uz M3). |
| Koristi li probability engine ono što tvrdi? | Da: Dixon-Coles, Elo, forma i SOT. Nema xG ni postava, i to je jasno navedeno. |
| Data leakage / look-ahead? | Fitovanje je ispravno (pre prozora). Look-ahead postoji u izboru modela (H2). |
| Jesu li backtestovi potpuno out-of-sample? | Predikcije jesu, izbor modela nije (H2), politika se razlikuje (H1). |
| Implied probability? | Ispravno (1/kvota). |
| De-vig? | Matematički ispravan (power, Shin); izbor metode nije validiran (M11). |
| EV i edge formule? | Ispravne: EV = p·kvota − 1, edge = p_adj − p_fair. |
| Korelacija u tiketima? | Ne računa se; nezavisnost je samo pretpostavljena (M2). |
| Kelly nad konzervativnom verovatnoćom? | U tiketima nad heurističkom pesimističnom (H10), u ledgeru ne. |
| Integritet paper ledgera? | Predikcije da, rezultati ne (M8). |
| CLV ispravan? | Ne (H4). |
| Benchmark? | Bet365 pre-match i closing u backtestu: ispravno. |
| Skriveni simulirani podaci u produkciji? | Pretpostavljena marža od 6% (M1) i heuristički `leg_sd` (H10). Lažnih kvota i rezultata nema. |
| Funkcije koje UI prikazuje kao završene, a nisu? | „Historical ROI … Real“ (H8), „Live Sports“ (L6). |
| Mrtav kod i neiskorišćeni endpointi? | Samo neiskorišćeni importi (L7). |

## 10. Nedostajući testovi

* Regresioni test za nepotpuna tržišta (C1) i orkestrator sa jednim lošim mečem.
* Test da se kapija validacije ne može isključiti (C2) i granice podešavanja (C3).
* Ekvivalencija politike backtesta i produkcije (H1); test leakage-a u izboru modela (H2).
* Registry: lošiji, jednak i bolji model (H3).
* CLV: zastareo closing, nepotpuno tržište (H4); svežina posle ponovnog uvoza (H5).
* Paper: jedna opklada po meču (H6), status validacije (H7), lanac rezultata (M8), provera pre početka (M9).
* Risk: dnevni limit po danu rešavanja, zabrana ponovnog rešavanja (H9).
* CSP zaglavlja (M5); provere uvoza (M6); trajni poslovi (M7).
* Frontend: nema nijednog automatskog frontend testa (postoje samo ručne Playwright provere i CI smoke test
  instalera).

## 11. Šta treba ukloniti ili redizajnirati

**Ukloniti**
* prekidač `filter.require_backtest` (C2);
* pretpostavljenu maržu od 6% (M1);
* oznaku „Real tracked predictions“ (H8).

**Redizajnirati**
* model registry (H3);
* CLV (H4);
* evidenciju svežine kvota (H5);
* paper validaciju (H7);
* nesigurnost i konzervativnu verovatnoću (H10);
* odvajanje paper upisa iz `ticket_optimizer`;
* Dashboard sa jasnim oznakama LIVE / HISTORICAL / SIMULATED / PAPER / REAL.

## 12. Plan

| Faza | Sadržaj |
|---|---|
| 1. Critical correctness | C1, C2, C3, H1, H2, H3, H4, H5, H6, H7, H8, H9, H10, M1, M8, M9; ponoviti fudbalski backtest na stvarnim podacima i prijaviti razliku |
| 2. Data infrastructure | M6 uvoz, provenance za ručni uvoz, konflikti izvora, provajderi sa pravim ključem (traži potvrdu korisnika za plaćene API-je) |
| 3. Quantitative research | M11 de-vig, M2 korelacija, istraživanje modela uz kapiju dokaza |
| 4. Value i tiketi | konzervativne verovatnoće u rangiranju, objašnjenja |
| 5. Automation | M7 trajni poslovi, raspored, izveštaji |
| 6. Desktop hardening | M5 CSP, potpisivanje (traži sertifikat), backup verifikacija, M3 |
| 7. Final audit | ceo test paket, statistički i bezbednosni pregled, provera dokumentacije |

Nijedna faza ne podrazumeva da će model postati isplativ. Cilj faze 1 je da merenje bude ispravno i da sistem ne
može da preporuči nešto što nije dokazano.

---

## 13. Status posle faze 1 (critical correctness), 20.12.2026

Testovi: `pytest` **170 passed** (130 ranijih, deo prilagođen strožim pravilima, + 40 novih u
`tests/test_phase1_correctness.py`); `pyflakes app` čist; `npm run build` čist; migracija v4 → v5 proverena na kopiji
stare baze; browser QA na svih 18 stranica bez neočekivanih grešaka (detalji u `documentation/TESTING_REPORT.md`).

### Nalazi

✅ ispravljeno i pokriveno testom · ⚠️ delimično · ❌ otvoreno

| Nalaz | Status | Šta je urađeno | Dokaz (test) |
|---|---|---|---|
| C1 nepotpuno tržište ruši analizu | ✅ | Fer cena samo iz kompletne ponude (`value_detection/fair.py`); dupla šansa iz kompletne 1X2; nepotpuna selekcija ide u „unpriced“ sa razlogom; greška jednog događaja ne ruši korak (upozorenje + `event_errors`) | `test_c1_*` |
| C2 kapija može da se isključi | ✅ | Prekidač uklonjen iz koda, podešavanja i UI-ja; migracija briše staru vrednost; API odbija ključ | `test_c2_*`, migracija v5 |
| C3 podešavanja bez granica | ✅ | `validate_settings`: tipovi, granice, NaN/inf, izbori, min < max kvota, https; API 400; svaka izmena u `audit_log` | `test_c3_*` |
| H1 backtest simulira drugu politiku | ✅ | Simulacija koristi kapiju značajnosti po sezoni i EV na donjoj granici težine | `test_h1_h2_*` |
| H2 izbor modela na istim sezonama | ✅ | Nested izbor 1X2 modela i O/U kalibracije; pošten log loss u izveštaju i artefaktu | `test_h1_h2_*`, ponovljen backtest |
| H3 registry pušta lošiji model | ✅ | Upareni nedeljni blok-bootstrap na zajedničkim mečevima; aktivacija samo ako je CI < 0; ručna aktivacija sa obrazloženjem i audit zapisom; oznaka MARKET-VALIDATED / NOT; stari modeli bez zapisa prikazuju se kao NOT MARKET-VALIDATED | `test_h3_*`, `test_legacy_model_*` |
| H4 CLV i provera closing-a | ✅ | `learning/closing.py`: closing samo ako je viđen ≤ 90 min pre početka; CLV = kvota × fer closing − 1 | `test_h4_*` |
| H5 starost kvote | ✅ | `odds_snapshots.last_seen_at`, ažurira se i kad se cena ne promeni | `test_h5_*` |
| H6 zavisne selekcije u paper ledgeru | ✅ | Jedna paper opklada po događaju (kod + okidač) | `test_h6_*` |
| H7 nema NOT VALIDATED statusa | ✅ | `validation_status`: 500 opklada, CLV pokrivenost i znak, yield i blok-bootstrap CI, koncentracija po ligi, stabilnost, benchmark | `test_h7_*` |
| H8 „Real“ praćene predikcije | ⚠️ → ✅ u fazi 2 | Oznake TRACKED / PAPER / REAL u API-ju i UI-ju; „Historical win rate“ uklonjen. **Otvoreno:** red u `predictions` se i dalje ažurira do početka meča; zamrznuti originali postoje samo u paper ledgeru | browser QA, `test_api` |
| H9 risk engine | ✅ | Opklada se rešava jednom (409 na ponovni pokušaj); ispravka traži razlog i ide u audit; dnevni limit po lokalnom danu (Europe/Belgrade) rešavanja | `test_h9_*` |
| H10 heuristička nesigurnost uloga | ✅ | Konzervativna verovatnoća iz donje granice težine; Kelly na njoj; oznaka EXPERIMENTAL dok strategija nije validirana | `test_h10_*`, `test_value_tickets_risk` |
| M1 pretpostavljena marža 6% | ✅ | Uklonjena; bez kompletne ponude nema fer cene | `test_c1_*` |
| M2 korelacija se ne računa | ❌ → ✅ u fazi 3 | Faza 3 | — |
| M3 invarijante orkestratora | ❌ → ✅ u fazi 6 | Faza 6 | — |
| M4 višestruko testiranje u error patterns | ❌ → ✅ u fazi 3 | Faza 3 | — |
| M5 CSP | ❌ → ✅ u fazi 6 | Faza 6 | — |
| M6 uvoz kvota | ❌ → ✅ u fazi 2 | Faza 2 | — |
| M7 trajni poslovi | ❌ → ✅ u fazi 5 | Faza 5 | — |
| M8 rezultat paper opklade bez hash-a | ✅ | Tabela `paper_settlements` sa sopstvenim hash lancem; `verify_chain` proverava oba lanca i usklađenost | `test_m8_*` |
| M9 provera „pre početka“ | ✅ | ≥ 10 min pre početka, u kodu i okidaču | `test_m9_*` |
| M10 tenis „CLV“ | ⚠️ → ✅ u fazi 7 | Izveštaj navodi da je to benchmark prema Pinnacle, ne verifikovan CLV; prag dokaza podignut na 500; ključ u izveštaju se i dalje zove `clv` (u fazi 7 preimenovan u `edge_vs_pinnacle`, sekcija 19) | `test_tennis_backtest_on_simulation` |
| M11 de-vig | ⚠️ → ✅ u fazi 3 | Metoda se bira u podešavanjima (validirano), vraća se upotrebljena metoda i čuva uz paper opkladu. **Otvoreno:** poređenje metoda na istorijskim ishodima (faza 3). Usput primećeno na simulaciji: kada kladionica koristi proporcionalnu maržu, a sistem power de-vig, „tržište“ posle de-viga je pristrasno i težina modela izlazi značajna (w = 0,25, CI [0,15; 0,33]) iako tržište zna tačne verovatnoće. Izbor metode zato direktno utiče na kapiju dokaza | `test_c1_*`, `test_paper`, `test_tennis_backtest_on_simulation` (→ ✅ u fazi 3) |
| L1–L6 | ❌ → L3, L4 ✅ u fazi 3; L1, L2 ✅ u fazi 6; L6 ✅ u fazi 7; L5 ⚠️ | L4 delimično: paper yield CI je sada blok-bootstrap po nedelji; backtest yield CI je i dalje iid (→ L3 i L4 ✅ u fazi 3) | — |
| L7 neiskorišćeni importi | ✅ | Uklonjeni | `pyflakes app` |

### Statistički rezultat faze 1 (stvarni podaci)

Fudbalski backtest je ponovljen na istim stvarnim podacima kao backtest #3 (football-data.co.uk, 8 liga, n = 9.918):

| 1X2 | Log loss |
|---|---|
| Ranije prijavljeno (izbor `lr` preko svih sezona) | 0,9887 |
| **Pošteno, nested izbor (dc, dc, lr, lr)** | **0,9907** |
| Bet365 pre-match | 0,9723 |
| Closing line | 0,9686 |

* Težina modela prema tržištu: 1X2 i DC w = 0, CI [0; 0]; O/U 2,5 w = 0, CI [0; 0,15]; nijedna nije značajna.
* Simulacija klađenja sa produkcionom politikom: **0 opklada**.
* **Statističke performanse modela se nisu poboljšale.** Poboljšano je merenje: ranija brojka je bila za 0,0020
  previše optimistična zbog izbora modela na istim sezonama. Ispravan izlaz ostaje **NO BET**.

### Status po pet kategorija posle faze 1

| Komponenta | Implementirano | Pokriveno testovima | Testirano sa stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| Fudbal (Dixon-Coles + stacker, nested izbor) | ✅ | ✅ | ✅ istorija 2021–2027 | ❌ gubi od tržišta | ❌ |
| Tenis (surface Elo, nested kalibracija) | ✅ | ✅ | ⚠️ samo rezultati, bez kvota | ❌ | ❌ |
| Value engine (kompletna ponuda, kapija uvek uključena, konzervativni EV) | ✅ | ✅ | ❌ nema stvarnih AdmiralBet kvota | ❌ | ⚠️ ispravno odbija; nije provereno uživo |
| Closing line i CLV | ✅ | ✅ | ❌ | ❌ | ⚠️ zavisi od osvežavanja kvota pred početak |
| Paper ledger (jedna po događaju, dva hash lanca, validacija) | ✅ | ✅ | ❌ 0 opklada | ❌ NOT VALIDATED | ⚠️ |
| Model registry (paired bootstrap, obrazložena aktivacija) | ✅ | ✅ | ⚠️ samo kroz backtest | — | ⚠️ |
| Risk management (settle-once, audit, lokalni dan) | ✅ | ✅ | ❌ | — | ⚠️ |
| Podešavanja (granice, audit) | ✅ | ✅ | ✅ browser QA | — | ⚠️ |
| Desktop instaler | ✅ | ✅ CI (stara verzija koda) | ✅ Windows VM u CI-ju | — | ❌ nepotpisan, bez fizičkog Windows testa, CSP otvoren |

Komponente koje faza 1 nije dirala zadržavaju status iz sekcije 0.

### Sledeći prioritet

Faza 2 (data infrastructure): pregled i provera uvoza AdmiralBet kvota (M6), provenance i konflikti izvora,
redovno osvežavanje kvota pred početak da bi CLV bio merljiv. Plaćeni API-ji i ključevi samo uz potvrdu korisnika.

---

## 14. Status posle faze 2 (data infrastructure), 20.12.2026

Testovi: `pytest` **189 passed** (+19 u `tests/test_phase2_data.py`); `pyflakes app` i `npm run build` čisti;
migracija v4 → v6 proverena na kopiji stare baze; browser QA bez grešaka (`documentation/TESTING_REPORT.md`, 0a).

| Stavka | Status | Šta je urađeno | Dokaz (test) |
|---|---|---|---|
| M6 uvoz kvota bez provera | ✅ | `data_collection/admiralbet/importer.py`: pregled bez upisa; odbija tržište sa zbirom inverznih kvota < 1,0 (dupla šansa < 2,0), duplu šansu koja nije kraća od svojih ishoda, kontradiktorne O/U linije, isti red sa različitim kvotama, meč koji je počeo, `seen_at` u budućnosti, stariji od 24 h ili posle početka; upozorava na neobičnu maržu, nepotpuno tržište, vrlo visoke kvote, start > 30 dana, isti sadržaj uvezen ranije, promenu početka, ista imena sa drugim početkom, slična imena i zamenjene timove | `test_sure_profit_*`, `test_double_chance_*`, `test_over_under_*`, `test_conflicting_*`, `test_started_*`, `test_unreadable_*` |
| Duplikati događaja | ✅ | Isti sport, ista imena posle normalizacije (velika slova, kvačice, interpunkcija, „FC“, „F.C.“) i početak u razmaku do ±2 h = isti događaj. Slična imena se nikad ne spajaju automatski | `test_same_match_*`, `test_similar_names_*` |
| Provenance ručnog uvoza | ✅ | `import_log` (SHA-256 sadržaja, brojevi, sve greške i upozorenja), `odds_snapshots.import_id`, `captured_at` = kada je kvota viđena, `collected_at` = kada je uvezena | `test_commit_stores_with_provenance`, `test_seen_at_history_*` |
| Nepromenljivost podataka | ✅ | Okidači: import log i istorija predikcija samo dopisivanje; zabeležena kvota se ne menja i ne briše, `last_seen_at` ide samo napred | `test_import_log_and_prices_are_immutable` |
| H8 prepisivanje predikcija | ✅ | `prediction_history` čuva svako stanje koje se razlikuje od prethodnog; vreme i kvota prve kvalifikacije se ne mogu prepisati; rešena predikcija je zamrznuta; brisanje odbijeno; migracija prenosi postojeće predikcije kao prvo poznato stanje | `test_prediction_history_*`, `test_migration_v6_*` |
| Merljiv CLV | ⚠️ | *Closing capture* pokazuje kojim mečevima (otvorena paper opklada ili kvalifikovana selekcija) treba ponovni uvoz u poslednjih 90 min; Paper Trading upozorava. **Otvoreno:** nema automatskog izvora AdmiralBet kvota, pa zavisi od korisnika | `test_closing_coverage_statuses` |
| Konflikti izvora | ⚠️ | Tabela *Sources* na stranici meča: AdmiralBet fer verovatnoća prema konsenzusu drugih kladionica, konflikt iznad 5 p.p. **Otvoreno:** konsenzus postoji samo uz The Odds API ključ, koji nije podešen; nikad nije testirano sa pravim odgovorom | `test_source_comparison_flags_disagreement` |
| Provajderi sa pravim ključem | ❌ | Nije rađeno: traži nalog i ključ korisnika (The Odds API, API-Football) | — |

### Status po pet kategorija posle faze 2 (samo promenjene komponente)

| Komponenta | Implementirano | Pokriveno testovima | Testirano sa stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| Ručni uvoz AdmiralBet kvota (provere, pregled, import log) | ✅ | ✅ | ❌ nijedna stvarna AdmiralBet kvota nije uvezena | — | ⚠️ ispravno odbija očigledne greške; verovatna pogrešna cifra se ne može otkriti |
| Istorija predikcija | ✅ | ✅ | ⚠️ migracija na kopiji test baze | — | ⚠️ |
| Closing capture | ✅ | ✅ | ❌ | — | ⚠️ zavisi od ručnog uvoza pred početak |
| Poređenje izvora | ✅ | ✅ simuliran konsenzus | ❌ nema ključa | — | ❌ |

### Statistički efekat

Faza 2 ne menja model ni odluke o klađenju, pa nema statističkog poboljšanja. Ono što omogućava: da se paper CLV
uopšte meri (uz ponovni uvoz pred početak) i da se loši prepisi ne pretvore u lažnu „vrednost“. Tržište sa zbirom
< 1,0 bi ranije prošlo, a posle de-viga bi svaka njegova selekcija imala pozitivan EV prema fer ceni (preporuku bi
i dalje sprečila kapija validacije, ali bi se lažni EV video u prikazu i u istraživanju); sada se odbija.

### Sledeći prioritet

Faza 3 (quant research): poređenje de-vig metoda (power, Shin, multiplikativni) na istorijskim ishodima (M11; u
fazi 1 je pokazano da izbor metode menja kapiju dokaza), korelacija u tiketima (M2), korekcija za višestruko
testiranje (M4). Bez plaćenih servisa.

---

## 15. Status posle faze 3 (quant research), 20.12.2026

Samo lokalni podaci (football-data.co.uk, preuzeti fajlovi), bez plaćenih servisa i bez novih naloga.
Testovi: `pytest` **213 passed** (+24 u `tests/test_phase3_research.py`, svi na simuliranim podacima sa poznatim
procesom); `pyflakes app` i `npm run build` čisti; migracija v6 → v7 proverena na kopiji baze iz faze 2 i v0 → v7 na
kopiji najstarije baze; browser QA bez grešaka (`documentation/TESTING_REPORT.md`, 0b).

| Stavka | Status | Šta je urađeno | Dokaz (test) |
|---|---|---|---|
| M11 de-vig | ✅ | `research/devig_study.py`: multiplikativni, aditivni, power i Shin na **42.066** stvarnih mečeva (22 lige, 2021–2026), pet izvora cena (Bet365 i Pinnacle pre-match i closing, prosek tržišta), 1X2 i O/U 2,5. Razlika log loss-a po meču prema power, uparena, sa nedeljnim blok-bootstrap CI. Pravilo odluke upisano u kod pre pokretanja. **Rezultat: power ostaje podrazumevan** (najbolji na primarnim podacima; Shin i multiplikativni značajno lošiji) | `test_devig_study_finds_the_generating_method_*`, `test_devig_decision_*`, `test_fair_matrix_equals_production_devig` |
| M2 korelacija u tiketima | ✅ | `research/correlation_study.py`: korelacija standardizovanih reziduala ishoda (prema de-vig closing ceni) između različitih mečeva istog dana, posebno ista liga i različite lige, za H/D/A/O25/U25, CI nedeljnim blok-bootstrapom. Na 42.037 mečeva: apsolutna vrednost phi ≤ 0,0044, **svi CI sadrže 0**. Tiket-builder: donja granica CI (najviše 0) kroz Gaussian copulu, tačan proračun (Genz); ista liga i dan bez izmerenog para → odbijeno; noge sa istim timom → odbijeno | `test_correlation_study_detects_a_planted_*`, `test_same_league_same_day_needs_evidence`, `test_legs_sharing_a_team_*`, `test_positive_correlation_never_raises_*` |
| M4 višestruko testiranje | ✅ | `error_patterns`: dvostrani z-test po segmentu, Benjamini-Hochberg preko svih testiranih segmenata, prikaz samo za q ≤ 0,05; UI prikazuje q i broj testiranih segmenata. Jedna implementacija BH (uklonjen duplikat iz `routes_ui.py`) | `test_error_patterns_on_noise_report_nothing`, `test_error_patterns_find_a_real_deviation`, `test_bh_q_values` |
| L3 push noga | ✅ | Sistemski tiket sa push nogom: `payout_odds` = proizvod kvota dobijenih nogu; sve push → void (1,0); stari tiketi bez kvota nogu → nepoznato (NULL), ne izmišlja se. Stvarna opklada: dugme „Won (void leg)…“ upisuje stvarnu isplatnu kvotu (> 1 i ≤ zabeležene); P&L u Performance Center-u se čita iz zabeleženog P&L-a | `test_system_ticket_with_push_leg_*`, `test_user_bet_payout_odds`, `test_api_research_and_payout` |
| L4 iid yield CI u backtestu | ✅ | `betting_summary`: kada sve opklade imaju datum, yield i CLV CI su nedeljni blok-bootstrap; metoda se navodi u izveštaju | `test_weekly_block_ci_is_wider_for_clustered_bets` |
| Nove metrike | ✅ | profit factor, prosečna procenjena ivica (`avg_edge`, označena kao procena), jednostrana p-vrednost yield-a iz blok-bootstrapa | `test_profit_factor_avg_edge_and_p_value` |
| Čuvanje studija | ✅ | Tabela `research_studies` (migracija v7): samo dopisivanje, SHA-256 rezultata; studija čiji tekst ne odgovara hešu se ne koristi. Studije se pokreću posle svakog treniranja fudbala, iz CLI-ja (`research`) i dugmetom u Model Intelligence | `test_studies_are_append_only_and_checked` |

### De-vig: rezultat na stvarnim podacima

Razlika log loss-a prema power (negativno = bolje od power), uparena po meču, 95% CI nedeljnim blok-bootstrapom:

| Cene | Tržište | n | Marža | power | Shin | multiplikativni | aditivni |
|---|---|---|---|---|---|---|---|
| **Bet365 pre-match (odlučuje)** | 1X2 | 41.973 | 6,8% | **0,99795** | +0,00014 [+0,00002; +0,00026] | +0,00084 [+0,00048; +0,00117] | +0,00001 [−0,00006; +0,00007] |
| Bet365 pre-match | O/U 2,5 | 41.968 | 5,5% | **0,67683** | +0,00003 [−0,00002; +0,00008] | +0,00017 [+0,00003; +0,00031] | +0,00003 [−0,00002; +0,00008] |
| Bet365 closing | 1X2 | 42.036 | 6,8% | 0,99439 | +0,00013 [−0,00001; +0,00026] | +0,00086 [+0,00047; +0,00121] | −0,00001 [−0,00008; +0,00006] |
| Pinnacle pre-match | 1X2 | 33.981 | 4,1% | 0,99785 | +0,00006 [−0,00002; +0,00015] | +0,00046 [+0,00022; +0,00072] | −0,00002 [−0,00007; +0,00002] |
| Pinnacle closing | 1X2 | 34.065 | 3,5% | 0,99435 | +0,00004 [−0,00005; +0,00012] | +0,00036 [+0,00012; +0,00059] | −0,00003 [−0,00009; +0,00002] |
| Prosek tržišta pre-match | 1X2 | 42.021 | 6,7% | 0,99751 | +0,00013 [+0,00002; +0,00025] | +0,00091 [+0,00058; +0,00124] | −0,00004 [−0,00011; +0,00002] |

* Multiplikativni je značajno lošiji na svakom izvoru za 1X2: precenjuje autsajdere (posmatrano − predviđeno
  −2,5 p.p. ispod 10%) i potcenjuje favorite (+4,6 p.p. između 65% i 80%). Power ima najmanju sistematsku grešku.
* Aditivni je praktično isti kao power (CI oko 0) i u ovim podacima nijednom nije dao verovatnoću ≤ 0, ali ostaje
  samo istraživački jer na dugim kvotama mora da se odseca.
* **Efekat na kapiju dokaza** (Dixon-Coles walk-forward, 8 glavnih liga, 12.881 meč, Bet365 pre-match 1X2): težina
  modela je w = 0, CI [0; 0] uz sve tri produkcione metode. Izbor de-viga ne menja zaključak da model ne dodaje
  informaciju tržištu. Upozorenje iz faze 1 (pogrešna metoda može da napravi lažnu značajnost) ostaje teorijski
  tačno; na stvarnim podacima power je metoda koja najbolje opisuje marže kladionica, pa ovde to nije slučaj.
* Ograničenje: studija je urađena na Bet365/Pinnacle cenama, ne na AdmiralBet cenama (nema ih istorijski). Ako
  AdmiralBet raspoređuje maržu drugačije, zaključak se ne prenosi automatski.

### Korelacija: rezultat na stvarnim podacima

42.037 mečeva sa closing cenama (Pinnacle 33.986, Bet365 8.051); ~100 hiljada parova iste lige istog dana i
~1,3 miliona parova različitih liga istog dana; 243–249 nedelja. Prosek z² po tipu 0,979–1,010 (reziduali su dobro
standardizovani). Izbor parova:

| Odnos | H·H | D·D | A·A | O25·O25 | H·A | H·O25 |
|---|---|---|---|---|---|---|
| Ista liga, isti dan | −0,0006 [−0,0068; +0,0057] | −0,0044 [−0,0104; +0,0016] | +0,0006 [−0,0054; +0,0066] | −0,0011 [−0,0068; +0,0045] | −0,0021 [−0,0067; +0,0023] | +0,0006 [−0,0037; +0,0052] |
| Različite lige, isti dan | +0,0015 [−0,0003; +0,0032] | −0,0005 [−0,0020; +0,0011] | +0,0001 [−0,0016; +0,0019] | +0,0014 [−0,0004; +0,0033] | −0,0012 [−0,0026; +0,0002] | −0,0003 [−0,0016; +0,0009] |

Nijedan od 10 nezavisno izmerenih parova tipova (H, D, A, O25; U25 je izveden kao −O25), ni u jednom od dva odnosa, nema CI koji isključuje 0. Raniji „istraživački“ navod iz faze 0
(|r| < 0,01) je sada potvrđen skriptom u repozitorijumu i testom koji proverava da metoda pronalazi podmetnutu
zavisnost. Upotreba u tiketu je namerno konzervativna: koristi se donja granica CI (npr. −0,0068 za H·H iste lige),
pa se verovatnoća dublova blago smanjuje, nikad ne povećava.

### Status po pet kategorija posle faze 3 (samo promenjene komponente)

| Komponenta | Implementirano | Pokriveno testovima | Testirano sa stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| De-vig (power, izbor potvrđen) | ✅ | ✅ | ✅ 42.066 mečeva | ✅ za Bet365/Pinnacle cene; ❌ za AdmiralBet cene (nema istorije) | ⚠️ |
| Zavisnost u tiketima (copula, ista liga, isti tim) | ✅ | ✅ | ✅ studija na 42.037 mečeva; ❌ nijedan stvarni tiket (NO BET) | ✅ fudbal 1X2 i O/U 2,5; ❌ ostala tržišta, tenis, košarka | ⚠️ |
| Error patterns (BH) | ✅ | ✅ | ❌ nema rešenih predikcija | — | ⚠️ |
| Isplata tiketa sa push nogom | ✅ | ✅ | ❌ | — | ⚠️ |
| Backtest metrike (blok CI, p, profit factor) | ✅ | ✅ | ⚠️ fudbalski backtest ima 0 opklada, pa nema šta da se prikaže | — | ⚠️ |

### Statistički efekat

Faza 3 **ne poboljšava model**: kapija dokaza ostaje zatvorena (w = 0 uz svaki de-vig), ispravan izlaz je i dalje
**NO BET**. Šta je dobijeno: (1) izbor de-vig metode više nije pretpostavka nego izmeren rezultat, (2) tiketi više
ne zavise od neproverene nezavisnosti (izmereno, i uz konzervativnu upotrebu), (3) error patterns više ne prijavljuju
slučajne „nalaze“ (simulirani šum, 40 testiranih segmenata: stari prag |z| ≥ 2 bi prijavio 2 lažna nalaza, posle BH korekcije 0), (4) intervali u backtestu ne potcenjuju
nesigurnost kada su opklade iste nedelje zavisne.

### Otvoreno posle faze 3

* M10 (ključ `clv` u tenis izveštaju), L1 (donja granica scikit-learn), L2 (heš pickle artefakata), L5 (sidro hash
  lanca), L6 (naziv „Live Sports“).
* Korelacija za tenis i košarku nije izmerena (nema podataka sa kvotama); zato se noge istog turnira/lige istog dana
  u tim sportovima ne kombinuju.

### Sledeći prioritet

Faza 4 (value/ticket engine): pregled celog toka od kandidata do tiketa sa novim pravilima zavisnosti, granice
izloženosti po ligi i danu, i jasno prikazivanje zašto je kombinacija odbijena.

## 16. Status posle faze 4 (value and ticket engine), 20.12.2026

Samo lokalni podaci, bez plaćenih servisa. Testovi: `pytest` **230 passed** (+17 u
`tests/test_phase4_value_tickets.py`, svi na simuliranim podacima); `pyflakes app` i `npm run build` čisti; migracija
v7 → v8 proverena na kopiji QA baze iz faze 3; browser QA bez grešaka (`documentation/TESTING_REPORT.md`, 0c).

| Stavka | Status | Šta je urađeno | Dokaz (test) |
|---|---|---|---|
| Interval nesigurnosti verovatnoće | ✅ | Za svaku selekciju: interval p = w'·model + (1−w')·f preko w' ∈ [w_lo, w_hi] (95% CI težine modela) i f ∈ [najniža, najviša] fer verovatnoća tri produkcione de-vig metode (power, Shin, multiplikativni). **Konzervativna verovatnoća = donji kraj intervala**, EV interval = interval × kvota − 1. Ranije je konzervativna verovatnoća uzimala u obzir samo težinu, ne i izbor de-viga | `test_interval_brackets_the_estimate_and_the_conservative_is_its_lower_end`, `test_conservative_probability_uses_the_lowest_fair_price_across_devig_methods`, `test_probability_interval_and_kelly_growth_helpers` |
| Sedam kapija (sekcija 5 direktive) | ✅ | Data quality, Model validation, Probability uncertainty, Market comparison, EV threshold, Freshness, Risk. Svaka ima status pass / fail / not evaluated i obrazloženje. Selekcija je kvalifikovana **tačno onda kada nijedna kapija ne padne**. Final Decision agent (cena starija od limita, zastareo dataset, konsenzus drugih kladionica, povrede) može samo da obori kapiju, nikad da je propusti | `test_qualified_exactly_when_no_gate_fails`, `test_each_check_fails_its_own_gate`, `test_final_decision_findings_fail_the_right_gate` |
| Ocena dokaza umesto „confidence“ | ✅ | NOT VALIDATED / NOT QUALIFIED / LOW / MEDIUM / HIGH. Računa se samo iz postojećih dokaza: validirana težina, sve kapije prošle (LOW); + konzervativni EV ≥ min EV, data quality ≥ 75 i proverena starost AdmiralBet cene (MEDIUM); + konsenzus drugih kladionica koji se slaže i validirana paper strategija (HIGH). **Visina verovatnoće ne utiče na ocenu.** Uz ocenu stoji spisak onoga što nedostaje za višu ocenu | `test_grade_is_never_derived_from_the_size_of_the_probability` |
| Rangiranje po konzervativnim brojevima | ✅ | Rang = očekivani log-rast pri punom Kelly-ju na konzervativnoj verovatnoći (bp po opkladi). Selekcija čija vrednost nestaje na donjem kraju intervala ima rang 0, koliko god joj je tačkasti EV visok. Value Bets, „best per event“ i API (`/api/value-bets`) sortiraju po konzervativnom EV | `test_ranking_uses_the_conservative_probability_not_the_point_ev` |
| Tiketi: rangiranje i dodatne noge | ✅ | Kombinacije se rangiraju po log-rastu na konzervativnoj zajedničkoj verovatnoći. Tiket sa k nogu se prihvata samo ako je na tom merilu bolji od svakog (k−1) podskupa: noga se ne dodaje da bi samo podigla kvotu | `test_a_leg_is_added_only_if_it_raises_the_conservative_growth` |
| Zavisnost: osnova procene | ✅ | Svaki par nogu ima osnovu: `rule` (isti događaj, isti tim → nikad), `measured` (izmereno, studija iz faze 3), `supported_indirectly` (različiti dani; ista vrsta selekcija izmerena za isti dan), `assumed` (nije izmereno) ili `unmeasured` (ista liga i dan bez merenja → odbijeno). **Ako je bar jedan par samo pretpostavljen, tiket se prikazuje, ali bez predloga uloga** | `test_no_combination_when_the_dependence_is_not_measured` (from 0.5.2 the rule is stricter: no combination at all instead of no stake) |
| Limiti izloženosti | ✅ | Zbir predloženih uloga jednog run-a po događaju (`risk.max_stake_pct`, 2%), po ligi (`risk.max_league_exposure_pct`, 4%) i po danu meča (`risk.max_daily_exposure_pct`, 6%); limit postavljen ispod užeg se podiže na uži. Najviše `tickets.max_legs_per_league` (2) noge iste lige po tiketu. Sva tri limita su u Settings | `test_exposure_caps_per_event_league_and_day`, `test_cap_below_a_narrower_cap_is_raised_to_it`, `test_league_concentration_limit` |
| Objašnjenja i izveštaj odbijanja | ✅ | Svaki tiket: „Why this ticket“ (verovatnoća i konzervativna verovatnoća, EV i konzervativni EV, mesto u rangu, poređenje sa manjim tiketima), osnova uloga, izloženost posle tiketa, rizici i pretpostavke. Ispod tiketa: zašto su ostale kombinacije odbijene, po profilu i razlogu, sa najviše 3 primera i spiskom parova koji se nikad ne kombinuju | `test_tickets_explain_themselves_and_rejections_are_counted`, `test_profile_limits_are_reported_with_examples`, `test_pipeline_stores_ticket_explanations_and_the_rejection_report` |
| Čuvanje konzervativnih vrednosti | ✅ | Migracija v8: `conservative_prob` i `ev_conservative` u `predictions` i `prediction_history` (istorija i dalje samo dopisivanje). Kapije, ocena i interval su u `reasons_json` svake predikcije | `test_migration_v8_and_the_history_keeps_the_conservative_values` |
| UI | ✅ | Value Bets: kolone Conservative i „Cons. EV (range)“, Evidence (ocena), dugme „7 gates“ sa svim kapijama. Explain prozor: tačka „Uncertainty“, ocena i kapije. Tiketi: konzervativna verovatnoća, ocena po nozi, „Why this ticket“, osnova uloga, izloženost, izveštaj odbijanja. Kapije i ocena se ne šalju LLM-u | browser QA (TESTING_REPORT 0c) |

### Replay na stvarnim podacima (samo istraživanje)

Dixon-Coles walk-forward, 8 glavnih liga (D1, E0, E1, F1, I1, N1, P1, SP1), **12.881 meč**, 30.07.2022 – 14.12.2026,
Bet365 pre-match 1X2, power de-vig, prag EV 3%. Dokaz o težini modela: w = 0, CI [0; 0], nije značajno. Yield sa
95% CI nedeljnim blok-bootstrapom:

| Politika | Opklada | Yield [95% CI] | Prosečna kvota |
|---|---|---|---|
| Naivno: model EV ≥ 3% (bez skupljanja ka tržištu) | 10.543 | **−11,15%** [−14,54%; −8,07%] | 4,17 |
| Tačkasta težina bez dokaza (w = 0,35) | 2.812 | **−13,95%** [−19,81%; −8,04%] | 4,11 |
| Faza 4 (konzervativna verovatnoća + kapije) | **0** | — | — |
| Faza 4 bez kapije validacije | 0 | — | — |

* Selekcija sa pozitivnim konzervativnim EV: **0**. Ispravan izlaz je NO BET.
* Pošteno: gubitak izbegava pre svega kapija validacije iz faze 1 (uz w = 0 konzervativna verovatnoća je najniža
  fer cena, pa je konzervativni EV uvek negativan, otprilike minus marža). Faza 4 dodaje interval, rangiranje i kontrole
  tiketa; **ne pokazuje nikakvu prednost** i ne može je pokazati dok model ne prođe kapiju validacije.
* Raspon fer verovatnoće između power, Shin i multiplikativnog (deo intervala): medijana 0,58 p.p., p95 2,21 p.p.,
  maks. 6,51 p.p. Po implied verovatnoći: 0–0,2 medijana 1,15 (n = 5.283); 0,2–0,4 0,36; 0,4–0,6 0,68;
  0,6–0,8 1,91; **0,8–1,0 3,18 p.p.** (p95 4,97, n = 821). Kod velikih favorita samo izbor de-viga može da obriše
  edge od 3 p.p.; zato interval uključuje i taj raspon.

### Status po pet kategorija posle faze 4 (samo promenjene komponente)

| Komponenta | Implementirano | Pokriveno testovima | Testirano sa stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| Interval i konzervativna verovatnoća | ✅ | ✅ | ✅ replay 12.881 meča; ❌ AdmiralBet cene (nema istorije) | ❌ nema validiranog tržišta, pa nema šta da se meri | ⚠️ |
| Sedam kapija | ✅ | ✅ | ✅ QA na uzorku ponude (11 selekcija, sve NOT VALIDATED) | — (pravila, ne model) | ⚠️ |
| Ocena dokaza | ✅ | ✅ | ⚠️ samo NOT VALIDATED je dostižna danas | — | ⚠️ |
| Rangiranje selekcija i tiketa | ✅ | ✅ | ❌ nema kvalifikovanih selekcija | ❌ | ⚠️ |
| Limiti izloženosti, osnova zavisnosti | ✅ | ✅ | ❌ nema stvarnih tiketa | — | ⚠️ |
| Objašnjenja i izveštaj odbijanja | ✅ | ✅ | ⚠️ prikaz proveren na simuliranim tiketima (jasno označeno) | — | ⚠️ |

### Otvoreno posle faze 4

* Nezavisnost nogu različitih dana je samo posredno podržana (merenje istog dana), nije direktno izmerena.
* Limiti izloženosti važe za predloge jednog run-a; otvorene stvarne opklade pokriva RiskManager (dnevni limit,
  budžet), ali limit po ligi i danu ne sabira predloge različitih run-ova.
* MEDIUM i HIGH danas nisu dostižni (nema validiranog tržišta ni validirane paper strategije); to je ispravno.
* M10, L1, L2, L5, L6 iz ranijih faza.

### Sledeći prioritet

Faza 5 (automatizacija): trajni poslovi i raspored, praćenje kvota, paper automatizacija, settlement, izveštaji i
obaveštenja, bez automatskog klađenja.

## 17. Status posle faze 5 (automatizacija), 21.12.2026

Samo lokalni podaci, bez plaćenih servisa; QA nije napravio nijedan spoljni zahtev. Testovi: `pytest` **272 passed**
(+41 u `tests/test_phase5_automation.py`, +1 u `tests/test_pipeline.py`, svi na simuliranim podacima ili simuliranim
funkcijama poslova; `test_phase5_automation.py` 5 puta zaredom bez greške); `pyflakes`, `tsc` i `npm run build` čisti;
migracija v8 → v9 proverena na kopiji QA baze iz faze 4; zakazani poslovi i stvarni restart procesa provereni na
pokrenutom backendu; browser QA bez grešaka (`documentation/TESTING_REPORT.md`, 0d). **M7 je rešen.**

| Stavka | Status | Šta je urađeno | Dokaz (test) |
|---|---|---|---|
| Trajni poslovi (M7) | ✅ | Tabela `jobs` (migracija v9): vrsta, okidač, status, pokušaj, rok, log (poslednjih 300 linija, upis najviše jednom u sekundi uz heartbeat), rezultat, greška. **Baza sama** sprečava dva aktivna posla iste vrste (delimični jedinstveni indeks) i dva posla sa istim ključem idempotentnosti. Posao čiji je pokušaj propao oslobađa ključ (zapis ostaje), pa neuspeli dnevni izveštaj može ponovo istog dana | `test_one_active_job_per_kind_is_enforced_by_the_database`, `test_same_idempotency_key_runs_once`, `test_a_failed_key_can_be_tried_again_and_keeps_its_record` |
| Retry i backoff | ✅ | Samo prolazne greške (mreža, privremeno nedostupan izvor): eksponencijalni backoff (settlement 300 s → 600 s, najviše 3 pokušaja; provera provajdera 2; preuzimanja 3). Odbijen zahtev (401/403/429, robots.txt) i logička greška se ne ponavljaju | `test_retryable_error_is_retried_with_backoff_then_succeeds`, `test_backoff_doubles_each_attempt`, `test_non_retryable_errors_fail_at_once`, `test_max_attempts_are_respected` |
| Timeout i otkazivanje | ✅ | Rok po vrsti (analiza = rok run-a + 120 s). Posao staje na sledećem koraku; red se zatvara uslovno, pa se kasni rezultat odbacuje. Analiza se zaustavlja sopstvenim mehanizmom orkestratora. **Cancel** na strani Automation; kill switch otkazuje sve aktivne poslove i sprečava čekajući retry | `test_timeout_closes_the_job_and_discards_a_late_result`, `test_timeout_stops_a_cooperative_job`, `test_cancel_a_running_job`, `test_cancel_uses_the_kinds_own_stop_mechanism`, `test_a_retry_does_not_run_after_cancel_or_the_kill_switch`, `test_cancel_all_for_the_kill_switch` |
| Restart (dokaz koji M7 traži) | ✅ | Pri pokretanju: `running` → `interrupted`; settlement i dnevni izveštaj se nastavljaju u istom redu (sledeći pokušaj), analiza ne; čekajući retry se ponovo zakazuje. Nastavljeni settlement ne rešava ništa dvaput. Provereno i na stvarnom procesu (TESTING_REPORT 0d) | `test_restart_marks_running_jobs_interrupted_and_resumes_only_resumable_kinds`, `test_restart_rearms_a_waiting_retry`, `test_interrupted_settlement_resumes_without_settling_twice` |
| Raspored | ✅ | 5 zadataka: analiza (podrazumevano isključena, najmanje 15 min), rezultati i settlement (6 h), praćenje kvota i događaja (15 min, najmanje 5), provera provajdera (24 h), dnevni izveštaj (8:05 po Beogradu, uz nadoknadu pri kasnom pokretanju). Pre starta: kill switch → pauza → dnevni limit spoljnih poziva → ima li posla. Isti vremenski slot najviše jednom, i posle restarta | `test_gate_order_kill_switch_pause_cap_then_work`, `test_a_time_slot_runs_once`, `test_schedule_respects_minimum_intervals_and_off` |
| Pauza / zaustavljanje | ✅ | **Pause automation / Resume** (upis u audit log): nijedan zakazani posao ne počinje, ručno pokretanje ostaje. Kill switch zaustavlja sve, i ručno | `test_paused_tick_starts_no_job`, `test_automation_endpoints` |
| Kontrolisan broj API poziva | ✅ | `api_usage` po lokalnom danu (Beograd): upisuje se svaki spoljni poziv (provajderi u analizi, preuzimanje rezultata, provera provajdera, ručno preuzimanje). Zakazan posao koji bi mogao da pređe dnevni limit (100) ne počinje. Bez uključenog provajdera analiza i praćenje ne prave nijedan spoljni poziv | `test_external_call_ledger_and_cap`, `test_provider_check_makes_no_call_when_nothing_is_configured`, `test_settlement_job_skips_and_makes_no_call_when_nothing_is_due` |
| Praćenje kvota i događaja | ✅ lokalno | Podsetnik za closing capture (jednom po meču i prozoru), nestanak vrednosti posle nove cene, značajni pomaci samo na praćenim selekcijama, dnevni limit gubitka. **Automatsko osvežavanje AdmiralBet kvota nije moguće** (nema dozvoljenog automatskog izvora; samo ručni uvoz) | `test_odds_watch_reminds_about_closing_capture_once_and_makes_no_external_call`, `test_odds_watch_reports_a_value_change_once` |
| Settlement bez duplikata | ✅ | Preuzima rezultate samo kad meč čeka. Jedna transakcija po događaju; događaj, predikcije i tiketi se menjaju uslovnim UPDATE-om, pa dva istovremena settlement-a rešavaju sve tačno jednom. Prolazna greška izvora → retry; odbijen izvor → bez ponavljanja | `test_settling_twice_or_concurrently_settles_once`, `test_settlement_job_asks_for_a_retry_on_a_source_error_but_not_on_the_last_attempt`, `test_settlement_job_does_not_retry_a_refused_source` |
| **Duplirani tiketi u statistici (nova greška, ispravljena)** | ✅ | Ponovljena analiza je pravila nove „proposed“ tikete za iste mečeve, a settlement i statistika su rešavali i brojali svaki, pa bi raspored umnožio isti predlog. Sada se stariji nepotvrđeni predlog čije je sve noge nova analiza ponovo procenila (a nijedna ne počinje za < 10 min) označava **superseded**: red ostaje, ne rešava se i ne broji. Prihvaćeni tiketi ostaju. Odluka je moguća samo na otvorenom tiketu (inače 409) | `test_a_newer_analysis_supersedes_older_proposals_only_when_it_re_evaluated_every_leg`, `test_settlement_and_statistics_ignore_superseded_tickets`, `test_rerun_supersedes_the_earlier_proposals_and_keeps_one_live_set`, `test_ticket_decision_only_on_open_tickets` |
| Paper automatizacija | ✅ (postojeće + raspored) | Paper opklade nastaju u analizi (jedna po događaju, pre početka, hash lanac) i rešavaju se zakazanim settlement-om. Ponovljena analiza ne pravi novu paper opkladu ni duplu predikciju. Validacija ostaje NOT VALIDATED dok svi kriterijumi ne prođu | `test_rerun_supersedes_the_earlier_proposals_and_keeps_one_live_set` |
| Dnevni izveštaj | ✅ | Jedan po lokalnom danu, nepromenljiv (okidači) sa SHA-256; analiza, TRACKED, PAPER i REAL odvojeno, closing capture, poslovi i greške, spoljni pozivi, šta traži pažnju; Markdown | `test_daily_report_once_per_day_append_only_and_separated`, `test_daily_report_lists_failed_jobs_as_needing_attention` |
| Obaveštenja | ✅ | Tabela `alerts` proširena (naslov, ključ deduplikacije, link, isporučeno); nivoi info / warning / critical; zvonce u traci; desktop pop-up jednom, od podešenog nivoa (najviše 5 odjednom). Ne sadrže ključeve ni predlog uloga | `test_notifications_are_deduplicated_and_shown_on_the_desktop_once`, `test_desktop_pop_ups_are_capped_and_can_be_turned_off`, `test_notification_report_and_usage_endpoints` |
| Retrening | namerno ručno | Automatizacija ne trenira i ne aktivira modele (direktiva: model ne postaje produkcioni samo zbog dobrog backtesta, parametri se ne menjaju posle nekoliko tiketa) | — |
| UI | ✅ | Nova strana **Automation** (stanje, Pause/Resume, raspored, Run now, podešavanja, obaveštenja, istorija poslova sa logom i Cancel, dnevni izveštaji); zvonce i desktop pop-up; JobButton prati i čekanje na retry | browser QA (TESTING_REPORT 0d) |

Greške nađene u QA i ispravljene: (1) završena analiza je beležena kao `skipped`, jer njen rezultat ima listu
preskočenih mečeva pod ključem `skipped`; (2) neuspeli posao je zadržavao ključ idempotentnosti; (3) izveštaj je
brojao sopstveni posao.

### Status po pet kategorija posle faze 5 (samo promenjene komponente)

| Komponenta | Implementirano | Pokriveno testovima | Testirano sa stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| Trajni poslovi, retry, timeout, otkazivanje, restart | ✅ | ✅ | ⚠️ stvaran restart procesa na kopiji baze; dugotrajan rad (dani) nije posmatran | — (mehanika, ne model) | ⚠️ |
| Raspored, pauza, limit spoljnih poziva | ✅ | ✅ | ⚠️ zakazani poslovi pokrenuti sami na kopiji baze (praćenje, izveštaj); preuzimanje i provera provajdera po rasporedu nisu pokrenuti (bez spoljnih zahteva u QA) | — | ⚠️ |
| Praćenje kvota (lokalno) | ✅ | ✅ | ❌ nema stvarnih AdmiralBet cena u QA bazi | — | ⚠️ |
| Settlement bez duplikata, zamena predloga | ✅ | ✅ | ⚠️ settlement na stvarnim rezultatima proveren u ranijim fazama; zamena samo na simuliranim podacima | — | ⚠️ |
| Dnevni izveštaj | ✅ | ✅ | ✅ napravljen po rasporedu na kopiji baze | — | ⚠️ |
| Obaveštenja (zvonce, pop-up) | ✅ | ✅ | ⚠️ zvonce u pregledaču; pop-up u pravom Windows prozoru nije proveren | — | ❌ do Windows testa |

### Otvoreno posle faze 5

* Raspored radi samo dok je aplikacija otvorena (nema servisa u OS-u); propušteni slotovi se ne nadoknađuju, osim
  dnevnog izveštaja.
* Prekid posla je kooperativan; posao koji visi u mrežnom pozivu staje tek posle timeout-a tog poziva.
* Dnevni limit spoljnih poziva važi za zakazane poslove; ručna pokretanja se broje, ali ih ne blokira.
* Praćenje kvota može samo da podseti na ručni uvoz (nema automatskog AdmiralBet izvora).
* Desktop pop-up i ceo raspored treba proveriti u Windows aplikaciji (faza 6).
* M10, L1, L2, L5, L6 iz ranijih faza.

### Sledeći prioritet

Faza 6 (desktop hardening): CSP (M5), M3, provera backup-a i vraćanja, strategija ažuriranja, Windows build i QA
(uključujući pop-up obaveštenja i rad rasporeda). Potpisivanje instalera traži sertifikat i biće posebno pitanje.

## 18. Status posle faze 6 (desktop hardening), 21.12.2026

Samo lokalni podaci, bez plaćenih servisa. Testovi: `pytest` **296 passed** (+24 u `tests/test_phase6_hardening.py`,
sve na simuliranim podacima; testovi faze 6 i agenata 5 puta zaredom bez greške); `pyflakes`, `tsc` i
`npm run build` čisti; audit zavisnosti bez ranjivosti; browser QA svih 19 strana pod strogom CSP bez ijednog
kršenja; Linux Tauri build u pravom prozoru (Xvfb); **Windows CI QA instalera: 29 od 29 provera** (nadogradnja sa
0.2.0, WebView2 smoke instalirane aplikacije, zatvaranje, prinudno gašenje, neuspelo pokretanje, deinstalacija,
ponovna instalacija). Detalji: `documentation/TESTING_REPORT.md`, 0e i 0e-ci.
**M3, M5, L1 i L2 su rešeni; L5 delimično.** Verzija aplikacije je 0.3.0 (šema baze v10).

| Stavka | Status | Šta je urađeno | Dokaz (test) |
|---|---|---|---|
| CSP i bezbednosna zaglavlja (M5) | ✅ | API i UI: `default-src 'self'`, bez inline skripti i stilova, `object-src 'none'`, `base-uri 'none'`, `frame-ancestors 'none'`; u desktop režimu još samo Tauri IPC. Plus `nosniff`, `no-referrer`, `X-Frame-Options: DENY`, COOP/CORP, Permissions-Policy; `/api` bez keširanja. Zaglavlja su i na odbijenim zahtevima (403/404). Ekran učitavanja ima sopstvenu CSP u `tauri.conf.json` (inline kod prebačen u `splash.css`/`splash.js`). **CSP nije `null` nigde** | `test_csp_is_strict_and_desktop_only_adds_the_tauri_ipc`, `test_every_response_carries_the_security_headers`, `test_desktop_mode_headers_and_token`; browser QA 19 strana, 0 kršenja |
| Invarijante orkestratora (M3) | ✅ | Agent radi nad kopijom samo deklarisanog stanja. Agent koji ne postavlja verovatnoće ne može da doda kandidata, kvalifikuje ga, promeni polja verovatnoće/kvote/EV-a/validacije, zameni listu kandidata, niti da u `final` stavi nekvalifikovanog. Prekršaj obara korak bez ikakve primene. Nit posle isteka roka ne menja stanje, a pristup bazi joj se odbija | `test_agent_that_adds_a_candidate_fails_and_nothing_is_applied`, `test_agent_that_returns_a_new_candidate_list_is_refused`, `test_final_must_be_qualified_candidates`, `test_filtering_and_demoting_are_still_allowed`, `test_late_thread_after_timeout_cannot_touch_state_or_database`, `test_agents_only_see_declared_state` |
| Provera backup-a | ✅ | Manifest uz svaki backup: SHA-256, šema, integritet, glave paper i settlement lanca. Kopija bez WAL fajlova. Status *ok / unverified / legacy / checksum mismatch / damaged*; **Verify** i **Verify all** | `test_backup_has_manifest_with_checksum_schema_and_chain_head`, `test_changed_backup_is_detected_and_never_restored`, `test_damaged_backup_is_refused`, `test_backups_work_in_a_folder_with_spaces_hash_and_non_ascii_letters` |
| Bezbedno vraćanje | ✅ | Odbija izmenjen, oštećen i noviji backup, i vraćanje dok posao radi (409). Pre vraćanja sigurnosna kopija; posle vraćanja migracije i provera integriteta; upis u audit log. Pre svake migracije šeme `pre-migrate` backup (čuvaju se 3) | `test_restoring_an_older_schema_backup_runs_the_migrations`, `test_backup_from_a_newer_app_is_refused`, `test_restore_api_refuses_while_a_job_runs_and_audits`, `test_database_is_backed_up_before_migrations_change_it`, `test_prune_keeps_pre_migration_copies_apart`, `test_prune_removes_manifests_too` |
| Hash model artefakta (L2) | ✅ | SHA-256 se beleži pri registraciji (migracija v10) i proverava pre `pickle.loads`; izmenjen artefakt se ne učitava, a njegov sport se u analizi preskače (fail closed). Stari artefakti: „unverified (legacy)“ | `test_model_artifact_checksum_is_recorded_and_enforced` (i legacy artefakt) |
| Sidro paper lanca (L5) | ⚠️ delimično | Glava lanca i broj opklada u manifestu svakog backup-a i u tabeli backup-ova. Pravo spoljno sidro (van računara) nije urađeno | `test_paper_chain_head_recorded_in_the_manifest` |
| Tajne u logovima | ✅ | Vrednosti ključeva i tokena (keyring, env, token po pokretanju) uklanjaju se iz poruka i traceback-a | `test_logs_never_contain_secret_values_even_in_tracebacks` |
| Strategija ažuriranja | ✅ ručna | Provera nudi samo link na izdanja ovog repozitorijuma, sa fajlovima i uputstvom (SHA-256, instalacija preko postojeće, backup pre migracije). Automatski updater nije uključen: traži ključ za potpisivanje (odluka vlasnika) | `test_update_check_only_links_to_the_repository_release_page` |
| Windows QA | ✅ CI, ❌ fizički PC | `desktop/scripts/windows-qa.ps1` + `webview-smoke.cjs` posle svakog build-a: nadogradnja sa 0.2.0 (podaci sačuvani, šema v4 → v10, bez starih paketa), WebView2 smoke instalirane aplikacije (19 strana, 0 kršenja CSP-a, 0 grešaka, token, ACL), zatvaranje bez zaostalog procesa, prinudno gašenje, ekran greške, deinstalacija (podaci ostaju, nijedan fajl programa), ponovna instalacija. Run 50800027507: **29/29**. **Fizički Windows računar nije testiran** | TESTING_REPORT 0e-ci |
| **Desktop komande sa dashboard-a (nova greška, ispravljena)** | ✅ | Tauri ACL je odbijao komande aplikacije sa 127.0.0.1, pa **desktop pop-up obaveštenja i dugmad „Open folder“ nisu radili u desktop aplikaciji (i u 0.2.0)**; frontend je grešku prećutkivao. Sada app manifest + dva capability-ja: dashboard sme samo `desktop_info`, `desktop_notify`, `open_data_dir`; ekran učitavanja samo svoje komande | WebView2 smoke: `desktop_notify` prihvaćen, `retry_backend`/`splash_state` odbijeni sa dashboard-a |
| **Stari fajlovi posle nadogradnje (nova greška, ispravljena)** | ✅ | Instalacija preko stare verzije je ostavljala Python pakete stare verzije pored novih, a deinstalacija ih nije brisala. NSIS hook-ovi brišu backend folder (samo ako sadrži `aba-backend.exe`) pre instalacije i deinstalacije | provera „no stale package“ i „uninstaller finished, no file left“ u CI-ju |
| Potpisivanje instalera | ❌ | Traži Authenticode sertifikat (plaćen) | — |
| Performanse | ✅ izmereno | Sintetička baza od 86 MB: strane 30–45 ms (tiketi 162 ms za 3k tiketa u jednom run-u), start sa backup-om i SHA-256 < 1 s; izolacija stanja 28–241 ms po koraku za 500–5.000 kandidata. Dodati indeksi `ix_tickets_run`, `ix_tickets_open` | TESTING_REPORT 0e |
| L1 | ✅ | `scikit-learn>=1.10,<2` (testirana verzija; `alpha` u `LogisticRegression`) | ceo `pytest` na 1.10.0 |

Greške nađene u QA i ispravljene: (1) strana Automation je pucala (React #31) kada rezultat posla ima listu pod
`skipped` (greška iz faze 5); (2) kopije backup-a su nasleđivale WAL režim; (3) **ekran učitavanja je ostajao na
„Starting…“** kada backend ne može da se pokrene, jer je greška stizala pre nego što se skripta ekrana učitala
(utvrđeno i ispravljeno u pravom Tauri prozoru); (4) vraćanje starijeg backup-a je ostavljalo staru šemu; (5)
putanje sa posebnim znakovima pri otvaranju backup-a samo za čitanje; (6) **ACL je blokirao desktop komande
dashboard-a** (pop-up obaveštenja i „Open folder“ nisu radili u desktop aplikaciji); (7) **nadogradnja je ostavljala
pakete stare verzije** u backend folderu; (8) ljuska je prazan `ABA_DEV_BACKEND` tretirala kao postavljen. (6)–(8)
je našao tek Windows QA instalirane aplikacije; (6) i (7) postoje i u 0.2.0.

### Status po pet kategorija posle faze 6 (samo promenjene komponente)

| Komponenta | Implementirano | Pokriveno testovima | Testirano sa stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| CSP i bezbednosna zaglavlja | ✅ | ✅ | ✅ svih 19 strana u Chromium-u, Tauri prozoru (Linux) i WebView2 instalirane aplikacije (Windows CI) | — | ⚠️ do fizičkog Windows testa |
| Invarijante orkestratora (M3) | ✅ | ✅ | ⚠️ run-ovi na simuliranoj ponudi | — | ⚠️ |
| Backup, provera, vraćanje | ✅ | ✅ | ⚠️ na kopiji QA baze (simulirani podaci); pravi korisnički podaci nisu vraćani | — | ⚠️ |
| Hash model artefakta | ✅ | ✅ | ⚠️ artefakti iz testova | — | ⚠️ |
| Ažuriranje (ručno) | ✅ | ✅ | ❌ nijedno izdanje još nije objavljeno | — | ❌ bez potpisa |
| Windows instaler i QA | ✅ skripta i CI | ✅ CI 29/29 | ❌ fizički računar | — | ❌ do fizičkog testa i potpisa |
| Desktop obaveštenja i „Open folder“ (ACL) | ✅ | ✅ CI (komanda prihvaćena) | ❌ toast na ekranu nije viđen | — | ❌ do fizičkog testa |

### Otvoreno posle faze 6

* **Fizički Windows test** (SmartScreen, WebView2 bootstrapper na čistoj mašini, toast obaveštenja na ekranu,
  nadogradnja kod korisnika). Skriptovani deo prolazi u CI-ju (29/29), ali bez fizičkog testa aplikacija nije spremna
  za produkciju.
* **Potpisivanje instalera** (sertifikat) i **potpisana ažuriranja** (ključ za Tauri updater): odluka vlasnika.
* L5: spoljno sidro hash lanca (npr. ručni izvoz glave lanca van računara).
* M10 (ključ `clv` u tenis izveštaju) i L6 (naziv „Live Sports“).
* SQL naredba koju je nit posle roka već započela se završi (dokumentovano, KNOWN_LIMITATIONS 21).

### Sledeći prioritet

Faza 7 (završni nezavisni audit): ponovni prolaz kroz sve nalaze, M10 i L6, konačna tabela pet kategorija i jasna
lista onoga što traži fizički Windows test, sertifikat i prave podatke.

## 19. Status posle faze 7 (završni nezavisni audit), 21.12.2026

Samo lokalni podaci, bez plaćenih servisa. Testovi: `pytest` **306 passed** (+10: devet u
`tests/test_phase7_final.py`, jedan u `tests/test_phase5_automation.py`; sve na simuliranim podacima). Od pet
pokretanja celog skupa prvo je imalo jedan pad. Uzrok je pronađen i ispravljen, i to je bila i greška u proizvodu
(prvi red tabele ispod). `pyflakes`, `tsc`, `npm run build` i `cargo clippy -D warnings` su čisti. Windows CI posle
commit-a 0c8ec28: 297 backend testova i 29/29 QA koraka instalera. Windows CI posle 61bcfc1 je pao na jednom testu:
test dokumentacije je na Windows-u čitao fajlove u kodnoj strani cp1252. To je greška u testu, ne u aplikaciji, i
ispravljena je. **Windows CI posle ispravke (70f70ed, run 50893797536): 306 testova i 29/29 QA koraka instalera,
19/19 strana u WebView2 bez CSP grešaka.** Detalji su u `documentation/TESTING_REPORT.md`, 0f, a lista za izdanje u
`documentation/RELEASE_CHECKLIST.md`. Nezavisne skripte za statističku proveru su u `tools/audit_phase7/`.
**M10 i L6 su zatvoreni.** Faza 7 je našla još devet problema i sve ih ispravila: pet u aplikaciji, jedan u
istraživačkom kodu, jedan u dokumentaciji i dva u testovima (tabela).

### Nalazi i ispravke faze 7

| Nalaz | Ozbiljnost | Šta je urađeno | Dokaz (test) |
|---|---|---|---|
| **Kill switch dok retry počinje (nova greška)** | srednja | Posao koji čeka ponovni pokušaj proveravao je kill switch pre nego što se upiše kao `running`. Ako je stop upisan baš između te provere i upisa, posao se ipak pokretao. Sada se stop proverava ponovo posle upisa, a posao se označava kao otkazan. Grešku je otkrio pad testa pod opterećenjem; i sam test je imao vremensku trku (razmak od 0,2 s), pa je i on ispravljen | `test_a_kill_switch_written_while_a_retry_starts_still_stops_it` (pada bez ispravke), `test_a_retry_does_not_run_after_cancel_or_the_kill_switch` |
| **Šema API-ja javna (nova)** | srednja | `/docs`, `/redoc` i `/openapi.json` su odgovarali bez tokena, i stranom Host-u, i u desktop režimu. Strane uklonjene; šema je samo na `/api/openapi.json`, iza tokena | `test_no_public_schema_pages`, `test_every_api_route_needs_the_token_and_a_loopback_host_in_desktop_mode` (svih 99 `/api` ruta, plus statičke putanje) |
| **Host provera samo za `/api` (nova)** | niska | Statički fajlovi i SPA nisu proveravali Host. Sada se Host proverava na svakoj putanji (zaštita od DNS rebinding-a) | `test_host_allow_list_blocks_dns_rebinding` (proširen) |
| **Istraživački keš: pickle bez provere (nova)** | niska | Keš studija (`backend/app/research/cache.py`) se učitavao bez provere. Sada se uz svaki fajl čuva SHA-256, a fajl bez sume ili sa pogrešnom sumom se ne učitava. Stari keševi moraju ponovo da se naprave | `test_research_cache_is_never_unpickled_without_a_matching_checksum` (zlonamerni pickle se ne izvršava) |
| **`FootballArtifact.load` (nova)** | niska | Neiskorišćena funkcija je učitavala pickle bez provere sume. Uklonjena; artefakti se učitavaju samo preko registra, koji proverava SHA-256 | `test_model_artifact_checksum_is_recorded_and_enforced` |
| **Ranking benchmark tenisa zavisio od seed-a (nova, statistika)** | niska | Logistička regresija sa interceptom na nasumično okrenutim redovima: log loss 0,6397 / 0,6436 / 0,6416 za seed 0 / 1 / 2. Sada bez intercepta, pa je rezultat isti za svaku orijentaciju. Novi benchmark 0,6387; zaključak se ne menja | `test_tennis_ranking_benchmark_does_not_depend_on_the_random_orientation` (pada sa starim kodom) |
| **ECE tenisa 0,016 nije ponovljiv (dokumentacija)** | niska | Ponovljen backtest i sopstvena implementacija daju 0,027. Dokumentacija ispravljena; kalibracija i dalje nije uključena (dobitak 0,0016 je ispod praga 0,002) | `tools/audit_phase7/indep_tennis.py`, `tools/audit_phase7/repro_tennis.py` |
| M10 tenis „CLV“ | srednja | Ključ `edge_vs_pinnacle`, uz `benchmark_key` i `benchmark_definition` („not CLV“); UI: „Edge vs Pinnacle“ | `test_tennis_backtest_on_simulation` |
| L6 „Live Sports“ | niska | Strana *Event Board* (`/events`): svaki red ima izvor, vreme uvoza i vreme poslednje kvote. Stare adrese `/live` i `/api/live` i dalje rade | `test_l6_event_board_shows_source_and_import_time` |
| Test dokumentacije pao na Windows-u (nova, test) | niska | Fajlovi su se čitali podrazumevanom kodnom stranom (cp1252 na Windows-u), pa srpska slova nisu mogla da se dekodiraju. Sada se čitaju kao UTF-8; ni testovi faze 7 ni istraživački keš ne zavise više od podrazumevane kodne strane | Windows CI run 50891856300 (pad), `python -X warn_default_encoding` |
| Keyring bez testa | niska | Nije bilo testa da ključ ide samo u OS credential store. Dodat (zamenski store, SIMULIRANO): ključ nije ni u API odgovoru ni u fajlovima foldera podataka | `test_api_key_goes_only_to_the_os_credential_store` |

### Statistički pregled

Svaki statistički broj iz izveštaja proveren je na dva načina. Prvi je ponovno pokretanje koda aplikacije. Drugi je
nezavisna skripta koja ne uvozi kod aplikacije (sopstveni de-vig, log loss, Elo i bootstrap).

| Tvrdnja iz izveštaja | Provera | Rezultat |
|---|---|---|
| Fudbal: model 0,9887, Bet365 0,9723, closing 0,9686 (n = 9.918) | ponovljen ceo walk-forward backtest (332 s); tržište izračunato nezavisno | ✅ isto: nested 0,99067, LR 0,98873, DC 0,9936; Bet365 0,97234, closing 0,96862 |
| 9.918 od 9.972 meča ocenjeno | nezavisno brojanje | ✅ 54 meča imaju tim bez meča u trogodišnjem prozoru modela |
| Model lošiji od tržišta | nezavisna uparena razlika po meču | ✅ +0,0183 [+0,0151; +0,0216] prema Bet365, +0,0221 [+0,0186; +0,0257] prema closing-u; model je bolji na 44,3% mečeva |
| Težina modela w = 0, 0 opklada | ponovljeni backtest | ✅ |
| Tenis surface Elo 0,6251 (n = 28.733) | sopstvena implementacija po dokumentovanoj specifikaciji | ✅ isto |
| Tenis produkcijski backtest 0,617 (n = 57.564) | ponovljen | ✅ 0,6170 |
| Tenis ECE 0,016 | oba načina | ❌ 0,027; ispravljeno |
| Elo prema rangiranju Δ −0,0131 | ponovljeno | ⚠️ zavisilo od seed-a; ispravljeno na −0,0121 [−0,0158; −0,0082] |

**Faza 7 nije poboljšala statističke performanse modela.** Ispravljena su dva merenja. Nijedan zaključak se ne menja:
nijedan model nema dokazanu prednost nad tržištem, a ispravan izlaz ostaje NO BET.

### Bezbednosni pregled (sekcija 12 direktive)

Detaljno, sa dokazima, u `documentation/RELEASE_CHECKLIST.md`, sekcija 3. Ukratko:

* **U redu:** Tauri dozvole su minimalne (test), CSP je stroga, a token se traži na svih 99 `/api` ruta osim
  `/api/health`. Host se proverava na svakoj putanji; izmene sa stranog sajta odbijaju se proverom `Origin` i
  `Sec-Fetch-Site`. Tajne su u keyring-u i redigovane u logu, a pretraga cele git istorije i `frontend/dist`
  ne nalazi nijednu. SQL koristi parametre: bandit nema HIGH nalaza, a MEDIUM nalazi su pregledani jedan po jedan.
  Backup ima SHA-256 manifest. Migracije su proverene na pravoj 0.2.0 bazi u Windows CI-ju. Nijedan pickle fajl se
  ne učitava bez provere sume.
* **Zavisnosti:** `pip-audit` 0, `npm audit` 0, `cargo audit` 0 ranjivosti. Tri upozorenja „unmaintained“ odnose se
  na Linux D-Bus pakete koji nisu u Windows build-u.
* **Ograničenja:** baza nije šifrovana; lokalni procesi istog korisnika mogu da je čitaju; pravi Windows Credential
  Manager nije proveren; nema potpisa ni na instaleru ni na ažuriranjima.

### Provera dokumentacije

Test `test_documentation_references_exist` čita sve `.md` fajlove u korenu i u `documentation/`. Za svako ime testa,
prefiks testova, putanju u repozitorijumu i `python -m` modul koji dokument navodi, proverava da zaista postoji.
Proveren je i u obrnutom smeru: na četiri namerno pokvarene reference pada. Zastareli brojevi i nazivi ispravljeni
su ručno: ECE tenisa, ranking benchmark, „Live Sports“, ključ `clv` u tenisu i statusi u tabeli nalaza (sekcija 13).

### Konačna tabela pet kategorija (sve komponente, 21.12.2026)

✅ da · ⚠️ delimično · ❌ ne · — ne primenjuje se

| Komponenta | Implementirano | Pokriveno testovima | Testirano sa stvarnim podacima | Statistički validirano | Spremno za produkciju |
|---|---|---|---|---|---|
| Fudbal (Dixon-Coles + LR stacker, nested izbor) | ✅ | ✅ | ✅ 9.918 OOS mečeva 2021–2027, ponovljeno u fazi 7 | ❌ lošiji od tržišta (+0,0183 log loss prema Bet365), w = 0 | ❌ NO BET |
| Tenis (surface Elo) | ✅ | ✅ | ⚠️ 57.564 OOS meča, ali bez kvota | ⚠️ bolji od rangiranja; ❌ prema tržištu nije meren | ❌ |
| Tenis benchmark prema Pinnacle (`edge_vs_pinnacle`) | ✅ | ✅ | ❌ tennis-data.co.uk fajlovi nisu lokalno, pa samo simulacija | — | ⚠️ |
| Košarka | ✅ | ✅ | ❌ | ❌ | ❌ eksperimentalno, bez preporuka |
| De-vig (power) | ✅ | ✅ | ✅ 42.066 mečeva | ✅ za Bet365/Pinnacle; ❌ za AdmiralBet (nema istorije) | ⚠️ |
| Zavisnost u tiketima (copula) | ✅ | ✅ | ✅ studija na 42.037 mečeva; ❌ nijedan stvarni tiket | ✅ fudbal 1X2 i O/U 2,5; ❌ ostalo | ⚠️ |
| Backtest metrike (blok CI) | ✅ | ✅ | ✅ fudbal i tenis ponovljeni | — | ⚠️ |
| Value engine (kompletna ponuda, interval, 7 kapija) | ✅ | ✅ | ⚠️ replay 12.881 meča; ❌ AdmiralBet cene | ❌ nema validiranog modela | ⚠️ ispravno odbija |
| Ocena dokaza i rangiranje | ✅ | ✅ | ⚠️ danas je dostižno samo NOT VALIDATED | ❌ | ⚠️ |
| Ticket builder i limiti izloženosti | ✅ | ✅ | ❌ nema kvalifikovanih selekcija | ❌ | ⚠️ |
| Paper ledger (hash lanci, validacija) | ✅ | ✅ | ❌ 0 opklada na stvarnim kvotama | ❌ NOT VALIDATED | ⚠️ |
| Closing capture i CLV | ✅ | ✅ | ❌ | ❌ | ⚠️ zavisi od ručnog uvoza pred početak |
| Risk management i kill switch | ✅ | ✅ | ❌ | — | ⚠️ |
| Model registry (upareni bootstrap, SHA-256) | ✅ | ✅ | ⚠️ kroz backtest | — | ⚠️ |
| Error patterns (BH) | ✅ | ✅ | ❌ nema rešenih predikcija | — | ⚠️ |
| Ručni uvoz AdmiralBet kvota | ✅ | ✅ | ❌ nijedna stvarna kvota | — | ⚠️ |
| Istorija predikcija | ✅ | ✅ | ⚠️ migracija na kopiji test baze | — | ⚠️ |
| Event Board | ✅ | ✅ | ⚠️ prikaz u WebView2 (CI), bez stvarnih događaja | — | ⚠️ |
| The Odds API, API-Football, poređenje izvora | ✅ | ✅ simuliran HTTP | ❌ nema ključa | — | ❌ |
| AdmiralBet web | ❌ namerno isključen | ✅ | — | — | — |
| AI sažetak (LLM) | ✅ | ✅ lažni klijent | ❌ nema ključa | — | ❌ |
| Agenti i orkestrator (M3) | ✅ | ✅ | ⚠️ simulirana ponuda | — | ⚠️ |
| Trajni poslovi, retry, raspored, dnevni izveštaj | ✅ | ✅ | ⚠️ na kopiji baze; dani rada nisu posmatrani | — | ⚠️ |
| Obaveštenja | ✅ | ✅ | ⚠️ Windows ga prima (istorija obaveštenja); na ekranu nije viđeno | — | ❌ do fizičkog testa |
| API bezbednost (token, Host, Origin, šema iza tokena) | ✅ | ✅ sve rute | ✅ Windows CI (instalirana aplikacija) | — | ⚠️ do fizičkog testa |
| CSP i bezbednosna zaglavlja | ✅ | ✅ | ✅ 19 strana u WebView2 (CI) | — | ⚠️ do fizičkog testa |
| Tajne i keyring | ✅ | ✅ | ✅ pravi Windows Credential Manager (virtuelna mašina, izmišljen ključ) | — | ⚠️ do fizičkog testa |
| Backup, provera, vraćanje | ✅ | ✅ | ⚠️ kopija QA baze | — | ⚠️ |
| Migracije baze | ✅ | ✅ | ✅ 0.2.0 baza v4 → v10 u Windows CI-ju | — | ⚠️ |
| Hash artefakata i istraživačkog keša | ✅ | ✅ | ⚠️ artefakti iz testova | — | ⚠️ |
| Ažuriranje (ručno) | ✅ | ✅ | ❌ nijedno izdanje | — | ❌ bez potpisa |
| Windows instaler | ✅ | ✅ CI 29/29 + korisnički test 33/33 izvršene, 1 nije izvršena | ⚠️ čista virtuelna mašina, i bez WebView2; ❌ fizički računar | — | ❌ |

**Nijedna komponenta nije spremna za produkciju (nijedan ✅ u poslednjoj koloni).** Aplikacija se ne proglašava
spremnom dok ne prođe fizički Windows test. Ni posle toga sistem neće biti dokazano profitabilan: za to treba
validiran model na stvarnim AdmiralBet kvotama, a takav danas ne postoji.

### Otvoreno posle faze 7

* **Fizički Windows test** na računaru sa Windows 10/11 (posebno: obaveštenje na ekranu). Dopuna 21.12.2026: instalacija na
  mašini bez WebView2, Credential Manager, backup, analiza i deinstalacija prolaze klikanjem na čistoj virtuelnoj
  mašini (`desktop/scripts/windows-user-test.ps1`, TESTING_REPORT 0g). Postupak je u INSTALL.md, 9a.
* **Potpis instalera** (sertifikat) i **potpisana ažuriranja** (ključ za Tauri updater): odluka vlasnika.
* **Stvarni podaci:** ručni uvoz AdmiralBet kvota i najmanje 500 rešenih paper opklada pre bilo kakve tvrdnje o
  prednosti.
* **L5:** spoljno sidro hash lanca.
* SQL naredba koju je nit posle roka već započela se završi (KNOWN_LIMITATIONS 21).
* Tenis backtest sa kvotama nije ponovljen lokalno, jer tennis-data.co.uk fajlova ovde nema.
* Provajderi sa pravim ključem (The Odds API, API-Football, Anthropic): plaćeni, traže potvrdu.

### Sledeći prioritet

Fizički Windows test kod vlasnika, uz odluku o potpisivanju. Zatim rad aplikacije na stvarnim AdmiralBet kvotama
(ručni uvoz, paper trading do 500 rešenih opklada). Nove funkcije modela nemaju smisla dok ti podaci ne postoje.
