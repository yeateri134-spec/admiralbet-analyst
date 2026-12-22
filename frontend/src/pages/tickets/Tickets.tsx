import { useState } from "react";
import { num, pct, post, signedPct, when } from "../../api";
import { Link } from "react-router-dom";
import { Badge, ErrorBox, ExplainButton, ExportButton, GradeBadge, Loading, NoBet, Page, PdfButton, Section, useApi } from "../../components/ui";

const CATS: [string, string, string][] = [
  ["best_singles", "Best singles", "One selection per event: the strongest qualified selection of each match. Singles avoid compounding the margin."],
  ["best_value", "Best value", "All qualified selections as singles, ranked by EV at the conservative probability. Higher EV usually means higher odds and more variance."],
  ["conservative", "Conservative", "Lower risk. Only well-supported selections; singles preferred, at most 2 legs."],
  ["balanced", "Balanced", "Quality value bets, moderate total risk, dependence controlled (one leg per event, no shared team)."],
  ["higher_risk", "Higher risk", "Higher total odds, still statistically justified. A leg is kept only if it raises the conservative growth, never just the odds."],
];

function RecordBet({ ticketId, odds, onDone }: { ticketId?: number; odds: number; onDone: () => void }) {
  const [stake, setStake] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const save = async () => {
    try {
      const r = await post("/bets", { ticket_id: ticketId ?? null, stake: Number(stake), total_odds: odds });
      setMsg(r.warnings?.length ? `Recorded with warnings: ${r.warnings.join(" ")}` : "Recorded as a real bet (Performance Center → Real).");
      onDone();
    } catch (e: any) { setMsg(e.message); }
  };
  return (<span className="row tiny" style={{ gap: 6 }}>
    <input type="number" min="0" step="0.5" placeholder="stake you placed" value={stake} onChange={(e) => setStake(e.target.value)} style={{ width: 130 }} />
    <button className="btn small" disabled={!(Number(stake) > 0)} onClick={save}>Record real bet</button>{msg && <span className="muted">{msg}</span>}</span>);
}

