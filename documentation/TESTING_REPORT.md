# Testing report — AdmiralBet Analyst 0.5.4

Date: 2026-12-24 · branch `claude/release-0.5.4` (section 0l), `claude/release-0.5.3` (section 0k). Section 0j was written on `claude/quant-052-1798024611`, section 0i on
`claude/football-quant-1797941961`, section 0h on
`claude/quant-engine-1797921914`. Older sections were written on
`claude/elite-desktop-1797775683` and `claude/quant-audit-1797775683` and are kept as they were. Every result below comes from a command that was run. Anything that was not run is
listed under "Not tested".

## 0l. Version 0.5.4 (prices compared at the same time, monthly quota), 2026-12-24

| Check | Result |
|---|---|
| Backend tests on Linux (parallel parts, every test file) | **656 passed, 0 failed** (17 new in `backend/tests/test_reference_timing.py`, 1 in `test_phase6_hardening.py`) |
| Backend tests on Windows | **656 passed, 0 failed** (run [51625785676](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51625785676), commit `032a5b3`) |
| Installer QA on Windows | every check passed, 0 not run, with the upgrade 0.5.3 → 0.5.4; the test row written before the upgrade is still there |
| Real update on Windows | **31 of 31 passed** |
| Click-through on a clean Windows machine | **39 passed, 0 failed, 1 not run** (notification drawn on the screen: that machine draws none). First Autopilot run 3.9 min, 22 matches, all with at least 3 other bookmakers |
| Installer | `AdmiralBet-Analyst_0.5.4_x64-setup.exe`, SHA-256 `52611358b8041181c6d26489c23c37587451927117cbf1be2d21652879e01b93`. Signed with the key of the updater, not with a Windows certificate |
| Public release | [v0.5.4](https://github.com/yeateri134-spec/admiralbet-analyst/releases/tag/v0.5.4); the installer downloaded from the public address has that checksum |
| `tsc`, frontend build, `pyflakes` | clean |
| Changed page in a browser, **SIMULATED** OddsPapi answers | bookmakers chosen from the list of the key, saved, read; one outside the plan is named and costs no request |

**Real data.** On 2026-12-24 the contract test of the OddsPapi connector passed with the owner's real key in version 0.5.3: 8 of 8 leagues, 49 matches
with a complete 1X2 under the name `admiralbet.rs`, margin 5.6% to 8.1%. The owner compared the sample with the site and confirmed it. The first refresh stored
22 matches and 423 prices. This is what the owner's screen showed; it was not run in CI.

**The fault this version removes.** Today's real file of football-data.co.uk in a temporary database, with SIMULATED AdmiralBet prices and SIMULATED prices of four bookmakers
read 16 hours later: the paper rule refused 20 of 20 matches ("read 17 h apart"), with and without the four fresh bookmakers. With 0.5.4 all 20 are compared with the
four fresh ones; the file alone still refuses all 20.

**The quota.** Simulated 31-day month, 250 requests, 30 kept: a refresh of 11 requests is possible from the 1st, at least 19 times, at most 48 hours apart, and never uses the
reserve. Before, the first one was possible on the 12th.

**The fault the first release run showed (run 51615727473).** 38 steps of the click-through passed, one failed: the first Autopilot run had not ended after
20 minutes, and the release was not published. In that run the backup was made while "Match discovery" was working, and the same backup was then restored. The
restored database still said that the job was running, so Autopilot waited for it, and every new job of that kind was refused until the next start of the app. The evidence
files of the run could not be read, so this is concluded from its log (1 match stored instead of about 20, no training job, 2 jobs closed at the next start) and from a test
that repeats the sequence and failed before the fix. The same sequence with the real download on Linux gave the same backup (1 match, job "running");
with the fix Autopilot then ended in 147 s. The fault is older than 0.5.4; earlier runs did not show it because the public file then held no upcoming match and the
job ended at once. A restore now closes such jobs, and one that waited for its next attempt gets it.

**Not tested:** reading other bookmakers with a real key, and several days of real operation.

## 0k. Version 0.5.3 (automatic updates), 2026-12-24

| Check | Result |
|---|---|
| Backend tests on Linux (parallel parts, every test file) | **638 passed, 0 failed** |
| Backend tests on Windows | **638 passed, 0 failed** (run [51584200239](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51584200239), commit `d43d55f`) |
| Installer QA on Windows | **45 of 45 passed, 0 not run**, with the upgrade 0.5.2 → 0.5.3; the test row written before the upgrade is still there |
| Real update on Windows | **31 of 31 passed** |
| Click-through on a clean Windows machine | **39 passed, 0 failed, 1 not run** (notification drawn on the screen: that machine draws none). "Create backup now" took 0.3 s |
| Installer | `AdmiralBet-Analyst_0.5.3_x64-setup.exe`, SHA-256 `d4725867436d7bd5f4a8b7112c7cc271e9f11ab352477a9954e4465d908d1de9`. Signed with the key of the updater, not with a Windows certificate |
| Public release | [v0.5.3](https://github.com/yeateri134-spec/admiralbet-analyst/releases/tag/v0.5.3); the files downloaded from the public address are identical to the tested ones |
| `tsc`, frontend build | clean |

**What the update test does.** It installs an older test build that trusts a key made for the test and looks for updates on an address of the same
machine. It must refuse an update signed with another key, a file changed after signing and a file whose signed version differs from the announced one.
Then it installs the right one: it waits for a running job, can be cancelled, stores a backup, closes, installs, opens the new version, and the data is
still there. The way from GitHub to an installed copy is not part of it: it can be tried only after the first two public releases exist.

**The fault the first release run showed (run 51569566228).** All checks passed except the click-through: "Create backup now" gave no answer, and the
release was not published. The test did not record what the page said, so the exact cause of that one failure is not known. Repeating the click in the
installed app about 3,200 times, and the same requests against the packaged program, showed three weaknesses. All three were already in 0.5.2.

| Weakness | Evidence | Now |
|---|---|---|
| The backup, the backup list and the version used the shared database connection without its lock. Two requests at once could read each other's rows, and the page showed error 500 | 163 errors in 5,505 backups under load on Windows with the old code | 0 server errors in 5,476 with the new code; `test_requests_at_the_same_time_do_not_mix_up_their_answers` |
| A backup waited as long as a job kept writing | a test with a writing job: no end with the old code | `test_a_backup_does_not_wait_for_a_job_that_is_writing` |
| One backup waited for the disk ten times. The disk of the test machines slows down now and then (12 of 12 at the same moment, old and new code) | thread dumps: the backup stood in the write to the disk while nothing else ran | one wait per backup; `test_a_backup_is_on_the_disk_before_its_manifest_says_it_is_good`. Slowest backup in the installed app: 3.1 s in 104 starts. Old code in 101 starts: 8.3 s, and one that stood for more than 4 s before the measuring probe itself ended the program. A slow disk still makes a backup slow |

One machine of that comparison also reported 142 requests that never reached the program. The test opened a new connection for every request there; with
connections that stay open this did not come back (1,836 backups; the only failures were the first request of each of the 42 starts, which the test sent
over a connection to the program it had just ended). A failed backup now tells its reason on the page and in the log, and the click-through reports the
time and the message of the page.

## 0j. Version 0.5.2, 2026-12-23

| Check | Result |
|---|---|
| Backend tests on Linux (parallel parts, every test file) | **625 passed, 0 failed**. 0.5.1 had 478 |
| Backend tests on Windows | **625 passed, 0 failed** (run [51339416787](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51339416787), commit `d5a10e2`) |
| Installer QA on Windows | **45 of 45 passed, 0 not run**, with the upgrade 0.5.1 → 0.5.2 and database v12 → v15; the test row written before the upgrade is still there |
| Click-through on a clean Windows machine | **39 passed, 0 failed, 1 not run** (notification drawn on the screen: that machine draws none). Two steps are new: the dashboard keeps the origins apart, and *Price quality* and the locked future test open |
| Installer | `AdmiralBet Analyst_0.5.2_x64-setup.exe`, SHA-256 `d5355af57d5b7126c9302daedb41f8eb8915ca7174507efe45f4cd105d3a77e8`, not signed |
| `pyflakes`, `tsc`, frontend build | clean |
| Self-test of the running app | passed; it also proves that the locked models still give the predictions of the day they were locked |
| 7 pages of the interface in a browser, simulated data | no `undefined`, no overflow, no console error; screenshots looked at |

**What the directive asked to test, and where it is.**

| Topic | Test file |
|---|---|
| odds timestamp alignment, data provenance, de-vig, EV | `backend/tests/test_odds_quality.py`, `backend/tests/test_value_tickets_risk.py` |
| H10 | `backend/tests/test_h10_forensics.py` |
| future holdout protection, model registry | `backend/tests/test_future_holdout.py`, `backend/tests/test_negative_cases.py` |
| leakage prevention | `backend/tests/test_quant_experiments.py`, `backend/tests/test_future_holdout.py`, `backend/tests/test_negative_cases.py` |
| ticket correlation, joint probability, Monte Carlo | `backend/tests/test_ticket_dependence.py`, `backend/tests/test_ticket_intelligence.py` |
| paper trading, settlement, backup and restore | `backend/tests/test_negative_cases.py`, `backend/tests/test_odds_quality.py`, `backend/tests/test_phase6_hardening.py` |
| the whole path from a price to a ticket | `backend/tests/test_football_end_to_end.py` |

**Faults the new tests found in 0.5.1.** The full list is in `V052_FORENSIC_AUDIT.md`. The last ones were found while the negative cases were written: a
match stored twice could enter the tracked record twice, and restoring an older backup removed the result of the locked future test and paper bets
without a word.

**Simulated, not proof that the real service works:** every answer of OddsPapi, API-Football and The Odds API, and every AdmiralBet price in the
tests. No AdmiralBet price has been received from a real source.

## 0i. Versions 0.5.0 and 0.5.1, 2026-12-22

| Check | 0.5.0 | 0.5.1 |
|---|---|---|
| Backend tests on Linux (parallel parts) | 459 passed | **478 passed** |
| Backend tests on Windows | 459 passed (run 51074591197) | **478 passed** (run [51085926645](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51085926645), commit `6208fdf`) |
| Installer QA on Windows | **failed: 1 of 45 checks.** The home page of the installed app answered with HTTP 500 | **45 of 45 passed**, with the upgrade 0.4.0 → 0.5.1 and database v11 → v12 |
| Click-through on a clean Windows machine | not run, because the installer QA failed | **37 passed, 0 failed, 1 not run** (notification drawn on the screen: that machine draws none) |
| Installer | not published | `AdmiralBet Analyst_0.5.1_x64-setup.exe`, SHA-256 `aebe90a44da65ac9adba4edc03ab504ac972f208587c099fae1264ef676a67b4`, not signed |
| Packaged backend started on Linux: 9 addresses of the main pages and the self-test | not checked, and that is why the fault was missed | all answered, self-test passed |
| `pyflakes`, `tsc`, frontend build | clean | clean |

**The fault in 0.5.0.** The package lacked `catalogue.json` (the list of sources) and `closing_model.json` (the expected closing price). The first
broke the home page. The second would have kept the third paper strategy from ever running, without any message. The tests did not see it because
they run from the source folder, where the files exist. Since 0.5.1 the build takes every JSON file of the program, the self-test checks the files
and the first page, and the Windows workflow asks for the main pages before it builds the installer.

**The fault the first 0.5.1 build showed (run 51079558127).** On the Windows machine the first training ended after less than 43 s, and Autopilot still
reported the run as done. The downloads alone need at least 72 s (48 files, 1.5 s apart), so it ended during the downloads. The exact message was not
printed, so the cause of the interruption is not known. In that run 475 tests and 45 of 45 installer checks passed, and the click-through ended with
36 passed and 1 failed. Now a failed step makes the whole run *failed* and names the reason, a lost connection is tried up
to three times, and a refusal by the site is not repeated. In the final run the training succeeded at the first attempt, so the repeated attempt was
seen only in the automatic tests with a simulated failure, not on Windows.

**First Autopilot run on Windows, real data, installed app:** 3.6 min; two matches found, model trained, analysis finished, background runs on, AdmiralBet
prices still waiting for the user's key.

**First Autopilot run, real data, empty data folder, Linux:** started 14:09:47, finished 14:16:23 UTC (6 min 36 s). Two upcoming matches and 70 prices
of other bookmakers were stored, the first football model was trained and activated as *not market-validated*, and the analysis ended without a
qualified selection. No AdmiralBet price was read, because no key is stored.

**Price rule study (H10), real data:** not confirmed; numbers in MODELS_AND_VALIDATION.md.

Simulated, not proof that the real service works: every answer of OddsPapi, API-Football and The Odds API in the tests.

## 0h. Version 0.4.0, 2026-12-22

| Check | Result |
|---|---|
| Backend tests on Linux (`python -m pytest -q`, four parallel parts) | **410 passed** (92 + 153 + 110 + 55) |
| Backend tests on Windows | **410 passed** (run 51032034084) |
| Installer QA on Windows (`desktop/scripts/windows-qa.ps1`) | **45 of 45 passed, 0 not run**: upgrade 0.3.0 → 0.4.0 with database v10 → v11, background runs, uninstall, reinstall |
| Click-through on a clean Windows machine (`desktop/scripts/windows-user-test.ps1`) | **36 passed, 0 failed, 1 not run** (notification drawn on the screen: that machine draws none) |
| Installer | `AdmiralBet Analyst_0.4.0_x64-setup.exe`, SHA-256 `9f50df6013ded7d689af6e7821968c719759896909a2b407be9e0ea2c68191f2`, built from `a6f540a`, not signed |
| Background run through the desktop shell on Linux, real football-data.co.uk files | 30 s; a second run at once does nothing; a run while the app is open does nothing; killing the shell ends the engine; opening the app during a job took 2 s, the job was cancelled and its time slot stayed free |
| `pyflakes`, `tsc`, frontend build, `cargo clippy -D warnings`, `npm audit`, `pip-audit` | clean |

Background runs on the Windows machine: the app created the entry (limited rights, signed-in user only); Windows started it
while the app was closed; provider checks, analysis, monitoring and the daily report finished; nothing was left running;
the entry disappeared when the setting was turned off and with the uninstaller. The downloads were switched off in that
test, and the database was empty, so it shows that the mechanism works on Windows, not that a full day of data was
processed there.

| Run | Result |
|---|---|
| [51012229959](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51012229959) | failed: 2 of 404 backend tests. Windows could not read who owns the data folder (fixed) |
| [51014722666](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51014722666) | failed in the installer QA: **a background run started by Task Scheduler never ended, and the app could not open meanwhile** |
| [51019254447](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51019254447) | everything passed |
| [51023906185](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51023906185) | tests and installer QA passed, now with a notification from a background run in the Windows notification history; the walk-through was cancelled by the next push |
| [51027192120](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51027192120) | tests and installer QA passed, walk-through failed in one step: Restore was pressed while the first automatic job was working |
| [51032034084](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/51032034084) | everything passed |

The second failure was a serious fault in the application. The engine waited in a read on the input pipe of the shell,
and that fits a known Windows behaviour in which loading compiled packages then waits too. The pipe is now looked at
without waiting, a forced end no longer runs library clean-up, and the app ends a background run that does not react
within 25 seconds. The blocked threads themselves were not observed; what is proven is that the same test passes after
the change.

The failed Restore step was a gap in the test: the application refuses a restore while a job is running and says so on the
page. Repeated on Linux in the real page with a **SIMULATED** running job: refused with that message, accepted when the job
ended. The test now waits and presses again, as the message asks. The review of that code found a small fault in the
application: a job could start between the check and the replacement of the database. The two are now one step
(`test_no_job_can_start_between_the_check_and_the_restore`, which fails on the old code).

Not tested: AdmiralBet prices with a real OddsPapi key (the feed tests use **SIMULATED** answers), a physical PC with
Windows 10/11, a background run over several days, sleep and wake-up of a real computer.

## 0g. Automated Windows user walk-through, 2026-12-21

`desktop/scripts/windows-user-test.ps1` does on a new, disposable Windows machine (GitHub Actions, Windows Server 2025
with a desktop session) what a user does with the application, by clicking. It is a virtual machine in the cloud, **not
a physical PC with Windows 10/11**. Simulated input: a made-up API key and a budget of 137; the database is empty.

| Step | Result |
|---|---|
| Machine without WebView2 | WebView2 158 removed first; **the installer brought WebView2 159** |
| Installer wizard | all 4 pages clicked, version 0.3.0 registered, Start menu shortcut created |
| Start from the Start menu | backend healthy, window works |
| Settings | version, schema v10 and "credential store available" shown; self-test passes; "Open data folder" opens the folder in Explorer |
| **Real Windows Credential Manager** | a key saved in Data Providers is listed by `cmdkey`; its value is in no readable file of the data folder or the window profile (11 profile files were locked by the running browser and not read) and not on the page; Remove deletes it |
| Backup | create, verify and restore from the window; the safety copy is made |
| RUN FULL AI ANALYSIS on an empty database | ends in **NO BET** |
| Second start | brings the minimised window back; still one application and one backend |
| Close, restart, End task | no backend process left; the saved budget survives |
| Uninstaller wizard | "Delete the application data" is offered and off by default; program removed, database kept; the reinstalled application finds it |
| Windows notification | **received by Windows** (it is in the notification history with its text). **Not seen on the screen**: the machine draws no banners at all (Windows reports "quiet time", the first hour of a new account), and a control notification from Windows PowerShell was not drawn either |
| SmartScreen | opening the downloaded, unsigned installer through Explorer shows "Windows protected your PC … More info / Don't run". SmartScreen is off on CI images, so the script turned it on, as it is on an ordinary PC |

| Run | Result |
|---|---|
| [50900891028](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50900891028) | failed: 1 passed, 4 failed, 1 not run. The script did not click the installer (a fault in the script) |
| [50902790033](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50902790033) | failed: 32 passed, 1 failed (notification not seen on the screen), 1 not run (SmartScreen) |
| [50903957523](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50903957523) | 32 passed, 0 failed, 2 not run. The control notification shows that this machine draws none |
| [50904904613](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50904904613) | 33 passed, 0 failed, 1 not run (the notification on the screen) |
| [50905882513](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50905882513) | the full workflow on `1c693c5`: **306 backend tests passed on Windows, installer QA 29 of 29 (0 not run), walk-through 33 passed, 0 failed, 1 not run** (the notification on the screen). Installer SHA-256 `39e15fba0dec888bed276c79fb1b033240594baf3bbc833b1c6e4a90ef4d7599` |

The first four runs used the installer of run 50896318357. The walk-through is now the second job of
`.github/workflows/desktop-windows.yml` and runs after every installer build; the last run used the installer it had
just built.

Problems found while writing it, all in the test and not in the application: PowerShell 7 UI Automation does not
report the buttons of a classic installer window, so the first run clicked nothing (now plain window messages); and
"notification accepted" proved little, because the notification plugin ignores errors on Windows, so the test now reads
the Windows notification history. One fault in the application was corrected on the way: the update check pointed to a
guide path that does not exist (`test_documentation_references_exist` now covers the guides named by the application).

## 0f. Audit phase 7 (final independent audit), 2026-12-21

| Check | Result |
|---|---|
| `python -m pytest -q`, five full runs | run 1: **1 failed**, 296 passed (106 s); run 2: 298 passed (83 s); run 3 under heavy CPU load: 298 passed (283 s); run 4 after the security changes: 305 passed (83 s); run 5, final: **306 passed** (80 s) |
| The run-1 failure | `test_a_retry_does_not_run_after_cancel_or_the_kill_switch` saw 3 calls instead of 2 while `cargo clippy` compiled in parallel. Alone, 25 of 25 repeats passed under a busy-loop CPU load. Two causes were found: the test's 0.2 s backoff could expire before the cancel was written (test fixed: 1.5 s backoff, a checked precondition), and **a real race in the product**: a kill switch written between `_retry`'s check and its `running` update did not stop the retry. Fixed (the stop is read again after the update); `test_a_kill_switch_written_while_a_retry_starts_still_stops_it` fails without the fix |
| `python -X warn_default_encoding -m pytest tests/test_phase7_final.py` | no implicit text encoding left in the phase 7 tests or in `backend/app/research/cache.py` (added after the Windows failure below) |
| `pyflakes backend/app backend/tests tools` | clean (two unused imports in older tests removed) |
| `npx tsc --noEmit`, `npm run build` | clean |
| `cargo clippy --all-targets -- -D warnings` | 0 warnings |
| Dependency audit | `pip-audit`: 0; `npm audit` (production and all): 0; `cargo audit`: 0 vulnerabilities, the same 3 "unmaintained" warnings (Linux D-Bus crates, not in the Windows build) |
| `bandit -r backend/app` (installed in this container only, not a project dependency) | 0 HIGH. MEDIUM B608 (SQL text): identifiers come from constants in the code and values are bound; reviewed one by one in audit, closing, `db.insert`, paper, notifications, daily report, backup and migrations. B301 (pickle): model artefacts are hash-checked; the research cache now is too; the unchecked `FootballArtifact.load` was removed |
| Secret scan | tracked files, the full git history of all branches and `frontend/dist`: no secret. The only hit is the self-test placeholder `api_key="selftest-no-request"` |
| Route inventory (`test_every_api_route_needs_the_token_and_a_loopback_host_in_desktop_mode`) | 99 `/api` routes; every one refuses a request without the token except `/api/health`; every path, static ones included, refuses a foreign Host; the schema lists no route that does not exist |
| Mutation checks (each test must fail on the bug it guards) | the documentation test fails on 4 deliberately broken references; the keyring test fails when the key is written into the database; the kill-switch test fails without the fix; the ranking benchmark test fails with the old code |
| Independent statistics | every number in the reports re-derived by the application (reproduction) and by scripts that do not import it (`tools/audit_phase7/`). Matches: football market benchmark, model log loss, 9,918 rated matches, w = 0, tennis Elo 0.6251, tennis backtest 0.6170. Differences: tennis ECE is 0.027, not 0.016; the ranking benchmark depended on the random seed (fixed, 0.6387). Details in `tools/audit_phase7/README.md` |

What the phase 7 tests prove (simulated data, marked as such): the Event Board shows source and import time; the
tennis benchmark is never reported as CLV; the ranking benchmark does not depend on the row orientation; no API route
is reachable without the token or from a foreign Host; there are no public schema pages; the Tauri capabilities stay
minimal; a research cache file without a matching checksum is never unpickled; no secret value is in a tracked
source; every test, path and module the documentation cites exists; a key saved in Settings goes only to the OS
credential store (an in-memory stand-in here) and not into any API response or file in the data folder.

### 0f-ci. Windows CI during phase 7

| Run | Commit | Result |
|---|---|---|
| [50888640207](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50888640207) | `0c8ec28` | success: 297 backend tests on Windows, **29/29** installer QA checks, 0 not run. Installer SHA-256 `59179324638bcc65edfde6e2e690d8041b8959da9a88b0b225dc08ac65d77a5d` |
| [50891856300](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50891856300) | `61bcfc1` | **failed** at the backend tests: 1 failed, 304 passed. `test_documentation_references_exist` read the Markdown files with the Windows default code page (cp1252), which cannot decode the Serbian letters. A bug in the test, not in the application (the application does not read these files). The build and installer QA did not run. Fixed by reading every file in the test as UTF-8 |
| [50893797536](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50893797536) | `70f70ed` (the fix) | **success**: **306 backend tests passed on Windows**; installer QA **29 of 29 checks passed, 0 not run** (upgrade from 0.2.0 with schema v4 → v10 and the marker row kept, no stale package, token required, WebView2 smoke of the installed app: **all 19 pages including `/events` render, no CSP violation, no page error**, ACL refuses `retry_backend` from the dashboard, close and hard kill leave no backend process, the failed-start screen works under its CSP, uninstall keeps the database, reinstall uses it). Installer `AdmiralBet Analyst_0.3.0_x64-setup.exe`, SHA-256 `619535c367e99cd5d2573605f7a59f4b7d1568c6624f79d0581bbe6a1e6103ab` |

## 0e. Audit phase 6 (desktop production hardening), 2026-12-21

| Check | Result |
|---|---|
| `python -m pytest -q` | **296 passed** in 107 s (272 after phase 5 + 24 in `test_phase6_hardening.py`) |
| `test_phase6_hardening.py` and the agent tests repeated 5 times (threads, timeouts) | 40 passed every time |
| `python -m pyflakes app tests/test_phase6_hardening.py`, `npx tsc --noEmit`, `npm run build` | clean; bundle 345.67 kB (100 kB gzip) |
| Dependency audit | `pip-audit -r backend/requirements.txt`: no known vulnerabilities; `npm audit` (frontend, desktop): 0; `cargo audit` (437 crates): 0 vulnerabilities, the same 3 "unmaintained" warnings as before (zbus_names, zvariant, zvariant_derive; Linux D-Bus, no fixed release) |
| Browser CSP QA (Playwright, Chromium, copy of the simulated QA database, scratch port) | all **19 routes** render under the strict CSP with **0 CSP violations and 0 page errors** (after fixing the Automation crash below); every response, including 403 and 404, carries the security headers; `/api` responses carry `Cache-Control: no-store` |
| Backups through the API on that copy | manual backup: schema 10, manifest with SHA-256, integrity ok, paper chain head `432682953c1f…` = the head `/api/paper/verify` reports; no `-wal`/`-shm` next to the copy; list shows `unverified` until checked, `ok` after **Verify**; restoring an older auto backup (schema 9, no manifest, shown as `legacy`) returned `migrations_applied: [10]`, `integrity_after: ok`, a safety copy, and an audit entry `backup.restore` |
| Migration v9 → v10 on that copy | version 10; column `model_versions.artifact_sha256`; indexes `ix_tickets_run`, `ix_tickets_open`; a `pre-migrate-v9` backup was taken first |
| Performance, small simulated database | API responses 1–3 ms |
| Performance, synthetic large database (86 MB: 3,004 events, 384k odds snapshots, 48k predictions, 3k tickets; SIMULATED, generator not in the repository) | overview 33 ms, predictions 45 ms (396 kB), odds monitor 30 ms, tickets 162 ms (2.5 MB, because the generator put all 3k tickets in one run), other pages < 40 ms; start-up including the automatic backup, its integrity check and the SHA-256 of 86 MB: < 1 s |
| Agent state isolation (M3) overhead | one deep copy per step: 28 ms for 500 candidates, 93 ms for 2,000, 241 ms for 5,000 |
| Linux Tauri release build (`cargo`, about 3 min) run under Xvfb with the development backend | dashboard v0.3.0 renders under the Tauri CSP; the per-launch token works; closing the window the way a window manager does (`WM_DELETE_WINDOW`) logs `backend stopped` and leaves no process; `kill -9` of the app: the backend exited by itself after 3 s; a backend that cannot start: the loading screen shows the error with **Retry** and **Open data folder** (after the fix below) |
| `desktop/scripts/webview-smoke.cjs` dry run against headless Chromium | the flow works; the Tauri-only checks (`invoke`, desktop token) fail outside Tauri, as expected. In the Windows workflow it runs against the real WebView2 |
| `desktop/scripts/windows-qa.ps1` | parsed with PowerShell 7.4.6 on Linux; runs only on Windows (CI or a physical PC) |

What the phase 6 tests prove (simulated data, marked as such): the API's CSP is strict (`'self'` only, no inline
script or style, `object-src 'none'`, `frame-ancestors 'none'`) and adds the Tauri IPC origin only in desktop mode;
security headers are on every response including refusals; a backup gets a manifest (SHA-256, schema, integrity,
paper and settlement chain heads), is written without WAL files, and a changed byte is detected and never restored;
a damaged backup and one from a newer app version are refused; an older-schema backup is restored and migrated; a
safety copy is taken before every restore; restore is refused with 409 while a job runs and is audited; a name that
is not a backup (`evil.sqlite3`) gives 400, a missing one 404; prune keeps 14 regular and 3 pre-migration copies and
removes their manifests; paths with non-ASCII characters and `#`/`?` work; the model artifact's SHA-256 is recorded
at registration and checked before `pickle.loads`, a changed artifact is not loaded and its sport is skipped (fail
closed), a legacy artifact without a hash is reported as unverified; an agent that is not a probability agent
cannot add, qualify or change the probabilities of a candidate, cannot replace the candidate list, and `final` may
hold only qualified candidates, while filtering and demoting still work; a step thread that outlives its timeout
cannot change the run state and is refused database access; agents see only the state keys they declare; the update
check offers only links to this repository's release page; secret values never reach the log, even inside a
traceback.

Found and fixed during QA:

1. **Automation page crash (React error #31).** A job whose result has `skipped` as a list (a finished analysis lists
   the events it did not analyse) was rendered as a React child. Phase 5 bug, seen only with such a job row in the
   history. Now shown as "N event(s) not analysed".
2. **Backup copies inherited WAL mode** and left `-wal`/`-shm` files beside them. Copies are now switched to
   `journal_mode=DELETE`; prune also removes stray WAL files.
3. **Loading screen stuck on "Starting…" (desktop shell race).** When the backend failed to start quickly, the error
   was sent to the loading screen before its script had loaded, and was lost. The shell now keeps the last status and
   error, and the loading screen asks for them when it loads (`splash_state`). Verified in the real Tauri window.
4. **Restoring an older backup left the running app on the old schema.** Restore now applies the migrations and
   refuses a backup from a newer version.
5. Opening a backup read-only with special characters in its path was fragile; now uses a proper file URI (test
   added).

Not run in phase 6, with the reason:

* **Physical Windows PC** (SmartScreen, WebView2 bootstrapper on a machine without WebView2, Windows toast
  notifications on screen, a real user's upgrade from 0.2.0): there is no Windows machine in this environment. The
  scripted part runs in CI (0e-ci below). The procedure is
  `desktop/scripts/windows-qa.ps1` (INSTALL.md).
* **Code signing** of the installer and of updates: needs a certificate and a signing key from the owner.
* **Automatic updates**: not implemented (manual update with SHA-256 check; see KNOWN_LIMITATIONS 19).

### 0e-ci. Windows installer QA in CI (GitHub Actions, `windows-latest`), 2026-12-21

Workflow `.github/workflows/desktop-windows.yml`, script `desktop/scripts/windows-qa.ps1` with
`desktop/scripts/webview-smoke.cjs`. The final run is
[50800027507](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50800027507) on commit `f6fb4d9`:
**success, 29 of 29 checks passed, 0 not run**. Backend tests on Windows: 296 passed. Installer
`AdmiralBet Analyst_0.3.0_x64-setup.exe`, SHA-256 `cd483bcc9d7b54f686efdfd4f17bcdc53c5dba4df2538fc8f7b4c0a5d5976335`,
artifact `AdmiralBet-Analyst-Windows-installer` (112.6 MB, kept until 2027-03-21); the QA evidence (JSON, logs,
screenshots) is the artifact `AdmiralBet-Analyst-Windows-QA-evidence`.

| Step | Checks (all PASS in the final run) |
|---|---|
| upgrade path | 0.2.0 installer (from run 50648955698, SHA-256 checked) installed, started healthy, closed; marker row written into its database (schema v4) |
| new version | installed over 0.2.0 (exit code 0); registry DisplayVersion 0.3.0; bundled backend present; **no package of the previous version left in the backend folder**; healthy; `/api/health` 0.3.0; API refuses calls without the token; database migrated v4 → v10; marker row kept; phase 5 tables present |
| WebView2 smoke, dashboard | attached to the installed app's WebView2 (Edge 158); Tauri bridge works under the CSP; installed version 0.3.0; `desktop_notify` accepted from the dashboard; `retry_backend` and `splash_state` refused from the dashboard by the ACL; CSP header present; token injected, 64 characters, read-only; API 200 with token, 403 without; **all 19 pages render, 0 CSP violations, 0 page errors** |
| close | app exits on window close (`CloseMainWindow`); the shell stopped the backend cleanly; no backend process left |
| hard kill | second start healthy; after `Stop-Process -Force` of the app the backend exits by itself |
| failed start | reported, not a hang; WebView2 smoke of the loading screen: the error is shown, `splash.js` and `splash.css` run under the CSP, Retry and Open data folder offered, the CSP blocks network access; no backend process left |
| uninstall | program files and registry entry removed (uninstaller finished, no file left); user database kept; no process left |
| reinstall | starts healthy; uses the kept database (marker present); final close clean |

Earlier runs of the same QA failed, and each failure was traced and fixed. Five of these issues were in the product,
and two of those (issues 3 and 6 below) had shipped in 0.2.0:

1. Run 50782521562: the non-ASCII backup path test used `?`, which Windows does not allow in file names (test
   fixed; 1 of 296 tests).
2. Run 50784307753: the QA marker went into `audit_log`, which the 0.2.0 database does not have (QA script fixed).
   The same run showed the WebView2 smoke test could not attach and the reinstall did not start.
3. Run 50787555391 (with diagnostics): **installing 0.3.0 over 0.2.0 left the old version's Python package files in
   the backend folder** (`apscheduler-3.11.3.dist-info` next to 3.11.4), and the uninstaller left them behind (11
   files). Fixed with NSIS hooks that remove the bundled backend folder (only if it holds `aba-backend.exe`) before
   installing and before uninstalling. The reinstall failure came from the QA script leaving empty environment
   variables; the shell now also treats an empty `ABA_DEV_BACKEND`/`ABA_PYTHON` as unset.
4. Runs 50787555391 and 50791984157: WebView2 did not open the remote debugging port, neither with
   `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS` nor with the per-app policy value: Tauri (wry) passes its own browser
   arguments, and the browser process showed no `--remote-debugging-port`. The shell now has an explicit QA switch,
   `ABA_WEBVIEW_REMOTE_DEBUGGING_PORT` (port number only, logged; KNOWN_LIMITATIONS 24b).
5. Run 50796268854: **the dashboard's desktop commands were refused by Tauri's ACL** ("Command desktop_info not allowed
   by ACL"). Tauri refuses app commands from a remote origin (the dashboard is served from 127.0.0.1) unless a
   capability allows them, and the frontend ignores the error. As a result, desktop pop-up notifications and the
   "Open folder" buttons did nothing in the desktop app, in 0.2.0 too. Fixed with an app manifest (`build.rs`) and
   two capabilities: the dashboard may call only `desktop_info`, `desktop_notify` and `open_data_dir`, and the local
   loading screen only its own commands. On Linux (Xvfb) the loading screen still shows the error and Retry works
   under the new ACL.
6. The same run: the smoke test's own deliberate no-token request was logged by the page as an error. It is now made
   from outside the page.

Not verified by this script: the Windows toast, SmartScreen, the WebView2 bootstrapper on a machine without WebView2, and
a physical PC. The first three are covered by the later user walk-through, section 0g, as far as that machine allows.

## 0d. Audit phase 5 (automation), 2026-12-21

| Check | Result |
|---|---|
| `python -m pytest -q` | **272 passed** in 91 s (230 after phase 4 + 41 in `test_phase5_automation.py` + 1 in `test_pipeline.py`) |
| `test_phase5_automation.py` repeated 5 times (it uses threads and short timeouts) | 41 passed every time (6.9–7.2 s) |
| `python -m pyflakes app tests/test_phase5_automation.py tests/test_pipeline.py`, `npx tsc --noEmit`, `npm run build` | clean |
| Migration v8 → v9 on a copy of the phase 4 simulated QA database | version 9; tables `jobs`, `api_usage`, `daily_reports`; indexes `ux_jobs_one_active_per_kind`, `ux_jobs_idempotency`, `ux_alerts_dedup`; the 6 existing tickets kept; `PRAGMA integrity_check` ok |
| Scheduler on a running backend (copy of that database, scratch port; results download and provider checks switched off so no external request was made) | odds monitoring started by itself at its first slot (60 s after start), daily report by the catch-up job (start after the report hour): both `done`, trigger `scheduled`; 1 notification ("Daily report …", info); "Run now" started a separate manual job (no slot key). One run per slot is shown by `test_a_time_slot_runs_once`, not by this QA |
| Real process restart (backend stopped, two job rows left `running` — marked SIMULATED in their log — then started again) | startup log: "jobs after restart: 2 interrupted, resumed ['crash-settle'], 0 retries re-armed"; the settlement job ran again as attempt 2 (trigger `resume`) and ended `skipped` ("nothing to settle"); the analysis job stayed `interrupted` (analysis is never resumed) |
| Analysis run through the API on that copy (no dataset or model there) | 0 events evaluated, NO BET; `superseded_proposals: 0`: the 6 older proposals stay proposed because nothing re-evaluated their matches (correct: only a run that re-evaluated every leg replaces a proposal) |
| Browser QA (Playwright, Chromium) | Automation page: state banner, 4 tiles, schedule with next run / last check / last job, Run now, settings form, notifications, job history with log modal, daily reports list; Pause shows "No scheduled job starts", Resume restores; daily report modal shows TRACKED, PAPER, REAL separately, "checksum OK" and "never added together"; bell drop-down lists the notification; Settings links to the Automation page; Tickets, Odds and Dashboard still render; no page or console errors |

What the phase 5 tests prove (all with simulated data or simulated job functions, marked as such): one active job
per kind enforced by the database index itself; one job per idempotency key, while a key whose job failed can be
tried again; retry only for retryable errors, with doubling backoff (10 s → next attempt about 10 s later) and the
attempt limit; a refused source (`SourceBlocked`) and a logic error fail at once; a timeout closes the job and a
result that arrives later is discarded; cancel stops a running job at its next log line, cancels a waiting retry,
and the kill switch prevents a pending retry; restart: running → interrupted, settlement resumed, analysis not,
a waiting retry re-armed; two concurrent settlements of the same match settle it exactly once, and a resumed
settlement after a crash finds nothing left to settle and downloads nothing; the scheduler's gate order (kill switch,
pause, daily call cap, work to do); one run per time slot; the call ledger is per Belgrade day; notifications are
de-duplicated, each desktop pop-up is returned once and only from the configured level; the closing-capture
reminder and a value change are reported once; the daily report is stored once per day, cannot be changed or
deleted, keeps TRACKED / PAPER / REAL apart and exports to Markdown; a newer analysis supersedes only proposals
whose every leg it re-evaluated (not the user's accepted ones, not legs starting within 10 minutes) and settlement
and the ticket statistics ignore superseded tickets; a decision is accepted only on an open ticket; the API
endpoints. `test_pipeline.py::test_rerun_supersedes_the_earlier_proposals_and_keeps_one_live_set` runs the real
orchestrator twice on a simulated offer: the first run's proposal is superseded, no prediction is duplicated and
paper bets stay one per event.

Found and fixed during QA: (1) a finished analysis was recorded as `skipped` because its summary lists skipped events
under the key `skipped` (only a reason text now means skipped; regression test added); (2) a failed job kept its
idempotency key, so a failed daily report could not be made again that day (the key is now released, the failed
record kept); (3) the report counted its own running job.

QA incident (no effect on data): the first QA backend was started with `ABA_DATA_DIR` but without `ABA_DB_PATH`, so
it opened the repository's local development database (`data/analyst.sqlite3`, gitignored, empty: 0 rows in every
table) instead of the copy. It was stopped before its first scheduled job; it had only applied migrations 7–9
(additive). Verified read-only afterwards: no job, notification, report, ticket or audit row.

Not run in phase 5: a results download or provider check by the scheduler (switched off in QA to make no external
request; both paths are covered by tests with simulated sources); desktop pop-ups in the real Tauri window and any
Windows test (phase 6); a long-running schedule (hours or days).

## 0c. Audit phase 4 (value and ticket engine), 2026-12-20

| Check | Result |
|---|---|
| `python -m pytest -q` | **230 passed** in 66 s (213 after phase 3 + 17 in `test_phase4_value_tickets.py`) |
| `python -m pyflakes app tests/test_phase4_value_tickets.py`, `npx tsc --noEmit`, `npm run build` | clean |
| Migration v7 → v8 on a copy of the phase 3 QA database | versions 1–8; `conservative_prob` and `ev_conservative` in `predictions` and `prediction_history`; 22 triggers; the 11 existing predictions and 11 history rows kept |
| Real-data replay (research script, not part of the app): Dixon-Coles walk-forward, 8 leagues, 12,881 matches, 2022-07-30 – 2026-12-14, Bet365 pre-match 1X2 | model weight 0 [0, 0]. Naive model EV ≥ 3%: 10,543 bets, yield −11.15% [−14.54%, −8.07%]; point weight 0.35 without evidence: 2,812 bets, −13.95% [−19.81%, −8.04%]; phase 4 conservative rule: **0 bets** (with or without the validation gate); selections with positive conservative EV: 0. De-vig spread across power / Shin / multiplicative: median 0.58 pp, p95 2.21 pp, max 6.51 pp; implied 0.8–1.0: median 3.18 pp (n = 821) |
| Browser QA (Playwright, Chromium) on a copy of the QA database with the real historical datasets and a 4-event **sample** offer (not real AdmiralBet prices) | RUN FULL AI ANALYSIS: 16/16 agents, NO BET; all 18 routes render, no HTTP or console errors. 11 selections evaluated, all graded NOT VALIDATED; failed gates: model validation 11, probability uncertainty 4, market comparison 2, EV threshold 8; `ev_conservative` stored for all 11. Value Bets shows Conservative, Cons. EV (range), Evidence and the "7 gates" row; Explain shows the Uncertainty point, the grade and the gates; Tickets shows "NO QUALIFIED BETS TODAY." with 0 tickets per profile; Settings shows the three exposure fields and the legs-per-league limit |
| Tickets page rendering with **simulated** tickets (separate throw-away database, events named "SIM …", model version `SIMULATED`, used only to see the layout) | 4 qualified simulated singles → 6 tickets; the 2-leg ticket with legs on different days shows stake "none" and the reason (independence only assumed); singles show the stake basis and exposure; the rejection report lists 6× event already used, 3–4× dependence, 2× probability below the profile minimum, 2× not better than a smaller ticket (18.7 bp vs 22.2 bp); no page errors |

The phase 4 tests use simulated candidates and settings with known answers (for example a selection with a 90%
model probability and no validated weight must be graded NOT VALIDATED; a third leg that lowers the conservative
growth must be rejected; summed stakes must stop at each cap). The real-data numbers come from the replay run listed,
not from tests. Simulated data was never used as evidence that a provider or a strategy works.

Not run in phase 4: any real ticket or real-price evaluation (no historical AdmiralBet prices, no validated market);
the Windows installer was not rebuilt (backend and frontend changed; the installer is rebuilt and tested in
phase 6).

## 0b. Audit phase 3 (quant research), 2026-12-20

| Check | Result |
|---|---|
| `python -m pytest -q` | **213 passed** (189 after phase 2 + 24 in `test_phase3_research.py`) |
| `python -m pyflakes app`, `npm run build` | clean |
| Migration v6 → v7 on a copy of the phase 2 QA database | versions 1–7; 22 triggers; the 11 existing predictions kept; `research_studies`, `tickets.payout_odds`, `user_bets.payout_odds` present. Also v0 → v7 on a copy of the oldest local database |
| De-vig study on real data (`python -m app.research.devig_study`) | 42,066 matches, 22 leagues, 2021-07-23 – 2026-12-16; power best on Bet365 pre-match 1X2 (0.99795); Shin +0.00014 [+0.00002, +0.00026], multiplicative +0.00084 [+0.00048, +0.00117]; decision: power stays. Gate effect (Dixon-Coles walk-forward, 12,881 matches): model weight 0 [0, 0] with every method. 34 s |
| Correlation study on real data (`python -m app.research.correlation_study`) | 42,037 matches with closing prices; every pair within ±0.0044, every 95% CI contains 0 (same league and cross league). 4 s |
| `python -m app.cli research` into a copy of the QA database | both studies stored (ids 1, 2); decision text as above |
| Browser QA (Playwright, Chromium) on that database | all 18 routes render; Model Intelligence shows the *Research studies* section (de-vig table with the primary book first, correlation table); Performance shows the multiple-testing note; a real bet of 10 at 3.60 settled with **Won (void leg)…** at 1.80 shows "paid at 1.80" and profit 8.00 in the API; RUN FULL AI ANALYSIS: 16/16 agents, NO BET; no HTTP errors, no console errors |

The phase 3 tests use simulated data with a known generating process: books with a known margin rule (the study
must find the method that generated them), outcomes with a planted same-league shock (the correlation study must
find it, and find nothing when there is none), noise in 40 segments (error patterns must report nothing; the old
|z| ≥ 2 rule would have reported 2). The real-data numbers above come from the runs listed, not from tests.

Not run in phase 3: the football walk-forward backtest (no change to models; it produced 0 bets in phase 1, so the new
interval method has nothing to show on real bets); any real ticket (no qualified selection exists).

## 0a. Audit phase 2 (data infrastructure), 2026-12-20

| Check | Result |
|---|---|
| `python -m pytest -q` | **189 passed** (170 after phase 1 + 19 in `test_phase2_data.py`) |
| `python -m pyflakes app`, `npm run build` | clean |
| Migration v4 → v6 on a copy of an earlier QA database | schema 6; 20 triggers; the 5 existing predictions were copied into `prediction_history` as their first known state |
| Browser QA (Playwright, Chromium) on that database | all 18 routes render; Import → **Preview** stores nothing and lists a 1X2 market whose prices imply a sure profit (sum 0.857) as an error; **Import valid rows** stores the 6 valid prices and rejects the 3 bad ones (import #1 in the history table with its SHA-256); importing the same text again warns "identical text was already imported"; *Closing capture* tab renders; the match page shows the *Sources* table; RUN FULL AI ANALYSIS: 16/16 agents, NO BET; no HTTP errors, no console errors |

The phase 2 tests use made-up teams and prices. They show that the checks are enforced. They do not show that any
real AdmiralBet price was imported correctly: no real AdmiralBet odds were imported in this environment.

## 0. Audit phase 1 (critical correctness), 2026-12-20

| Check | Result |
|---|---|
| `python -m pytest -q` (Linux, Python 3.13) | **170 passed** (130 earlier tests, some updated to the stricter rules, + 40 in `test_phase1_correctness.py`) |
| `python -m pyflakes app` | clean |
| `npm run build` | clean |
| Migration v4 → v5 on a copy of an earlier QA database | schema 5; 10 triggers present; old `filter.require_backtest` row removed |
| Browser QA (Playwright, Chromium, 1440×900) on that database | all 18 routes render, none left loading; RUN FULL AI ANALYSIS: 16/16 agents, **NO BET**; dashboard shows TRACKED and PAPER tiles, "NOT MARKET-VALIDATED" banner and "NOT VALIDATED" paper status; "Real tracked predictions" and "Historical win rate" are gone; no require-backtest toggle in Settings |
| Settings API from the browser | Kelly 0.9 → 400, min EV 0 → 400, `filter.require_backtest` → 400 "unknown setting"; the only HTTP errors in the QA run are these three deliberate ones |
| Football walk-forward backtest re-run on real data (football-data.co.uk, 8 leagues, 9,918 evaluated matches) | honest nested 1X2 log loss **0.9907** (earlier reported 0.9887 was selected on the same seasons), Bet365 0.9723; no market significant; **0 bets** (details in MODELS_AND_VALIDATION.md) |

What the phase 1 tests prove, and what they do not:
* They use **simulated** inputs with a known truth (for example a market with a deliberate, clear edge, or a short
  sample). A passing test shows that the rule is enforced. It is not evidence that a real strategy has an edge.
* The tennis changes (nested calibration, significance gate) are covered by tests only. The tennis backtest with
  odds was not re-run because no tennis-data.co.uk files are available locally.
* Paper validation, CLV with a verified closing price and the per-day risk limit were exercised only with test
  data: the local database has no real AdmiralBet odds.

## 1. Automated tests (backend)

`python -m pytest -q` → **130 passed** (≈ 42 s, Linux, Python 3.13) at version 0.2.0; **170 passed** (≈ 51 s) after
audit phase 1 (see section 0), **189 passed** after phase 2 (section 0a) and **213 passed** after phase 3 (section 0b). The same suite also runs on Windows CI before
the build.

| File | Tests | Covers |
|---|---|---|
| test_agents.py | 16 | contracts (an LLM agent can never set probabilities), timeouts, missing inputs, API-call budget, run budget, user Stop, kill switch during a run, interrupted runs, provider connectors with simulated HTTP, contradiction checks |
| test_llm_explainer.py | 9 | AI summary: off by default, needs a key, invented or rounded numbers withheld, certainty language withheld (EN/SR), decimal comma, daily cap, cache, refusal / truncation / network errors (fake client, no network) |
| test_api.py | 11 | overview "Insufficient Data", settings validation, kill switch, import, NO BET, user-bet bookkeeping, paper endpoints, full agent run through the API, UI endpoints (search, exports, PDF, live board), Benjamini-Hochberg |
| test_core.py | 8 | Host allow-list (DNS rebinding), cross-site writes, token mode end to end, migrations (idempotent, old database), backup/restore, secrets policy |
| test_data_collection.py | 23 | football-data parsing, name matching (ambiguous names rejected), Serbian market labels, manual import, web source never invents odds, robots.txt respected |
| test_probability_engine.py, test_dixon_coles_extensions.py | 18 | Dixon-Coles, Elo, calibration |
| test_value_tickets_risk.py | 20 | de-vig, EV, filter, tickets, correlation, risk limits, no stake increase after a loss |
| test_pipeline.py, test_backtesting.py, test_statistical_fixes.py, test_paper.py | 25 | pipeline, walk-forward, leakage fixes, paper ledger integrity |
| test_phase2_data.py (audit phase 2) | 19 | import preview writes nothing; provenance (`import_id`, `seen_at`, `collected_at`); sure-profit market rejected while other markets are kept; high margin warns; impossible double chance and over/under prices; conflicting vs duplicate rows; started events and bad `seen_at` times; unreadable input; same match under a different spelling is not duplicated; similar names and swapped teams only warn; identical re-import; back-filled observations; immutability of import log and prices; prediction history keeps the original (H8); migration v6 back-fill; closing-capture statuses; source conflicts; API preview/commit/log |
| test_phase3_research.py (audit phase 3) | 24 | vectorised de-vig equals production incl. fallbacks; additive failures reported, not clipped; de-vig study recovers the generating method and applies the pre-registered rule; correlation study finds a planted shock and nothing in independent data; copula reproduces the pair correlation, exact vs Monte Carlo; shared team, same league/day without evidence, positive correlation never raises the probability; BH on noise and on a real deviation; push-leg payout (system ticket, user bet, correction audit); weekly block CI wider for clustered bets; profit factor, average edge, p-value; append-only studies with hash check; API |
| test_phase1_correctness.py (audit phase 1) | 40 | incomplete markets and DC derived from 1X2 (C1), gate cannot be switched off (C2), setting bounds + audit (C3), nested selection and production policy in the backtest (H1/H2), registry significance and reasoned promotion (H3), closing-line freshness and CLV (H4/H5), one paper bet per event (H6), NOT VALIDATED criteria (H7), settle-once, corrections and local-day limit (H9), lower-bound EV gate (H10), settlement hash chain (M8), pre-kickoff guard (M9), migration v5, legacy models default to NOT MARKET-VALIDATED |

Tests use simulated data with a known truth, and those numbers are never shown as real results.

## 2. Frontend

* `npm run build` (`tsc -b && vite build`): clean, with no type errors.
* Browser QA with Playwright (Chromium, 1440×900) against a scratch backend. Data was the app's own import
  template, dated tomorrow: Arsenal–Chelsea and Alcaraz–Sinner. Results:
  * all **18 routes** render their heading, and none is left loading;
  * **no** console errors, no page errors, no API response ≥ 400;
  * Ctrl+K finds events and predictions, and Enter opens the match;
  * the *Why?* modal works, and so do Save, tabs, self-test and logs;
  * the run drawer completes with **NO BET**;
  * **Stop run** on a real run: cancelled in 5.0 s, the remaining steps were skipped and the run status is
    `cancelled`;
  * with the kill switch on, a new run is refused (409);
  * CSV export returns `text/csv` and PDF returns `application/pdf`.
* AI summary in the browser:
  * with the feature off, it shows how to turn it on;
  * with it on and a **dummy** key, the real SDK request reached the Anthropic API and was rejected (401). The UI
    showed "The Anthropic API rejected the key". One `llm_calls` row was logged as `authentication`.

## 3. Dependency audit

| Tool | Result |
|---|---|
| `npm audit` (frontend, desktop) | 0 vulnerabilities |
| `pip-audit -r backend/requirements.txt` | no known vulnerabilities |
| `cargo audit` (desktop/src-tauri, 437 crates) | 0 vulnerabilities; 3 "unmaintained" warnings (zbus_names, zvariant, zvariant_derive: Linux D-Bus dependencies of Tauri, no fixed version available) |
| Secret scan (source + built JS bundle) | no keys in code or bundle |

## 4. Windows installer (GitHub Actions, `windows-latest`)

Workflow `.github/workflows/desktop-windows.yml`. The latest run is
[50648955698](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50648955698) on commit `cd4609d`:
**success**. The previous run,
[50647056337](https://github.com/yeateri134-spec/admiralbet-analyst/actions/runs/50647056337) on `d669654`, the
same checks without the AI summary, was also a success. Values below are from the latest run.

| Step | Result |
|---|---|
| backend tests on Windows | passed |
| frontend build | passed |
| PyInstaller freeze + smoke test of the frozen backend | health OK, self-test OK (database, ai_client `anthropic SDK 2.23.0; numeric guard ok`, Dixon-Coles, scikit-learn, XGBoost), UI served |
| NSIS installer build | `AdmiralBet Analyst_0.2.0_x64-setup.exe` |
| silent install (`/S`) | installed to `C:\Users\runneradmin\AppData\Local\AdmiralBet Analyst\admiralbet-analyst.exe`, bundled `aba-backend.exe` present |
| launch installed app | desktop.log: `backend healthy after 2.42 s` |
| API without the per-launch token | refused, as expected |
| force-kill the app, wait 8 s | **no `aba-backend` process left running** |
| SHA-256 + artifact | `27d5844a619320350ad125afed4105e235ea00930ca2672a33155fb342a29865` · artifact `AdmiralBet-Analyst-Windows-installer` (≈ 112 MB zip, kept until 2027-03-20) |

## 5. Linux desktop build (`.deb`), real Tauri window under Xvfb

Steps: built locally with `pyinstaller aba-backend.spec`, then `npx tauri build --bundles deb`, giving
`AdmiralBet Analyst_0.2.0_amd64.deb` (174 MB). The package was extracted and run under Xvfb (1600×1000) with a copy
of the test data. The window was driven with xdotool.

| Check | Result |
|---|---|
| frozen backend self-test | ok: database schema v4, **ai_client (Anthropic SDK bundled, no request sent)**, Dixon-Coles, scikit-learn, XGBoost |
| launch | `backend started … port=42969`, `backend healthy after 1.82 s` |
| Dashboard in the real window | renders (new 18-page navigation, risk chip, NO QUALIFIED BETS TODAY) |
| **RUN FULL AI ANALYSIS** clicked in the window | run #5: 16/16 agents, status `done`, result **NO BET** |
| AI Agents, Performance Center, AI Ticket Builder, Settings opened via the sidebar | render correctly |
| window closed the way a window manager does it (`WM_DELETE_WINDOW`) | app and backend both gone within 1 s; desktop.log `backend stopped` |
| app hard-killed (`kill -9`) | backend exited by itself 5 s later (it watches stdin) |


## 6. Not tested

* A session on a physical Windows 10/11 PC. The same steps pass on a clean virtual machine (section 0g). Two things to look at there: the
  notification on the screen, and SmartScreen with that PC's own settings.
* The Odds API and API-Football with real keys. The connectors are tested only with simulated HTTP responses.
* A successful AI summary with a real Anthropic key. Only the error path was exercised against the live API.
* Long-running behaviour: automation over days, a database with months of data.
* Statistical performance on real AdmiralBet prices. No such history exists. See KNOWN_LIMITATIONS.md.
