import { ReactNode, useState } from "react";
import { num, pct, signedPct, when } from "../../api";
import { Badge, Empty, ErrorBox, JobButton, Loading, Section, Tabs, useApi } from "../../components/ui";

const MODEL: Record<string, string> = {
  market: "Market price (benchmark)", market_recalibrated: "Market, favourite/longshot corrected", nested_choice: "Best residual model so far (nested)",
  "market+elo": "Market + Elo", "market+goals": "Market + goals", "market+team_stats": "Market + goals and shots", "market+pseudo_xg": "Market + pseudo-xG",
  "market+schedule": "Market + rest and schedule", "market+dixon_coles": "Market + Dixon-Coles", "market+all": "Market + everything", "market+all_xgb": "Market + everything (XGBoost)",
  "market+all_lgbm": "Market + everything (LightGBM)", "market+all_catboost": "Market + everything (CatBoost)", dixon_coles: "Dixon-Coles, no market", elo_logit: "Elo, no market",
  team_stats_logit: "Team statistics, no market", all_logit: "Everything, no market", all_xgb: "Everything, no market (XGBoost)", all_lgbm: "Everything, no market (LightGBM)", all_catboost: "Everything, no market (CatBoost)",
};
const MARKET: Record<string, string> = { "1x2": "1X2", ou25: "O/U 2.5" };
const d5 = (x: any) => (x == null ? "—" : `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(5)}`);

/** Interval of the difference to the market. Left of the line = better than the market. */
function Interval({ ci, max }: { ci?: [number, number] | null; max: number }) {
  if (!ci) return null;
  const x = (v: number) => 60 + (Math.max(-max, Math.min(max, v)) / max) * 56;
  const [a, b] = ci.map(x);
  const color = ci[1] < 0 ? "var(--good)" : ci[0] > 0 ? "var(--critical)" : "var(--text-muted)";
  return (
    <svg width={120} height={14} role="img" aria-label={`95% interval ${d5(ci[0])} to ${d5(ci[1])}`}>
      <line x1={60} x2={60} y1={0} y2={14} stroke="var(--axis)" />
      <rect x={a} y={5} width={Math.max(2, b - a)} height={4} rx={2} fill={color} />
    </svg>);
}

function Verdict({ delta, ci, better }: { delta?: number | null; ci?: [number, number] | null; better?: boolean | null }) {
  if (delta == null || !ci) return <Badge>benchmark</Badge>;
  if (better) return <Badge kind="good">better than the market</Badge>;
  if (ci[0] > 0) return <Badge kind="bad">worse than the market</Badge>;
  return <Badge>no proven difference</Badge>;
}

