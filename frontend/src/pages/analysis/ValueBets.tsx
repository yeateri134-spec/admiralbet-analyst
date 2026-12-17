import { useState } from "react";
import { Link } from "react-router-dom";
import { num, pct, signedPct, when } from "../../api";
import { Badge, ErrorBox, Loading, Meter, NoBet, Page, QualBadge, useApi } from "../../components/ui";

export default function ValueBets() {
  const [all, setAll] = useState(false);
  const { data, error } = useApi(`/value-bets?qualified_only=${!all}`, [all]);
  const items = (data?.items || []) as any[];
  return (
    <Page title="Value Bets" sub="Ranked by EV × confidence × data quality, after shrinking the model towards the de-vigged market."
      actions={<div className="tabs" style={{ margin: 0 }}>
        <div className={`tab ${!all ? "active" : ""}`} onClick={() => setAll(false)}>Qualified only</div>
        <div className={`tab ${all ? "active" : ""}`} onClick={() => setAll(true)}>All evaluated (with rejection reasons)</div></div>}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : items.length === 0 ? <NoBet /> : (
        <div className="card table-wrap">
          <table>
            <thead><tr><th>Event</th><th>Selection</th><th className="num">Odds</th><th className="num">Implied</th><th className="num">Model</th>
              <th className="num">Adjusted</th><th className="num">EV</th><th>Probability</th><th>Value</th><th>Data quality</th><th>Risk</th><th>Confidence</th><th /></tr></thead>
            <tbody>{items.map((p) => (
              <tr key={p.id}>
                <td><Link to={`/matches/${p.event_id}`}><b>{p.event_label}</b></Link><div className="tiny muted">{p.sport} · {p.league} · {when(p.start_time)}</div></td>
                <td>{p.selection_label}{(p.reasons?.notes || []).some((n: string) => n.startsWith("UNVALIDATED")) && <div><Badge kind="warn">unvalidated</Badge></div>}</td><td className="num">{num(p.odds)}</td>
                <td className="num">{pct(p.implied_prob)}</td><td className="num">{pct(p.model_prob)}</td>
                <td className="num">{pct(p.adjusted_prob)}</td><td className={`num ${p.ev > 0 ? "pos" : "neg"}`}>{signedPct(p.ev)}</td>
                <td><Meter value={p.adjusted_prob * 100} /></td><td><Meter value={p.value_score} /></td>
                <td><Meter value={p.data_quality} /></td><td><Meter value={p.risk_score} /></td><td><Meter value={p.confidence} /></td>
                <td>{all ? <QualBadge qualified={p.qualified} /> : <Badge kind="good">✓</Badge>}
                  {all && !p.qualified && <div className="tiny muted" style={{ maxWidth: 280 }}>{p.reasons?.reasons?.[0]}</div>}</td>
              </tr>))}
            </tbody>
          </table>
          <div className="tiny muted" style={{ marginTop: 10 }}>Probability = adjusted probability; Risk: higher = riskier. A positive raw model EV alone never qualifies a bet.</div>
        </div>
      )}
    </Page>
  );
}
