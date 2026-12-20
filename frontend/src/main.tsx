import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter, NavLink, Route, Routes } from "react-router-dom";
import "./styles.css";
import Overview from "./pages/dashboard/Overview";
import Matches from "./pages/matches/Matches";
import MatchAnalysis from "./pages/analysis/MatchAnalysis";
import ValueBets from "./pages/analysis/ValueBets";
import Tickets from "./pages/tickets/Tickets";
import OddsMonitor from "./pages/matches/OddsMonitor";
import History from "./pages/analytics/History";
import Performance from "./pages/analytics/Performance";
import PaperTrading from "./pages/analytics/PaperTrading";
import Settings from "./pages/settings/Settings";

const NAV = [
  ["/", "Overview"], ["/matches", "Today's Matches"], ["/value-bets", "Value Bets"], ["/tickets", "Ticket Builder"],
  ["/odds", "Odds Monitor"], ["/history", "Prediction History"], ["/performance", "Performance Analytics"],
  ["/paper", "Paper Trading"],
  ["/settings", "Settings"],
];

function App() {
  return (
    <div className="layout">
      <aside className="sidebar">
        <div className="brand">AdmiralBet Analyst</div>
        <div className="brand-sub">Sports betting research · read-only</div>
        <nav className="nav">
          {NAV.map(([to, label]) => (
            <NavLink key={to} to={to} end={to === "/"}><span className="dot" />{label}</NavLink>
          ))}
        </nav>
        <div className="sidebar-foot">
          Predictions are estimates, never certainties. The system never places bets, deposits or withdraws.
          Play responsibly; 18+.
        </div>
      </aside>
      <main className="main">
        <Routes>
          <Route path="/" element={<Overview />} />
          <Route path="/matches" element={<Matches />} />
          <Route path="/matches/:id" element={<MatchAnalysis />} />
          <Route path="/value-bets" element={<ValueBets />} />
          <Route path="/tickets" element={<Tickets />} />
          <Route path="/odds" element={<OddsMonitor />} />
          <Route path="/history" element={<History />} />
          <Route path="/performance" element={<Performance />} />
          <Route path="/paper" element={<PaperTrading />} />
          <Route path="/settings" element={<Settings />} />
        </Routes>
      </main>
    </div>
  );
}

ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <BrowserRouter><App /></BrowserRouter>
  </React.StrictMode>,
);
