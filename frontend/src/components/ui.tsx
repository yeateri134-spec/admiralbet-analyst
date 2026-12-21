import { ReactNode, useEffect, useRef, useState } from "react";
import { api, desktop, isDesktop, post } from "../api";

/** Pages reload their data when an analysis run (or another global change) finishes. */
export const REFRESH_EVENT = "aba:refresh";
export const refreshAll = () => window.dispatchEvent(new Event(REFRESH_EVENT));

export function useApi<T = any>(path: string | null, deps: any[] = []) {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);
  const reload = () => {
    if (!path) return;
    setLoading(true);
    api<T>(path)
      .then((d) => {
        setData(d);
        setError(null);
      })
      .catch((e) => setError(String(e.message || e)))
      .finally(() => setLoading(false));
  };
  useEffect(reload, [path, ...deps]);
  useEffect(() => {
    const h = () => reload();
    window.addEventListener(REFRESH_EVENT, h);
    return () => window.removeEventListener(REFRESH_EVENT, h);
  }, [path]);
  return { data, error, loading, reload };
}

export function Page({ title, sub, actions, children }: { title: string; sub?: ReactNode; actions?: ReactNode; children: ReactNode }) {
  return (
    <div>
      <div className="page-head">
        <div>
          <h1>{title}</h1>
          {sub && <div className="sub">{sub}</div>}
        </div>
        {actions && <div className="row">{actions}</div>}
      </div>
      {children}
    </div>
  );
}

export function Tile({ label, value, hint, small }: { label: string; value: ReactNode; hint?: ReactNode; small?: boolean }) {
  return (
    <div className="card tile">
      <div className="label">{label}</div>
      <div className={`value ${small ? "small" : ""}`}>{value}</div>
      {hint && <div className="hint">{hint}</div>}
    </div>
  );
}

export function Badge({ kind = "", children }: { kind?: "good" | "warn" | "bad" | "info" | ""; children: ReactNode }) {
  return <span className={`badge ${kind}`}>{children}</span>;
}

export function QualBadge({ qualified }: { qualified: boolean | number }) {
  return qualified ? <Badge kind="good">✓ Qualified</Badge> : <Badge>✕ Not qualified</Badge>;
}

/** Evidence grade: counts the evidence behind a selection; never derived from how large its probability is. */
export function GradeBadge({ grade }: { grade?: string | null }) {
  if (!grade) return <span className="muted tiny">—</span>;
  const kind = grade === "HIGH" ? "good" : grade === "MEDIUM" ? "info" : grade === "LOW" ? "warn" : "";
  return <Badge kind={kind as any}>{grade}</Badge>;
}

const GATE_TITLES: Record<string, string> = {
  data_quality: "Data quality", model_validation: "Model validation", uncertainty: "Probability uncertainty",
  market_comparison: "Market comparison", ev_threshold: "EV threshold", freshness: "Freshness", risk: "Risk",
};

/** The seven gates every selection must pass (value engine + Final Decision). */
export function GateList({ gates }: { gates?: Record<string, { status: string; detail: string[] }> | null }) {
  if (!gates) return <div className="tiny muted">Gate details were not recorded for this selection (analysed before they existed).</div>;
  const order = ["data_quality", "model_validation", "uncertainty", "market_comparison", "ev_threshold", "freshness", "risk"];
  return (<ul className="plain tiny">{order.filter((k) => gates[k]).map((k) => {
    const g = gates[k];
    const mark = g.status === "pass" ? "✓" : g.status === "fail" ? "✕" : "–";
    return (<li key={k}><span className={g.status === "pass" ? "pos" : g.status === "fail" ? "neg" : "muted"}>{mark} {GATE_TITLES[k]}</span>
      {g.detail.length > 0 && <span className="muted"> — {g.detail.join("; ")}</span>}</li>);
  })}</ul>);
}

export function Meter({ value, max = 100 }: { value: number | null | undefined; max?: number }) {
  if (value === null || value === undefined) return <span className="muted">—</span>;
  return (
    <div className="row" style={{ gap: 8, flexWrap: "nowrap" }}>
      <div className="meter" style={{ width: 70 }}>
        <span style={{ width: `${Math.max(0, Math.min(100, (value / max) * 100))}%` }} />
      </div>
      <span className="tiny" style={{ fontVariantNumeric: "tabular-nums" }}>{Math.round(value)}</span>
    </div>
  );
}

export function ErrorBox({ error }: { error: string | null }) {
  if (!error) return null;
  return <div className="banner bad">⚠ {error}</div>;
}

export function Loading() {
  return <div className="muted">Loading…</div>;
}

export function NoBet({ why }: { why?: ReactNode }) {
  return (
    <div className="card nobet">
      <div className="big">NO QUALIFIED BETS TODAY.</div>
      <div className="why">{why || "No selection met every statistical requirement. Not playing is the correct decision."}</div>
    </div>
  );
}

