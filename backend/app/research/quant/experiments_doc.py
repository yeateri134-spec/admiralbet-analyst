"""Merges the parts of the experiments A-E into one published file and writes the result tables of QUANT_RESEARCH_A_E.md.

python -m app.research.quant.experiments_doc --parts <folder with A.json ... E.json>
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

PUBLISHED = Path(__file__).resolve().parents[1] / "published" / "experiments_ae.json"
MARK = "## 3. Rezultati"
TITLES = {"A": "Snaga tima", "B": "xG i šutevi", "C": "Sastavi i izostanci", "D": "Raspored", "E": "Tržište"}
NAMES = {
    "A1 attack strength": "A1 snaga napada", "A2 defence strength": "A2 snaga odbrane", "A3 team home advantage": "A3 prednost domaćeg terena tima",
    "A4 opponent-adjusted form": "A4 učinak prema protivniku", "A5 strength of schedule": "A5 jačina rasporeda",
    "A6 league transition": "A6 prelazak u drugu ligu", "A7 new manager": "A7 nov trener", "B1 xG and xGA from shots": "B1 xG i xGA iz šuteva",
    "B4 shot quality": "B4 kvalitet šuta", "B6 corners": "B6 korneri", "B7 goalkeeper": "B7 golman", "B8 goals minus xG": "B8 golovi minus xG",
    "C1 line-up value": "C1 vrednost sastava", "C2 missing regulars": "C2 izostanci", "C3 suspended": "C3 suspenzije",
    "C4 first goalkeeper out": "C4 nema prvog golmana", "C5 attackers out": "C5 nema ključnih napadača", "C6 rotation": "C6 rotacija",
    "C7 player importance": "C7 važnost igrača", "D1 rest days": "D1 dani odmora", "D2 matches in 7 days": "D2 mečevi u 7 dana",
    "D3 matches in 14 days": "D3 mečevi u 14 dana", "D4 matches in 30 days": "D4 mečevi u 30 dana", "D5 European match before": "D5 evropski meč",
    "D7 tight schedule": "D7 gust raspored", "D8 rotation risk": "D8 rizik rotacije", "E3 consensus against Bet365": "E3 Bet365 prema proseku",
    "E3 Pinnacle against consensus": "E3 Pinnacle prema proseku", "E4 bookmaker disagreement": "E4 neslaganje kladionica",
    "E5 price movement": "E5 kretanje cene", "E6 sudden price change": "E6 nagla promena cene", "E7 best price against average": "E7 najbolja prema prosečnoj ceni",
}
VERDICT = {"candidate": "**kandidat**", "not proven": "nije dokazano", "one phase only": "samo jedna faza, ne može da prođe"}


def merge(folder: Path) -> dict:
    parts = {p: json.loads((folder / f"{p}.json").read_text(encoding="utf-8")) for p in TITLES}
    metas = {json.dumps({k: v for k, v in x["meta"].items() if k != "seconds"}, sort_keys=True) for x in parts.values()}
    if len(metas) != 1:
        raise SystemExit("the parts were not run on the same data")
    return {"protocol": "QUANT_RESEARCH_A_E.md", "meta": json.loads(metas.pop()), "parts": {p: {k: v for k, v in x.items() if k != "meta"} for p, x in parts.items()}}


def cell(r: dict) -> str:
    if not r.get("n"):
        return "nema podataka"
    n = lambda v: f"{v:+.5f}".replace(".", ",").replace("-", "−")
    p = "p < 0,001" if r["p"] < 0.001 else f"p {r['p']:.3f}".replace(".", ",")
    return f"{n(r['delta'])} ({p}" + (", prošlo)" if r.get("passes") else ")")


def tables(res: dict) -> str:
    out = []
    for p, x in res["parts"].items():
        out += [f"### {p}. {TITLES[p]}", "", "| Osobina | Tržište | Otkrivanje | Potvrda | Ishod |", "|---|---|---|---|---|"]
        for r in x["rows"]:
            c = r.get("control")
            name = {"negative": "kontrola: izmešane vrednosti", "positive": "kontrola: kretanje prema ranijoj ceni"}.get(c) or NAMES[r["feature"]]
            passed = max(q["p"] for q in r["phases"].values() if "p" in q) < 0.05
            end = VERDICT[r["verdict"]] if not c else \
                ("prošla" if passed else "nije prošla") + (", kako treba" if passed == (c == "positive") else ": GREŠKA U TESTU")
            out.append(f"| {name} | {'1X2' if r['market'] == '1x2' else '2,5 gola'} | {cell(r['phases']['discovery'])} | {cell(r['phases']['confirmation'])} | {end} |")
        lim = [r["phases"][k]["detectable"] for r in x["rows"] for k in r["phases"] if r["phases"][k].get("detectable")]
        out += ["", f"Test može da otkrije razliku od {min(lim):.4f} do {max(lim):.4f}, zavisno od broja mečeva.".replace("0.", "0,"), ""]
    return "\n".join(out)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--parts", required=True, type=Path)
    a = ap.parse_args(argv)
    res = merge(a.parts)
    PUBLISHED.write_text(json.dumps(res, indent=1), encoding="utf-8")
    print(tables(res))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
