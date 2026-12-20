import { useEffect, useState } from "react";
import { api, post, put, when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Page, Section, useApi } from "../../components/ui";

/** Key slots shown only for features that actually use them. */
export const USED_SECRETS = ["the_odds_api", "api_football", "anthropic"];

const HEALTH: Record<string, "good" | "warn" | "bad" | ""> = { ok: "good", degraded: "warn", down: "bad", blocked: "bad", not_configured: "" };

function Keys({ onChange }: { onChange: () => void }) {
  const { data, reload } = useApi("/secrets");
  const [vals, setVals] = useState<Record<string, string>>({});
  const [msg, setMsg] = useState<string | null>(null);
  if (!data) return <Loading />;
  const save = async (name: string) => {
    try { await put(`/secrets/${name}`, { value: vals[name] || "" }); setVals({ ...vals, [name]: "" }); setMsg(`${name}: saved to the credential store.`); reload(); onChange(); }
    catch (e: any) { setMsg(e.message); }
  };
  const del = async (name: string) => { await api(`/secrets/${name}`, { method: "DELETE" }); reload(); onChange(); };
  return (<>
    {!data.store_available && <div className="banner warn">⚠ No OS credential store is available, so keys can only be supplied as environment variables.</div>}
    <table><thead><tr><th>Key</th><th>Status</th><th>Set or replace</th><th /></tr></thead>
      <tbody>{data.secrets.filter((s: any) => USED_SECRETS.includes(s.name)).map((s: any) => (
        <tr key={s.name}><td><b>{s.name}</b><div className="tiny muted">{s.description}</div></td>
          <td>{s.configured ? <Badge kind="good">configured ({s.source === "credential_store" ? "credential store" : `env ${s.env_var}`})</Badge> : <Badge>not set</Badge>}</td>
          <td><span className="row" style={{ gap: 6 }}>
            <input type="password" autoComplete="off" placeholder="paste API key" value={vals[s.name] || ""} onChange={(e) => setVals({ ...vals, [s.name]: e.target.value })} disabled={!data.store_available} />
            <button className="btn small" disabled={!data.store_available || !(vals[s.name] || "").trim()} onClick={() => save(s.name)}>Save</button></span></td>
          <td>{s.source === "credential_store" && <button className="btn small" onClick={() => del(s.name)}>Remove</button>}</td></tr>))}
      </tbody></table>
    <div className="tiny muted" style={{ marginTop: 8 }}>{data.note} Keys are stored in the operating system's credential store, never in the database, logs or the app bundle, and are never sent to the window.</div>
    {msg && <div className="tiny muted" style={{ marginTop: 6 }}>{msg}</div>}
  </>);
}

function OddsApiSettings({ values, onSaved }: { values: any; onSaved: () => void }) {
  const [v, setV] = useState<any>(values);
  const [sports, setSports] = useState<any[] | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  useEffect(() => setV(values), [values]);
  const keys: string[] = v["providers.the_odds_api.sport_keys"] || [];
  const toggle = (k: string) => setV({ ...v, "providers.the_odds_api.sport_keys": keys.includes(k) ? keys.filter((x) => x !== k) : [...keys, k] });
  const load = async () => { setErr(null); try { setSports(await api("/providers/the_odds_api/sports")); } catch (e: any) { setErr(e.message); } };
  const save = async () => {
    setErr(null);
    try {
      await put("/settings", Object.fromEntries(["providers.the_odds_api.sport_keys", "providers.the_odds_api.regions", "providers.the_odds_api.markets",
        "providers.the_odds_api.max_calls_per_run", "providers.the_odds_api.min_refresh_minutes", "providers.api_football.max_calls_per_run"].map((k) => [k, v[k]])));
      setMsg("Saved."); onSaved();
    } catch (e: any) { setErr(e.message); }
  };
  const cost = keys.length * String(v["providers.the_odds_api.regions"]).split(",").filter(Boolean).length * String(v["providers.the_odds_api.markets"]).split(",").filter(Boolean).length;
  return (<>
    <div className="form-grid">
      <label className="field">Regions (The Odds API)
        <select value={v["providers.the_odds_api.regions"]} onChange={(e) => setV({ ...v, "providers.the_odds_api.regions": e.target.value })}>
          {["eu", "uk", "us", "us2", "au"].map((r) => <option key={r} value={r}>{r}</option>)}</select></label>
      <label className="field">Markets
        <select value={v["providers.the_odds_api.markets"]} onChange={(e) => setV({ ...v, "providers.the_odds_api.markets": e.target.value })}>
          {["h2h", "h2h,totals", "totals"].map((r) => <option key={r} value={r}>{r}</option>)}</select></label>
      <label className="field">Max requests per run
        <input type="number" min="0" value={v["providers.the_odds_api.max_calls_per_run"]} onChange={(e) => setV({ ...v, "providers.the_odds_api.max_calls_per_run": e.target.value })} /></label>
      <label className="field">Reuse fetched odds for (minutes)
        <input type="number" min="0" value={v["providers.the_odds_api.min_refresh_minutes"]} onChange={(e) => setV({ ...v, "providers.the_odds_api.min_refresh_minutes": e.target.value })} /></label>
      <label className="field">API-Football max requests per run
        <input type="number" min="0" value={v["providers.api_football.max_calls_per_run"]} onChange={(e) => setV({ ...v, "providers.api_football.max_calls_per_run": e.target.value })} /></label>
    </div>
    <h3 style={{ marginTop: 14 }}>The Odds API competitions ({keys.length} selected · ≈{cost} quota units per refresh)</h3>
    <div className="row tiny" style={{ marginBottom: 8 }}>{keys.length ? keys.map((k) => <span key={k} className="chip amber" onClick={() => toggle(k)} style={{ cursor: "pointer" }}>{k} ✕</span>) : <span className="muted">None selected: the reference-odds agent is skipped.</span>}</div>
    <div className="row"><button className="btn small" onClick={load}>Load competition list (uses 1 request)</button><button className="btn small primary" onClick={save}>Save provider settings</button>{msg && <span className="tiny muted">{msg}</span>}</div>
    <ErrorBox error={err} />
    {sports && <div style={{ maxHeight: 260, overflow: "auto", marginTop: 8 }}><table><tbody>{sports.filter((s) => s.active !== false).map((s) => (
      <tr key={s.key}><td><input type="checkbox" checked={keys.includes(s.key)} onChange={() => toggle(s.key)} /></td><td>{s.title}</td><td className="tiny muted">{s.group}</td><td className="mono tiny">{s.key}</td></tr>))}</tbody></table></div>}
  </>);
}

