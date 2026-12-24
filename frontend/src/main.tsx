import React, { useEffect, useMemo, useRef, useState } from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, Navigate, NavLink, Route, Routes, useNavigate } from "react-router-dom";
import "./styles.css";
import { api, isDesktop, notify, post, when } from "./api";
import { REFRESH_EVENT, refreshAll } from "./components/ui";
import { UpdateBanner } from "./components/Update";
import Overview from "./pages/dashboard/Overview";
import TodaysMatches from "./pages/football/TodaysMatches";
import FootballIntelligence from "./pages/football/Intelligence";
import Injuries from "./pages/football/Injuries";
import BettingSources from "./pages/football/Sources";
import Archive from "./pages/sports/Archive";
import Predictions from "./pages/analytics/History";
import ValueBets from "./pages/analysis/ValueBets";
import Tickets from "./pages/tickets/Tickets";
import MatchAnalysis from "./pages/analysis/MatchAnalysis";
import MarketMovement from "./pages/matches/OddsMonitor";
import ModelResearch from "./pages/research/ResearchLab";
import PaperTrading from "./pages/analytics/PaperTrading";
import PerformanceCenter from "./pages/analytics/Performance";
import Agents from "./pages/system/Agents";
import Providers from "./pages/system/Providers";
import AutomationPage from "./pages/system/Automation";
import Settings from "./pages/settings/Settings";

export const NAV: [string, [string, string][]][] = [
  ["Football", [["/", "Football Dashboard"], ["/matches", "Today's Matches"], ["/predictions", "Football Predictions"],
    ["/value-bets", "Value Research"], ["/tickets", "Ticket Intelligence"]]],
  ["Information", [["/intelligence", "Football Intelligence"], ["/injuries", "Injury & Lineup Intelligence"],
    ["/sources", "Betting Sources"], ["/market", "Market Movement"]]],
  ["Research and tracking", [["/models", "Model Research"], ["/paper", "Paper Trading"], ["/performance", "Performance Center"]]],
  ["System", [["/automation", "Automation"], ["/agents", "AI Agents"], ["/providers", "Data Providers"], ["/settings", "Settings"],
    ["/archive", "Other sports (archive)"]]],
];

/** Addresses of earlier versions (saved links, stored notifications). */
const MOVED: [string, string][] = [["/events", "/matches?tab=started"], ["/live", "/matches?tab=started"], ["/research", "/matches"], ["/odds", "/market"],
  ["/lab", "/models"], ["/sports/football", "/intelligence"], ["/sports/tennis", "/archive"], ["/sports/basketball", "/archive"], ["/sports/other", "/archive"]];

const STEP_KIND: Record<string, string> = {
  ok: "good", warning: "warn", skipped: "", failed: "bad", timeout: "bad", cancelled: "bad", running: "info",
  pending: "", interrupted: "bad",
};

