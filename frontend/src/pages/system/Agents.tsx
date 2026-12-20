import { useState } from "react";
import { when } from "../../api";
import { Badge, Empty, ErrorBox, ExportButton, Loading, Page, Section, useApi } from "../../components/ui";

const KIND: Record<string, "good" | "warn" | "bad" | "info" | ""> = {
  ok: "good", done: "good", warning: "warn", skipped: "", failed: "bad", timeout: "bad", cancelled: "bad",
  interrupted: "bad", running: "info", pending: "",
};

function RunDetail({ id }: { id: number }) {
  const { data, error } = useApi(`/agents/runs/${id}`, [id]);
  if (error) return <ErrorBox error={error} />;
  if (!data) return <Loading />;
  return (
    <Section title={<>Run #{data.id} <Badge kind={KIND[data.status]}>{data.status}</Badge></>}
      actions={<span className="tiny muted">{when(data.started_at)} · trigger {data.trigger} · {data.usage ? `${data.usage.api_calls} API call(s), ${data.usage.seconds}s` : ""}</span>}>
      {data.budget && <div className="tiny muted" style={{ marginBottom: 8 }}>Budget: at most {data.budget.max_api_calls} external API calls and {data.budget.max_seconds}s for the whole run; {data.budget.max_llm_calls} language-model calls.</div>}
      <div className="table-wrap"><table>
        <thead><tr><th>#</th><th>Agent</th><th>Status</th><th className="num">Time</th><th className="num">API calls</th><th>Output</th></tr></thead>
        <tbody>{data.steps.map((s: any) => (
          <tr key={s.id}><td className="tiny">{s.seq + 1}</td><td><b>{s.title}</b></td>
            <td><Badge kind={KIND[s.status]}>{s.status}</Badge></td>
            <td className="num tiny">{s.duration_ms != null ? `${(s.duration_ms / 1000).toFixed(2)}s` : "—"}</td>
            <td className="num">{s.api_calls ?? 0}</td>
            <td className="tiny">{s.error && <div className="neg">{s.error}</div>}
              {s.warnings?.length > 0 && <ul className="plain">{s.warnings.slice(0, 6).map((w: string) => <li key={w}>{w}</li>)}</ul>}
              {s.output && Object.keys(s.output).length > 0 && <details><summary>summary</summary><pre className="joblog mono">{JSON.stringify(s.output, null, 1)}</pre></details>}</td></tr>))}
        </tbody></table></div>
    </Section>
  );
}

export default function Agents() {
  const { data: c } = useApi("/agents");
  const { data: runs, error } = useApi<any[]>("/agents/runs");
  const [sel, setSel] = useState<number | null>(null);
  const rid = sel ?? runs?.[0]?.id ?? null;
  return (
    <Page title="AI Agents" sub="One fixed pipeline of specialised agents. Each runs once per analysis, with a timeout, an API-call budget and a contract on its inputs and outputs."
      actions={<ExportButton dataset="agent_runs" />}>
      <ErrorBox error={error} />
      {c && <div className="banner info"><ul className="plain" style={{ margin: 0 }}>{c.notes.map((n: string) => <li key={n}>{n}</li>)}</ul></div>}
        <Section title="Recent runs">
          {!runs ? <Loading /> : !runs.length ? <Empty>No runs yet. Use RUN FULL AI ANALYSIS (top right).</Empty> : (
            <table><thead><tr><th>Run</th><th>Started</th><th>Trigger</th><th>Status</th><th>Decision</th></tr></thead>
              <tbody>{runs.map((r) => (
                <tr key={r.id} className="clickable" onClick={() => setSel(r.id)} style={r.id === rid ? { background: "var(--surface-2)" } : undefined}>
                  <td>#{r.id}</td><td className="tiny">{when(r.started_at)}</td><td className="tiny">{r.trigger}</td>
                  <td><Badge kind={KIND[r.status]}>{r.status}</Badge></td>
                  <td className="tiny">{r.decision ? (r.decision.no_bet ? "NO BET" : `${r.decision.qualified ?? "?"} qualified`) : "—"}</td></tr>))}
              </tbody></table>)}
        </Section>
      {rid && <div style={{ marginTop: 14 }}><RunDetail id={rid} /></div>}
        <Section title="Agent contracts" style={{ marginTop: 14 }}>
          {!c ? <Loading /> : (
            <div className="table-wrap"><table><thead><tr><th>Agent</th><th>Role</th><th className="num">Timeout</th><th className="num">API budget</th><th>Sets probabilities</th></tr></thead>
              <tbody>{c.agents.map((a: any) => (
                <tr key={a.name}><td><b>{a.title}</b>{a.critical && <div><Badge kind="warn">critical</Badge></div>}</td>
                  <td className="tiny">{a.role}<div className="muted">needs: {a.requires.join(", ") || "—"}{a.optional?.length ? ` · optional: ${a.optional.join(", ")}` : ""} → gives: {a.provides.join(", ")}</div></td>
                  <td className="num tiny">{a.timeout_s}s</td><td className="num">{a.max_api_calls}</td>
                  <td>{a.sets_probabilities ? <Badge kind="info">yes (statistical)</Badge> : <span className="tiny muted">no</span>}{a.uses_llm && <div><Badge>LLM: text only</Badge></div>}{a.on_demand && <div className="tiny muted">on request, not part of the run</div>}</td></tr>))}
              </tbody></table></div>)}
        </Section>

    </Page>
  );
}
