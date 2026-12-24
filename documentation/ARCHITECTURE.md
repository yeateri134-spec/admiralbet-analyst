# Arhitektura

## Slojevi (verzija 0.5.0 — fudbal)

```
┌─ Tauri 2 ljuska (desktop/src-tauri, Rust) ───────────────────────────────────────────────────────────┐
│ - pokreće backend (PyInstaller exe) na slučajnom slobodnom portu 127.0.0.1                            │
│ - pravi slučajan token pri svakom pokretanju (ABA_API_TOKEN → window.__ABA_TOKEN__ → X-ABA-Token)     │
│ - ekran učitavanja + Retry, jedna instanca, obaveštenja, otvaranje foldera (exports/backups/logs)     │
│ - CSP za ekran učitavanja (tauri.conf.json); spoljni linkovi idu u sistemski pregledač                │
│ - gašenje: backend izlazi kada se zatvori njegov stdin (i kada se ljuska sruši); desktop.log          │
└──────────────────────────────────────────────┬───────────────────────────────────────────────────────┘
                                               │ HTTP 127.0.0.1:<port>, token obavezan
┌──────────────────────── React UI (frontend/, 12 fudbalskih sekcija + sistem) ────────────────────────┐
│ Football Dashboard · Today's Matches · Football Predictions · Value Research · Ticket Intelligence ·  │
│ Football Intelligence · Injury & Lineup Intelligence · Betting Sources · Market Movement ·            │
│ Model Research · Paper Trading · Performance Center | Automation · AI Agents · Data Providers ·       │
│ Settings · Other sports (archive)                                     (Ctrl+K, 🔔, RUN FULL ANALYSIS)│
└──────────────────────────────────────────────┬───────────────────────────────────────────────────────┘
                                               │ /api (FastAPI: api/main.py, routes_agents.py, routes_ui.py,
                                               │       routes_automation.py)
 core/  LocalOnlyMiddleware (Host allow-list, cross-site zabrana, token) · SecurityHeadersMiddleware (CSP i
        ostala zaglavlja) · migracije šeme (v15) · JSON logovi bez tajni · backup sa SHA-256 manifestom ·
        ključevi u OS keyring-u · PDF
 agents/ Orchestrator: fiksni redosled, jednom po run-u (nema petlji), svaki korak u niti sa rokom,
         budžet API poziva (CallMeter) + vremenski budžet run-a, Stop korisnika i kill switch usred run-a,
         prekinuti run-ovi se pri pokretanju označavaju kao interrupted
 providers/ The Odds API (referentni konsenzus), API-Football (povrede) → data_points sa poreklom
 + domen: data_collection · probability_engine · value_detection · ticket_builder · risk_management ·
          odds_monitor · backtesting · learning · research
 SQLite (WAL) u app-data folderu
```

### Fudbalski slojevi u 0.5.0

| Sloj | Kod | Šta radi | Šta ne sme |
|---|---|---|---|
| Istraživanje | `research/quant/` (`build`, `ratings`, `context`, `study`, `publish`) | kandidati, unapred zapisane hipoteze, registar | da promeni aktivni model |
| Tržišta golova | `probability_engine/football/market_goals.py`, `score_distribution.py` | raspodela golova iz cena 1X2 i O/U 2,5 | da se predstavi kao mišljenje modela |
| Očekivana zatvarajuća cena | `probability_engine/football/closing_model.py` | prognoza cene na početku meča | da kvalifikuje selekciju; služi za prikaz i papirnu strategiju |
| Informacije o igračima | `intelligence/players.py`, `schedule.py` | povrede, suspenzije, postave sa nivoom pouzdanosti; raspored i umor | da podigne verovatnoću. Može samo da pošalje selekciju na ručnu proveru |
| Zajednice | `intelligence/sources.py` | ručno uneti tipovi, evidencija i kvalitet izvora | da čita sajtove, da proizvede preporuku |
| Vesti o timu | `intelligence/team_news.py` | promena trenera, meč van lige, vest, uz izvor i nivo pouzdanosti | da promeni verovatnoću ili kvalifikuje selekciju |
| Pokrivenost informacija | `intelligence/coverage.py` | za svaku vrstu informacije: izvor, stanje, broj mečeva, nalaz studije | da prikaže izvor kao povezan bez uspelog zahteva |
| Signali | `intelligence/signals.py` | delovi slike o meču jedan pored drugog | da utiče na provere |
| Tiketi | `ticket_builder/` (`builder`, `quality`, `check`) | tri režima, razlozi za i protiv, simulacija, ocena kvaliteta, provera korisnikove kombinacije | da spoji dve selekcije istog meča u predlogu |
| Brojevi kontrolne table | `api/numbers.py` | svaki broj ima jedno poreklo (Real, Manual, Simulated, Historical, Unverified, Decision) i jednu definiciju | da test podatak uračuna u stvarni broj; da nepoznato prikaže kao nulu |
| Trag podataka | `pipeline/trail.py`, `/api/matches/{id}/trail` | deset koraka meča sa stanjem, izvorom i redovima u bazi | da korak bez reda u bazi prikaže kao završen |

