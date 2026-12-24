const fs = require("fs"), path = require("path"); const { chromium } = require("playwright-core");
const [,, round, dataDir, started] = process.argv; const age = () => (Date.now() - Number(started)) / 1000; const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const lim = (p, ms) => Promise.race([p.catch((e) => "error: " + String(e.message).split("\n")[0]), sleep(ms).then(() => "NO ANSWER")]);
(async () => {
  const t0 = Date.now(), at = () => ((Date.now() - t0) / 1000).toFixed(2);
  let b; for (let i = 0; i < 30 && !b; i++) { try { b = await chromium.connectOverCDP("http://127.0.0.1:9222", { timeout: 5000 }); } catch { await sleep(1000); } }
  let p; for (let i = 0; i < 60 && !p; i++) { p = b.contexts()[0].pages().find((x) => x.url().startsWith("http://127.0.0.1:")); if (!p) await sleep(500); }
  p.setDefaultTimeout(20000); const base = new URL(p.url()).origin; let log = [];
  const s = await b.contexts()[0].newCDPSession(p); await s.send("Page.enable");
  s.on("Page.javascriptDialogOpening", (e) => log.push([at(), "cdp opening", e.message.slice(0, 40)])); s.on("Page.javascriptDialogClosed", (e) => log.push([at(), "cdp closed", e.result]));
  p.on("dialog", async (d) => { log.push([at(), "pw dialog", d.message().slice(0, 40)]); await d.accept().catch((e) => log.push([at(), "accept failed", e.message.slice(0, 120)])); });
  p.on("framenavigated", (f) => log.push([at(), "navigated", f.url()])); p.on("console", (m) => log.push([at(), "console", m.text().slice(0, 200)])); p.on("pageerror", (e) => log.push([at(), "pageerror", e.message.slice(0, 200)]));
  for (const ev of ["request", "response", "requestfailed"]) p.on(ev, (r) => { const q = r.request ? r.request() : r; if (q.method() === "POST" && q.url().includes("/system/backups")) log.push([at(), ev, r.status ? r.status() : ""]); });
  const go = async (r) => { await p.goto(base + r, { waitUntil: "load" }); await p.locator("h1").first().waitFor(); };
  await go("/settings"); await p.getByRole("button", { name: "Open data folder" }).click(); await sleep(3000);
  let ok = 0, bad = 0; const times = [];
  const from = 13.6 + Math.random() * 1.6; while (age() < from) await sleep(20); const first = age().toFixed(1);
  for (let i = 0; age() < 18.5 && bad < 1; i++) {
    log = []; await go("/providers"); await go("/settings");
    await p.evaluate(() => { window.__ev = []; for (const t of ["pointerdown", "pointerup", "click"]) window.addEventListener(t, (e) => window.__ev.push([t, Math.round(performance.now()), e.target.tagName, (e.target.innerText || "").slice(0, 25), Math.round(e.clientY)]), true); });
    const files = () => { try { return fs.readdirSync(path.join(dataDir, "backups")).filter((f) => /manual.*sqlite3$/.test(f)).length; } catch { return -1; } };
    const n = files(), c = Date.now(); await p.getByRole("button", { name: "Create backup now" }).click(); log.push([at(), "clicked at " + age().toFixed(1), Date.now() - c + " ms"]);
    let d; for (let k = 0; k < 300 && !d; k++) { d = log.find((x) => x[1] === "pw dialog"); if (!d) await sleep(100); }
    if (d) { ok++; times.push(Date.now() - c); continue; }
    bad++; console.log(`LOST round ${round} try ${i}: files before ${n} after ${files()}`); log.forEach((l) => console.log("   ", JSON.stringify(l)));
    console.log("    page:", JSON.stringify(await lim(p.evaluate(() => ({ ev: window.__ev, vis: document.visibilityState, focus: document.hasFocus(), h: innerHeight, bad: [...document.querySelectorAll(".banner")].map((x) => x.innerText.slice(0, 200)), btn: [...document.querySelectorAll("button")].filter((x) => /backup now|Creating/.test(x.innerText)).map((x) => [x.innerText, x.disabled]) })), 5000)));
  }
  console.log(`round ${round}: ok ${ok}, lost ${bad}, first click ${first} s after the backend started, slowest ${Math.max(0, ...times)} ms`); process.exit(0);
})().catch((e) => { console.log("SCRIPT", e.message.slice(0, 400)); process.exit(0); });
