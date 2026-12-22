import { Link } from "react-router-dom";
import { when } from "../api";
import { Badge } from "./ui";

export const FEED_KIND: Record<string, "good" | "warn" | "bad" | "info"> = { UNAVAILABLE: "warn", CONNECTED: "info", CONFIRMED: "good", DEGRADED: "bad" };

/** One line about the automatic AdmiralBet prices. Says so plainly when there is no feed. */
export function FeedBanner({ feed, link }: { feed: any; link?: boolean }) {
  if (!feed) return null;
  const k = FEED_KIND[feed.state] ?? "warn";
  return (
    <div className={`banner ${k === "good" ? "info" : k}`}>
      <b>{feed.text}</b>: {feed.reason}.{" "}
      {feed.state === "UNAVAILABLE" && "Matches and other bookmakers' prices are still collected; AdmiralBet prices come from manual import."}
      {link && <> <Link to="/providers">Data Providers</Link></>}
    </div>);
}

export function PriceBadge({ status }: { status: string }) {
  return status === "PRICED" ? <Badge kind="good">AdmiralBet price</Badge>
    : <Badge kind="warn">{status === "ADMIRALBET PRICE STALE" ? "price is old" : "AdmiralBet price missing"}</Badge>;
}

/** Model next to the other bookmakers' consensus. Information, never a recommendation. */
export function ReferenceTable({ r }: { r: any }) {
  const p = (x: number | null | undefined, sign = false) => (x == null ? "—" : `${sign && x > 0 ? "+" : ""}${(x * 100).toFixed(1)}%`);
  return (<>
    <div className="table-wrap"><table>
      <thead><tr><th>Outcome</th><th className="num">Consensus</th><th className="num">Fair odds</th><th className="num">Model</th><th className="num">Model − consensus</th><th className="num">Paper rule from</th></tr></thead>
      <tbody>{r.rows.map((x: any) => (
        <tr key={x.selection}><td>{x.market} {x.selection}</td><td className="num">{p(x.consensus_prob)}</td>
          <td className="num">{x.consensus_fair_odds?.toFixed(2) ?? "—"}</td><td className="num">{p(x.model_prob)}</td>
          <td className="num">{p(x.model_minus_consensus, true)}</td><td className="num">{x.watch_from_odds?.toFixed(2) ?? "—"}</td></tr>))}</tbody></table></div>
    <div className="tiny muted" style={{ marginTop: 6 }}>
      {r.consensus ? <>Consensus of {r.consensus.books?.length} other bookmakers ({r.consensus.books?.join(", ")}), prices as of {when(r.consensus.as_of)}, from {r.consensus.source}. </> : "No consensus: fewer than 3 other bookmakers. "}
      {!r.model_available && "The model could not price this match. "}{r.note}</div>
  </>);
}
