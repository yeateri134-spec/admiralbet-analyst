import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { num, post, signedPct, when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Modal, Page, Section, Tabs, Tile, useApi } from "../../components/ui";

const ST: Record<string, "good" | "warn" | "info" | ""> = { UNVERIFIED: "warn", TRACKED: "info", "PROVEN VALUE": "good" };
const CAT: Record<string, "good" | "warn" | "bad" | "info" | ""> = { CONNECTED: "good", "NEEDS YOUR KEY": "warn", "KEY ENTERED, NOT CONFIRMED": "info", "RESEARCH ONLY": "info", "MANUAL ENTRY ONLY": "", "NOT CONNECTED": "", UNAVAILABLE: "bad" };

const range = (c: any) => (c ? <div className="tiny muted">{signedPct(c[0])} … {signedPct(c[1])}</div> : null);

function Groups({ title, g }: { title: string; g: Record<string, any> }) {
  const rows = Object.entries(g);
  return rows.length ? (<><h3 style={{ marginTop: 12 }}>{title}</h3><table><thead><tr><th /><th className="num">Tips</th><th className="num">Settled</th><th className="num">Won / lost</th><th className="num">ROI</th><th className="num">CLV</th></tr></thead>
    <tbody>{rows.map(([k, x]) => (<tr key={k}><td>{k}</td><td className="num">{x.tips}</td><td className="num">{x.settled}</td><td className="num">{x.won} / {x.lost}</td><td className="num">{signedPct(x.roi)}</td><td className="num">{signedPct(x.clv)}</td></tr>))}</tbody></table></>) : null;
}

const OK = (v: boolean | null) => (v === null ? <Badge>not known</Badge> : v ? <Badge kind="good">yes</Badge> : <Badge kind="warn">no</Badge>);

function SourceDetail({ s, all, onDone }: { s: any; all: any[]; onDone: () => void }) {
  const [err, setErr] = useState<string | null>(null);
  const [total, setTotal] = useState("");
  const send = async (path: string, b: any) => { setErr(null); try { await post(path, b); setTotal(""); onDone(); } catch (e: any) { setErr(e.message); } };
  const save = (b: any) => send(`/intel/sources/${s.id}`, b);
  return (<>
    <div><Badge kind={ST[s.status]}>{s.status}</Badge> {s.type_label}{s.url && <> · <a href={s.url} target="_blank" rel="noreferrer">{s.url}</a></>}</div>
    {s.missing_for_verification.length > 0 && <div className="banner warn" style={{ marginTop: 10 }}><div>Not verified, because:<ul className="plain">{s.missing_for_verification.map((x: string) => <li key={x}>{x}</li>)}</ul></div></div>}
    <div className="grid g4" style={{ marginTop: 10 }}>
      <Tile label="Own tips that count" value={s.tips} hint={`of ${s.stored} stored; not counted: ${s.repeated_tips} repeated, ${s.copied_tips} copied, ${s.entered_after_kickoff} entered after kick-off`} />
      <Tile label="Settled" value={s.settled} hint={`${s.won} won · ${s.lost} lost`} />
      <Tile label="ROI at a checked price" value={signedPct(s.roi)} hint={s.roi_ci95 ? `95% CI ${signedPct(s.roi_ci95[0])} … ${signedPct(s.roi_ci95[1])}` : `${s.with_checked_odds} tips with a checked price`} />
      <Tile label="CLV" value={signedPct(s.clv)} hint={`${s.clv_n} tips with a closing price`} />
    </div>
    <h3 style={{ marginTop: 12 }}>How reliable is the record</h3>
    <table><tbody>{s.reliability.map((r: any) => (<tr key={r.key}><td>{r.title}</td><td>{OK(r.ok)}</td><td className="tiny">{r.text}</td></tr>))}</tbody></table>
    <Groups title="By market" g={s.by_market} /><Groups title="By league" g={s.by_league} />
    <div className="row" style={{ marginTop: 12 }}>
      <label className="row tiny"><input type="checkbox" checked={s.history_complete} onChange={(e) => save({ history_complete: e.target.checked })} /> I record every tip of this source, also the lost ones</label>
      <label className="row tiny">Repeats the tips of <select value={s.copies_of ?? ""} onChange={(e) => save(e.target.value ? { copies_of: +e.target.value } : { clear_copy: true })}><option value="">nobody</option>
        {all.filter((x) => x.id !== s.id).map((x) => <option key={x.id} value={x.id}>{x.name}</option>)}</select></label></div>
    <div className="row" style={{ marginTop: 12 }}><label className="row tiny">Number of football tips the source itself shows now <input value={total} onChange={(e) => setTotal(e.target.value)} style={{ width: 90 }} /></label>
      <button className="btn small" disabled={!/^\d+$/.test(total)} onClick={() => send(`/intel/sources/${s.id}/count`, { published_total: +total })}>Store number</button>
      <span className="tiny muted">Two such numbers show whether every tip in between is stored here.</span></div>
    <ErrorBox error={err} />
  </>);
}

