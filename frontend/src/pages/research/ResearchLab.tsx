import { useState } from "react";
import { useSearchParams } from "react-router-dom";
import { num, signedPct, when } from "../../api";
import BacktestReport from "../../components/BacktestReport";
import Experiments from "./Experiments";
import { FeatureStudy, FutureTest } from "./FutureTest";
import ModelIntel from "./ModelIntel";
import { Registry, Study } from "./QuantStudy";
import { Badge, Empty, ErrorBox, Loading, Page, Section, Tabs, Tile, useApi } from "../../components/ui";

function Discovery() {
  const [alpha, setAlpha] = useState(0.05);
  const { data, error } = useApi(`/research/discovery?alpha=${alpha}`, [alpha]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return (<>
    <div className="banner info">ℹ {data.method}</div>
    <div className="grid g4">
      <Tile label="Segments tested" value={data.tested} hint={`each with ≥ ${data.min_segment_bets} bets`} />
      <Tile label="Discoveries after correction" value={data.discoveries.length} hint={`Benjamini-Hochberg q ≤ ${alpha}`} />
      <div className="card tile"><div className="label">False discovery rate (α)</div>
        <select style={{ marginTop: 8 }} value={alpha} onChange={(e) => setAlpha(+e.target.value)}>
          <option value={0.01}>0.01</option><option value={0.05}>0.05</option><option value={0.1}>0.10</option></select></div>
    </div>
    <Section title="Segments, most significant first" style={{ marginTop: 14 }}>
      {!data.segments.length ? <Empty>No segment has enough bets to test yet. Backtests (Data & training) and settled paper bets feed this list.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Source</th><th>Sport</th><th>Dimension</th><th>Segment</th><th className="num">Bets</th><th className="num">Yield</th>
            <th className="num">95% CI</th><th className="num">p</th><th className="num">q (BH)</th><th className="num">p (Bonferroni)</th><th>Result</th></tr></thead>
          <tbody>{data.segments.map((s: any, i: number) => (
            <tr key={i}><td><span className={`label-strip ${s.source === "paper" ? "sim" : "bt"}`}>{s.source}</span></td><td>{s.sport}</td><td>{s.dimension}</td><td>{s.segment}</td>
              <td className="num">{s.n}</td><td className={`num ${s.yield > 0 ? "pos" : "neg"}`}>{signedPct(s.yield)}</td>
              <td className="num tiny">{s.ci95 ? `${signedPct(s.ci95[0])} … ${signedPct(s.ci95[1])}` : "—"}</td>
              <td className="num">{num(s.p, 4)}</td><td className="num">{num(s.q_bh, 4)}</td><td className="num">{num(s.p_bonferroni, 4)}</td>
              <td>{s.discovery ? <Badge kind="good">hypothesis to test forward</Badge> : <Badge>not significant</Badge>}</td></tr>))}
          </tbody></table></div>)}
      <div className="tiny muted" style={{ marginTop: 8 }}>A discovery never changes the model or the filter automatically. Backtest segments share data with model selection, so only forward paper results can confirm one. Obscure leagues are not assumed to be more profitable.</div>
    </Section>
  </>);
}

function Backtests() {
  const { data: bts, error } = useApi<any[]>("/backtests");
  const [sel, setSel] = useState<number | null>(null);
  if (error) return <ErrorBox error={error} />;
  if (!bts) return <Loading />;
  if (!bts.length) return <div className="card muted">No backtests yet. Run a training under Data & training.</div>;
  const btId = sel ?? bts[0].id;
  return (<>
    <div className="row" style={{ marginBottom: 12 }}>
      <span className="label-strip bt">Backtest · simulated on history · not money</span>
      <select value={btId} onChange={(e) => setSel(+e.target.value)}>
        {bts.map((b) => <option key={b.id} value={b.id}>#{b.id} · {b.sport} · {b.model_version} · {when(b.created_at)}</option>)}</select>
    </div>
    <BacktestReport id={btId} />
  </>);
}

const TABS: [string, string][] = [["registry", "Model registry"], ["future", "Test on future matches"], ["features", "Features A–E"], ["study", "Football study 0.5.0"], ["experiments", "Experiments"], ["backtests", "Backtests"], ["discovery", "Segments (corrected)"], ["training", "Data & training"]];

export default function ModelResearch() {
  const [sp, setSp] = useSearchParams();
  const tab = TABS.some(([k]) => k === sp.get("tab")) ? sp.get("tab")! : "registry";
  return (
    <Page title="Model Research" sub="Every football model that was tried, with its result against the market, the experiments that run on a schedule and the controlled training.">
      <Tabs value={tab} onChange={(t) => setSp({ tab: t })} tabs={TABS} />
      {tab === "registry" ? <Registry /> : tab === "future" ? <FutureTest /> : tab === "features" ? <FeatureStudy /> : tab === "study" ? <Study /> : tab === "experiments" ? <Experiments /> : tab === "backtests" ? <Backtests /> : tab === "discovery" ? <Discovery /> : <ModelIntel />}
    </Page>
  );
}
