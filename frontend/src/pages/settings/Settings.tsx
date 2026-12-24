import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, desktop, isDesktop, post, put, when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Page, Section, refreshAll, useApi } from "../../components/ui";
import { updater } from "../../components/Update";

export type Field = { key: string; label: string; hint?: string; step?: string; type?: "number" | "bool" | "pct" | "text" | "select"; options?: [string, string][] };

const RISK: Field[] = [
  { key: "risk.max_budget", label: "Maximum budget", hint: "Total money you allow yourself to plan with. Stake suggestions are disabled until set." },
  { key: "risk.max_stake_pct", label: "Max stake per ticket (% of budget)", step: "0.5" },
  { key: "risk.daily_loss_limit", label: "Daily loss limit", hint: "0 = not set. When reached, no more suggestions that day." },
  { key: "risk.kelly_fraction", label: "Kelly fraction for suggestions", step: "0.05", hint: "Fractional Kelly; stakes never increase after a loss." },
  { key: "risk.max_league_exposure_pct", label: "Max exposure per league (% of budget, all open tickets)", step: "0.5", hint: "Summed stake suggestions on tickets with a leg from one league. Must be ≥ the per-ticket cap." },
  { key: "risk.max_daily_exposure_pct", label: "Max exposure per match day (% of budget, all open tickets)", step: "0.5", hint: "Summed stake suggestions on tickets whose first leg is on one day. Must be ≥ the per-league cap." },
  { key: "risk.max_open_exposure_pct", label: "Max exposure over all days (% of budget, all open tickets)", step: "0.5", hint: "Open proposals of earlier runs count too. Must be ≥ the per-day cap." },
  { key: "tickets.max_legs_per_league", label: "Max legs from one league in a ticket" },
  { key: "tickets.max_tickets_per_event", label: "Max tickets one event may appear in" },
];
const FILTER: Field[] = [
  { key: "filter.min_ev", label: "Minimum EV (after shrinkage)", step: "0.005", type: "pct" },
  { key: "filter.min_edge", label: "Minimum edge vs fair market", step: "0.005", type: "pct" },
  { key: "filter.min_data_quality", label: "Minimum data quality (0–100)" },
  { key: "filter.min_confidence", label: "Minimum model confidence (0–100)" },
  { key: "filter.min_odds", label: "Minimum odds", step: "0.05" },
  { key: "filter.max_odds", label: "Maximum odds", step: "0.1" },
  { key: "filter.max_odds_drift_pct", label: "Max adverse odds move (%)", step: "0.5" },
];
const DECISION: Field[] = [
  { key: "decision.max_odds_age_hours", label: "Max age of AdmiralBet prices (hours)", step: "1", hint: "Older prices send a selection to manual review." },
  { key: "decision.max_dataset_age_days", label: "Max age of the historical dataset (days)" },
  { key: "decision.require_value_vs_reference", label: "Require value against other bookmakers' consensus (when available)", type: "bool" },
  { key: "decision.max_reference_disagreement", label: "Max model vs consensus gap (probability)", step: "0.01" },
  { key: "decision.injury_review_min_missing", label: "Missing players that trigger manual review" },
  { key: "agents.max_api_calls_per_run", label: "External API calls per analysis run (hard cap)" },
  { key: "agents.max_run_seconds", label: "Max duration of an analysis run (seconds)" },
];
const AI: Field[] = [
  { key: "llm.enabled", label: "AI summaries in the Explain window", type: "bool", hint: "Off by default. Needs an Anthropic API key (Data Providers). Text only: never used for probabilities, EV, stakes or recommendations." },
  { key: "llm.max_calls_per_day", label: "Max AI requests per day (hard cap)", hint: "Each click on “Summarise” is one request; a summary already made is reused for free." },
  { key: "llm.language", label: "Summary language", type: "select", options: [["en", "English"], ["sr", "Srpski (latinica)"]] },
];
const AUTO: Field[] = [
  { key: "paper.consensus_strategy", label: "Second paper strategy: AdmiralBet price above the market consensus", type: "bool", hint: "Paper only, measured separately. Never creates a recommendation or a ticket." },
  { key: "providers.oddspapi.monthly_requests", label: "OddsPapi: requests per month", hint: "Your plan's limit from the vendor is used when it is lower." },
  { key: "providers.oddspapi.reserve_requests", label: "OddsPapi: requests kept for closing prices" },
  { key: "sources.football_seasons_back", label: "Football seasons of history" },
  { key: "sources.tennis_years_back", label: "Tennis years of history" },
  { key: "update.auto_check", label: "Look for a new version of the app", type: "bool", hint: "At start and every 6 hours. Only the public release list is read; installing needs your click." },
  { key: "update.repo", label: "Release page for browser use: GitHub repository (owner/name)", type: "text" },
];

