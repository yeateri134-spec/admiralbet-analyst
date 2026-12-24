import { useEffect, useState } from "react";
import { api, post, put, when } from "../../api";
import { FeedBanner } from "../../components/Feed";
import { Badge, Empty, ErrorBox, JobButton, Loading, Page, Section, refreshAll, useApi } from "../../components/ui";

/** Key slots shown only for features that actually use them. */
export const USED_SECRETS = ["oddspapi", "the_odds_api", "api_football", "anthropic"];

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

/** Reference bookmakers read together with AdmiralBet (chosen from the list of the user's own plan), and tournament ids for
 *  unrecognised leagues. */
function FeedAdvanced({ plan, onSaved }: { plan: string[]; onSaved: () => void }) {
  const { data } = useApi("/settings");
  const [v, setV] = useState<Record<string, string> | null>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [find, setFind] = useState("");
  const K = ["providers.oddspapi.reference_bookmakers", "providers.oddspapi.tournament_ids"];
  useEffect(() => { if (data) setV(Object.fromEntries(K.map((k) => [k, (data.values[k] || []).join(", ")]))); }, [data]);
  if (!v) return null;
  const list = (k: string) => v[k].split(",").map((x) => x.trim()).filter(Boolean);
  const books = list(K[0]);
  const toggle = (b: string) => { setMsg(null); setV({ ...v, [K[0]]: (books.includes(b) ? books.filter((x) => x !== b) : [...books, b]).join(", ") }); };
  const unknown = plan.length ? books.filter((b) => !plan.includes(b)) : [];
  const shown = plan.filter((b) => books.includes(b) || b.includes(find.trim().toLowerCase()));
  const save = async () => {
    try { await put("/settings", Object.fromEntries(K.map((k) => [k, list(k)]))); setMsg("Saved."); onSaved(); }
    catch (e: any) { setMsg(e.message); }
  };
  return (<details><summary>Advanced</summary><div className="form-grid" style={{ marginTop: 8 }}>
    <label className="field">Other bookmakers read at the same time
      <input value={v[K[0]]} onChange={(e) => setV({ ...v, [K[0]]: e.target.value })} placeholder="e.g. bet365, bwin, unibet" />
      <span className="tiny">Gives a consensus from the same minute; at least 3 are needed. Each one costs as many requests as AdmiralBet itself, so refreshes become rarer.</span></label>
    <label className="field">League codes set by hand
      <input value={v[K[1]]} onChange={(e) => setV({ ...v, [K[1]]: e.target.value })} placeholder="e.g. E0=17" />
      <span className="tiny">Only when the contract test did not recognise a league.</span></label></div>
    {plan.length > 0 ? <div style={{ marginTop: 8 }}>
      <div className="row tiny"><span>Bookmakers covered by your key ({plan.length}). Click a name to add or remove it, then Save.</span>
        {plan.length > 20 && <input value={find} onChange={(e) => setFind(e.target.value)} placeholder="find a bookmaker" aria-label="find a bookmaker" />}</div>
      <div className="row tiny" style={{ marginTop: 6, maxHeight: 180, overflow: "auto" }}>{shown.map((b) => (
        <button key={b} type="button" className={`chip ${books.includes(b) ? "amber" : ""}`} aria-pressed={books.includes(b)} onClick={() => toggle(b)}>{b}{books.includes(b) ? " ✓" : ""}</button>))}
        {!shown.length && <span className="muted">No bookmaker of your plan has that in its name.</span>}</div>
    </div> : <div className="tiny muted" style={{ marginTop: 8 }}>The list of bookmakers covered by your key appears here after “Check key (free)” or a refresh.</div>}
    {unknown.length > 0 && <div className="banner warn" style={{ marginTop: 8 }}>Not covered by your key: {unknown.join(", ")}. No request is spent on them.</div>}
    <div className="row" style={{ marginTop: 8 }}><button className="btn small" onClick={save}>Save</button>{msg && <span className="tiny muted">{msg}</span>}</div></details>);
}

