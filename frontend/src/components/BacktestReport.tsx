import { num, pct, signedPct } from "../api";
import { BarCompare, LineChart, ReliabilityChart } from "./Charts";
import { Badge, ErrorBox, Loading, useApi } from "./ui";

// Football: CLV against de-vigged closing odds. Tennis: the Pinnacle price published by tennis-data.co.uk is not
// documented as a closing price, so it is shown as a same-source benchmark ("edge_vs_pinnacle"), never as CLV.
// Tennis reports stored before 0.3.0 carry the same figure under clv_mean; it is shown under the honest label.
function BettingTable({ rows, benchKey, benchLabel }: { rows: Record<string, any>; benchKey: string; benchLabel: string }) {
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Segment</th><th className="num">Bets</th><th className="num">Win rate</th><th className="num">Avg odds</th><th className="num">Yield</th>
        <th className="num">Yield 95% CI</th><th className="num">{benchLabel}</th><th className="num">Max DD (u)</th><th>Verdict</th></tr></thead>
      <tbody>{Object.entries(rows).map(([k, s]: any) => (
        <tr key={k}><td>{k}</td><td className="num">{s.n_bets}</td>
          {s.n_bets ? <>
            <td className="num">{pct(s.win_rate)}</td><td className="num">{num(s.avg_odds)}</td>
            <td className={`num ${s.yield > 0 ? "pos" : "neg"}`}>{signedPct(s.yield)}</td>
            <td className="num tiny">{s.yield_ci95 ? `${signedPct(s.yield_ci95[0])} … ${signedPct(s.yield_ci95[1])}` : "—"}</td>
            <td className="num">{(s[`${benchKey}_mean`] ?? s.clv_mean) == null ? "—" : signedPct(s[`${benchKey}_mean`] ?? s.clv_mean)}</td><td className="num">{num(s.max_drawdown_units, 1)}</td>
          </> : <td colSpan={6} className="muted tiny">—</td>}
          <td className="tiny muted" style={{ maxWidth: 300 }}>{s.verdict}</td></tr>))}
      </tbody></table></div>
  );
}