function MarketStudy({ r }: { r: any }) {
  const [mk, setMk] = useState("1x2");
  const [view, setView] = useState("models");
  const m = r.markets[mk];
  const rows = view === "models" ? m.models : m.leagues;
  const max = Math.max(0.0005, ...rows.filter((x: any) => x.ci95 && (view !== "models" || x.name.startsWith("market") || x.name === "nested_choice"))
    .flatMap((x: any) => x.ci95.map(Math.abs)));
  return (<>
    <div className="row" style={{ margin: "10px 0" }}>
      <Tabs value={mk} onChange={setMk} tabs={Object.keys(r.markets).map((k) => [k, MARKET[k] || k])} />
      <Tabs value={view} onChange={setView} tabs={[["models", "Models"], ["leagues", "Leagues"], ["bands", "Odds bands"], ["price", "Price too high?"]]} />
    </div>
    {view === "models" && (<div className="table-wrap"><table>
      <thead><tr><th>Model</th><th className="num">Log loss</th><th className="num">Brier</th><th className="num">Calibration error</th><th className="num">Top pick right</th>
        <th className="num">Against the market</th><th>95% interval</th><th>Result</th></tr></thead>
      <tbody>{[...m.models].sort((a: any, b: any) => a.log_loss - b.log_loss).map((x: any) => (
        <tr key={x.name}><td>{MODEL[x.name] || x.name}</td><td className="num">{num(x.log_loss, 5)}</td><td className="num">{num(x.brier, 4)}</td>
          <td className="num">{pct(x.ece, 2)}</td><td className="num">{pct(x.accuracy)}</td><td className="num">{d5(x.delta)}</td>
          <td><Interval ci={x.ci95} max={max} /></td><td><Verdict delta={x.delta} ci={x.ci95} better={x.better} /></td></tr>))}</tbody></table></div>)}
    {view === "leagues" && (<div className="table-wrap"><table>
      <thead><tr><th>League</th><th className="num">Matches</th><th className="num">Market + everything against the market</th><th>95% interval</th><th>Result</th></tr></thead>
      <tbody>{m.leagues.map((x: any) => (
        <tr key={x.league}><td>{x.league}</td><td className="num">{x.n}</td><td className="num">{d5(x.delta)}</td><td><Interval ci={x.ci95} max={max} /></td>
          <td><Verdict delta={x.delta} ci={x.ci95} better={x.better} /></td></tr>))}</tbody></table></div>)}
    {view === "bands" && (<div className="table-wrap"><table>
      <thead><tr><th>Bet365 odds</th><th className="num">Selections</th><th className="num">Won</th><th className="num">Model said</th><th className="num">Market said</th><th className="num">Yield, betting all</th></tr></thead>
      <tbody>{Object.entries<any>(m.odds_bands || {}).map(([b, x]) => (
        <tr key={b}><td>{b}</td><td className="num">{x.selections}</td><td className="num">{pct(x.win_rate)}</td><td className="num">{pct(x.model_p)}</td><td className="num">{pct(x.market_p)}</td>
          <td className={`num ${x.flat_yield_all_selections >= 0 ? "pos" : "neg"}`}>{signedPct(x.flat_yield_all_selections)}</td></tr>))}</tbody></table></div>)}
    {view === "price" && (<>
      <div className="tiny muted" style={{ marginBottom: 8 }}>1X2 bets on one bookmaker's price when it pays more than the other bookmakers' average says is fair. All bookmakers together. This is history, not a promise.</div>
      <div className="table-wrap"><table>
        <thead><tr><th>Minimum advantage</th><th className="num">Bets</th><th className="num">Won</th><th className="num">Expected</th><th className="num">Yield</th><th className="num">95% CI</th><th className="num">CLV</th><th className="num">Largest drawdown</th><th>Result</th></tr></thead>
        <tbody>{Object.entries<any>(r.soft_book?.pooled || {}).map(([t, x]) => (
          <tr key={t}><td>{pct(+t, 0)}</td><td className="num">{x.bets}</td><td className="num">{pct(x.win_rate)}</td><td className="num">{pct(x.expected_win_rate)}</td>
            <td className={`num ${x.yield >= 0 ? "pos" : "neg"}`}>{signedPct(x.yield)}</td><td className="num tiny">{x.yield_ci95 ? `${signedPct(x.yield_ci95[0])} … ${signedPct(x.yield_ci95[1])}` : "—"}</td>
            <td className="num">{signedPct(x.clv)}</td><td className="num">{num(x.max_drawdown_units, 1)} units</td>
            <td>{x.yield_ci95 && x.yield_ci95[0] > 0 ? <Badge kind="info">positive on history</Badge> : <Badge>profit not proven</Badge>}</td></tr>))}</tbody></table></div>
      <div className="tiny muted" style={{ marginTop: 8 }}>Significant per bookmaker after correction for {r.soft_book?.tests} tests: {r.soft_book?.significant?.length ? r.soft_book.significant.join(", ") : "none"}. {r.soft_book?.note}</div>
    </>)}
    <div className="tiny muted" style={{ marginTop: 8 }}>{m.n.toLocaleString("en")} test matches, seasons {r.test_seasons.join(", ")}, {r.leagues.length} leagues. Bars left of the line are better than the market. “Better” needs to survive the correction for {m.holm_tests} tests.</div>
  </>);
}

function Drift({ r }: { r: any }) {
  if (r.gap_change == null) return null;
  const row = (k: string, v: ReactNode) => <tr key={k}><td className="muted">{k}</td><td className="num">{v}</td></tr>;
  return (<div className="grid g2" style={{ marginTop: 10 }}>
    <table><tbody>
      {row("Model", r.model_version)}{row("New matches", `${r.n_new} (${r.period_new?.join(" to ")})`)}
      {row("Log loss, model / market", `${num(r.model_log_loss, 4)} / ${num(r.market_log_loss, 4)}`)}
      {row("Gap to the market, new matches", d5(r.gap_new))}{row(`Gap to the market, test (${r.n_reference})`, d5(r.gap_reference))}
      {row("Change, 95% CI", `${d5(r.gap_change)} (${d5(r.gap_change_ci95[0])} to ${d5(r.gap_change_ci95[1])})`)}</tbody></table>
    <div className="table-wrap"><table><thead><tr><th>Input</th><th className="num">New</th><th className="num">Test period</th><th>Changed?</th></tr></thead>
      <tbody>{(r.inputs || []).map((x: any) => (<tr key={x.input}><td>{x.input}</td><td className="num">{num(x.new, 3)}</td><td className="num">{num(x.reference, 3)}</td>
        <td>{x.changed_after_holm ? <Badge kind="warn">changed</Badge> : "no"}</td></tr>))}</tbody></table></div>
  </div>);
}

