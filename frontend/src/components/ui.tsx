import { ReactNode, useEffect, useRef, useState } from "react";
import { api, post } from "../api";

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
        if (s.status !== "running") {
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
      <button className={`btn ${kind}`} onClick={start} disabled={job?.status === "running"}>
        {job?.status === "running" ? `${label}…` : label}
      </button>
      {err && <div className="banner bad" style={{ marginTop: 8 }}>{err}</div>}
      {job && (
        <div style={{ marginTop: 10 }}>
          <div className="row tiny">
            <Badge kind={job.status === "done" ? "good" : job.status === "failed" ? "bad" : "info"}>{job.status}</Badge>
            <span className="muted">{job.kind}</span>
          </div>
          <div className="joblog mono" style={{ marginTop: 6 }}>{(job.log || []).join("\n") || "starting…"}
            {job.result?.error ? `\nERROR: ${job.result.error}` : ""}</div>
        </div>
      )}
    </div>
  );
}
