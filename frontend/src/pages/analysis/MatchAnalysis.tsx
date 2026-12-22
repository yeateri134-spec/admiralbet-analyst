import { Link, useParams } from "react-router-dom";
import { num, pct, signedPct, when } from "../../api";
import { LineChart } from "../../components/Charts";
import { GoalMarkets } from "../analytics/History";
import { SignalParts } from "../football/Intelligence";
import { PriceBadge, ReferenceTable } from "../../components/Feed";
import { Badge, Empty, ErrorBox, ExplainButton, Loading, Meter, Page, QualBadge, SaveButton, Section, useApi } from "../../components/ui";

function Provenance({ eventId }: { eventId: number }) {
  const { data } = useApi<any[]>(`/data-points?event_id=${eventId}`, [eventId]);
  return (
    <Section title="Data provenance">
      {!data ? <Loading /> : !data.length ? <Empty>No external data points stored for this event (reference odds and injuries are fetched only when those providers are enabled in Data Providers).</Empty> : (
        <table><thead><tr><th>Kind</th><th>Source</th><th>Source time</th><th>Collected</th><th>Validation</th><th>Content</th></tr></thead>
          <tbody>{data.map((d) => (
            <tr key={d.id}><td>{d.kind.replace(/_/g, " ")}</td><td className="tiny">{d.source}{d.source_ref ? <div className="muted mono">{d.source_ref}</div> : null}</td>
              <td className="tiny">{when(d.source_ts)}</td><td className="tiny">{when(d.collected_at)}</td>
              <td><Badge kind={d.validation_status === "ok" ? "good" : "warn"}>{d.validation_status}</Badge>{d.validation_notes && <div className="tiny muted">{d.validation_notes}</div>}</td>
              <td><details><summary>view</summary><pre className="joblog mono" style={{ maxWidth: 420 }}>{JSON.stringify(d.payload, null, 1)}</pre></details></td></tr>))}
          </tbody></table>)}
      <div className="tiny muted" style={{ marginTop: 8 }}>AdmiralBet prices come from your import (source and capture time are in the line-movement table). Each external data point is stored with its source, time and a content hash.</div>
    </Section>
  );
}

function Sources({ eventId }: { eventId: number }) {
  const { data, error } = useApi<any>(`/matches/${eventId}/sources`, [eventId]);
  if (error) return <ErrorBox error={error} />;
  if (data && !data.rows.length) return null;                      // the archive below says that no AdmiralBet price is stored
  return (
    <Section title="Sources: AdmiralBet vs reference consensus"
      actions={data ? <span className="tiny muted">{!data.reference ? "no prices of other bookmakers stored" : data.reference.collected_at ? `other bookmakers as of ${when(data.reference.collected_at)}` : "published market average"}</span> : undefined}>
      {!data ? <Loading /> : !data.rows.length ? <Empty>No AdmiralBet prices for this event.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Selection</th><th className="num">AdmiralBet odds</th><th>Seen</th><th>Import</th><th className="num">AdmiralBet fair</th>
            <th className="num">Reference</th><th className="num">Difference</th><th>Status</th></tr></thead>
          <tbody>{data.rows.map((r: any) => (
            <tr key={`${r.market}${r.line}${r.selection}`}><td>{r.label}</td><td className="num">{num(r.admiralbet_odds)}</td>
              <td className="tiny">{when(r.captured_at)}{r.last_seen_at !== r.captured_at ? <div className="muted">last seen {when(r.last_seen_at)}</div> : null}</td>
              <td className="tiny muted">{r.import_id ? `#${r.import_id}` : r.source}</td>
              <td className="num">{r.admiralbet_fair_prob != null ? pct(r.admiralbet_fair_prob) : "—"}</td>
              <td className="num">{r.reference_prob != null ? `${pct(r.reference_prob)} (${r.reference_books ? `${r.reference_books} books` : "average"})` : "—"}</td>
              <td className="num">{r.difference_pp != null ? signedPct(r.difference_pp) : "—"}</td>
              <td><Badge kind={r.status === "conflict" ? "bad" : r.status === "agree" ? "good" : ""}>{r.status}</Badge></td></tr>))}
          </tbody></table></div>)}
      {data && <div className="tiny muted" style={{ marginTop: 8 }}>{data.note} Conflict threshold: {pct(data.conflict_threshold_pp, 0)} points.</div>}
    </Section>);
}

