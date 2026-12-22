import { Link } from "react-router-dom";
import { INSUFFICIENT, num, pct, signedPct, when } from "../../api";
import { Autopilot } from "../../components/Autopilot";
import { FEED_KIND } from "../../components/Feed";
import { Badge, ErrorBox, Loading, NoBet, Page, PdfButton, Tile, useApi } from "../../components/ui";

/** Which kind of numbers a block holds. They are never one track record. */
function DataKind({ kind }: { kind: string }) {
  return <Badge kind={kind === "REAL" ? "good" : kind === "PAPER" ? "info" : ""}>{kind}</Badge>;
}

function Records({ tracks }: { tracks: any[] }) {
  const few = (n: number, v: any, f: (x: any) => string) => (v == null ? <span className="tiny muted">{n < 30 ? "too few" : "—"}</span> : f(v));
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <div className="card-head"><h2>Records, kept separate</h2><Link className="tiny" to="/performance">Performance Center →</Link></div>
      <div className="table-wrap"><table>
        <thead><tr><th>Record</th><th className="num">Settled</th><th className="num">Win rate</th><th className="num">Yield (95% CI)</th><th className="num">CLV</th><th className="num">Log loss</th><th className="num">Brier</th><th>Status</th></tr></thead>
        <tbody>{tracks.map((t) => (<tr key={t.track + t.name}>
          <td><DataKind kind={t.track} /> {t.name}</td>
          <td className="num">{t.settled}<div className="tiny muted">{t.open ? `${t.open} open` : ""}{t.awaiting ? ` · ${t.awaiting} awaiting a verified result` : ""}</div></td>
          <td className="num">{few(t.settled, t.win_rate, pct)}</td>
          <td className="num">{few(t.settled, t.yield, signedPct)}{t.yield_ci95?.[0] != null && <div className="tiny muted">{signedPct(t.yield_ci95[0])} … {signedPct(t.yield_ci95[1])}</div>}</td>
          <td className="num">{few(t.settled, t.clv, signedPct)}</td><td className="num">{few(t.settled, t.log_loss, (x) => x.toFixed(3))}</td>
          <td className="num">{few(t.settled, t.brier, (x) => x.toFixed(3))}</td><td className="tiny">{t.status}</td></tr>))}</tbody></table></div>
    </div>);
}

function ModelVsMarket({ rows, models }: { rows: any[]; models: any[] }) {
  const all = rows.flatMap((m) => m.rows.map((r: any) => ({ ...r, sport: m.sport })));
  const f = (x: any) => (x == null ? "—" : x.toFixed(4));
  return (
    <div className="card">
      <div className="card-head"><h2>Model against the market <DataKind kind="HISTORICAL DATA" /></h2><Link className="tiny" to="/models">Models →</Link></div>
      {!all.length ? <div className="muted">{models.length ? "No stored test for the active model." : "No model trained yet."}</div> : <>
        <div className="table-wrap"><table>
          <thead><tr><th>Market</th><th className="num">Matches</th><th className="num">Model log loss</th><th className="num">Market log loss</th><th className="num">Model Brier</th><th className="num">Market Brier</th></tr></thead>
          <tbody>{all.map((r) => (<tr key={r.sport + r.market}><td>{r.market}</td><td className="num">{r.n?.toLocaleString() ?? "—"}</td>
            <td className={`num ${r.market_log_loss != null ? (r.log_loss < r.market_log_loss ? "pos" : "neg") : ""}`}>{f(r.log_loss)}</td><td className="num">{f(r.market_log_loss)}</td>
            <td className="num">{f(r.brier)}</td><td className="num">{f(r.market_brier)}</td></tr>))}</tbody></table></div>
        <div className="tiny muted" style={{ marginTop: 8 }}>Lower is better. Matches the model had not seen, against Bet365 prices before the match without margin. As long as the market is lower, the model has no edge and the answer is NO BET.
          {rows.some((m) => m.rows.length && !m.nested) && " This version was tested before the stricter test existed; its number is slightly optimistic."}</div></>}
      {rows.filter((m) => m.drift).map((m) => <div key={m.sport} className="tiny" style={{ marginTop: 6 }}>Check on newer matches ({new Date(m.drift.at).toLocaleDateString()}): {m.drift.headline}</div>)}
    </div>);
}

const STATE_KIND: Record<string, "good" | "warn" | "bad" | "info" | ""> = { on: "good", off: "", "no key": "", error: "bad" };

function Sources({ providers, feed }: { providers: any[]; feed: any }) {
  return (
    <div className="card">
      <div className="card-head"><h2>Data sources <DataKind kind="REAL DATA" /></h2><Link className="tiny" to="/providers">Data Providers →</Link></div>
      <table><tbody>{providers.map((p) => (
        <tr key={p.key}><td>{p.name}{p.freshness && <div className="tiny muted">{p.freshness.what}: {when(p.freshness.at)}</div>}</td>
          <td>{p.key === "oddspapi" ? <Badge kind={FEED_KIND[feed.state]}>{feed.state.toLowerCase()}</Badge> : <Badge kind={STATE_KIND[p.state] ?? ""}>{p.state}</Badge>}
            {p.state === "error" && <div className="tiny neg">{p.last_error?.error_code} · {when(p.last_error?.at)}</div>}</td></tr>))}</tbody></table>
    </div>);
}

