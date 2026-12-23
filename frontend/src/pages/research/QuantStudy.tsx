import { Fragment, useState } from "react";
import { num, pct, signedPct, when } from "../../api";
import { Evidence } from "../sports/Archive";
import { Badge, Empty, ErrorBox, Loading, Section, Tile, useApi } from "../../components/ui";

const NAMES: Record<string, string> = {
  dixon_coles: "Dixon-Coles, refitted weekly", dixon_coles_shots: "Dixon-Coles with shots on target", dynamic_dixon_coles: "Dynamic Dixon-Coles", dynamic_dixon_coles_plus: "Dynamic Dixon-Coles, extended", blend_mean: "Mean of the models", stacking: "Stacked models", lgbm: "LightGBM", xgb: "XGBoost", catboost: "CatBoost", forest: "Random forest",
  elo_basic: "Elo, one rating", elo_margin: "Elo with goal margin", elo_venue: "Elo, home and away", elo_perf: "Elo with performance", elo_all: "Elo, all parts",
};
export const modelName = (m: string) => NAMES[m] || m.replace(/_/g, " ").replace(/^market\+/, "market + ").replace(/^expected close:/, "expected close: ");
const d5 = (x: any) => (x == null ? "—" : `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(5)}`);
const VK: Record<string, "good" | "warn" | "bad" | ""> = { CONFIRMED: "good", "PARTLY CONFIRMED": "warn", "NOT CONFIRMED": "bad" };
const SK: Record<string, "good" | "info" | ""> = { ACTIVE: "good", CANDIDATE: "info", RETIRED: "" };

/** Models that start from the price are compared with that same price. */
const vsMarket = (ph?: any) => ph?.vs_market ?? (ph?.reference === "market price" ? ph.vs_ref : null);

/** Difference to the market in one phase: negative is better. Green only when the whole interval is below zero. */
function Diff({ v }: { v?: any }) {
  if (!v) return <span className="muted">—</span>;
  const c = v.ci95?.[1] < 0 ? "pos" : v.ci95?.[0] > 0 ? "neg" : "";
  return <span className={c}>{d5(v.delta)}<div className="tiny muted">{v.ci95 ? `${d5(v.ci95[0])} … ${d5(v.ci95[1])}` : ""}</div></span>;
}

