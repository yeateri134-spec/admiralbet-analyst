import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { num, pct, post, signedPct, when } from "../../api";
import ImportOdds from "../../components/ImportOdds";
import { PRICE_STATUS } from "../../components/Feed";
import { DataKind } from "../../components/Numbers";
import { Badge, Empty, ErrorBox, Loading, Page, Section, Tabs, Tile, useApi } from "../../components/ui";

function Intel({ hours }: { hours: number }) {
  const { data, error } = useApi(`/odds/intel?hours=${hours}`, [hours]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const s = data.summary;
  return (<>
    <div className="grid g4">
      <Tile label="With a usable AdmiralBet price" value={`${s.with_admiralbet} of ${s.events}`} hint={`fresh, verified or entered by you${s.test_events ? ` · ${s.test_events} test match(es) not counted` : ""}`} />
      <Tile label="Average AdmiralBet margin" small={s.avg_margin == null} value={s.avg_margin == null ? "Insufficient Data" : pct(s.avg_margin, 2)}
        hint={`${s.markets_with_margin} complete markets with usable prices`} />
      <Tile label="Matches with a market consensus" value={s.with_reference} hint="at least 3 other bookmakers; never shown as AdmiralBet odds" />
    </div>
    {!data.events.some((e: any) => e.markets.length) ? <Section title="Markets" style={{ marginTop: 14 }}><Empty>No upcoming match has an AdmiralBet price. Enter prices in the Import tab or connect the feed in Data Providers.</Empty></Section> :
      data.events.filter((e: any) => e.markets.length).map((e: any) => (
        <Section key={e.id} style={{ marginTop: 14 }} title={<><Link to={`/research/${e.id}`}>{e.label}</Link> <span className="tiny muted">· {e.sport} · {e.league || "—"} · {when(e.start_time)}</span></>}
          actions={e.reference ? <span className="tiny muted">reference: {e.reference.length} book(s), collected {when(e.reference_collected_at)}</span> : <span className="tiny muted">no reference consensus</span>}>
          <div className="table-wrap"><table>
            <thead><tr><th>Market</th><th>Selection</th><th>Data</th><th className="num">Opening</th><th className="num">Current</th><th className="num">Move</th><th className="num">Snapshots</th>
              <th className="num">Market margin</th><th className="num">Reference fair odds</th><th className="num">EV vs reference</th></tr></thead>
            <tbody>{e.markets.flatMap((m: any) => m.selections.map((d: any, i: number) => (
              <tr key={`${m.market}${m.line}${d.selection}`}>
                <td className="tiny">{i === 0 ? `${m.market}${m.line != null ? " " + m.line : ""}` : ""}</td><td>{d.selection_label}</td><td><PriceState d={d} /></td>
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

/** Data status of one price, its age and the reasons when it cannot be used. */
function PriceState({ d }: { d: any }) {
  const st = PRICE_STATUS[d.status];
  return <span title={(d.reasons || []).join("; ")}><Badge kind={st?.kind ?? ""}>{d.status ?? "—"}</Badge><div className="tiny muted">{d.age_hours != null ? `${d.age_hours} h old` : ""}{d.reasons?.length ? ` · ${d.reasons[0]}` : ""}</div></span>;
}

const LEVEL: Record<string, "bad" | "warn" | ""> = { error: "bad", warning: "warn", info: "" };
const ORIGIN: Record<string, string> = { VERIFIED: "REAL", MANUAL: "MANUAL", UNVERIFIED: "UNVERIFIED", STALE: "HISTORICAL", SIMULATED: "SIMULATED" };

/** The user looks at the AdmiralBet site and says what a stored price really is there. */
function PriceCheck({ hours, onDone }: { hours: number; onDone: () => void }) {
  const { data } = useApi(`/odds/intel?hours=${hours}`, [hours]);
  const [id, setId] = useState(""), [actual, setActual] = useState(""), [msg, setMsg] = useState<string | null>(null), [err, setErr] = useState<string | null>(null);
  const all = (data?.events || []).flatMap((e: any) => e.markets.flatMap((m: any) => m.selections.filter((d: any) => d.snapshot_id && d.status !== "SIMULATED").map((d: any) => ({ ...d, event: e.label }))));
  const send = async (outcome: string) => {
    setErr(null); setMsg(null);
    try {
      await post("/odds/price-check", { snapshot_id: +id, outcome, actual_odds: outcome === "changed" ? actual : null });
      setMsg("Stored."); setActual(""); onDone();
    } catch (e: any) { setErr(e.message); }
  };
  return (<Section title="Compare a stored price with the site" style={{ marginTop: 14 }}>
    {!all.length ? <Empty>No AdmiralBet price is stored for this period.</Empty> : (<>
      <div className="tiny muted" style={{ marginBottom: 8 }}>Open the match at AdmiralBet yourself and say what you see. A price that is different or gone is no longer used.</div>
      <div className="row" style={{ flexWrap: "wrap" }}>
        <select aria-label="Stored price" value={id} onChange={(e) => setId(e.target.value)}><option value="">choose a price…</option>{all.map((d: any) => (
          <option key={d.snapshot_id} value={d.snapshot_id}>{d.event}: {d.selection_label} {num(d.current)}</option>))}</select>
        <button className="btn" disabled={!id} onClick={() => send("same")}>Same price</button>
        <input aria-label="Price on the site" placeholder="price on the site" style={{ width: 130 }} value={actual} onChange={(e) => setActual(e.target.value)} />
        <button className="btn" disabled={!id || !actual} onClick={() => send("changed")}>Different price</button>
        <button className="btn" disabled={!id} onClick={() => send("not_available")}>Not on offer</button>{msg && <span className="tiny pos">{msg}</span>}</div>
      <ErrorBox error={err} /></>)}
  </Section>);
}

function Quality({ hours }: { hours: number }) {
  const { data: q, error, reload } = useApi(`/odds/quality?hours=${hours}`, [hours]);
  if (error) return <ErrorBox error={error} />;
  if (!q) return <Loading />;
  const c = q.checks;
  return (<>
    <Section title={<>AdmiralBet prices by data status <span className="tiny muted">· {q.matches} matches</span></>}>
      <table><thead><tr><th>Status</th><th>Kind</th><th className="num">Matches</th><th className="num">Prices</th><th>Meaning</th></tr></thead>
        <tbody>{Object.keys(q.definitions).map((k) => (<tr key={k}><td><Badge kind={PRICE_STATUS[k]?.kind ?? ""}>{k}</Badge></td><td>{ORIGIN[k] ? <DataKind kind={ORIGIN[k]} /> : <span className="muted">—</span>}</td>
          <td className="num">{q.matches_by_status[k]}</td><td className="num">{k === "MISSING" ? "—" : q.prices_by_status[k]}</td><td className="tiny">{q.definitions[k]}</td></tr>))}</tbody></table>
      <div className="tiny muted" style={{ marginTop: 8 }}>A match counts once, by its best price. Test matches among them: {q.simulated_matches}. Hidden because they were stored twice: {q.duplicates_hidden}.</div>
    </Section>
    <Section title={<>Problems found <span className="tiny muted">· {q.issues_total}</span></>} style={{ marginTop: 14 }}>
      {!q.issues.length ? <Empty>{q.matches_with_real_price ? "No problem found in the stored AdmiralBet prices." : "No AdmiralBet price to check."}</Empty> : (
        <div className="table-wrap"><table><thead><tr><th>Level</th><th>Match</th><th>Problem</th><th>Details</th></tr></thead><tbody>{q.issues.map((i: any, k: number) => (
          <tr key={k}><td><Badge kind={LEVEL[i.level]}>{i.level}</Badge></td><td><Link to={`/research/${i.event_id}`}>{i.event || i.event_id}</Link></td>
            <td>{q.issue_titles[i.code] || i.code}</td><td className="tiny">{i.detail}</td></tr>))}</tbody></table></div>)}
    </Section>
    <PriceCheck hours={hours} onDone={reload} />
    <div className="tiny muted" style={{ marginTop: 10 }}>{c.checks ? `You compared ${c.checks} price(s) with the site: ${c.same} the same, ${c.changed} different, ${c.not_available} not on offer. ${c.note ?? ""}` : "No price has been compared with the site yet."}</div>
  </>);
}

const NAME: Record<string, string> = { "1": "home", X: "draw", "2": "away" };
const pts = (x: number) => `${x > 0 ? "+" : x < 0 ? "−" : ""}${Math.abs(x * 100).toFixed(1)}`;

/** Where the other bookmakers moved since the first stored price, and where the closing price is expected. */
function OtherBooks({ hours }: { hours: number }) {
  const { data, error } = useApi(`/odds/intel?hours=${hours}`, [hours]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const rows = data.events.filter((e: any) => e.market_move || e.expected_close)
    .map((e: any) => ({ ...e, top: e.market_move ? Math.max(...Object.values(e.market_move.change as Record<string, number>).map(Math.abs)) : 0 })).sort((a: any, b: any) => b.top - a.top);
  return (<Section title={<>Other bookmakers, 1X2 <span className="tiny muted">· {rows.length} matches</span></>}>
    {!rows.length ? <Empty>No prices of other bookmakers are stored for this period.</Empty> : (<div className="table-wrap"><table>
      <thead><tr><th>Match</th><th className="num">Bookmakers</th><th>First and last price stored</th><th className="num">Move, points 1 / X / 2</th><th className="num">Average now 1 / X / 2</th><th className="num">Expected change to the close</th></tr></thead>
      <tbody>{rows.map((e: any) => { const m = e.market_move, c = e.expected_close; return (<tr key={e.id}><td><Link to={`/research/${e.id}`}>{e.label}</Link><div className="tiny muted">{e.league || "—"} · {when(e.start_time)}</div></td>
        <td className="num">{m?.books ?? "—"}</td><td className="tiny">{m ? <>{when(m.since)}<br />{when(m.until)}</> : "—"}</td>
        <td className="num">{m ? ["1", "X", "2"].map((k) => <span key={k} title={NAME[k]} className={m.change[k] >= 0.015 ? "pos" : m.change[k] <= -0.015 ? "neg" : "muted"}>{pts(m.change[k])}{k !== "2" ? " / " : ""}</span>) : "—"}</td>
        <td className="num">{c ? ["1", "X", "2"].map((k) => (c.average[k] * 100).toFixed(1)).join(" / ") : "—"}</td>
        <td className="num muted">{c ? ["1", "X", "2"].map((k) => pts(c.probs[k] - c.average[k])).join(" / ") : "—"}</td></tr>); })}</tbody></table></div>)}
    <div className="tiny muted" style={{ marginTop: 8 }}>Probabilities without the margin, in percentage points. The expected close is a candidate model: on 41,972 past matches it was slightly but reliably closer to the result than the average price, and it explains under 1% of the movement. Profit from it is not proven. A move shows that the market changed its mind, not why.</div>
  </Section>);
}

function Moves() {
  const { data, error, reload } = useApi("/odds-monitor");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return (<>
    <div className="banner info">ℹ {data.note}</div>
    <Section title="Significant line movements (≥5%)" actions={<button className="btn small" onClick={async () => { await post("/alerts/read"); reload(); }}>Mark alerts read</button>}>
      {data.moves.length === 0 ? <Empty>No significant moves among upcoming matches. Movement needs at least two snapshots (import again later, or periodic refresh).</Empty> : (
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

function Closing() {
  const { data, error } = useApi("/odds/closing-coverage?hours=48");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const sp = data.settled_paper;
  return (<>
    <div className="banner info">ℹ {data.why}</div>
    <div className="grid g4">
      <Tile label="Need a price now" value={data.needed_now} hint={`closing window = last ${data.gap_minutes} min before the start`} />
      <Tile label="Tracked upcoming events" value={data.items.length} hint="open paper bet or qualified selection, next 48 h" />
      <Tile label="Settled paper bets with a valid closing price" small={sp.coverage == null}
        value={sp.coverage == null ? "Insufficient Data" : pct(sp.coverage, 0)} hint={`${sp.with_valid_closing} of ${sp.n}; validation needs ≥ 80%`} />
    </div>
    <Section title="Closing-price capture" style={{ marginTop: 14 }}>
      {data.items.length === 0 ? <Empty>No upcoming event with an open paper bet or a qualified selection in the next 48 hours.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Event</th><th>Start</th><th>Window opens</th><th>Last price seen</th><th>Why tracked</th><th>Status</th></tr></thead>
          <tbody>{data.items.map((i: any) => (
            <tr key={i.event_id}><td><Link to={`/research/${i.event_id}`}>{i.label}</Link></td><td className="tiny">{when(i.start_time)}</td>
              <td className="tiny">{when(i.window_opens)}</td><td className="tiny">{when(i.last_price_seen)}</td>
              <td className="tiny">{[i.open_paper_bet && "paper bet", i.qualified_selections && `${i.qualified_selections} qualified`].filter(Boolean).join(" · ")}</td>
              <td><Badge kind={i.status === "needed_now" ? "bad" : i.status === "captured" ? "good" : ""}>{i.status.replace("_", " ")}</Badge><div className="tiny muted">{i.note}</div></td></tr>))}
          </tbody></table></div>)}
    </Section>
  </>);
}

export default function OddsIntel() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") || "books", setTab = (t: string) => setSp({ tab: t });
  const [hours, setHours] = useState(72);
  return (
    <Page title="Market Movement" sub="AdmiralBet prices and margins, the moves of other bookmakers, the expected closing price and the import of AdmiralBet odds."
      actions={tab === "intel" || tab === "books" || tab === "quality" ? <select value={hours} onChange={(e) => setHours(+e.target.value)}>
        <option value={24}>Next 24h</option><option value={72}>Next 72h</option><option value={168}>Next 7 days</option></select> : undefined}>
      <Tabs value={tab} onChange={setTab} tabs={[["books", "Other bookmakers"], ["intel", "AdmiralBet markets"], ["quality", "Price quality"], ["moves", "AdmiralBet moves & alerts"], ["closing", "Closing capture"], ["import", "Import AdmiralBet odds"]]} />
      {tab === "books" ? <OtherBooks hours={hours} /> : tab === "intel" ? <Intel hours={hours} /> : tab === "quality" ? <Quality hours={hours} /> : tab === "moves" ? <Moves /> : tab === "closing" ? <Closing /> : <ImportOdds />}
    </Page>
  );
}
