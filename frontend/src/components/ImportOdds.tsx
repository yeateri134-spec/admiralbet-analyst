import { useEffect, useState } from "react";
import { api, post } from "../api";
import { Badge, ErrorBox, refreshAll } from "./ui";

export default function ImportOdds() {
  const [text, setText] = useState("");
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tpl, setTpl] = useState<any>(null);
  useEffect(() => { api("/import/template").then(setTpl); }, []);
  const submit = async () => {
    setErr(null); setRes(null);
    try { setRes(await post("/import/odds", { text, format: text.trim().startsWith("[") || text.trim().startsWith("{") ? "json" : "csv" })); refreshAll(); }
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

