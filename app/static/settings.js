const $ = (s) => document.querySelector(s);
async function api(path, opt = {}) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opt });
  if (r.status === 401) { location.href = "/login.html"; throw new Error("sign in"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.status === 204 ? null : r.json();
}
async function claudeStatus() {
  try {
    const s = await api("/api/claude/status");
    $("#keyMsg").textContent = s.personal ? "Your own key is saved." : s.configured ? "Using the shared key." : "No key set. Everything still works by hand.";
  } catch (e) {}
}
$("#keySave").onclick = async () => {
  try { await api("/api/claude/key", { method: "PUT", body: JSON.stringify({ key: $("#keyIn").value.trim() }) }); $("#keyIn").value = ""; claudeStatus(); }
  catch (e) { $("#keyMsg").textContent = e.message; }
};
$("#keyDel").onclick = async () => { await api("/api/claude/key", { method: "DELETE" }); claudeStatus(); };
$("#logout").onclick = async () => { await fetch("/api/auth/logout", { method: "POST" }); location.href = "/login.html"; };
fetch("/api/auth/state").then((r) => r.json()).then((s) => {
  if (!s.signed_in) { location.href = "/login.html"; return; }
  if (s.user && s.user.role === "admin") $("#adminLink").hidden = false;
}).catch(() => {});
claudeStatus();
