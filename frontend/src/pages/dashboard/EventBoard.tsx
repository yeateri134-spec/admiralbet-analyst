import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Page, Section, useApi } from "../../components/ui";

function Board({ rows, empty }: { rows: any[]; empty: string }) {
  const nav = useNavigate();
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Start</th><th>Sport</th><th>Competition</th><th>Event</th><th>Source · imported</th><th>Latest odds</th><th>Qualified</th><th>Open paper bets</th></tr></thead>
      <tbody>{rows.map((e) => (
        <tr key={e.id} className="clickable" onClick={() => nav(`/research/${e.id}`)}>
          <td className="tiny">{when(e.start_time)}</td><td style={{ textTransform: "capitalize" }}>{e.sport.replace("_", " ")}</td>
          <td className="muted">{e.league || "—"}</td><td><b>{e.label}</b>{e.awaiting_reason && <div className="tiny muted">{e.awaiting_reason}</div>}</td>
          <td className="tiny"><span className="muted">{e.source || "—"}</span><br />{e.imported_at ? when(e.imported_at) : "—"}</td>
          <td className="tiny">{e.last_odds_at ? <><span className="muted">{e.last_odds_source}</span><br />{when(e.last_odds_at)}</> : <span className="muted">no odds stored</span>}</td>
          <td>{e.n_qualified ? <Badge kind="good">{e.n_qualified}</Badge> : <span className="muted">—</span>}</td>
          <td>{e.open_paper_bets ? <Badge kind="info">{e.open_paper_bets}</Badge> : <span className="muted">—</span>}</td>
        </tr>))}</tbody></table></div>
  );
}

// Audit L6: formerly "Live Sports". This is a board of imported events, not a live feed; every row shows where the
// event came from and when it and its latest odds were imported.
export default function EventBoard() {
  const [hours, setHours] = useState(24);
  const { data, error } = useApi(`/event-board?hours=${hours}`, [hours]);
  return (
    <Page title="Event Board" sub="Imported events by kick-off time, with their source and import time. Not a live-score feed."
      actions={<select value={hours} onChange={(e) => setHours(+e.target.value)}>
        <option value={6}>Upcoming: next 6h</option><option value={24}>Upcoming: next 24h</option><option value={72}>Upcoming: next 72h</option></select>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : (<>
        <div className="banner info">ℹ {data.note} Board built {when(data.generated_at)}.</div>
        <Section title={<>In progress (by schedule) <span className="tiny muted">· {data.in_progress.length}</span></>}>
          <Board rows={data.in_progress} empty="No imported event has started in the last 3 hours." /></Section>
        <Section title={<>Upcoming <span className="tiny muted">· {data.upcoming.length}</span></>}>
          <Board rows={data.upcoming} empty="No upcoming events stored. Import the odds you see on admiralbet.rs in Odds Intelligence." /></Section>
        <Section title={<>Awaiting verified result <span className="tiny muted">· {data.awaiting_result.length}</span></>}>
          <Board rows={data.awaiting_result} empty="Nothing awaiting settlement." />
          <div className="tiny muted" style={{ marginTop: 8 }}>Events of the last 30 days without a verified result. The app settles them by itself when the result file has the match and never fills in a result.</div>
        </Section>
      </>)}
    </Page>
  );
}
