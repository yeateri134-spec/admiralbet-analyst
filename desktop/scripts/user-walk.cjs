// User walk-through of the INSTALLED app: clicks through its real WebView2 window the way a person would (Windows).
//
//   node user-walk.cjs walk   <out dir> <expected version> <data dir> <webview profile dir> <budget>
//   node user-walk.cjs budget <out dir> <expected version> <data dir> <webview profile dir> <budget>
//
// walk:   Settings (version, credential store, self-test, open data folder), a made-up API key saved in the real
//         Windows Credential Manager and removed again, backup create / verify / restore, budget saved, full analysis
//         on an empty database (must end in NO BET and send the "Analysis finished" notification), background runs
//         turned on on the Automation page (Windows Task Scheduler).
// budget: after a restart or a reinstall, the saved budget is still shown in Settings.
//
// The app must be started with ABA_WEBVIEW_REMOTE_DEBUGGING_PORT=9222 (QA switch). The API key is SIMULATED and the
// provider is neither enabled nor checked, so no request is made with it. Writes <out dir>/user-<mode>.json.
const fs = require("fs");
const path = require("path");
const { execFileSync } = require("child_process");
const { chromium } = require("playwright-core");

const [mode, outDir, expectedVersion, dataDir, profileDir, budget] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const FAKE_KEY = "qa-simulated-key-" + Math.random().toString(36).slice(2, 12);
const res = { mode, checks: [], errors: [], dialogs: [] };
const check = (name, ok, detail = "") => {
  res.checks.push({ name, ok: !!ok, detail });
  console.log(`${ok ? "PASS" : "FAIL"} ${name} ${detail}`);
};
function finish() {
  const ok = res.checks.length > 0 && res.checks.every((c) => c.ok);
  fs.writeFileSync(path.join(outDir, `user-${mode}.json`), JSON.stringify({ ...res, ok }, null, 2));
  process.exit(ok ? 0 : 1);          // drops the CDP connection; the app window stays open
}
/** Files under dir that contain text (UTF-8 or UTF-16), and the number of files that could not be read. */
function filesContaining(dir, text) {
  const a = Buffer.from(text, "utf8"), b = Buffer.from(text, "utf16le");
  const out = { hits: [], read: 0, locked: 0 };
  const walk = (d) => {
    for (const e of fs.readdirSync(d, { withFileTypes: true })) {
      const p = path.join(d, e.name);
      if (e.isDirectory()) walk(p);
      else if (e.isFile()) {
        try { const c = fs.readFileSync(p); out.read++; if (c.includes(a) || c.includes(b)) out.hits.push(path.relative(dir, p)); }
        catch { out.locked++; }
      }
    }
  };
  if (fs.existsSync(dir)) walk(dir);
  return out;
}
const credentialListed = () => /AdmiralBetAnalyst/i.test(execFileSync("cmdkey.exe", ["/list"], { encoding: "utf8" }));