/** The AdmiralBet feed: what is connected, the contract test with the user's own key, and the user's own comparison. */
function AdmiralFeed({ onChange }: { onChange: () => void }) {
  const { data: f, reload } = useApi("/feed");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  if (!f) return <Loading />;
  const done = () => { reload(); onChange(); refreshAll(); };
  const run = async (fn: () => Promise<any>) => { setBusy(true); setErr(null); try { await fn(); } catch (e: any) { setErr(e.message); } setBusy(false); done(); };
  const c = f.contract, rep = c?.report, b = f.budget, last = f.last_refresh;
  const confirmed = f.confirmation && f.confirmation.ref_id === c?.id ? f.confirmation : null;
  return (<>
    <FeedBanner feed={f} />
    <div className="kv" style={{ marginBottom: 12 }}>
      <span className="k">Bookmaker</span><span>{f.bookmaker} (AdmiralBet Serbia)</span>
      <span className="k">Source</span><span>{f.provider}: a licensed aggregator. The vendor's list alone is not accepted as proof.</span>
      <span className="k">Newest AdmiralBet price</span><span>{f.last_admiralbet_price_at ? `${when(f.last_admiralbet_price_at)} · ${f.last_price_source}` : "none stored"}</span>
      <span className="k">Last refresh</span><span>{!last ? "never" : last.ok ? `${when(last.at)} · ${last.matches} matches, ${last.new_prices} new prices, ${last.unchanged_prices} unchanged, ${last.withdrawn} withdrawn` : `${when(last.at)} · failed: ${last.error}`}</span>
      {last?.ok && last.books && Object.keys(last.books).length > 0 && <><span className="k">Other bookmakers read</span><span>{Object.entries(last.books).map(([n, m]) => `${n}: ${m} matches`).join(" · ")}</span></>}
      {f.next && <><span className="k">Next automatic refresh</span><span>{f.next}</span></>}
      {b && <><span className="k">Monthly quota</span><span>{b.used} of {b.limit} requests used · today {b.used_today} of {b.allowance_today} · {b.reserve} kept for closing prices · renews {b.resets_at.slice(0, 10)}</span></>}
    </div>
    <div className="row">
      <button className="btn primary" disabled={!f.configured || busy} onClick={() => run(() => post("/feed/contract-test", { enable_on_success: true }))}>{busy ? "Working…" : "Run contract test and turn on (up to 6 requests)"}</button>
      {f.state !== "UNAVAILABLE" && <button className="btn" disabled={busy} onClick={() => run(() => put("/settings", { "providers.oddspapi.enabled": false }))}>Turn off</button>}
      {!f.configured && <span className="tiny muted">First save your OddsPapi key under API keys on this page. The free plan needs an account with the vendor; the app never buys a plan.</span>}
    </div>
    {f.state !== "UNAVAILABLE" && <div style={{ marginTop: 10 }}><JobButton kind="" label="Refresh AdmiralBet prices now" path="/feed/refresh" onDone={done} /></div>}
    <ErrorBox error={err} />
    {last?.ok && last.book_issues?.length > 0 && <div className="banner warn" style={{ marginTop: 10 }}>{last.book_issues.map((x: string) => <div key={x}>{x}</div>)}</div>}
    <FeedAdvanced plan={f.plan_bookmakers || []} onSaved={done} />
    {c && <div style={{ marginTop: 14 }}>
      <h3>Contract test {when(c.at)} · {c.ok ? <Badge kind="good">passed</Badge> : <Badge kind="bad">failed</Badge>}</h3>
      <div className="table-wrap"><table><tbody>{rep.checks.map((x: any) => (
        <tr key={x.name}><td>{x.name}</td><td>{x.ok ? <Badge kind="good">ok</Badge> : <Badge kind="bad">not ok</Badge>}</td><td className="tiny">{x.detail}</td></tr>))}</tbody></table></div>
      {rep.sample.length > 0 && <>
        <h3 style={{ marginTop: 12 }}>Sample to compare with admiralbet.rs</h3>
        <div className="tiny muted">{rep.note}</div>
        <div className="table-wrap"><table>
          <thead><tr><th>Match</th><th>Start</th><th className="num">1</th><th className="num">X</th><th className="num">2</th><th className="num">Margin</th></tr></thead>
          <tbody>{rep.sample.map((x: any) => (<tr key={x.match + x.start_time}><td>{x.match}<div className="tiny muted">{x.league}</div></td><td className="tiny">{when(x.start_time)}</td>
            {["1", "X", "2"].map((k) => <td key={k} className="num">{x.prices[k].toFixed(2)}</td>)}<td className="num tiny">{(x.margin * 100).toFixed(1)}%</td></tr>))}</tbody></table></div>
        {c.ok && <div className="row" style={{ marginTop: 8 }}>
          <button className="btn small" disabled={busy} onClick={() => run(() => post("/feed/confirm", { contract_id: c.id, matches: true }))}>The prices match the site</button>
          <button className="btn small danger" disabled={busy} onClick={() => run(() => post("/feed/confirm", { contract_id: c.id, matches: false }))}>They do not match</button>
          {confirmed && <span className="tiny muted">You answered {confirmed.ok ? "“match”" : "“do not match”"} on {when(confirmed.at)}.</span>}</div>}
      </>}
    </div>}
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
      <Section title="AdmiralBet prices (automatic)"><AdmiralFeed onChange={all} /></Section>
      <Section title="Sources">
        {!data ? <Loading /> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Provider</th><th>What it gives</th><th>Verification</th><th>AdmiralBet prices?</th><th>Status and health</th><th>Use and freshness</th></tr></thead>
            <tbody>{data.map((p) => (
              <tr key={p.key}>
                <td><b>{p.name}</b>{p.docs && <div className="tiny muted mono">{p.docs}</div>}</td>
                <td className="tiny">{p.kind}{p.notes && <div className="muted">{p.notes}</div>}
                  <details><summary>coverage and limits</summary><div className="kv tiny">
                    {[["Bookmakers", p.bookmakers?.join(", ")], ["Sports", p.sports?.join(", ")], ["Markets", p.markets?.join(", ")], ["Access", p.auth], ["Limits", p.rate_limits], ["History", p.historical], ["Cost", p.cost]]
                      .filter(([, v]) => v).map(([k, v]) => [<span key={`${k}k`} className="k">{k}</span>, <span key={`${k}v`}>{v}</span>])}</div></details></td>
                <td className="tiny muted" style={{ maxWidth: 280 }}>{p.verification}</td>
                <td>{p.supports_admiralbet ? <Badge kind="good">yes</Badge> : <Badge>no</Badge>}</td>
                <td className="tiny">{!p.implemented ? <Badge kind="warn">not used</Badge>
                  : !p.configured ? <Badge>needs API key</Badge>
                    : p.enabled ? <Badge kind="good">enabled</Badge> : <Badge>disabled</Badge>}
                  {p.health && <div style={{ marginTop: 4 }}><Badge kind={HEALTH[p.health.status] ?? ""}>{p.health.status}</Badge> <span className="muted">{when(p.health.checked_at)}</span></div>}
                  {checks[p.key] && <div className={checks[p.key].ok ? "pos" : checks[p.key].ok === false ? "neg" : "muted"}>{checks[p.key].message}</div>}
                <div className="row" style={{ gap: 4, marginTop: 6 }}>
                  {p.implemented && p.enable_setting && p.key !== "oddspapi" && <button className="btn small" disabled={!p.configured && !p.enabled} onClick={() => setEnabled(p.enable_setting, !p.enabled)}>{p.enabled ? "Disable" : "Enable"}</button>}
                  {p.implemented && p.requires_secret && <button className="btn small" disabled={!p.configured} onClick={() => check(p.key)}>{p.key === "oddspapi" ? "Check key (free)" : "Check (1 request)"}</button>}
                </div></td>
                <td className="tiny">{p.freshness ? <>{p.freshness.what}: {when(p.freshness.at)}</> : <span className="muted">no data yet</span>}
                  {p.usage?.requests_total > 0 && <div className="muted">{p.usage.requests_this_month} requests this month · {p.usage.errors_24h} errors in 24 h</div>}
                  {p.usage?.last_success && <div className="muted">last answer {when(p.usage.last_success.at)}</div>}
                  {p.usage?.last_error && <div className="muted">last error {when(p.usage.last_error.at)}: {p.usage.last_error.error_code}</div>}</td>
              </tr>))}</tbody></table></div>)}
        <div className="tiny muted" style={{ marginTop: 8 }}>The AdmiralBet website itself is not read by the app: its terms do not allow automated tools.</div>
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
