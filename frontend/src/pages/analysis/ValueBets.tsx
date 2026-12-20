import { useState } from "react";
import { Link } from "react-router-dom";
import { num, pct, signedPct, when } from "../../api";
import { Badge, ErrorBox, ExplainButton, ExportButton, Loading, Meter, NoBet, Page, QualBadge, Tabs, useApi } from "../../components/ui";

function Table({ items, showStatus }: { items: any[]; showStatus?: boolean }) {
  return (
    <div className="card table-wrap">
      <table>
        <thead><tr><th>Event</th><th>Selection</th><th className="num">Odds</th><th className="num">Implied</th><th className="num">Model</th>
          <th className="num">Adjusted</th><th className="num">EV</th><th>Value</th><th>Data quality</th><th>Risk</th><th>Confidence</th><th>Status</th><th /></tr></thead>
        <tbody>{items.map((p) => (
          <tr key={p.id}>
            <td><Link to={`/research/${p.event_id}`}><b>{p.event_label}</b></Link><div className="tiny muted">{p.sport} · {p.league} · {when(p.start_time)}</div></td>
            <td>{p.selection_label}{(p.reasons?.notes || []).some((n: string) => n.startsWith("UNVALIDATED")) && <div><Badge kind="warn">unvalidated</Badge></div>}</td>
            <td className="num">{num(p.odds)}</td><td className="num">{pct(p.implied_prob)}</td><td className="num">{pct(p.model_prob)}</td>
            <td className="num">{pct(p.adjusted_prob)}</td><td className={`num ${p.ev > 0 ? "pos" : "neg"}`}>{signedPct(p.ev)}</td>
            <td><Meter value={p.value_score} /></td><td><Meter value={p.data_quality} /></td><td><Meter value={p.risk_score} /></td><td><Meter value={p.confidence} /></td>
            <td><QualBadge qualified={p.qualified} />
              {showStatus && !p.qualified && <div className="tiny muted" style={{ maxWidth: 280 }}>{p.reasons?.reasons?.[0]}</div>}</td>
            <td><ExplainButton id={p.id} /></td>
          </tr>))}
        </tbody>
      </table>
      <div className="tiny muted" style={{ marginTop: 10 }}>Risk: higher = riskier. A positive raw model EV alone never qualifies a bet; the Final Decision agent can still send a selection to manual review.</div>
    </div>
  );
}

export default function ValueBets() {
  const [tab, setTab] = useState("qualified");
  const { data: q, error } = useApi(`/value-bets?qualified_only=${tab !== "all"}`, [tab === "all"]);
  const { data: views } = useApi("/value/views");
  const items: any[] = tab === "singles" ? views?.best_singles || [] : tab === "value" ? views?.best_value || [] : q?.items || [];
  const loading = (tab === "singles" || tab === "value") ? !views : !q;
  return (
    <Page title="Value Bets" sub="Selections whose estimated probability beats AdmiralBet's price after the market blend, ranked by EV × confidence × data quality."
      actions={<ExportButton dataset="value_bets" />}>
      <Tabs value={tab} onChange={setTab} tabs={[["qualified", "Qualified"], ["singles", "Best singles"], ["value", "Best value"], ["all", "All evaluated (with reasons)"]]} />
      {tab === "singles" && <div className="sub" style={{ marginBottom: 10 }}>The strongest qualified selection per event (one per match), ranked by value score.</div>}
      {tab === "value" && <div className="sub" style={{ marginBottom: 10 }}>Qualified selections with the highest estimated EV. Higher EV usually comes with higher odds and more variance.</div>}
      <ErrorBox error={error} />
      {loading ? <Loading /> : items.length === 0 ? <NoBet /> : <Table items={items} showStatus={tab === "all"} />}
    </Page>
  );
}