/** RUN FULL AI ANALYSIS: starts one orchestrated run and shows each agent's progress until it ends. */
function RunAnalysis() {
  const [open, setOpen] = useState(false);
  const [job, setJob] = useState<any>(null);
  const [run, setRun] = useState<any>(null);
  const [err, setErr] = useState<string | null>(null);
  const [hours, setHours] = useState(72);
  const timer = useRef<number | null>(null);
  const lastRun = useRef<number | null>(null);
  const nav = useNavigate();
  const running = run?.status === "running" || job?.status === "running";

  const stopPolling = () => { if (timer.current) window.clearInterval(timer.current); timer.current = null; };
  const poll = (jobId: string | null) => {
    stopPolling();
    timer.current = window.setInterval(async () => {
      try {
        const active = await api("/agents/runs/active");
        if (active) { setRun(active); lastRun.current = active.id; }
        if (jobId) {
          const j = await api(`/jobs/${jobId}`);
          setJob(j);
          if (j.status === "running") return;
          stopPolling();
          const rid = j.result?.agent_run_id;
          const final = rid ? await api(`/agents/runs/${rid}`) : null;
          if (final) setRun(final);
          const s = j.result || {};
          const msg = s.error ? `Run ended without a recommendation: ${s.error}`
            : s.no_bet ? "No qualified bets. Not playing is the correct decision."
              : `${s.qualified_bets} qualified selection(s), ${s.tickets} ticket(s). Review each one manually.`;
          notify("Analysis finished", msg);
          refreshAll();
        } else if (!active) {
          stopPolling();
          if (lastRun.current) setRun(await api(`/agents/runs/${lastRun.current}`));
          refreshAll();
        }
      } catch (e: any) { setErr(e.message); }
    }, 1200);
  };

  useEffect(() => {
    // A run started elsewhere (scheduled refresh) is shown too.
    api("/agents/runs/active").then((a) => { if (a) { setRun(a); poll(null); } }).catch(() => undefined);
    return stopPolling;
  }, []);

  const start = async () => {
    setErr(null); setOpen(true); setRun(null);
    try {
      const j = await post(`/agents/run?hours=${hours}`);
      setJob(j);
      poll(j.id);
    } catch (e: any) { setErr(e.message); }
  };
  const stop = async () => {
    if (!run?.id) return;
    try { await post(`/agents/runs/${run.id}/stop`); } catch (e: any) { setErr(e.message); }
  };

  const pr = run?.progress;
  const pctDone = pr ? Math.round((pr.done / Math.max(1, pr.total)) * 100) : 0;
  const result = job?.status !== "running" ? job?.result : null;
  return (
    <>
      <button className="btn primary" onClick={running ? () => setOpen(true) : start} title="Runs every agent once, in order">
        {running ? `ANALYSIS RUNNING · ${pctDone}%` : "▶ RUN FULL AI ANALYSIS"}
      </button>
      {open && (
        <div className="drawer">
          <div className="card-head" style={{ padding: "12px 14px 0" }}>
            <h2>Full AI analysis {run ? `· run #${run.id}` : ""}</h2>
            <div className="row" style={{ gap: 6 }}>
              {running && <button className="btn small danger" onClick={stop}>Stop run</button>}
              <button className="btn small" onClick={() => setOpen(false)}>Hide</button>
            </div>
          </div>
          <div style={{ padding: "0 14px 10px" }}>
            {!running && !run && (
              <div className="row tiny" style={{ marginBottom: 8 }}>Window:
                <select value={hours} onChange={(e) => setHours(+e.target.value)}>
                  <option value={24}>next 24h</option><option value={72}>next 72h</option><option value={168}>next 7 days</option>
                </select>
                <button className="btn small primary" onClick={start}>Start</button>
              </div>)}
            {err && <div className="banner bad">⚠ {err}</div>}
            {pr && <><div className="progress"><span style={{ width: `${pctDone}%` }} /></div>
              <div className="tiny muted" style={{ marginTop: 4 }}>{pr.done}/{pr.total} agents · {pr.current ? `now: ${pr.current}` : run.status}</div></>}
            {result && (
              <div className={`banner ${result.error ? "bad" : result.no_bet ? "warn" : "info"}`} style={{ marginTop: 10, marginBottom: 0 }}>
                <div>{result.error ? <>Run ended: {result.error}. No selection is recommended from it.</>
                  : result.no_bet ? <><b>NO BET.</b> No selection met every requirement{result.sent_to_review?.length ? `; ${result.sent_to_review.length} sent to manual review` : ""}.</>
                    : <><b>{result.qualified_bets}</b> qualified selection(s), <b>{result.tickets}</b> ticket(s). Review and confirm each yourself.</>}
                  <div className="row" style={{ marginTop: 6 }}>
                    <button className="btn small" onClick={() => { setOpen(false); nav("/value-bets"); }}>Value Research</button>
                    <button className="btn small" onClick={() => { setOpen(false); nav("/tickets"); }}>Tickets</button>
                    <button className="btn small" onClick={() => { setOpen(false); nav("/agents"); }}>Run details</button>
                  </div></div>
              </div>)}
          </div>
          {run?.steps && <ul className="steps">{run.steps.map((s: any) => (
            <li key={s.id}>
              <span className="st"><span className={`badge ${STEP_KIND[s.status] ?? ""}`}>{s.status}</span></span>
              <div style={{ minWidth: 0 }}>
                <div><b>{s.title}</b> {s.duration_ms != null && <span className="tiny muted">· {(s.duration_ms / 1000).toFixed(1)}s</span>}
                  {s.api_calls > 0 && <span className="tiny muted"> · {s.api_calls} API call(s)</span>}</div>
                {s.error && <div className="tiny neg">{s.error}</div>}
                {s.output?.reason && <div className="tiny muted">{s.output.reason}</div>}
              </div>
            </li>))}</ul>}
        </div>)}
    </>
  );
}

const PAGES = NAV.flatMap(([g, items]) => items.map(([to, label]) => ({ to, label, group: g })));

