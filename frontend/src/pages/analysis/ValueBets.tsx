import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { num, pct, signedPct, when } from "../../api";
import { Badge, Empty, ErrorBox, ExplainButton, ExportButton, GateList, GradeBadge, Loading, Meter, NoBet, Page, QualBadge, Section, Tabs, useApi } from "../../components/ui";

function EvRange({ p }: { p: any }) {
  const iv = p.reasons?.uncertainty?.ev_interval;
  if (!iv) return <span className="muted">—</span>;
  return <span className="tiny">{signedPct(iv[0])} … {signedPct(iv[1])}</span>;
}

function Table({ items, showStatus }: { items: any[]; showStatus?: boolean }) {
  const [open, setOpen] = useState<number | null>(null);
  return (
    <div className="card table-wrap">
      <table>
        <thead><tr><th>Event</th><th>Selection</th><th className="num">Odds <span className="muted">(implied)</span></th><th className="num">Model</th>
          <th className="num">Adjusted <span className="muted">(low end)</span></th><th className="num">EV</th><th className="num">Cons. EV <span className="muted">(range)</span></th><th>Evidence</th><th>Scores (0–100)</th><th>Status</th></tr></thead>
        <tbody>{items.map((p) => (<Fragment key={p.id}>
          <tr>
            <td><Link to={`/research/${p.event_id}`}><b>{p.event_label}</b></Link><div className="tiny muted">{p.league} · {when(p.start_time)}</div></td>
            <td>{p.selection_label}{(p.reasons?.notes || []).some((n: string) => n.startsWith("UNVALIDATED")) && <div><Badge kind="warn">unvalidated</Badge></div>}</td>
            <td className="num">{num(p.odds)}<div className="tiny muted">{pct(p.implied_prob)}</div></td><td className="num">{pct(p.model_prob)}</td>
            <td className="num">{pct(p.adjusted_prob)}<div className="tiny muted">{p.conservative_prob == null ? "—" : pct(p.conservative_prob)}</div></td>
            <td className={`num ${p.ev > 0 ? "pos" : "neg"}`}>{signedPct(p.ev)}</td>
            <td className="num"><span className={p.ev_conservative > 0 ? "pos" : "neg"}>{p.ev_conservative == null ? "—" : signedPct(p.ev_conservative)}</span>
              <div className="muted"><EvRange p={p} /></div></td>
            <td><GradeBadge grade={p.reasons?.evidence_grade} /></td>
            <td><div className="scores tiny"><span className="muted">Data</span><Meter value={p.data_quality} /><span className="muted">Risk</span><Meter value={p.risk_score} />
              <span className="muted">Confidence</span><Meter value={p.confidence} /></div></td>
            <td><QualBadge qualified={p.qualified} />
              {showStatus && !p.qualified && <div className="tiny muted" style={{ maxWidth: 240 }}>{p.reasons?.reasons?.[0]}</div>}
              <div className="row" style={{ gap: 6, marginTop: 4 }}>
                {p.reasons?.gates && <button className="btn small" onClick={() => setOpen(open === p.id ? null : p.id)}>{open === p.id ? "Hide gates" : "7 gates"}</button>}
                <ExplainButton id={p.id} /></div></td>
          </tr>
          {open === p.id && <tr><td colSpan={10}><GateList gates={p.reasons?.gates} />
            {p.reasons?.grade_notes?.length > 0 && <div className="tiny muted">{p.reasons.grade_notes.join(" ")}</div>}</td></tr>}
        </Fragment>))}
        </tbody>
      </table>
      <div className="tiny muted" style={{ marginTop: 10 }}>Low end (conservative) = lower end of the uncertainty interval (lower 95% bound of the model weight, lowest fair price across de-vig methods); ranking uses it. Evidence grade counts evidence (validated weight, value surviving the uncertainty, fresh price, other bookmakers' consensus, a validated paper record), never the size of the probability. Risk: higher = riskier. A positive raw model EV alone never qualifies a bet; the Final Decision agent can still send a selection to manual review.</div>
    </div>
  );
}

const NAME: Record<string, string> = { "1": "Home win", X: "Draw", "2": "Away win" };

/** From which AdmiralBet price the paper rule would look at a selection. A price to compare, not a tip. */
function Watch() {
  const { data, error } = useApi<any[]>("/matches?hours=168");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const rows = data.filter((m) => m.reference?.rows?.some((r: any) => r.watch_from_odds));
  return (<Section title={<>Prices to compare on AdmiralBet <span className="tiny muted">· {rows.length} matches</span></>}>
    <div className="banner warn">⚠ Not a recommendation. A price above these odds was better than the closing price on average in past matches, but a profit is not proven. The app records such prices only on paper.</div>
    {!rows.length ? <Empty>No match with prices of at least 3 other bookmakers.</Empty> : (<div className="table-wrap"><table>
      <thead><tr><th>Match</th>{["1", "X", "2"].map((k) => <th key={k} className="num">{NAME[k]}: fair odds / worth a look from</th>)}</tr></thead>
      <tbody>{rows.map((m) => (<tr key={m.id}><td><Link to={`/research/${m.id}`}><b>{m.home} – {m.away}</b></Link><div className="tiny muted">{m.league} · {when(m.start_time)}</div></td>
        {["1", "X", "2"].map((k) => { const r = m.reference.rows.find((x: any) => x.selection === k); return <td key={k} className="num">{r?.watch_from_odds ? <><span className="muted">{num(r.consensus_fair_odds)}</span> / <b>{num(r.watch_from_odds)}</b></> : "—"}</td>; })}</tr>))}</tbody></table></div>)}
  </Section>);
}

export default function ValueBets() {
  const [tab, setTab] = useState("qualified");
  const { data: q, error } = useApi(`/value-bets?qualified_only=${tab !== "all"}`, [tab === "all"]);
  const { data: views } = useApi("/value/views");
  const items: any[] = tab === "singles" ? views?.best_singles || [] : tab === "value" ? views?.best_value || [] : q?.items || [];
  const loading = (tab === "singles" || tab === "value") ? !views : !q;
  return (
    <Page title="Value Research" sub="Selections whose estimated probability beats AdmiralBet's price after the market blend, ranked by the EV at the conservative probability (expected log growth at full Kelly)."
      actions={<ExportButton dataset="value_bets" />}>
      <Tabs value={tab} onChange={setTab} tabs={[["qualified", "Qualified"], ["singles", "Best singles"], ["value", "Best value"], ["all", "All evaluated (with reasons)"], ["watch", "Prices to compare"]]} />
      {tab === "singles" && <div className="sub" style={{ marginBottom: 10 }}>The strongest qualified selection per event (one per match), ranked by conservative EV.</div>}
      {tab === "value" && <div className="sub" style={{ marginBottom: 10 }}>All qualified selections, ranked by conservative EV. Higher EV usually comes with higher odds and more variance.</div>}
      <ErrorBox error={error} />
      {tab === "watch" ? <Watch /> : loading ? <Loading /> : items.length === 0 ? <NoBet /> : <Table items={items} showStatus={tab === "all"} />}
    </Page>
  );
}
