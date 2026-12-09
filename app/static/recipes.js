const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
async function api(p, o = {}) {
  const r = await fetch(p, { headers: { "Content-Type": "application/json" }, ...o });
  if (r.status === 401) { location.href = "/login.html"; throw new Error("sign in"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.status === 204 ? null : r.json();
}
let pantry = [], cur = { id: null, items: [] };

function itemRow(it, n) {
  const opts = '<option value="">General Food Or Unmatched</option>' + pantry.map((p) => `<option value="${esc(p.id)}"${p.id === it.ingredient_id ? " selected" : ""}>${esc(p.name)}${p.brand ? " (" + esc(p.brand) + ")" : ""}</option>`).join("");
  const gen = it.general ? `<small>General: ${esc(it.general.name)}</small>` : "";
  return `<div class="item" data-n="${n}"${it.skip ? ' style="opacity:.55"' : ""}><input data-f="text" value="${esc(it.text)}" placeholder="Line from the recipe">
    <select data-f="ingredient_id">${opts}</select>
    <div class="row"><input data-f="amount" type="number" step="any" min="0" value="${it.amount ?? ""}" placeholder="Amount (g or ml)">
    <input data-f="gsearch" placeholder="Search a general food"><button type="button" data-act="gs" class="btn ghost">Find</button><button type="button" data-act="rm" class="btn ghost">Remove</button>
    <label><input type="checkbox" data-f="skip"${it.skip ? " checked" : ""}> Skip (ignore this line)</label></div>
    <div data-r="gres"></div>${gen}</div>`;
}
function draw() {
  $("#eTitle").textContent = cur.id ? "Edit Recipe" : "New Recipe";
  $("[name=name]").value = cur.name || ""; $("[name=servings]").value = cur.servings || 1; $("[name=cooked]").value = cur.cooked_weight_g || "";
  $("#items").innerHTML = cur.items.map(itemRow).join("");
  const t = cur.per_serving, p = cur.problems || [];
  $("#totals").innerHTML = t ? `<div>Per serving: ${["energy", "protein", "carbohydrate", "fat", "fibre", "sodium"].filter((k) => t[k] != null).map((k) => `${k} ${t[k]}`).join(" · ")}</div>` +
    (cur.per_100_cooked ? `<div>Per 100 g cooked: protein ${cur.per_100_cooked.protein ?? "?"}, energy ${cur.per_100_cooked.energy ?? "?"}</div>` : "") +
    p.map((x) => `<div class="warn">${esc(x.item)}: ${esc(x.problem)}</div>`).join("") : "";
}
function readForm() {
  const rows = [...document.querySelectorAll(".item")].map((el, n) => {
    const base = cur.items[n] || {};
    return { text: el.querySelector("[data-f=text]").value, key: base.key || null, skip: el.querySelector("[data-f=skip]").checked, ingredient_id: el.querySelector("[data-f=ingredient_id]").value || null,
      general: el.querySelector("[data-f=ingredient_id]").value ? null : base.general || null,
      amount: el.querySelector("[data-f=amount]").value === "" ? null : Number(el.querySelector("[data-f=amount]").value) };
  });
  return { name: $("[name=name]").value, servings: Number($("[name=servings]").value) || 1, cooked_weight_g: Number($("[name=cooked]").value) || null, source: cur.source || null, mealie_slug: cur.mealie_slug || null, items: rows };
}
async function refresh() {
  pantry = await api("/api/ingredients");
  const rs = await api("/api/recipes");
  $("#rlist").innerHTML = rs.map((r) => `<div><a href="#" data-id="${esc(r.id)}">${esc(r.name)}</a> <small>${r.problems.length ? r.problems.length + " to fix" : "ready"}${r.sync_state ? " · " + esc(r.sync_state) : ""}</small></div>`).join("") || "<small>No recipes yet.</small>";
  window._rs = rs;
}
$("#rlist").addEventListener("click", (e) => { const a = e.target.closest("a[data-id]"); if (!a) return; e.preventDefault(); cur = window._rs.find((r) => r.id === a.dataset.id); draw(); });
$("#newR").onclick = () => { cur = { id: null, items: [] }; draw(); };
$("#addItem").onclick = () => { cur = { ...cur, ...readForm() }; cur.items.push({ text: "" }); draw(); };
$("#items").addEventListener("click", async (e) => {
  const el = e.target.closest(".item"), act = e.target.dataset.act; if (!el || !act) return;
  const n = Number(el.dataset.n); cur = { ...cur, ...readForm(), items: readForm().items.map((x, i) => ({ ...x, general: i === n ? null : (cur.items[i] || {}).general || null })) };
  if (act === "rm") { cur.items.splice(n, 1); draw(); return; }
  const q = el.querySelector("[data-f=gsearch]").value, box = el.querySelector("[data-r=gres]");
  try {
    const rs = await api("/api/foods/search?q=" + encodeURIComponent(q));
    box.innerHTML = rs.map((f, i) => `<div><a href="#" data-g="${i}">${esc(f.name)}${f.brand ? " (" + esc(f.brand) + ")" : ""}</a> <small>${esc(f.source)}</small></div>`).join("") || "<small>Nothing found.</small>";
    box.onclick = (ev) => { const a = ev.target.closest("a[data-g]"); if (!a) return; ev.preventDefault(); const f = rs[a.dataset.g];
      cur.items[n] = { ...cur.items[n], ingredient_id: null, general: { food_id: f.food_id, name: f.name, nutrients: f.nutrients } }; draw(); };
  } catch (err) { box.innerHTML = `<div class="warn">${esc(err.message)}</div>`; }
});
$("#items").addEventListener("change", (e) => { if (e.target.dataset.f === "skip") e.target.closest(".item").style.opacity = e.target.checked ? ".55" : "1"; });
$("#rf").addEventListener("submit", async (e) => {
  e.preventDefault();
  try {
    const body = JSON.stringify(readForm());
    cur = cur.id ? await api("/api/recipes/" + cur.id, { method: "PUT", body }) : await api("/api/recipes", { method: "POST", body });
    const p = cur.publish;
    await refresh(); draw();
    $("#rMsg").innerHTML = "Saved. " + (!p ? "" : p.status === "published" ? `Published to OpenNutrition (${esc(p.action)}).` : `<span class="warn">${esc(p.note)}</span>`);
  } catch (err) { $("#rMsg").innerHTML = `<div class="warn">${esc(err.message)}</div>`; }
});
$("#del").onclick = async () => { if (!cur.id || !confirm("Delete this recipe here? OpenNutrition is not touched.")) return; await api("/api/recipes/" + cur.id, { method: "DELETE" }); cur = { id: null, items: [] }; await refresh(); draw(); };
async function pub(dry) {
  if (!cur.id) { $("#rMsg").textContent = "Save it first."; return; }
  try {
    const r = await api(`/api/recipes/${cur.id}/publish`, { method: "POST", body: JSON.stringify({ dry_run: dry }) });
    $("#rMsg").innerHTML = r.problems.length ? r.problems.map((p) => `<div class="warn">${esc(p)}</div>`).join("") :
      (dry ? `<b>Preview, nothing written.</b> Would ${esc(r.action)} this recipe with ${r.items} items.` : `<b>Published (${esc(r.action)}).</b>`);
  } catch (err) { $("#rMsg").innerHTML = `<div class="warn">${esc(err.message)}</div>`; }
}
$("#pPrev").onclick = () => pub(true);
$("#pGo").onclick = () => { if (confirm("Write this recipe into OpenNutrition?")) pub(false); };
$("#mSel").addEventListener("focus", async () => {
  if ($("#mSel").options.length > 1) return;
  try { (await api("/api/mealie/recipes")).forEach((r) => $("#mSel").add(new Option(r.name, r.slug))); } catch (e) { $("#mMsg").textContent = e.message; }
});
$("#mGo").onclick = async () => {
  if (!$("#mSel").value) return;
  try { cur = { id: null, ...(await api("/api/mealie/import/" + $("#mSel").value, { method: "POST" })) }; draw(); $("#mMsg").textContent = "Imported as a draft. Fix any lines marked, then Save."; }
  catch (e) { $("#mMsg").textContent = e.message; }
};
async function runSync(dry) {
  $("#sMsg").textContent = dry ? "Checking..." : "Syncing...";
  try {
    const r = await api("/api/mealie/sync", { method: "POST", body: JSON.stringify({ dry_run: dry, publish: true }) });
    const c = Object.entries(r.counts).map(([k, v]) => `${v} ${esc(k)}`).join(", ") || "nothing to do";
    $("#sMsg").innerHTML = `<b>${dry ? "Preview, nothing written." : "Done."}</b> ${c}` +
      r.results.filter((x) => x.did.length || x.note).map((x) => `<div>${esc(x.name)}: ${esc(x.state)}${x.did.length ? " (" + esc(x.did.join(", ")) + ")" : ""}${x.note ? " " + esc(x.note) : ""}</div>`).join("");
    if (!dry) { await refresh(); draw(); }
  } catch (e) { $("#sMsg").innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
}
$("#sPrev").onclick = () => runSync(true);
$("#sGo").onclick = () => runSync(false);
refresh().then(draw);
