import { useState } from "react";
import { Link } from "react-router-dom";
import { INSUFFICIENT, num, pct, post, signedPct, when } from "../../api";
import { ReliabilityChart } from "../../components/Charts";
import { Badge, Empty, ErrorBox, ExportButton, Loading, Page, Section, Tile, refreshAll, useApi } from "../../components/ui";

const isNum = (v: any) => typeof v === "number" && !Number.isNaN(v);

function RealBets() {
  const { data: bets, reload } = useApi<any[]>("/bets");
  const [stake, setStake] = useState("");
  const [odds, setOdds] = useState("");
  const [msg, setMsg] = useState<string | null>(null);
  const add = async () => {
    try {
      const r = await post("/bets", { stake: Number(stake), total_odds: Number(odds) });
      setMsg(r.warnings?.length ? `Recorded. ${r.warnings.join(" ")}` : "Recorded.");
      setStake(""); setOdds(""); reload(); refreshAll();
    } catch (e: any) { setMsg(e.message); }
  };
  const settle = async (id: number, status: string, payout_odds?: number) => {
    try { await post(`/bets/${id}/settle`, payout_odds ? { status, payout_odds } : { status }); setMsg(null); }
    catch (e: any) { setMsg(e.message); }
    reload(); refreshAll();
  };
  // a won ticket with a void (push) leg pays the product of the other legs' odds, as the bookmaker settled it
  const settleReduced = (id: number, recorded: number) => {
    const v = window.prompt(`Ticket won with a void leg: odds it actually paid at (> 1 and ≤ ${recorded}):`);
    if (!v) return;
    const po = Number(v.replace(",", "."));
    if (!(po > 1 && po <= recorded)) { setMsg(`Payout odds must be > 1 and ≤ ${recorded}.`); return; }
    settle(id, "won", po);
  };
  // a settled bet is never re-settled; a mistake is corrected with a reason (stored in the audit log)
  const correct = async (id: number, current: string) => {
    const status = window.prompt(`Bet #${id} is settled as "${current}". Correct it to (won / lost / void):`);
    if (!status || !["won", "lost", "void"].includes(status.trim())) return;
    const reason = window.prompt("Reason for the correction (min. 5 characters, stored in the audit log):");
    if (!reason || reason.trim().length < 5) return;
    try { await post(`/bets/${id}/correct`, { status: status.trim(), reason }); setMsg("Corrected and logged."); }
    catch (e: any) { setMsg(e.message); }
    reload(); refreshAll();
  };
  return (<>
    <div className="row" style={{ marginTop: 12 }}>
      <input type="number" min="0" step="0.5" placeholder="Stake you placed" value={stake} onChange={(e) => setStake(e.target.value)} style={{ width: 150 }} />
      <input type="number" min="1.01" step="0.01" placeholder="Total odds" value={odds} onChange={(e) => setOdds(e.target.value)} style={{ width: 120 }} />
      <button className="btn small" disabled={!(Number(stake) > 0 && Number(odds) > 1)} onClick={add}>Record a bet I placed</button>
      {msg && <span className="tiny muted">{msg}</span>}
    </div>
    {!bets ? <Loading /> : !bets.length ? <Empty>No real bets recorded. The app never places bets; record here what you placed yourself on AdmiralBet.</Empty> : (
      <table style={{ marginTop: 10 }}><thead><tr><th>#</th><th>Recorded</th><th>Ticket</th><th className="num">Stake</th><th className="num">Odds</th><th>Status</th><th /></tr></thead>
        <tbody>{bets.map((b) => (
          <tr key={b.id}><td>{b.id}</td><td className="tiny">{when(b.created_at)}</td><td className="tiny">{b.ticket_id ? `#${b.ticket_id}` : "—"}</td>
            <td className="num">{num(b.stake)}</td><td className="num">{num(b.total_odds)}{b.payout_odds && b.payout_odds !== b.total_odds ? <div className="tiny muted">paid at {num(b.payout_odds)}</div> : null}</td>
            <td><Badge kind={b.status === "won" ? "good" : b.status === "lost" ? "bad" : ""}>{b.status}</Badge></td>
            <td>{b.status === "open" && <span className="row" style={{ gap: 4 }}>
              <button className="btn small" onClick={() => settle(b.id, "won")}>Won</button>
              <button className="btn small" title="Won, but a leg was void (push): enter the reduced odds it paid at" onClick={() => settleReduced(b.id, b.total_odds)}>Won (void leg)…</button>
              <button className="btn small" onClick={() => settle(b.id, "lost")}>Lost</button>
              <button className="btn small" onClick={() => settle(b.id, "void")}>Void</button></span>}
              {b.status !== "open" && <button className="btn small ghost" title="Settled bets cannot be re-settled; corrections need a reason" onClick={() => correct(b.id, b.status)}>Correct…</button>}</td></tr>))}
        </tbody></table>)}
  </>);
}