function SingleCard({ p }: { p: any }) {
  return (
    <div className="ticket">
      <div className="row" style={{ justifyContent: "space-between" }}>
        <div><b><Link to={`/research/${p.event_id}`}>{p.event_label}</Link></b> <span className="tiny muted">· {p.league} · {when(p.start_time)}</span></div>
        <div><b>{p.selection_label}</b> @ <b>{num(p.odds)}</b></div>
      </div>
      <div className="kpis" style={{ marginTop: 10 }}>
        <div className="kpi"><div className="l">Est. probability</div><div className="v">{pct(p.adjusted_prob)}</div></div>
        <div className="kpi"><div className="l">AdmiralBet implied</div><div className="v">{pct(p.implied_prob)}</div></div>
        <div className="kpi"><div className="l">Conservative prob.</div><div className="v">{p.conservative_prob == null ? "—" : pct(p.conservative_prob)}</div></div>
        <div className="kpi"><div className="l">Est. EV</div><div className={`v ${p.ev > 0 ? "pos" : "neg"}`}>{signedPct(p.ev)}</div></div>
        <div className="kpi"><div className="l">Conservative EV</div><div className={`v ${p.ev_conservative > 0 ? "pos" : "neg"}`}>{p.ev_conservative == null ? "—" : signedPct(p.ev_conservative)}</div></div>
        <div className="kpi"><div className="l">Evidence</div><div className="v"><GradeBadge grade={p.reasons?.evidence_grade} /></div></div>
        <div className="kpi"><div className="l">Confidence</div><div className="v">{Math.round(p.confidence)}</div></div>
        <div className="kpi"><div className="l">Data quality</div><div className="v">{Math.round(p.data_quality)}</div></div>
      </div>
      <div className="tiny muted" style={{ marginTop: 6 }}>{p.reasons?.rationale}</div>
      <div className="row" style={{ marginTop: 10 }}><ExplainButton id={p.id} label="Why this selection?" />
        <RecordBet odds={p.odds} onDone={() => undefined} /></div>
    </div>
  );
}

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
        {t.risks.pessimistic_prob != null && <div className="kpi"><div className="l">Conservative win prob.</div><div className="v">{pct(t.risks.pessimistic_prob)}</div></div>}
        <div className="kpi"><div className="l">Est. EV</div><div className={`v ${t.est_ev > 0 ? "pos" : "neg"}`}>{signedPct(t.est_ev)}</div></div>
        <div className="kpi"><div className="l">Conservative EV</div><div className={`v ${t.risks.pessimistic_ev >= 0 ? "pos" : "neg"}`}>{signedPct(t.risks.pessimistic_ev)}</div></div>
        <div className="kpi"><div className="l">Suggested stake</div><div className="v">{t.suggested_stake == null ? "—" : t.suggested_stake === 0 ? "none" : num(t.suggested_stake)}</div></div>
      </div>
      {t.risks.stake_label && <div className="banner warn tiny" style={{ marginTop: 8 }}>⚠ {t.risks.stake_label}</div>}
      <div className="legs">{t.legs.map((l: any, i: number) => (
        <div key={i} className="leg">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div><b>{l.event}</b> <span className="tiny muted">· {l.league} · {when(l.start_time)}</span></div>
            <div><b>{l.selection_label}</b> @ <b>{num(l.odds)}</b></div>
          </div>
          <div className="tiny" style={{ marginTop: 4 }}>
            {l.evidence_grade && <><GradeBadge grade={l.evidence_grade} />{" "}</>}Model {pct(l.model_prob)} · adjusted {pct(l.adjusted_prob)}{l.conservative_prob != null ? ` · conservative ${pct(l.conservative_prob)}` : ""} · AdmiralBet implied {pct(l.implied_prob)} · fair {pct(l.fair_market_prob)}{l.fair_odds != null ? ` (fair odds ${num(l.fair_odds)}${l.devig_method ? `, ${l.devig_method}` : ""})` : ""} · EV {signedPct(l.ev)}{l.ev_interval ? ` (range ${signedPct(l.ev_interval[0])} … ${signedPct(l.ev_interval[1])})` : ""} · confidence {Math.round(l.confidence)} · data {Math.round(l.data_quality)}
          </div>
          <div className="tiny muted" style={{ marginTop: 4 }}>{l.rationale}</div>
          {l.risks?.length > 0 && <details><summary>Leg limitations ({l.risks.length})</summary><ul className="plain tiny muted">{l.risks.map((r: string) => <li key={r}>{r}</li>)}</ul></details>}
        </div>))}
      </div>
      {(t.risks.why || []).length > 0 && <div className="banner info" style={{ marginBottom: 8 }}><div><b>Why this ticket</b><ul className="plain">{t.risks.why.map((r: string) => <li key={r}>{r}</li>)}</ul></div></div>}
      {t.risks.stake_basis && <div className="tiny" style={{ marginBottom: 6 }}><b>Stake basis:</b> {t.risks.stake_basis}</div>}
      {t.risks.exposure && <div className="tiny muted" style={{ marginBottom: 6 }}><b>Exposure</b> ({t.risks.exposure.unit}): {[
        ...Object.entries(t.risks.exposure.events || {}).map(([k, v]) => `${k} ${v}%`),
        ...Object.entries(t.risks.exposure.leagues || {}).map(([k, v]) => `league ${k} ${v}%`),
        ...Object.entries(t.risks.exposure.day || {}).map(([k, v]) => `day ${k} ${v}%`), ...(t.risks.exposure.open != null ? [`all open ${t.risks.exposure.open}%`] : [])].join(" · ")}</div>}
      {(t.risks.risks || []).length > 0 && <div className="banner warn" style={{ marginBottom: 8 }}><div><b>Risks &amp; weaknesses</b><ul className="plain">{t.risks.risks.map((r: string) => <li key={r}>{r}</li>)}</ul></div></div>}
      <div className="tiny muted">Probability method: {t.risks.prob_method}. {(t.risks.assumptions || []).join(" ")}</div>
      {t.status === "proposed" && (
        <div className="row" style={{ marginTop: 10 }}>
          <button className="btn" onClick={() => decide("accepted_by_user")}>I'll play it (record)</button>
          <button className="btn" onClick={() => decide("rejected_by_user")}>Reject</button>
          <span className="tiny muted">The system never places bets — you place it yourself on AdmiralBet.</span>
        </div>)}
      {t.status === "accepted_by_user" && <div style={{ marginTop: 10 }}><RecordBet ticketId={t.id} odds={t.total_odds} onDone={onChange} /></div>}
      {msg && <div className="tiny muted" style={{ marginTop: 6 }}>{msg}</div>}
    </div>
  );
}

const PROFILE_LABEL: Record<string, string> = { conservative: "Conservative", balanced: "Balanced", higher_risk: "Higher risk" };

