import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api, pct, post, put, signedPct, when } from "../../api";
import {
  Badge, Empty, ErrorBox, JOB_ACTIVE, JobStatus, Loading, Modal, Page, SaveFileButton, Section, Tile, refreshAll, useApi,
} from "../../components/ui";
import { Field, Form } from "../settings/Settings";

const FIELDS: Field[] = [
  { key: "automation.refresh_minutes", label: "Analysis: every N minutes (0 = off, min 15)", hint: "Runs only when prices, matches, results or the model changed." },
  { key: "automation.fixtures_hours", label: "Upcoming matches: every N hours (0 = off)", hint: "Finds the next round and other bookmakers' prices (football-data.co.uk)." },
  { key: "automation.feed_hours", label: "AdmiralBet prices: every N hours (0 = off)", hint: "Only when the feed has passed its contract test. Paced to the monthly quota." },
  { key: "automation.odds_watch_minutes", label: "Odds & event monitoring: every N minutes (0 = off, min 5)", hint: "Local checks only, no external call." },
  { key: "automation.settlement_hours", label: "Results & settlement: every N hours (0 = off)", hint: "Downloads results only when a finished match is waiting." },
  { key: "automation.health_hours", label: "Provider checks: every N hours (0 = off)", hint: "Only providers you enabled with a key." },
  { key: "automation.research_days", label: "Research checks: every N days (0 = off)", hint: "Drift check and market study, only when there are new matches." },
  { key: "automation.candidate_days", label: "Candidate model: every N days (0 = off)", hint: "Trained for comparison only. It is never activated automatically." },
  { key: "automation.holdout", label: "Locked test on future matches: collect results once a week", type: "bool", hint: "Results of the 22 locked leagues (football-data.co.uk). It is evaluated only on the checkpoint days." },
  { key: "automation.daily_report", label: "Daily report", type: "bool" },
  { key: "automation.report_hour", label: "Daily report hour (Europe/Belgrade, 0–23)" },
  { key: "automation.max_api_calls_per_day", label: "External calls per day by scheduled jobs (hard cap)", hint: "A scheduled job that could exceed it does not start. Manual runs are counted too." },
  { key: "notifications.desktop", label: "Desktop pop-ups (desktop app)", type: "bool" },
  { key: "notifications.min_level", label: "Lowest level shown as a pop-up", type: "select", options: [["info", "info"], ["warning", "warning"], ["critical", "critical"]] },
];

const STATE: Record<string, ["good" | "warn" | "bad", string]> = {
  active: ["good", "● ACTIVE"], paused: ["warn", "❚❚ PAUSED"], stopped: ["bad", "■ SYSTEM STOPPED"],
};

function Settings({ onSaved }: { onSaved: () => void }) {
  const { data } = useApi("/settings");
  const [vals, setVals] = useState<any>(null);
  const [msg, setMsg] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  useEffect(() => { if (data) setVals({ ...data.values }); }, [data]);
  if (!vals) return <Loading />;
  const save = async () => {
    setErr(null); setMsg(null);
    try {
      await put("/settings", Object.fromEntries(FIELDS.map((f) => [f.key, vals[f.key]])));
      setMsg("Saved. The schedule was updated."); onSaved();
    } catch (e: any) { setErr(e.message); }
  };
  return (<>
    <Form fields={FIELDS} values={vals} onChange={(k, v) => setVals({ ...vals, [k]: v })} />
    <div className="row" style={{ marginTop: 12 }}>
      <button className="btn primary" onClick={save}>Save schedule</button>
      {msg && <span className="tiny muted">{msg}</span>}
    </div>
    <ErrorBox error={err} />
  </>);
}

