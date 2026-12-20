import { num, post, when } from "../../api";
import { Badge, Empty, JobButton, Loading, Page, Section, useApi } from "../../components/ui";

export default function ModelIntel() {
  const { data: models, reload } = useApi<any[]>("/models");
  const { data: ds, reload: reloadDs } = useApi("/data/status");
  const { data: src } = useApi("/sources");
  const done = () => { reload(); reloadDs(); };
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