export function Registry() {
  const { data, error } = useApi("/quant");
  const { data: own } = useApi("/sports/football");
  const [mk, setMk] = useState("1X2");
  const [st, setSt] = useState("all");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const markets = Array.from(new Set(data.registry.map((r: any) => r.market))) as string[];
  const s = data.study.summary;
  const rows = data.registry.filter((r: any) => r.market === mk && (st === "all" || r.status === st))
    .sort((a: any, b: any) => (vsMarket(a.phases.confirmation)?.delta ?? 9) - (vsMarket(b.phases.confirmation)?.delta ?? 9));
  return (<>
    <div className="grid g4">
      <Tile label="Models tested" value={s.models_tested} hint={`${data.study.dataset.matches.toLocaleString()} matches, ${data.study.dataset.leagues} leagues`} />
      <Tile label="Market-validated" value={s.market_validated} hint="only the locked test on future matches can give this status" />
      <Tile label="Better forecast than the average price" value={s.better_forecast_than_market.length} hint="expected closing price only, by a very small amount" />
      <Tile label="Proven profit" value={s.proven_profit ? "yes" : "NO"} hint="so the correct answer stays NO BET" />
    </div>
    <Section style={{ marginTop: 14 }} title="Models on this computer">
      {!data.local_models.length && !data.closing_model ? <Empty>No model is trained yet.</Empty> : (<table><thead><tr><th>Model</th><th>Status</th><th>Against the market</th><th>Used for</th></tr></thead><tbody>
        {data.local_models.map((m: any) => (<tr key={m.model}><td className="mono">{m.model}<div className="tiny muted">{when(m.created_at)}</div></td><td><Badge kind={SK[m.status]}>{m.status}</Badge></td>
          <td><Badge kind={m.validation === "MARKET-VALIDATED" ? "good" : "warn"}>{m.validation}</Badge>{m.why && <div className="tiny muted">{m.why}</div>}</td><td className="tiny">{m.status === "ACTIVE" ? "forecast next to the market; it moves a probability only with proven weight" : "nothing"}</td></tr>))}
        {data.closing_model && <tr><td className="mono">{data.closing_model.version}<div className="tiny muted">expected closing price</div></td><td><Badge kind="info">{data.closing_model.status}</Badge></td><td><Badge kind="warn">{data.closing_model.validation}</Badge></td><td className="tiny">{data.closing_model.used_for}</td></tr>}</tbody></table>)}
      <div className="tiny muted" style={{ marginTop: 8 }}>ACTIVE = used by the app. CANDIDATE = kept for research. RETIRED = replaced or worse. A model becomes active only through its own test and an entry in the audit log, never because one experiment went well.</div>
    </Section>
    <Section title="Does the active model add anything to AdmiralBet's price?">{own ? <Evidence rows={own.evidence} /> : <Loading />}</Section>
    <Section title={<>Tested models <span className="tiny muted">· {rows.length}</span></>} actions={<><select aria-label="Market" value={mk} onChange={(e) => setMk(e.target.value)}>{markets.map((m) => <option key={m}>{m}</option>)}</select>
      <select aria-label="Status" value={st} onChange={(e) => setSt(e.target.value)}><option value="all">All</option><option>CANDIDATE</option><option>RETIRED</option></select></>}>
      <div className="table-wrap"><table><thead><tr><th>Model</th><th>Status</th><th className="num">Log loss</th><th className="num">Brier</th><th className="num">Calibration error</th><th className="num">Against the market, 2014–21</th><th className="num">Against the market, 2021–26</th><th>Reason</th></tr></thead>
        <tbody>{rows.map((r: any) => { const c = r.phases.confirmation || {}; return (<tr key={r.model + r.market}><td>{modelName(r.model)}<div className="tiny muted">{r.family}{r.uses_market_price ? ", uses the market price" : ", no price"}</div></td>
          <td><Badge kind={SK[r.status]}>{r.status}</Badge><div style={{ marginTop: 4 }}><Badge kind={r.validation === "MARKET-VALIDATED" ? "good" : "warn"}>{r.validation}</Badge></div></td>
          <td className="num">{num(c.log_loss, 5)}</td><td className="num">{num(c.brier, 4)}</td><td className="num">{c.ece == null ? "—" : pct(c.ece, 2)}</td>
          <td className="num"><Diff v={vsMarket(r.phases.discovery)} /></td><td className="num"><Diff v={vsMarket(c)} /></td><td className="tiny" style={{ maxWidth: 260 }}>{r.why}</td></tr>); })}</tbody></table></div>
      <div className="tiny muted" style={{ marginTop: 8 }}>Difference of the log loss with a 95% interval; below zero is better. Models with context were measured on fewer leagues, so their log loss cannot be compared with the others, only the difference can. Green in both columns is needed, and also after the correction for the number of models tested. {data.study.rule}</div>
    </Section>
  </>);
}

const pick = (v: any) => (v && typeof v === "object" && "delta" in v ? v : null);

/** Every published number of a hypothesis, whatever its nesting, as "where: value [interval]". */
function flatten(o: any, path: string[] = []): [string, any][] {
  if (o == null) return [];
  if (typeof o !== "object") return [[path.join(" · "), o]];
  if (Array.isArray(o)) return [[path.join(" · "), o.map((x) => (typeof x === "number" ? num(x, 4) : x)).join(" … ")]];
  if (pick(o)) return [[path.join(" · "), o]];
  return Object.entries(o).flatMap(([k, v]) => flatten(v, [...path, k.replace(/_/g, " ")]));
}