function AddSource({ types, onDone }: { types: Record<string, string>; onDone: () => void }) {
  const [f, setF] = useState({ name: "", type: "tipster_platform", url: "", note: "" });
  const [err, setErr] = useState<string | null>(null);
  const on = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  return (<><div className="form-grid">
    <label>Name<input value={f.name} onChange={on("name")} /></label>
    <label>Kind<select value={f.type} onChange={on("type")}>{Object.entries(types).map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
    <label>Public address<input value={f.url} onChange={on("url")} placeholder="https://" /></label>
    <label>Note<input value={f.note} onChange={on("note")} /></label></div>
    <button className="btn" style={{ marginTop: 10 }} disabled={f.name.trim().length < 2} onClick={async () => { setErr(null); try { await post("/intel/sources", f); setF({ ...f, name: "", url: "", note: "" }); onDone(); } catch (e: any) { setErr(e.message); } }}>Add source</button>
    <ErrorBox error={err} /></>);
}

const SELS: Record<string, [string, string][]> = { "1X2": [["1", "home win"], ["X", "draw"], ["2", "away win"]], DC: [["1X", "1X"], ["12", "12"], ["X2", "X2"]], OU: [["O", "over"], ["U", "under"]], BTTS: [["Y", "yes"], ["N", "no"]] };

function AddTip({ sources, onDone }: { sources: any[]; onDone: () => void }) {
  const { data: ev } = useApi<any[]>("/matches?hours=168");
  const [f, setF] = useState<any>({ source_id: "", event_id: "", published_at: "", market: "1X2", selection: "1", line: "", odds: "", reason: "", original_text: "", url: "" });
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [csv, setCsv] = useState("");
  const [rep, setRep] = useState<any>(null);
  const on = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const save = async () => {
    setErr(null); setMsg(null);
    try {
      await post("/intel/tips", { ...f, source_id: +f.source_id, event_id: +f.event_id, line: f.market === "OU" ? +f.line : "", odds: f.odds ? +String(f.odds).replace(",", ".") : "", published_at: f.published_at ? new Date(f.published_at).toISOString() : "" });
      setMsg("Stored."); setF({ ...f, original_text: "", reason: "", odds: "" }); onDone();
    } catch (e: any) { setErr(e.message); }
  };
  return (<><div className="form-grid">
    <label>Source<select value={f.source_id} onChange={on("source_id")}><option value="">choose…</option>{sources.map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}</select></label>
    <label>Match<select value={f.event_id} onChange={on("event_id")}><option value="">choose…</option>{(ev || []).map((e) => <option key={e.id} value={e.id}>{e.home} – {e.away}</option>)}</select></label>
    <label>Published<input type="datetime-local" value={f.published_at} onChange={on("published_at")} /></label>
    <label>Market<select value={f.market} onChange={(e) => setF({ ...f, market: e.target.value, selection: SELS[e.target.value][0][0], line: e.target.value === "OU" ? "2.5" : "" })}><option value="1X2">1X2</option><option value="DC">Double chance</option><option value="OU">Goals over/under</option><option value="BTTS">Both teams to score</option></select></label>
    <label>Selection<select value={f.selection} onChange={on("selection")}>{SELS[f.market].map(([k, v]) => <option key={k} value={k}>{v}</option>)}</select></label>
    {f.market === "OU" && <label>Line<input value={f.line} onChange={on("line")} /></label>}
    <label>Odds given<input value={f.odds} onChange={on("odds")} /></label>
    <label>Original text<input value={f.original_text} onChange={on("original_text")} /></label></div>
    <div className="row" style={{ marginTop: 10 }}><button className="btn" disabled={!f.source_id || !f.event_id || !f.published_at} onClick={save}>Store tip</button>{msg && <span className="tiny pos">{msg}</span>}</div>
    <ErrorBox error={err} />
    <details style={{ marginTop: 12 }}><summary>Import many tips from a CSV text</summary>
      <div className="tiny muted" style={{ margin: "6px 0" }}>Columns: source, published_at, home, away, market, selection, line, odds, reason, text, url. The sources must exist.</div>
      <textarea rows={5} style={{ width: "100%" }} value={csv} onChange={(e) => setCsv(e.target.value)} />
      <button className="btn small" disabled={!csv.trim()} onClick={async () => { setErr(null); setRep(null); try { setRep(await post("/intel/tips/import", { csv })); onDone(); } catch (e: any) { setErr(e.message); } }}>Import</button>
      {rep && <div className="tiny">{rep.stored} stored, {rep.refused.length} refused{rep.refused.length > 0 && <ul className="plain neg">{rep.refused.map((x: any) => <li key={x.line}>line {x.line}: {x.reason}</li>)}</ul>}</div>}
    </details></>);
}

export function Catalogue() {
  const { data } = useApi("/intel/catalogue");
  if (!data) return <Loading />;
  return (<div className="table-wrap"><table>
    <thead><tr><th>Source</th><th>State</th><th>Offers</th><th>Price</th><th>Coverage and limits</th><th>Licence and rules</th></tr></thead>
    <tbody>{data.sources.map((s: any) => (<tr key={s.id}><td><b>{s.name}</b><div className="tiny muted">{s.group}</div>{s.url && <a className="tiny" href={s.url} target="_blank" rel="noreferrer">website</a>}</td>
      <td><Badge kind={CAT[s.status]}>{s.status.toLowerCase()}</Badge><div className="tiny muted">{data.statuses[s.status]}</div></td><td className="tiny">{s.offers}</td><td className="tiny">{s.price}</td>
      <td className="tiny">{s.coverage}<div className="muted">{s.limits}</div></td><td className="tiny">{s.licence}<div className="muted">{s.basis}</div></td></tr>))}</tbody></table>
    <div className="tiny muted" style={{ marginTop: 8 }}>Checked on {data.checked}. "Not confirmed" means that the information was not found on the public pages.</div></div>);
}

export default function BettingSources() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") || "sources", setTab = (t: string) => setSp({ tab: t });
  const [open, setOpen] = useState<number | null>(null);
  const { data, error, reload } = useApi("/intel/sources");
  const { data: tips, reload: reloadTips } = useApi("/intel/tips");
  const list: any[] = data?.sources || [];
  const sel = list.find((s) => s.id === open);
  const done = () => { reload(); reloadTips(); };
  return (
    <Page title="Betting Sources" sub="Public betting communities and tipsters, measured by their own complete record. A tip never creates a recommendation by itself.">
      <ErrorBox error={error} />
      <Tabs value={tab} onChange={setTab} tabs={[["sources", `Sources (${list.length})`], ["tips", `Tips (${tips?.tips.length ?? 0})`], ["add", "Add"], ["catalogue", "All data sources"]]} />
      {!data ? <Loading /> : tab === "catalogue" ? <Section title="Every source that was examined"><Catalogue /></Section> : tab === "add" ? (<>
        <div className="banner info">ℹ The app does not read these sites by itself: most forbid automated reading or need a permission. Enter only what is public. Private groups, private messages and pictures of tickets are refused. Enter every tip before the match, also the ones that will lose.</div>
        <Section title="New source"><AddSource types={data.types} onDone={done} /></Section>
        <Section title="New tip">{list.length ? <AddTip sources={list} onDone={done} /> : <Empty>Add a source first.</Empty>}</Section></>)
        : tab === "tips" ? (<Section title="Stored tips">{!tips?.tips.length ? <Empty>No tip is stored.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Published</th><th>Source</th><th>Match</th><th>Tip</th><th className="num">Odds given</th><th className="num">Checked price</th><th>Result</th></tr></thead>
            <tbody>{tips.tips.map((t: any) => (<tr key={t.id}><td className="tiny">{when(t.published_at)}</td><td>{t.source}{t.same_as && <div className="tiny muted">{t.same_as === "repeat" ? "already published by this source" : "another source published it first"}: not counted</div>}{!t.in_time && <div className="tiny neg">entered after kick-off: not counted</div>}</td>
              <td><Link to={`/research/${t.event_id}`}>{t.home} – {t.away}</Link></td><td>{t.market} {t.selection}{t.line != null ? ` ${t.line}` : ""}</td><td className="num">{num(t.odds)}</td><td className="num">{num(t.reference_odds)}</td>
              <td>{t.result ? <Badge kind={t.result === "won" ? "good" : t.result === "lost" ? "bad" : ""}>{t.result}</Badge> : <span className="tiny muted">open</span>}</td></tr>))}</tbody></table></div>)}</Section>)
        : (<Section title="Sources you follow">{!list.length ? <Empty>No source is stored, so there is no record to judge. Every new source starts as UNVERIFIED. <button className="btn link" onClick={() => setTab("add")}>Add a source</button></Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Source</th><th>Status</th><th className="num">Own tips</th><th className="num">Settled</th><th className="num">Won / lost</th><th className="num">ROI (95% CI)</th><th className="num">CLV</th><th className="num">Not counted</th><th>Observed</th></tr></thead>
            <tbody>{list.map((s) => (<tr key={s.id} className="clickable" onClick={() => setOpen(s.id)}><td><b>{s.name}</b><div className="tiny muted">{s.type_label}</div></td><td><Badge kind={ST[s.status]}>{s.status}</Badge></td>
              <td className="num">{s.tips}</td><td className="num">{s.settled}</td><td className="num">{s.won} / {s.lost}</td><td className="num">{signedPct(s.roi)}{range(s.roi_ci95)}</td><td className="num">{signedPct(s.clv)}</td><td className="num">{s.stored - s.tips}</td><td className="tiny">{s.days} days</td></tr>))}</tbody></table></div>)}
          <div className="tiny muted" style={{ marginTop: 8 }}>A source leaves UNVERIFIED only with at least {data.rules.min_tips} settled own tips stored before kick-off, {data.rules.min_days} days, a complete history and checked prices. ROI uses the lower of the given and the observed price. A repeated or copied tip does not count. Sources are listed by name; the number of followers plays no part.</div></Section>)}
      {sel && <Modal wide title={sel.name} onClose={() => setOpen(null)}><SourceDetail s={sel} all={list} onDone={done} /></Modal>}
    </Page>);
}
