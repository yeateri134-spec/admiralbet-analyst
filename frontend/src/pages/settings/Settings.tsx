import { useEffect, useState } from "react";
import { api, post, put } from "../../api";
import { Badge, ErrorBox, JobButton, Loading, Page, useApi } from "../../components/ui";

type Field = { key: string; label: string; hint?: string; step?: string; type?: "number" | "bool" | "pct" };

const RISK: Field[] = [
  { key: "risk.max_budget", label: "Maximum budget", hint: "Total money you allow yourself to plan with. Stake suggestions are disabled until set." },
  { key: "risk.max_stake_pct", label: "Max stake per ticket (% of budget)", step: "0.5" },
  { key: "risk.daily_loss_limit", label: "Daily loss limit", hint: "0 = not set. When reached, no more suggestions that day." },
  { key: "risk.kelly_fraction", label: "Kelly fraction for suggestions", step: "0.05", hint: "Fractional Kelly; stakes never increase after a loss." },
];
const FILTER: Field[] = [
  { key: "filter.min_ev", label: "Minimum EV (after shrinkage)", step: "0.005", type: "pct" },
  { key: "filter.min_edge", label: "Minimum edge vs fair market", step: "0.005", type: "pct" },
  { key: "filter.min_data_quality", label: "Minimum data quality (0–100)" },
  { key: "filter.min_confidence", label: "Minimum model confidence (0–100)" },
  { key: "filter.min_odds", label: "Minimum odds", step: "0.05" },
  { key: "filter.max_odds", label: "Maximum odds", step: "0.1" },
  { key: "filter.max_odds_drift_pct", label: "Max adverse odds move (%)", step: "0.5" },
  { key: "filter.require_backtest", label: "Require backtest evidence per market (turning this off allows unvalidated bets, flagged as such)", type: "bool" },
];
const AUTO: Field[] = [
  { key: "automation.refresh_minutes", label: "Periodic refresh (minutes, 0 = off, min 15)" },
  { key: "sources.football_seasons_back", label: "Football seasons of history" },
  { key: "sources.tennis_years_back", label: "Tennis years of history" },
  { key: "sources.admiralbet_web_enabled", label: "Enable AdmiralBet web source (only after checking the site's terms)", type: "bool" },
];

function Form({ fields, values, onChange }: { fields: Field[]; values: any; onChange: (k: string, v: any) => void }) {
  return (
    <div className="form-grid">{fields.map((f) => (
      <label key={f.key} className="field">{f.label}
        {f.type === "bool" ? (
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

function ImportOdds() {
  const [text, setText] = useState("");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tpl, setTpl] = useState<any>(null);
  useEffect(() => { api("/import/template").then(setTpl); }, []);
  const submit = async () => {
    setErr(null); setRes(null);
    try { setRes(await post("/import/odds", { text, format: text.trim().startsWith("[") || text.trim().startsWith("{") ? "json" : "csv" })); }
    catch (e: any) { setErr(e.message); }
  };
  return (
    <div className="card">
      <h2>Import AdmiralBet odds</h2>
      <div className="tiny muted" style={{ marginBottom: 8 }}>Paste the odds exactly as shown on admiralbet.rs (CSV or JSON rows). Serbian notations work: 1, X, 2, 1X, X2, 12, GG/NG, 0-2, 3+ … Re-importing later records a new odds snapshot for line-movement tracking.</div>
      <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder={tpl?.csv} />
      <div className="row" style={{ marginTop: 8 }}>
        <button className="btn primary" onClick={submit} disabled={!text.trim()}>Import</button>
        <button className="btn" onClick={() => setText(tpl?.csv || "")}>Insert format example</button>
        <span className="tiny muted">{tpl?.note}</span>
      </div>
      <ErrorBox error={err} />
      {res && (
        <div style={{ marginTop: 10 }}>
          <Badge kind={res.errors.length ? "warn" : "good"}>{res.parsed_events} events · {res.parsed_odds} odds · {res.stored.new_odds_snapshots} new snapshots</Badge>
          {res.errors.length > 0 && <ul className="plain tiny neg">{res.errors.map((e: string) => <li key={e}>{e}</li>)}</ul>}
        </div>)}
    </div>
  );
}

export default function Settings() {
  const { data, error, reload } = useApi("/settings");
  const { data: risk, reload: reloadRisk } = useApi("/risk");
  const { data: models, reload: reloadModels } = useApi<any[]>("/models");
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
    const keys = [...RISK, ...FILTER, ...AUTO].map((f) => f.key);
    try {
      await put("/settings", Object.fromEntries(keys.map((k) => [k, vals[k]])));
      setMsg("Saved."); reload(); reloadRisk();
    } catch (e: any) { setSaveErr(e.message); }
  };
  const toggle = async () => {
    await post(risk.system_stopped ? "/system/start" : "/system/stop");
    reload(); reloadRisk();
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
      <ImportOdds />
      <div className="card">
        <h2>Data &amp; models</h2>
        <div className="tiny muted" style={{ marginBottom: 10 }}>Training = download history → walk-forward backtest → model comparison → register version (promoted only if not worse out-of-sample).</div>
        <div className="grid g2">
          <JobButton label="Train football (download + backtest)" path="/training/football" kind="" onDone={reloadModels} />
          <JobButton label="Train tennis (download + backtest)" path="/training/tennis" kind="" onDone={reloadModels} />
          <JobButton label="Settle finished events" path="/settle" kind="" />
        </div>
        <h3 style={{ marginTop: 16 }}>Model versions</h3>
        {!models?.length ? <div className="muted">No models registered.</div> : (
          <table><thead><tr><th>Sport</th><th>Version</th><th>Status</th><th>Metrics</th><th /></tr></thead>
            <tbody>{models.map((m) => (
              <tr key={m.version}><td>{m.sport}</td><td className="mono">{m.version}</td>
                <td><Badge kind={m.status === "active" ? "good" : ""}>{m.status}</Badge></td><td className="mono tiny">{m.metrics_json}</td>
                <td>{m.status !== "active" && <button className="btn" onClick={async () => { await post(`/models/${m.sport}/${m.version}/promote`); reloadModels(); }}>Promote</button>}</td></tr>))}
            </tbody></table>)}
      </div>
      <div className="card">
        <h2>Automation &amp; sources</h2>
        <Form fields={AUTO} values={vals} onChange={change} />
        <div className="row" style={{ marginTop: 12 }}>
          <button className="btn" onClick={async () => setProbe(await post("/sources/admiralbet/probe"))}>Probe AdmiralBet website (robots.txt + reachability)</button>
        </div>
        {probe && <pre className="joblog mono" style={{ marginTop: 8 }}>{JSON.stringify(probe, null, 2)}</pre>}
      </div>
    </Page>
  );
}
