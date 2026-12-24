// One step of the update test (windows-update-test.ps1): clicks in the real window of the installed app over CDP and says
// what the app shows. The app is started with ABA_WEBVIEW_REMOTE_DEBUGGING_PORT=9222 for this test only.
//
//   node update-walk.cjs <out dir> <name of the screenshot> <action> <expected phase> [expected text]
//
// Actions: check (Settings > Check for updates), install (Update now / Try again), cancel, state (no click).
// Expected phase: a phase of updates.rs, several with "|", or "closed": the app closed its window to install.
const path = require("path");
const { chromium } = require("playwright-core");

const [outDir, shot, action, want, text = ""] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const BUTTON = { check: "Check for updates", cancel: "Cancel" };

(async () => {
  let browser, page, err = "";
  for (let i = 0; i < 30 && !page; i++) {
    try {
      browser = browser || await chromium.connectOverCDP("http://127.0.0.1:9222", { timeout: 5000 });
      page = browser.contexts()[0].pages().find((p) => p.url().startsWith("http://127.0.0.1:"));
    } catch (e) { err = String(e.message || e).split("\n")[0]; browser = undefined; }
    if (!page) await sleep(1000);
  }
  if (!page) throw new Error("no window over CDP: " + err);
  const state = () => page.evaluate(() => window.__TAURI__.core.invoke("update_state"));
  const settled = async () => { for (let i = 0; i < 60 && (await state()).phase === "checking"; i++) await sleep(500); };

  if (action === "check") {
    if (!page.url().endsWith("/settings")) await page.goto(new URL("/settings", page.url()).href, { waitUntil: "load" });
    await page.getByRole("button", { name: BUTTON.check }).waitFor({ timeout: 20000 });
    await settled();                                    // the app's own check after the start
    await page.getByRole("button", { name: BUTTON.check }).click({ timeout: 20000 });
    await sleep(500);
    await settled();
  } else if (action === "install") {
    await page.locator("[data-update]").getByRole("button", { name: /^(Update now|Try again)$/ }).click({ timeout: 20000 });
  } else if (action === "cancel") {
    await page.locator("[data-update]").getByRole("button", { name: BUTTON.cancel }).click({ timeout: 20000 });
  }

  const wanted = want.split("|");
  let last = null, closed = false;
  for (let i = 0; i < 240; i++) {
    try { last = await state(); } catch { closed = true; break; }
    if (wanted.includes(last.phase)) break;
    await sleep(500);
  }
  let banner = "";
  if (!closed) {
    await sleep(1500);                                  // the banner reads the state once a second
    try {
      banner = await page.locator("main").innerText();
      await page.screenshot({ path: path.join(outDir, `update-${shot}.png`) });
    } catch { closed = wanted.includes("closed"); }
  }
  const ok = closed ? wanted.includes("closed") : wanted.includes(last.phase) && (!text || banner.includes(text) || (last.message || "").includes(text));
  console.log(JSON.stringify({ ok, closed, version: last && last.current, phase: last && last.phase, latest: last && last.latest, message: last && last.message }));
  process.exit(ok ? 0 : 1);
})().catch((e) => { console.log(JSON.stringify({ ok: false, error: String(e.message || e).slice(0, 300) })); process.exit(1); });