Baza je v15. Nova u 0.5.2: `team_reports` (treneri, mečevi van lige, vesti), `intel_source_counts` (broj tipova koji izvor sam prikazuje), poreklo svake kvote, `events.duplicate_of`, `event_start_history`, `price_checks` i `holdout_runs` (rezultati zaključanog budućeg testa, samo dodavanje). Iz v12: `intel_sources`, `intel_tips`, `intel_tip_results`, `player_reports` i nova stanja papirnih strategija. Migracija samo
dodaje tabele i kolone; pre nje se pravi kopija baze.

Drugi sportovi: kod i sačuvani podaci tenisa i košarke ostaju, ali analiza, predlozi i zakazani poslovi rade samo za fudbal
(`test_football_scope.py`).

### Agenti (redosled u run-u)

| # | Agent | Uloga | Kritičan |
|---|---|---|---|
| 1 | risk_gate | kill switch, budžet i limiti pre run-a | da |
| 2 | odds_ingestion | AdmiralBet ponuda iz baze (ručni uvoz) | |
| 3 | model_loader | aktivne verzije modela i dokaz iz backtesta | |
| 4 | data_quality | svežina kvota i skupova podataka | |
| 5–8 | football_intel (tennis_intel, basketball_intel i other_sports postoje, ali od 0.5.0 ne dobijaju mečeve) | procene za fudbal | |
| 9 | **value_detection** | **jedini agent koji sme da postavi verovatnoću i kvalifikuje selekciju** | |
| 10 | reference_odds | konsenzus drugih kladionica (može samo da poništi) | |
| 11 | injury_check | povrede (može samo da pošalje na ručnu proveru) | |
| 12 | market_intel | marže i kretanje kvota | |
| 13 | final_decision | završne provere; samo konzervativnije, nikad nova kvalifikacija | da |
| 14 | ticket_optimizer | tiketi po profilu, korelacija, ulog (frakcioni Kelly u limitima) | |
| 15 | model_evaluation | kalibracija i obrasci grešaka | |
| 16 | report | izveštaj run-a i objašnjenja | |
| — | llm_explainer (na zahtev) | opcioni tekstualni sažetak jednog objašnjenja; nije deo run-a | |

Pravila u kodu (`agents/base.py`): ugovor koji koristi LLM ne može imati `sets_probabilities`. Svaki agent
deklariše šta zahteva i šta daje, a orkestrator proverava oba. Pad kritičnog agenta zaustavlja run bez tiketa.

**Izolacija stanja (faza 6, M3, `agents/orchestrator.py`).** Agent radi nad kopijom samo onih ključeva stanja koje je
deklarisao. Posle koraka orkestrator poredi kandidate sa originalom: agent koji ne postavlja verovatnoće ne sme da
doda kandidata, da ga kvalifikuje, ni da promeni neko od polja verovatnoće, kvote, EV-a ili statusa validacije;
`final` sme da sadrži samo kvalifikovane kandidate. Prekršaj obara korak i ništa se ne primenjuje. Filtriranje i
spuštanje (npr. na ručnu proveru) i dalje rade. Nit koja prekorači rok ne može da menja stanje, a pristup bazi joj
se odbija (`GuardedDB`).

## Domen

