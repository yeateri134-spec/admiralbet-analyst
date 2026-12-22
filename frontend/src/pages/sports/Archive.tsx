import { useState } from "react";
import { Link } from "react-router-dom";
import { INSUFFICIENT, num, when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Page, Section, Tabs, Tile, useApi } from "../../components/ui";

/** Weight of the model next to AdmiralBet's own price, per market, from the stored walk-forward test. */
export function Evidence({ rows }: { rows: any[] }) {
  if (!rows.length) return <Empty>No stored test of the active model, so no selection can qualify.</Empty>;
  return (<>
    <table><thead><tr><th>Market</th><th className="num">Matches</th><th className="num">Weight of the model next to the price</th><th>Used by the value filter?</th></tr></thead>
      <tbody>{rows.map((e: any) => (
        <tr key={e.market}><td>{e.market}</td><td className="num">{e.n?.toLocaleString() ?? "—"}</td><td className="num">{num(e.optimal_blend_weight, 3)}</td>
          <td>{e.significant === undefined ? <span className="tiny muted">older report without this test</span> : e.significant ? <Badge kind="good">yes</Badge> : <Badge kind="warn">no: 95% interval includes 0</Badge>}</td></tr>))}</tbody></table>
    <div className="tiny muted" style={{ marginTop: 8 }}>A weight near 0 means that the model adds nothing to the price, so nothing qualifies in that market.</div>
  </>);
}

function SportHistory({ sport }: { sport: string }) {
  const { data, error } = useApi(`/sports/${sport}`, [sport]);
  const { data: preds } = useApi<any[]>("/predictions?sport=all&status=settled");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const rows = (preds || []).filter((p) => p.sport === sport);
  return (<>
    <div className="grid g4">
      <Tile label="Last model" small value={data.model ? <span className="mono">{data.model.version}</span> : "none"} hint={data.model ? `since ${when(data.model.created_at)}, not used` : undefined} />
      <Tile label="Historical data" small value={data.dataset?.rows ? `${data.dataset.rows.toLocaleString()} matches` : "not downloaded"} hint={data.dataset?.rows ? `${data.dataset.from} → ${data.dataset.to}` : undefined} />
      <Tile label="Stored predictions" value={data.tracked.predictions} hint={`${data.tracked.settled} settled`} />
      <Tile label="Stored coming events" value={data.events.length} hint="kept, but no longer analysed" />
    </div>
    <Section title="Stored test of the last model" style={{ marginTop: 14 }}><Evidence rows={data.evidence} /></Section>
    <Section title="Settled predictions">
      {!rows.length ? <Empty>{INSUFFICIENT}: no settled prediction is stored for {sport}.</Empty> : (
        <table><thead><tr><th>Start</th><th>Event</th><th>Selection</th><th className="num">Odds</th><th>Result</th></tr></thead>
          <tbody>{rows.map((p) => (<tr key={p.id}><td className="tiny">{when(p.start_time)}</td><td><Link to={`/research/${p.event_id}`}>{p.event_label}</Link></td><td>{p.selection_label}</td><td className="num">{num(p.odds)}</td>
            <td><Badge kind={p.result === "won" ? "good" : p.result === "lost" ? "bad" : ""}>{p.result}</Badge></td></tr>))}</tbody></table>)}
    </Section>
  </>);
}

function Rest() {
  const { data, error } = useApi("/sports/other");
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  const all = Object.entries(data.by_sport) as [string, any[]][];
  if (!all.length) return <Section title="Stored events"><Empty>No events of other sports are stored.</Empty></Section>;
  return <>{all.map(([sport, rows]) => (
    <Section key={sport} title={<span style={{ textTransform: "capitalize" }}>{sport.replace("_", " ")} · {rows.length}</span>}>
      <table><thead><tr><th>Start</th><th>Competition</th><th>Event</th><th className="num">Stored prices</th></tr></thead>
        <tbody>{rows.map((e: any) => (<tr key={e.id}><td className="tiny">{when(e.start_time)}</td><td className="muted">{e.league || "—"}</td><td><Link to={`/research/${e.id}`}>{e.label}</Link></td><td className="num">{e.n_odds}</td></tr>))}</tbody></table>
    </Section>))}</>;
}

export default function Archive() {
  const [tab, setTab] = useState("tennis");
  return (
    <Page title="Other sports (archive)" sub="What was stored for other sports before the app became a football tool. Nothing was deleted.">
      <div className="banner info">ℹ Since version 0.5.0 the app analyses football only. These sports get no analysis, no value check and no tickets. Results of stored predictions are still settled.</div>
      <Tabs value={tab} onChange={setTab} tabs={[["tennis", "Tennis"], ["basketball", "Basketball"], ["other", "Other"]]} />
      {tab === "other" ? <Rest /> : <SportHistory sport={tab} />}
    </Page>);
}
