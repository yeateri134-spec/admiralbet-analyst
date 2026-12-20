import { useState } from "react";
import { INSUFFICIENT, num, pct, signedPct, when } from "../../api";
import { BarCompare, LineChart, ReliabilityChart } from "../../components/Charts";
import { Badge, ErrorBox, Loading, Page, Tile, useApi } from "../../components/ui";

function BettingTable({ rows }: { rows: Record<string, any> }) {
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Segment</th><th className="num">Bets</th><th className="num">Win rate</th><th className="num">Avg odds</th><th className="num">Yield</th>
        <th className="num">Yield 95% CI</th><th className="num">CLV</th><th className="num">Max DD (u)</th><th>Verdict</th></tr></thead>
      <tbody>{Object.entries(rows).map(([k, s]: any) => (
        <tr key={k}><td>{k}</td><td className="num">{s.n_bets}</td>
          {s.n_bets ? <>
            <td className="num">{pct(s.win_rate)}</td><td className="num">{num(s.avg_odds)}</td>
            <td className={`num ${s.yield > 0 ? "pos" : "neg"}`}>{signedPct(s.yield)}</td>
            <td className="num tiny">{s.yield_ci95 ? `${signedPct(s.yield_ci95[0])} … ${signedPct(s.yield_ci95[1])}` : "—"}</td>
            <td className="num">{s.clv_mean == null ? "—" : signedPct(s.clv_mean)}</td><td className="num">{num(s.max_drawdown_units, 1)}</td>
          </> : <td colSpan={6} className="muted tiny">—</td>}
          <td className="tiny muted" style={{ maxWidth: 300 }}>{s.verdict}</td></tr>))}
      </tbody></table></div>
  );
}

function BacktestReport({ id }: { id: number }) {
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
          <table><thead><tr><th>Market</th><th className="num">n</th><th className="num">Optimal model weight</th><th className="num">95% CI</th><th>Used?</th><th className="num">Log loss market → blend</th></tr></thead>
            <tbody>{Object.entries(r.evidence || {}).map(([k, e]: any) => (
              <tr key={k}><td>{k}</td><td className="num">{e.n}</td><td className="num">{num(e.optimal_blend_weight, 3)}</td>
                <td className="num tiny">{e.w_ci95 ? `${num(e.w_ci95[0], 2)} … ${num(e.w_ci95[1], 2)}` : "—"}</td>
                <td>{e.significant === undefined ? <span className="tiny muted">legacy</span> : e.significant ? <Badge kind="good">yes</Badge> : <Badge kind="warn">no (CI includes 0)</Badge>}</td>
                <td className="num tiny">{num(e.logloss_market, 4)} → {num(e.logloss_at_w, 4)}</td></tr>))}</tbody></table>
          <div className="tiny muted" style={{ marginTop: 8 }}>Weight ≈ 0 means the model adds nothing beyond the market price for that market → no bets will qualify there. The weight is only used when its weekly-block bootstrap 95% CI excludes 0.</div>
        </div>
      </div>
      <div className="card">
        <h2>Simulated betting (flat 1 unit, strict filter)</h2>
        <div className="tiny muted" style={{ marginBottom: 8 }}>{b.staking}. CLV vs de-vigged closing odds{isFootball ? " (Pinnacle; Bet365 closing where the source no longer has Pinnacle)" : " (Pinnacle)"}.</div>
        <BettingTable rows={{ overall: b.overall, ...(b.by_season || b.by_year || {}), ...Object.fromEntries(Object.entries(b.by_market || b.by_surface || {}).map(([k, v]) => [`market/surface: ${k}`, v])) }} />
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

export default function Performance() {
  const { data: perf, error } = useApi("/performance");
  const { data: bts } = useApi<any[]>("/backtests");
  const [tab, setTab] = useState<"live" | "backtest">("live");
  const [sel, setSel] = useState<number | null>(null);
  if (error) return <ErrorBox error={error} />;
  if (!perf) return <Loading />;
  const ok = perf.status === "ok";
  const btId = sel ?? bts?.[0]?.id ?? null;
  return (
    <Page title="Performance Analytics" sub="Live tracking of real predictions, and out-of-sample backtest reports.">
      <div className="tabs">
        <div className={`tab ${tab === "live" ? "active" : ""}`} onClick={() => setTab("live")}>Live tracking</div>
        <div className={`tab ${tab === "backtest" ? "active" : ""}`} onClick={() => setTab("backtest")}>Backtests ({bts?.length ?? 0})</div>
      </div>
      {tab === "live" ? (
        <>
          {!ok && <div className="banner info">ℹ {perf.note}</div>}
          <div className="grid g4">
            <Tile label="Settled qualified predictions" value={perf.settled_qualified} />
            <Tile label="Win rate" small={!ok} value={pct(perf.win_rate)} />
            <Tile label="Yield (flat)" small={!ok} value={signedPct(perf.yield)} />
            <Tile label="ROI on 100u bank" small={!ok} value={signedPct(perf.roi)} />
            <Tile label="Brier score" small={!ok} value={ok ? num(perf.brier, 4) : INSUFFICIENT} />
            <Tile label="CLV (vs AdmiralBet closing)" small={!ok || perf.summary?.clv_mean == null} value={ok && perf.summary?.clv_mean != null ? signedPct(perf.summary.clv_mean) : INSUFFICIENT} />
          </div>
          {ok && <div className="card" style={{ marginTop: 14 }}><h2>Verdict</h2><div>{perf.summary.verdict}</div>
            <div className="tiny muted">Yield 95% CI: {signedPct(perf.summary.yield_ci95[0])} … {signedPct(perf.summary.yield_ci95[1])} · Max drawdown {num(perf.summary.max_drawdown_units, 1)}u</div></div>}
          <div className="grid g2" style={{ marginTop: 14 }}>
            <div className="card"><h2>Model calibration (all settled selections)</h2>
              {typeof perf.model_calibration_all_selections === "string" ? <div className="muted">{INSUFFICIENT}</div> :
                <><div className="tiny muted">ECE {num(perf.model_calibration_all_selections.ece, 4)} · Brier {num(perf.model_calibration_all_selections.brier, 4)} · n={perf.model_calibration_all_selections.n}</div>
                  <ReliabilityChart table={perf.model_calibration_all_selections.table} /></>}
            </div>
            <div className="card"><h2>Recurring errors</h2>
              {perf.error_patterns.length === 0 ? <div className="muted">No statistically significant error pattern detected (|z| ≥ 2, n ≥ 20 per segment).</div> :
                <ul className="plain">{perf.error_patterns.map((e: any, i: number) => <li key={i}><Badge kind={e.z < 0 ? "bad" : "info"}>z={e.z}</Badge> {e.finding}</li>)}</ul>}
              <div className="tiny muted" style={{ marginTop: 8 }}>The model is never changed automatically from a few results; patterns feed the next controlled retraining + backtest.</div>
            </div>
          </div>
        </>
      ) : (
        <>
          {!bts?.length ? <div className="card muted">No backtests yet. Run training in Settings → Data &amp; Models.</div> : (
            <>
              <div className="row" style={{ marginBottom: 12 }}>
                <select value={btId ?? ""} onChange={(e) => setSel(+e.target.value)}>
                  {bts.map((b) => <option key={b.id} value={b.id}>#{b.id} · {b.sport} · {b.model_version} · {when(b.created_at)}</option>)}</select>
              </div>
              {btId && <BacktestReport id={btId} />}
            </>)}
        </>
      )}
    </Page>
  );
}