export default function PerformanceCenter() {
  const { data, error } = useApi("/performance/center");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const p = data.paper.stats, r = data.real.stats, t = data.tracked.stats;
  const pOk = !!p.flat, tOk = t.status === "ok";
  return (
    <Page title="Performance Center" sub="Separate records for real, paper, backtest and tracked results. Simulated results are never added to, or shown as, real money."
      actions={<><ExportButton dataset="real_bets" label="Export real bets" /><ExportButton dataset="paper_bets" label="Export paper bets" /></>}>
      <Section title={<><span className="label-strip real">Real · actual money</span></>}>
        <div className="tiny muted" style={{ marginBottom: 10 }}>{data.real.label}</div>
        <div className="grid g4">
          <Tile label="Bets recorded" value={r.n_total} hint={`${r.n_open} open · ${r.n_settled} settled`} />
          <Tile label="Profit / loss (settled)" value={num(r.profit)} hint={`staked ${num(r.staked_settled)}`} />
          <Tile label="Yield" small={!isNum(r.yield_)} value={isNum(r.yield_) ? signedPct(r.yield_) : INSUFFICIENT} hint="shown from 30 settled bets" />
          <Tile label="Open exposure" value={num(r.open_exposure)} />
        </div>
        <RealBets />
      </Section>

      <Section title={<span className="label-strip sim">Paper · simulated · not money</span>} actions={<Link to="/paper">Full ledger →</Link>}>
        <div className="tiny muted" style={{ marginBottom: 10 }}>{data.paper.label}</div>
        <div className="grid g4">
          <Tile label="Paper bets" value={p.n_total} hint={`${p.n_open} open · ${p.n_settled} settled`} />
          <Tile label="Yield (flat)" small={!pOk} value={pOk ? signedPct(p.flat.yield) : INSUFFICIENT}
            hint={pOk ? `95% CI ${signedPct(p.flat.yield_ci95[0])} … ${signedPct(p.flat.yield_ci95[1])}` : `stats from ${p.min_for_stats} settled`} />
          <Tile label="CLV vs AdmiralBet closing" small={!pOk || p.clv?.mean == null} value={pOk && p.clv?.mean != null ? signedPct(p.clv.mean) : INSUFFICIENT} />
          <Tile label="Ledger integrity" value={p.chain?.ok ? <Badge kind="good">verified</Badge> : <Badge kind="bad">BROKEN</Badge>} />
        </div>
        <div className="tiny" style={{ marginTop: 10 }}>{p.verdict}</div>
        {p.validation && <div style={{ marginTop: 10 }}>
          <div><b>Validation:</b> <Badge kind={p.validation.status === "NOT VALIDATED" ? "warn" : "good"}>{p.validation.status}</Badge> <span className="tiny muted">{p.validation.note}</span></div>
          <ul className="plain tiny" style={{ marginTop: 6 }}>{p.validation.checks.map((c: any) => (
            <li key={c.criterion}>{c.passed ? "✓" : "✗"} {c.criterion.replace(/_/g, " ")}: {c.detail}</li>))}</ul>
        </div>}
      </Section>

      <Section title={<span className="label-strip sim">Paper · rules without a model · not money</span>}>
        <table><thead><tr><th>Strategy</th><th className="num">Recorded</th><th className="num">Settled</th><th className="num">Yield (95% CI)</th><th className="num">CLV</th><th>Status</th></tr></thead>
          <tbody>{[data.paper_consensus, data.paper_predicted_close].filter(Boolean).map((x: any) => (<tr key={x.stats.strategy}><td>{x.stats.strategy_name}<div className="tiny muted">{x.rule}</div></td><td className="num">{x.stats.n_total}</td><td className="num">{x.stats.n_settled}</td>
            <td className="num">{x.stats.flat ? <>{signedPct(x.stats.flat.yield)}<div className="tiny muted">{signedPct(x.stats.flat.yield_ci95[0])} … {signedPct(x.stats.flat.yield_ci95[1])}</div></> : INSUFFICIENT}</td>
            <td className="num">{x.stats.clv?.mean != null ? signedPct(x.stats.clv.mean) : "—"}</td><td><Badge kind={x.stats.validation.status === "NOT VALIDATED" ? "warn" : "good"}>{x.stats.validation.status}</Badge></td></tr>))}</tbody></table>
      </Section>

      <Section title={<span className="label-strip bt">Backtest · simulated on history · not money</span>} actions={<Link to="/models?tab=backtests">Model Research →</Link>}>
        <div className="tiny muted" style={{ marginBottom: 10 }}>{data.backtest.label}</div>
        {!data.backtest.runs.length ? <Empty>No backtests yet.</Empty> : (
          <table><thead><tr><th>Sport</th><th>Model</th><th>Run</th><th>Headline metrics</th></tr></thead>
            <tbody>{data.backtest.runs.map((b: any) => (
              <tr key={b.id}><td style={{ textTransform: "capitalize" }}>{b.sport}{b.sport !== "football" && <div className="tiny muted">archive</div>}</td><td className="mono tiny">{b.model_version}</td><td className="tiny">#{b.id} · {when(b.created_at)}</td>
                <td className="tiny">{Object.entries(b.metrics || {}).filter(([, v]) => isNum(v)).slice(0, 5)
                  .map(([k, v]: any) => `${k.replace(/_/g, " ")} ${Number.isInteger(v) ? v : Math.abs(v) < 1 ? num(v, 4) : num(v, 1)}`).join(" · ") || "—"}
                  {b.metrics?.verdict && <div className="muted">{b.metrics.verdict}</div>}</td></tr>))}
            </tbody></table>)}
      </Section>

      <Section title={<span className="label-strip sim">Tracked predictions · flat 1 unit · not money</span>}>
        <div className="tiny muted" style={{ marginBottom: 10 }}>{data.tracked.label}</div>
        {!tOk && <div className="banner info">ℹ {t.note}</div>}
        <div className="grid g4">
          <Tile label="Settled qualified predictions" value={t.settled_qualified} />
          <Tile label="Win rate" small={!tOk} value={pct(t.win_rate)} />
          <Tile label="Yield (flat)" small={!tOk} value={signedPct(t.yield)} />
          <Tile label="Brier score" small={!tOk} value={tOk ? num(t.brier, 4) : INSUFFICIENT} />
        </div>
        {tOk && t.summary && <div className="tiny" style={{ marginTop: 10 }}>{t.summary.verdict}</div>}
        <div className="grid g2" style={{ marginTop: 14 }}>
          <div><h3>Calibration (all settled selections)</h3>
            {typeof t.model_calibration_all_selections === "string" || !t.model_calibration_all_selections ? <div className="muted">{INSUFFICIENT}</div> :
              <><div className="tiny muted">ECE {num(t.model_calibration_all_selections.ece, 4)} · n={t.model_calibration_all_selections.n}</div>
                <ReliabilityChart table={t.model_calibration_all_selections.table} /></>}</div>
          <div><h3>Recurring errors</h3>
            {!t.error_patterns?.length ? <div className="muted tiny">No error pattern after correcting for multiple testing ({t.error_patterns_tests?.n_tested ?? 0} segments with n ≥ 20 tested; Benjamini-Hochberg, false discovery rate {Math.round((t.error_patterns_tests?.fdr ?? 0.05) * 100)}%).</div> :
              <ul className="plain">{t.error_patterns.map((e: any, i: number) => <li key={i}><Badge kind={e.z < 0 ? "bad" : "info"}>z={e.z} · q={Number(e.q_value).toFixed(3)}</Badge> {e.finding}</li>)}</ul>}
            <div className="tiny muted" style={{ marginTop: 8 }}>Patterns feed the next controlled retraining and backtest; the model never changes automatically.</div></div>
        </div>
      </Section>
    </Page>
  );
}
