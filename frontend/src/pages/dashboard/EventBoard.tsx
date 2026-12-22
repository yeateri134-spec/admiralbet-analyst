import { useNavigate } from "react-router-dom";
import { when } from "../../api";
import { Badge, Empty } from "../../components/ui";

/** Stored matches with their source and import time (audit L6: not a live feed). Shown on Today's Matches. */
export function Board({ rows, empty }: { rows: any[]; empty: string }) {
  const nav = useNavigate();
  if (!rows.length) return <Empty>{empty}</Empty>;
  return (
    <div className="table-wrap"><table>
      <thead><tr><th>Start</th><th>Competition</th><th>Match</th><th>Source · stored</th><th>Latest AdmiralBet price</th><th>Qualified</th><th>Open paper bets</th></tr></thead>
      <tbody>{rows.map((e) => (
        <tr key={e.id} className="clickable" onClick={() => nav(`/research/${e.id}`)}>
          <td className="tiny">{when(e.start_time)}</td>
          <td className="muted">{e.league || "—"}</td><td><b>{e.label}</b>{e.awaiting_reason && <div className="tiny muted">{e.awaiting_reason}</div>}</td>
          <td className="tiny"><span className="muted">{e.source || "—"}</span><br />{e.imported_at ? when(e.imported_at) : "—"}</td>
          <td className="tiny">{e.last_odds_at ? <><span className="muted">{e.last_odds_source}</span><br />{when(e.last_odds_at)}</> : <span className="muted">none stored</span>}</td>
          <td>{e.n_qualified ? <Badge kind="good">{e.n_qualified}</Badge> : <span className="muted">—</span>}</td>
          <td>{e.open_paper_bets ? <Badge kind="info">{e.open_paper_bets}</Badge> : <span className="muted">—</span>}</td>
        </tr>))}</tbody></table></div>
  );
}
