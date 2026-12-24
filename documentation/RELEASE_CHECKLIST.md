# Release checklist — AdmiralBet Analyst 0.5.4

Stanje 24.12.2026, grana `claude/release-0.5.4`; izdanje je objavljeno sa nje posle svih provera. Redovi bez drugog datuma važe od faze 7 audita (0.3.0) i nisu
menjani; ono što je novo označeno je sa **0.4.0**, **0.5.0**, **0.5.1**, **0.5.2**, **0.5.3** ili **0.5.4**. Svaka stavka ima dokaz: komandu, test ili CI run. Ono što nije pokrenuto piše se kao nepokrenuto, uz razlog.

Legenda: ✅ urađeno i dokazano · ⚠️ delimično · ❌ nije urađeno · 🔒 traži odluku, nalog ili sertifikat vlasnika.

**Zaključak: 0.5.4 nije spremna za produkciju i ne izdaje se kao takva.** Javno izdanje na GitHub-u služi vlasniku za instalaciju i ažuriranje. Šta tačno fali piše u sekciji 6. Čak i
kada softverski deo bude spreman, sistem ostaje alat za istraživanje čiji je ispravan izlaz danas **NO BET**: nijedan
model nema dokazanu prednost nad tržištem.

## 1. Testovi i build

| Stavka | Status | Dokaz |
|---|---|---|
| Backend testovi (Linux), **0.5.4** | ✅ 656 passed | `backend/tests`, svi fajlovi, u paralelnim delovima (TESTING_REPORT 0l) |
| Backend testovi (Linux), **0.5.3** | ✅ 638 passed | `backend/tests`, svi fajlovi, u paralelnim delovima (TESTING_REPORT 0k) |
| Backend testovi (Linux), **0.5.2** | ✅ 625 passed | `backend/tests`, svi fajlovi, u paralelnim delovima (TESTING_REPORT 0j) |
| Backend testovi (Linux), **0.5.1** | ✅ 478 passed | `backend/tests`, u petnaest delova paralelno (TESTING_REPORT 0i) |
| Backend testovi (Linux), **0.5.0** | ✅ 459 passed | `backend/tests`, u četrnaest delova paralelno (TESTING_REPORT 0i) |
| Backend testovi (Linux), **0.4.0** | ✅ 410 passed | `python -m pytest -q` u `backend/`, u četiri paralelna dela (TESTING_REPORT 0h) |
| Backend testovi (Linux), 0.3.0 | ✅ 306 passed | `python -m pytest -q` u `backend/` (TESTING_REPORT 0f). Prvi od pet run-ova imao je 1 pad; uzrok (trka u retry-u posla i u samom testu) je ispravljen, vidi sekciju 0f |
| Backend testovi i QA instalera na Windows-u (CI), **0.5.4** | ✅ | Run 51625785676 (commit 032a5b3): **656 passed**, QA instalera bez pada i bez preskočenih provera, pravo ažuriranje **31/31**, korisnički test klikanjem **39/39 izvršenih, 1 nije izvršena** (obaveštenje na ekranu). Raniji run 51615727473 je pao na prvom pokretanju Autopilota, vidi TESTING_REPORT 0l |
| Backend testovi i QA instalera na Windows-u (CI), **0.5.3** | ✅ | Run 51584200239 (commit d43d55f): **638 passed**, QA instalera **45/45**, pravo ažuriranje **31/31**, korisnički test klikanjem **39/39 izvršenih, 1 nije izvršena** (obaveštenje na ekranu). Raniji run 51569566228 je pao na dugmetu za rezervnu kopiju, vidi TESTING_REPORT 0k |
| Backend testovi i QA instalera na Windows-u (CI), **0.5.2** | ✅ | Run 51339416787 (commit d5a10e2): **625 passed**, QA instalera **45/45**, korisnički test klikanjem **39/39 izvršenih, 1 nije izvršena** (obaveštenje na ekranu) |
| Backend testovi i QA instalera na Windows-u (CI), **0.5.1** | ✅ | Run 51085926645 (commit 6208fdf): **478 passed**, QA instalera **45/45**, korisnički test klikanjem **37/37 izvršenih, 1 nije izvršena** (obaveštenje na ekranu). Dva ranija run-a su pala i otkrila greške, vidi TESTING_REPORT 0i |
| Backend testovi i QA instalera na Windows-u (CI), **0.4.0** | ✅ | Run 51032034084 (commit a6f540a): **410 passed**, QA instalera **45/45**, korisnički test klikanjem **36/36 izvršenih, 1 nije izvršena** (obaveštenje na ekranu). Tri ranija run-a su pala i otkrila greške, vidi TESTING_REPORT 0h |
| Backend testovi i QA instalera na Windows-u (CI), 0.3.0 | ✅ | Run 50905882513 (commit 1c693c5): **306 passed**, QA instalera **29/29**, korisnički test klikanjem **33/33 izvršene, 1 nije izvršena** (obaveštenje na ekranu). Raniji run 50893797536 (70f70ed): 306 passed, 29/29, 19/19 strana u WebView2 bez CSP grešaka. Run 50891856300 (61bcfc1) pao je na testu dokumentacije (kodna strana cp1252); ispravljeno u 70f70ed. TESTING_REPORT 0f-ci |
| Frontend | ✅ | `npx tsc --noEmit` bez grešaka; `npm run build` prolazi |
| Lint | ✅ | `pyflakes` nad `backend/app`, `backend/tests` i `tools/`: bez nalaza |
| Rust | ✅ | `cargo clippy --all-targets -- -D warnings`: 0 upozorenja |
| Dokumentacija upućuje samo na ono što postoji | ✅ | `test_documentation_references_exist`: imena testova, putanje i `python -m` moduli iz svih `.md` fajlova |

