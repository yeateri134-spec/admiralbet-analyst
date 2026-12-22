import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { post, put, when } from "../api";
import { Badge, ErrorBox, JOB_ACTIVE, Loading, refreshAll, useApi } from "./ui";

const STEP: Record<string, ["good" | "warn" | "bad" | "info" | "", string]> = {
  ok: ["good", "works"], wait: ["info", "waiting"], you: ["warn", "needs you"], off: ["", "off"],
};
const STATE: Record<string, "good" | "warn" | "bad" | "info" | ""> = {
  RUNNING: "good", WORKING: "info", "READY TO START": "info", "NEEDS YOU": "warn", OFF: "", STOPPED: "bad",
};

/** The one thing only the user can bring: a key for AdmiralBet prices. Saving it runs the contract test at once. */
function PriceKey({ stored, onDone }: { stored: boolean; onDone: () => void }) {
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const go = async () => {
    setBusy(true); setErr(null);
    try {
      if (key.trim()) { await put("/secrets/oddspapi", { value: key.trim() }); setKey(""); }
      const r = await post("/feed/contract-test", { enable_on_success: true });
      if (r.ok) await post("/autopilot/start");
      else setErr(`The test did not pass, so no price is used: ${r.status.reason}`);
    } catch (e: any) { setErr(e.message); }
    setBusy(false); onDone();
  };
  return (
    <div style={{ marginTop: 12 }}>
      <div className="tiny" style={{ marginBottom: 6 }}>
        <b>Connect AdmiralBet prices.</b> Open a free account at oddspapi.io, copy the API key and paste it here. The key stays in the credential
        store of this computer. The test uses up to 6 requests of your monthly quota. Until then AdmiralBet prices come only from manual import.
        Never enter your AdmiralBet password anywhere in this app.
      </div>
      <div className="row">
        <input type="password" autoComplete="off" aria-label="OddsPapi key" placeholder={stored ? "key is saved; paste a new one to replace it" : "paste the OddsPapi key"}
          value={key} onChange={(e) => setKey(e.target.value)} style={{ minWidth: 280 }} />
        <button className="btn primary" disabled={busy || (!stored && !key.trim())} onClick={go}>{busy ? "Testing…" : stored && !key.trim() ? "Test the saved key" : "Save and test"}</button>
        <Link className="tiny" to="/providers">Details →</Link>
      </div>
      <ErrorBox error={err} />
    </div>);
}

/** What runs by itself, what is missing, and one button for the rest. */
export function Autopilot() {
  const { data: a, error, reload } = useApi("/autopilot");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const working = JOB_ACTIVE.includes(a?.job?.status);
  useEffect(() => {
    if (!working) return;
    const t = window.setInterval(reload, 4000);
    return () => { window.clearInterval(t); refreshAll(); };
  }, [working]);
  if (error) return <ErrorBox error={error} />;
  if (!a) return <Loading />;
  const done = () => { reload(); refreshAll(); };
  const start = async () => {
    setBusy(true); setErr(null);
    try { await post("/autopilot/start"); } catch (e: any) { setErr(e.message); }
    setBusy(false); done();
  };
  return (
    <div className="card" style={{ marginBottom: 14 }}>
      <div className="card-head"><h2>Autopilot <Badge kind={STATE[a.state] ?? ""}>{a.state}</Badge></h2>
        <div className="row">{a.can_start && <button className="btn primary" disabled={busy} onClick={start}>{busy ? "Starting…" : "Start Autopilot"}</button>}
          <Link className="tiny" to="/automation">Schedule →</Link></div></div>
      <div className="table-wrap"><table><tbody>{a.steps.map((s: any) => (
        <tr key={s.key}><td style={{ width: 110 }}><Badge kind={STEP[s.state][0]}>{STEP[s.state][1]}</Badge></td><td>{s.title}</td><td className="tiny muted">{s.detail}</td></tr>))}</tbody></table></div>
      {working && <div className="banner info" style={{ marginTop: 10 }}>The first run is working: matches, model, prices, analysis. You can leave this page.</div>}
      {!working && a.job && ["failed", "timeout"].includes(a.job.status) && <div className="banner bad" style={{ marginTop: 10 }}>The last run ({when(a.job.started_at)}) did not finish: {a.job.error}</div>}
      <ErrorBox error={err} />
      {a.needs === "prices" && <PriceKey stored={a.key_stored} onDone={done} />}
      <div className="tiny muted" style={{ marginTop: 10 }}>{a.never}</div>
    </div>);
}