function JobLog({ id, onClose }: { id: string; onClose: () => void }) {
  const [job, setJob] = useState<any>(null);
  useEffect(() => {
    let t: number | undefined;
    const load = () => api(`/jobs/${id}`).then((j) => {
      setJob(j);
      if (JOB_ACTIVE.includes(j.status)) t = window.setTimeout(load, 1500);
    }).catch(() => undefined);
    load();
    return () => window.clearTimeout(t);
  }, [id]);
  return (
    <Modal title={job ? `${job.kind} · ${job.id}` : "Job"} onClose={onClose} wide>
      {!job ? <Loading /> : <>
        <div className="row tiny" style={{ marginBottom: 8 }}>
          <JobStatus status={job.status} /><span className="muted">trigger {job.trigger} · attempt {job.attempt}/{job.max_attempts}
            · started {when(job.started_at)} · finished {when(job.finished_at)}</span>
        </div>
        {job.error && <div className="banner bad">{job.error}</div>}
        {job.next_retry_at && job.status === "retry_wait" && <div className="banner warn">Next attempt at {when(job.next_retry_at)}.</div>}
        <div className="joblog mono">{(job.log || []).join("\n") || "no log lines"}</div>
        {job.result && !job.result.error && <details style={{ marginTop: 8 }}><summary className="tiny">Result</summary>
          <pre className="joblog mono">{JSON.stringify(job.result, null, 2)}</pre></details>}
      </>}
    </Modal>
  );
}

function Jobs({ refreshKey }: { refreshKey: number }) {
  const [kind, setKind] = useState("");
  const { data, error, reload } = useApi(`/jobs?limit=60${kind ? `&kind=${kind}` : ""}`, [refreshKey]);
  const [open, setOpen] = useState<string | null>(null);
  const cancel = async (id: string) => {
    if (!window.confirm("Cancel this job? A running job stops at its next step; a waiting retry does not run.")) return;
    await post(`/jobs/${id}/cancel`); reload();
  };
  return (
    <Section title="Job history" actions={<select value={kind} onChange={(e) => setKind(e.target.value)}>
      <option value="">all kinds</option>
      {["analysis", "fixtures", "admiralbet_feed", "data_refresh", "settlement", "odds_watch", "provider_health", "daily_report", "holdout", "research"].map((k) => <option key={k} value={k}>{k}</option>)}
    </select>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : data.length === 0 ? <Empty>No jobs yet.</Empty> : (
        <div className="table-wrap"><table>
          <thead><tr><th>Started</th><th>Kind</th><th>Trigger</th><th>Status</th><th>Attempt</th><th>Finished</th><th>Note</th><th /></tr></thead>
          <tbody>{data.map((j: any) => (
            <tr key={j.id}>
              <td className="tiny">{when(j.started_at || j.created_at)}</td><td>{j.kind}</td><td className="tiny muted">{j.trigger}</td>
              <td><JobStatus status={j.status} /></td><td className="tiny">{j.attempt}/{j.max_attempts}</td>
              <td className="tiny">{when(j.finished_at)}</td>
              <td className="tiny" style={{ maxWidth: 360 }}>{jobNote(j)}</td>
              <td><span className="row" style={{ gap: 6 }}>
                <button className="btn small" onClick={() => setOpen(j.id)}>Log</button>
                {JOB_ACTIVE.includes(j.status) && <button className="btn small danger" onClick={() => cancel(j.id)}>Cancel</button>}
              </span></td>
            </tr>))}</tbody></table></div>)}
      {open && <JobLog id={open} onClose={() => { setOpen(null); reload(); }} />}
    </Section>
  );
}

