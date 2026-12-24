import { useEffect, useState } from "react";
import { api, desktop, isDesktop } from "../api";

/** Status of the desktop shell's updater (desktop/src-tauri/src/updates.rs). */
export type UpdateStatus = {
  phase: "idle" | "checking" | "current" | "available" | "downloading" | "waiting" | "installing" | "failed" | "unreachable";
  current: string; latest: string | null; notes: string | null; received: number; total: number | null; message: string | null; can_install: boolean;
};

const EVENT = "aba-update";
const SIX_HOURS = 6 * 3600 * 1000;
const ACTIVE = ["checking", "downloading", "waiting", "installing"];
const RELEASES = "https://github.com/yeateri134-spec/admiralbet-analyst/releases/latest";

/** Runs one updater command and tells the banner. null = no updater here (browser). */
export async function updater(cmd: "update_state" | "update_check" | "update_install" | "update_cancel"): Promise<UpdateStatus | null> {
  const s = await desktop<UpdateStatus>(cmd);
  if (s) window.dispatchEvent(new CustomEvent(EVENT, { detail: s }));
  return s;
}

/** Shown on every page of the desktop app when a newer version exists. Nothing is installed without the click. */
export function UpdateBanner() {
  const [s, setS] = useState<UpdateStatus | null>(null);
  const [later, setLater] = useState<string | null>(null);
  const active = !!s && ACTIVE.includes(s.phase);

  useEffect(() => {
    if (!isDesktop()) return;
    const got = (e: Event) => setS((e as CustomEvent<UpdateStatus>).detail);
    window.addEventListener(EVENT, got);
    void updater("update_state");
    const look = async () => {
      try { if ((await api("/settings"))["update.auto_check"] === false) return; } catch { return; }
      const now = await updater("update_state");
      if (now && ["idle", "current", "unreachable"].includes(now.phase)) await updater("update_check");
    };
    const first = window.setTimeout(look, 5000);
    const again = window.setInterval(look, SIX_HOURS);
    return () => { window.removeEventListener(EVENT, got); window.clearTimeout(first); window.clearInterval(again); };
  }, []);

  useEffect(() => {
    if (!active) return;
    const t = window.setInterval(() => void updater("update_state"), 1000);
    return () => window.clearInterval(t);
  }, [active]);

  if (!s || !["available", "downloading", "waiting", "installing", "failed"].includes(s.phase)) return null;
  if (later === s.latest && (s.phase === "available" || s.phase === "failed")) return null;
  const done = s.total ? Math.min(100, Math.round((s.received / s.total) * 100)) : null;
  const hide = <button className="btn small" onClick={() => setLater(s.latest)}>Later</button>;
  return (
    <div className={`banner update no-print ${s.phase === "failed" ? "bad" : "info"}`} data-update={s.phase} role="status">
      {s.phase === "available" && <>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <span><b>Version {s.latest} is available</b> (you have {s.current}).</span>
          <span className="row" style={{ gap: 6 }}>
            {s.can_install ? <button className="btn small primary" onClick={() => void updater("update_install")}>Update now</button>
              : <a className="btn small" href={RELEASES}>Release page</a>}{hide}</span>
        </div>
        {s.can_install && <div className="tiny">Your data stays. The app stores a backup, closes, installs the new version and opens again.</div>}
        {s.notes && <details className="tiny" style={{ marginTop: 4 }}><summary>What is new</summary><div style={{ whiteSpace: "pre-line" }}>{s.notes}</div></details>}
      </>}
      {s.phase === "downloading" && <>
        <div className="row" style={{ justifyContent: "space-between" }}>
          <span>Downloading version {s.latest}… {done !== null ? `${done}%` : `${(s.received / 1048576).toFixed(0)} MB`}</span>
          <button className="btn small" onClick={() => void updater("update_cancel")}>Cancel</button>
        </div>
        {done !== null && <div className="progress" style={{ marginTop: 6 }}><span style={{ width: `${done}%` }} /></div>}
      </>}
      {s.phase === "waiting" && <div className="row" style={{ justifyContent: "space-between" }}>
        <span>Version {s.latest} is downloaded. {s.message}. The update then continues by itself.</span>
        <button className="btn small" onClick={() => void updater("update_cancel")}>Cancel</button></div>}
      {s.phase === "installing" && <>Installing version {s.latest}. The app closes now and opens again by itself.</>}
      {s.phase === "failed" && <div className="row" style={{ justifyContent: "space-between" }}>
        <span><b>Version {s.latest} was not installed.</b> {s.message}</span>
        <span className="row" style={{ gap: 6 }}><button className="btn small" onClick={() => void updater("update_install")}>Try again</button>{hide}</span></div>}
    </div>
  );
}
