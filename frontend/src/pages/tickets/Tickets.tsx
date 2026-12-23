import { useState } from "react";
import { num, pct, post, signedPct, when } from "../../api";
import { Link } from "react-router-dom";
import { Badge, Empty, ErrorBox, ExplainButton, ExportButton, GradeBadge, Loading, Meter, Page, PdfButton, Section, useApi } from "../../components/ui";

const CATS: [string, string, string][] = [
  ["best_singles", "Best singles", "One selection per event: the strongest qualified selection of each match. Singles avoid compounding the margin."],
  ["best_value", "Best value", "All qualified selections as singles, ranked by EV at the conservative probability. Higher EV usually means higher odds and more variance."],
  ["conservative", "Conservative", "Lower risk. Only well-supported selections; singles preferred, at most 2 legs."],
  ["balanced", "Balanced", "Quality value bets, moderate total risk, dependence controlled (one leg per event, no shared team)."],
  ["research", "Research", "Experimental combinations to measure, never to play: the legs have no proven value over the market. No stake is suggested."],
  ["check", "Check your own", "The market's probability of a combination you choose, also for several selections of one match."],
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

const LEG_STATUS: Record<string, string> = { validated: "proven weight next to the price", not_significant: "no proven value over the market", backtest_only: "good on old matches only, not proven", no_interval: "tested without an interval", no_evidence: "not tested" };
const CORR: Record<string, "good" | "warn" | "bad" | ""> = { none: "good", low: "good", medium: "warn", high: "bad", "not measured": "bad" };
const PRICE: Record<string, "good" | "warn" | "bad"> = { VERIFIED: "good", MANUAL: "warn" };
const RELATION: Record<string, string> = { same_league_same_day: "same league, same day", cross_league_same_day: "different leagues, same day",
  same_league_near_days: "same league, 1 to 7 days apart", cross_league_near_days: "different leagues, 1 to 7 days apart" };
const range = (r: number[] | null | undefined, f = pct) => (r ? `${f(r[0])} to ${f(r[1])}` : "—");

/** Every selection in numbers: model next to market, price, value, uncertainty, movement. */
function LegTable({ legs }: { legs: any[] }) {
  return (<div className="table-wrap" style={{ marginTop: 10 }}><table>
    <thead><tr><th>Selection</th><th className="num">Model</th><th className="num">Market</th><th className="num">Fair odds</th><th className="num">AdmiralBet odds</th><th className="num">EV</th><th className="num">Conservative EV</th>
      <th className="num">Data quality</th><th className="num">Uncertainty</th><th className="num">Price movement</th></tr></thead>
    <tbody>{legs.map((l, i) => { const r = l.reference; return (<tr key={i}>
      <td><b>{l.selection_label}</b><div className="tiny muted">{l.event}</div></td>
      <td className="num">{pct(l.model_prob)}<div className="tiny muted">used {pct(l.adjusted_prob)}</div></td>
      <td className="num">{r ? pct(r.prob) : pct(l.fair_market_prob)}<div className="tiny muted">{r ? `${r.books} bookmakers, ${r.age_hours == null ? "age unknown" : `${Math.round(r.age_hours)} h old`}` : "AdmiralBet only"}</div></td>
      <td className="num">{num(r ? r.fair_odds : l.fair_odds)}</td>
      <td className="num"><b>{num(l.odds)}</b><div className="tiny">{l.price ? <Badge kind={PRICE[l.price.status] ?? "bad"}>{l.price.status}</Badge> : <span className="muted">origin not recorded</span>}{l.price?.seen_at && <div className="muted">{when(l.price.seen_at)}</div>}</div></td>
      <td className={`num ${l.ev > 0 ? "pos" : "neg"}`}>{signedPct(l.ev)}</td>
      <td className={`num ${l.ev_conservative > 0 ? "pos" : "neg"}`}>{l.ev_conservative == null ? "—" : signedPct(l.ev_conservative)}</td>
      <td className="num">{Math.round(l.data_quality)}</td>
      <td className="num tiny">{range(l.prob_interval)}</td>
      <td className="num">{l.odds_movement_pct == null ? "—" : `${l.odds_movement_pct > 0 ? "+" : ""}${num(l.odds_movement_pct, 1)}%`}</td></tr>); })}</tbody></table></div>);
}

/** The measured dependence behind the joint probability, pair by pair. */
function Dependence({ deps, legs }: { deps: any[]; legs: any[] }) {
  if (!deps?.length || deps[0].phi_ci95 === undefined) return null;        // tickets stored before 0.5.2
  const pairs = legs.flatMap((_, i) => legs.slice(i + 1).map((__, j) => [i, i + 1 + j]));
  return (<details style={{ marginBottom: 8 }}><summary>Dependence between the selections ({deps.length} {deps.length === 1 ? "pair" : "pairs"}, all measured)</summary>
    <div className="table-wrap"><table style={{ marginTop: 6 }}><thead><tr><th>Pair</th><th>Relation</th><th className="num">Measured correlation</th><th className="num">95% interval</th><th className="num">Used</th><th className="num">Pairs of matches</th></tr></thead>
      <tbody>{deps.map((d, i) => (<tr key={i}><td className="tiny">{legs[pairs[i][0]].event} + {legs[pairs[i][1]].event}</td><td className="tiny">{RELATION[d.relation] || d.relation}</td><td className="num">{d.phi_measured?.toFixed(4)}</td>
        <td className="num">{d.phi_ci95 && `${d.phi_ci95[0].toFixed(4)} to ${d.phi_ci95[1].toFixed(4)}`}</td><td className="num">{d.phi.toFixed(4)}</td><td className="num">{d.n_pairs?.toLocaleString("en") ?? "—"}</td></tr>))}</tbody></table></div></details>);
}

/** Evidence, dependence, simulation and the weakest leg of one ticket. */
function Analysis({ a, legs }: { a: any; legs: number }) {
  if (!a) return null;
  const q = a.quality, s = a.simulation, sc = a.simulation_conservative;
  return (<>
    {q && <div className="card" style={{ marginBottom: 8 }}>
      {q.verdict && <div className={q.complete ? "" : "neg"} style={{ marginBottom: 4 }}><b>{q.verdict}</b></div>}
      <div className="row" style={{ justifyContent: "space-between" }}><b>Evidence points: {Math.round(q.total)} of 100</b><span className="tiny muted">Weakest part: {q.weakest} ({Math.round(q.weakest_score)})</span></div>
      <table style={{ marginTop: 6 }}><tbody>{q.components.map((c: any) => (<tr key={c.key}><td>{c.title}</td><td><Meter value={c.score} /></td><td className="tiny muted">weight {Math.round(c.weight * 100)}%</td><td className="tiny">{c.why}</td></tr>))}</tbody></table>
      <div className="tiny muted" style={{ marginTop: 6 }}>{q.note}</div>
    </div>}
    <div className="kpis" style={{ marginBottom: 8 }}>
      <div className="kpi" title={a.market_basis}><div className="l">Market probability</div><div className="v">{a.market_prob == null ? "—" : pct(a.market_prob)}</div></div>
      <div className="kpi" title={a.market_basis}><div className="l">EV against the market</div><div className={`v ${a.market_ev > 0 ? "pos" : "neg"}`}>{a.market_ev == null ? "—" : signedPct(a.market_ev)}</div></div>
      {legs > 1 && <div className="kpi"><div className="l">If independent</div><div className="v">{pct(a.product_if_independent)}</div></div>}
      {legs > 1 && a.correlation_risk && <div className="kpi"><div className="l">Correlation risk</div><div className="v"><Badge kind={CORR[a.correlation_risk] ?? ""}>{a.correlation_risk}</Badge></div></div>}
      {a.model_range && <div className="kpi" title="Every selection at the lower and at the upper end of its own uncertainty interval"><div className="l">Range of the model</div><div className="v" style={{ fontSize: 15 }}>{range(a.model_range)}</div></div>}
      {a.dependence_range && <div className="kpi" title="Both ends of the 95% interval of the measured correlations; the lower end is used"><div className="l">Range of the dependence</div><div className="v" style={{ fontSize: 15 }}>{range(a.dependence_range)}</div></div>}
    </div>
    {a.market_basis && <div className="tiny muted" style={{ marginBottom: 6 }}>Market = {a.market_basis}.</div>}
    {a.weakest_leg && legs > 1 && <div className="tiny" style={{ marginBottom: 6 }}><b>Weakest selection:</b> {a.weakest_leg.event}, {a.weakest_leg.selection} @ {num(a.weakest_leg.odds)} (conservative EV {signedPct(a.weakest_leg.ev_conservative)})</div>}
    {s && <details style={{ marginBottom: 8 }}><summary>Simulation: ticket or single bets ({s.n.toLocaleString()} runs)</summary>
      <table style={{ marginTop: 6 }}><thead><tr><th>Per unit staked</th><th className="num">Expected return</th><th className="num">Chance of a loss</th><th className="num">Chance to lose it all</th><th className="num">Spread</th></tr></thead><tbody>
        {([["This ticket", s.ticket], ["The same selections as equal singles", s.singles], ...(sc ? [["This ticket, conservative probability", sc.ticket]] : [])] as [string, any][]).map(([k, x]) => (
          <tr key={k}><td>{k}</td><td className={`num ${x.expected_return > 0 ? "pos" : "neg"}`}>{signedPct(x.expected_return)}</td><td className="num">{pct(x.p_loss)}</td><td className="num">{pct(x.p_lose_everything)}</td><td className="num">{num(x.std)}</td></tr>))}</tbody></table>
      <div className="tiny muted" style={{ marginTop: 6 }}>All legs win in {pct(s.p_all)} of the runs{a.simulation_check && (a.simulation_check.agrees ? ", in agreement with the calculated probability" : <b className="neg">, which does NOT agree with the calculated probability</b>)}. Number of winning legs: {s.winning_legs.map((x: number, i: number) => `${i}: ${pct(x)}`).join(" · ")}.
        {" "}{s.series.bets} such bets at {s.series.stake_pct}% of the bankroll each: chance of an overall loss {pct(s.series.p_overall_loss)}, result between {signedPct(s.series.result_p5)} and {signedPct(s.series.result_p95)} in 90% of the runs.
        {s.series.stress && <> If the bets of a week win and lose together: chance of an overall loss {pct(s.series.stress.p_overall_loss)}, result between {signedPct(s.series.stress.result_p5)} and {signedPct(s.series.stress.result_p95)}.</>} {s.series.note}</div></details>}
  </>);
}

function TicketCard({ t, onChange, research }: { t: any; onChange: () => void; research?: boolean }) {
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
          {research && <Badge kind="bad">EXPERIMENTAL</Badge>}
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
      {t.risks.stake_label && !research && <div className="banner warn tiny" style={{ marginTop: 8 }}>⚠ {t.risks.stake_label}</div>}
      <LegTable legs={t.legs} />
      <div className="legs">{t.legs.map((l: any, i: number) => (
        <div key={i} className="leg">
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div><b>{l.event}</b> <span className="tiny muted">· {l.league} · {when(l.start_time)}</span></div>
            <div><b>{l.selection_label}</b> @ <b>{num(l.odds)}</b></div>
          </div>
          <div className="tiny" style={{ marginTop: 4 }}>
            {l.evidence_grade && <><GradeBadge grade={l.evidence_grade} />{" "}</>}AdmiralBet price {pct(l.implied_prob)}, without margin {pct(l.fair_market_prob)}{l.devig_method ? ` (${l.devig_method})` : ""}{l.conservative_prob != null ? ` · conservative probability ${pct(l.conservative_prob)}` : ""}{l.ev_interval ? ` · EV range ${signedPct(l.ev_interval[0])} to ${signedPct(l.ev_interval[1])}` : ""} · confidence {Math.round(l.confidence)}
          </div>
          <div className="tiny" style={{ marginTop: 4 }}>
            {l.validation_status && <><Badge kind={l.validation_status === "validated" ? "good" : "warn"}>{LEG_STATUS[l.validation_status] || l.validation_status}</Badge>{" "}</>}
            CLV is known only after the closing price.</div>
          {((l.for || []).length > 0 || (l.against || []).length > 0) && <div className="grid g2" style={{ marginTop: 6 }}>
            <div className="tiny"><b className="pos">For</b><ul className="plain">{(l.for || []).length ? l.for.map((r: string) => <li key={r}>{r}</li>) : <li className="muted">nothing</li>}</ul></div>
            <div className="tiny"><b className="neg">Against</b><ul className="plain">{(l.against || []).length ? l.against.map((r: string) => <li key={r}>{r}</li>) : <li className="muted">nothing recorded</li>}</ul></div></div>}
          <div className="tiny muted" style={{ marginTop: 4 }}>{l.rationale}</div>
          {l.risks?.length > 0 && <details><summary>Leg limitations ({l.risks.length})</summary><ul className="plain tiny muted">{l.risks.map((r: string) => <li key={r}>{r}</li>)}</ul></details>}
        </div>))}
      </div>
      <Analysis a={t.risks.analysis} legs={t.legs.length} />
      <Dependence deps={t.risks.dependence} legs={t.legs} />
      {(t.risks.why || []).length > 0 && <div className="banner info" style={{ marginBottom: 8 }}><div><b>Why this ticket</b><ul className="plain">{t.risks.why.map((r: string) => <li key={r}>{r}</li>)}</ul></div></div>}
      {t.risks.stake_basis && <div className="tiny" style={{ marginBottom: 6 }}><b>Stake basis:</b> {t.risks.stake_basis}</div>}
      {t.risks.exposure && !research && <div className="tiny muted" style={{ marginBottom: 6 }}><b>Exposure</b> ({t.risks.exposure.unit}): {[
        ...Object.entries(t.risks.exposure.events || {}).map(([k, v]) => `${k} ${v}%`),
        ...Object.entries(t.risks.exposure.leagues || {}).map(([k, v]) => `league ${k} ${v}%`),
        ...Object.entries(t.risks.exposure.day || {}).map(([k, v]) => `day ${k} ${v}%`), ...(t.risks.exposure.open != null ? [`all open ${t.risks.exposure.open}%`] : [])].join(" · ")}</div>}
      {(t.risks.risks || []).length > 0 && <div className="banner warn" style={{ marginBottom: 8 }}><div><b>Risks &amp; weaknesses</b><ul className="plain">{t.risks.risks.map((r: string) => <li key={r}>{r}</li>)}</ul></div></div>}
      <div className="tiny muted">Probability method: {t.risks.prob_method}. {(t.risks.assumptions || []).join(" ")}</div>
      {t.status === "proposed" && !research && (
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

const PROFILE_LABEL: Record<string, string> = { conservative: "Conservative", balanced: "Balanced", research: "Research (experimental)", higher_risk: "Higher risk (before 0.5.0)" };

const n1 = (x: any, f: (v: any) => string) => (x == null ? "—" : f(x));

function Alternatives({ rows, text }: { rows?: any[]; text?: Record<string, string> }) {
  if (!rows?.length) return null;
  return (<details style={{ marginTop: 6 }}><summary className="tiny">Compare the best rejected combinations ({rows.length})</summary><div className="table-wrap"><table>
    <thead><tr><th>Combination</th><th className="num">Total odds</th><th className="num">Model</th><th className="num">Market</th><th className="num">Conservative</th><th className="num">EV</th><th className="num">Conservative EV</th><th>Rejected because</th></tr></thead>
    <tbody>{rows.map((r, i) => (<tr key={i}><td className="tiny">{r.ticket}</td><td className="num">{n1(r.total_odds, num)}</td><td className="num">{n1(r.model_prob, pct)}</td><td className="num">{n1(r.market_prob, pct)}</td><td className="num">{n1(r.conservative_prob, pct)}</td>
      <td className="num">{n1(r.ev, signedPct)}</td><td className="num">{n1(r.ev_conservative, signedPct)}</td><td className="tiny">{text?.[r.reason] || r.reason}{r.detail && <div className="muted">{r.detail}</div>}</td></tr>))}</tbody></table></div></details>);
}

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
          <Alternatives rows={p.alternatives} text={report.reason_text} />
        </div>))}</div>
    </Section>);
}

