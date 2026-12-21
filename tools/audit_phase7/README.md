# Faza 7: nezavisna statistička provera

Skripte kojima je u fazi 7 proveren svaki statistički rezultat iz izveštaja. Ulazni podaci su lokalni istorijski
CSV fajlovi (`data/raw/...`, nisu u repozitorijumu). Skripte ne pišu u bazu aplikacije i ne registruju modele.

Dve vrste provere:

* **Nezavisno** (`indep_*.py`): ne uvoze kod aplikacije. Imaju sopstveno čitanje CSV-a, de-vig (power, multiplikativni,
  Shin), log loss, Elo i bootstrap po nedeljnim blokovima. Pokreću se sa `python -I`.
* **Ponovljivost** (`repro_*.py`): kod aplikacije se pokreće ponovo na istim podacima, a rezultat se poredi sa
  brojevima iz izveštaja.

| Skripta | Šta proverava | Rezultat (21.12.2026) | Izveštaj |
|---|---|---|---|
| `indep_unrated_matches.py data/raw/football` | Koliko mečeva model ne može da oceni (tim bez meča u 3-godišnjem prozoru fita) | 54 od 9.972 | 9.972 − 9.918 = 54 ✅ |
| `indep_exact.py data/raw/football` | Bet365 i closing log loss/Brier na tačno ocenjenim redovima | n 9.918; Pinnacle 7.260 / Bet365 closing 2.658; 0,97234 / 0,96862; Brier 0,57891 / 0,57667 | isto ✅ |
| `repro_football.py backend out.json` | Ceo walk-forward backtest trenutnim kodom (332 s) | nested 0,99067; LR 0,98873; DC 0,9936; O/U 0,6774 prema 0,6688; sve težine w = 0; 0 opklada | isto ✅ |
| `indep_paired.py data/raw/football out.json` | Uparena razlika model − tržište po meču, sopstveni bootstrap | Bet365: +0,0183 [+0,0151; +0,0216]; closing: +0,0221 [+0,0186; +0,0257] | „0,0184“ (iz zaokruženih brojeva) ✅ |
| `indep_tennis.py data/raw/tennis_sackmann` | Sopstvena implementacija surface Elo-a po dokumentovanoj specifikaciji | n 28.733; log loss 0,6251; ECE (2012+) 0,0271 | 0,6251 ✅; ECE 0,016 ❌ (zastarelo) |
| `repro_tennis.py backend` | Produkcijski tenis backtest na Sackmann arhivi | n 57.564; nested 0,6170; ECE 0,0271; kalibracija nijednom izabrana | 0,617 ✅; ECE 0,016 ❌ |

Nalazi:

1. **Ranking benchmark u `tennis_lab` zavisio je od seed-a.** Logistička regresija je imala intercept, a redovi su
   nasumično okretani. Pošto su test redovi svi iz ugla pobednika, šum u interceptu pomerao je sve predikcije u istu
   stranu: log loss 0,6397 / 0,6436 / 0,6416 za seed 0 / 1 / 2. Ispravljeno (`fit_intercept=False`, verovatnoća je
   tada nezavisna od orijentacije), sa testom
   `test_tennis_ranking_benchmark_does_not_depend_on_the_random_orientation`. Novi rezultat: benchmark 0,6387; surface
   Elo (stari K) prema rangiranju Δ −0,0121, 95% CI [−0,0158; −0,0082]. Zaključak se ne menja.
2. **ECE tenisa 0,016 nije ponovljiv.** I sopstvena implementacija i ponovljeni backtest daju 0,0271. Dokumentacija
   je ispravljena.

Pokretanje (iz korena repozitorijuma):

```
python3 -I tools/audit_phase7/indep_exact.py data/raw/football
python3 tools/audit_phase7/repro_football.py backend /tmp/repro_football.json
python3 -I tools/audit_phase7/indep_paired.py data/raw/football /tmp/repro_football.json
python3 -I tools/audit_phase7/indep_tennis.py data/raw/tennis_sackmann
python3 tools/audit_phase7/repro_tennis.py backend
```
