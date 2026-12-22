// Desktop smoke test of the INSTALLED app, inside its real WebView2 window (Windows).
//
// The app is started with ABA_WEBVIEW_REMOTE_DEBUGGING_PORT=9222 (the shell's QA switch, test runs only;
// the product never enables remote debugging) and this script attaches to that window over CDP.
//
//   node webview-smoke.cjs app    <out dir> <expected version>   - the dashboard served by the bundled backend
//   node webview-smoke.cjs splash <out dir> <expected version>   - the loading screen when the backend cannot start
//
// Checks: every page renders, no Content-Security-Policy violation, no page error, the per-launch token is present
// (its value is never printed), the Tauri bridge works under the CSP (invoke desktop_info), and API calls without the
// token are refused. Writes <out dir>/webview-<mode>.json and screenshots; exit code 1 on any failure.
const fs = require("fs");
const path = require("path");
const { chromium } = require("playwright-core");

const [mode, outDir, expectedVersion] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
// the twelve football sections, the system pages, then addresses of earlier versions that must still open
const ROUTES = ["/", "/matches", "/predictions", "/value-bets", "/tickets", "/intelligence", "/injuries", "/sources", "/market",
  "/models", "/paper", "/performance", "/automation", "/agents", "/providers", "/settings", "/archive",
  "/events", "/odds", "/research", "/lab", "/sports/football", "/sports/tennis"];