/** Why combinations were NOT built into tickets in the latest run (ticket optimizer report). */
function RejectionReport({ report }: { report: any }) {
  if (!report || !(report.pool || []).length) return null;   // nothing was qualified: NO BET says it all
  const profiles = Object.entries(report.profiles || {}) as [string, any][];
  return (
    <Section title="Why other combinations were rejected">
      <div className="tiny muted" style={{ marginBottom: 8 }}>
        Limits: per event {report.caps?.max_stake_pct_per_event}% · per league {report.caps?.max_league_exposure_pct}% · per match day {report.caps?.max_daily_exposure_pct}% · all days {report.caps?.max_open_exposure_pct ?? "—"}% of the bankroll (summed stake suggestions, open tickets of earlier runs included{report.open_before?.tickets ? `: ${report.open_before.tickets} open, ${report.open_before.stake_pct}%` : ""}) · an event in at most {report.caps?.max_tickets_per_event} tickets · at most {report.caps?.max_legs_per_league} legs of one league per ticket.
      </div>
      {(report.rejected_pairs || []).length > 0 && <details><summary className="tiny">Pairs of selections that may never be combined ({report.rejected_pairs.length})</summary>
        <ul className="plain tiny">{report.rejected_pairs.map((r: any, i: number) => <li key={i}><b>{r.legs.join(" + ")}</b> — {r.reason}</li>)}</ul></details>}
      <div className="grid">{profiles.map(([name, p]) => (
        <div key={name} className="card">
          <b>{PROFILE_LABEL[name] || name}</b>
          <div className="tiny muted">{p.eligible_legs} eligible leg(s) · {p.considered} combination(s) considered · {p.passed_limits} passed the profile's limits · {p.accepted} ticket(s) built</div>
          {p.ineligible_legs?.length > 0 && <details><summary className="tiny">Legs not eligible for this profile ({p.ineligible_legs.length})</summary>
            <ul className="plain tiny muted">{p.ineligible_legs.map((x: string) => <li key={x}>{x}</li>)}</ul></details>}
          {Object.keys(p.rejected || {}).length === 0 ? <div className="tiny muted">No combination rejected.</div> :
            <ul className="plain tiny" style={{ marginTop: 6 }}>{Object.entries(p.rejected).sort((a: any, b: any) => b[1] - a[1]).map(([k, n]: any) => (
              <li key={k}><b>{n}×</b> {report.reason_text?.[k] || k}
                {(p.examples?.[k] || []).length > 0 && <ul className="plain muted">{p.examples[k].map((e: string) => <li key={e}>e.g. {e}</li>)}</ul>}</li>))}</ul>}
        </div>))}</div>
    </Section>);
}

export default function Tickets() {
  const { data, error, reload } = useApi("/tickets");
  const { data: views } = useApi("/value/views");
  const [cat, setCat] = useState("conservative");
  if (error) return <ErrorBox error={error} />;
  if (!data || !views) return <Loading />;
  const all: Record<string, any[]> = { ...data.tickets, best_singles: views.best_singles, best_value: views.best_value };
  const list = all[cat] as any[];
  const none = !Object.values(all).some((l: any) => l.length);
  const singles = cat === "best_singles" || cat === "best_value";
  return (
    <Page title="AI Ticket Builder" sub="Tickets from the latest analysis run, built only from qualified selections with dependence control (one leg per event, no shared team, measured correlations), ranked by growth at the conservative probability, within exposure limits. Review and confirm manually."
      actions={<><ExportButton dataset="tickets" /><PdfButton runId={data.run_id > 0 ? data.run_id : null} /></>}>
      {data.risk.warnings.map((w: string) => <div key={w} className="banner warn">⚠ {w}</div>)}
      {none ? <NoBet why={data.message && data.message !== "NO QUALIFIED BETS TODAY." ? data.message : undefined} /> : (
        <>
          <div className="tabs">{CATS.map(([k, label]) => (
            <div key={k} className={`tab ${cat === k ? "active" : ""}`} onClick={() => setCat(k)}>{label} ({all[k].length})</div>))}</div>
          <div className="sub" style={{ marginBottom: 12 }}>{CATS.find((c) => c[0] === cat)![2]}</div>
          {list.length === 0 ? <div className="card muted">No ticket meets the {cat.replace("_", " ")} profile's limits today. That is a valid outcome — nothing is forced.</div>
            : <div className="grid">{list.map((t) => singles ? <SingleCard key={t.id} p={t} /> : <TicketCard key={t.id} t={t} onChange={reload} />)}</div>}
        </>)}
      <RejectionReport report={data.report} />
    </Page>
  );
}
