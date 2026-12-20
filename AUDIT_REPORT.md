# AUDIT REPORT — AdmiralBet Analyst

Audit date: 2026-12-20 · audited branch: `claude/analysis-improvements-1797775683` (commit `f0d324c`)
Backup: git tag `backup/pre-elite-20261220` · new development branch: `claude/elite-desktop-1797775683`

Everything below was **verified by running it**, not taken from the documentation.

## 1. Verification results

| Check | Result |
|---|---|
| Backend test suite (`python -m pytest -q`) | ✅ 94 passed (36 s) |
| Frontend build (`tsc -b && vite build`) | ✅ builds |
| `pip-audit -r requirements.txt` | ✅ no known vulnerabilities |
| `npm audit` | ❌ 4 vulnerabilities: react-router 6.x (high: open redirect, ReDoS), esbuild/vite 5 (moderate, dev server) |
| Real football backtest (8 leagues, 9,918 OOS matches) | ✅ reproducible: 1X2 0.9887 vs Bet365 0.9723, O/U 2.5 0.6774 vs 0.6688 |
| Real tennis backtest (Sackmann, 57,564 OOS matches) | ✅ log loss 0.617, ECE 0.016; no odds in source |
| Documentation claims (“90+ tests”, SoT blend, paper ledger, 29-league study) | ✅ match the code |

## 2. Existing functionality (works, tested)

* **Data:** football-data.co.uk (main + lower + extra leagues), tennis-data.co.uk (blocked by Cloudflare from cloud IPs,
  not bypassed), Sackmann tennis archive (fallback, no odds), AdmiralBet **manual** CSV/JSON import with Serbian market labels,
  polite HTTP client (robots.txt, rate limit, no CAPTCHA/auth bypass).
* **Models:** Dixon-Coles (time decay, ridge prior, analytic gradient) + Elo + form + LR/XGB stacker, SoT blend for goal
  markets, isotonic/Platt calibration; tennis surface Elo (tuned K, best-of-5, min-matches guard); basketball Elo (experimental).
* **Value detection:** de-vig (power/Shin/multiplicative), EV, model-vs-market shrinkage with bootstrap CI, strict filter,
  “NO QUALIFIED BETS TODAY.”
* **Tickets:** 3 profiles, pessimistic EV, robust Kelly, per-event exposure cap, Gaussian-copula Monte Carlo for correlated legs.
* **Risk:** budget, % per ticket, daily loss limit, kill switch, no Martingale, no stake increase after loss.
* **Backtesting:** nested walk-forward, CLV, yield CI, drawdown, calibration.
* **Learning:** prediction history, settlement, error patterns (z-tests), model registry gate (no auto-change from few results).
* **Paper trading:** hash-chained immutable ledger (SQLite triggers), flat + Kelly, CLV.
* **API:** FastAPI, 36 endpoints; **UI:** React dashboard, 10 pages, all buttons wired to endpoints.
* **Research lab:** paired OOS comparisons, log-pool test, Holm-corrected league study.

## 3. Broken or unsafe

| # | Problem | Severity | Status |
|---|---|---|---|
| B1 | **API has no authentication.** Any web page open in the user's browser can send “simple” POST requests to `127.0.0.1:8000` (`/api/system/stop`, `/api/analysis/run`, `/api/training/*`, `/api/settle`) — classic localhost CSRF. No Host-header check → DNS-rebinding can also read responses. | High | fix in Phase 3 (per-launch token + Host allow-list) |
| B2 | Vulnerable frontend dependencies (react-router 6, vite 5/esbuild). | High/Moderate | fix: upgrade |
| B3 | No schema migrations: `CREATE TABLE IF NOT EXISTS` only — any column change silently fails on existing databases. | Medium | fix: versioned migrations |
| B4 | Paths are relative to the source tree (`ROOT_DIR/data`, `frontend/dist`). A packaged/installed app has no writable source tree. | Medium (blocks desktop) | fix: app-data dir |
| B5 | In-memory job list: jobs are lost on restart; no persistent run log; no cancellation; no timeouts. | Medium | fix with orchestration layer |
| B6 | Secrets only via environment variables; no secure store for API keys in a desktop context. | Medium | fix: OS keyring |
| B7 | No structured log files, no database backup/restore. | Medium | fix |

## 4. Missing functionality (vs. ELITE specification)

* Desktop application (Tauri), installer, auto-start/stop of backend, updates, notifications.
* Multi-agent architecture (none exists; the daily pipeline is a single function).
* Licensed data providers: no API-Football / Sportmonks / The Odds API / OddsPapi connectors; no injuries, lineups, xG, news.
* Data provenance per data point (source, collected_at, validation status, freshness) — only partially present
  (odds snapshots have `source` and `captured_at`).
* Provider health monitoring, data quality scoring per source.
* Markets: Draw No Bet, team goals, first half, corners, cards, player props, tennis sets/games, basketball props — none modelled.
  (football-data.co.uk has corners/cards columns for main leagues → possible to model later; no player data at all.)