function FootballNumbers({ f, lr }: { f: any; lr: any }) {
  const i = f.information, any = i.confirmed + i.probable + i.rumour + i.unknown;
  return (
    <div className="grid g4">
      <Tile label={`Matches found (next ${f.hours} h)`} value={f.matches_found} hint={<Link to="/matches">Today's Matches →</Link>} />
      <Tile label="With an AdmiralBet price" value={f.with_admiralbet} hint={f.with_admiralbet ? `${f.complete_both} of them with complete market data` : "no price, so no value check"} />
      <Tile label="Complete market data" value={f.complete_market} hint={`3+ single bookmakers: 1X2 on ${f.complete_1x2_books}, goals on ${f.complete_goals_books}; the rest by the published market average`} />
      <Tile label="Selections analysed" value={lr ? f.selections_analysed : "—"} hint={lr ? "last analysis, with an AdmiralBet price" : "no analysis yet"} />
      <Tile label="Selections qualified" value={lr ? f.selections_qualified : "—"} hint={<Link to="/value-bets">Value Research →</Link>} />
      <Tile label="Tickets qualified" value={lr ? f.tickets_qualified : "—"} hint={<Link to="/tickets">Ticket Intelligence →</Link>} />
      <Tile label="Confirmed information" value={i.confirmed} hint={any ? `${i.probable} probable · ${i.rumour} rumour · ${i.unknown} unknown` : "no injury or line-up report stored"} />
      <Tile label="Newest AdmiralBet price" small value={f.last_price ? when(f.last_price) : "none stored"} hint={f.last_price ? undefined : "import prices or connect the feed"} />
    </div>);
}

function Edge({ e }: { e: any }) {
  return (
    <div className="card">
      <div className="card-head"><h2>Is there a proven advantage?</h2><Link className="tiny" to="/models">Model Research →</Link></div>
      <div className="row" style={{ marginBottom: 8 }}><Badge kind={e.proven ? "good" : "warn"}>{e.proven ? "MINIMUM CRITERIA PASSED" : "NO PROVEN EDGE"}</Badge>
        <span className="tiny">{e.proven ? `${e.proven_by.join(", ")}. Still not a guarantee of profit.` : "The correct answer is NO BET until paper trading proves otherwise."}</span></div>
      <table><tbody>
        <tr><td>Active model</td><td>{e.model ? <><span className="mono">{e.model.version}</span> <Badge kind={e.model_beats_market ? "good" : "warn"}>{e.model.validation}</Badge></> : <Badge kind="warn">none trained</Badge>}</td></tr>
        <tr><td>Study of {e.study.matches?.toLocaleString() ?? "—"} matches</td><td>{e.study.models_tested} models tested, {e.study.market_validated} better than the market with a proven profit</td></tr>
        {e.strategies.map((x: any) => (<tr key={x.key}><td>{x.name}</td><td><Badge kind={x.status === "NOT VALIDATED" ? "warn" : "good"}>{x.status}</Badge> <span className="tiny muted">{x.settled} of at least 500 settled paper bets</span></td></tr>))}
      </tbody></table>
    </div>);
}

function Unavailable({ list }: { list: any[] }) {
  return (
    <div className="card">
      <div className="card-head"><h2>Sources that are not available</h2><Link className="tiny" to="/sources?tab=catalogue">All data sources →</Link></div>
      {!list.length ? <div className="muted">Every source is connected.</div> : <table><tbody>{list.map((s) => (
        <tr key={s.name}><td>{s.name}</td><td><Badge kind={s.state === "error" || s.state === "unavailable" ? "bad" : s.state === "no key" ? "warn" : ""}>{s.state === "no key" ? "needs your key" : s.state}</Badge>{s.detail && <span className="tiny neg"> {s.detail}</span>}</td></tr>))}</tbody></table>}
    </div>);
}

export default function Overview() {
  const { data: o, error } = useApi("/overview");
  if (error) return <ErrorBox error={error} />;
  if (!o) return <Loading />;
  const lr = o.last_run;
  const risk = o.risk;
  return (
    <Page title="Football Dashboard" sub={lr ? `Last analysis: ${when(lr.finished_at)} · start a new one with RUN FULL AI ANALYSIS (top right)` : "No analysis has been run yet. Use RUN FULL AI ANALYSIS (top right)."}
      actions={<PdfButton label="PDF report of the last run" />}>
      {risk.system_stopped && <div className="banner bad">■ System is STOPPED (kill switch). No analysis or recommendations until re-enabled in Settings.</div>}
      {risk.warnings.filter((w: string) => !w.startsWith("System stopped")).map((w: string) => <div key={w} className="banner warn">⚠ {w}</div>)}
      <Autopilot />
      {!o.active_models.length && (
        <div className="banner info">ℹ No model trained yet. Recommendations stay disabled until a walk-forward backtest has been run
          (Start Autopilot above, or Model Research → Data &amp; training). This is intentional: test before recommending.</div>
      )}
      {o.active_models.some((m: any) => m.validation?.status === "NOT MARKET-VALIDATED") && (
        <div className="banner warn">⚠ Active model(s) {o.active_models.filter((m: any) => m.validation?.status === "NOT MARKET-VALIDATED").map((m: any) => m.sport).join(", ")}:
          NOT MARKET-VALIDATED. The backtest found no market where the model adds significant information over the price, so the correct output is NO BET.</div>
      )}
      <div className="banner info">Paper strategy: <b>{o.paper.validation}</b>{o.paper.validation === "NOT VALIDATED" ? ` (${o.paper.settled} settled paper bets; needs ≥ 500 plus positive CLV, yield CI above 0, stability and no single-league concentration)` : " — minimum criteria passed; still not a guarantee of profit"}. Stake suggestions are experimental until it is validated.</div>
      {o.automation.problems.map((x: any) => <div key={x.kind} className="banner bad">⚠ {x.title} did not finish ({when(x.at)}): {x.error} <Link to="/automation">Automation</Link></div>)}
      <FootballNumbers f={{ ...o.football, last_price: o.feed.last_admiralbet_price_at }} lr={lr} />

      {lr && lr.no_bet && <div style={{ marginTop: 14 }}><NoBet why={lr.top_rejection_reasons?.length ? (
        <>Most common reasons: {lr.top_rejection_reasons.slice(0, 3).map((r: any) => `${r[0]} (${r[1]})`).join("; ")}</>) : undefined} /></div>}
      {lr && !lr.no_bet && (
        <div className="card" style={{ marginTop: 14 }}>
          <div className="row" style={{ justifyContent: "space-between" }}>
            <div><b>{lr.qualified_bets}</b> qualified selections on <b>{lr.qualified_events}</b> events · <b>{lr.tickets}</b> tickets proposed</div>
            <div className="row"><Link to="/value-bets">Value bets →</Link><Link to="/tickets">Tickets →</Link><Link to="/agents">Agent run →</Link></div>
          </div>
        </div>
      )}

      <div className="grid g2" style={{ marginTop: 14 }}>
        <Edge e={o.football.edge} />
        <Unavailable list={o.football.sources_unavailable} />
      </div>
      <Records tracks={o.tracks} />
      <div className="grid g2" style={{ marginTop: 14 }}>
        <ModelVsMarket rows={o.model_quality} models={o.active_models} />
        <Sources providers={o.providers} feed={o.feed} />
      </div>

      <div className="grid g2" style={{ marginTop: 14 }}>
        <div className="card">
          <h2>Recent results <DataKind kind="TRACKED" /></h2>
          {o.recent_results.length === 0 ? <div className="muted">{INSUFFICIENT} — no settled qualified predictions yet.</div> : (
            <table><thead><tr><th>Event</th><th>Pick</th><th className="num">Odds</th><th>Result</th></tr></thead>
              <tbody>{o.recent_results.map((r: any, i: number) => (
                <tr key={i}><td>{r.event_label}</td><td>{r.market} {r.selection}{r.line != null ? ` ${r.line}` : ""}</td>
                  <td className="num">{num(r.odds)}</td>
                  <td><Badge kind={r.result === "won" ? "good" : r.result === "lost" ? "bad" : ""}>{r.result}</Badge></td></tr>))}
              </tbody></table>)}
        </div>
        <div className="card">
          <h2>Football results used by the model <DataKind kind="HISTORICAL DATA" /></h2>
          <div>{o.data.football?.rows ? `${o.data.football.rows.toLocaleString()} matches · ${o.data.football.from} → ${o.data.football.to}` : "No data downloaded yet."}</div>
          <div className="tiny muted" style={{ marginTop: 8 }}>Automation: {o.automation.state}, {o.automation.last_success ? `last done ${o.automation.last_success.title} (${when(o.automation.last_success.finished_at)})` : `${o.automation.tasks_on} of ${o.automation.tasks_total} tasks on`}. <Link to="/automation">Automation →</Link></div>
          <div className="tiny muted" style={{ marginTop: 6 }}>Tennis and basketball are not analysed any more. Their data and results stay in the <Link to="/archive">archive</Link>.</div>
        </div>
      </div>
      {o.unread_alerts > 0 && <div className="banner info" style={{ marginTop: 14 }}>🔔 {o.unread_alerts} unread alerts — <Link to="/market?tab=moves">Market Movement</Link></div>}
    </Page>
  );
}
