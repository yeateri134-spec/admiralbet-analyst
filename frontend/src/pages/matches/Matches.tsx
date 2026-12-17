import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { num, signedPct, when } from "../../api";
import { Badge, ErrorBox, Loading, Meter, Page, useApi } from "../../components/ui";

export default function Matches() {
  const [hours, setHours] = useState(72);
  const [sport, setSport] = useState("all");
  const { data, error } = useApi<any[]>(`/matches?hours=${hours}`, [hours]);
  const nav = useNavigate();
  const rows = (data || []).filter((m) => sport === "all" || m.sport === sport);
  return (
    <Page title="Today's Matches" sub="AdmiralBet events in the window (imported or fetched). Click a row for the full analysis."
      actions={<>
        <select value={sport} onChange={(e) => setSport(e.target.value)}>
          <option value="all">All sports</option><option value="football">Football</option>
          <option value="tennis">Tennis</option><option value="basketball">Basketball</option></select>
        <select value={hours} onChange={(e) => setHours(+e.target.value)}>
          <option value={24}>Next 24h</option><option value={72}>Next 72h</option><option value={168}>Next 7 days</option></select>
      </>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : rows.length === 0 ? (
        <div className="card">
          <b>No upcoming AdmiralBet events stored.</b>
          <div className="muted" style={{ marginTop: 6 }}>Import the odds you see on admiralbet.rs in <Link to="/settings">Settings → Import odds</Link>
            {" "}(the automatic AdmiralBet web source is not verified yet). No events are invented.</div>
        </div>
      ) : (
        <div className="card table-wrap">
          <table>
            <thead><tr><th>Kick-off</th><th>Sport</th><th>Competition</th><th>Event</th><th className="num">Odds</th>
              <th>Status</th><th>Confidence</th><th>Data quality</th><th>Best selection</th></tr></thead>
            <tbody>{rows.map((m) => (
              <tr key={m.id} className="clickable" onClick={() => nav(`/matches/${m.id}`)}>
                <td className="tiny">{when(m.start_time)}</td><td style={{ textTransform: "capitalize" }}>{m.sport}</td>
                <td className="muted">{m.league || "—"}</td><td><b>{m.home}</b> – <b>{m.away}</b></td>
                <td className="num">{m.n_odds}</td>
                <td>{!m.analysed ? <Badge>{m.mapped ? "no priced market" : "not analysed / skipped"}</Badge>
                  : m.n_qualified ? <Badge kind="good">{m.n_qualified} qualified</Badge> : <Badge>no value</Badge>}</td>
                <td><Meter value={m.confidence} /></td><td><Meter value={m.data_quality} /></td>
                <td className="tiny">{m.best ? <>{m.best.label} @ {num(m.best.odds)} <span className={m.best.ev > 0 ? "pos" : "neg"}>EV {signedPct(m.best.ev)}</span></> : "—"}</td>
              </tr>))}
            </tbody>
          </table>
        </div>
      )}
    </Page>
  );
}