/** A job is active while it runs or waits for its next attempt. */
export const JOB_ACTIVE = ["running", "retry_wait"];
const JOB_KIND: Record<string, "good" | "warn" | "bad" | "info" | ""> = {
  done: "good", skipped: "", running: "info", retry_wait: "warn", failed: "bad", timeout: "bad",
  cancelled: "", interrupted: "bad",
};
export function JobStatus({ status }: { status: string }) {
  return <Badge kind={JOB_KIND[status] ?? ""}>{status.replace("_", " ")}</Badge>;
}

/** Starts a background job and shows its live log until it finishes. */
export function JobButton({ label, path, onDone, kind = "primary", confirm }: {
  label: string; path: string; onDone?: (job: any) => void; kind?: "primary" | "" | "danger"; confirm?: string;
}) {
  const [job, setJob] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const timer = useRef<number | null>(null);
  useEffect(() => () => { if (timer.current) window.clearInterval(timer.current); }, []);
  const start = async () => {
    if (confirm && !window.confirm(confirm)) return;
    setErr(null);
    try {
      const j = await post(path);
      setJob(j);
      timer.current = window.setInterval(async () => {
        const s = await api(`/jobs/${j.id}`);
        setJob(s);
        if (!JOB_ACTIVE.includes(s.status)) {
          if (timer.current) window.clearInterval(timer.current);
          onDone?.(s);
        }
      }, 1500);
    } catch (e: any) {
      setErr(e.message);
    }
  };
  return (
    <div style={{ width: "100%" }}>
      <button className={`btn ${kind}`} onClick={start} disabled={JOB_ACTIVE.includes(job?.status)}>
        {job?.status === "running" ? `${label}…` : job?.status === "retry_wait" ? `${label} (retry pending)` : label}
      </button>
      {err && <div className="banner bad" style={{ marginTop: 8 }}>{err}</div>}
      {job && (
        <div style={{ marginTop: 10 }}>
          <div className="row tiny">
            <JobStatus status={job.status} />
            <span className="muted">{job.kind}</span>
          </div>
          <div className="joblog mono" style={{ marginTop: 6 }}>{(job.log || []).join("\n") || "starting…"}
            {job.result?.error ? `\nERROR: ${job.result.error}` : ""}</div>
        </div>
      )}
    </div>
  );
}

export function Modal({ title, onClose, children, wide }: { title: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean }) {
  useEffect(() => {
    const k = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(); };
    window.addEventListener("keydown", k);
    return () => window.removeEventListener("keydown", k);
  }, [onClose]);
  return (
    <div className="overlay" onMouseDown={onClose}>
      <div className="modal" style={wide ? { width: "min(1000px, 94vw)" } : undefined} onMouseDown={(e) => e.stopPropagation()}>
        <div className="mh"><b>{title}</b><button className="btn small" onClick={onClose}>Close</button></div>
        <div className="mb">{children}</div>
      </div>
    </div>
  );
}

export function Tabs({ tabs, value, onChange }: { tabs: [string, ReactNode][]; value: string; onChange: (k: string) => void }) {
  return (
    <div className="tabs">{tabs.map(([k, label]) => (
      <div key={k} className={`tab ${value === k ? "active" : ""}`} onClick={() => onChange(k)}>{label}</div>))}</div>
  );
}

export function Section({ title, actions, children, style }: { title: ReactNode; actions?: ReactNode; children: ReactNode; style?: any }) {
  return (
    <div className="card" style={style}>
      <div className="card-head"><h2>{title}</h2>{actions && <div className="row">{actions}</div>}</div>
      {children}
    </div>
  );
}

export function Empty({ children }: { children: ReactNode }) {
  return <div className="muted" style={{ padding: "6px 0" }}>{children}</div>;
}

/** Saves a file into the app's exports folder (desktop) or downloads it (browser). */
function useSaver() {
  const [msg, setMsg] = useState<ReactNode>(null);
  const save = async (postPath: string, getPath: string) => {
    if (!isDesktop()) { window.location.href = `/api${getPath}`; return; }
    try {
      const r = await post(postPath);
      setMsg(<span className="tiny muted">Saved to {r.path} · <button className="btn link tiny" onClick={() => desktop("open_data_dir", { sub: "exports" })}>Open folder</button></span>);
    } catch (e: any) { setMsg(<span className="tiny neg">{e.message}</span>); }
  };
  return { msg, save };
}

/** Saves a file produced by the backend (desktop: exports folder; browser: download). */
export function SaveFileButton({ postPath, getPath, label }: { postPath: string; getPath: string; label: string }) {
  const { msg, save } = useSaver();
  return (<span className="row no-print" style={{ gap: 6 }}>
    <button className="btn small" onClick={() => save(postPath, getPath)}>{label}</button>{msg}</span>);
}

