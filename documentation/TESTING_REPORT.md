# Testing report — AdmiralBet Analyst 0.2.0

Date: 2026-12-20 · branch `claude/elite-desktop-1797775683`. Every result below comes from a command that was run.
Anything that was not run is listed under "Not tested".

## 1. Automated tests (backend)

`python -m pytest -q` → **130 passed** (≈ 42 s, Linux, Python 3.13). The same suite also runs on Windows CI before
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

* A manual session on a physical Windows PC:
  * SmartScreen prompt;
  * WebView2 bootstrapper on a machine without WebView2;
  * Windows toast notifications;
  * uninstall.
* The Odds API and API-Football with real keys. The connectors are tested only with simulated HTTP responses.
* A successful AI summary with a real Anthropic key. Only the error path was exercised against the live API.
* Long-running behaviour: automation over days, a database with months of data.
* Statistical performance on real AdmiralBet prices. No such history exists. See KNOWN_LIMITATIONS.md.