function ReportView({ day, onClose }: { day: string; onClose: () => void }) {
  const { data, error } = useApi(`/reports/daily/${day}`);
  const r = data?.report;
  return (
    <Modal title={`Daily report ${day}`} onClose={onClose} wide>
      <ErrorBox error={error} />
      {!r ? <Loading /> : <>
        <div className="row" style={{ justifyContent: "space-between", marginBottom: 8 }}>
          <span className="tiny muted">Generated {when(r.generated_at)} · {data.integrity_ok ? <Badge kind="good">checksum OK</Badge> : <Badge kind="bad">checksum mismatch</Badge>}</span>
          <SaveFileButton postPath={`/reports/daily/${day}/save`} getPath={`/reports/daily/${day}.md`} label="Save as Markdown" />
        </div>
        <div className="banner info">{r.disclaimer}</div>
        {r.attention.length > 0
          ? r.attention.map((a: string) => <div key={a} className="banner warn">⚠ {a}</div>)
          : <div className="tiny muted" style={{ marginBottom: 8 }}>Nothing needs attention.</div>}
        <div className="grid g4">
          <Tile small label="Analysis runs (24 h)" value={r.analysis.runs_24h} hint={`${r.analysis.scheduled_24h} scheduled · ${r.analysis.failed_24h} not ok`} />
          <Tile small label="TRACKED (flat, not money)" value={typeof r.tracked.yield === "string" ? r.tracked.yield : signedPct(r.tracked.yield)} hint={`${r.tracked.settled} settled · ${r.tracked.settled_24h} in 24 h`} />
          <Tile small label="PAPER (simulated)" value={typeof r.paper.yield === "string" ? r.paper.yield : signedPct(r.paper.yield)}
            hint={<>{r.paper.settled} settled · {r.paper.open} open · <b>{r.paper.validation}</b></>} />
          <Tile small label="REAL (your bets)" value={r.real.realised_pnl} hint={`open exposure ${r.real.open_exposure} · today ${r.real.today_pnl}`} />
        </div>
        <div className="tiny muted" style={{ margin: "6px 0 10px" }}>{r.never_mixed}</div>
        <div className="grid g2">
          <div className="card"><h2>Automation</h2>
            <div className="tiny">Paused: {r.automation.paused ? "yes" : "no"} · external calls {r.automation.api_usage.used} of {r.automation.api_usage.cap} ({r.automation.api_usage.day})</div>
            <table style={{ marginTop: 6 }}><tbody>{r.automation.jobs_24h.map((j: any) => (
              <tr key={j.kind + j.status}><td>{j.kind}</td><td><JobStatus status={j.status} /></td><td>{j.n}</td></tr>))}</tbody></table>
          </div>
          <div className="card"><h2>Closing capture &amp; paper</h2>
            <div className="tiny">Needed now: {r.closing_capture.needed_now} · upcoming: {r.closing_capture.upcoming}</div>
            <div className="tiny">Paper CLV mean: {r.paper.clv_mean == null ? "—" : pct(r.paper.clv_mean)} (n={r.paper.clv_n ?? 0}) · hash chain {r.paper.chain_ok ? "verified" : "BROKEN"}</div>
            {r.paper.validation_failed?.length > 0 && <div className="tiny muted">Not validated: {r.paper.validation_failed.join("; ")}</div>}
          </div>
        </div>
      </>}
    </Modal>
  );
}

function Reports({ refreshKey }: { refreshKey: number }) {
  const { data } = useApi("/reports/daily", [refreshKey]);
  const [open, setOpen] = useState<string | null>(null);
  return (
    <Section title="Daily reports">
      <div className="tiny muted" style={{ marginBottom: 8 }}>One report per day, stored unchangeable with a checksum. TRACKED, PAPER and REAL stay separate.</div>
      {!data ? <Loading /> : data.length === 0 ? <Empty>No report yet. The first one is made at the configured hour, or use “Run now”.</Empty> : (
        <div className="row" style={{ flexWrap: "wrap", gap: 6 }}>{data.map((r: any) => (
          <button key={r.day} className="btn small" onClick={() => setOpen(r.day)}>{r.day}</button>))}</div>)}
      {open && <ReportView day={open} onClose={() => setOpen(null)} />}
    </Section>
  );
}

function Notifications({ refreshKey }: { refreshKey: number }) {
  const { data, reload } = useApi("/notifications?limit=40", [refreshKey]);
  return (
    <Section title={`Notifications${data?.unread ? ` · ${data.unread} unread` : ""}`}
      actions={data?.unread ? <button className="btn small" onClick={async () => { await post("/notifications/read", {}); reload(); refreshAll(); }}>Mark all read</button> : undefined}>
      {!data ? <Loading /> : data.items.length === 0 ? <Empty>No notifications.</Empty> : (
        <div className="table-wrap"><table><tbody>{data.items.map((n: any) => (
          <tr key={n.id} style={{ opacity: n.is_read ? 0.6 : 1 }}>
            <td className="tiny" style={{ whiteSpace: "nowrap" }}>{when(n.created_at)}</td>
            <td><Badge kind={n.level === "critical" ? "bad" : n.level === "warning" ? "warn" : "info"}>{n.level}</Badge></td>
            <td><b>{n.title}</b><div className="tiny muted">{n.message}</div></td>
            <td>{n.link && <Link className="tiny" to={n.link}>Open</Link>}</td>
          </tr>))}</tbody></table></div>)}
    </Section>
  );
}