(async () => {
  fs.mkdirSync(outDir, { recursive: true });
  let browser, lastError = "";
  for (let i = 0; i < 60 && !browser; i++) {
    try { browser = await chromium.connectOverCDP("http://127.0.0.1:9222", { timeout: 5000 }); }
    catch (e) { lastError = String(e.message || e).split("\n")[0].slice(0, 300); await sleep(2000); }
  }
  if (!browser) { check("attach to the app window", false, lastError); return finish(); }
  let page;
  for (let i = 0; i < 90 && !page; i++) {
    page = browser.contexts()[0].pages().find((p) => p.url().startsWith("http://127.0.0.1:"));
    if (!page) await sleep(1000);
  }
  if (!page) { check("app window found", false); return finish(); }
  page.setDefaultTimeout(20000);
  page.on("pageerror", (e) => res.errors.push("pageerror: " + e.message.slice(0, 300)));
  page.on("dialog", async (d) => { res.dialogs.push(`${d.type()}: ${d.message()}`); await d.accept(); });
  const base = new URL(page.url()).origin;
  const step = async (name, fn) => {
    try { const d = await fn(); check(name, true, d || ""); }
    catch (e) {
      const said = await page.locator(".banner.bad").allInnerTexts().catch(() => []);       // what the user would see
      check(name, false, String(e.message || e).split("\n").slice(0, 2).join(" ").slice(0, 400) + `; the page says: ${said.join(" | ") || "nothing"}`);
    }
  };
  const need = (cond, msg) => { if (!cond) throw new Error(msg); };
  const go = async (r) => { await page.goto(base + r, { waitUntil: "load" }); await page.locator("h1").first().waitFor(); };
  const dialogAfter = async (n, re, ms = 60000) => {
    for (let t = 0; t < ms; t += 250) { const d = res.dialogs.slice(n).find((x) => re.test(x)); if (d) return d; await sleep(250); }
    throw new Error(`no dialog matching ${re}; dialogs: ${res.dialogs.slice(n).join(" | ") || "none"}`);
  };
  const budgetField = () => page.locator("label.field", { hasText: "Maximum budget" }).locator("input");

  if (mode === "budget") {
    await step("the saved budget is still there", async () => {
      await go("/settings");
      const v = await budgetField().inputValue();
      need(Number(v) === Number(budget), `Settings shows ${v}, expected ${budget}`);
      return `budget ${v}`;
    });
    check("no page errors", res.errors.length === 0, res.errors.join(" | "));
    return finish();
  }

  await step("Settings shows the version, the schema and an available credential store", async () => {
    await go("/settings");
    const kv = page.locator(".kv", { hasText: "Data folder" });
    await kv.waitFor();
    const t = (await kv.innerText()).replace(/\s+/g, " ");
    need(t.includes(`${expectedVersion} (database schema v`), t);
    need(/Credential store available/.test(t), t);
    need(/Mode Desktop/.test(t), t);
    return t.match(/Version .*?\)/)[0] + ", credential store available";
  });
  await step("Run self-test passes", async () => {
    await page.getByRole("button", { name: "Run self-test" }).click();
    await page.getByText(/self-test (passed|FAILED)/).waitFor({ timeout: 120000 });
    need(await page.getByText("self-test passed").count(), "self-test FAILED");
  });
  await step("Open data folder is clicked", async () => { await page.getByRole("button", { name: "Open data folder" }).click(); await sleep(3000); });

  let keySaved = false;               // the leak check below proves nothing unless the key was really saved
  const row = () => page.locator("tr", { hasText: "api_football" }).filter({ has: page.locator("input") });
  await step("an API key saved in Data Providers appears in the Windows Credential Manager", async () => {
    need(!credentialListed(), "an AdmiralBetAnalyst credential exists already; nothing was changed");
    await go("/providers");
    await row().locator("input").fill(FAKE_KEY);
    await row().getByRole("button", { name: "Save" }).click();
    await page.getByText("api_football: saved to the credential store.").waitFor();
    await row().getByText("configured (credential store)").waitFor();
    need(credentialListed(), "cmdkey does not list AdmiralBetAnalyst");
    keySaved = true;
    return "listed by cmdkey";
  });
  await step("the key is in no file of the data folder or the window profile, and not on the page", async () => {
    need(keySaved, "the key was not saved, so there is nothing to check");
    const d = filesContaining(dataDir, FAKE_KEY), w = filesContaining(profileDir, FAKE_KEY);
    need(d.read > 0, "no readable file in the data folder");
    need(d.hits.length === 0 && w.hits.length === 0, `found in ${[...d.hits, ...w.hits].join(", ")}`);
    need(!(await page.content()).includes(FAKE_KEY), "the key is in the page");
    return `data folder: ${d.read} files read, ${d.locked} locked; profile: ${w.read} read, ${w.locked} locked`;
  });
  await step("Remove deletes the key from the Windows Credential Manager", async () => {
    await row().getByRole("button", { name: "Remove" }).click();
    await row().getByText("not set").waitFor();
    need(!credentialListed(), "cmdkey still lists AdmiralBetAnalyst");
    return "no longer listed by cmdkey";
  });

  let backup;
  await step("Create backup now", async () => {
    await go("/settings");
    // The disk of these machines becomes very slow now and then (12 of 12 slowed down at the same moment, with old and new
    // code). The time is reported; a backup that fails or does not end still fails the step.
    const n = res.dialogs.length, t0 = Date.now();
    await page.getByRole("button", { name: "Create backup now" }).click();
    const d = await dialogAfter(n, /Backup .* created and verified/, 180000);
    backup = d.match(/Backup (\S+) created/)[1];
    return `${backup} in ${((Date.now() - t0) / 1000).toFixed(1)} s`;
  });
  const bkRow = () => page.locator("tr", { hasText: backup || "no-backup" }).first();
  await step("Verify that backup", async () => {
    await bkRow().getByRole("button", { name: "Verify" }).click();
    await sleep(2000);
    const t = (await bkRow().innerText()).replace(/\s+/g, " ");
    need(/\bok\b/.test(t), t);
    return "status ok";
  });
  await step("Restore that backup", async () => {
    // The app refuses a restore while an automatic job is working (the first one starts 20 s after the start) and says
    // so. That is right; do what the message asks: wait and press again. Any other message is a failure.
    const refused = page.locator(".banner.bad", { hasText: "a background job is running" });
    for (let i = 1; ; i++) {
      const n = res.dialogs.length;
      await bkRow().getByRole("button", { name: "Restore" }).click();
      const done = dialogAfter(n, /^alert: Restored/).catch((e) => e);
      const r = await Promise.race([done, refused.waitFor({ timeout: 60000 }).then(() => null, () => done)]);
      if (typeof r === "string") return r.slice(7, 220) + (i > 1 ? ` (after ${i - 1} refusal(s): a job was running)` : "");
      const said = (await page.locator(".banner.bad").allInnerTexts()).join(" | ");
      if (r || i === 12) throw new Error(`${r ? r.message : "still refused"}; the page says: ${said || "nothing"}`);
      await sleep(5000);
    }
  });
  await step("save a budget in Settings", async () => {
    await go("/settings");
    await budgetField().fill(String(budget));
    await page.getByRole("button", { name: "Save settings" }).click();
    await page.getByText("Saved.").waitFor();
    return `budget ${budget}`;
  });
  await step("RUN FULL AI ANALYSIS on an empty database ends in NO BET", async () => {
    await go("/");
    await page.getByRole("button", { name: /RUN FULL AI ANALYSIS/ }).click();
    await page.locator(".drawer .banner", { hasText: "NO BET." }).waitFor({ timeout: 180000 });
    return (await page.locator(".drawer .banner").first().innerText()).split("\n")[0];
  });
  await sleep(8000);                 // the notification stays on screen for about 5 s; the watcher looks for it now
  await step("Automation: background runs can be turned on", async () => {
    await go("/automation");
    const box = page.locator(".panel, section, .card", { hasText: "When the app is closed" }).last();
    await page.getByRole("button", { name: "Turn on background runs" }).click();
    await page.getByRole("button", { name: "Turn off background runs" }).waitFor({ timeout: 60000 });
    await page.getByText("Windows starts the app without a window every 30 minutes").waitFor();
    need(await box.getByText("ON", { exact: true }).count(), (await box.innerText()).slice(0, 300));
    return "badge ON";
  });
  await step("Autopilot: one press brings matches, trains the model and runs the analysis", async () => {
    await go("/");
    await page.getByRole("button", { name: "Start Autopilot" }).click();
    await page.getByText("The first run is working").waitFor({ timeout: 60000 });
    const read = () => page.evaluate(async () => (await fetch("/api/autopilot", { headers: { "X-ABA-Token": window.__ABA_TOKEN__ } })).json());
    let a = await read();
    for (let i = 0; i < 200 && ["running", "retry_wait"].includes(a.job.status); i++) { await sleep(6000); a = await read(); }
    const st = Object.fromEntries(a.steps.map((x) => [x.key, x.state]));
    const jobs = await page.evaluate(async () => (await fetch("/api/jobs?limit=40", { headers: { "X-ABA-Token": window.__ABA_TOKEN__ } })).json());
    const tries = jobs.filter((j) => j.kind === "training-football").map((j) => `${j.status} after ${j.attempt} attempt(s) ` +
      [].concat(j.log || []).join("\n").split("\n").filter((l) => /attempt \d+ failed|ERROR/.test(l)).join(" / ")).join("; ").slice(0, 500);
    const active = jobs.filter((j) => ["running", "retry_wait"].includes(j.status)).map((j) => `${j.kind} ${j.status} since ${j.started_at}`).join(", ");
    need(a.job.status === "done", `job ${a.job.status}: ${a.job.error}; training ${tries}; active: ${active}; its log: ${[].concat(a.job.log || []).slice(-4).join(" / ")}`);
    need(st.model === "ok" && st.background === "ok" && st.schedule === "ok", JSON.stringify(a.steps));
    need(st.prices === "you", "AdmiralBet prices must still ask for the user's key");
    const min = ((Date.parse(a.job.finished_at) - Date.parse(a.job.started_at)) / 60000).toFixed(1);
    return `${min} min; training ${tries}; ${a.steps.map((x) => `${x.title}: ${x.detail}`).join(" | ").slice(0, 600)}`;
  });
  await step("the dashboard keeps real, manual, simulated, historical and unverified data apart", async () => {
    await go("/");
    for (const t of ["Real data", "Manual data", "Simulated data", "Historical data", "Unverified data", "What the app decided"])
      await page.getByRole("heading", { name: new RegExp("^" + t) }).first().waitFor();
    const n = await page.evaluate(async () => (await fetch("/api/overview", { headers: { "X-ABA-Token": window.__ABA_TOKEN__ } })).json());
    const v = Object.fromEntries(n.football.numbers.groups.flatMap((g) => g.items.map((x) => [x.key, x])));
    need(Object.values(v).every((x) => x.definition), "a number has no definition");
    need(v.admiralbet_verified.value === 0 && v.admiralbet_manual.value === 0, "no AdmiralBet price was entered, but one is counted");
    need(v.results.value > 0, "the downloaded results are not counted");
    return `${v.matches.value} matches, ${v.reference.value} with reference odds, 0 with AdmiralBet prices, ${v.results.value} finished matches`;
  });
  await step("Price quality and the locked future test open", async () => {
    await go("/market?tab=quality");
    await page.getByText("AdmiralBet prices by data status").waitFor();
    await go("/models?tab=future");
    await page.getByText("Models under test").waitFor();
    const h = await page.evaluate(async () => (await fetch("/api/holdout", { headers: { "X-ABA-Token": window.__ABA_TOKEN__ } })).json());
    need(h.evaluated === 0 && h.verdicts.every((x) => x.status === "NOT MARKET-VALIDATED"), JSON.stringify(h.verdicts).slice(0, 200));
    return `${h.hypotheses} hypotheses, 0 evaluated`;
  });
  check("no page errors", res.errors.length === 0, res.errors.join(" | "));
  finish();
})().catch((e) => { console.error(e); process.exit(1); });
