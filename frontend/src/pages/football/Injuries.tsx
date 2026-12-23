import { useState } from "react";
import { Link } from "react-router-dom";
import { post, when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Page, Section, Tile, useApi } from "../../components/ui";

const REL: Record<string, "good" | "info" | "warn" | ""> = { confirmed: "good", probable: "info", rumour: "warn", unknown: "" };
const AVAIL: Record<string, "good" | "bad" | "warn" | ""> = { out: "bad", doubtful: "warn", available: "good", starting: "good", bench: "" };

function Players({ list, side }: { list: any[]; side: string }) {
  if (!list.length) return <div className="tiny muted">{side}: no report</div>;
  return (<div><div className="tiny muted">{side}</div><table><tbody>{list.map((p) => (
    <tr key={p.player}><td><b>{p.player}</b><div className="tiny muted">{p.cause}{p.importance.level !== "unknown" ? ` · importance ${p.importance.level} (${p.importance.why})` : " · importance unknown"}</div></td>
      <td><Badge kind={AVAIL[p.availability]}>{p.availability}</Badge></td>
      <td><Badge kind={REL[p.reliability]}>{p.reliability}</Badge>{p.conflict && <div className="tiny neg">reports disagree</div>}</td>
      <td className="tiny">{p.source_url ? <a href={p.source_url} target="_blank" rel="noreferrer">{p.source}</a> : p.source}<div className="muted">{p.published_at ? `published ${when(p.published_at)}` : `stored ${when(p.collected_at)}`}</div></td></tr>))}</tbody></table></div>);
}

