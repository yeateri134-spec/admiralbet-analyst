import { Link } from "react-router-dom";
import { api, when } from "../../api";
import { Badge, Empty, Section, useApi } from "../../components/ui";

export function Saved() {
  const { data, reload } = useApi<any[]>("/saved");
  if (!data) return null;
  return (
    <Section title={<>Saved research <span className="tiny muted">· {data.length}</span></>}>
      {!data.length ? <Empty>Nothing saved yet. Use “☆ Save” on a match to keep it here.</Empty> : (
        <table><tbody>{data.map((s) => (
          <tr key={s.id}><td><Badge>{s.kind}</Badge></td>
            <td>{s.kind === "match" && s.ref_id ? <Link to={`/research/${s.ref_id}`}>{s.title}</Link> : s.title}</td>
            <td className="tiny muted">{when(s.created_at)}</td>
            <td className="num"><button className="btn small" onClick={async () => { await api(`/saved/${s.id}`, { method: "DELETE" }); reload(); }}>Remove</button></td></tr>))}
        </tbody></table>)}
    </Section>
  );
}
