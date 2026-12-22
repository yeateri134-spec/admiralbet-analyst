"""The way of one football match through the app in ten steps, read only from stored rows.

Each step says its state, when it happened, where the data came from and which stored rows prove it:
  DONE      the step ran and its data is stored
  PARTLY    some of the data is there
  MISSING   the data the step needs is not there
  NOTHING   the step ran and found nothing to do (no qualified selection, no ticket): a valid result
  WAITING   its time has not come
Nothing is computed or guessed here. A step without a stored row can never be DONE."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from ..data_collection import archive

STEPS = (("match", "Match found"), ("reference_odds", "Prices of other bookmakers"), ("admiralbet_odds", "AdmiralBet prices"),
         ("information", "Injuries, line-ups and tips"), ("prediction", "Forecast"), ("market", "Comparison with the market"),
         ("ticket", "Ticket"), ("paper", "Paper bet"), ("settlement", "Result and settlement"), ("report", "Performance record"))


def _ids(table: str, rows: list) -> str | None:
    if not rows:
        return None
    ids = sorted(r["id"] for r in rows)
    return f"{table} #{ids[0]}" + (f" to #{ids[-1]}" if len(ids) > 1 else "")


def match_trail(db, event_id: int, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    ev = db.one("SELECT * FROM events WHERE id=? AND sport='football'", (event_id,))
    if not ev:
        raise KeyError(event_id)
    start = archive.dt(ev["start_time"])
    over, begun = ev["status"] == "finished", now >= start
    s: dict[str, dict] = {}

    def put(key, state, text, at=None, source=None, proof=None):
        s[key] = {"state": state, "text": text, "at": at, "source": source, "proof": proof}

    links = db.query("SELECT * FROM event_links WHERE event_id=? ORDER BY id", (event_id,))
    put("match", "DONE", f"{ev['home']} - {ev['away']}, {ev['league'] or 'league unknown'}.", ev["created_at"],
        ", ".join(dict.fromkeys([l["provider"] for l in links] or [ev["source"]])), f"events #{event_id}")

    mk = db.query("SELECT id, bookmaker, provider, last_seen_at FROM market_odds WHERE event_id=?", (event_id,))
    if mk:
        full = archive.complete_market(db, event_id, archive.consensus(db, event_id, now=now))
        names = {"books": "3 or more bookmakers", "average": "published average only", None: "incomplete"}
        put("reference_odds", "DONE" if full["1X2"] == full["OU 2.5"] == "books" else "PARTLY",
            f"1X2: {names[full['1X2']]}. Over/under 2.5: {names[full['OU 2.5']]}.", max(r["last_seen_at"] for r in mk),
            ", ".join(sorted({r["provider"] for r in mk})), _ids("market_odds", mk))
    else:
        put("reference_odds", "MISSING", "No price of another bookmaker is stored.")

    ab = db.query("SELECT id, market, COALESCE(provider, source) src, COALESCE(last_seen_at, captured_at) seen FROM odds_snapshots "
                  "WHERE event_id=?", (event_id,))
    if ab:
        put("admiralbet_odds", "DONE", f"{len(ab)} stored prices in {len({r['market'] for r in ab})} market(s).", max(r["seen"] for r in ab),
            ", ".join(sorted({r["src"] for r in ab})), _ids("odds_snapshots", ab))
    else:
        put("admiralbet_odds", "MISSING", "No AdmiralBet price is stored, so the value cannot be judged.")

    pl = db.query("SELECT id, reliability, source, collected_at FROM player_reports WHERE event_id=?", (event_id,))
    tips = db.query("SELECT id, collected_at FROM intel_tips WHERE event_id=?", (event_id,))
    if pl or tips:
        n = {k: sum(r["reliability"].upper() == k for r in pl) for k in ("CONFIRMED", "PROBABLE", "RUMOUR")}
        put("information", "DONE", f"Players: {n['CONFIRMED']} confirmed, {n['PROBABLE']} probable, {n['RUMOUR']} rumour. Tips: {len(tips)}.",
            max(r["collected_at"] for r in [*pl, *tips]), ", ".join(sorted({r["source"] for r in pl})) or "public tips",
            "; ".join(x for x in (_ids("player_reports", pl), _ids("intel_tips", tips)) if x))
    else:
        put("information", "MISSING", "Nobody reported anything. That does not mean that everybody is fit.")

    an = db.query("SELECT id, at, run_id, payload_json FROM event_analyses WHERE event_id=? ORDER BY id DESC LIMIT 1", (event_id,))
    pr = db.query("SELECT id, qualified, model_version, created_at, updated_at, result FROM predictions WHERE event_id=?", (event_id,))
    ref = json.loads(an[0]["payload_json"] or "{}") if an else {}
    modelled = any(r.get("model_prob") is not None for r in ref.get("rows") or [])
    if pr or modelled:
        put("prediction", "DONE", "Probabilities of the model are stored.", pr[0]["updated_at"] or pr[0]["created_at"] if pr else an[0]["at"],
            pr[0]["model_version"] if pr else ref.get("model_version") or "model of the analysis",
            _ids("predictions", pr) or _ids("event_analyses", an))
    elif an:
        put("prediction", "MISSING", "The match was analysed without a model: the teams or their results are not known.", an[0]["at"], None,
            _ids("event_analyses", an))
    else:
        put("prediction", "MISSING" if begun else "WAITING", "No analysis ran before the start." if begun else "The next analysis covers it.")

    good = [p for p in pr if p["qualified"]]
    if pr:
        put("market", "DONE" if good else "NOTHING", f"{len(pr)} selections checked, {len(good)} qualified."
            + ("" if good else " No qualified selection is a valid result."), s["prediction"]["at"], "value engine", _ids("predictions", pr))
    elif an:
        put("market", "MISSING", "Not possible without an AdmiralBet price.", an[0]["at"])
    else:
        put("market", s["prediction"]["state"], s["prediction"]["text"])

    tk = [t for t in db.query("SELECT id, created_at, category, status, result, settled_at, legs_json FROM tickets")
          if any(leg.get("event_id") == event_id for leg in json.loads(t["legs_json"]))]
    real = [t for t in tk if t["status"] != "research"]
    if real:
        put("ticket", "DONE", f"In {len(real)} ticket(s): {', '.join(sorted({t['category'] for t in real}))}.", real[-1]["created_at"],
            "ticket builder", _ids("tickets", real))
    elif pr:
        put("ticket", "NOTHING", "NO QUALIFIED TICKET." + (f" {len(tk)} research ticket(s), not for real money." if tk else ""),
            tk[-1]["created_at"] if tk else s["market"]["at"], "ticket builder", _ids("tickets", tk))
    else:
        put("ticket", s["market"]["state"], "No checked selection to combine.")

    pb = db.query("SELECT id, created_at, strategy, status, settled_at FROM paper_bets WHERE event_id=? ORDER BY id", (event_id,))
    if pb:
        put("paper", "DONE", f"{len(pb)} paper bet(s): {', '.join(sorted({b['strategy'] for b in pb}))}. Not money.", pb[-1]["created_at"],
            "paper ledger", _ids("paper_bets", pb))
    elif ab and an:
        put("paper", "NOTHING", "No paper rule was met.", an[0]["at"], "paper rules")
    else:
        put("paper", "MISSING" if begun else "WAITING", "A paper bet needs an AdmiralBet price and an analysis.")

    waiting = [b for b in pb if b["status"] == "open"] + [p for p in pr if p["result"] is None]
    if over:
        put("settlement", "PARTLY" if waiting else "DONE", f"Result {ev['home_score']:g}:{ev['away_score']:g}."
            + (f" {len(waiting)} record(s) still open." if waiting else " Every stored record of the match is settled."),
            max([p["settled_at"] for p in pb if p["settled_at"]], default=None), "official result file", f"events #{event_id}")
    else:
        late = now > start + timedelta(hours=3)
        put("settlement", "MISSING" if late else "WAITING", "The result file does not contain this match yet." if late else "After the match.")

    counted = [b for b in pb if b["status"] in ("won", "lost", "void")]
    if over and (counted or any(p["result"] for p in pr)):
        rep = db.one("SELECT id, day, created_at FROM daily_reports WHERE day >= ? ORDER BY day LIMIT 1", (ev["start_time"][:10],))
        put("report", "DONE", f"{len(counted)} settled paper bet(s) and {sum(p['result'] is not None for p in pr)} settled selection(s) count in the "
            "Performance Center." + (f" Daily report {rep['day']}." if rep else ""), rep["created_at"] if rep else s["settlement"]["at"],
            "stored results", f"daily_reports #{rep['id']}" if rep else s["paper"]["proof"] or s["market"]["proof"])
    else:
        put("report", "NOTHING" if over else "WAITING", "No forecast or paper bet of this match exists." if over else "After the settlement.")
    return {"event_id": event_id, "steps": [{"n": i, "key": k, "title": t, **s[k]} for i, (k, t) in enumerate(STEPS, 1)]}
