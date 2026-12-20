import { num, post, when } from "../../api";
import { Badge, Empty, JobButton, Loading, Page, Section, useApi } from "../../components/ui";

export default function ModelIntel() {
  const { data: models, reload } = useApi<any[]>("/models");
  const { data: ds, reload: reloadDs } = useApi("/data/status");
  const { data: src } = useApi("/sources");
  const { data: studies, reload: reloadStudies } = useApi("/research/studies");
  const done = () => { reload(); reloadDs(); reloadStudies(); };
  return (
    <Page title="Model Intelligence" sub="Model versions, training and the historical data behind them. Models change only through controlled retraining with a walk-forward backtest, never from a few results.">
      <Section title="Historical datasets">
        {!ds ? <Loading /> : (
          <table><thead><tr><th>Sport</th><th className="num">Matches</th><th>From</th><th>To</th><th>Source</th></tr></thead>
            <tbody>{["football", "tennis", "basketball"].map((s) => {
              const d = ds[s] || {};
              return (<tr key={s}><td style={{ textTransform: "capitalize" }}>{s}</td><td className="num">{d.rows ? d.rows.toLocaleString() : "—"}</td>
                <td className="tiny">{d.from || "—"}</td><td className="tiny">{d.to || "—"}</td>
                <td className="tiny muted">{s === "football" ? "football-data.co.uk" : s === "tennis" ? "tennis-data.co.uk" : src?.basketball?.note || "user-supplied CSV"}</td></tr>);
            })}</tbody></table>)}
        <div className="grid g2" style={{ marginTop: 12 }}>
          <JobButton label="Download football history" path="/data/download/football" kind="" onDone={done} />
          <JobButton label="Download tennis history" path="/data/download/tennis" kind="" onDone={done} />
        </div>
      </Section>
      <Section title="Training (download → walk-forward backtest → compare → register)">
        <div className="tiny muted" style={{ marginBottom: 10 }}>A new version replaces the active one only if it is significantly better on the same matches (paired block bootstrap of per-match out-of-sample log loss, 95% CI below zero). Manual promotion needs a written reason and is recorded in the audit log. "Active" is not "validated": see the validation column. Basketball has no validated training pipeline here and stays experimental.</div>
        <div className="grid g2">
          <JobButton label="Train football" path="/training/football" kind="" onDone={done} />
          <JobButton label="Train tennis" path="/training/tennis" kind="" onDone={done} />
          <JobButton label="Settle finished events" path="/settle" kind="" onDone={done} />
        </div>
      </Section>
      <Studies data={studies} onDone={done} />
      <Section title="Model versions">
        {!models ? <Loading /> : !models.length ? <Empty>No models registered yet.</Empty> : (
          <div className="table-wrap"><table><thead><tr><th>Sport</th><th>Version</th><th>Status</th><th>Validation</th><th>Registered</th><th>Key metrics</th><th /></tr></thead>
            <tbody>{models.map((m) => {
              let met: any = {};
              try { met = JSON.parse(m.metrics_json || "{}"); } catch { met = {}; }
              const keys = Object.entries(met).filter(([, v]) => typeof v === "number").slice(0, 4);
              return (<tr key={m.version}><td>{m.sport}</td><td className="mono">{m.version}</td>
                <td><Badge kind={m.status === "active" ? "good" : ""}>{m.status}</Badge></td>
                <td>{m.validation ? <Badge kind={m.validation.status === "MARKET-VALIDATED" ? "good" : "warn"}>{m.validation.status}</Badge> : <span className="muted tiny">not recorded</span>}
                  {m.validation?.promotion?.reason && <div className="tiny muted">{m.validation.promotion.reason}</div>}</td>
                <td className="tiny">{when(m.created_at)}</td>
                <td className="tiny">{keys.length ? keys.map(([k, v]: any) => `${k.replace(/_/g, " ")} ${Number.isInteger(v) ? v : num(v, 4)}`).join(" · ") : <span className="muted">—</span>}</td>
                <td>{m.status !== "active" && <button className="btn small" onClick={async () => {
                  const reason = window.prompt(`Make ${m.version} the active ${m.sport} model? It did not pass the automatic gate. Write the reason (min. 10 characters); it is stored in the audit log.`);
                  if (!reason || reason.trim().length < 10) return;
                  await post(`/models/${m.sport}/${m.version}/promote`, { reason }); reload();
                }}>Promote</button>}</td></tr>);
            })}</tbody></table></div>)}
      </Section>
    </Page>
  );
}

const BOOK_NAMES: Record<string, string> = {
  bet365_prematch: "Bet365 pre-match (decides)", bet365_closing: "Bet365 closing", pinnacle_prematch: "Pinnacle pre-match",
  pinnacle_closing: "Pinnacle closing", market_average_prematch: "Market average pre-match",
};
const ci = (c?: number[]) => (c ? `[${c[0] >= 0 ? "+" : ""}${c[0].toFixed(5)}, ${c[1] >= 0 ? "+" : ""}${c[1].toFixed(5)}]` : "");