export default function BacktestReport({ id }: { id: number }) {
  const { data, error } = useApi(`/backtests/${id}`, [id]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const r = data.report;
  const b = r.betting;
  const bets = (r.bets_sample || []) as any[];
  let cum = 0;
  const equity = bets.map((x, i) => { cum += x.won ? x.stake * (x.odds - 1) : -x.stake; return { x: i + 1, y: cum, label: `${x.date} ${x.event || ""}` }; });
  const calibs = r.calibration?.table ? { "Winner (both sides)": r.calibration } : (r.calibration || {});
  const isFootball = r.sport === "football";
  const cmp = isFootball ? r.model_comparison_1x2 : r.model_comparison;
  const mk = isFootball ? r.market_baselines_1x2 : r.market_baselines;
  const chosen = isFootball ? r.chosen_1x2_model : (r.use_calibration ? "surface_elo_calibrated" : "surface_elo");
  const rows = [
    ...Object.entries(cmp || {}).filter(([k, v]: any) => typeof v === "object").map(([k, v]: any) => ({ name: k, value: v.log_loss, kind: "model" as const, chosen: k === chosen })),
    ...Object.entries(mk || {}).filter(([k, v]: any) => typeof v === "object" && v.log_loss !== undefined && !k.includes("same_rows")).map(([k, v]: any) => ({ name: k, value: v.log_loss, kind: "market" as const })),
  ];
  return (
    <div>
      <div className="banner info">Backtest {r.model_version} · {isFootball ? `eval seasons ${r.eval_seasons?.join(", ")} · ${r.n_eval_matches} matches · leagues ${r.leagues?.join(", ")}` : `eval years ${r.eval_years?.join(", ")}`}
        {" "}· registry: <b>{r.registry_decision?.status}</b> ({r.registry_decision?.reason})</div>
      <div className="grid g2">
        <div className="card">
          <h2>{isFootball ? "1X2" : "Match winner"} log loss — out-of-sample (lower is better)</h2>
          <BarCompare rows={rows} note="Models vs bookmaker prices on the same matches. Beating the closing line is very hard; the market is the benchmark." />
          {isFootball && r.over_under_2_5 && <div className="tiny muted" style={{ marginTop: 8 }}>O/U 2.5: Dixon-Coles {num(r.over_under_2_5.dc?.log_loss, 4)} · calibrated {num(r.over_under_2_5.dc_cal?.log_loss, 4)} · Bet365 {num(r.over_under_2_5.bet365_prematch?.log_loss, 4)} (chosen: {r.over_under_2_5.chosen})</div>}
          {isFootball && r.btts && <div className="tiny muted">BTTS: {r.btts.note}</div>}
        </div>
        <div className="card">
          <h2>Evidence used by the value filter</h2>
          <div className="table-wrap"><table><thead><tr><th>Market</th><th className="num">n</th><th className="num">Optimal model weight</th><th className="num">95% CI</th><th>Used?</th><th className="num">Log loss market → blend</th></tr></thead>
            <tbody>{Object.entries(r.evidence || {}).map(([k, e]: any) => (
              <tr key={k}><td>{k}</td><td className="num">{e.n}</td><td className="num">{num(e.optimal_blend_weight, 3)}</td>
                <td className="num tiny">{e.w_ci95 ? `${num(e.w_ci95[0], 2)} … ${num(e.w_ci95[1], 2)}` : "—"}</td>
                <td>{e.significant === undefined ? <span className="tiny muted">legacy</span> : e.significant ? <Badge kind="good">yes</Badge> : <Badge kind="warn">no (CI includes 0)</Badge>}</td>
                <td className="num tiny">{num(e.logloss_market, 4)} → {num(e.logloss_at_w, 4)}</td></tr>))}</tbody></table></div>
          <div className="tiny muted" style={{ marginTop: 8 }}>Weight ≈ 0 means the model adds nothing beyond the market price for that market → no bets will qualify there. The weight is only used when its weekly-block bootstrap 95% CI excludes 0.</div>
        </div>
      </div>
      <div className="card">
        <h2>Simulated betting (flat 1 unit, strict filter)</h2>
        <div className="tiny muted" style={{ marginBottom: 8 }}>{b.staking}. {isFootball
          ? "CLV vs de-vigged closing odds (Pinnacle; Bet365 closing where the source no longer has Pinnacle)."
          : `Edge vs Pinnacle: ${b.benchmark_definition || "odds x de-vigged Pinnacle price from the same source - 1; not documented as closing, so not CLV"}.`}</div>
        <BettingTable benchKey={isFootball ? "clv" : (b.benchmark_key || "edge_vs_pinnacle")} benchLabel={isFootball ? "CLV" : "Edge vs Pinnacle"} rows={{ overall: b.overall, ...(b.by_season || b.by_year || {}), ...Object.fromEntries(Object.entries(b.by_market || b.by_surface || {}).map(([k, v]) => [`market/surface: ${k}`, v])) }} />
        {equity.length > 1 && <div style={{ marginTop: 14 }}><h3>Cumulative profit (units), last {equity.length} simulated bets</h3>
          <LineChart series={[{ name: "profit", points: equity }]} zeroLine yFmt={(v) => v.toFixed(1)} xFmt={(v) => `#${v}`} yLabel="cumulative profit in units" /></div>}
      </div>
      <div className="card">
        <h2>Calibration (out-of-sample)</h2>
        <div className="grid g2">{Object.entries(calibs).map(([k, c]: any) => (
          <div key={k}><h3>{k} · ECE {num(c.ece, 4)} · n={c.n}</h3><ReliabilityChart table={c.table} />
            <details><summary>Table view</summary><table><thead><tr><th>Bin</th><th className="num">Predicted</th><th className="num">Observed</th><th className="num">n</th></tr></thead>
              <tbody>{c.table.map((t: any, i: number) => <tr key={i}><td>{Math.round(t.bin_lo * 100)}–{Math.round(t.bin_hi * 100)}%</td><td className="num">{pct(t.mean_pred)}</td><td className="num">{pct(t.observed)}</td><td className="num">{t.n}</td></tr>)}</tbody></table></details>
          </div>))}</div>
      </div>
      <div className="card"><h2>Leakage controls</h2><ul className="plain">{(r.leakage_controls || []).map((x: string) => <li key={x}>{x}</li>)}</ul></div>
    </div>
  );
}