const LEG_MARKETS: [string, string, string, number | null][] = [["Home win", "1X2", "1", null], ["Draw", "1X2", "X", null], ["Away win", "1X2", "2", null], ["Home or draw", "DC", "1X", null], ["Home or away", "DC", "12", null], ["Draw or away", "DC", "X2", null],
  ["Over 1.5", "OU", "O", 1.5], ["Under 1.5", "OU", "U", 1.5], ["Over 2.5", "OU", "O", 2.5], ["Under 2.5", "OU", "U", 2.5], ["Over 3.5", "OU", "O", 3.5], ["Under 3.5", "OU", "U", 3.5], ["Both teams score", "BTTS", "Y", null], ["Not both teams score", "BTTS", "N", null]];

/** The user's own combination against the market. It informs; it never turns into a recommendation. */
function CheckOwn() {
  const { data: ev, error } = useApi<any[]>("/matches?hours=168");
  const [legs, setLegs] = useState<any[]>([{ event_id: "", m: 0, odds: "" }]);
  const [res, setRes] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const set = (i: number, k: string, v: any) => { setRes(null); setLegs(legs.map((l, j) => (j === i ? { ...l, [k]: v } : l))); };
  const ready = legs.every((l) => l.event_id && Number(String(l.odds).replace(",", ".")) > 1);
  const run = async () => {
    setErr(null); setRes(null);
    try {
      setRes(await post("/tickets/check", { selections: legs.map((l) => ({ event_id: +l.event_id, market: LEG_MARKETS[l.m][1], selection: LEG_MARKETS[l.m][2], line: LEG_MARKETS[l.m][3], odds: Number(String(l.odds).replace(",", ".")) })) }));
    } catch (e: any) { setErr(e.message); }
  };
  if (error) return <ErrorBox error={error} />;
  if (!ev) return <Loading />;
  if (!ev.length) return <Section title="Your combination"><Empty>No match is stored for the next 7 days.</Empty></Section>;
  return (<Section title="Your combination">
    {legs.map((l, i) => (<div key={i} className="row" style={{ marginBottom: 8 }}>
      <select aria-label={`Match ${i + 1}`} value={l.event_id} onChange={(e) => set(i, "event_id", e.target.value)} style={{ minWidth: 260 }}><option value="">match…</option>{ev.map((e) => <option key={e.id} value={e.id}>{e.home} – {e.away} ({when(e.start_time)})</option>)}</select>
      <select aria-label={`Selection ${i + 1}`} value={l.m} onChange={(e) => set(i, "m", +e.target.value)}>{LEG_MARKETS.map((m, j) => <option key={m[0]} value={j}>{m[0]}</option>)}</select>
      <input aria-label={`AdmiralBet odds ${i + 1}`} placeholder="AdmiralBet odds" value={l.odds} onChange={(e) => set(i, "odds", e.target.value)} style={{ width: 130 }} />
      {legs.length > 1 && <button className="btn small" onClick={() => { setRes(null); setLegs(legs.filter((_, j) => j !== i)); }}>Remove</button>}</div>))}
    <div className="row">{legs.length < 8 && <button className="btn" onClick={() => { setRes(null); setLegs([...legs, { event_id: legs[legs.length - 1].event_id, m: 0, odds: "" }]); }}>Add selection</button>}
      <button className="btn primary" disabled={!ready} onClick={run}>Check</button></div>
    <ErrorBox error={err} />
    {res && <div style={{ marginTop: 12 }}>
      <div className={`banner ${res.refused.length ? "bad" : res.ev_against_market > 0 ? "info" : "warn"}`}><div><b>{res.status}</b>{res.refused.length > 0 && <ul className="plain">{res.refused.map((r: string) => <li key={r}>{r}</li>)}</ul>}
        {res.bounds_note && <div>{res.bounds_note}</div>}
        {res.notes.length > 0 && <ul className="plain tiny">{res.notes.map((r: string) => <li key={r}>{r}</li>)}</ul>}</div></div>
      {!res.refused.length && <div className="ticket"><div className="kpis">
        <div className="kpi"><div className="l">Total odds</div><div className="v">{num(res.total_odds)}</div></div>
        <div className="kpi"><div className="l">Market probability</div><div className="v">{pct(res.market_prob)}</div></div>
        <div className="kpi"><div className="l">If independent</div><div className="v">{pct(res.product_if_independent)}</div></div>
        <div className="kpi"><div className="l">Fair odds</div><div className="v">{num(res.fair_odds)}</div></div>
        <div className="kpi"><div className="l">EV against the market</div><div className={`v ${res.ev_against_market > 0 ? "pos" : "neg"}`}>{signedPct(res.ev_against_market)}</div></div></div></div>}
      <table style={{ marginTop: 8 }}><thead><tr><th>Selection</th><th className="num">Odds</th><th className="num">Market probability</th><th className="num">Model</th><th>Market probability from</th></tr></thead><tbody>{res.legs.map((l: any, i: number) => (
        <tr key={i}><td>{l.event}: {l.label}</td><td className="num">{num(l.odds)}</td><td className="num">{l.market_prob == null ? "—" : pct(l.market_prob)}</td><td className="num">{l.model_prob == null ? "—" : pct(l.model_prob)}</td><td className="tiny">{l.market_prob_basis || "—"}</td></tr>))}</tbody></table>
      <div className="tiny muted" style={{ marginTop: 8 }}>{res.weakest_leg && `Weakest selection: ${res.weakest_leg.event}, ${res.weakest_leg.label} (${signedPct(res.weakest_leg.ev_against_market)}). `}{res.note}</div></div>}
  </Section>);
}

