import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Page, Section, useApi } from "../../components/ui";

function Board({ rows, empty }: { rows: any[]; empty: string }) {
  const nav = useNavigate();
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Start</th><th>Sport</th><th>Competition</th><th>Event</th><th>Qualified</th><th>Open paper bets</th></tr></thead>
      <tbody>{rows.map((e) => (
        <tr key={e.id} className="clickable" onClick={() => nav(`/research/${e.id}`)}>
          <td className="tiny">{when(e.start_time)}</td><td style={{ textTransform: "capitalize" }}>{e.sport.replace("_", " ")}</td>
          <td className="muted">{e.league || "—"}</td><td><b>{e.label}</b></td>
          <td>{e.n_qualified ? <Badge kind="good">{e.n_qualified}</Badge> : <span className="muted">—</span>}</td>
          <td>{e.open_paper_bets ? <Badge kind="info">{e.open_paper_bets}</Badge> : <span className="muted">—</span>}</td>
        </tr>))}</tbody></table></div>
  );
}

export default function LiveSports() {
  const [hours, setHours] = useState(24);
  const { data, error } = useApi(`/live?hours=${hours}`, [hours]);
  return (
    <Page title="Live Sports" sub="Event board by kick-off time for every imported AdmiralBet event."
      actions={<select value={hours} onChange={(e) => setHours(+e.target.value)}>
        <option value={6}>Upcoming: next 6h</option><option value={24}>Upcoming: next 24h</option><option value={72}>Upcoming: next 72h</option></select>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : (<>
        <div className="banner info">ℹ {data.note}</div>
        <Section title={<>In progress (by schedule) <span className="tiny muted">· {data.in_progress.length}</span></>}>
          <Board rows={data.in_progress} empty="No imported event has started in the last 3 hours." /></Section>
        <Section title={<>Upcoming <span className="tiny muted">· {data.upcoming.length}</span></>}>
          <Board rows={data.upcoming} empty="No upcoming events stored. Import the odds you see on admiralbet.rs in Odds Intelligence." /></Section>
        <Section title={<>Awaiting result <span className="tiny muted">· {data.awaiting_result.length}</span></>}>
          <Board rows={data.awaiting_result} empty="Nothing awaiting settlement." />
          <div className="tiny muted" style={{ marginTop: 8 }}>Finished events are settled from published results (Model Intelligence → Settle finished events).</div>
        </Section>
      </>)}
    </Page>
  );
}
