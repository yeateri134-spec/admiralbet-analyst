import { useState } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { num, signedPct, when } from "../../api";
import { FeedBanner, PriceBadge } from "../../components/Feed";
import { Badge, Empty, ErrorBox, Loading, Page, Section, Tabs, Tile, useApi } from "../../components/ui";
import { Saved } from "../analysis/SavedResearch";
import { Board } from "../dashboard/EventBoard";

const p0 = (x: any) => (x == null ? "—" : `${(x * 100).toFixed(0)}%`);

/** 1X2 probabilities of the other bookmakers and of the model, home / draw / away. */
export function Triple({ rows, field }: { rows?: any[]; field: string }) {
  if (!rows?.length || rows.every((r) => r[field] == null)) return <span className="muted">—</span>;
  return <span style={{ fontVariantNumeric: "tabular-nums" }}>{rows.map((r) => p0(r[field])).join(" / ")}</span>;
}

export function MarketData({ c }: { c: any }) {
  if (!c) return <span className="muted">—</span>;
  if (c.all) return <Badge kind="good">complete</Badge>;
  return <Badge kind="warn">{c["1X2"] ? "no goals line" : c["OU 2.5"] ? "no 1X2" : "none"}</Badge>;
}

const USABLE = ["VERIFIED", "MANUAL"];
const TEST = "simulated_import";                                     // odds_quality.SIM_SOURCE
const isToday = (iso: string) => new Date(iso).toDateString() === new Date().toDateString();

function Upcoming() {
  const [win, setWin] = useState("today");
  const [q, setQ] = useState("");
  const { data, error } = useApi<any[]>("/matches?hours=168");
  const { data: feed } = useApi("/feed");
  const nav = useNavigate();
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const inWin = (m: any) => win === "168" || (win === "today" ? isToday(m.start_time) : +new Date(m.start_time) - Date.now() <= +win * 3600e3);
  const ql = q.trim().toLowerCase();
  const list = data.filter(inWin), real = list.filter((m) => m.source !== TEST), tests = list.length - real.length;
  const rows = list.filter((m) => !ql || `${m.home} ${m.away} ${m.league || ""}`.toLowerCase().includes(ql));
  const next = data.find((m) => !inWin(m));
  return (<>
    {feed && feed.state !== "CONFIRMED" && <FeedBanner feed={feed} link />}
    <div className="grid g4">
      <Tile label="Matches in this window" value={real.length} hint={`${data.filter((m) => m.source !== TEST).length} in the next 7 days${tests ? ` · ${tests} test match(es) not counted` : ""}`} />
      <Tile label="With a usable AdmiralBet price" value={list.filter((m) => USABLE.includes(m.price_status)).length} hint="fresh, verified or entered by you; old and test prices do not count" />
      <Tile label="Complete reference markets" value={real.filter((m) => m.complete_market.all).length} hint="1X2 and over/under 2.5 of other bookmakers" />
      <Tile label="With a qualified selection" value={list.filter((m) => m.n_qualified > 0).length} />
    </div>
    <Section style={{ marginTop: 14 }} title={<>Matches <span className="tiny muted">· {rows.length}</span></>} actions={<>
      <input placeholder="Filter team or league" value={q} onChange={(e) => setQ(e.target.value)} />
      <select aria-label="Time window" value={win} onChange={(e) => setWin(e.target.value)}><option value="today">Today</option><option value="24">Next 24 h</option>
        <option value="72">Next 72 h</option><option value="168">Next 7 days</option></select></>}>
      {!rows.length ? <Empty>{ql && list.length ? "No match fits the filter." : <>No football match {win === "today" ? "left today" : "in this window"}.{" "}
        {next ? <>The next one is {next.label}, {when(next.start_time)}. <button className="btn link" onClick={() => setWin("168")}>Show the next 7 days</button></>
          : "Matches are found automatically a few days before each round."}</>}</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Start</th><th>Match</th><th>AdmiralBet</th><th>Market data</th><th className="num">Market 1 / X / 2</th><th className="num">Model 1 / X / 2</th><th>Reports</th><th>Status</th><th>Best selection</th></tr></thead>
          <tbody>{rows.map((m) => {
            const rep = Object.values(m.player_reports as Record<string, number>).reduce((a, b) => a + b, 0);
            return (<tr key={m.id} className="clickable" onClick={() => nav(`/research/${m.id}`)}>
              <td className="tiny">{when(m.start_time)}</td><td><b>{m.home}</b> – <b>{m.away}</b><div className="tiny muted">{m.league || "—"}</div></td>
              <td><PriceBadge status={m.price_status} />{m.n_odds > 0 && <div className="tiny muted">{m.n_odds} prices</div>}</td>
              <td><MarketData c={m.complete_market} /><div className="tiny muted">{m.reference_books} bookmakers</div></td>
              <td className="num"><Triple rows={m.reference?.rows} field="consensus_prob" /></td><td className="num"><Triple rows={m.reference?.rows} field="model_prob" /></td>
              <td className="tiny">{rep ? `${rep} (${m.player_reports.confirmed || 0} confirmed)` : <span className="muted">none</span>}</td>
              <td>{!m.analysed ? <Badge>{m.reference ? "information only" : "not analysed yet"}</Badge> : m.n_qualified ? <Badge kind="good">{m.n_qualified} qualified</Badge> : <Badge>no value</Badge>}</td>
              <td className="tiny">{m.best ? <>{m.best.label} @ {num(m.best.odds)} <span className={m.best.ev > 0 ? "pos" : "neg"}>EV {signedPct(m.best.ev)}</span></> : "—"}</td>
            </tr>);
          })}</tbody></table></div>)}
      <div className="tiny muted" style={{ marginTop: 8 }}>Market = other bookmakers without their margin. "Information only" means there is no AdmiralBet price, so no value can be judged: NO BET.</div>
    </Section>
    <Saved />
  </>);
}

function Started() {
  const { data, error } = useApi("/event-board?hours=24");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return (<>
    <div className="banner info">ℹ {data.note}</div>
    <Section title={<>In progress by schedule <span className="tiny muted">· {data.in_progress.length}</span></>}>
      <Board rows={data.in_progress} empty="No stored match has started in the last 3 hours." /></Section>
    <Section title={<>Awaiting a verified result <span className="tiny muted">· {data.awaiting_result.length}</span></>}>
      <Board rows={data.awaiting_result} empty="Nothing is waiting for a result." />
      <div className="tiny muted" style={{ marginTop: 8 }}>Matches of the last 30 days without a verified result. The app settles them when the result file has the match and never fills in a result.</div>
    </Section>
  </>);
}

export default function TodaysMatches() {
  const [sp, setSp] = useSearchParams();
  const tab = sp.get("tab") === "started" ? "started" : "upcoming";
  return (
    <Page title="Today's Matches" sub="Football matches found automatically or imported by you. Open one for the model, the market, the information and the data sources.">
      <Tabs value={tab} onChange={(t) => setSp(t === "started" ? { tab: t } : {})} tabs={[["upcoming", "Upcoming"], ["started", "Started and awaiting a result"]]} />
      {tab === "upcoming" ? <Upcoming /> : <Started />}
    </Page>);
}
