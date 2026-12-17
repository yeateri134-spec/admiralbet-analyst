import { useState } from "react";
import { Link } from "react-router-dom";
import { num, pct, signedPct, when } from "../../api";
import { Badge, ErrorBox, Loading, Page, useApi } from "../../components/ui";

export default function History() {
  const [status, setStatus] = useState("all");
  const [q, setQ] = useState(true);
  const { data, error } = useApi<any[]>(`/predictions?status=${status}&qualified_only=${q}`, [status, q]);
  return (
    <Page title="Prediction History" sub="Every stored prediction with the odds at prediction time, closing odds, model version and result."
      actions={<>
        <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="all">All</option><option value="open">Open</option><option value="settled">Settled</option></select>
        <label className="row tiny"><input type="checkbox" checked={q} onChange={(e) => setQ(e.target.checked)} /> qualified only</label>
      </>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : data.length === 0 ? <div className="card muted">No predictions stored yet.</div> : (
        <div className="card table-wrap"><table>
          <thead><tr><th>Kick-off</th><th>Sport</th><th>Event</th><th>Selection</th><th className="num">Odds @ prediction</th>
            <th className="num">First qualified @</th><th className="num">Closing</th><th className="num">Model</th><th className="num">EV</th><th>Result</th><th>Model version</th></tr></thead>
          <tbody>{data.map((p) => (
            <tr key={p.id}><td className="tiny">{when(p.start_time)}</td><td>{p.sport}</td>
              <td><Link to={`/matches/${p.event_id}`}>{p.event_label}</Link></td><td>{p.selection_label}</td>
              <td className="num">{num(p.odds)}</td><td className="num">{num(p.first_qualified_odds)}</td><td className="num">{num(p.closing_odds)}</td>
              <td className="num">{pct(p.model_prob)}</td><td className="num">{signedPct(p.ev)}</td>
              <td>{p.result ? <Badge kind={p.result === "won" ? "good" : p.result === "lost" ? "bad" : ""}>{p.result}</Badge> : <span className="tiny muted">awaiting result</span>}</td>
              <td className="mono tiny muted">{p.model_version}</td></tr>))}
          </tbody></table></div>)}
    </Page>
  );
}