(async () => {
  fs.mkdirSync(outDir, { recursive: true });
  const res = { mode, checks: [], violations: [], errors: [] };
  const check = (name, ok, detail = "") => { res.checks.push({ name, ok: !!ok, detail }); console.log(`${ok ? "PASS" : "FAIL"} ${name} ${detail}`); };
  let browser, lastError = "";
  for (let i = 0; i < 60 && !browser; i++) {
    try { browser = await chromium.connectOverCDP("http://127.0.0.1:9222", { timeout: 5000 }); }
    catch (e) { lastError = String(e.message || e).split("\n")[0].slice(0, 300); await sleep(2000); }
  }
  if (!browser) { check("attach to WebView2 over CDP", false, lastError); return finish(res); }
  const ctx = browser.contexts()[0];
  const want = (u) => (mode === "app" ? u.startsWith("http://127.0.0.1:") : /^(https?:\/\/tauri\.localhost|tauri:)/.test(u));
  let page;
  for (let i = 0; i < 90 && !page; i++) { page = ctx.pages().find((p) => want(p.url())); if (!page) await sleep(1000); }
  check("window found", page, page ? page.url().replace(/\?.*$/, "") : ctx.pages().map((p) => p.url()).join(", "));
  if (!page) return finish(res, browser);
  page.on("console", (m) => { if (m.type() === "error") res.errors.push(m.text().slice(0, 300)); });
  page.on("pageerror", (e) => res.errors.push("pageerror: " + e.message.slice(0, 300)));
  page.on("response", (r) => { if (r.status() >= 400) res.errors.push(`HTTP ${r.status()} ${r.url().replace(/\?.*$/, "")}`); });

  // IPC under the CSP: a Tauri command answers
  const info = await page.evaluate(async () => { try { return await window.__TAURI__.core.invoke("desktop_info"); } catch (e) { return { error: String(e) }; } });
  check("Tauri bridge works under the CSP (invoke desktop_info)", info && info.version, JSON.stringify({ version: info.version, error: info.error }));
  check("installed version", info.version === expectedVersion, `${info.version} (expected ${expectedVersion})`);

  if (mode === "splash") {
    let shown = false;
    for (let i = 0; i < 60 && !shown; i++) {
      shown = await page.evaluate(() => getComputedStyle(document.getElementById("err")).display === "block");
      if (!shown) await sleep(1000);
    }
    const s = await page.evaluate(() => ({
      script: typeof window.showError === "function" && typeof window.setStatus === "function",
      bg: getComputedStyle(document.body).backgroundColor,
      retry: !!document.getElementById("retry") && getComputedStyle(document.getElementById("actions")).display === "flex",
      text: document.getElementById("err").textContent.slice(0, 200),
    }));
    check("loading screen shows the start-up error", shown, s.text);
    check("splash.js ran under the CSP (no inline script)", s.script);
    check("splash.css applied under the CSP (no inline style)", s.bg === "rgb(11, 12, 15)", s.bg);
    check("Retry / Open data folder offered", s.retry);
    // the CSP is active: the loading screen may not fetch anything but the Tauri IPC
    const blocked = await page.evaluate(async () => { try { await fetch("https://example.com/"); return false; } catch { return true; } });
    check("CSP blocks network access from the loading screen", blocked);
    await page.screenshot({ path: path.join(outDir, "splash-error.png") });
    return finish(res, browser);
  }

  // ---- app mode
  // ACL for the dashboard (remote origin 127.0.0.1): the commands it uses answer, the loading screen's do not
  const acl = await page.evaluate(async () => {
    const call = async (cmd, args) => { try { await window.__TAURI__.core.invoke(cmd, args); return "ok"; } catch (e) { return String(e); } };
    return {
      notify: await call("desktop_notify", { title: "AdmiralBet Analyst QA", body: "Desktop notification test (installer QA)." }),
      retry: await call("retry_backend"),
      splash: await call("splash_state"),
    };
  });
  check("dashboard may send a desktop notification (command accepted; the toast itself is not verified)", acl.notify === "ok", acl.notify);
  check("dashboard may not restart the backend or read the loading screen state (ACL)",
    /not allowed/i.test(acl.retry) && /not allowed/i.test(acl.splash), JSON.stringify({ retry: acl.retry, splash: acl.splash }));
  const base = new URL(page.url()).origin;
  await page.addInitScript(() => {
    document.addEventListener("securitypolicyviolation", (e) => {
      (window.__csp = window.__csp || []).push(`${e.violatedDirective} ${e.blockedURI} ${e.sourceFile || ""}:${e.lineNumber || ""}`);
    });
  });
  const first = await page.goto(base + "/", { waitUntil: "load" });
  const csp = (first && first.headers()["content-security-policy"]) || "";
  check("dashboard served with a CSP", csp.includes("script-src 'self'") && csp.includes("ipc:"), csp);
  const tok = await page.evaluate(() => ({ len: (window.__ABA_TOKEN__ || "").length, desktop: window.__ABA_DESKTOP__ === true,
    frozen: !Object.getOwnPropertyDescriptor(window, "__ABA_TOKEN__")?.writable }));
  check("per-launch token injected (value not shown)", tok.len === 64 && tok.desktop && tok.frozen, JSON.stringify(tok));
  const api = await page.evaluate(async () => {
    const a = await fetch("/api/system/info", { headers: { "X-ABA-Token": window.__ABA_TOKEN__ } });
    return { withToken: a.status, desktopMode: (await a.json()).desktop_mode };
  });
  // the refused call is made from outside the page, so the expected 403 is not reported as a page error
  api.withoutToken = (await fetch(base + "/api/system/info")).status;
  check("API: token required, desktop mode", api.withToken === 200 && api.withoutToken === 403 && api.desktopMode === true, JSON.stringify(api));
  for (const r of ROUTES) {
    await page.goto(base + r, { waitUntil: "load" });
    await sleep(1200);
    const st = await page.evaluate(() => ({ v: window.__csp || [], n: (document.getElementById("root")?.innerText || "").trim().length }));
    st.v.forEach((x) => res.violations.push(`${r}: ${x}`));
    check(`page ${r} renders`, st.n > 20, `${st.n} chars`);
    if (r === "/" || r === "/automation" || r === "/settings") {
      await page.screenshot({ path: path.join(outDir, `page${r === "/" ? "-dashboard" : r.replace(/\//g, "-")}.png`) });
    }
  }
  check("no CSP violation on any page", res.violations.length === 0, res.violations.slice(0, 5).join(" | "));
  check("no page errors", res.errors.length === 0, res.errors.slice(0, 5).join(" | "));
  return finish(res, browser);
})().catch((e) => { console.error(e); process.exit(1); });

function finish(res) {
  const ok = res.checks.length > 0 && res.checks.every((c) => c.ok);
  res.ok = ok;
  fs.writeFileSync(path.join(process.argv[3], `webview-${res.mode}.json`), JSON.stringify(res, null, 2));
  // exiting drops the CDP connection; the app window itself is left running (the QA script closes it)
  process.exit(ok ? 0 : 1);
}