function Candidate({ r }: { r: any }) {
  const ms = Object.entries<any>(r.model_comparison_1x2 || {}).filter(([, x]) => x?.log_loss != null);
  const c = r.decision?.comparison;
  return (<div style={{ marginTop: 10 }}>
    {c?.ci95 && <p>On {c.n_common} common matches with the active model: {d5(c.mean_delta)} log loss, 95% CI {d5(c.ci95[0])} to {d5(c.ci95[1])}.</p>}
    <div className="table-wrap"><table><thead><tr><th>1X2 variant</th><th className="num">Log loss</th><th className="num">Brier</th></tr></thead><tbody>
      {ms.map(([k, x]) => <tr key={k}><td>{k}</td><td className="num">{num(x.log_loss, 4)}</td><td className="num">{num(x.brier, 4)}</td></tr>)}
      {Object.entries<any>(r.market_baselines_1x2 || {}).filter(([, x]) => x?.log_loss != null).map(([k, x]) => <tr key={k}><td className="muted">market: {k}</td><td className="num">{num(x.log_loss, 4)}</td><td className="num">{num(x.brier, 4)}</td></tr>)}
    </tbody></table></div></div>);
}

const TENNIS: Record<string, string> = {
  surface_elo: "Surface Elo", elo_recalibrated: "Elo, confidence corrected (benchmark)", "elo+ranking": "Elo + ranking", "elo+form": "Elo + recent form",
  "elo+opponents": "Elo + opponent strength and surface experience", "elo+serve_return": "Elo + serve and return", "elo+break_points": "Elo + break points",
  "elo+fatigue_rest": "Elo + fatigue and rest", "elo+retired_last": "Elo + retired in the last match", "elo+format": "Elo + match format",
  "elo+all": "Elo + everything", "elo+all_xgb": "Elo + everything (XGBoost)", ranking_only: "Ranking only",
};
const SEGMENT: Record<string, string> = { atp: "ATP", wta: "WTA", "3": "Best of 3", "5": "Best of 5" };

function Tennis({ r }: { r: any }) {
  const rows = Object.entries<any>(r.models).sort(([, a], [, b]) => a.log_loss - b.log_loss);
  const max = Math.max(...rows.flatMap(([, x]) => (x.vs_benchmark ? x.vs_benchmark.ci95.map(Math.abs) : [0])));
  const seg = Object.entries<any>(r["segments_elo+all"] || {}).filter(([k]) => k !== "year").flatMap(([, v]) => Object.entries<any>(v));
  return (<div style={{ marginTop: 10 }}>
    <div className="table-wrap"><table>
      <thead><tr><th>Model</th><th className="num">Log loss</th><th className="num">Brier</th><th className="num">Calibration error</th><th className="num">Favourite won</th>
        <th className="num">Against the benchmark</th><th>95% interval</th><th>Result</th></tr></thead>
      <tbody>{rows.map(([n, x]) => (<tr key={n}><td>{TENNIS[n] || n}</td><td className="num">{num(x.log_loss, 4)}</td><td className="num">{num(x.brier, 4)}</td><td className="num">{pct(x.ece, 1)}</td>
        <td className="num">{pct(x.accuracy_top_pick)}</td><td className="num">{d5(x.vs_benchmark?.delta)}</td><td><Interval ci={x.vs_benchmark?.ci95} max={max} /></td>
        <td>{!x.vs_benchmark ? <Badge>raw rating</Badge> : n === r.benchmark ? <Badge>{x.better_after_holm ? "better than the raw Elo" : "benchmark"}</Badge> : x.better_after_holm ? <Badge kind="info">better forecast</Badge> : x.vs_benchmark.ci95[0] > 0 ? <Badge kind="bad">worse</Badge> : <Badge>no proven difference</Badge>}</td></tr>))}</tbody></table></div>
    <details style={{ marginTop: 8 }}><summary className="tiny muted">Elo + everything by tour, surface and format</summary><div className="table-wrap"><table>
      <thead><tr><th>Part</th><th className="num">Matches</th><th className="num">Against the benchmark</th><th>95% interval</th></tr></thead>
      <tbody>{seg.map(([k, x]) => <tr key={k}><td>{SEGMENT[k] || k}</td><td className="num">{x.n}</td><td className="num">{d5(x.delta)}</td><td><Interval ci={x.ci95} max={max * 1.5} /></td></tr>)}</tbody></table></div></details>
    <div className="tiny muted" style={{ marginTop: 8 }}>{r.evaluated.toLocaleString("en")} test matches, {r.test_years[0]} to {r.test_years[r.test_years.length - 1]}. {r.note} Data: Jeff Sackmann / Tennis Abstract, CC BY-NC-SA 4.0, non-commercial use only.</div>
  </div>);
}