const TASK_NAME: Record<string, string> = {
  provider_health: "Provider checks", fixtures: "Match discovery", admiralbet_feed: "AdmiralBet prices", data_refresh: "Results and statistics", settlement: "Settlement",
  analysis: "Analysis", odds_watch: "Monitoring", daily_report: "Daily report", research: "Research",
};

function Background({ b, onChange }: { b: any; onChange: () => void }) {
  const [minutes, setMinutes] = useState<number>(b.minutes);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const save = async (values: any) => {
    setBusy(true); setErr(null);
    try { await put("/settings", values); onChange(); } catch (e: any) { setErr(e.message); }
    setBusy(false);
  };
  const r = b.last_run;
  const ran = (r?.tasks || []).filter((t: any) => t.job_id);
  return (
    <Section title="When the app is closed" actions={b.supported && (
      <button className={`btn ${b.enabled ? "" : "primary"}`} disabled={busy} onClick={() => save({ "automation.background": !b.enabled })}>{b.enabled ? "Turn off background runs" : "Turn on background runs"}</button>)}>
      <ErrorBox error={err} />
      {!b.supported ? <p style={{ marginTop: 0 }}>Background runs work {b.reason}. Here the schedule runs only while this server is running.</p> : (<>
        <div className="row"><Badge kind={b.enabled && b.installed ? "good" : b.enabled ? "bad" : undefined}>{b.enabled ? (b.installed ? "ON" : "NOT ACTIVE") : "OFF"}</Badge>
          <span>{!b.enabled ? "The schedule stops when you close the app." : b.installed ? `Windows starts the app without a window every ${b.minutes} minutes and it does what is due.` : "Turned on here, but Windows has no entry for it. The schedule stops when you close the app."}</span></div>
        {b.error && <div className="banner bad" style={{ marginTop: 8 }}>{b.error}</div>}
        {b.enabled && <div className="row" style={{ marginTop: 10 }}>
          <label className="tiny muted" htmlFor="bg-min">Every N minutes (15 to 720)</label>
          <input id="bg-min" type="number" min={15} max={720} value={minutes} onChange={(e) => setMinutes(+e.target.value)} style={{ width: 90 }} />
          <button className="btn small" disabled={busy || minutes === b.minutes} onClick={() => save({ "automation.background_minutes": minutes })}>Save</button></div>}
      </>)}
      {r && <div className="tiny" style={{ marginTop: 10 }}><b>Last background run</b> {when(r.started)}: {r.result}.{" "}
        {ran.length ? ran.map((t: any) => `${TASK_NAME[t.task] || t.task}: ${t.status}${t.note ? ` (${t.note})` : ""}`).join(" · ") : r.tasks?.length ? "Nothing was due." : ""}</div>}
      <div className="tiny muted" style={{ marginTop: 8 }}>{b.limits}</div>
    </Section>);
}

/** One line for the jobs table. Results are free-form JSON: never render an object or a list directly. */
function jobNote(j: any): string {
  if (j.error) return String(j.error);
  const sk = j.result?.skipped;
  if (typeof sk === "string") return sk;
  if (Array.isArray(sk)) return sk.length ? `${sk.length} event(s) not analysed` : "";
  return "";
}

