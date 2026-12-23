import { num } from "../../api";
import { DataKind } from "../../components/Numbers";
import { Badge, Empty, ErrorBox, Loading, Section, Tile, useApi } from "../../components/ui";
import { modelName } from "./QuantStudy";

const MARKET: Record<string, string> = { "1x2": "1X2", ou25: "O/U 2.5" };
const PART: Record<string, string> = { A: "A · Team strength", B: "B · Shots and xG", C: "C · Players and line-ups", D: "D · Schedule and fatigue", E: "E · Market prices" };
const d5 = (x: any) => (x == null ? "—" : `${x >= 0 ? "+" : "−"}${Math.abs(x).toFixed(5)}`);
const range = (v: any) => (v?.ci95 ? `${d5(v.ci95[0])} … ${d5(v.ci95[1])}` : "");
const text = (s: string) => (s || "").replace(/`/g, "");
const day = (iso: string) => iso.split("-").reverse().join(".") + ".";

/** The locked test on matches that had not been played when the models were fixed. No preliminary result is ever shown. */
export function FutureTest() {
  const { data: h, error } = useApi("/holdout");
  if (error) return <ErrorBox error={error} />;
  if (!h) return <Loading />;
  if (h.error) return <div className="banner bad">⚠ The locked test cannot be used: {h.error}</div>;
  const next = h.next_checkpoint;
  return (<>
    <div className="grid g4">
      <Tile label="Evaluated checkpoints" value={`${h.evaluated} of ${h.checkpoints.length}`} hint={next ? `next one from ${day(next.evaluate_from)}` : "all done"} />
      <Tile label="Future matches collected" value={h.matches_collected == null ? "—" : h.matches_collected.toLocaleString()} hint={next ? `the next checkpoint needs ${next.min_matches.toLocaleString()}` : undefined} />
      <Tile label="Locked on" small value={day(h.locked_on)} hint={`only matches from ${day(h.first_match_day)} count`} />
      <Tile label="Hypotheses" value={h.hypotheses} hint={`${h.leagues} leagues; written down before the first match`} />
    </div>
    <Section title="Models under test" style={{ marginTop: 14 }}>
      <table><thead><tr><th /><th>Model</th><th>Market</th><th>Status</th><th className="num">Against the market</th><th>Reason</th></tr></thead><tbody>{h.verdicts.map((v: any) => (
        <tr key={v.id}><td className="mono">{v.id}</td><td>{modelName(v.model)}<div className="tiny muted">{text(h.models[v.model])}</div></td><td>{MARKET[v.market] ?? v.market}</td>
          <td><Badge kind={v.status === "MARKET-VALIDATED" ? "good" : "warn"}>{v.status}</Badge></td><td className="num">{v.vs_market ? <>{d5(v.vs_market.delta)}<div className="tiny muted">{range(v.vs_market)}</div></> : "—"}</td><td className="tiny">{v.why}</td></tr>))}
        {h.price_rules.rules.map((r: any) => (<tr key={r.id}><td className="mono">{r.id}</td><td>Price rule<div className="tiny muted">{r.rule}</div></td><td>1X2</td><td><Badge kind="warn">NOT CONFIRMED</Badge></td><td className="num">—</td><td className="tiny">{h.evaluated ? "see the stored result" : "not evaluated yet"}</td></tr>))}</tbody></table>
      <div className="tiny muted" style={{ marginTop: 8 }}>{h.note} Benchmark: {text(h.benchmark).replace(/^Benchmark\. /, "")}</div>
    </Section>
    <Section title="Rules that cannot change"><ul className="plain tiny">{h.rules.map((r: string) => <li key={r}>{r.replace("first_match_day", day(h.first_match_day))}</li>)}</ul>
      <div className="tiny muted" style={{ marginTop: 8 }}>Not a success: {h.not_success.join("; ")}. Fingerprint of the protocol: <span className="mono">{h.sha256.slice(0, 16)}…</span></div></Section>
  </>);
}

function Cell({ v }: { v: any }) {
  if (!v || v.delta == null) return <span className="muted">—</span>;
  const c = v.ci95?.[1] < 0 ? "pos" : v.ci95?.[0] > 0 ? "neg" : "";
  return <span className={c}>{d5(v.delta)}<div className="tiny muted">{range(v)}</div></span>;
}

/** The 0.5.2 experiments: one feature at a time added to the market price, failed ones included. */
export function FeatureStudy() {
  const { data: s, error } = useApi("/experiments-ae");
  if (error) return <ErrorBox error={error} />;
  if (!s) return <Loading />;
  if (!s.rows.length) return <Empty>No published experiment.</Empty>;
  return (<>
    <div className="banner info">ℹ <DataKind kind="HISTORICAL" /> {s.tests} tests on {s.matches?.toLocaleString()} matches: does one more piece of information improve the market price? Passed in both periods: <b>{s.passed}</b>. No such correction of the price is used by the app.</div>
    {Object.keys(PART).map((k) => (<Section key={k} title={PART[k]}>
      <div className="table-wrap"><table><thead><tr><th>Added to the price</th><th>Market</th><th className="num">2014–21</th><th className="num">2021–26</th><th className="num">Matches</th><th className="num">p</th><th>Result</th></tr></thead>
        <tbody>{s.rows.filter((r: any) => r.part === k).map((r: any) => { const c = r.phases.confirmation, d = r.phases.discovery; return (
          <tr key={r.market + r.feature} style={{ opacity: r.control ? 0.65 : 1 }}><td>{r.feature.replace(/^control: /, "")}<div className="tiny muted">against the {r.against}</div></td><td>{MARKET[r.market]}</td>
            <td className="num"><Cell v={d} /></td><td className="num"><Cell v={c} /></td><td className="num">{c?.n?.toLocaleString() ?? "—"}</td><td className="num">{c?.p != null ? num(c.p, 3) : "—"}</td>
            <td>{r.control ? <Badge>{r.control} control</Badge> : <Badge kind={c?.passes && d?.passes ? "good" : "bad"}>{c?.passes && d?.passes ? "passed" : "no proven value"}</Badge>}</td></tr>); })}</tbody></table></div>
    </Section>))}
    <div className="tiny muted" style={{ marginTop: 8 }}>Change of the log loss with a 95% interval; below zero is better. A single green cell is not a proof: with this many tests some are green by chance, so the result uses the Holm correction and both periods. A negative control uses shuffled data and must show nothing. The positive control must show something, which proves that the test can find an effect.</div>
  </>);
}
