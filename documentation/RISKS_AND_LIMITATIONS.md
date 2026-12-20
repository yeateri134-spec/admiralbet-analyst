# Tehnički rizici i ograničenja

1. **Nema zvaničnog AdmiralBet API-ja.** Automatsko preuzimanje zavisi od dozvole sajta; do tada ručni uvoz.
   Rizik: promena formata sajta ili zabrana. Mitigacija: provider interfejs, ručni uvoz, opcija agregatora.
2. **Efikasnost tržišta.** Glavne lige su veoma efikasne; realno je očekivati da model često nema prednost
   nad closing linijom. Sistem je dizajniran da to prizna (težina modela ≈ 0 → nema preporuka).
3. **Nedostajuće informacije** (povrede, sastavi, motivacija, xG). Delimično ublaženo pravilom „velika razlika
   model↔tržište = odbaci“ i nižim data quality. Korisnik treba ručno da proveri vesti pre igranja.
4. **Mapiranje imena.** Pogrešno mapiranje = pogrešna statistika. Prihvata se samo jednoznačno poklapanje.
5. **Marža AdmiralBet-a** je obično veća od Bet365/Pinnacle; backtest sa Bet365 kvotama je zato optimističan.
6. **Mali uzorci.** Live statistika se ne prikazuje ispod 30 rešenih predikcija, a tvrdnje o profitabilnosti ne
   ispod 500 opklada i bez 95% CI iznad nule.
7. **Model drift.** Retrening samo kroz kontrolisani walk-forward + registry gate; nikad automatski posle par tiketa.
8. **Odgovorno klađenje.** Nijedna prognoza nije sigurna. Sistem nema Martingale, ne juri gubitke, ne uplaćuje i
   ne postavlja opklade; postoji kill switch, budžet i dnevni limit.
9. **Stvarni backtest (17.12.2026): model ne pobeđuje tržište** u fudbalu (1X2 0.9887 vs Bet365 0.9723).
   Zato sistem trenutno ne preporučuje fudbalske opklade. Isključivanje `filter.require_backtest` bi omogućilo
   preporuke bez dokaza. To je moguće, ali se ne preporučuje i UI to jasno označava.
10. **Promene izvora.** football-data.co.uk više ne objavljuje Pinnacle kvote (od sredine 2025/26). CLV koristi
    Bet365 closing kao zamenu, što je slabija referenca. tennis-data.co.uk može da blokira automatski pristup.
11. **Tenis nema tržišni dokaz.** Treniran je na stvarnim rezultatima (Sackmann, CC BY-NC-SA, samo nekomercijalno),
    ali bez kvota. Arhiva se završava u junu 2026, pa za tekuće mečeve treba svež izvor.
12. **Nijedna liga nema dokazanu prednost** (29 testiranih liga, Holm korekcija). Pozitivni tačkasti yield-ovi
    u pojedinim ligama su u granicama slučajnosti. Ne smeju se tumačiti kao prednost.
13. **Paper trading meri sistem tek posle dovoljno uzorka.** Ispod 30 rešenih opklada prikazuje „Insufficient Data“,
    ispod 500 „INSUFFICIENT SAMPLE“. Hash-chain štiti od naknadne izmene zapisa, ali ne od brisanja cele baze:
    za produkciju je potreban spoljni backup/potpis glave lanca.