export default function Tickets() {
  const { data, error, reload } = useApi("/tickets");
  const { data: views } = useApi("/value/views");
  const [cat, setCat] = useState("conservative");
  if (error) return <ErrorBox error={error} />;
  if (!data || !views) return <Loading />;
  const all: Record<string, any[]> = { ...data.tickets, best_singles: views.best_singles, best_value: views.best_value };
  const list = (all[cat] || []) as any[];
  const none = !["best_singles", "best_value", "conservative", "balanced"].some((k) => all[k]?.length);
  const research = cat === "research";
  const singles = cat === "best_singles" || cat === "best_value";
  return (
    <Page title="Ticket Intelligence" sub="Tickets from the latest analysis run, built only from qualified selections with dependence control (one leg per event, no shared team, measured correlations), ranked by growth at the conservative probability, within exposure limits. Review and confirm manually."
      actions={<><ExportButton dataset="tickets" /><PdfButton runId={data.run_id > 0 ? data.run_id : null} /></>}>
      {data.risk.warnings.map((w: string) => <div key={w} className="banner warn">⚠ {w}</div>)}
      <div className="tabs">{CATS.map(([k, label]) => (
        <div key={k} className={`tab ${cat === k ? "active" : ""}`} onClick={() => setCat(k)}>{label}{k !== "check" && ` (${(all[k] || []).length})`}</div>))}</div>
      <div className="sub" style={{ marginBottom: 12 }}>{CATS.find((c) => c[0] === cat)![2]}</div>
      {cat === "check" ? <CheckOwn /> : research ? (<>
        <div className="banner bad">⚠ <b>{data.labels.research}</b></div>
        {list.length === 0 ? <div className="card muted">{data.research?.message || "The latest run built no experimental combination."}</div>
          : <div className="grid">{list.map((t) => <TicketCard key={t.id} t={t} onChange={reload} research />)}</div>}</>)
        : list.length === 0 ? (<div className="card nobet"><div className="big">NO QUALIFIED TICKET</div>
          <div className="why">{none ? (data.message && !/^NO QUALIFIED/.test(data.message) ? data.message : "No selection met every requirement, so there is nothing to combine. Not playing is the correct decision.")
            : `No ticket meets the limits of the ${CATS.find((c) => c[0] === cat)![1]} mode. Nothing is forced.`}</div></div>)
          : <div className="grid">{list.map((t) => singles ? <SingleCard key={t.id} p={t} /> : <TicketCard key={t.id} t={t} onChange={reload} />)}</div>}
      {cat !== "check" && (research ? <Alternatives rows={data.research?.alternatives} text={data.report?.reason_text} /> : <RejectionReport report={data.report} />)}
    </Page>
  );
}
