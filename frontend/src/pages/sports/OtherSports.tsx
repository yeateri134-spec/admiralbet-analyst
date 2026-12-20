import { Link } from "react-router-dom";
import { when } from "../../api";
import { Empty, ErrorBox, Loading, Page, Section, useApi } from "../../components/ui";

export default function OtherSports() {
  const { data, error } = useApi("/sports/other");
  return (
    <Page title="Other Sports" sub="Hockey, handball, volleyball, table tennis, esports and the rest.">
      <ErrorBox error={error} />
      {!data ? <Loading /> : (<>
        <div className="card nobet" style={{ marginBottom: 14 }}>
          <div className="big">INSUFFICIENT MODEL DATA</div>
          <div className="why">{data.note}</div>
        </div>
        {Object.keys(data.by_sport).length === 0 ? <Section title="Imported events"><Empty>No events from these sports are stored.</Empty></Section> :
          Object.entries(data.by_sport).map(([sport, rows]: any) => (
            <Section key={sport} title={<span style={{ textTransform: "capitalize" }}>{sport.replace("_", " ")} · {rows.length}</span>}>
              <table><thead><tr><th>Start</th><th>Competition</th><th>Event</th><th className="num">Price snapshots</th><th>Model</th></tr></thead>
                <tbody>{rows.map((e: any) => (
                  <tr key={e.id}><td className="tiny">{when(e.start_time)}</td><td className="muted">{e.league || "—"}</td>
                    <td><Link to={`/research/${e.id}`}>{e.label}</Link></td><td className="num">{e.n_odds}</td>
                    <td><span className="insufficient tiny">INSUFFICIENT MODEL DATA</span></td></tr>))}</tbody></table>
            </Section>))}
        <div className="tiny muted">Importable sport codes: {data.importable_sports.join(", ")}. A model is added only after it has been built and validated walk-forward on real history; a sport being available is not enough.</div>
      </>)}
    </Page>
  );
}
