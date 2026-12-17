import { Link } from "react-router-dom";
import { num, post, when } from "../../api";
import { Badge, ErrorBox, Loading, Page, useApi } from "../../components/ui";

export default function OddsMonitor() {
  const { data, error, reload } = useApi("/odds-monitor");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return (
    <Page title="Odds Monitor" sub={data.note}
      actions={<button className="btn" onClick={async () => { await post("/alerts/read"); reload(); }}>Mark alerts read</button>}>
      <div className="card">
        <h2>Significant line movements (≥5%)</h2>
        {data.moves.length === 0 ? <div className="muted">No significant moves among upcoming events. Movement needs at least two snapshots (re-import or periodic refresh).</div> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Event</th><th>Market</th><th>Selection</th><th className="num">Opening</th><th className="num">Previous</th><th className="num">Current</th><th className="num">Last step</th><th className="num">Since open</th></tr></thead>
            <tbody>{data.moves.map((m: any, i: number) => (
              <tr key={i}><td><Link to={`/matches/${m.event_id}`}>{m.event}</Link></td><td>{m.market}{m.line != null ? ` ${m.line}` : ""}</td><td>{m.selection}</td>
                <td className="num">{num(m.opening)}</td><td className="num">{num(m.previous)}</td><td className="num">{num(m.current)}</td>
                <td className="num">{m.last_step_pct > 0 ? "+" : ""}{m.last_step_pct}%</td>
                <td className="num"><Badge kind="warn">{m.since_open_pct > 0 ? "▲ +" : "▼ "}{m.since_open_pct}%</Badge></td></tr>))}
            </tbody></table></div>)}
      </div>
      <div className="card">
        <h2>Alerts</h2>
        {data.alerts.length === 0 ? <div className="muted">No alerts.</div> : (
          <table><thead><tr><th>Time</th><th>Level</th><th>Kind</th><th>Message</th></tr></thead>
            <tbody>{data.alerts.map((a: any) => (
              <tr key={a.id} style={{ opacity: a.is_read ? 0.6 : 1 }}><td className="tiny">{when(a.created_at)}</td>
                <td><Badge kind={a.level === "warning" ? "warn" : "info"}>{a.level === "warning" ? "⚠ warning" : "ℹ info"}</Badge></td>
                <td className="tiny muted">{a.kind}</td><td>{a.message}</td></tr>))}
            </tbody></table>)}
      </div>
    </Page>
  );
}
