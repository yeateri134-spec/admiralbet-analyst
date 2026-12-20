import { useState } from "react";
import { Link } from "react-router-dom";
import { num, pct, signedPct, when } from "../../api";
import { Badge, ErrorBox, ExplainButton, ExportButton, Loading, Page, QualBadge, useApi } from "../../components/ui";

export default function Predictions() {
  const [status, setStatus] = useState("all");
  const [q, setQ] = useState(false);
  const [sport, setSport] = useState("all");
  const { data, error } = useApi<any[]>(`/predictions?status=${status}&qualified_only=${q}`, [status, q]);
  const rows = (data || []).filter((p) => sport === "all" || p.sport === sport);
  return (
    <Page title="AI Predictions" sub="Every selection the models evaluated, with the odds at prediction time, closing odds, model version and result. Probabilities come only from validated statistical models."
      actions={<>
        <select value={sport} onChange={(e) => setSport(e.target.value)}><option value="all">All sports</option>
          <option value="football">Football</option><option value="tennis">Tennis</option><option value="basketball">Basketball</option></select>
        <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="all">Open + settled</option><option value="open">Open</option><option value="settled">Settled</option></select>
        <label className="row tiny"><input type="checkbox" checked={q} onChange={(e) => setQ(e.target.checked)} /> qualified only</label>
        <ExportButton dataset="predictions" />
      </>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : rows.length === 0 ? <div className="card muted">No predictions stored yet. They appear after the first RUN FULL AI ANALYSIS on imported events.</div> : (
        <div className="card table-wrap"><table>
          <thead><tr><th>Start</th><th>Sport</th><th>Event</th><th>Selection</th><th className="num">Odds</th>
            <th className="num">Model</th><th className="num">Adjusted</th><th className="num">EV</th><th>Status</th><th className="num">Closing</th><th>Result</th><th>Model version</th><th /></tr></thead>
          <tbody>{rows.map((p) => (
            <tr key={p.id}><td className="tiny">{when(p.start_time)}</td><td>{p.sport}</td>
              <td><Link to={`/research/${p.event_id}`}>{p.event_label}</Link></td><td>{p.selection_label}</td>
              <td className="num">{num(p.odds)}</td><td className="num">{pct(p.model_prob)}</td><td className="num">{pct(p.adjusted_prob)}</td>
              <td className={`num ${p.ev > 0 ? "pos" : "neg"}`}>{signedPct(p.ev)}</td>
              <td><QualBadge qualified={p.qualified} /></td>
              <td className="num">{num(p.closing_odds)}</td>
              <td>{p.result ? <Badge kind={p.result === "won" ? "good" : p.result === "lost" ? "bad" : ""}>{p.result}</Badge> : <span className="tiny muted">awaiting</span>}</td>
              <td className="mono tiny muted">{p.model_version}</td>
              <td><ExplainButton id={p.id} /></td></tr>))}
          </tbody></table>
          <div className="tiny muted" style={{ marginTop: 8 }}>Showing {rows.length} (latest 500). Adjusted = model blended with AdmiralBet's de-vigged price by the validated evidence weight.</div>
        </div>)}
    </Page>
  );
}
