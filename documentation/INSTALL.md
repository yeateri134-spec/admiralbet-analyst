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

1. Otvorite stranu izdanja: <https://github.com/yeateri134-spec/admiralbet-analyst/releases/latest> (od verzije 0.5.3; prijava na
   GitHub nije potrebna).
2. U delu **Assets** preuzmite `AdmiralBet-Analyst_<verzija>_x64-setup.exe`.
3. (Preporučeno) Proverite kontrolnu sumu u PowerShell-u:
   ```powershell
   (Get-FileHash ".\AdmiralBet-Analyst_0.5.3_x64-setup.exe" -Algorithm SHA256).Hash.ToLower()
   ```
   Rezultat mora biti isti kao SHA-256 na strani izdanja i u `.sha256` fajlu.

Ručno se instalira samo prvi put. Od verzije 0.5.3 aplikacija se sama ažurira (tačka 7). Probni build svake razvojne grane
ostaje u **Actions** → **Desktop installer (Windows)** → **Artifacts**; on nije izdanje.

## 3. Instalacija

1. Pokrenite `AdmiralBet-Analyst_0.5.3_x64-setup.exe`.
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
2. **Model Research → Data & training**: *Download* podataka, zatim *Train football*. To traje nekoliko minuta i
   radi walk-forward backtest. Dok se ne završi, preporuke su zaključane.
3. **Market Movement → Import AdmiralBet odds**: uvezite kvote (CSV/JSON).
4. Kliknite **RUN FULL AI ANALYSIS** u gornjoj traci.

## 7. Ažuriranja

* Od verzije 0.5.3 aplikacija sama proverava da li postoji nova: pri pokretanju i na svakih 6 sati. Čita samo javni fajl
  `latest.json` sa strane izdanja ovog projekta i ne šalje nikakve podatke o vama. Provera se isključuje u
  **Settings → Data sources → Look for a new version of the app**; dugme **Check for updates** radi i tada.
* Kada postoji nova verzija, na vrhu ekrana piše *Version … is available*. Ništa se ne instalira bez vašeg klika na
  **Update now**. Posle klika:
  1. fajl se preuzima (može da se prekine sa **Cancel**) i proverava se njegov potpis;
  2. ako neki posao radi, aplikacija čeka da se završi;
  3. pravi se rezervna kopija baze sa razlogom `pre-update`; ako ne uspe, ništa se ne instalira;
  4. aplikacija se zatvara, instalira se nova verzija i aplikacija se sama ponovo otvara. Podaci u `%APPDATA%` ostaju.
* Prihvata se samo fajl potpisan ključem ovog projekta, i to za baš tu verziju. Izmenjen fajl, fajl sa drugim ključem i stariji
  fajl predstavljen kao noviji se odbijaju, a postojeća verzija ostaje.
* Verzije **pre 0.5.3** nemaju ovu mogućnost: 0.5.3 se instalira ručno, preko postojeće instalacije (tačke 2 i 3).
* Pri prvom pokretanju nove verzije, ako se šema baze menja, aplikacija pravi i backup
  `analyst-…-pre-migrate-v<N>.sqlite3`, pa tek onda primeni migracije.
* Na Linux-u i u pregledaču dugme samo pokazuje link na stranu izdanja.

### 7a. Kako se objavljuje nova verzija (za vlasnika projekta)

1. Broj verzije se menja u fajlovima iz `documentation/RELEASE_CHECKLIST.md` (sekcija 5), a beleške se pišu u
   `desktop/release-notes/<verzija>.txt`.
2. Ista izmena se šalje na granu `claude/release-<verzija>` (ili tag `v<verzija>`). Slanje samo `.md` fajlova ne pokreće
   workflow. Workflow prvo proveri ključ, zatim pravi
   instaler i pušta sve Windows testove. Samo ako svi prođu, potpisuje taj isti instaler i objavljuje izdanje.
3. Ključ za potpis je samo u GitHub tajni `TAURI_SIGNING_PRIVATE_KEY`. Nikad nije u kodu ni u logovima. **Sačuvajte njegovu
   kopiju na sigurnom mestu:** bez njega instalirane aplikacije ne mogu da prihvate nijednu novu verziju, pa bi sledeća morala
   ponovo da se instalira ručno.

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
  -Installer ".\AdmiralBet-Analyst_0.5.3_x64-setup.exe" -ExpectedVersion 0.5.3 `
  -PreviousInstaller ".\AdmiralBet Analyst_0.5.2_x64-setup.exe" `
  -SmokeScript desktop\scripts\webview-smoke.cjs -NodeModules C:\aba-qa\node_modules -OutDir qa-evidence
```

Rezultat je u `qa-evidence\windows-qa.json`, uz logove i snimke ekrana.

Druga skripta, `desktop/scripts/windows-user-test.ps1`, radi ono što radi korisnik, klikanjem: čarobnjak instalacije,
Start meni, *Settings*, Credential Manager (sa izmišljenim ključem), backup, analizu, obaveštenje, deinstalaciju i
ponovnu instalaciju. Odbija da radi ako aplikacija ili njeni podaci već postoje na računaru.

```powershell
pwsh -File desktop\scripts\windows-user-test.ps1 `
  -Installer ".\AdmiralBet-Analyst_0.5.3_x64-setup.exe" -ExpectedVersion 0.5.3 `
  -NodeModules C:\aba-qa\node_modules -OutDir user-test-evidence
```

> Prekidač `-DisposableMachine` uklanja WebView2, menja SmartScreen i podešavanje obaveštenja i ponovo pokreće
> Explorer. Koristite ga **samo na virtuelnoj mašini koja se posle briše**, nikad na svom računaru.

Treća skripta, `desktop/scripts/windows-update-test.ps1`, proverava pravo ažuriranje. Traži poseban probni build koji pravi samo
CI, zato se na svom računaru ne pokreće.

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
