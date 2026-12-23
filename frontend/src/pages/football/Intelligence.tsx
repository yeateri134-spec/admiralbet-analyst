import { useState } from "react";
import { Link } from "react-router-dom";
import { when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Modal, Page, Section, useApi } from "../../components/ui";

export const SIGNAL_KIND: Record<string, "good" | "warn" | "info" | ""> = { "WORTH A LOOK": "info", "DIFFERENCE WITHOUT SUPPORT": "warn", "NO DIFFERENCE": "", "INSUFFICIENT DATA": "" };
const EVID: Record<string, "good" | "warn" | "info" | ""> = { measured: "good", reported: "info", opinion: "warn", missing: "" };
const PARTS: [string, string][] = [["statistics", "Statistics"], ["market", "Market"], ["players", "Players"], ["form", "Form"], ["schedule", "Schedule"], ["news", "Team news"], ["community", "Community"]];

/** The parts of the picture of one match, each with the kind of evidence behind it. */
export function SignalParts({ o }: { o: any }) {
  return (<>
    <div className="banner info"><div><Badge kind={SIGNAL_KIND[o.status]}>{o.status}</Badge> {o.text}<div className="tiny muted">Information, not a recommendation. Only the gates of the value engine can qualify a selection, and they do not read this page.</div></div></div>
    <table><thead><tr><th>Part</th><th>Evidence</th><th>What is known</th><th>Points to</th></tr></thead>
      <tbody>{o.parts.map((p: any) => (<tr key={p.kind}><td>{p.title}</td><td><Badge kind={EVID[p.evidence]}>{p.evidence}</Badge></td><td>{p.text}</td><td>{p.leans_label || <span className="muted">—</span>}</td></tr>))}</tbody></table>
  </>);
}

const STATE: Record<string, "good" | "warn" | "info" | ""> = { CONNECTED: "good", "NEEDS YOUR KEY": "warn", "KEY ENTERED, NOT CONFIRMED": "info", "MANUAL ENTRY ONLY": "" };

/** What the app knows about the coming matches, per kind of information. */
function Coverage({ days }: { days: number }) {
  const { data } = useApi(`/intel/coverage?days=${days}`, [days]);
  if (!data) return null;
  return (<Section title="What the app knows"><div className="table-wrap"><table>
    <thead><tr><th>Information</th><th>State</th><th className="num">Matches</th><th>Source</th><th>What the study found</th></tr></thead>
    <tbody>{data.rows.map((r: any) => (<tr key={r.key}><td><b>{r.title}</b><div className="tiny muted">{r.definition}</div></td><td><Badge kind={STATE[r.state]}>{r.state.toLowerCase()}</Badge></td>
      <td className="num">{r.matches} of {data.matches}</td><td className="tiny">{r.source}</td><td className="tiny">{r.history}</td></tr>))}</tbody></table></div>
    <div className="tiny muted" style={{ marginTop: 8 }}>None of this changes a probability. It shows where a difference between model and market could come from.</div></Section>);
}

export default function FootballIntelligence() {
  const [days, setDays] = useState(4);
  const [open, setOpen] = useState<number | null>(null);
  const [only, setOnly] = useState(false);
  const { data, error } = useApi(`/intel/events?days=${days}`, [days]);
  const { data: one, error: e1 } = useApi(open ? `/intel/events/${open}` : null, [open]);
  const rows = (data?.events || []).filter((e: any) => !only || e.selection);
  return (
    <Page title="Football Intelligence" sub="Statistics, market, players, form, schedule and public opinion of each match side by side, so a difference between model and market can be checked for a reason."
      actions={<><label className="row tiny"><input type="checkbox" checked={only} onChange={(e) => setOnly(e.target.checked)} /> only differences</label>
        <select aria-label="Days ahead" value={days} onChange={(e) => setDays(+e.target.value)}><option value={1}>Next 24 h</option><option value={4}>Next 4 days</option><option value={7}>Next 7 days</option></select></>}>
      <ErrorBox error={error} />
      <div className="banner warn">⚠ In past matches the market was usually right when it and the model disagreed. xG is shown where the results file has it (since season 2026/27, 18 of 22 leagues). Tracking data and weather are not connected.</div>
      {!data ? <Loading /> : (<Section title={<>Matches <span className="tiny muted">· {rows.length}</span></>}>
        {!rows.length ? <Empty>{only ? "No match with a difference above the display threshold." : "No football match is stored for this period."}</Empty> : (
          <div className="table-wrap"><table>
            <thead><tr><th>Start</th><th>Match</th><th>Picture</th>{PARTS.map(([k, t]) => <th key={k}>{t}</th>)}</tr></thead>
            <tbody>{rows.map((e: any) => (<tr key={e.event_id} className="clickable" onClick={() => setOpen(e.event_id)}>
              <td className="tiny">{when(e.start_time)}</td><td><b>{e.home}</b> – <b>{e.away}</b><div className="tiny muted">{e.league || "—"}</div></td>
              <td><Badge kind={SIGNAL_KIND[e.status]}>{e.status.toLowerCase()}</Badge></td>
              {PARTS.map(([k]) => <td key={k} className="tiny">{e.parts[k] === "missing" || !e.parts[k] ? <span className="muted">missing</span> : <Badge kind={EVID[e.parts[k]]}>{e.parts[k]}</Badge>}</td>)}</tr>))}</tbody></table></div>)}
        <div className="tiny muted" style={{ marginTop: 8 }}>Measured = computed from stored data. Reported = somebody reported it, with a source. Opinion = public tips; they never count as support.</div>
      </Section>)}
      <Coverage days={days} />
      {open && <Modal wide title={one ? `${one.home} – ${one.away} · ${when(one.start_time)}` : "Match"} onClose={() => setOpen(null)}>
        <ErrorBox error={e1} />{one && one.event_id === open ? <><SignalParts o={one} /><div style={{ marginTop: 10 }}><Link to={`/research/${open}`}>Full match page →</Link></div></> : <Loading />}</Modal>}
    </Page>);
}