## 2. Statistički pregled

| Stavka | Status | Dokaz |
|---|---|---|
| Fudbalski backtest ponovljen trenutnim kodom | ✅ | `tools/audit_phase7/repro_football.py`: isti brojevi kao u izveštaju |
| Tržišni benchmark izračunat nezavisno (bez koda aplikacije) | ✅ | `tools/audit_phase7/indep_exact.py`: tačno poklapanje na 9.918 ocenjenih mečeva; razlika od 54 meča objašnjena (`indep_unrated_matches.py`) |
| Uparena razlika model − tržište nezavisno | ✅ | `indep_paired.py`: +0,0183 [+0,0151; +0,0216] prema Bet365 (model lošiji) |
| Tenis nezavisno | ✅ | `indep_tennis.py`: log loss 0,6251 (isto); ECE 0,027, a ne ranije navedenih 0,016 (dokumentacija ispravljena) |
| Ranking benchmark u `tennis_lab` | ✅ ispravljen | rezultat je zavisio od seed-a; `test_tennis_ranking_benchmark_does_not_depend_on_the_random_orientation` |
| Studija 0.5.0: 63 fudbalska modela, 111.169 mečeva | ✅ urađeno; ishod: bez prednosti | hipoteze zapisane pre rezultata, dve faze, Holm korekcija; `backend/app/research/published/football_quant.json`, `FOOTBALL_QUANT_V0_5_REPORT.md` |
| Istraživanje 0.4.0: fudbal 42.067 mečeva, tenis 57.564 meča | ✅ urađeno | walk-forward i Holm korekcija; MODELS_AND_VALIDATION, `AUTOMATION_AND_MODEL_AUDIT.md`. Fudbal: ništa ne pobeđuje tržište. Tenis: bolje od Elo modela, bez kvota za poređenje sa tržištem |
| Model statistički bolji od tržišta | ❌ | fudbal: težina modela w = 0 na svim tržištima, 0 opklada u backtestu; tenis i košarka: nema kvota za poređenje |
| Paper validacija (≥ 500 rešenih opklada, CLV > 0, yield CI > 0, bez koncentracije) | ❌ NOT VALIDATED | nijedna paper opklada na stvarnim AdmiralBet kvotama u ovom okruženju |

## 3. Bezbednost (sekcija 12 direktive)

