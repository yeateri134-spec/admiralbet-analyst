// Turns a built installer into the files of a release: the installer under a name without spaces, its SHA-256, its
// signature and latest.json, the file that installed apps read to find a new version.
//
//   TAURI_SIGNING_PRIVATE_KEY=... node prepare-release.cjs --installer <exe> --version 0.5.3 --notes <txt> \
//       --url <address of the folder the files will be downloaded from> --pubkey <public key as in tauri.conf.json> --out <dir>
//
// The private key comes from the environment only and is never written anywhere. The new signature is then checked against
// --pubkey with an independent implementation (Node's Ed25519 and BLAKE2b): a release signed with another key would be
// refused by every installed app, so nothing is prepared in that case.
const fs = require("fs");
const path = require("path");
const crypto = require("crypto");
const { spawnSync } = require("child_process");

const sha256 = (b) => crypto.createHash("sha256").update(b).digest("hex");

/** Checks a Tauri signature (base64 of a minisign .sig file). Returns the signed comment; throws when anything is wrong. */
function verify(bytes, signature, pubkey) {
  const lines = (b64) => Buffer.from(b64, "base64").toString("utf8").split("\n");
  const key = Buffer.from(lines(pubkey)[1], "base64");
  const [, sigLine, comment, globalLine] = lines(signature);
  const sig = Buffer.from(sigLine, "base64");
  if (key.length !== 42 || sig.length !== 74) throw new Error("not a minisign key or signature");
  if (!key.subarray(2, 10).equals(sig.subarray(2, 10))) throw new Error("signed with a different key than the one in the app");
  const pub = crypto.createPublicKey({ key: Buffer.concat([Buffer.from("302a300506032b6570032100", "hex"), key.subarray(10)]), format: "der", type: "spki" });
  const kind = sig.subarray(0, 2).toString();
  if (kind !== "ED") throw new Error(`unexpected signature type ${kind}`);
  if (!crypto.verify(null, crypto.createHash("blake2b512").update(bytes).digest(), pub, sig.subarray(10))) throw new Error("the signature does not belong to this file");
  const text = comment.replace(/^trusted comment: /, "").replace(/\r$/, "");
  if (!crypto.verify(null, Buffer.concat([sig.subarray(10), Buffer.from(text)]), pub, Buffer.from(globalLine, "base64"))) throw new Error("the signed comment was changed");
  return text;
}

function main() {
  const a = {};
  for (let i = 2; i < process.argv.length; i += 2) a[process.argv[i].replace(/^--/, "")] = process.argv[i + 1];
  for (const k of ["installer", "version", "notes", "url", "pubkey", "out"]) if (!a[k]) throw new Error(`--${k} is missing`);
  if (!process.env.TAURI_SIGNING_PRIVATE_KEY) throw new Error("TAURI_SIGNING_PRIVATE_KEY is not set");
  if (!/^\d+\.\d+\.\d+$/.test(a.version)) throw new Error(`not a version: ${a.version}`);
  if (!path.basename(a.installer).includes(`_${a.version}_`)) throw new Error(`the installer ${path.basename(a.installer)} is not version ${a.version}`);
  const notes = fs.readFileSync(a.notes, "utf8").trim();
  if (!notes) throw new Error("the release notes are empty");

  fs.mkdirSync(a.out, { recursive: true });
  const name = `AdmiralBet-Analyst_${a.version}_x64-setup.exe`;
  const file = path.join(a.out, name);
  fs.copyFileSync(a.installer, file);
  const cli = path.join(__dirname, "..", "node_modules", "@tauri-apps", "cli", "tauri.js");
  const env = { ...process.env, TAURI_SIGNING_PRIVATE_KEY_PASSWORD: process.env.TAURI_SIGNING_PRIVATE_KEY_PASSWORD || "" };
  const r = spawnSync(process.execPath, [cli, "signer", "sign", "--app-version", a.version, file], { env, encoding: "utf8" });
  if (r.status !== 0) throw new Error(`signing failed: ${(r.stderr || "").trim().slice(0, 300)}`);

  const bytes = fs.readFileSync(file);
  const signature = fs.readFileSync(file + ".sig", "utf8").trim();
  const comment = verify(bytes, signature, a.pubkey);
  if (!comment.split("\t").includes(`version:${a.version}`)) throw new Error(`the signature does not name version ${a.version}`);
  fs.writeFileSync(file + ".sha256", `${sha256(bytes)}  ${name}\n`);
  const latest = {
    version: a.version, notes, pub_date: new Date().toISOString().replace(/\.\d+Z$/, "Z"),
    platforms: { "windows-x86_64": { signature, url: `${a.url.replace(/\/$/, "")}/${name}` } },
  };
  fs.writeFileSync(path.join(a.out, "latest.json"), JSON.stringify(latest, null, 2) + "\n");
  console.log(`prepared ${name}: ${bytes.length} bytes, SHA-256 ${sha256(bytes)}, signature valid for version ${a.version}`);
}

module.exports = { verify };
if (require.main === module) {
  try { main(); } catch (e) { console.error(`prepare-release: ${e.message}`); process.exit(1); }
}