(Funkcije iz `pipeline/` danas pozivaju agenti.)

### Automatizacija i poslovi (faza 5)

* `pipeline/jobs.py`: **trajni poslovi** u tabeli `jobs` (migracija v9). Baza sama dozvoljava najviše jedan aktivan
  posao po vrsti (delimični jedinstveni indeks nad `running`/`retry_wait`) i jedan posao po ključu idempotentnosti.
  Ponovni pokušaj samo za prolazne greške (mreža, privremeno nedostupan izvor), sa eksponencijalnim backoff-om i
  limitom pokušaja po vrsti. Timeout i otkazivanje su kooperativni: posao staje na sledećoj liniji loga, a red se
  zatvara uslovnim UPDATE-om, pa se kasni rezultat odbacuje. Pri pokretanju `recover()`: `running` → `interrupted`;
  settlement i dnevni izveštaj se nastavljaju (sledeći pokušaj, isti red), analiza ne; čekajući retry se ponovo
  zakazuje. Kill switch otkazuje sve aktivne poslove.
* `pipeline/automation.py`: APScheduler (BackgroundScheduler). Devet zadataka: `fixtures`, `admiralbet_feed`,
  `data_refresh`, `analysis`, `settlement`, `odds_watch`, `provider_health`, `research`, `daily_report`. Pre starta: kill switch → pauza (`automation.paused`) → dnevni limit spoljnih
  poziva (`core/api_usage.py`, po beogradskom danu) → ima li posla. Ključ slota (`vrsta:broj_slota x interval`,
  odnosno `daily_report:dan`) sprečava dvostruko izvršavanje istog slota, i posle restarta.
* `pipeline/cycle.py`: **pozadinski ciklus** (0.4.0). Ulaz je `aba-backend --background-cycle --data-dir <folder>`: bez
  prozora i bez web servera radi redom sve zadatke koji su na redu, sa istim kapijama, slotovima i tabelom `jobs`, pa se
  gasi. Istorija ciklusa je u `background-runs.json` u folderu podataka.
* `core/instance_lock.py`: **jedan vlasnik foldera podataka**. Zaključavanje fajla `app.lock` na nivou operativnog
  sistema nestaje zajedno sa procesom, i posle pada. Aplikacija ima prednost: upisuje `background.stop`, ciklus otkazuje
  posao i izlazi. Bez ovoga bi `recover()` jednog procesa proglasio prekinutim poslove drugog.
* `core/windows_task.py`: zapis u Windows Task Scheduler-u za korisnika: ograničena prava, samo dok je korisnik prijavljen,
  bez lozinke, bez preklapanja (`IgnoreNew`), najviše 2 h, ne budi računar. `Automation.reconfigure()` ga usklađuje sa
  podešavanjem. Zadatak pokreće desktop program sa `--background-cycle`; on pokreće backend bez konzole, drži mu stdin
  (kraj ljuske znači kraj backend-a) i prikazuje obaveštenja. Deinstalacija briše zadatak (`windows/hooks.nsh`).
* `pipeline/tasks.py`: funkcije poslova, idempotentne. `settlement` preuzima rezultate samo kad neki meč čeka i
  rešava u jednoj transakciji po događaju (uslovni UPDATE-ovi); `odds_watch` radi samo lokalno.
* `notifications.py`: obaveštenja u tabeli `alerts` (naslov, nivo, ključ deduplikacije, link, `delivered_at`);
  `/api/notifications/desktop` vraća svako obaveštenje za pop-up samo jednom.
* `learning/daily_report.py`: jedan izveštaj po danu u `daily_reports` (okidači zabranjuju izmenu i brisanje,
  SHA-256 sadržaja); TRACKED, PAPER i REAL odvojeno.
* Ponovljena analiza: `agents/pipeline.py::supersede_open_proposals` označava starije nepotvrđene tikete čije je
  sve noge nova analiza ponovo procenila kao `superseded`; settlement i statistika ih ne broje.