export default function Automation() {
  const { data: st, error, reload } = useApi("/automation");
  const [busy, setBusy] = useState<string | null>(null);
  const [err, setErr] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const active = (st?.running || []).length > 0;
  useEffect(() => {
    const t = window.setInterval(() => { reload(); setTick((x) => x + 1); }, active ? 3000 : 20000);
    return () => window.clearInterval(t);
  }, [active]);
  if (error) return <ErrorBox error={error} />;
  if (!st) return <Loading />;
  const [kind, label] = STATE[st.state] || ["", st.state];
  const toggle = async () => {
    setErr(null);
    try { await post(st.paused ? "/automation/resume" : "/automation/pause"); reload(); refreshAll(); } catch (e: any) { setErr(e.message); }
  };
  const runNow = async (key: string) => {
    setErr(null); setBusy(key);
    try { await post(`/automation/run/${key}`); } catch (e: any) { setErr(e.message); }
    setBusy(null); reload(); setTick((x) => x + 1);
  };
  return (
    <Page title="Automation"
      sub="Scheduled analysis, monitoring, settlement and reports. It ends at prepared tickets: you review and place any bet yourself on the official site."
      actions={st.state !== "stopped" && <button className={`btn ${st.paused ? "primary" : ""}`} onClick={toggle}>{st.paused ? "▶ Resume automation" : "❚❚ Pause automation"}</button>}>
      <ErrorBox error={err} />
      <div className={`banner ${kind === "good" ? "info" : kind}`}>
        <Badge kind={kind}>{label}</Badge>{" "}
        {st.state === "active" && <>Scheduled jobs start on time when the checks below pass. {st.background.enabled && st.background.installed ? "When the app is closed, Windows continues with background runs." : "Closing the app stops the schedule; unfinished settlement and report jobs resume at the next start."}</>}
        {st.state === "paused" && "No scheduled job starts. Jobs already running finish. You can still start a task manually."}
        {st.state === "stopped" && <>The kill switch is on: nothing runs, not even manually. Re-enable the system in <Link to="/settings">Settings</Link>.</>}
      </div>
      <div className="grid g4">
        <Tile label="State" value={label} />
        <Tile label="External calls today" value={`${st.api_usage.used} / ${st.api_usage.cap}`} hint={st.api_usage.day_basis} />
        <Tile label="Running jobs" value={st.running.length} hint={st.running.map((j: any) => j.kind).join(", ") || "none"} />
        <Tile label="Failures (24 h)" value={st.tasks.reduce((a: number, t: any) => a + t.failures_24h, 0)} hint="failed, timed out or interrupted" />
      </div>
      <Section title="Schedule">
        <div className="table-wrap"><table>
          <thead><tr><th>Task</th><th>Schedule</th><th>Next run</th><th>Last check</th><th>Last job</th><th>Network</th><th /></tr></thead>
          <tbody>{st.tasks.map((t: any) => (
            <tr key={t.key}>
              <td style={{ maxWidth: 340 }}><b>{t.title}</b><div className="tiny muted">{t.what}</div></td>
              <td className="tiny">{t.enabled ? t.schedule : <Badge>off</Badge>}</td>
              <td className="tiny">{st.state === "active" && t.next_run ? when(t.next_run) : "—"}</td>
              <td className="tiny" style={{ maxWidth: 220 }}>{t.last_check ? <>{t.last_check.decision}<div className="muted">{t.last_check.reason}</div></> : "—"}</td>
              <td className="tiny">{t.last_job ? <><JobStatus status={t.last_job.status} /> <span className="muted">{when(t.last_job.finished_at || t.last_job.started_at)}</span>
                {t.failures_24h > 0 && <div className="neg">{t.failures_24h} failure(s) in 24 h</div>}</> : "never"}</td>
              <td className="tiny muted" style={{ maxWidth: 200 }}>{t.network}</td>
              <td><button className="btn small" disabled={st.state === "stopped" || busy === t.key} onClick={() => runNow(t.key)}>{busy === t.key ? "…" : "Run now"}</button></td>
            </tr>))}</tbody></table></div>
        <div className="tiny muted" style={{ marginTop: 8 }}>{st.note} Before a scheduled job starts it is checked in this order: kill switch, pause, the daily cap on external calls, and whether there is anything to do. Each time slot runs at most once, also across a restart.</div>
      </Section>
      <Background b={st.background} onChange={() => { reload(); refreshAll(); }} />
      <div className="grid g2">
        <Section title="Schedule & notification settings"><Settings onSaved={() => { reload(); refreshAll(); }} /></Section>
        <Notifications refreshKey={tick} />
      </div>
      <Jobs refreshKey={tick} />
      <Reports refreshKey={tick} />
    </Page>
  );
}