export function Study() {
  const { data, error } = useApi("/quant");
  const [open, setOpen] = useState<string | null>(null);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const s = data.study, cb = s.closing_benchmark, money = s.movement_money;
  return (<>
    <div className="banner info">ℹ {s.dataset.matches.toLocaleString()} matches, {s.dataset.period[0]} to {s.dataset.period[1]}. Every season is forecast only from earlier ones. Discovery: {s.phases.discovery.matches.toLocaleString()} matches. Confirmation on later seasons: {s.phases.confirmation.matches.toLocaleString()}. The hypotheses were written down before the calculation.</div>
    <Section title="Hypotheses">
      <table><thead><tr><th /><th>Hypothesis</th><th>Result</th><th>Meaning</th><th /></tr></thead><tbody>{s.hypotheses.map((h: any) => (<Fragment key={h.id}>
        <tr><td className="mono">{h.id}</td><td>{h.claim}</td><td><Badge kind={VK[h.verdict]}>{h.verdict}</Badge></td><td className="tiny">{h.meaning}</td>
          <td><button className="btn small" onClick={() => setOpen(open === h.id ? null : h.id)}>{open === h.id ? "Hide" : "Numbers"}</button></td></tr>
        {open === h.id && <tr><td /><td colSpan={4}><table><thead><tr><th>Test</th><th className="num">Change of the log loss, or value</th><th className="num">95% interval</th><th className="num">p</th></tr></thead><tbody>{flatten(h.evidence).map(([k, v]) => (
          <tr key={k}><td className="tiny">{k}</td><td className="num">{pick(v) ? d5(v.delta) : typeof v === "number" ? num(v, 4) : String(v)}</td><td className="num tiny">{pick(v)?.ci95 ? `${d5(v.ci95[0])} … ${d5(v.ci95[1])}` : ""}</td><td className="num">{pick(v)?.p != null ? num(v.p, 4) : ""}</td></tr>))}</tbody></table></td></tr>}
      </Fragment>))}</tbody></table>
      <div className="tiny muted" style={{ marginTop: 8 }}>{s.rule} p values before the Holm correction; the verdict uses the corrected ones.</div>
    </Section>
    <Section title="What a better price would have been worth">
      <div className="table-wrap"><table><thead><tr><th>Rule, simulated on past prices of single bookmakers</th><th>Phase</th><th className="num">Bets</th><th className="num">Yield (95% interval)</th><th className="num">CLV (95% interval)</th><th className="num">Largest drawdown</th></tr></thead>
        <tbody>{Object.entries(money).flatMap(([rule, by]: any) => Object.entries(by).flatMap(([ev, ph]: any) => Object.entries(ph || {}).filter(([, v]: any) => v?.bets).map(([p, v]: any) => (
          <tr key={rule + ev + p}><td className="tiny">{rule.replace(/_/g, " ")}, value from {(+ev * 100).toFixed(0)}%</td><td className="tiny">{p}</td><td className="num">{v.bets.toLocaleString()}</td>
            <td className="num"><span className={v.yield_ci95[0] > 0 ? "pos" : ""}>{signedPct(v.yield)}</span><div className="tiny muted">{signedPct(v.yield_ci95[0])} … {signedPct(v.yield_ci95[1])}</div></td>
            <td className="num">{signedPct(v.clv)}<div className="tiny muted">{signedPct(v.clv_ci95[0])} … {signedPct(v.clv_ci95[1])}</div></td><td className="num">{num(v.max_drawdown_units, 0)} units</td></tr>))))}</tbody></table></div>
      <div className="tiny muted" style={{ marginTop: 8 }}>Historical simulation, not money and not AdmiralBet prices. The closing price beats the price before the match by {Math.abs(cb["1x2"].vs_market.delta).toFixed(5)} (1X2): that is the largest advantage anybody could have had from waiting.</div>
    </Section>
    <div className="tiny muted">Data: {s.dataset.source}; {s.dataset.context_source}. Data fingerprint {s.dataset.sha256.slice(0, 16)}…</div>
  </>);
}