| Stavka | Status | Dokaz |
|---|---|---|
| Tauri dozvole | ✅ | dve capability datoteke: dashboard sme samo `desktop_info`, `desktop_notify`, `open_data_dir`; ekran učitavanja samo svoje komande. `test_tauri_capabilities_stay_minimal`; ACL proveren u Windows CI-ju |
| CSP | ✅ | stroga CSP (`'self'`, bez inline koda), nigde `null`. `test_csp_is_strict_and_desktop_only_adds_the_tauri_ipc`; 19 strana bez CSP grešaka u WebView2 (CI) |
| API autentifikacija | ✅ | token pri svakom pokretanju, `hmac.compare_digest`. Svih 99 `/api` ruta odbija zahtev bez tokena, osim `/api/health`: `test_every_api_route_needs_the_token_and_a_loopback_host_in_desktop_mode` |
| Provera Host zaglavlja | ✅ | od faze 7 za sve putanje, i statičke fajlove. `test_host_allow_list_blocks_dns_rebinding` |
| CSRF | ✅ | `Origin` i `Sec-Fetch-Site` za izmene; token ide u zaglavlju, ne u kolačiću, pa ga strani sajt ne može poslati. `test_cross_site_writes_refused` |
| Tajne | ✅ | samo poznata imena ključeva, zabranjene reči (password, bookmaker), OS keyring, redigovanje u logu. `test_secrets_policy`, `test_logs_never_contain_secret_values_even_in_tracebacks`, `test_no_secret_values_in_tracked_sources`; pretraga cele git istorije i `frontend/dist`: čisto |
| Keyring | ✅ | ključ iz podešavanja ide samo u OS credential store; nije ni u jednom API odgovoru ni u jednom fajlu u folderu podataka (baza, WAL, logovi): `test_api_key_goes_only_to_the_os_credential_store` (zamenski store, SIMULIRANO). **Pravi Windows Credential Manager** proveren na čistoj Windows mašini: ključ je u njemu, nije ni u jednom pročitanom fajlu, a brisanje radi (TESTING_REPORT 0g) |
| Pristup bazi | ✅ / ⚠️ | vrednosti uvek kao parametri; imena kolona samo iz konstanti u kodu (bandit B608 pregledan, 0 HIGH). Baza nije šifrovana (KNOWN_LIMITATIONS 23) |
| Izloženost lokalnog API-ja | ✅ | sluša samo 127.0.0.1; `/docs` i `/redoc` uklonjeni, šema samo na `/api/openapi.json` iza tokena. `test_no_public_schema_pages` |
| Ranjivosti zavisnosti | ✅ | `pip-audit` 0, `npm audit` 0, `cargo audit` 0 ranjivosti i 3 upozorenja „unmaintained“ (Linux D-Bus paketi, nisu u Windows build-u) |
| Logovanje osetljivih podataka | ✅ | vidi „Tajne“ |
| Integritet backup-a | ✅ | SHA-256 manifest, provera pre vraćanja. `test_changed_backup_is_detected_and_never_restored` |
| Migracije baze | ✅ | backup pre migracije; v4 → v10 na stvarnoj 0.2.0 bazi u Windows CI-ju. `test_database_is_backed_up_before_migrations_change_it`, `test_migrates_old_database` |
| Rad u pozadini (Task Scheduler), **0.4.0** | ✅ | ograničena prava, samo dok je korisnik prijavljen, bez lozinke, bez web servera. `test_the_entry_has_no_password_no_admin_rights_and_never_overlaps` |
| Ključ u grešci posla ili obaveštenju, **0.4.0** | ✅ ispravljeno | `test_a_key_in_an_error_reaches_neither_the_job_nor_the_notification` |
| Pickle fajlovi | ✅ | model artefakti i istraživački keš učitavaju se samo uz odgovarajući SHA-256. `test_model_artifact_checksum_is_recorded_and_enforced`, `test_research_cache_is_never_unpickled_without_a_matching_checksum` |

## 4. Instaler

| Stavka | Status | Dokaz ili razlog |
|---|---|---|
| Potpis instalera (Authenticode) | ❌ 🔒 | nema sertifikata; SmartScreen upozorava. Korisnik proverava SHA-256 (INSTALL.md) |
| Potpisana ažuriranja (Tauri updater), **0.5.3** | ✅ | run 51584200239: pravo ažuriranje na Windows-u 31/31 (`desktop/scripts/windows-update-test.ps1`), pravila u `backend/tests/test_updates.py`. Test koristi adresu na istoj mašini; put od GitHub-a do instalirane aplikacije može da se proveri tek sa sledećim izdanjem |
| WebView2 | ✅ | na mašini sa koje je WebView2 prethodno uklonjen, instaler ga je sam dodao (158 uklonjen → 159 instaliran; TESTING_REPORT 0g) |
| Čista instalacija | ✅ | nova virtuelna mašina, čarobnjak prođen klikanjem, pokretanje iz Start menija (TESTING_REPORT 0g) |
| Nadogradnja | ✅ | CI: 0.5.3 → 0.5.4, baza ostaje v15, probni red sačuvan. Ranije: 0.5.2 → 0.5.3, baza ostaje v15, probni red sačuvan. Ranije: 0.5.1 → 0.5.2, baza v12 → v15, probni red sačuvan. Ranije: 0.4.0 → 0.5.1, baza v11 → v12, probni red sačuvan. Ranije: 0.3.0 → 0.4.0, baza v10 → v11, probni red sačuvan, stari paketi uklonjeni. Ranije: 0.2.0 → 0.3.0 |
| Autopilot u instaliranoj aplikaciji, **0.5.2** | ✅ | CI, stvarna preuzimanja: prvi krug za 3,7 minuta, model istreniran, analiza završena. Bez AdmiralBet cena, jer nema ključa |
| Rad u pozadini na Windows-u, **0.4.0** | ✅ / ⚠️ | CI: zadatak napravljen iz aplikacije, Windows ga pokreće dok je aplikacija zatvorena, ništa ne ostaje da radi, deinstalacija ga briše. Nije provereno višednevno na pravom računaru |
| Deinstalacija | ✅ | CI: fajlovi i registry uklonjeni, korisnička baza ostaje; i klikanjem, gde je brisanje podataka ponuđeno i podrazumevano isključeno |
| Čuvanje baze | ✅ | CI: posle deinstalacije i ponovne instalacije baza i probni red postoje |
| Gašenje backend-a | ✅ | CI: zatvaranje prozora i prinudno gašenje aplikacije; backend se gasi sam |
| Bez zaostalih procesa | ✅ | CI: posle zatvaranja, prinudnog gašenja, neuspelog pokretanja i deinstalacije |
| Windows obaveštenja (toast) | ⚠️ | Windows prima obaveštenje (vidi se u istoriji obaveštenja). Na ekranu nije viđeno: virtuelna mašina ne crta nijedno obaveštenje, ni kontrolno iz Windows PowerShell-a (TESTING_REPORT 0g) |
| SmartScreen | ✅ | upozorenje „Windows protected your PC“ viđeno pri otvaranju preuzetog instalera (na virtuelnoj mašini je SmartScreen prvo uključen). Upozorenje ostaje dok instaler nije potpisan |
| Fizički Windows test | ❌ | nije urađen: isti koraci prolaze na virtuelnoj mašini (Windows Server 2025), ali to nije fizički računar sa Windows 10/11. Postupak je u INSTALL.md, sekcija 9a |

