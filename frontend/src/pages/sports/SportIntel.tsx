import { useParams, useNavigate, Link } from "react-router-dom";
import { num, signedPct, when } from "../../api";
import { Badge, Empty, ErrorBox, Loading, Page, Section, Tile, useApi } from "../../components/ui";

const TITLE: Record<string, string> = { football: "Football Intelligence", basketball: "Basketball Intelligence", tennis: "Tennis Intelligence" };
const ABOUT: Record<string, string> = {
  football: "Dixon-Coles goal model with Elo, validated walk-forward on football-data.co.uk history (1X2, double chance, goals O/U, BTTS).",
  tennis: "Surface-aware Elo validated walk-forward on tennis-data.co.uk history (match winner).",
  basketball: "Elo margin model. Experimental: not backtested on real data here, so it never qualifies a bet.",
};

export default function SportIntel() {
  const { sport = "football" } = useParams();
  const { data, error } = useApi(`/sports/${sport}`, [sport]);
  const nav = useNavigate();
  return (
    <Page title={TITLE[sport] || sport} sub={ABOUT[sport]}>
      <ErrorBox error={error} />
      {!data ? <Loading /> : (<>
        {data.experimental && <div className="banner warn">⚠ Experimental model: predictions are shown for research only and are never qualified or put on tickets.</div>}
        <div className="grid g4">
          <Tile label="Active model" small value={data.model ? <span className="mono">{data.model.version}</span> : "None validated"}
            hint={data.model ? `since ${when(data.model.created_at)}` : "Train it in Model Intelligence"} />
          <Tile label="Historical dataset" small value={data.dataset?.rows ? `${data.dataset.rows.toLocaleString()} matches` : "Not downloaded"}
            hint={data.dataset?.rows ? `${data.dataset.from} → ${data.dataset.to}` : undefined} />
          <Tile label="Upcoming events" value={data.events.length} hint="next 7 days, imported from AdmiralBet" />
          <Tile label="Tracked predictions" value={data.tracked.predictions} hint={`${data.tracked.qualified} qualified · ${data.tracked.settled} settled`} />
        </div>
        <Section title="Upcoming events" style={{ marginTop: 14 }}>
          {!data.events.length ? <Empty>No upcoming {sport} events stored. Import AdmiralBet odds in <Link to="/odds">Odds Intelligence</Link>.</Empty> : (
            <div className="table-wrap"><table>
              <thead><tr><th>Start</th><th>Competition</th><th>Event</th><th>History match</th><th className="num">Prices</th><th>Status</th><th>Best selection</th></tr></thead>
              <tbody>{data.events.map((e: any) => (
                <tr key={e.id} className="clickable" onClick={() => nav(`/research/${e.id}`)}>
                  <td className="tiny">{when(e.start_time)}</td><td className="muted">{e.league || "—"}</td><td><b>{e.label}</b></td>
                  <td className="tiny">{e.mapping ? `${e.mapping.home} – ${e.mapping.away}` : <span className="muted">not matched</span>}</td>
                  <td className="num">{e.n_odds}</td>
                  <td>{!e.n_predictions ? <Badge>not analysed</Badge> : e.n_qualified ? <Badge kind="good">{e.n_qualified} qualified</Badge> : <Badge>no value</Badge>}</td>
                  <td className="tiny">{e.best ? <>{e.best.selection_label} @ {num(e.best.odds)} <span className={e.best.ev > 0 ? "pos" : "neg"}>EV {signedPct(e.best.ev)}</span></> : "—"}</td>
                </tr>))}</tbody></table></div>)}
        </Section>
        <Section title="Validated evidence per market">
          {!data.evidence.length ? <Empty>No backtest evidence for the active model. Without it, no {sport} selection can qualify.</Empty> : (
            <table><thead><tr><th>Market</th><th className="num">n</th><th className="num">Model weight vs market</th><th>Used by the value filter?</th></tr></thead>
              <tbody>{data.evidence.map((e: any) => (
                <tr key={e.market}><td>{e.market}</td><td className="num">{e.n ?? "—"}</td><td className="num">{num(e.optimal_blend_weight, 3)}</td>
                  <td>{e.significant === undefined ? <span className="tiny muted">legacy report</span> : e.significant ? <Badge kind="good">yes</Badge> : <Badge kind="warn">no: 95% CI includes 0</Badge>}</td></tr>))}</tbody></table>)}
          <div className="tiny muted" style={{ marginTop: 8 }}>A weight near 0 means the model adds nothing beyond AdmiralBet's own prices there, so nothing qualifies in that market. Details in the Quantitative Research Lab.</div>
        </Section>
      </>)}
    </Page>
  );
}
