import { INSUFFICIENT, num, pct, signedPct } from "../../api";
import { LineChart } from "../../components/Charts";
import { Link } from "react-router-dom";
import { Badge, ErrorBox, ExportButton, Loading, Page, Tile, useApi } from "../../components/ui";

function OtherStrategy({ c, n }: { c: any; n: string }) {
  const s = c.stats, on = !!s.flat;
  return (
    <div className="card" style={{ marginTop: 14 }}>
      <div className="card-head"><h2>{n} strategy: {s.strategy_name}</h2><Badge kind="warn">{s.validation.status}</Badge></div>
      <div className="tiny muted" style={{ marginBottom: 10 }}>Rule, fixed in advance: {c.rule} It never creates a recommendation or a ticket, and its results never count for the validation of the model strategy above.</div>
      <div className="grid g4">
        <Tile label="Recorded" value={s.n_total} hint={`${s.n_open} open${s.n_awaiting_result ? `, ${s.n_awaiting_result} awaiting a verified result` : ""}`} />
        <Tile label="Settled" value={s.n_settled} hint="validation needs 500" />
        <Tile label="Yield (flat)" small={!on} value={on ? signedPct(s.flat.yield) : INSUFFICIENT} hint={on ? `95% CI ${signedPct(s.flat.yield_ci95[0])} … ${signedPct(s.flat.yield_ci95[1])}` : undefined} />
        <Tile label="CLV vs AdmiralBet closing" small={!on || s.clv?.mean == null} value={on && s.clv?.mean != null ? signedPct(s.clv.mean) : INSUFFICIENT} hint={on && s.clv ? `n=${s.clv.n}` : undefined} />
      </div>
    </div>);
}

const STATUS_KIND: Record<string, "good" | "warn" | "bad" | "info" | ""> = { won: "good", lost: "bad", open: "info", void: "", "AWAITING VERIFIED RESULT": "warn" };