export function Form({ fields, values, onChange }: { fields: Field[]; values: any; onChange: (k: string, v: any) => void }) {
  return (
    <div className="form-grid">{fields.map((f) => (
      <label key={f.key} className="field">{f.label}
        {f.type === "select" ? (
          <select value={values[f.key]} onChange={(e) => onChange(f.key, e.target.value)}>
            {(f.options || []).map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
        ) : f.type === "text" ? (
          <input type="text" value={values[f.key] ?? ""} onChange={(e) => onChange(f.key, e.target.value)} />
        ) : f.type === "bool" ? (
          <select value={values[f.key] ? "1" : "0"} onChange={(e) => onChange(f.key, e.target.value === "1")}>
            <option value="1">Yes</option><option value="0">No</option></select>
        ) : (
          <input type="number" step={f.step || "1"} min="0" value={values[f.key]} onChange={(e) => onChange(f.key, e.target.value)} />
        )}
        {f.type === "pct" && <span className="tiny">= {(Number(values[f.key]) * 100).toFixed(1)}%</span>}
        {f.hint && <span className="tiny" style={{ color: "var(--text-muted)" }}>{f.hint}</span>}
      </label>))}
    </div>
  );
}

function SystemPanel() {
  const { data: info } = useApi("/system/info");
  const { data: backups, reload: reloadBackups } = useApi<any[]>("/system/backups");
  const [self, setSelf] = useState<any>(null);
  const [upd, setUpd] = useState<any>(null);
  const [logs, setLogs] = useState<any[] | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const run = async (name: string, fn: () => Promise<void>) => {
    setBusy(name); setMsg(null);
    try { await fn(); } catch (e: any) { setMsg(e.message); } finally { setBusy(null); }
  };
  return (
    <Section title="System">
      {info && <div className="kv" style={{ marginBottom: 12 }}>
        <span className="k">Version</span><span>{info.version} (database schema v{info.schema_version})</span>
        <span className="k">Data folder</span><span className="mono">{info.data_dir}</span>
        <span className="k">Database size</span><span>{(info.db_bytes / 1048576).toFixed(1)} MB</span>
        <span className="k">Mode</span><span>{info.desktop_mode ? "Desktop (local API protected by a per-launch token)" : "Browser / development"} · read-only</span>
        <span className="k">Credential store</span><span>{info.secure_store ? "available" : "not available"}</span>
      </div>}
      <div className="row">
        <button className="btn small" disabled={busy === "self"} onClick={() => run("self", async () => setSelf(await api("/system/selftest")))}>{busy === "self" ? "Testing…" : "Run self-test"}</button>
        <button className="btn small" disabled={busy === "upd"} onClick={() => run("upd", async () => setUpd(await updater("update_check") || await api("/system/update-check")))}>{busy === "upd" ? "Checking…" : "Check for updates"}</button>
        <button className="btn small" onClick={() => run("logs", async () => setLogs(await api("/system/logs?n=300")))}>Show recent logs</button>
        {isDesktop() && <>
          <button className="btn small" onClick={() => desktop("open_data_dir", {})}>Open data folder</button>
          <button className="btn small" onClick={() => desktop("open_data_dir", { sub: "logs" })}>Open logs folder</button>
          <button className="btn small" onClick={() => desktop("open_data_dir", { sub: "exports" })}>Open exports folder</button>
        </>}
      </div>
      {msg && <div className="banner bad" style={{ marginTop: 10 }}>⚠ {msg}</div>}
      {self && <div style={{ marginTop: 10 }}><Badge kind={self.ok ? "good" : "bad"}>{self.ok ? "self-test passed" : "self-test FAILED"}</Badge>
        <table style={{ marginTop: 6 }}><tbody>{self.checks.map((c: any) => (
          <tr key={c.check}><td>{c.check}</td><td>{c.ok ? <Badge kind="good">ok</Badge> : <Badge kind="bad">failed</Badge>}</td><td className="num tiny">{c.ms} ms</td><td className="tiny muted">{c.detail}</td></tr>))}</tbody></table></div>}
      {upd && <div className="banner info" style={{ marginTop: 10 }}><div>
        {upd.phase ? <>{upd.phase === "current" ? <>You have the latest version ({upd.current}).</>
          : upd.phase === "unreachable" ? <>The check did not work. {upd.message}</>
            : <>Version {upd.latest} is available: see the top of this page.</>}</>
          : upd.status === "update_available" ? <>Version {upd.latest} is available (you have {upd.current}).{" "}
          {upd.url && <a href={upd.url} target={isDesktop() ? undefined : "_blank"} rel="noreferrer">Release page</a>}
          {upd.how_to && <ol className="tiny" style={{ margin: "6px 0 0 18px" }}>{upd.how_to.map((h: string) => <li key={h}>{h}</li>)}</ol>}</>
          : upd.status === "up_to_date" ? <>You have the latest release ({upd.current}).</>
            : <>Update check: {upd.status}{upd.message ? ` · ${upd.message}` : ""}.</>}
        <div className="tiny muted">{upd.note}</div></div></div>}
      {logs && <pre className="joblog mono" style={{ marginTop: 10 }}>{logs.map((l: any) => `${l.ts || l.time || ""} ${l.level || ""} ${l.logger || ""} ${l.msg || l.message || JSON.stringify(l)}`).join("\n") || "(empty)"}</pre>}
      <h3 style={{ marginTop: 16 }}>Backups</h3>
      <div className="row" style={{ marginBottom: 8 }}>
        <button className="btn small" disabled={busy === "bk"} onClick={() => run("bk", async () => { const b = await post("/system/backups"); setMsg(null); reloadBackups(); setSelf(null); alertOk(`Backup ${b.name} created and verified (SHA-256 ${b.sha256.slice(0, 16)}…).`); })}>{busy === "bk" ? "Creating…" : "Create backup now"}</button>
        <button className="btn small" disabled={busy === "vall" || !backups?.length} onClick={() => run("vall", async () => {
          const r: any[] = await post("/system/backups/verify"); reloadBackups();
          const bad = r.filter((x) => x.status !== "ok" && x.status !== "legacy");
          if (bad.length) setMsg(`${bad.length} backup(s) failed verification: ${bad.map((x) => `${x.name} (${x.status})`).join(", ")}`);
        })}>{busy === "vall" ? "Verifying…" : "Verify all"}</button>
        {isDesktop() && <button className="btn small" onClick={() => desktop("open_data_dir", { sub: "backups" })}>Open backups folder</button>}
        <span className="tiny muted">A backup is also made automatically once a day at start-up.</span>
      </div>
      {!backups ? <Loading /> : !backups.length ? <Empty>No backups yet.</Empty> : (
        <table>
          <thead><tr><th>Backup</th><th>Created</th><th className="num">Size</th><th>Schema</th><th>Check</th><th>SHA-256</th><th title="Head of the paper-trading hash chain when the backup was made">Paper chain head</th><th></th></tr></thead>
          <tbody>{backups.map((b) => (
          <tr key={b.name}><td className="mono tiny">{b.name}</td><td className="tiny">{when(b.created)}</td><td className="num tiny">{(b.bytes / 1048576).toFixed(1)} MB</td>
            <td className="tiny">{b.schema_version != null ? `v${b.schema_version}` : "—"}</td>
            <td title={b.detail}><Badge kind={BACKUP_KIND[b.status] || ""}>{b.status}</Badge></td>
            <td className="mono tiny" title={b.sha256 || "not recorded"}>{b.sha256 ? b.sha256.slice(0, 12) + "…" : "—"}</td>
            <td className="mono tiny" title={b.paper_chain_head || "no paper bets in this backup"}>{b.paper_chain_head ? `${b.paper_chain_head.slice(0, 12)}… (${b.paper_bets})` : "—"}</td>
            <td className="num" style={{ whiteSpace: "nowrap" }}>
              <button className="btn small" disabled={busy === "vf"} onClick={() => run("vf", async () => {
                const r = await post(`/system/backups/${encodeURIComponent(b.name)}/verify`); reloadBackups();
                if (r.status !== "ok") setMsg(`${b.name}: ${r.status} — ${r.detail}`);
              })}>Verify</button>{" "}
              <button className="btn small" disabled={b.status === "damaged" || b.status === "checksum mismatch"} onClick={() => run("rs", async () => {
              if (!window.confirm(`Restore ${b.name}? The file is verified first; the current database is backed up, then replaced.`)) return;
              const r = await post(`/system/backups/${encodeURIComponent(b.name)}/restore`); reloadBackups(); refreshAll();
              alertOk(`Restored ${b.name} (${r.backup_status}). Safety copy of the previous database: ${r.safety_backup}.` +
                (r.migrations_applied?.length ? ` Upgraded to the current schema (migrations ${r.migrations_applied.join(", ")}).` : "") +
                (r.paper_bets_missing ? ` ${r.paper_bets_missing} paper bet(s) made after this backup are missing now, so the paper record cannot be validated. They are in the safety copy.` : ""));
            })}>Restore</button></td></tr>))}</tbody></table>)}
      <div className="tiny muted" style={{ marginTop: 6 }}>Each backup records its SHA-256 and the paper-ledger chain head when it is made; Verify re-hashes the file and runs SQLite's integrity check. A restore is refused for a damaged or changed file and for a backup from a newer app version. Restoring replaces everything, including the audit log and the paper ledger, with the backup's state. Only two things stay: the results of the test on future matches, and a note of the paper bets the backup does not have.</div>
    </Section>
  );
}

const BACKUP_KIND: Record<string, "good" | "warn" | "bad" | "info"> = { ok: "good", unverified: "info", legacy: "warn", damaged: "bad", "checksum mismatch": "bad" };

function alertOk(text: string) { window.alert(text); }

export default function Settings() {
  const { data, error, reload } = useApi("/settings");
  const { data: risk, reload: reloadRisk } = useApi("/risk");
  const [vals, setVals] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [saveErr, setSaveErr] = useState<string | null>(null);
  const [probe, setProbe] = useState<any>(null);
  useEffect(() => { if (data) setVals({ ...data.values }); }, [data]);
  if (error) return <ErrorBox error={error} />;
  if (!vals || !risk) return <Loading />;
  const change = (k: string, v: any) => setVals({ ...vals, [k]: v });
  const save = async () => {
    setSaveErr(null);
    const keys = [...RISK, ...FILTER, ...DECISION, ...AI, ...AUTO].map((f) => f.key);
    try {
      await put("/settings", Object.fromEntries(keys.map((k) => [k, vals[k]])));
      setMsg("Saved."); reload(); reloadRisk(); refreshAll();
    } catch (e: any) { setSaveErr(e.message); }
  };
  const toggle = async () => {
    if (!risk.system_stopped && !window.confirm("Stop the system? Analysis, automation and recommendations stop immediately, including a run in progress.")) return;
    await post(risk.system_stopped ? "/system/start" : "/system/stop");
    reload(); reloadRisk(); refreshAll();
  };
  return (
    <Page title="Settings" actions={<button className="btn primary" onClick={save}>Save settings</button>}>
      <ErrorBox error={saveErr} />
      {msg && <div className="banner info">{msg}</div>}
      <div className="card" style={{ borderColor: risk.system_stopped ? "rgba(220,60,61,.6)" : undefined }}>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <div><h2 style={{ margin: 0 }}>Kill switch</h2>
            <div className="tiny muted">Stops all analysis, automation and recommendations immediately.</div></div>
          <div className="row">
            <Badge kind={risk.system_stopped ? "bad" : "good"}>{risk.system_stopped ? "■ STOPPED" : "● running"}</Badge>
            <button className={`btn ${risk.system_stopped ? "primary" : "danger"}`} onClick={toggle}>{risk.system_stopped ? "Re-enable system" : "STOP SYSTEM"}</button>
          </div>
        </div>
      </div>
      <div className="card">
        <h2>Risk management</h2>
        {risk.warnings.map((w: string) => <div key={w} className="banner warn">⚠ {w}</div>)}
        <Form fields={RISK} values={vals} onChange={change} />
        <div className="tiny muted" style={{ marginTop: 10 }}>Staking bankroll {risk.staking_bankroll} · realised P&amp;L {risk.realised_pnl} · today {risk.today_pnl} · open exposure {risk.open_exposure}. No Martingale, no loss chasing, no automatic deposits or bets.</div>
      </div>
      <div className="card"><h2>Value filter</h2><Form fields={FILTER} values={vals} onChange={change} /></div>
      <div className="card"><h2>Final decision checks &amp; agent budgets</h2>
        <div className="tiny muted" style={{ marginBottom: 10 }}>These checks can only send a qualified selection to manual review; they never qualify one.</div>
        <Form fields={DECISION} values={vals} onChange={change} /></div>
      <div className="card"><h2>AI summaries (optional)</h2>
        <div className="tiny muted" style={{ marginBottom: 10 }}>Sends only the computed explanation of the prediction you open (match, market, odds, model and market estimates, EV, filter reasons, source names) to the Anthropic API. A summary containing any number that is not in that explanation, or calling a selection certain, is discarded.</div>
        <Form fields={AI} values={vals} onChange={change} /></div>
      <div className="card">
        <h2>Data sources</h2>
        <div className="banner info">Schedules, pause, notifications and the daily cap on external calls are on the <Link to="/automation">Automation</Link> page.</div>
        <Form fields={AUTO} values={vals} onChange={change} />
        <div className="row" style={{ marginTop: 12 }}>
          <button className="btn" onClick={async () => setProbe(await post("/sources/admiralbet/probe"))}>Probe AdmiralBet website (robots.txt + reachability)</button>
        </div>
        {probe && <pre className="joblog mono" style={{ marginTop: 8 }}>{JSON.stringify(probe, null, 2)}</pre>}
      </div>
      <SystemPanel />
    </Page>
  );
}
