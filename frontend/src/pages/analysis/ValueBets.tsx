import { Fragment, useState } from "react";
import { Link } from "react-router-dom";
import { num, pct, signedPct, when } from "../../api";
import { Badge, ErrorBox, ExplainButton, ExportButton, GateList, GradeBadge, Loading, Meter, NoBet, Page, QualBadge, Tabs, useApi } from "../../components/ui";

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
        <thead><tr><th>Event</th><th>Selection</th><th className="num">Odds</th><th className="num">Implied</th><th className="num">Model</th>
          <th className="num">Adjusted</th><th className="num">Conservative</th><th className="num">EV</th><th className="num">Cons. EV <span className="muted">(range)</span></th><th>Evidence</th><th>Data quality</th><th>Risk</th><th>Confidence</th><th>Status</th><th /></tr></thead>
        <tbody>{items.map((p) => (<Fragment key={p.id}>
          <tr>
            <td><Link to={`/research/${p.event_id}`}><b>{p.event_label}</b></Link><div className="tiny muted">{p.sport} · {p.league} · {when(p.start_time)}</div></td>
            <td>{p.selection_label}{(p.reasons?.notes || []).some((n: string) => n.startsWith("UNVALIDATED")) && <div><Badge kind="warn">unvalidated</Badge></div>}</td>
            <td className="num">{num(p.odds)}</td><td className="num">{pct(p.implied_prob)}</td><td className="num">{pct(p.model_prob)}</td>
            <td className="num">{pct(p.adjusted_prob)}</td><td className="num">{p.conservative_prob == null ? "—" : pct(p.conservative_prob)}</td>
            <td className={`num ${p.ev > 0 ? "pos" : "neg"}`}>{signedPct(p.ev)}</td>
            <td className="num"><span className={p.ev_conservative > 0 ? "pos" : "neg"}>{p.ev_conservative == null ? "—" : signedPct(p.ev_conservative)}</span>
              <div className="muted"><EvRange p={p} /></div></td>
            <td><GradeBadge grade={p.reasons?.evidence_grade} /></td>
            <td><Meter value={p.data_quality} /></td><td><Meter value={p.risk_score} /></td><td><Meter value={p.confidence} /></td>
            <td><QualBadge qualified={p.qualified} />
              {showStatus && !p.qualified && <div className="tiny muted" style={{ maxWidth: 280 }}>{p.reasons?.reasons?.[0]}</div>}
              {p.reasons?.gates && <div><button className="btn small" style={{ marginTop: 4 }} onClick={() => setOpen(open === p.id ? null : p.id)}>{open === p.id ? "Hide gates" : "7 gates"}</button></div>}</td>
            <td><ExplainButton id={p.id} /></td>
          </tr>
          {open === p.id && <tr><td colSpan={15}><GateList gates={p.reasons?.gates} />
            {p.reasons?.grade_notes?.length > 0 && <div className="tiny muted">{p.reasons.grade_notes.join(" ")}</div>}</td></tr>}
        </Fragment>))}
        </tbody>
      </table>
      <div className="tiny muted" style={{ marginTop: 10 }}>Conservative = lower end of the uncertainty interval (lower 95% bound of the model weight, lowest fair price across de-vig methods); ranking uses it. Evidence grade counts evidence (validated weight, value surviving the uncertainty, fresh price, other bookmakers' consensus, a validated paper record), never the size of the probability. Risk: higher = riskier. A positive raw model EV alone never qualifies a bet; the Final Decision agent can still send a selection to manual review.</div>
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
    <Page title="Value Bets" sub="Selections whose estimated probability beats AdmiralBet's price after the market blend, ranked by the EV at the conservative probability (expected log growth at full Kelly)."
      actions={<ExportButton dataset="value_bets" />}>
      <Tabs value={tab} onChange={setTab} tabs={[["qualified", "Qualified"], ["singles", "Best singles"], ["value", "Best value"], ["all", "All evaluated (with reasons)"]]} />
      {tab === "singles" && <div className="sub" style={{ marginBottom: 10 }}>The strongest qualified selection per event (one per match), ranked by conservative EV.</div>}
      {tab === "value" && <div className="sub" style={{ marginBottom: 10 }}>All qualified selections, ranked by conservative EV. Higher EV usually comes with higher odds and more variance.</div>}
      <ErrorBox error={error} />
      {loading ? <Loading /> : items.length === 0 ? <NoBet /> : <Table items={items} showStatus={tab === "all"} />}
    </Page>
  );
}