## 5. Izdanje

| Stavka | Status | Napomena |
|---|---|---|
| Verzija | ✅ 0.5.4 | `desktop/src-tauri/tauri.conf.json`, `desktop/src-tauri/Cargo.toml`, `desktop/package.json`, `APP_VERSION` u `backend/app/config.py`. `frontend/package.json` ostaje 0.1.0: privatni paket, broj se nigde ne prikazuje |
| Instaler i SHA-256, **0.5.4** | ✅ | `AdmiralBet-Analyst_0.5.4_x64-setup.exe` na strani izdanja; SHA-256 `52611358b8041181c6d26489c23c37587451927117cbf1be2d21652879e01b93`. Nema Windows sertifikat |
| Instaler i SHA-256, **0.5.3** | ✅ | `AdmiralBet-Analyst_0.5.3_x64-setup.exe` na strani izdanja; SHA-256 `d4725867436d7bd5f4a8b7112c7cc271e9f11ab352477a9954e4465d908d1de9`. Nema Windows sertifikat |
| Instaler i SHA-256, 0.5.2 | ✅ | artefakt `AdmiralBet-Analyst-Windows-installer` u CI run-u 51339416787; SHA-256 `d5355af57d5b7126c9302daedb41f8eb8915ca7174507efe45f4cd105d3a77e8` (i u `.sha256` fajlu uz instaler). Artefakt nije izdanje: nepotpisan je |
| GitHub Release, **0.5.4** | ✅ | [v0.5.4](https://github.com/yeateri134-spec/admiralbet-analyst/releases/tag/v0.5.4), objavljeno 24.12.2026. uz odobrenje vlasnika, tek posle svih Windows testova |
| GitHub Release, **0.5.3** | ✅ | [v0.5.3](https://github.com/yeateri134-spec/admiralbet-analyst/releases/tag/v0.5.3), objavljeno 24.12.2026. uz odobrenje vlasnika, tek posle svih Windows testova. Javno preuzeti fajlovi su isti kao testirani |
| Beleške izdanja | ✅ | `desktop/release-notes/0.5.4.txt`; vide se na strani izdanja i u samoj aplikaciji |

## 6. Šta blokira „spremno za produkciju“

1. **Fizički Windows test** na računaru sa Windows 10/11 (posebno: obaveštenje na ekranu). Ostali koraci prolaze na čistoj
   virtuelnoj mašini (TESTING_REPORT 0g).
2. **Potpis instalera** (sertifikat za potpisivanje koda). Odluka vlasnika; sertifikat se plaća.
3. **Statistička validacija**: stvarne AdmiralBet kvote kroz ručni uvoz, pa najmanje 500 rešenih paper opklada sa
   pozitivnim CLV-om, yield CI iznad 0 i tržišnim benchmarkom. Do tada je status NOT VALIDATED i izlaz NO BET.
4. **AdmiralBet kvote automatski**: test ugovora je prošao pravim ključem 24.12.2026. i vlasnik je potvrdio uzorak. Ostaje da se proveri rad kroz
   više dana i čitanje drugih kladionica pravim ključem.
6. **Ostali provajderi sa pravim ključem** (The Odds API, API-Football, Anthropic): nisu testirani sa pravim nalogom. Nalog
   otvara vlasnik; plaćeni planovi traže njegovu potvrdu. Aplikacija radi i bez njih.
7. **Uslovi korišćenja podataka**, **0.5.0**: football-data.co.uk dozvoljava samo privatnu upotrebu. Za javno izdanje treba dozvola ili
   licencirani izvor. Odluka vlasnika.
