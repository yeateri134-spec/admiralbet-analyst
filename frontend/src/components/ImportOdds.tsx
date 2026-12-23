import { useEffect, useState } from "react";
import { api, post, when } from "../api";
import { Badge, Empty, ErrorBox, refreshAll, Section, useApi } from "./ui";

function Issues({ items }: { items: any[] }) {
  if (!items.length) return null;
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Level</th><th>Row</th><th>Event</th><th>Market</th><th>Message</th></tr></thead>
      <tbody>{items.map((i: any, k: number) => (
        <tr key={k}><td><Badge kind={i.level === "error" ? "bad" : "warn"}>{i.level}</Badge></td>
          <td className="tiny">{i.row ?? "—"}</td><td className="tiny">{i.event || "—"}</td><td className="tiny">{i.market || "—"}</td>
          <td className="tiny">{i.message}</td></tr>))}</tbody></table></div>);
}

function Result({ res }: { res: any }) {
  const issues = [...res.errors, ...res.warnings];
  return (
    <div style={{ marginTop: 10 }}>
      <div className="row" style={{ gap: 8, flexWrap: "wrap" }}>
        <Badge kind={res.committed ? "good" : "info"}>{res.committed ? `Stored · import #${res.import_id}` : "Preview · nothing stored"}</Badge>
        <Badge kind="">{res.rows} rows</Badge>
        <Badge kind="good">{res.odds_accepted} odds accepted</Badge>
        <Badge kind={res.odds_rejected ? "bad" : ""}>{res.odds_rejected} rejected</Badge>
        <Badge kind={res.warnings.length ? "warn" : ""}>{res.warnings.length} warnings</Badge>
        {res.committed && <span className="tiny muted">{res.stored.new_events} new events · {res.stored.new_odds_snapshots} new prices · {res.stored.unchanged_prices_seen} unchanged prices marked as still on offer</span>}
      </div>
      {!res.committed && res.events.length > 0 && (
        <ul className="plain tiny" style={{ marginTop: 6 }}>{res.events.map((e: any) => (
          <li key={e.key.join("|")}><b>{e.label}</b> · {when(e.start_time)} · {e.action} · {e.snapshots.length} price(s) accepted{e.rejected_odds ? ` · ${e.rejected_odds} rejected` : ""}</li>))}</ul>)}
      <Issues items={issues} />
    </div>);
}

function History() {
  const { data, error } = useApi("/import/log");
  if (error) return <ErrorBox error={error} />;
  if (!data) return null;
  return (
    <Section title="Import history (append-only)" style={{ marginTop: 14 }}>
      {data.length === 0 ? <Empty>No imports yet.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>#</th><th>Time</th><th>Status</th><th className="num">Rows</th><th className="num">Accepted</th><th className="num">Rejected</th><th className="num">Warnings</th><th>Content SHA-256</th></tr></thead>
          <tbody>{data.map((l: any) => (
            <tr key={l.id}><td>{l.id}</td><td className="tiny">{when(l.created_at)}</td>
              <td><Badge kind={l.status === "committed" ? "good" : "bad"}>{l.status}</Badge></td>
              <td className="num">{l.rows}</td><td className="num">{l.odds_accepted}</td><td className="num">{l.odds_rejected}</td>
              <td className="num">{l.warnings.length}</td><td className="tiny muted mono">{l.content_hash.slice(0, 16)}…</td></tr>))}</tbody></table></div>)}
    </Section>);
}

export default function ImportOdds() {
  const [text, setText] = useState("");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tpl, setTpl] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  const [sim, setSim] = useState(false);
  useEffect(() => { api("/import/template").then(setTpl); }, []);
  const fmt = () => (text.trim().startsWith("[") || text.trim().startsWith("{") ? "json" : "csv");
  const run = async (commit: boolean) => {
    setErr(null); setRes(null); setBusy(true);
    try {
      setRes(await post(commit ? "/import/odds" : "/import/odds/preview", { text, format: fmt(), simulated: sim }));
      if (commit) refreshAll();
    } catch (e: any) { setErr(e.message); }
    finally { setBusy(false); }
  };
  return (<>
    <div className="card">
      <h2>Import AdmiralBet odds</h2>
      <div className="tiny muted" style={{ marginBottom: 8 }}>
        Paste the odds exactly as shown on admiralbet.rs (CSV or JSON rows). Serbian notations work: 1, X, 2, 1X, X2, 12, GG/NG, 0-2, 3+ …
        Every import is checked: a market whose prices imply a sure profit, impossible prices (e.g. 1X longer than 1), conflicting rows and
        events that already started are rejected; unusual margins and probable duplicates are flagged. Use <b>Preview</b> first: it stores nothing.
        Importing again shortly before the start records the closing price that CLV needs.
      </div>
      <textarea value={text} onChange={(e) => setText(e.target.value)} placeholder={tpl?.csv} />
      <div className="row" style={{ marginTop: 8 }}>
        <button className="btn" onClick={() => run(false)} disabled={!text.trim() || busy}>Preview (no changes)</button>
        <button className="btn primary" onClick={() => run(true)} disabled={!text.trim() || busy}>Import valid rows</button>
        <button className="btn" onClick={() => setText(tpl?.csv || "")}>Insert format example</button>
        <label className="tiny" style={{ display: "inline-flex", alignItems: "center", gap: 6 }}><input type="checkbox" checked={sim} onChange={(e) => setSim(e.target.checked)} />These are test data, not real prices</label>
        <span className="tiny muted">{tpl?.note}</span>
      </div>
      {sim && <div className="banner warn" style={{ marginTop: 8 }}>⚠ The rows will be stored as SIMULATED for good. They never take part in a recommendation, a ticket, a paper bet or the real numbers of the dashboard.</div>}
      <ErrorBox error={err} />
      {res && <Result res={res} />}
    </div>
    <History key={res?.import_id ?? "h"} />
  </>);
}