function AddReport({ data, onDone }: { data: any; onDone: () => void }) {
  const empty = { event_id: "", side: "home", player: "", availability: "out", cause: "injury", source_type: "news", source: "", source_url: "", published_at: "", position: "", note: "" };
  const [f, setF] = useState<any>(empty);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const on = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const opt = (o: string[]) => o.map((x) => <option key={x} value={x}>{x}</option>);
  const save = async () => {
    setErr(null); setMsg(null);
    try {
      await post("/intel/players", { ...f, event_id: +f.event_id, published_at: f.published_at ? new Date(f.published_at).toISOString() : "" });
      setMsg("Stored."); setF({ ...empty, event_id: f.event_id, side: f.side, source_type: f.source_type, source: f.source }); onDone();
    } catch (e: any) { setErr(e.message); }
  };
  return (<>
    <div className="form-grid">
      <label>Match<select value={f.event_id} onChange={on("event_id")}><option value="">choose…</option>{data.events.map((e: any) => <option key={e.id} value={e.id}>{e.home} – {e.away}</option>)}</select></label>
      <label>Team<select value={f.side} onChange={on("side")}><option value="home">home</option><option value="away">away</option></select></label>
      <label>Player<input value={f.player} onChange={on("player")} /></label>
      <label>State<select value={f.availability} onChange={on("availability")}>{opt(data.availability)}</select></label>
      <label>Reason<select value={f.cause} onChange={on("cause")}>{opt(data.causes)}</select></label>
      <label>Position<select value={f.position} onChange={on("position")}><option value="">not known</option>{opt(data.positions)}</select></label>
      <label>Kind of source<select value={f.source_type} onChange={on("source_type")}>{NEWS_SOURCES(data).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
      <label>Source (name)<input value={f.source} onChange={on("source")} /></label>
      <label>Link<input value={f.source_url} onChange={on("source_url")} placeholder="https://" /></label>
      <label>Published<input type="datetime-local" value={f.published_at} onChange={on("published_at")} /></label>
    </div>
    <div className="row" style={{ marginTop: 10 }}><button className="btn" disabled={!f.event_id || !f.player || !f.source} onClick={save}>Store report</button>
      <span className="tiny muted">Highest level for this kind of source: <Badge kind={REL[data.max_level[f.source_type]]}>{data.max_level[f.source_type]}</Badge> Only the club, the league or an announced line-up can confirm.</span>{msg && <span className="tiny pos">{msg}</span>}</div>
    <ErrorBox error={err} />
  </>);
}

const NEWS_SOURCES = (data: any) => Object.entries(data.source_types).filter(([k]) => k !== "lineup" && k !== "data_provider");

function News({ e }: { e: any }) {
  const rows = [...e.news.home.map((r: any) => [e.home, r]), ...e.news.away.map((r: any) => [e.away, r])];
  return rows.length ? (<table><tbody>{rows.map(([t, r]: any, i) => (<tr key={i}><td><b>{t}</b><div className="tiny muted">{r.label.toLowerCase()} · {r.happened_on}</div></td><td>{r.text || "—"}</td>
    <td><Badge kind={REL[r.reliability]}>{r.reliability}</Badge></td><td className="tiny">{r.source_url ? <a href={r.source_url} target="_blank" rel="noreferrer">{r.source}</a> : r.source}</td></tr>))}</tbody></table>) : null;
}

function AddNews({ data, onDone }: { data: any; onDone: () => void }) {
  const empty = { event_id: "", side: "home", kind: "manager_change", happened_on: "", text: "", source_type: "news", source: "", source_url: "" };
  const [f, setF] = useState<any>(empty);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const on = (k: string) => (e: any) => setF({ ...f, [k]: e.target.value });
  const save = async () => {
    setErr(null); setMsg(null);
    try { await post("/intel/teams", { ...f, event_id: +f.event_id }); setMsg("Stored."); setF({ ...empty, event_id: f.event_id, side: f.side }); onDone(); } catch (e: any) { setErr(e.message); }
  };
  return (<><div className="form-grid">
    <label>Match<select value={f.event_id} onChange={on("event_id")}><option value="">choose…</option>{data.events.map((e: any) => <option key={e.id} value={e.id}>{e.home} – {e.away}</option>)}</select></label>
    <label>Team<select value={f.side} onChange={on("side")}><option value="home">home</option><option value="away">away</option></select></label>
    <label>What<select value={f.kind} onChange={on("kind")}>{Object.entries(data.news_kinds).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
    <label>Date<input type="date" value={f.happened_on} onChange={on("happened_on")} /></label>
    <label>Details<input value={f.text} onChange={on("text")} /></label>
    <label>Kind of source<select value={f.source_type} onChange={on("source_type")}>{NEWS_SOURCES(data).map(([k, v]: any) => <option key={k} value={k}>{v}</option>)}</select></label>
    <label>Source (name)<input value={f.source} onChange={on("source")} /></label>
    <label>Link<input value={f.source_url} onChange={on("source_url")} placeholder="https://" /></label></div>
    <div className="row" style={{ marginTop: 10 }}><button className="btn" disabled={!f.event_id || !f.happened_on || !f.source} onClick={save}>Store news</button>
      <span className="tiny muted">A match outside the league shortens the shown rest of the team, unless it is only a rumour.</span>{msg && <span className="tiny pos">{msg}</span>}</div>
    <ErrorBox error={err} /></>);
}

export default function Injuries() {
  const [days, setDays] = useState(4);
  const [all, setAll] = useState(false);
  const { data, error, reload } = useApi(`/intel/players?days=${days}`, [days]);
  const { data: prov } = useApi<any[]>("/providers");
  const ev = data?.events || [];
  const sum = (k: string) => ev.reduce((a: number, e: any) => a + e.state.by_reliability[k], 0);
  const shown = ev.filter((e: any) => all || e.state.reports > 0 || e.news.home.length + e.news.away.length > 0);
  const auto = prov?.find((x: any) => x.key === "api_football");
  return (
    <Page title="Injury & Lineup Intelligence" sub="Injuries, suspensions, line-ups, managers and team news with their source and how certain they are. A rumour is never shown as confirmed."
      actions={<select aria-label="Days ahead" value={days} onChange={(e) => setDays(+e.target.value)}><option value={1}>Next 24 h</option><option value={4}>Next 4 days</option><option value={7}>Next 7 days</option></select>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : (<>
        <div className="grid g4">
          <Tile label="Matches with a report" value={`${data.with_reports} of ${ev.length}`} hint="no report does not mean that everybody is fit" />
          <Tile label="Confirmed" value={sum("confirmed")} hint="club, league or announced line-up" />
          <Tile label="Probable" value={sum("probable")} hint="data provider or news with a named source" />
          <Tile label="Rumour" value={sum("rumour")} hint="never used in a decision" />
        </div>
        {auto && !(auto.configured && auto.enabled) && <div className="banner warn" style={{ marginTop: 14 }}>⚠ The automatic source, {auto.name}, is {auto.configured ? "switched off" : "not connected: it needs your own key"}. Change it in <Link to="/providers">Data Providers</Link>. Until then only reports you enter are shown.</div>}
        <Section style={{ marginTop: 14 }} title="Reports per match" actions={<label className="row tiny"><input type="checkbox" checked={all} onChange={(e) => setAll(e.target.checked)} /> also matches without a report</label>}>
          {!shown.length ? <Empty>No report is stored for the coming matches.</Empty> : shown.map((e: any) => (
            <div key={e.id} style={{ marginBottom: 14 }}><div><Link to={`/research/${e.id}`}><b>{e.home} – {e.away}</b></Link> <span className="tiny muted">· {e.league || "—"} · {when(e.start_time)}</span>{" "}
              {e.state.lineup.home && e.state.lineup.away && <Badge kind="good">both line-ups announced</Badge>}</div>
              {e.state.reports > 0 ? <div className="grid g2"><Players list={e.state.home} side={e.home} /><Players list={e.state.away} side={e.away} /></div> : <div className="tiny muted">no report about players</div>}<News e={e} /></div>))}
          <div className="tiny muted">In the study neither absences nor line-ups improved the closing price of the market. The app uses them as a warning, not as a reason to change a probability.</div>
        </Section>
        <Section title="Add a report about a player"><AddReport data={data} onDone={reload} /></Section>
        <Section title="Add news about a team"><AddNews data={data} onDone={reload} /></Section>
      </>)}
    </Page>);
}
