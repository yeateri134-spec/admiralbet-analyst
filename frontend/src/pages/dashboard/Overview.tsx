import { Link } from "react-router-dom";
import { INSUFFICIENT, num, pct, signedPct, when } from "../../api";
import { Badge, ErrorBox, Loading, NoBet, Page, PdfButton, Tile, useApi } from "../../components/ui";

export default function Overview() {
  const { data: o, error } = useApi("/overview");
  if (error) return <ErrorBox error={error} />;
  if (!o) return <Loading />;
  const lr = o.last_run;
  const risk = o.risk;
  const insufficient = (v: any) => v === INSUFFICIENT || v === null || v === undefined;
  return (
    <Page title="Dashboard" sub={lr ? `Last analysis: ${when(lr.finished_at)} · start a new one with RUN FULL AI ANALYSIS (top right)` : "No analysis has been run yet. Use RUN FULL AI ANALYSIS (top right)."}
      actions={<PdfButton label="PDF report of the last run" />}>
      {risk.system_stopped && <div className="banner bad">■ System is STOPPED (kill switch). No analysis or recommendations until re-enabled in Settings.</div>}
      {risk.warnings.filter((w: string) => !w.startsWith("System stopped")).map((w: string) => <div key={w} className="banner warn">⚠ {w}</div>)}
      {!o.active_models.length && (
        <div className="banner info">ℹ No model trained yet. Recommendations stay disabled until a walk-forward backtest has been run
          (Model Intelligence → Train). This is intentional: test before recommending.</div>
      )}
      {o.active_models.some((m: any) => m.validation?.status === "NOT MARKET-VALIDATED") && (
        <div className="banner warn">⚠ Active model(s) {o.active_models.filter((m: any) => m.validation?.status === "NOT MARKET-VALIDATED").map((m: any) => m.sport).join(", ")}:
          NOT MARKET-VALIDATED. The backtest found no market where the model adds significant information over the price, so the correct output is NO BET.</div>
      )}
      <div className="banner info">Paper strategy: <b>{o.paper.validation}</b>{o.paper.validation === "NOT VALIDATED" ? ` (${o.paper.settled} settled paper bets; needs ≥ 500 plus positive CLV, yield CI above 0, stability and no single-league concentration)` : " — minimum criteria passed; still not a guarantee of profit"}. Stake suggestions are experimental until it is validated.</div>
      <div className="grid g4">
        <Tile label="Matches analysed (last run)" value={lr ? lr.events_analysed : "—"} hint={lr ? `${lr.events_found} found · ${lr.events_skipped} skipped` : undefined} />
        <Tile label="Qualified bets" value={lr ? lr.qualified_bets : "—"} hint={lr ? `${lr.selections_evaluated} selections evaluated` : undefined} />
        <Tile label="Avg model confidence" value={lr?.avg_model_confidence ?? "—"} hint="0–100, last run" />
        <Tile label="TRACKED win rate (not money)" small={insufficient(o.tracked.win_rate)} value={pct(o.tracked.win_rate)} hint={`${o.tracked.settled} settled tracked selections · last pre-match state`} />
        <Tile label="PAPER yield (simulated)" small={insufficient(o.paper.yield)} value={signedPct(o.paper.yield)} hint={`${o.paper.settled} settled paper bets · never placed`} />
        <Tile label="Total predictions" value={o.total_predictions} hint="All evaluated selections stored" />
      </div>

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
        <div className="card">
          <h2>Recent results <span className="tiny muted">TRACKED selections (not money)</span></h2>
          {o.recent_results.length === 0 ? <div className="muted">{INSUFFICIENT} — no settled qualified predictions yet.</div> : (
            <table><thead><tr><th>Event</th><th>Pick</th><th className="num">Odds</th><th>Result</th></tr></thead>
              <tbody>{o.recent_results.map((r: any, i: number) => (
                <tr key={i}><td>{r.event_label}</td><td>{r.market} {r.selection}{r.line != null ? ` ${r.line}` : ""}</td>
                  <td className="num">{num(r.odds)}</td>
                  <td><Badge kind={r.result === "won" ? "good" : r.result === "lost" ? "bad" : ""}>{r.result}</Badge></td></tr>))}
              </tbody></table>)}
        </div>
        <div className="card">
          <h2>Models &amp; data</h2>
          <table><tbody>
            {["football", "tennis", "basketball"].map((s) => {
              const m = o.active_models.find((x: any) => x.sport === s);
              const d = o.data[s];
              return (
                <tr key={s}><td style={{ textTransform: "capitalize" }}>{s}</td>
                  <td>{m ? <Badge kind={m.validation?.status === "MARKET-VALIDATED" ? "good" : "warn"}>active (research): {m.version}{m.validation?.status === "MARKET-VALIDATED" ? "" : " · not market-validated"}</Badge> : s === "basketball" ? <Badge kind="warn">experimental · not backtested</Badge> : <Badge kind="warn">no validated model</Badge>}</td>
                  <td className="tiny muted">{d?.rows ? `${d.rows.toLocaleString()} matches · ${d.from} → ${d.to}` : "no data downloaded"}</td></tr>);
            })}
          </tbody></table>
          <h3 style={{ marginTop: 16 }}>Odds sources</h3>
          <table><tbody>
            <tr><td>AdmiralBet manual import</td><td><Badge kind="good">ready</Badge></td></tr>
            <tr><td>AdmiralBet web</td><td><Badge kind={o.sources.admiralbet_web.ready ? "good" : "warn"}>{o.sources.admiralbet_web.ready ? "ready" : "not verified / disabled"}</Badge></td></tr>
          </tbody></table>
          <div className="tiny muted" style={{ marginTop: 8 }}>{o.sources.admiralbet_web.note}</div>
        </div>
      </div>
      {o.unread_alerts > 0 && <div className="banner info" style={{ marginTop: 14 }}>🔔 {o.unread_alerts} unread alerts — <Link to="/odds">Odds Intelligence</Link></div>}
    </Page>
  );
}