export default function Providers() {
  const { data, error, reload } = useApi<any[]>("/providers");
  const { data: settings, reload: reloadSettings } = useApi("/settings");
  const { data: health, reload: reloadHealth } = useApi<any[]>("/providers/health?limit=40");
  const [checks, setChecks] = useState<Record<string, any>>({});
  const all = () => { reload(); reloadSettings(); reloadHealth(); };
  const setEnabled = async (setting: string, on: boolean) => { await put("/settings", { [setting]: on }); all(); };
  const check = async (key: string) => {
    setChecks({ ...checks, [key]: { message: "checking…" } });
    try { setChecks({ ...checks, [key]: await post(`/providers/${key}/check`) }); } catch (e: any) { setChecks({ ...checks, [key]: { ok: false, message: e.message } }); }
    reloadHealth(); reload();
  };
  return (
    <Page title="Data Providers" sub="Every source the system can use, how it was verified, and its health. No provider is assumed to support Serbian bookmakers.">
      <ErrorBox error={error} />
      <Section title="Sources">
        {!data ? <Loading /> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Provider</th><th>What it gives</th><th>Verification</th><th>AdmiralBet prices?</th><th>Status</th><th>Health</th><th /></tr></thead>
            <tbody>{data.map((p) => (
              <tr key={p.key}>
                <td><b>{p.name}</b>{p.docs && <div className="tiny muted mono">{p.docs}</div>}</td>
                <td className="tiny">{p.kind}{p.notes && <div className="muted">{p.notes}</div>}</td>
                <td className="tiny muted" style={{ maxWidth: 320 }}>{p.verification}</td>
                <td>{p.supports_admiralbet ? <Badge kind="good">yes</Badge> : <Badge>no</Badge>}</td>
                <td>{!p.implemented ? <Badge kind="warn">not implemented</Badge>
                  : !p.configured ? <Badge>needs API key</Badge>
                    : p.enabled ? <Badge kind="good">enabled</Badge> : <Badge>disabled</Badge>}</td>
                <td className="tiny">{p.health ? <><Badge kind={HEALTH[p.health.status] ?? ""}>{p.health.status}</Badge><div className="muted">{when(p.health.checked_at)}</div></> : "—"}
                  {checks[p.key] && <div className={checks[p.key].ok ? "pos" : checks[p.key].ok === false ? "neg" : "muted"}>{checks[p.key].message}</div>}</td>
                <td><span className="row" style={{ gap: 4 }}>
                  {p.implemented && p.enable_setting && p.key !== "admiralbet_web" && <button className="btn small" disabled={!p.configured && !p.enabled} onClick={() => setEnabled(p.enable_setting, !p.enabled)}>{p.enabled ? "Disable" : "Enable"}</button>}
                  {p.implemented && p.requires_secret && <button className="btn small" disabled={!p.configured} onClick={() => check(p.key)}>Check (1 request)</button>}
                </span></td>
              </tr>))}</tbody></table></div>)}
        <div className="tiny muted" style={{ marginTop: 8 }}>The AdmiralBet web source is switched in Settings only after you have checked the site's terms; its endpoints are not verified, so it stays disabled by default.</div>
      </Section>
      <div className="grid g2">
        <Section title="API keys"><Keys onChange={all} /></Section>
        <Section title="Limits and competitions">{settings ? <OddsApiSettings values={settings.values} onSaved={all} /> : <Loading />}</Section>
      </div>
      <Section title="Recent health checks" style={{ marginTop: 14 }}>
        {!health ? <Loading /> : !health.length ? <Empty>No provider has been contacted yet.</Empty> : (
          <table><thead><tr><th>Time</th><th>Provider</th><th>Status</th><th className="num">Latency</th><th>Message</th></tr></thead>
            <tbody>{health.map((h) => (
              <tr key={h.id}><td className="tiny">{when(h.checked_at)}</td><td>{h.provider}</td><td><Badge kind={HEALTH[h.status] ?? ""}>{h.status}</Badge></td>
                <td className="num tiny">{h.latency_ms != null ? `${h.latency_ms} ms` : "—"}</td><td className="tiny muted">{h.message}</td></tr>))}
            </tbody></table>)}
      </Section>
    </Page>
  );
}
