import { Link } from "react-router-dom";
import { Badge } from "./ui";

type Kind = "good" | "warn" | "bad" | "info" | "";
/** Where a number comes from (backend: api/numbers.py). PAPER and TRACKED are records of the app, never money. */
const KIND: Record<string, Kind> = { REAL: "good", MANUAL: "info", SIMULATED: "bad", HISTORICAL: "", UNVERIFIED: "warn", DECISION: "info", PAPER: "info", TRACKED: "" };

export function DataKind({ kind }: { kind: string }) {
  return <Badge kind={KIND[kind] ?? ""}>{kind}</Badge>;
}

export const metric = (n: any, key: string) => n.groups.flatMap((g: any) => g.items).find((x: any) => x.key === key);
export const shown = (v: any) => (v == null ? "—" : typeof v === "number" ? v.toLocaleString() : v);

/** Every number with its definition, one card per origin. They are never added together. */
export function Numbers({ n }: { n: any }) {
  return (
    <div className="grid g2" style={{ marginTop: 14 }}>{n.groups.map((g: any) => (
      <div className="card" key={g.kind}>
        <div className="card-head"><h2>{g.title} <DataKind kind={g.kind} /></h2></div>
        <div className="tiny muted" style={{ marginBottom: 6 }}>{g.note}</div>
        <table><tbody>{g.items.map((x: any) => (
          <tr key={x.key}><td>{x.link ? <Link to={x.link}>{x.label}</Link> : x.label}<div className="tiny muted">{x.definition}</div></td>
            <td className="num" style={{ verticalAlign: "top", minWidth: 110 }}><b>{shown(x.value)}</b>{x.hint && <div className="tiny muted">{x.hint}</div>}</td></tr>))}</tbody></table>
      </div>))}
    </div>);
}