/** Every kind of information about a football match, each with the evidence behind it. */
function Picture({ eventId }: { eventId: number }) {
  const { data, error } = useApi<any>(`/intel/events/${eventId}`, [eventId]);
  if (error) return <ErrorBox error={error} />;
  return <Section title="What is known about this match">{!data ? <Loading /> : <SignalParts o={data} />}</Section>;
}

const STEP: Record<string, "good" | "warn" | "info" | ""> = { DONE: "good", PARTLY: "warn", MISSING: "warn", NOTHING: "info", WAITING: "" };

/** The ten steps from the download to the performance record, each with the stored rows that prove it. */
function Trail({ eventId }: { eventId: number }) {
  const { data, error } = useApi<any>(`/matches/${eventId}/trail`, [eventId]);
  if (error) return <ErrorBox error={error} />;
  return (<Section title="Data trail">{!data ? <Loading /> : <div className="table-wrap"><table>
    <thead><tr><th /><th>Step</th><th>State</th><th>What is stored</th><th>When</th><th>Source</th><th>Stored rows</th></tr></thead>
    <tbody>{data.steps.map((s: any) => (<tr key={s.key}><td className="num muted">{s.n}</td><td>{s.title}</td><td><Badge kind={STEP[s.state]}>{s.state.toLowerCase()}</Badge></td>
      <td className="tiny">{s.text}</td><td className="tiny">{when(s.at)}</td><td className="tiny">{s.source ? s.source.replace(/_/g, " ") : "—"}</td><td className="tiny muted mono">{s.proof || "—"}</td></tr>))}</tbody></table></div>}
    <div className="tiny muted" style={{ marginTop: 8 }}>Nothing = the step ran and there was nothing to do, for example no qualified selection.</div></Section>);
}

/** Everything the archive knows about the prices: opening, now, closing, margin, and where each number came from. */
function Archive({ eventId }: { eventId: number }) {
  const { data, error } = useApi<any>(`/odds/archive/${eventId}`, [eventId]);
  if (error) return <ErrorBox error={error} />;
  const pc = (x: any) => (x == null ? "—" : `${(x * 100).toFixed(1)}%`);
  return (
    <Section title="Odds archive" actions={data ? <span className="tiny muted">{data.links.map((l: any) => l.provider).join(", ") || "imported by hand"}</span> : undefined}>
      {!data ? <Loading /> : <>
        {!data.markets.length ? <Empty>No AdmiralBet price has been stored for this match.</Empty> : data.markets.map((m: any) => (
          <div key={`${m.market}${m.line}`} style={{ marginBottom: 14 }}>
            <h3>{m.market}{m.line != null ? ` ${m.line}` : ""} · AdmiralBet</h3>
            <div className="table-wrap"><table>
              <thead><tr><th>Selection</th><th className="num">Opening</th><th className="num">Now</th><th className="num">Closing</th><th className="num">Low – high</th><th className="num">Changes</th><th>Last seen</th></tr></thead>
              <tbody>{m.selections.map((s: any) => (<tr key={s.selection}><td>{s.selection}</td><td className="num">{num(s.opening)}</td>
                <td className="num">{s.current == null ? <Badge kind="warn">withdrawn</Badge> : num(s.current)}</td><td className="num">{num(s.closing)}</td>
                <td className="num">{num(s.low)} – {num(s.high)}</td><td className="num">{s.changes}</td><td className="tiny">{when(s.last_seen_at)}<div className="muted">{s.points[s.points.length - 1].provider || "import"}</div></td></tr>))}</tbody></table></div>
            {Object.keys(m.stages).length > 0 && <div className="tiny muted" style={{ marginTop: 4 }}>{Object.entries(m.stages).map(([k, v]: any) => `${k}: margin ${pc(v.margin)}, without margin ${Object.entries(v.fair).map(([s, p]: any) => `${s} ${pc(p)}`).join(" / ")}`).join(" · ")}</div>}
          </div>))}
        {data.other_bookmakers.length > 0 && <details><summary>Other bookmakers ({new Set(data.other_bookmakers.map((r: any) => r.bookmaker)).size}), reference only</summary>
          <div className="table-wrap"><table><thead><tr><th>Bookmaker</th><th>Market</th><th className="num">Odds</th><th>Price as of</th><th>Source</th></tr></thead>
            <tbody>{data.other_bookmakers.map((r: any, i: number) => (<tr key={i}><td>{r.bookmaker.replace(/_/g, " ")}</td><td>{r.market} {r.selection}{r.line != null ? ` ${r.line}` : ""}</td><td className="num">{num(r.odds)}</td><td className="tiny">{when(r.last_seen_at)}</td><td className="tiny muted">{r.provider}</td></tr>))}</tbody></table></div></details>}
        <div className="tiny muted" style={{ marginTop: 8 }}>{data.note} Closing = last price seen within {data.closing_rule_minutes} minutes before the start.</div>
      </>}
    </Section>);
}