```
 ┌──────────────────────────────────────────────────────┬───────────────────────────────────────────────┐
 │ pipeline/  daily.py · training.py · jobs.py (trajni poslovi) · automation.py (APScheduler) · tasks.py      │
 └───┬──────────────┬───────────────┬───────────────┬────────────────┬─────────────────┬─────────────────┘
     │              │               │               │                │                 │
 data_collection  probability_   value_          ticket_         risk_            odds_monitor
  admiralbet/      engine/        detection/      builder/        management/
  sports_data/     football/      devig, EV,      profili,        budžet, limiti,   kretanje kvota,
  http.py          tennis/        shrinkage,      korelacija,     kill switch       nestanak vrednosti
  store.py         basketball/    filter, rang    Monte Carlo
                   calibration
     │
 backtesting/ (walk-forward, CLV, metrike)      learning/ (registry, settlement, reports)
     │
 SQLite (<app-data>/analyst.sqlite3): events, odds_snapshots, event_mapping, predictions, tickets,
 analysis_runs, model_versions, backtest_runs, alerts, user_bets, paper_bets, settings,
 + v2–v4: agent_runs, agent_steps, provider_health, data_points (poreklo), saved_items, llm_calls, schema_version
 + v9: jobs, api_usage, daily_reports
```

## Tok analize (domen; u v0.2 ga izvršavaju agenti iznad)

1. **Ponude**: AdmiralBet događaji i kvote iz baze (ručni uvoz ili, kada bude verifikovan, web izvor). Svaka cena
   se čuva kao vremenski označen snapshot (osnova za praćenje kretanja kvota).
2. **Mapiranje**: imena timova/igrača/liga se mapiraju na statističke skupove (`sports_data/names.py`). Ako mapiranje
   nije jednoznačno → događaj se **preskače** uz razlog (bolje bez opklade nego opklada na statistiku pogrešnog tima).
3. **Modeli** (`probability_engine/`) daju verovatnoće za svako tržište + `confidence` i `data_quality` (0–100) sa
   komponentama koje objašnjavaju ocenu.
4. **Value detekcija** (`value_detection/engine.py`): implied, fer (de-vig) verovatnoća, shrinkage modela ka tržištu
   težinom dokazanom u backtestu, EV, edge, svi kriterijumi filtera, skorovi (probability/value/data quality/risk/confidence).
5. **Rangiranje** i najviše jedna selekcija po događaju.
6. **Tiketi** (`ticket_builder/builder.py`): režimi Conservative i Balanced od kvalifikovanih selekcija, Research odvojeno i bez
   uloga; ako ništa ne prolazi → `NO QUALIFIED TICKET.`
7. **Rizik**: predlog uloga = frakcioni Kelly, ograničen budžetom, % po tiketu i dnevnim limitom.
8. **Monitoring**: promene kvota i upozorenja kada vrednost nestane.
9. **Izveštaj** se čuva u `analysis_runs` (uključujući sve preskočene događaje i najčešće razloge odbijanja).

## Proširivost (novi sport / tržište)

* Novi sport: model sa `prepare(as_of)` i `predict(...) -> ModelPrediction | None`, mapper metoda u `daily.Mapper`,
  (opciono) backtest modul. Ništa drugo se ne menja: value engine, tiketi, rizik i UI rade nad kanonskim tržištima.
* Novo tržište: ključ u `domain.MARKETS`, mapiranje naziva u `admiralbet/markets.py`, izvođenje verovatnoće u modelu
  i ishod u `learning/settlement.outcome_won`. Tržište ne može da kvalifikuje opkladu dok nema backtest dokaz
  (`evidence["TRŽIŠTE:linija"]`).

## Ključne odluke