function Studies({ data, onDone }: { data: any; onDone: () => void }) {
  const dv = data?.devig;
  const co = data?.correlation;
  return (
    <Section title="Research studies (local historical data)">
      <div className="tiny muted" style={{ marginBottom: 10 }}>Results of studies run on the downloaded football history. They are stored unchanged (append-only) and re-run after every football training. The ticket builder uses the correlation study; the de-vig study decides the default method only under a rule fixed before the study.</div>
      {!data ? <Loading /> : (<>
        {!dv ? <Empty>No de-vig study stored yet. Run the studies (needs the football history).</Empty> : (<>
          <h4 style={{ margin: "6px 0" }}>De-vig methods: log loss on historical outcomes <span className="tiny muted">({dv.data?.matches?.toLocaleString()} matches, {dv.data?.from} – {dv.data?.to}{dv.integrity_ok ? "" : " · INTEGRITY CHECK FAILED"})</span></h4>
          <div className="tiny" style={{ marginBottom: 6 }}><Badge kind={dv.decision?.change ? "warn" : "good"}>{dv.decision?.change ? `default → ${dv.decision.default}` : `default stays ${dv.decision?.default}`}</Badge> {dv.decision?.reason}</div>
          <div className="table-wrap"><table><thead><tr><th>Prices</th><th>Market</th><th className="num">Matches</th><th className="num">Margin</th>{["power", "shin", "multiplicative", "additive"].map((m) => <th key={m}>{m} (Δ vs power, 95% CI)</th>)}</tr></thead>
            <tbody>{Object.entries(dv.books || {}).flatMap(([book, mk]: any) => Object.entries(mk).map(([name, x]: any) => (
              <tr key={book + name}><td className="tiny">{BOOK_NAMES[book] || book}</td><td>{name}</td>
                {x.status ? <td colSpan={6} className="muted tiny">{x.status}</td> : (<>
                  <td className="num">{x.n.toLocaleString()}</td><td className="num">{(x.mean_margin * 100).toFixed(1)}%</td>
                  {["power", "shin", "multiplicative", "additive"].map((m) => {
                    const e = x.methods[m]; const d = e?.vs_power;
                    const sig = d && (d.ci95[0] > 0 || d.ci95[1] < 0);
                    return <td key={m} className="tiny mono">{e ? e.log_loss.toFixed(5) : "—"}{x.best === m ? " ★" : ""}
                      {d && <div className={sig ? (d.mean > 0 ? "neg" : "pos") : "muted"}>{d.mean >= 0 ? "+" : ""}{d.mean.toFixed(5)} {ci(d.ci95)}</div>}</td>;
                  })}</>)}</tr>)))}</tbody></table></div>
          {dv.gate_effect && !dv.gate_effect.status && <div className="tiny muted" style={{ marginTop: 6 }}>Effect on the evidence gate ({dv.gate_effect.model}, {dv.gate_effect.market}): {["power", "shin", "multiplicative"].map((m) => dv.gate_effect[m] && `${m}: model weight ${dv.gate_effect[m].w} ${ci(dv.gate_effect[m].w_ci95)}`).filter(Boolean).join(" · ")}</div>}
          {dv.gate_effect?.status && <div className="tiny muted" style={{ marginTop: 6 }}>Effect on the evidence gate: {dv.gate_effect.status}</div>}
        </>)}
        {!co ? <Empty>No correlation study stored yet.</Empty> : (<>
          <h4 style={{ margin: "14px 0 6px" }}>Correlation of outcomes between different matches on the same day <span className="tiny muted">({co.data?.matches?.toLocaleString()} matches{co.integrity_ok ? "" : " · INTEGRITY CHECK FAILED"})</span></h4>
          <div className="table-wrap"><table><thead><tr><th>Relation</th>{["H|H", "D|D", "A|A", "O25|O25", "H|A", "H|O25"].map((k) => <th key={k} className="num">{k}</th>)}</tr></thead>
            <tbody>{Object.entries(co.pairs || {}).map(([rel, tab]: any) => (
              <tr key={rel}><td className="tiny">{rel.replace(/_/g, " ")}</td>{["H|H", "D|D", "A|A", "O25|O25", "H|A", "H|O25"].map((k) => (
                <td key={k} className="num tiny mono">{tab[k] ? `${tab[k].phi >= 0 ? "+" : ""}${tab[k].phi.toFixed(4)}` : "—"}<div className="muted">{tab[k] ? ci(tab[k].ci95).replace(/(\d\.\d{4})\d/g, "$1") : ""}</div></td>))}</tr>))}</tbody></table></div>
          <div className="tiny muted" style={{ marginTop: 6 }}>H/D/A = home win/draw/away win, O25 = over 2.5 goals; phi = correlation of outcome residuals against the de-vigged closing price. {co.use_in_tickets}</div>
        </>)}
      </>)}
      <div className="grid g2" style={{ marginTop: 12 }}><JobButton label="Run research studies" path="/research/studies/run" kind="" onDone={onDone} /></div>
    </Section>
  );
}