function Record({ meta, sha }: { meta: any; sha?: string }) {
  if (!meta) return null;
  const f = (v: any) => (v == null ? "—" : Array.isArray(v) ? v.join(", ") : String(v));
  const rows: [string, ReactNode][] = [
    ["Data", `${meta.dataset?.matches?.toLocaleString("en")} matches, ${(meta.dataset?.period || []).join(" to ")}`], ["Data hash", meta.dataset?.sha256],
    ["Features / model version", `${f(meta.feature_version)} / ${f(meta.model_version)}`], ["Training", f(meta.periods?.training)], ["Validation", f(meta.periods?.validation)],
    ["Test", f(meta.periods?.test)], ["Parameters", JSON.stringify(meta.parameters)], ["Code commit", meta.code?.commit || "unknown"], ["Source hash", meta.code?.source_sha256 || "unknown"],
    ["App version", meta.app_version], ["Started by / duration", `${meta.trigger}, ${Math.round(meta.seconds)} s`], ...(sha ? [["Result hash", sha] as [string, ReactNode]] : [])];
  return (<details style={{ marginTop: 10 }}><summary className="tiny muted">How this was made</summary>
    <table style={{ marginTop: 6 }}><tbody>{rows.map(([k, v]) => <tr key={k}><td className="muted" style={{ whiteSpace: "nowrap" }}>{k}</td><td className="tiny" style={{ wordBreak: "break-all" }}>{v}</td></tr>)}</tbody></table></details>);
}

export default function Experiments() {
  const { data, error, reload } = useApi("/lab");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const { schedule: s } = data;
  return (<>
    {data.blocked && <div className="banner bad">The active football model is blocked. {data.blocked.headline}</div>}
    <div className="banner info">Next automatic experiment: {data.due.experiment ? `${data.experiments.find((e: any) => e.key === data.due.experiment)?.title} (${data.due.reason})` : `none due (${data.due.reason})`}.
      {" "}{s.research_days ? `Checks every ${s.research_days} days` : "Automatic checks are off"}, {s.candidate_days ? `candidate model every ${s.candidate_days} days` : "automatic candidate training is off"}; both only with new matches. No experiment can activate a model.</div>
    {data.experiments.filter((e: any) => !e.archived).map((e: any) => {
      const r = e.latest || e.published;
      return (<Section key={e.key} title={e.title} style={{ marginTop: 14 }}
        actions={<JobButton kind="" label={`Run now (${e.minutes} min)`} path={`/lab/${e.key}/run`} onDone={reload} />}>
        <p style={{ marginTop: 0 }}>{e.question}</p>
        {!r ? <Empty>Not run on this computer yet.</Empty> : (<>
          <div className="row"><strong>{r.headline}</strong></div>
          <div className="tiny muted" style={{ marginTop: 4 }}>{e.latest ? `Run on this computer, ${when(e.latest.created_at)}` : `Run during development, ${when(r.created_at)}. Shipped with the app; not run on this computer yet`}
            {e.latest && !e.latest.integrity_ok && <> <Badge kind="bad">stored result was changed</Badge></>}</div>
          {e.key === "market_residual" && r.markets && <MarketStudy r={r} />}
          {e.key === "drift" && <Drift r={r} />}
          {e.key === "candidate" && <Candidate r={r} />}
          {e.key === "tennis_features" && <Tennis r={r} />}
          <Record meta={r.meta} sha={e.latest ? e.history[0]?.sha256 : r.result_sha256} />
        </>)}
        <details style={{ marginTop: 6 }}><summary className="tiny muted">Method</summary><p className="tiny">{e.protocol}</p></details>
        {e.history.length > 1 && (<details style={{ marginTop: 6 }}><summary className="tiny muted">All {e.history.length} runs</summary>
          <table style={{ marginTop: 6 }}><tbody>{e.history.map((h: any) => <tr key={h.id}><td className="tiny" style={{ whiteSpace: "nowrap" }}>#{h.id} · {when(h.created_at)}</td><td className="tiny">{h.headline}</td><td className="tiny muted">{h.trigger}</td></tr>)}</tbody></table></details>)}
      </Section>);
    })}
  </>);
}