* Basketball and other sports have **no historical data source** configured.
* LightGBM/CatBoost/Bayesian/NN not evaluated; no drift detection; no feature-importance view.
* Performance Center does not yet strictly separate backtest / paper / user-entered real bets in one place.
* Export CSV/PDF, global search, saved reports, notifications.
* LLM-based research/explanations (none; all text today is deterministic templates — which is *good* for traceability).

## 5. Data limitations (hard facts)

* **AdmiralBet:** no public API; site sportsbook is an embedded third-party iframe (not read). Only OddsPapi lists
  `admiralbet.rs` — unverified licence/price. Today: manual import only.
* **No historical AdmiralBet odds** → all backtests use Bet365/Pinnacle as proxy (optimistic, AdmiralBet margin is higher).
* Free xG is gone (FBref lost Opta data in Jan 2026); injuries/lineups need a paid API.
* Tennis odds source blocked from cloud; Sackmann archive ends June 2026, CC BY-NC-SA (non-commercial).

## 6. Model limitations (measured)

* Football: worse than the market on every validated market; log-pool test shows the model adds no information to the
  price. 29 lower/foreign leagues: no league with a proven edge after Holm correction.
* Tennis: good accuracy vs ranking baseline, but no market comparison possible.
* Basketball: unvalidated.
* **There is currently no statistically demonstrated edge anywhere.** The correct product behaviour is NO BET.

## 7. Technical debt

* `api/main.py` is a single 478-line module; daily pipeline mixes orchestration and domain logic.
* Global singletons (`get_db`, dataset cache) complicate testing and multi-process packaging.
* Frontend uses hand-written fetch helpers without typed contracts.

## 8. Recommended architecture (adopted)

```
desktop/            Tauri 2 shell (Rust): spawns + supervises the backend sidecar, passes a per-launch
                    random token, kills it on exit; Windows NSIS installer; built on Windows CI
backend/app/
  core/             paths (app-data dir), logging, security (token + host allow-list), secrets (OS keyring), migrations, backup
  agents/           typed agent contracts + specialised agents (deterministic; LLM optional, never produces probabilities)
  orchestration/    run graph, timeouts, cost/API-call budgets, persistent run + per-agent log, progress API
  providers/        provider registry, health checks, provenance; only connectors whose docs were verified
  (existing)        probability_engine, value_detection, ticket_builder, risk_management, backtesting, learning, research
frontend/           React + TS: new navigation, AI Agents / Data Providers / Model Intelligence / Research Lab pages
```

Principles kept: read-only, no bookmaker passwords, no protection bypass, probabilities only from validated statistical
models, retraining only through walk-forward + registry gate, NO BET when nothing qualifies.

## 9. Status of the findings after this development phase (branch `claude/elite-desktop-1797775683`)

| # | Finding | Status | How it was verified |
|---|---|---|---|
| B1 | Unauthenticated localhost API | ✅ fixed: Host allow-list, cross-site writes refused, per-launch token required in the desktop app (`core/security.py`) | unit tests; Windows CI: request without token refused by the installed app |
| B2 | Vulnerable frontend dependencies | ✅ fixed (react-router 7, vite 8) | `npm audit`: 0 |
| B3 | No schema migrations | ✅ versioned migrations v2–v4 (`core/migrations.py`) | tests; existing databases upgraded |
| B4 | Source-tree paths | ✅ app-data directory, `--data-dir` | installed app on Windows CI writes to `%APPDATA%\com.admiralbetanalyst.desktop` |
| B5 | Lost jobs, no cancellation/timeouts | 🟡 analysis runs are persistent (`agent_runs`, `agent_steps`) with step timeouts, run budget, user Stop, kill switch and `interrupted` marking at start-up. Download/training jobs are still in memory (one per kind) and are lost on restart. | tests `test_agents.py` |
| B6 | Secrets only in environment | ✅ OS keyring, never returned by the API | tests; key slots on Data Providers |
| B7 | No log files / backup | ✅ JSON-lines logs, daily automatic backup, manual backup/restore | tests; Settings → System |

| Missing item (section 4) | Status |
|---|---|
| Desktop app, installer, backend start/stop, notifications, loading screen | ✅ Tauri 2, NSIS (unsigned), verified by installing it on Windows CI |
| Multi-agent architecture | ✅ deterministic agents with contracts, timeouts and budgets. No autonomous LLM agent. |
| Licensed providers | 🟡 The Odds API (reference consensus) and API-Football (injuries) implemented and tested with simulated HTTP only. OddsPapi and Sportmonks not implemented. |
| Provenance, provider health | ✅ `data_points`, `provider_health` |
| Additional markets (DNB, corners, cards, props, sets/games) | ⛔ not modelled |
| Basketball / other sports data | ⛔ no data source; other sports shown as INSUFFICIENT MODEL DATA |
| LightGBM/CatBoost/Bayesian/NN, drift detection | ⛔ not done |
| Performance Center separation (real / paper / backtest) | ✅ |
| CSV/PDF export, search, saved items, notifications | ✅ |
| LLM research/explanations | 🟡 optional text-only summary of a computed explanation, off by default, numeric guard. Not verified with a real key. |

Unchanged facts: no statistically demonstrated edge anywhere; the correct default output is NO BET. Details in
`documentation/KNOWN_LIMITATIONS.md` and `documentation/TESTING_REPORT.md`.
