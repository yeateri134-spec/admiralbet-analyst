import { useState } from "react";
import { num, pct, post, signedPct, when } from "../../api";
import { Badge, ErrorBox, Loading, NoBet, Page, useApi } from "../../components/ui";

const CATS: [string, string, string][] = [
  ["conservative", "Conservative", "Lower risk. Only well-supported selections; singles preferred, at most 2 legs."],
  ["balanced", "Balanced", "Quality value bets, moderate total risk, correlation controlled (one leg per event)."],
  ["higher_risk", "Higher risk", "Higher total odds, still statistically justified. Legs are never added just to raise the odds."],
];

function TicketCard({ t, onChange }: { t: any; onChange: () => void }) {
  const [msg, setMsg] = useState<string | null>(null);
  const decide = async (d: string) => {
    const r = await post(`/tickets/${t.id}/decision`, { decision: d });
    setMsg(r.note);
    onChange();
  };
  return (
    <div className="ticket">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div className="row"><b>{t.legs.length === 1 ? "Single" : `${t.legs.length}-leg ticket`}</b>
          {t.status !== "proposed" && <Badge kind={t.status === "accepted_by_user" ? "good" : ""}>{t.status.replace(/_/g, " ")}</Badge>}
          {t.result && <Badge kind={t.result === "won" ? "good" : "bad"}>{t.result}</Badge>}</div>
        <div className="tiny muted">#{t.id}</div>
      </div>
      <div className="kpis" style={{ marginTop: 10 }}>
        <div className="kpi"><div className="l">Total odds</div><div className="v">{num(t.total_odds)}</div></div>
        <div className="kpi"><div className="l">Est. win probability</div><div className="v">{pct(t.est_prob)}</div></div>
        <div className="kpi"><div className="l">Est. EV</div><div className={`v ${t.est_ev > 0 ? "pos" : "neg"}`}>{signedPct(t.est_ev)}</div></div>
        <div className="kpi"><div className="l">Pessimistic EV</div><div className={`v ${t.risks.pessimistic_ev >= 0 ? "pos" : "neg"}`}>{signedPct(t.risks.pessimistic_ev)}</div></div>
        <div className="kpi"><div className="l">Suggested stake</div><div className="v">{t.suggested_stake == null ? "—" : num(t.suggested_stake)}</div></div>
      </div>
      <div className="legs">{t.legs.map((l: any, i: number) => (
        <div key={i} className="leg">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div><b>{l.event}</b> <span className="tiny muted">· {l.league} · {when(l.start_time)}</span></div>
            <div><b>{l.selection_label}</b> @ <b>{num(l.odds)}</b></div>
          </div>
          <div className="tiny" style={{ marginTop: 4 }}>
            Model {pct(l.model_prob)} · adjusted {pct(l.adjusted_prob)} · AdmiralBet implied {pct(l.implied_prob)} · fair {pct(l.fair_market_prob)} · EV {signedPct(l.ev)} · confidence {Math.round(l.confidence)} · data {Math.round(l.data_quality)}
          </div>
          <div className="tiny muted" style={{ marginTop: 4 }}>{l.rationale}</div>
          {l.risks?.length > 0 && <details><summary>Leg limitations ({l.risks.length})</summary><ul className="plain tiny muted">{l.risks.map((r: string) => <li key={r}>{r}</li>)}</ul></details>}
        </div>))}
      </div>
      {(t.risks.risks || []).length > 0 && <div className="banner warn" style={{ marginBottom: 8 }}><div><b>Risks &amp; weaknesses</b><ul className="plain">{t.risks.risks.map((r: string) => <li key={r}>{r}</li>)}</ul></div></div>}
      <div className="tiny muted">Probability method: {t.risks.prob_method}. {(t.risks.assumptions || []).join(" ")}</div>
      {t.status === "proposed" && (
        <div className="row" style={{ marginTop: 10 }}>
          <button className="btn" onClick={() => decide("accepted_by_user")}>I'll play it (record)</button>
          <button className="btn" onClick={() => decide("rejected_by_user")}>Reject</button>
          <span className="tiny muted">The system never places bets — you place it yourself on AdmiralBet.</span>
        </div>)}
      {msg && <div className="tiny muted" style={{ marginTop: 6 }}>{msg}</div>}
    </div>
  );
}

export default function Tickets() {
  const { data, error, reload } = useApi("/tickets");
  const [cat, setCat] = useState("conservative");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const list = data.tickets[cat] as any[];
  const none = !Object.values(data.tickets).some((l: any) => l.length);
  return (
    <Page title="Ticket Builder" sub="Tickets from the latest analysis run. Review and confirm manually.">
      {data.risk.warnings.map((w: string) => <div key={w} className="banner warn">⚠ {w}</div>)}
      {none ? <NoBet why={data.message && data.message !== "NO QUALIFIED BETS TODAY." ? data.message : undefined} /> : (
        <>
          <div className="tabs">{CATS.map(([k, label]) => (
            <div key={k} className={`tab ${cat === k ? "active" : ""}`} onClick={() => setCat(k)}>{label} ({data.tickets[k].length})</div>))}</div>
          <div className="sub" style={{ marginBottom: 12 }}>{CATS.find((c) => c[0] === cat)![2]}</div>
          {list.length === 0 ? <div className="card muted">No ticket meets the {cat.replace("_", " ")} profile's limits today. That is a valid outcome — nothing is forced.</div>
            : <div className="grid">{list.map((t) => <TicketCard key={t.id} t={t} onChange={reload} />)}</div>}
        </>)}
    </Page>
  );
}