| Odluka | Razlog |
|---|---|
| SQLite (WAL) | Jedan korisnik, nula administracije; SQL je prenosiv na PostgreSQL. |
| Dixon-Coles kao osnova za fudbal | Dokazano dobar za sva golovska tržišta iz jedne matrice rezultata; brz walk-forward. |
| Stacking (LR / XGBoost) samo ako pobedi | Specifikacija: složen ML samo uz dokazivu korist na istorijskim podacima. |
| Kalibracija samo ako poboljša log loss | Na malim uzorcima kalibracija ume da pogorša prognoze — i to smo izmerili. |
| Shrinkage ka tržištu | Tržište je najjači pojedinačni prediktor; težina modela se uči iz out-of-sample podataka. |
| Zaključavanje preporuka bez backtesta | Specifikacija: agent mora biti testiran pre davanja preporuka. |
| Bez dva para iz istog događaja | Ishodi su korelisani; množenje verovatnoća bi bilo pogrešno. |
| Stroga CSP (faza 6) | Samo `'self'`, bez inline skripti i stilova, `object-src 'none'`, `frame-ancestors 'none'`; u desktop režimu još samo Tauri IPC. CSP nije `null`: ekran učitavanja je prebačen u spoljne `splash.css`/`splash.js` da bi to bilo moguće. |
| Backup sa manifestom (faza 6; 0.5.2) | SHA-256, šema, integritet i glave hash lanaca u `<ime>.json`; vraćanje odbija izmenjen, oštećen ili noviji backup, pravi sigurnosnu kopiju pre vraćanja i primenjuje migracije posle. Pre svake migracije šeme pravi se `pre-migrate` backup. Rezultati budućeg testa i spisak papirnih opklada kojih u backupu nema ostaju i posle vraćanja (`_keep_evidence`). Kopija se pravi preko sopstvene veze sa bazom (`Database.own_connection`), pa ne čeka poslove koji upisuju; zajednička veza se koristi samo pod bravom. |
| Hash model artefakta (faza 6) | SHA-256 se beleži pri registraciji i proverava pre `pickle.loads`; izmenjen artefakt se ne učitava i njegov sport se preskače. |
| Tauri ACL po poreklu (faza 6) | Komande aplikacije su u app manifest-u (`build.rs`). Dashboard sa 127.0.0.1 sme samo `desktop_info`, `desktop_notify`, `open_data_dir` i četiri komande za ažuriranje (`capabilities/default.json`); lokalni ekran učitavanja samo svoje (`capabilities/loading-screen.json`). Nijedna strana nema pristup fajl sistemu ni shell-u. |
| Čist backend folder pri nadogradnji (faza 6) | NSIS hook-ovi (`windows/hooks.nsh`) brišu stari backend folder pre instalacije i deinstalacije, da paketi stare verzije ne ostanu pored novih. |
| Ažuriranje posle klika (0.5.3; ranije ručno) | Tauri updater u ljusci (`desktop/src-tauri/src/updates.rs`). Adresa i javni ključ su u `tauri.conf.json`; potpis mora da nosi i broj verzije (`requireSignedVersion`). Dashboard dobija samo četiri komande (`update_state`, `update_check`, `update_install`, `update_cancel`), ne i sam updater. Pre instalacije `POST /api/system/update/prepare` odbija dok posao radi i pravi backup. Proizvod nema nikakav prekidač za probu: test koristi poseban build sa drugom adresom i ključem. |
| Izdanje samo iz CI-ja (0.5.3) | Objavljuje se instaler koji je u istom run-u prošao sve Windows testove. Posao `publish` jedini sme da piše u repozitorijum. |
| Host provera na svakoj putanji (faza 7) | Zaštita od DNS rebinding-a važi i za statičke fajlove i SPA, ne samo za `/api`. Strana stranica sa imenom koje pokazuje na 127.0.0.1 ne dobija ni HTML aplikacije. |
| Šema API-ja samo iza tokena (faza 7) | `/docs` i `/redoc` su isključeni; OpenAPI šema je na `/api/openapi.json`, pa prolazi istu proveru tokena, Host-a i porekla kao ostatak API-ja. |
| Pickle samo uz SHA-256 (faza 7) | Pored model artefakata (registar), i keš istraživačkih studija (`research/cache.py`) čuva sumu uz fajl i ne učitava fajl bez nje ili sa pogrešnom. Neproverena putanja `FootballArtifact.load` je uklonjena. |
| Kill switch se proverava i posle zauzimanja posla (faza 7) | Retry upiše posao kao `running`, pa ponovo pročita stop. Stop upisan između dve provere ne može da propusti posao. |
| Tenis benchmark nije CLV (faza 7) | Poređenje sa Pinnacle cenom iz istog izvora i nepoznatog trenutka zove se `edge_vs_pinnacle`; CLV je rezervisan za cenu viđenu ≤ 90 min pre početka. |
