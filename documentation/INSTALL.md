# Instalacija — AdmiralBet Analyst (Windows desktop)

> Read-only alat za istraživanje. Ne postavlja opklade, ne uplaćuje i ne isplaćuje novac i ne traži lozinku za
> AdmiralBet. Nije povezan sa AdmiralBet-om. 18+.

## 1. Zahtevi

* Windows 10 ili 11, 64-bit.
* ~700 MB slobodnog prostora (aplikacija + statistički paketi). Podaci rastu sa istorijom (obično nekoliko stotina MB).
* Internet je potreban samo za preuzimanje istorijskih podataka, opcione API ključeve i proveru ažuriranja.
  Sama analiza radi lokalno.
* Administratorska prava **nisu** potrebna: instalacija je po korisniku.

## 2. Preuzimanje instalera

Instaler pravi GitHub Actions na Windows mašini, posle testova. Nijedan instaler nije pravljen ručno.

1. Otvorite repozitorijum → **Actions** → workflow **Desktop installer (Windows)** → poslednji zeleni run na grani
   `claude/quant-engine-1797921914` (verzija 0.4.0; prethodna 0.3.0 je na `claude/quant-audit-1797775683`).
2. Na dnu strane, u delu **Artifacts**, preuzmite **AdmiralBet-Analyst-Windows-installer** (potrebna je prijava na
   GitHub). U zip-u su `AdmiralBet Analyst_0.4.0_x64-setup.exe` i `.sha256` fajl.
3. (Preporučeno) Proverite kontrolnu sumu u PowerShell-u:
   ```powershell
   (Get-FileHash ".\AdmiralBet Analyst_0.4.0_x64-setup.exe" -Algorithm SHA256).Hash.ToLower()
   ```
   Rezultat mora biti isti kao prvi deo reda u `.sha256` fajlu.

Kada se na repozitorijumu napravi tag `v*`, isti workflow pravi i **draft release** sa instalerom. Njega objavljujete
ručno.

## 3. Instalacija

1. Pokrenite `AdmiralBet Analyst_0.4.0_x64-setup.exe`.
2. **Windows SmartScreen** će verovatno prikazati „Windows protected your PC“. Razlog: instaler **nije digitalno
   potpisan** (sertifikat za potpisivanje koda nije nabavljen). Ako ste proverili SHA-256 sumu, kliknite
   **More info → Run anyway**.