/** Ctrl+K: jump to any page, event or stored prediction. */
function CommandPalette({ onClose }: { onClose: () => void }) {
  const [q, setQ] = useState("");
  const [hits, setHits] = useState<any>({ events: [], predictions: [] });
  const [sel, setSel] = useState(0);
  const nav = useNavigate();
  useEffect(() => {
    if (q.trim().length < 2) { setHits({ events: [], predictions: [] }); return; }
    const t = window.setTimeout(() => api(`/search?q=${encodeURIComponent(q.trim())}`).then(setHits).catch(() => undefined), 180);
    return () => window.clearTimeout(t);
  }, [q]);
  const items = useMemo(() => {
    const ql = q.toLowerCase();
    const pages = PAGES.filter((p) => !ql || p.label.toLowerCase().includes(ql) || p.group.toLowerCase().includes(ql))
      .map((p) => ({ grp: "Pages", label: p.label, hint: p.group, to: p.to }));
    const evs = hits.events.map((e: any) => ({ grp: "Events", label: `${e.home} – ${e.away}`, hint: `${e.sport} · ${e.league || ""}`, to: `/research/${e.id}` }));
    const prs = hits.predictions.map((p: any) => ({ grp: "Predictions", label: `${p.event_label}: ${p.selection_label}`,
      hint: `@ ${p.odds?.toFixed(2)}${p.qualified ? " · qualified" : ""}${p.result ? ` · ${p.result}` : ""}`, to: `/research/${p.event_id}` }));
    return [...pages, ...evs, ...prs];
  }, [q, hits]);
  useEffect(() => setSel(0), [q]);
  const go = (to: string) => { nav(to); onClose(); };
  const key = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") { e.preventDefault(); setSel((s) => Math.min(items.length - 1, s + 1)); }
    if (e.key === "ArrowUp") { e.preventDefault(); setSel((s) => Math.max(0, s - 1)); }
    if (e.key === "Enter" && items[sel]) go(items[sel].to);
    if (e.key === "Escape") onClose();
  };
  let lastGrp = "";
  return (
    <div className="overlay" onMouseDown={onClose}>
      <div className="modal palette" onMouseDown={(e) => e.stopPropagation()}>
        <input autoFocus placeholder="Search pages, teams, leagues…" value={q} onChange={(e) => setQ(e.target.value)} onKeyDown={key} />
        <div style={{ maxHeight: "60vh", overflow: "auto", paddingBottom: 6 }}>
          {items.length === 0 && <div className="item muted">No match. Teams and players appear once their events are imported.</div>}
          {items.map((it, i) => {
            const head = it.grp !== lastGrp ? <div className="grp">{it.grp}</div> : null;
            lastGrp = it.grp;
            return (<React.Fragment key={it.grp + it.to + it.label}>{head}
              <div className={`item ${i === sel ? "sel" : ""}`} onMouseEnter={() => setSel(i)} onClick={() => go(it.to)}>
                <span>{it.label}</span><span className="tiny muted">{it.hint}</span></div></React.Fragment>);
          })}
        </div>
      </div>
    </div>
  );
}

const LEVEL_KIND: Record<string, string> = { critical: "bad", warning: "warn", info: "info" };

/** The bell: unread notifications from background jobs. In the desktop app it also shows each new notification
 *  at or above the configured level once as a system pop-up. */
function NotificationBell() {
  const [data, setData] = useState<any>(null);
  const [open, setOpen] = useState(false);
  const nav = useNavigate();
  const load = () => api("/notifications?limit=15").then(setData).catch(() => undefined);
  useEffect(() => {
    load();
    const desktopPoll = async () => {
      if (!isDesktop()) return;
      try {
        const items = await post("/notifications/desktop");
        for (const n of items) notify(n.title, n.message);
        if (items.length) load();
      } catch { /* backend not reachable yet */ }
    };
    desktopPoll();
    const t1 = window.setInterval(load, 30000);
    const t2 = window.setInterval(desktopPoll, 30000);
    window.addEventListener(REFRESH_EVENT, load);
    return () => { window.clearInterval(t1); window.clearInterval(t2); window.removeEventListener(REFRESH_EVENT, load); };
  }, []);
  const unread = data?.unread || 0;
  const worst = data?.unread_by_level?.critical ? "bad" : data?.unread_by_level?.warning ? "warn" : "";
  const readAll = async () => { await post("/notifications/read", {}); load(); };
  const go = async (n: any) => {
    if (!n.is_read) await post("/notifications/read", { ids: [n.id] });
    setOpen(false); load();
    if (n.link) nav(n.link);
  };
  return (
    <>
      <button className={`chip ${worst}`} style={{ cursor: "pointer", background: "transparent" }} onClick={() => setOpen(!open)}
        title={unread ? `${unread} unread notification(s)` : "No unread notifications"} aria-label="Notifications">
        <span className="d" />🔔 {unread || ""}
      </button>
      {open && (
        <div className="drawer" style={{ width: 380 }}>
          <div className="card-head" style={{ padding: "12px 14px 0" }}>
            <h2>Notifications</h2>
            <div className="row" style={{ gap: 6 }}>
              {unread > 0 && <button className="btn small" onClick={readAll}>Mark all read</button>}
              <button className="btn small" onClick={() => setOpen(false)}>Hide</button>
            </div>
          </div>
          <div style={{ padding: "4px 14px 12px" }}>
            {!data?.items?.length && <div className="tiny muted">No notifications.</div>}
            {data?.items?.map((n: any) => (
              <div key={n.id} onClick={() => go(n)} style={{ cursor: "pointer", padding: "8px 0", borderBottom: "1px solid var(--border)", opacity: n.is_read ? 0.55 : 1 }}>
                <div className="row" style={{ gap: 6 }}><span className={`badge ${LEVEL_KIND[n.level] || ""}`}>{n.level}</span><b>{n.title}</b></div>
                <div className="tiny muted" style={{ marginTop: 3 }}>{n.message}</div>
                <div className="tiny muted">{when(n.created_at)}</div>
              </div>))}
            <button className="btn small" style={{ marginTop: 8 }} onClick={() => { setOpen(false); nav("/automation"); }}>Automation &amp; all notifications</button>
          </div>
        </div>)}
    </>
  );
}

