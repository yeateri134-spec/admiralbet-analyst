# AdmiralBet integracija — istraživanje i trenutno stanje

## Šta je istraženo

| Opcija | Nalaz | Status u sistemu |
|---|---|---|
| Zvanični javni API | AdmiralBet (admiralbet.rs / admiralbet.me) **ne objavljuje** javni API za kvote. | — |
| Licencirani agregator kvota | Postoje komercijalni agregatori koji navode AdmiralBet RS/ME u svojim feed-ovima (npr. OddsPapi). Zahtevaju API ključ. Njihova dokumentacija nije bila dostupna iz ovog okruženja, pa konektor **nije pisan napamet**. | Planirano: provider klasa po verifikaciji šeme. |
| Javni JSON podaci koje koristi sam sajt | Sajt je SPA koji učitava ponudu iz JSON endpoint-a. Korišćenje je prihvatljivo **samo** ako robots.txt i uslovi korišćenja to dozvoljavaju. | `AdmiralBetWebProvider` — isključen po defaultu, parser **nije verifikovan**. |
| Ručni uvoz | Korisnik kopira kvote koje vidi na sajtu (CSV/JSON, podržane srpske oznake 1/X/2, 1X, GG/NG, 0-2, 3+ …). | **Radi** (Settings → Import, `POST /api/import/odds`, `python -m app.cli import-odds`). |

## Pravila koja kod sprovodi (`data_collection/http.py`)

* robots.txt se proverava za **svaku** putanju; zabranjena putanja se nikad ne poziva.
* Najmanje 3 s između zahteva prema AdmiralBet hostu, jasan User-Agent, keš.
* Na 401/403/429 ili CAPTCHA stranicu: prekid i prijava (`SourceBlocked`) — **bez zaobilaženja**.
* Nema login-a, nema lozinki u kodu ni u bazi; API ključevi samo kroz environment varijable.
* Ne postoji nijedna funkcija koja postavlja opkladu, uplaćuje ili isplaćuje novac.

## Zašto web provider ne vraća kvote (nalaz od 17.12.2026)

Provereno čitanjem javnog HTML-a i JS bundle-a, bez prijave, bez zaobilaženja zaštite, ≥3 s između zahteva:

* `robots.txt`: `User-agent: *` zabranjuje samo `/profile`, `/login`, `/forgot-password`.
* admiralbet.rs je Angular SPA. Sportska ponuda (rute `sport`, `sport-prematch`) **nije** deo samog sajta:
  komponenta traži URL za `iframe` od `.../digitain-sport/birman/api/digitain-sport/init-iframe`, a ponudu,
  kvote i tržišta prikazuje **eksterni sportsbook provajder (Digitain)** unutar tog iframe-a, sa sopstvenog domena.
* To znači da na admiralbet.rs ne postoji JSON endpoint sa kvotama koji bi se mogao čitati. Automatsko
  čitanje bi zahtevalo pozive ka API-ju treće strane, koji nije javno dokumentovan, za koji AdmiralBet ne daje
  dozvolu i koji nije namenjen spoljnim klijentima. **Zato to nije implementirano.**
* Stranica `/terms-and-conditions` se iscrtava u pregledaču (SPA), pa njen tekst nije bilo moguće pročitati
  iz statičkog HTML-a. Pre bilo kakve automatizacije uslove treba pročitati ručno.

Odluka: `AdmiralBetWebProvider.fetch_offers()` ostaje `ProviderNotReady`. `probe()` radi (robots.txt +
dostupnost) i prikazuje se u Settings. Podržani putevi za kvote:

1. **Ručni uvoz** (radi): CSV/JSON sa kvotama koje vidite na sajtu. Od faze 2 audita svaki uvoz se proverava
   (`data_collection/admiralbet/importer.py`): pregled bez upisa, zbir inverznih kvota po tržištu, nemoguće kvote,
   konflikti i duplikati, mečevi koji su počeli, prepoznavanje istog meča pod drugačijim zapisom imena. Svaka kvota
   pokazuje na zapis u `import_log` (SHA-256 sadržaja, vreme, prihvaćeno i odbijeno, sve poruke).
2. **Licencirani agregator** (planirano): npr. OddsPapi navodi AdmiralBet RS feed. Konektor će biti napisan
   tek kada se dokumentacija i uslovi licence mogu proveriti, uz test na snimljenom odgovoru.

## Istorijske AdmiralBet kvote

Nisu javno dostupne. Backtest zato koristi Bet365 pre-match kvote kao najbližu zamenu za „kvotu u trenutku
predikcije“, a Pinnacle closing kvote za CLV. Marža AdmiralBet-a je u praksi često veća od Bet365, pa su
backtest rezultati za AdmiralBet **optimistični** — to je navedeno i u izveštaju.

## Ponovna provera (decembar 2026)

| Opcija | Nalaz |
|---|---|
| OddsPapi | Navodi `admiralbet.rs` kao bookmaker u feed-u ([stranica](https://oddspapi.io/sportsbooks/admiralbet.rs)). Ovo je jedina pronađena opcija koja izgleda kao **pre-match kvote AdmiralBet Srbija preko API-ja**. Licenca, cena, pokrivenost i kašnjenje **nisu provereni** (potreban nalog). |
| The Odds API | AdmiralBet nije na spisku bookmaker-a ([the-odds-api.com](https://the-odds-api.com/)). |
| Oddin.gg | Partnerstvo sa AdmiralBet BiH, ali samo za esport ([vest](https://oddin.gg/en/news/admiralbet-bosnia-oddin-gg-partnership)) — nije relevantno za Srbiju i fudbal/tenis. |
| Sajt admiralbet.rs | Sportska ponuda je u iframe-u eksternog provajdera (Digitain). Čitanje tog iframe-a bi značilo zaobilaženje platforme, pa se **ne radi**. |

**Zaključak:** pouzdana i dozvoljena automatska integracija trenutno ne postoji bez ugovora sa agregatorom.
Preporučeni put je:
1. Ručni uvoz (radi danas).
2. OddsPapi probni nalog → provera uslova (da li dozvoljavaju ličnu analitičku upotrebu) → konektor kao nova
   `OddsProvider` klasa, uz test na snimljenom odgovoru.
3. Svaki uvezeni snimak se čuva (`odds_snapshots`). Paper trading ledger posle nekoliko meseci daje **prvi pravi
   backtest na AdmiralBet kvotama** i CLV prema AdmiralBet closing kvoti.

Sistem ostaje read-only: nema prijave, uplata ni postavljanja opklada, ni u jednoj od ovih opcija.
