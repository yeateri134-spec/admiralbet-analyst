import { useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { api, num, signedPct, when } from "../../api";
import { FeedBanner, PriceBadge } from "../../components/Feed";
import { Badge, Empty, ErrorBox, Loading, Meter, Page, Section, useApi } from "../../components/ui";

function Saved() {
  const { data, reload } = useApi<any[]>("/saved");
  if (!data) return null;
  return (
    <Section title={<>Saved research <span className="tiny muted">· {data.length}</span></>}>
      {!data.length ? <Empty>Nothing saved yet. Use “☆ Save” on a match to keep it here.</Empty> : (
        <table><tbody>{data.map((s) => (
          <tr key={s.id}><td><Badge>{s.kind}</Badge></td>
            <td>{s.kind === "match" && s.ref_id ? <Link to={`/research/${s.ref_id}`}>{s.title}</Link> : s.title}</td>
            <td className="tiny muted">{when(s.created_at)}</td>
            <td className="num"><button className="btn small" onClick={async () => { await api(`/saved/${s.id}`, { method: "DELETE" }); reload(); }}>Remove</button></td></tr>))}
        </tbody></table>)}
    </Section>
  );
}

export default function MatchResearch() {
  const [hours, setHours] = useState(72);
  const [sport, setSport] = useState("all");
  const [q, setQ] = useState("");
  const { data, error } = useApi<any[]>(`/matches?hours=${hours}`, [hours]);
  const { data: feed } = useApi("/feed");
  const nav = useNavigate();
  const ql = q.trim().toLowerCase();
  const rows = (data || []).filter((m) => (sport === "all" || m.sport === sport)
    && (!ql || `${m.home} ${m.away} ${m.league || ""}`.toLowerCase().includes(ql)));
  return (
    <Page title="Match Research" sub="Upcoming matches found automatically or imported by you. Open one for the model, the market consensus, line movement and data sources."
      actions={<>
        <input placeholder="Filter team, player, league" value={q} onChange={(e) => setQ(e.target.value)} />
        <select value={sport} onChange={(e) => setSport(e.target.value)}>
          <option value="all">All sports</option><option value="football">Football</option>
          <option value="tennis">Tennis</option><option value="basketball">Basketball</option></select>
        <select value={hours} onChange={(e) => setHours(+e.target.value)}>
          <option value={24}>Next 24h</option><option value={72}>Next 72h</option><option value={168}>Next 7 days</option></select>
      </>}>
      <ErrorBox error={error} />
      {feed && feed.state !== "CONFIRMED" && <FeedBanner feed={feed} link />}
      {!data ? <Loading /> : rows.length === 0 ? (
        <div className="card">
          <b>No matching upcoming matches.</b>
          <div className="muted" style={{ marginTop: 6 }}>The match list is refreshed automatically (football, a few days before each round). You can also import the odds you see on admiralbet.rs in <Link to="/odds">Odds Intelligence</Link>. No matches are invented.</div>
        </div>
      ) : (
        <div className="card table-wrap">
          <table>
            <thead><tr><th>Start</th><th>Sport</th><th>Competition</th><th>Event</th><th>AdmiralBet</th>
              <th>Status</th><th>Confidence</th><th>Data quality</th><th>Best selection</th></tr></thead>
            <tbody>{rows.map((m) => (
              <tr key={m.id} className="clickable" onClick={() => nav(`/research/${m.id}`)}>
                <td className="tiny">{when(m.start_time)}</td><td style={{ textTransform: "capitalize" }}>{m.sport.replace("_", " ")}</td>
                <td className="muted">{m.league || "—"}</td><td><b>{m.home}</b> – <b>{m.away}</b></td>
                <td><PriceBadge status={m.price_status} />{m.n_odds > 0 && <div className="tiny muted">{m.n_odds} prices</div>}</td>
                <td>{!m.analysed ? <Badge>{m.reference ? "reference analysis" : m.mapped ? "no priced market" : "not analysed / skipped"}</Badge>
                  : m.n_qualified ? <Badge kind="good">{m.n_qualified} qualified</Badge> : <Badge>no value</Badge>}</td>
                <td><Meter value={m.confidence} /></td><td><Meter value={m.data_quality} /></td>
                <td className="tiny">{m.best ? <>{m.best.label} @ {num(m.best.odds)} <span className={m.best.ev > 0 ? "pos" : "neg"}>EV {signedPct(m.best.ev)}</span></> : "—"}</td>
              </tr>))}
            </tbody>
          </table>
        </div>
      )}
      <Saved />
    </Page>
  );
}