export default function PaperTrading() {
  const { data, error } = useApi("/paper");
  const { data: cov } = useApi("/odds/closing-coverage?hours=48");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const s = data.stats;
  const enough = !!s.flat;
  const chain = s.chain || {};
  const eq = (s.equity || []) as any[];
  const bets = (data.bets || []) as any[];
  return (
    <Page title="Paper Trading"
      sub="The best selection of each event (one per match and strategy) is frozen at least 10 minutes before kick-off in a hash-chained ledger and settled automatically. Nothing is ever placed with a bookmaker."
      actions={<><span className="label-strip sim">Simulated · not money</span><ExportButton dataset="paper_bets" /></>}>
      {cov?.needed_now > 0 && <div className="banner warn">⚠ {cov.needed_now} event(s) with an open paper bet or qualified selection start soon without a price seen in the closing window. Import the current AdmiralBet prices now, otherwise their CLV cannot be measured: <Link to="/market?tab=closing">Market Movement → Closing capture</Link>.</div>}
      <div className="banner info">ℹ {data.note} Stakes: flat 1 unit, and a separate fractional-Kelly track on a notional 100-unit bank.</div>
      <div className="grid g4">
        <Tile label="Recorded paper bets" value={s.n_total} hint={`${s.n_open} open · ${s.n_void} void${s.n_awaiting_result ? ` · ${s.n_awaiting_result} awaiting a verified result` : ""}`} />
        <Tile label="Settled" value={s.n_settled} hint={`stats from ${s.min_for_stats}, claims from ${s.min_for_claims}`} />
        <Tile label="Yield (flat)" small={!enough} value={enough ? signedPct(s.flat.yield) : INSUFFICIENT}
          hint={enough ? `95% CI ${signedPct(s.flat.yield_ci95[0])} … ${signedPct(s.flat.yield_ci95[1])}` : undefined} />
        <Tile label="CLV vs AdmiralBet closing" small={!enough || s.clv?.mean == null}
          value={enough && s.clv?.mean != null ? signedPct(s.clv.mean) : INSUFFICIENT}
          hint={enough && s.clv?.ci95 ? `95% CI ${signedPct(s.clv.ci95[0])} … ${signedPct(s.clv.ci95[1])} · n=${s.clv.n}` : undefined} />
        <Tile label="Win rate vs model expectation" small={!enough}
          value={enough ? `${pct(s.flat.win_rate)} / ${pct(s.flat.expected_win_rate)}` : INSUFFICIENT}
          hint={enough && s.calibration?.z != null ? `z = ${num(s.calibration.z, 2)}` : undefined} />
        <Tile label="Kelly track bank" small={!enough} value={enough ? `${num(s.kelly.end_bank, 1)}u` : INSUFFICIENT}
          hint={enough ? `max drawdown ${pct(s.kelly.max_drawdown_pct)}` : undefined} />
        <Tile label="Ledger integrity" value={chain.ok ? <Badge kind="good">verified</Badge> : <Badge kind="bad">BROKEN</Badge>}
          hint={chain.ok ? `${chain.n} records, hash chain intact${s.n_missing ? ` · ${s.n_missing} bet(s) missing since a restore` : ""}` : `record ${chain.broken_at_id}: ${chain.reason}`} />
        <Tile label="Brier score" small={!enough} value={enough ? num(s.calibration.brier, 4) : INSUFFICIENT} />
      </div>
      <div className="card" style={{ marginTop: 14 }}>
        <h2>Verdict</h2>
        <div>{s.verdict}</div>
        <div className="tiny muted" style={{ marginTop: 6 }}>
          A claim of an edge needs at least {s.min_for_claims} settled bets and a yield confidence interval above zero, backed by positive CLV.
          Short-run results are mostly noise and never change the model automatically.
        </div>
      </div>
      {eq.length > 1 && (
        <div className="grid g2" style={{ marginTop: 14 }}>
          <div className="card"><h2>Flat staking: cumulative profit (units)</h2>
            <LineChart series={[{ name: "flat", points: eq.map((e) => ({ x: e.i, y: e.flat, label: e.label })) }]}
              zeroLine yFmt={(v) => v.toFixed(1)} xFmt={(v) => `#${v}`} yLabel="units" /></div>
          <div className="card"><h2>Fractional Kelly: notional bank (start 100u)</h2>
            <LineChart series={[{ name: "kelly", points: eq.map((e) => ({ x: e.i, y: e.kelly, label: e.label })) }]}
              yFmt={(v) => v.toFixed(1)} xFmt={(v) => `#${v}`} yLabel="bank units" /></div>
        </div>
      )}
      {data.consensus && <OtherStrategy c={data.consensus} n="Second" />}
      {data.predicted_close && <OtherStrategy c={data.predicted_close} n="Third" />}
      <div className="card" style={{ marginTop: 14 }}>
        <h2>Ledger (latest {bets.length})</h2>
        {bets.length === 0 ? <div className="muted">No paper bets yet. They are recorded automatically when the daily analysis finds qualified selections.</div> :
          <div className="table-wrap"><table>
            <thead><tr><th>Kick-off</th><th>Event</th><th>Market</th><th className="num">Odds</th><th className="num">Probability</th>
              <th className="num">EV</th><th className="num">Kelly f</th><th>Status</th><th className="num">Closing</th><th className="num">CLV</th><th>Hash</th></tr></thead>
            <tbody>{bets.map((b) => (
              <tr key={b.id}>
                <td className="tiny">{String(b.start_time).slice(0, 16).replace("T", " ")}</td>
                <td>{b.event_label}<div className="tiny muted">{b.sport} · {b.league} · {b.strategy === "model_value" ? "model" : b.strategy === "consensus_price" ? "consensus" : "expected close"} strategy</div></td>
                <td>{b.market} {b.selection}{b.line != null ? ` ${b.line}` : ""}</td>
                <td className="num">{num(b.odds_taken)}</td>
                <td className="num">{pct(b.adjusted_prob)}</td>
                <td className="num">{signedPct(b.ev)}</td>
                <td className="num">{num(b.kelly_fraction, 3)}</td>
                <td><Badge kind={STATUS_KIND[b.shown_status] ?? ""}>{b.shown_status}</Badge></td>
                <td className="num">{b.closing_odds != null ? num(b.closing_odds) : "—"}</td>
                <td className={`num ${b.clv > 0 ? "pos" : b.clv < 0 ? "neg" : ""}`}>{b.clv != null ? signedPct(b.clv) : "—"}</td>
                <td className="tiny muted" title={b.hash}>{String(b.hash).slice(0, 10)}…</td>
              </tr>))}</tbody>
          </table></div>}
      </div>
    </Page>
  );
}
