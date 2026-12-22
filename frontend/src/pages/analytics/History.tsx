import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { num, pct, signedPct, when } from "../../api";
import { Badge, Empty, ErrorBox, ExplainButton, ExportButton, Loading, Page, QualBadge, Section, Tabs, useApi } from "../../components/ui";

const p1 = (x: any) => (x == null ? "—" : `${(x * 100).toFixed(1)}%`);
const NAME: Record<string, string> = { "1": "Home win", X: "Draw", "2": "Away win" };
const GOALS: Record<string, string> = { "BTTS Y null": "Both teams score", "OU O 1.5": "Over 1.5", "OU U 1.5": "Under 1.5", "OU O 3.5": "Over 3.5", "OU U 3.5": "Under 3.5", "BTTS N null": "Not both score" };

export function GoalMarkets({ g }: { g: any }) {
  if (!g) return <div className="tiny muted">Goal markets need prices of other bookmakers for 1X2 and over/under 2.5.</div>;
  return (<div className="grid g2">
    <table><thead><tr><th>Goal market</th><th className="num">Probability</th><th className="num">Fair odds</th></tr></thead><tbody>{g.markets.map((m: any) => (
      <tr key={`${m.market}${m.selection}${m.line}`}><td>{GOALS[`${m.market} ${m.selection} ${m.line}`] || `${m.market} ${m.selection} ${m.line ?? ""}`}</td><td className="num">{p1(m.prob)}</td><td className="num">{num(m.fair_odds)}</td></tr>))}</tbody></table>
    <div><table><thead><tr><th>Most likely scores</th><th className="num">Probability</th><th className="num">Fair odds</th></tr></thead><tbody>{g.scores.map((x: any) => (
      <tr key={x.score}><td>{x.score}</td><td className="num">{p1(x.prob)}</td><td className="num">{num(x.fair_odds, 1)}</td></tr>))}</tbody></table>
      <div className="tiny muted" style={{ marginTop: 6 }}>Expected goals implied by the market: {num(g.home_goals)} – {num(g.away_goals)}. Derived from the prices of other bookmakers, so this is the market's view, not an advantage over it.</div></div></div>);
}

/** The forecast of every coming match: model, market and expected close side by side. */
function Coming() {
  const { data, error } = useApi<any[]>("/matches?hours=168");
  const [open, setOpen] = useState<number | null>(null);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const rows = data.filter((m) => m.reference?.rows?.length);
  return (<Section title={<>Coming matches <span className="tiny muted">· {rows.length} with a forecast</span></>}>
    {!rows.length ? <Empty>No forecast yet. It appears after the first analysis of the coming matches.</Empty> : (<div className="table-wrap"><table>
      <thead><tr><th>Match</th><th>Outcome</th><th className="num">Model</th><th className="num">Market</th><th className="num">Difference</th><th className="num">Fair odds (market)</th><th className="num">Expected close</th><th /></tr></thead>
      <tbody>{rows.map((m) => (<Fragment key={m.id}>{m.reference.rows.map((r: any, i: number) => (<tr key={r.selection}>
        {i === 0 && <td rowSpan={m.reference.rows.length}><Link to={`/research/${m.id}`}><b>{m.home} – {m.away}</b></Link><div className="tiny muted">{m.league} · {when(m.start_time)}</div></td>}
        <td>{NAME[r.selection] || r.selection}</td><td className="num">{p1(r.model_prob)}</td><td className="num">{p1(r.consensus_prob)}</td>
        <td className="num">{r.model_minus_consensus == null ? "—" : `${r.model_minus_consensus > 0 ? "+" : r.model_minus_consensus < 0 ? "−" : ""}${Math.abs(r.model_minus_consensus * 100).toFixed(1)}`}</td>
        <td className="num">{num(r.consensus_fair_odds)}</td><td className="num muted">{p1(m.reference.expected_close?.probs?.[r.selection])}</td>
        {i === 0 && <td rowSpan={m.reference.rows.length}><button className="btn small" onClick={() => setOpen(open === m.id ? null : m.id)}>{open === m.id ? "Hide" : "Goals"}</button></td>}</tr>))}
        {open === m.id && <tr><td colSpan={8}><GoalMarkets g={m.reference.goal_markets} /></td></tr>}</Fragment>))}</tbody></table></div>)}
    <div className="tiny muted" style={{ marginTop: 8 }}>Market = other bookmakers without their margin. The difference is in percentage points. In past matches the closing price confirmed only 3 to 4% of such a difference, so it is not a reason to bet.</div>
  </Section>);
}

function Evaluated() {
  const [status, setStatus] = useState("all");
  const [q, setQ] = useState(false);
  const { data, error } = useApi<any[]>(`/predictions?status=${status}&qualified_only=${q}`, [status, q]);
  const rows = data || [];
  return (
    <Section title="Selections with an AdmiralBet price"
      actions={<>
        <select value={status} onChange={(e) => setStatus(e.target.value)}><option value="all">Open + settled</option><option value="open">Open</option><option value="settled">Settled</option></select>
        <label className="row tiny"><input type="checkbox" checked={q} onChange={(e) => setQ(e.target.checked)} /> qualified only</label>
        <ExportButton dataset="predictions" />
      </>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : rows.length === 0 ? <div className="muted">No selection was evaluated yet. That needs an AdmiralBet price: import one in Market Movement or connect the feed.</div> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Start</th><th>Match</th><th>Selection</th><th className="num">Odds</th>
            <th className="num">Model</th><th className="num">Adjusted</th><th className="num">EV</th><th>Status</th><th className="num">Closing</th><th>Result</th><th>Model version</th><th /></tr></thead>
          <tbody>{rows.map((p) => (
            <tr key={p.id}><td className="tiny">{when(p.start_time)}</td>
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
    </Section>
  );
}

export default function Predictions() {
  const [tab, setTab] = useState("coming");
  return (
    <Page title="Football Predictions" sub="The model's probability for every coming match next to the market, and every selection that was checked against an AdmiralBet price. Stored predictions are never changed afterwards.">
      <Tabs value={tab} onChange={setTab} tabs={[["coming", "Coming matches"], ["evaluated", "Checked selections and results"]]} />
      {tab === "coming" ? <Coming /> : <Evaluated />}
    </Page>
  );
}
