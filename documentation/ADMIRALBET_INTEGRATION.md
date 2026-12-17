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

1. **Ručni uvoz** (radi): CSV/JSON sa kvotama koje vidite na sajtu.
2. **Licencirani agregator** (planirano): npr. OddsPapi navodi AdmiralBet RS feed. Konektor će biti napisan
   tek kada se dokumentacija i uslovi licence mogu proveriti, uz test na snimljenom odgovoru.

## Istorijske AdmiralBet kvote

Nisu javno dostupne. Backtest zato koristi Bet365 pre-match kvote kao najbližu zamenu za „kvotu u trenutku
predikcije“, a Pinnacle closing kvote za CLV. Marža AdmiralBet-a je u praksi često veća od Bet365, pa su
backtest rezultati za AdmiralBet **optimistični** — to je navedeno i u izveštaju.