3. Instalacija ide u `%LOCALAPPDATA%\AdmiralBet Analyst\`. Ako WebView2 runtime nedostaje, instaler ga sam doda
   (Windows 10/11 ga obično već imaju).
4. Aplikacija se pokreće iz Start menija: **AdmiralBet Analyst**.

## 4. Šta se dešava pri pokretanju

* Prikazuje se ekran za učitavanje dok se lokalni analitički servis (backend) ne pokrene. Prvo pokretanje je
  najsporije (raspakivanje statističkih biblioteka). CI test dozvoljava do 3 minuta, a sledeća pokretanja su brža.
* Backend sluša **samo na 127.0.0.1**, na slučajnom slobodnom portu. Prihvata zahteve samo sa
  slučajnim tokenom, koji se pravi pri svakom pokretanju i nigde se ne čuva.
* Kada zatvorite prozor, backend se gasi. Ako se aplikacija sruši, backend se takođe gasi jer gubi vezu sa
  aplikacijom.
* Moguća je samo jedna instanca. Drugo pokretanje samo vraća postojeći prozor u fokus.
* Rad u pozadini je isključen dok ga ne uključite na strani **Automation**. Tada aplikacija pravi zadatak
  „AdmiralBet Analyst Background (vaše korisničko ime)“ u Windows Task Scheduler-u. Ne traži administratorska prava ni
  lozinku. Briše se kad ga isključite i pri deinstalaciji.
* Ako backend ne uspe da se pokrene, ekran prikazuje grešku, putanju do logova i dugme **Retry**.

## 5. Gde su podaci

`%APPDATA%\com.admiralbetanalyst.desktop\`

| Putanja | Sadržaj |
|---|---|
| `analyst.sqlite3` | baza: događaji, kvote, predikcije, tiketi, paper ledger, podešavanja |
| `logs\desktop.log`, `logs\backend.jsonl`, `logs\backend-*.log` | logovi (bez ključeva i lozinki) |
| `backups\` | automatski dnevni backup baze + ručni backup-i (Settings → System) |
| `exports\` | CSV i PDF izvozi |
| `raw\`, `cache\`, `models\` | preuzeti istorijski podaci i trenirani modeli |

API ključevi (The Odds API, API-Football, Anthropic) **nisu** u ovom folderu. Čuvaju se u Windows Credential
Manager-u, pod imenom `AdmiralBetAnalyst`.

## 6. Prvi koraci posle instalacije

Vidi [USER_GUIDE.md](USER_GUIDE.md). Ukratko:
1. **Settings → Risk management**: postavite budžet, % po tiketu i dnevni limit.
2. **Model Intelligence**: *Download* podataka, zatim *Train football* i *Train tennis*. To traje nekoliko minuta i
   radi walk-forward backtest. Dok se ne završi, preporuke su zaključane.
3. **Odds Intelligence → Import AdmiralBet odds**: uvezite kvote (CSV/JSON).
4. Kliknite **RUN FULL AI ANALYSIS** u gornjoj traci.

## 7. Ažuriranja

* **Settings → System → Check for updates** proverava najnovije izdanje na GitHub-u (repozitorijum podešen u
  `update.repo`). Proverava samo kada kliknete, nikad automatski.
* Nudi se samo link na stranu izdanja tog repozitorijuma (`https://github.com/<repo>/releases/...`), sa imenima i
  veličinama fajlova izdanja. Drugi linkovi se ne prikazuju.
* Ažuriranje se instalira **ručno**:
  1. preuzmite novi instaler i njegov `.sha256` fajl;
  2. proverite sumu kao u tački 2 (`Get-FileHash ... -Algorithm SHA256`); ako se ne slaže, ne instalirajte;
  3. zatvorite aplikaciju i pokrenite novi instaler preko postojeće instalacije.

  Podaci u `%APPDATA%` ostaju. Pri prvom pokretanju nove verzije, ako se šema baze menja, aplikacija prvo napravi
  backup `analyst-…-pre-migrate-v<N>.sqlite3`, pa tek onda primeni migracije.
* Automatsko (tiho) ažuriranje **nije** uključeno: traži potpisane pakete i ključ za potpisivanje ažuriranja, koji
  još ne postoje.

## 8. Backup i vraćanje

* Automatski backup baze pravi se jednom dnevno, pri pokretanju, i pre svake migracije šeme (`pre-migrate`).
* Uz svaki backup je manifest (`<ime>.json`) sa SHA-256, verzijom šeme, proverom integriteta i glavom paper lanca.
* **Settings → System → Backups**: *Create backup*, *Verify* / *Verify all* i *Restore* (uz potvrdu). Izmenjen,
  oštećen ili noviji backup se ne vraća; pre vraćanja se pravi sigurnosna kopija trenutne baze. Detalji:
  [USER_GUIDE.md](USER_GUIDE.md).
* Za ručni prenos na drugi računar kopirajte ceo folder iz tačke 5 dok je aplikacija zatvorena.

## 9. Deinstalacija