function KV({ obj }: { obj: Record<string, any> | null | undefined }) {
  if (!obj) return <span className="muted">—</span>;
  return (
    <table><tbody>{Object.entries(obj).map(([k, v]) => (
      <tr key={k}><td className="muted tiny">{k.replace(/_/g, " ")}</td>
        <td className="tiny">{v === null || v === undefined ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v)}</td></tr>))}
    </tbody></table>
  );
}

export default function MatchAnalysis() {
  const { id } = useParams();
  const { data, error } = useApi(`/matches/${id}`, [id]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const e = data.event;
  const d = data.model_details || {};
  const preds = data.predictions as any[];
  const p0 = preds[0];
  const ref0 = data.reference_analyses?.[0];
  // line movement chart: one chart per market group, max 3 series each
  const groups: Record<string, any[]> = {};
  for (const s of data.odds_history) {
    const k = `${s.market}${s.line != null ? " " + s.line : ""}`;
    (groups[k] = groups[k] || []).push(s);
  }
  return (
    <Page title={e.label} sub={<>{e.sport} · {e.league || "—"} · {when(e.start_time)} · found by {e.source.replace(/_/g, " ")}</>}
      actions={<><Link to="/matches" className="btn small">← All matches</Link><SaveButton kind="match" refId={e.id} title={`${e.label} (${e.league || e.sport})`} /></>}>
      {!preds.length && !ref0 && <div className="banner warn">This event has not been analysed (skipped or no analysis run). See the last run's skip reasons on the Dashboard.</div>}
      {ref0 && <div style={{ marginBottom: 14 }}><Section title="Reference analysis" actions={<><PriceBadge status={ref0.price_status} /><span className="tiny muted">{when(ref0.at)}</span></>}>
        {ref0.price_status === "ADMIRALBET PRICE MISSING" && <div className="banner warn">No AdmiralBet price is known for this match, so its value cannot be judged. NO BET.</div>}
        <ReferenceTable r={ref0} /></Section></div>}
      {e.sport === "football" && <div style={{ marginBottom: 14 }}><Picture eventId={e.id} /></div>}
      {e.sport === "football" && ref0?.goal_markets && <div style={{ marginBottom: 14 }}><Section title="Goal markets"><GoalMarkets g={ref0.goal_markets} /></Section></div>}
      {p0 && (
        <div className="grid g4">
          <div className="card tile"><div className="label">Model confidence</div><div className="value"><Meter value={p0.confidence} /></div></div>
          <div className="card tile"><div className="label">Data quality</div><div className="value"><Meter value={p0.data_quality} /></div></div>
          <div className="card tile"><div className="label">Model version</div><div className="value small mono">{p0.model_version}</div></div>
          <div className="card tile"><div className="label">Dataset mapping</div><div className="value small">{data.mapping ? `${data.mapping.home} – ${data.mapping.away}` : "—"}</div>
            <div className="hint">{data.mapping?.dataset} {data.mapping?.league ? `· ${data.mapping.league}` : ""}</div></div>
        </div>
      )}

      {preds.length > 0 && (
        <div className="card" style={{ marginTop: 14 }}>
          <h2>All evaluated selections</h2>
          <div className="table-wrap"><table>
            <thead><tr><th>Selection</th><th className="num">AdmiralBet odds</th><th className="num">Implied</th><th className="num">Fair (no margin)</th>
              <th className="num">Model</th><th className="num">Adjusted</th><th className="num">EV</th><th>Status / reasons</th><th /></tr></thead>
            <tbody>{preds.map((p) => (
              <tr key={p.id}><td><b>{p.selection_label}</b><div className="tiny muted">{p.market}</div></td>
                <td className="num">{num(p.odds)}</td><td className="num">{pct(p.implied_prob)}</td>
                <td className="num">{pct(p.fair_market_prob)}</td><td className="num">{pct(p.model_prob)}</td>
                <td className="num">{pct(p.adjusted_prob)}</td>
                <td className={`num ${p.ev > 0 ? "pos" : "neg"}`}>{signedPct(p.ev)}</td>
                <td><QualBadge qualified={p.qualified} />
                  {p.reasons?.reasons?.length > 0 && <ul className="plain tiny muted">{p.reasons.reasons.map((r: string) => <li key={r}>{r}</li>)}</ul>}</td>
                <td><ExplainButton id={p.id} /></td></tr>))}
            </tbody></table></div>
          {preds.find((p) => p.qualified) && (
            <div className="banner info" style={{ marginTop: 12 }}>Why: {preds.find((p) => p.qualified).reasons.rationale}</div>)}
        </div>
      )}

      {preds.length > 0 && <div className="grid g2" style={{ marginTop: 14 }}>
        <div className="card">
          <h2>Model inputs</h2>
          {d.expected_goals && <div style={{ marginBottom: 10 }}>Expected goals (Dixon-Coles): <b>{d.expected_goals.home}</b> – <b>{d.expected_goals.away}</b></div>}
          {d.expected_margin !== undefined && <div style={{ marginBottom: 10 }}>Expected margin: <b>{d.expected_margin}</b> pts (sd {d.margin_sd})</div>}
          <h3>Form / ratings</h3>
          <KV obj={{ ...(d.elo ? { elo_home: d.elo.home, elo_away: d.elo.away } : {}), ...(d.form_last6 || {}),
            ...(d.rest_days ? { rest_days_home: d.rest_days.home, rest_days_away: d.rest_days.away } : {}),
            ...(d.elo_surface_only !== undefined ? { surface: d.surface, best_of: d.best_of, elo_overall_only: d.elo_overall_only, elo_surface_only: d.elo_surface_only } : {}) }} />
          {d.player1 && <><h3 style={{ marginTop: 12 }}>Player 1</h3><KV obj={d.player1} /><h3 style={{ marginTop: 12 }}>Player 2</h3><KV obj={d.player2} /></>}
        </div>
        <div className="card">
          <h2>Quality &amp; confidence breakdown</h2>
          <h3>Data quality components</h3><KV obj={d.data_quality_components} />
          <h3 style={{ marginTop: 12 }}>Confidence components</h3><KV obj={d.confidence_components} />
          {p0?.reasons?.notes?.length > 0 && (<><h3 style={{ marginTop: 12 }}>Limitations</h3>
            <ul className="plain tiny">{p0.reasons.notes.map((n: string) => <li key={n}>{n}</li>)}</ul></>)}
          <div className="tiny muted" style={{ marginTop: 8 }}>Components used: {(d.components || []).join(", ") || "—"}</div>
        </div>
      </div>}

      {e.sport === "football" && <div style={{ marginTop: 14 }}><Trail eventId={e.id} /></div>}
      <div style={{ marginTop: 14 }}><Sources eventId={e.id} /></div>
      <div style={{ marginTop: 14 }}><Archive eventId={e.id} /></div>
      <div style={{ marginTop: 14 }}><Provenance eventId={e.id} /></div>
      <div className="card" style={{ marginTop: 14 }}>
        <h2>AdmiralBet line movement</h2>
        <div className="tiny muted" style={{ marginBottom: 10 }}>A price move is a market signal, not proof that an outcome became more or less likely.</div>
        {Object.keys(groups).length === 0 && <div className="muted">No odds snapshots.</div>}
        {Object.entries(groups).map(([k, ss]) => {
          const multi = ss.some((s: any) => s.points.length > 1);
          return (
            <div key={k} style={{ marginBottom: 16 }}>
              <h3>{k}</h3>
              {multi ? <LineChart height={180} yFmt={(v) => v.toFixed(2)} xFmt={(v) => new Date(v).toLocaleString(undefined, { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" })}
                series={ss.slice(0, 3).map((s: any) => ({ name: s.selection, points: s.points.map((p: any) => ({ x: new Date(p.t).getTime(), y: p.odds })) }))} /> : null}
              <table><thead><tr><th>Selection</th><th className="num">Opening</th><th className="num">Current</th><th className="num">Change</th><th className="num">Snapshots</th></tr></thead>
                <tbody>{ss.map((s: any) => (
                  <tr key={s.selection}><td>{s.selection}</td><td className="num">{num(s.opening)}</td><td className="num">{num(s.current)}</td>
                    <td className="num">{s.change_pct === 0 ? "0%" : <Badge kind={Math.abs(s.change_pct) >= 5 ? "warn" : ""}>{s.change_pct > 0 ? "+" : ""}{s.change_pct}%</Badge>}</td>
                    <td className="num">{s.points.length}</td></tr>))}</tbody></table>
            </div>);
        })}
      </div>
    </Page>
  );
}