function TopBar() {
  const [palette, setPalette] = useState(false);
  const [risk, setRisk] = useState<any>(null);
  const [ver, setVer] = useState<string>("");
  const load = () => api("/risk").then(setRisk).catch(() => undefined);
  useEffect(() => {
    load();
    api("/health").then((h) => setVer(h.version)).catch(() => undefined);
    const k = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); setPalette(true); }
    };
    window.addEventListener("keydown", k);
    window.addEventListener(REFRESH_EVENT, load);
    const t = window.setInterval(load, 30000);
    return () => { window.removeEventListener("keydown", k); window.removeEventListener(REFRESH_EVENT, load); window.clearInterval(t); };
  }, []);
  return (
    <div className="topbar no-print">
      <div className="searchbox" onClick={() => setPalette(true)}>⌕ <span style={{ flex: 1, overflow: "hidden", textOverflow: "ellipsis" }}>Search pages, events, predictions</span><kbd>Ctrl</kbd><kbd>K</kbd></div>
      <span className="chip ok" title="The app never places bets, deposits or withdraws"><span className="d" />READ-ONLY</span>
      {risk && (risk.system_stopped
        ? <span className="chip bad" title="Kill switch is on: no analysis or recommendations"><span className="d" />SYSTEM STOPPED</span>
        : risk.warnings?.length ? <span className="chip warn" title={risk.warnings.join("\n")}><span className="d" />{risk.warnings.length} RISK WARNING(S)</span>
          : <span className="chip"><span className="d" style={{ background: "var(--good)" }} />RISK LIMITS OK</span>)}
      <span style={{ flex: 1 }} />
      {ver && <span className="tiny muted">v{ver}</span>}
      <NotificationBell />
      <RunAnalysis />
      {palette && <CommandPalette onClose={() => setPalette(false)} />}
    </div>
  );
}

function App() {
  return (
    <div className="layout">
      <aside className="sidebar no-print">
        <div className="brand"><img src="/logo.png" alt="" /><div><div className="t">AdmiralBet Analyst</div><div className="s">Research terminal</div></div></div>
        <nav className="nav">
          {NAV.map(([g, items]) => (
            <div key={g}><div className="nav-group">{g}</div>
              {items.map(([to, label]) => <NavLink key={to} to={to} end={to === "/"}><span className="dot" />{label}</NavLink>)}
            </div>))}
        </nav>
        <div className="sidebar-foot">
          Predictions are estimates, never certainties. The system never places bets, deposits or withdraws. Play responsibly; 18+.
        </div>
      </aside>
      <div className="content">
        <TopBar />
        <main className="main">
          <UpdateBanner />
          <Routes>
            <Route path="/" element={<Overview />} />
            <Route path="/matches" element={<TodaysMatches />} />
            <Route path="/intelligence" element={<FootballIntelligence />} />
            <Route path="/injuries" element={<Injuries />} />
            <Route path="/sources" element={<BettingSources />} />
            <Route path="/market" element={<MarketMovement />} />
            <Route path="/archive" element={<Archive />} />
            {MOVED.map(([from, to]) => <Route key={from} path={from} element={<Navigate to={to} replace />} />)}
            <Route path="/predictions" element={<Predictions />} />
            <Route path="/value-bets" element={<ValueBets />} />
            <Route path="/tickets" element={<Tickets />} />
            <Route path="/research/:id" element={<MatchAnalysis />} />
            <Route path="/models" element={<ModelResearch />} />
            <Route path="/paper" element={<PaperTrading />} />
            <Route path="/performance" element={<PerformanceCenter />} />
            <Route path="/automation" element={<AutomationPage />} />
            <Route path="/agents" element={<Agents />} />
            <Route path="/providers" element={<Providers />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="*" element={<div className="card">Page not found.</div>} />
          </Routes>
        </main>
      </div>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter><App /></BrowserRouter>
  </React.StrictMode>,
);