export function ExportButton({ dataset, label = "Export CSV" }: { dataset: string; label?: string }) {
  const { msg, save } = useSaver();
  return (<span className="row no-print" style={{ gap: 6 }}>
    <button className="btn small" onClick={() => save(`/export/${dataset}`, `/export/${dataset}.csv`)}>{label}</button>{msg}</span>);
}

export function PdfButton({ runId, label = "PDF report" }: { runId?: number | null; label?: string }) {
  const { msg, save } = useSaver();
  const q = runId ? `?run_id=${runId}` : "";
  return (<span className="row no-print" style={{ gap: 6 }}>
    <button className="btn small" onClick={() => save(`/report/pdf${q}`, `/report/pdf${q}`)}>{label}</button>{msg}</span>);
}

export function ExplainButton({ id, label = "Why?" }: { id: number; label?: string }) {
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const show = async () => {
    setOpen(true);
    try { setData(await api(`/explain/${id}`)); } catch (e: any) { setErr(e.message); }
  };
  return (<>
    <button className="btn small" onClick={(e) => { e.stopPropagation(); show(); }}>{label}</button>
    {open && (
      <Modal title={data?.title || "Explanation"} onClose={() => setOpen(false)}>
        <ErrorBox error={err} />
        {!data ? <Loading /> : (<div>
          <ul className="plain">{data.points.map((p: string) => <li key={p}>{p}</li>)}</ul>
          <div className={`banner ${data.verdict.startsWith("Qualified") ? "info" : "warn"}`} style={{ marginTop: 12 }}>{data.verdict}</div>
          {data.evidence_grade && <div style={{ marginTop: 10 }}><b>Evidence grade</b> <GradeBadge grade={data.evidence_grade} />
            <span className="tiny muted"> counts the evidence behind the selection; it is never based on how high the probability is.</span>
            {data.grade_notes?.length > 0 && <ul className="plain tiny muted">{data.grade_notes.map((n: string) => <li key={n}>{n}</li>)}</ul>}</div>}
          {data.gates && <><h3 style={{ marginTop: 10 }}>Gates</h3><GateList gates={data.gates} /></>}
          {data.notes?.length > 0 && <><h3>Limitations</h3><ul className="plain tiny">{data.notes.map((n: string) => <li key={n}>{n}</li>)}</ul></>}
          <h3 style={{ marginTop: 12 }}>Data sources</h3>
          <ul className="plain tiny muted">{data.sources.map((s: string) => <li key={s}>{s}</li>)}</ul>
          <div className="tiny muted" style={{ marginTop: 10 }}>{data.disclaimer}</div>
          <AiSummary id={id} />
        </div>)}
      </Modal>)}
  </>);
}

/** Optional plain-language AI summary of the computed explanation. Shows a button only when the feature is on and
 *  a key is configured; otherwise says how to turn it on. The summary never changes any number or recommendation. */
function AiSummary({ id }: { id: number }) {
  const [st, setSt] = useState<any>(null);
  const [res, setRes] = useState<any>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => { api("/llm/status").then(setSt).catch(() => setSt(null)); }, []);
  if (!st) return null;
  const ready = st.enabled && st.key_configured;
  return (<div style={{ marginTop: 14, borderTop: "1px solid var(--border)", paddingTop: 10 }}>
    <h3>AI summary <span className="tiny muted">(optional · text only)</span></h3>
    {!ready ? (<div className="tiny muted">
      {!st.enabled
        ? `Off. Turn it on in Settings → AI summaries${st.key_configured ? "" : " and add an Anthropic key on Data Providers"}.`
        : "On, but no Anthropic API key: add one on Data Providers."} The computed explanation above is complete without it.
    </div>) : (<>
      {!res && <button className="btn small" disabled={busy} onClick={async () => {
        setBusy(true);
        try { setRes(await post(`/explain/${id}/ai`, {})); } catch (e: any) { setRes({ status: "error", reason: e.message }); }
        setBusy(false);
      }}>{busy ? "Asking…" : `Summarise in plain language (1 request · ${st.calls_today}/${st.max_calls_per_day} today)`}</button>}
      {res?.status === "ok" && <div style={{ marginTop: 6 }}>
        <p style={{ margin: "4px 0", lineHeight: 1.55 }}>{res.text}</p>
        <div className="tiny muted">Written by {res.served_by || res.model}{res.cached ? " (saved earlier, no new request)" : ""}. Every number was checked against the computed explanation; it adds no information of its own.</div>
      </div>}
      {res && res.status !== "ok" && <div className="banner warn" style={{ marginTop: 6 }}>{res.reason}</div>}
    </>)}
  </div>);
}

export function SaveButton({ kind, refId, title }: { kind: "match" | "prediction" | "report"; refId: number; title: string }) {
  const [state, setState] = useState<string | null>(null);
  return (<button className="btn small" disabled={!!state} onClick={async () => {
    const r = await post("/saved", { kind, ref_id: refId, title });
    setState(r.duplicate ? "Already saved" : "Saved");
  }}>{state || "☆ Save"}</button>);
}
