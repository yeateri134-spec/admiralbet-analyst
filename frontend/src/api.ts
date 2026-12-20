declare global {
  interface Window {
    __ABA_TOKEN__?: string;
    __ABA_DESKTOP__?: boolean;
    __TAURI__?: { core: { invoke: (cmd: string, args?: Record<string, unknown>) => Promise<any> } };
  }
}

/** True when running inside the desktop shell (the shell injects a per-launch token). */
export const isDesktop = () => !!window.__ABA_DESKTOP__;

/** Desktop-only commands (notifications, open data folder). No-ops in a plain browser. */
export async function desktop<T = any>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (!window.__TAURI__) return null;
  try { return await window.__TAURI__.core.invoke(cmd, args); } catch { return null; }
}

export function notify(title: string, body: string) {
  void desktop("desktop_notify", { title, body });
}

function authHeaders(): Record<string, string> {
  return window.__ABA_TOKEN__ ? { "X-ABA-Token": window.__ABA_TOKEN__ } : {};
}

export async function api<T = any>(path: string, opts: RequestInit = {}): Promise<T> {
  const r = await fetch(`/api${path}`, {
    ...opts,
    headers: { "Content-Type": "application/json", ...authHeaders(), ...(opts.headers || {}) },
  });
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`;
    try {
      const j = await r.json();
      msg = j.detail || msg;
    } catch {
      /* ignore */
    }
    throw new Error(msg);
  }
  return r.json();
}

export const post = <T = any>(path: string, body?: unknown) =>
  api<T>(path, { method: "POST", body: body === undefined ? undefined : JSON.stringify(body) });
export const put = <T = any>(path: string, body: unknown) => api<T>(path, { method: "PUT", body: JSON.stringify(body) });

export const INSUFFICIENT = "Insufficient Data";

export function pct(x: any, digits = 1): string {
  if (x === null || x === undefined) return "—";
  if (typeof x === "string") return x;
  return `${(x * 100).toFixed(digits)}%`;
}
export function signedPct(x: any, digits = 1): string {
  if (x === null || x === undefined || typeof x === "string") return x ?? "—";
  return `${x >= 0 ? "+" : ""}${(x * 100).toFixed(digits)}%`;
}
export function num(x: any, digits = 2): string {
  if (x === null || x === undefined) return "—";
  if (typeof x === "string") return x;
  return x.toFixed(digits);
}
export function when(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  return d.toLocaleString(undefined, { weekday: "short", day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}
export const MARKET_LABEL: Record<string, string> = {
  "1X2": "1X2", DC: "Double chance", OU: "Goals O/U", BTTS: "BTTS", ML: "Winner", TOTAL: "Total pts", SPREAD: "Handicap",
};
