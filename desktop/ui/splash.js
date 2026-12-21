// Loading screen logic. Kept in its own file so the window can run under a strict CSP (no inline script).
const inv = (cmd, args) => window.__TAURI__ ? window.__TAURI__.core.invoke(cmd, args) : Promise.reject("no tauri");
window.setStatus = (m) => { document.getElementById("status").textContent = m; };
window.showError = (m) => {
  document.getElementById("bar").style.display = "none";
  document.getElementById("status").textContent = "The analysis engine could not start.";
  const e = document.getElementById("err"); e.textContent = m; e.style.display = "block";
  document.getElementById("actions").style.display = "flex";
};
document.getElementById("retry").onclick = () => {
  document.getElementById("err").style.display = "none";
  document.getElementById("actions").style.display = "none";
  document.getElementById("bar").style.display = "block";
  window.setStatus("Restarting…");
  inv("retry_backend").catch(() => {});
};
document.getElementById("open").onclick = () => inv("open_data_dir").catch(() => {});
// Catch up on anything the shell reported before this script was ready (e.g. an immediate start-up error).
inv("splash_state").then((s) => {
  if (s && s.error) window.showError(s.error);
  else if (s && s.status) window.setStatus(s.status);
}).catch(() => {});
