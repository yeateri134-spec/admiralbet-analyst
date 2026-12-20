import { useState } from "react";
import { Link } from "react-router-dom";
import { num, pct, post, signedPct, when } from "../../api";
import ImportOdds from "../../components/ImportOdds";
import { Badge, Empty, ErrorBox, Loading, Page, Section, Tabs, Tile, useApi } from "../../components/ui";

function Intel({ hours }: { hours: number }) {
  const { data, error } = useApi(`/odds/intel?hours=${hours}`, [hours]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const s = data.summary;
  return (<>
    <div className="grid g4">
      <Tile label="Events with AdmiralBet prices" value={s.events} />
      <Tile label="Average AdmiralBet margin" small={s.avg_margin == null} value={s.avg_margin == null ? "Insufficient Data" : pct(s.avg_margin, 2)}
        hint={`${s.markets_with_margin} complete markets (all outcomes priced)`} />
      <Tile label="Events with reference consensus" value={s.with_reference} hint="The Odds API (Data Providers); never shown as AdmiralBet odds" />
    </div>
    {!data.events.length ? <Section title="Markets" style={{ marginTop: 14 }}><Empty>No upcoming events with AdmiralBet prices. Use the Import tab.</Empty></Section> :
      data.events.map((e: any) => (
        <Section key={e.id} style={{ marginTop: 14 }} title={<><Link to={`/research/${e.id}`}>{e.label}</Link> <span className="tiny muted">· {e.sport} · {e.league || "—"} · {when(e.start_time)}</span></>}
          actions={e.reference ? <span className="tiny muted">reference: {e.reference.length} book(s), collected {when(e.reference_collected_at)}</span> : <span className="tiny muted">no reference consensus</span>}>
          <div className="table-wrap"><table>
            <thead><tr><th>Market</th><th>Selection</th><th className="num">Opening</th><th className="num">Current</th><th className="num">Move</th><th className="num">Snapshots</th>
              <th className="num">Market margin</th><th className="num">Reference fair odds</th><th className="num">EV vs reference</th></tr></thead>
            <tbody>{e.markets.flatMap((m: any) => m.selections.map((d: any, i: number) => (
              <tr key={`${m.market}${m.line}${d.selection}`}>
                <td className="tiny">{i === 0 ? `${m.market}${m.line != null ? " " + m.line : ""}` : ""}</td><td>{d.selection_label}</td>
                <td className="num">{num(d.opening)}</td><td className="num">{num(d.current)}</td>
                <td className="num">{d.movement_pct === 0 ? "0%" : <Badge kind={Math.abs(d.movement_pct) >= 5 ? "warn" : ""}>{d.movement_pct > 0 ? "+" : ""}{d.movement_pct}%</Badge>}</td>
                <td className="num">{d.n}</td>
                <td className="num tiny">{i === 0 ? (m.margin == null ? "—" : pct(m.margin, 2)) : ""}</td>
                <td className="num">{d.reference_fair_odds ? num(d.reference_fair_odds) : "—"}</td>
                <td className={`num ${d.ev_vs_reference > 0 ? "pos" : d.ev_vs_reference < 0 ? "neg" : ""}`}>{d.ev_vs_reference != null ? signedPct(d.ev_vs_reference) : "—"}</td>
              </tr>)))}</tbody></table></div>
        </Section>))}
    <div className="tiny muted" style={{ marginTop: 10 }}>Margin = sum of implied probabilities − 1 for markets where every outcome is priced. EV vs reference compares the AdmiralBet price with the de-vigged consensus of other bookmakers; it is a cross-check, not a probability model.</div>
  </>);
}

function Moves() {
  const { data, error, reload } = useApi("/odds-monitor");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return (<>
    <div className="banner info">ℹ {data.note}</div>
    <Section title="Significant line movements (≥5%)" actions={<button className="btn small" onClick={async () => { await post("/alerts/read"); reload(); }}>Mark alerts read</button>}>
      {data.moves.length === 0 ? <Empty>No significant moves among upcoming events. Movement needs at least two snapshots (import again later, or periodic refresh).</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Event</th><th>Market</th><th>Selection</th><th className="num">Opening</th><th className="num">Previous</th><th className="num">Current</th><th className="num">Last step</th><th className="num">Since open</th></tr></thead>
          <tbody>{data.moves.map((m: any, i: number) => (
            <tr key={i}><td><Link to={`/research/${m.event_id}`}>{m.event}</Link></td><td>{m.market}{m.line != null ? ` ${m.line}` : ""}</td><td>{m.selection}</td>
              <td className="num">{num(m.opening)}</td><td className="num">{num(m.previous)}</td><td className="num">{num(m.current)}</td>
              <td className="num">{m.last_step_pct > 0 ? "+" : ""}{m.last_step_pct}%</td>
              <td className="num"><Badge kind="warn">{m.since_open_pct > 0 ? "▲ +" : "▼ "}{m.since_open_pct}%</Badge></td></tr>))}
          </tbody></table></div>)}
    </Section>
    <Section title="Alerts">
      {data.alerts.length === 0 ? <Empty>No alerts.</Empty> : (
        <table><thead><tr><th>Time</th><th>Level</th><th>Kind</th><th>Message</th></tr></thead>
          <tbody>{data.alerts.map((a: any) => (
            <tr key={a.id} style={{ opacity: a.is_read ? 0.6 : 1 }}><td className="tiny">{when(a.created_at)}</td>
              <td><Badge kind={a.level === "warning" ? "warn" : "info"}>{a.level === "warning" ? "⚠ warning" : "ℹ info"}</Badge></td>
              <td className="tiny muted">{a.kind}</td><td>{a.message}</td></tr>))}
          </tbody></table>)}
    </Section>
  </>);
}

export default function OddsIntel() {
  const [tab, setTab] = useState("intel");
  const [hours, setHours] = useState(72);
  return (
    <Page title="Odds Intelligence" sub="AdmiralBet prices, margins, line movement and a cross-check against other bookmakers' consensus."
      actions={tab === "intel" ? <select value={hours} onChange={(e) => setHours(+e.target.value)}>
        <option value={24}>Next 24h</option><option value={72}>Next 72h</option><option value={168}>Next 7 days</option></select> : undefined}>
      <Tabs value={tab} onChange={setTab} tabs={[["intel", "Markets & margins"], ["moves", "Movements & alerts"], ["import", "Import AdmiralBet odds"]]} />
      {tab === "intel" ? <Intel hours={hours} /> : tab === "moves" ? <Moves /> : <ImportOdds />}
    </Page>
  );
}
