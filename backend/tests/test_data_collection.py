from datetime import datetime, timedelta, timezone

import pytest

from app.data_collection.admiralbet.markets import canonical_market, canonical_selection
from app.data_collection.admiralbet.providers import (AdmiralBetWebProvider, ManualImportProvider,
                                                      ProviderNotReady)
from app.data_collection.http import PoliteHttp, SourceBlocked
from app.data_collection.sports_data.football_data_uk import parse_csv, season_code, seasons_for
from app.data_collection.sports_data.names import NameMatcher, league_code, normalize
from app.data_collection.store import latest_odds, store_offers, upcoming_events
from app.db import Database

# Format-faithful sample (header layout of football-data.co.uk; values made up for the test).
SAMPLE_FD = b"""Div,Date,Time,HomeTeam,AwayTeam,FTHG,FTAG,FTR,HS,AS,HST,AST,B365H,B365D,B365A,PSH,PSD,PSA,PSCH,PSCD,PSCA,B365>2.5,B365<2.5,PC>2.5,PC<2.5
E0,16/08/2024,20:00,Man United,Fulham,1,0,H,14,10,5,2,1.60,4.20,5.25,1.62,4.33,5.40,1.65,4.20,5.30,1.80,2.00,1.83,2.05
E0,17/08/2024,12:30,Ipswich,Liverpool,0,2,A,7,18,2,5,6.50,4.50,1.50,6.70,4.60,1.52,7.00,4.75,1.49,1.75,2.05,1.70,2.20
"""


def test_parse_football_data_csv():
    df = parse_csv(SAMPLE_FD, "E0", "2425")
    assert len(df) == 2
    r = df.iloc[0]
    assert r["home"] == "Man United" and r["hg"] == 1 and r["hst"] == 5
    assert r["bk_1"] == 1.60 and r["pinc_1"] == 1.65 and r["pinc_o25"] == 1.83
    assert r["date"].day == 16 and r["date"].month == 8


def test_season_codes():
    assert season_code(2024) == "2425"
    from datetime import date
    assert seasons_for(1, date(2026, 12, 1)) == ["2526", "2627"]


@pytest.mark.parametrize("name,expected", [
    ("Manchester United", "Man United"), ("Man Utd", "Man United"), ("Brentford FC", "Brentford"),
    ("Atlético Madrid", "Ath Madrid"), ("Borussia Mönchengladbach", "M'gladbach"), ("Liverpool", "Liverpool"),
])
def test_team_matching(name, expected):
    m = NameMatcher(["Man United", "Man City", "Brentford", "Ath Madrid", "M'gladbach", "Liverpool", "Fulham"])
    got, score, how = m.match(name)
    assert got == expected, (name, got, score, how)


def test_ambiguous_names_rejected():
    m = NameMatcher(["Man United", "Man City"])
    assert m.match("Manchester")[0] is None


def test_player_name_format():
    m = NameMatcher(["Djokovic N.", "Alcaraz C."])
    assert m.match("Novak Djokovic")[0] == "Djokovic N."


def test_league_codes():
    assert league_code("Engleska 1") == "E0"
    assert league_code("Premier League") == "E0"
    assert league_code("Serie A") == "I1"
    assert league_code("Some Cup") is None
    assert normalize("FC Köln") == "koln"


@pytest.mark.parametrize("market,sel,line,expected", [
    (None, "1", None, ("1X2", "1", None)), (None, "X2", None, ("DC", "X2", None)),
    (None, "GG", None, ("BTTS", "Y", None)), (None, "NG", None, ("BTTS", "N", None)),
    (None, "0-2", None, ("OU", "U", 2.5)), (None, "3+", None, ("OU", "O", 2.5)),
    ("OU", "Over", 2.5, ("OU", "O", 2.5)), ("ML", "2", None, ("ML", "2", None)),
])
def test_serbian_market_mapping(market, sel, line, expected):
    assert canonical_selection(market, sel, line) == expected


def test_canonical_market_names():
    assert canonical_market("Konačan ishod") == "1X2"
    assert canonical_market("Dupla šansa") == "DC"
    assert canonical_market("Oba tima daju gol") == "BTTS"


def test_manual_import_and_store(tmp_path):
    start = (datetime.now(timezone.utc) + timedelta(days=1)).strftime("%Y-%m-%d %H:%M")
    csv_text = f"""sport,league,start_time,home,away,market,selection,line,odds
football,Premier League,{start},Arsenal,Chelsea,,1,,2.10
football,Premier League,{start},Arsenal,Chelsea,,X,,3.40
football,Premier League,{start},Arsenal,Chelsea,,2,,3,60
football,Premier League,{start},Arsenal,Chelsea,,3+,,1.85
football,Premier League,{start},Arsenal,Chelsea,,0-2,,1.95
football,Premier League,{start},Arsenal,Chelsea,,ZZZ,,1.95
football,Premier League,{start},Arsenal,Chelsea,,1,,0.9
"""
    p = ManualImportProvider()
    rep = p.import_text(csv_text)
    assert rep.events == 1 and rep.odds == 4 and len(rep.errors) == 3   # "3,60" breaks csv columns
    db = Database(tmp_path / "x.sqlite3")
    r = store_offers(db, p.fetch_offers())
    assert r["new_odds_snapshots"] == 4
    assert store_offers(db, p.fetch_offers())["new_odds_snapshots"] == 0     # unchanged prices not duplicated
    ev = upcoming_events(db)
    assert len(ev) == 1 and ev[0]["label"] == "Arsenal - Chelsea"
    odds = {(o.market, o.selection, o.line): o.odds for o in latest_odds(db, ev[0]["id"])}
    assert odds[("OU", "O", 2.5)] == 1.85


def test_web_provider_never_invents_odds():
    prov = AdmiralBetWebProvider({"sources.admiralbet_web_enabled": False})
    with pytest.raises(ProviderNotReady):
        prov.fetch_offers()
    prov2 = AdmiralBetWebProvider({"sources.admiralbet_web_enabled": True})
    with pytest.raises(ProviderNotReady):
        prov2.fetch_offers()


class FakeResp:
    headers: dict = {}
    def __init__(self, code, text=""):
        self.status_code, self.text, self.content = code, text, text.encode()


def test_http_respects_robots_and_blocks(tmp_path, monkeypatch):
    http = PoliteHttp(min_interval_s=0, cache_dir=tmp_path)
    calls = []

    def fake_get(url, **kw):
        calls.append(url)
        if url.endswith("/robots.txt"):
            return FakeResp(200, "User-agent: *\nDisallow: /private\n")
        if "captcha" in url:
            return FakeResp(200, "<html>Please solve the CAPTCHA</html>")
        if "forbidden" in url:
            return FakeResp(403)
        return FakeResp(200, "ok")

    monkeypatch.setattr(http.session, "get", fake_get)
    assert http.get("https://example.test/public") == b"ok"
    with pytest.raises(SourceBlocked):
        http.get("https://example.test/private/data")
    assert "https://example.test/private/data" not in calls          # never requested
    with pytest.raises(SourceBlocked):
        http.get("https://example.test/forbidden")
    with pytest.raises(SourceBlocked):
        http.get("https://example.test/captcha")