Windows **Settings → Apps → Installed apps → AdmiralBet Analyst → Uninstall**. Ako u čarobnjaku za deinstalaciju
ne izaberete brisanje podataka aplikacije, folder `%APPDATA%\com.admiralbetanalyst.desktop\` ostaje i možete ga
obrisati ručno. API ključeve brišete na stranici
**Data Providers** (pre deinstalacije) ili u Credential Manager-u.

## 9a. Provera instalera na Windows računaru (QA)

Skripta `desktop/scripts/windows-qa.ps1` proverava instaler na pravoj Windows mašini i beleži svaku proveru kao
PASS / FAIL / NOT RUN (sa razlogom): nadogradnju sa prethodne verzije, instalaciju, verziju, pokretanje, token, šemu,
čuvanje podataka, WebView2 smoke test (sve strane, CSP, token), normalno zatvaranje, prinudno gašenje, ekran
učitavanja kada backend ne može da se pokrene, deinstalaciju i ponovnu instalaciju. Isti postupak pokreće GitHub
Actions posle svakog build-a.

> **Upozorenje:** skripta instalira i deinstalira aplikaciju i upisuje QA red u bazu u
> `%APPDATA%\com.admiralbetanalyst.desktop`. Na računaru sa pravim podacima prvo kopirajte taj folder, ili je
> pokrenite na posebnom Windows nalogu.

```powershell
# PowerShell 7; za WebView2 smoke test još Node.js i: npm install --prefix C:\aba-qa playwright-core@1
pwsh -File desktop\scripts\windows-qa.ps1 `
  -Installer ".\AdmiralBet Analyst_0.4.0_x64-setup.exe" -ExpectedVersion 0.4.0 `
  -PreviousInstaller ".\AdmiralBet Analyst_0.2.0_x64-setup.exe" `
  -SmokeScript desktop\scripts\webview-smoke.cjs -NodeModules C:\aba-qa\node_modules -OutDir qa-evidence
```

Rezultat je u `qa-evidence\windows-qa.json`, uz logove i snimke ekrana.

Druga skripta, `desktop/scripts/windows-user-test.ps1`, radi ono što radi korisnik, klikanjem: čarobnjak instalacije,
Start meni, *Settings*, Credential Manager (sa izmišljenim ključem), backup, analizu, obaveštenje, deinstalaciju i
ponovnu instalaciju. Odbija da radi ako aplikacija ili njeni podaci već postoje na računaru.

```powershell
pwsh -File desktop\scripts\windows-user-test.ps1 `
  -Installer ".\AdmiralBet Analyst_0.4.0_x64-setup.exe" -ExpectedVersion 0.4.0 `
  -NodeModules C:\aba-qa\node_modules -OutDir user-test-evidence
```

> Prekidač `-DisposableMachine` uklanja WebView2, menja SmartScreen i podešavanje obaveštenja i ponovo pokreće
> Explorer. Koristite ga **samo na virtuelnoj mašini koja se posle briše**, nikad na svom računaru.

Rezultat je u `user-test-evidence\windows-user-test.json`. Na svom računaru uz to pogledajte da li se pri otvaranju
preuzetog instalera pojavljuje SmartScreen upozorenje i da li se na kraju analize vidi Windows obaveštenje.

## 10. Rešavanje problema

| Problem | Šta uraditi |
|---|---|
| „Analysis engine stopped during start-up“ | Kliknite **Retry**. Ako se ponovi, pogledajte `logs\backend-stderr.log` i `logs\desktop.log`. |
| SmartScreen blokira instaler | Proverite SHA-256 (tačka 2), pa **More info → Run anyway**. |
| Antivirus prijavi `aba-backend.exe` | To je zapakovan Python backend (PyInstaller), nepotpisan. Proverite sumu. Po potrebi dodajte izuzetak za instalacioni folder. |
| Prazne strane / „Insufficient Data“ | Normalno pre treninga modela i uvoza kvota. |
| „NO BET“ / „NO QUALIFIED BETS TODAY.“ | Ispravno ponašanje kada nijedna selekcija ne prolazi sve provere. Vidi KNOWN_LIMITATIONS.md. |

## 11. Bez instalera (razvoj, Linux/macOS)

```bash
cd backend && pip install -r requirements.txt && python -m pytest -q
cd ../frontend && npm ci && npm run build
cd ../backend && python -m app.cli serve        # http://127.0.0.1:8000 u pregledaču
```
Desktop ljuska u razvoju: `cd desktop && npm ci && ABA_DEV_BACKEND="$(pwd)/../backend" npm run dev`
(apsolutna putanja do `backend/`). Na Linuxu se `.deb`
pravi sa `npx tauri build --bundles deb` (posle `pyinstaller aba-backend.spec` u `backend/` i kopiranja
`backend/dist/aba-backend/*` u `desktop/src-tauri/resources/backend/`).
