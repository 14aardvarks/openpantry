import { startScan, stopScan, scanPhoto } from "/static/scan.js?v=2";
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
async function api(p, o = {}) {
  const r = await fetch(p, { headers: { "Content-Type": "application/json" }, ...o });
  if (r.status === 401) { location.href = "/login.html"; throw new Error("sign in"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.status === 204 ? null : r.json();
}
let pantry = [], rs = [], cur = { id: null, items: [] }, filter = "all", query = "", sortBy = "name";

// ---- cards ----
const photo = (r) => (r.mealie_id ? `/api/mealie/image/${encodeURIComponent(r.id)}?v=${encodeURIComponent(r.mealie_image || "")}` : "");
function stats(r) {
  const total = (r.items || []).filter((i) => !i.skip).length, bad = (r.problems || []).length;
  return { total, bad, ok: Math.max(0, total - bad) };
}
function badge(r) {
  const s = stats(r);
  if (!s.total) return '<span class="pill grey">No Ingredients</span>';
  if (s.bad) return `<span class="pill amber">${s.bad} To Match</span>`;
  return r.sync_state === "synced" ? '<span class="pill green">Synced</span>' : '<span class="pill blue">Ready</span>';
}
function card(r) {
  const s = stats(r), ps = r.per_serving || {}, im = photo(r);
  const mac = ps.energy != null ? `${Math.round(ps.energy)} kcal${ps.protein != null ? " · " + Math.round(ps.protein) + " g protein" : ""} per serving` : "";
  const pct = s.total ? Math.round((s.ok / s.total) * 100) : 0;
  return `<article class="card" data-id="${esc(r.id)}" tabindex="0">
    <div class="thumb"><span class="ph">${esc((r.name || "?").slice(0, 1).toUpperCase())}</span>${im ? `<img loading="lazy" src="${im}" alt="" onerror="this.remove()">` : ""}</div>
    <div class="cbody"><h3>${esc(r.name)}</h3><div class="meta">${badge(r)}<span class="mac">${esc(mac)}</span></div>
    <div class="bar2"><i style="width:${pct}%"></i></div><small>${s.ok} of ${s.total} ingredients matched</small></div></article>`;
}
function drawCards() {
  const q = query.trim().toLowerCase();
  const ok = (r) => filter === "all" || (filter === "need" ? r.problems.length > 0 : filter === "synced" ? r.sync_state === "synced" && !r.problems.length : r.problems.length === 0 && r.items.length > 0);
  const by = { name: (a, b) => (a.name || "").localeCompare(b.name || ""), need: (a, b) => b.problems.length - a.problems.length || (a.name || "").localeCompare(b.name || ""),
    new: (a, b) => String(b.created_at || "").localeCompare(String(a.created_at || "")) };
  const list = rs.filter((r) => (!q || (r.name || "").toLowerCase().includes(q)) && ok(r)).sort(by[sortBy] || by.name);
  $("#cards").innerHTML = list.map(card).join("") || `<div class="empty">${rs.length ? "No recipes match." : "No recipes yet. Add one in Mealie and it appears here within a few minutes, or press Sync Now."}</div>`;
}
async function refresh() {
  try {
    pantry = await api("/api/ingredients");
    rs = await api("/api/recipes");
    drawCards();
  } catch (e) {
    $("#cards").innerHTML = `<div class="empty warn">Could not load recipes: ${esc(e.message)}</div>`;
  }
}
$("#cards").addEventListener("click", (e) => { const c = e.target.closest(".card"); if (c) openPanel(rs.find((r) => r.id === c.dataset.id)); });
$("#cards").addEventListener("keydown", (e) => { if (e.key === "Enter") { const c = e.target.closest(".card"); if (c) openPanel(rs.find((r) => r.id === c.dataset.id)); } });
$("#sort").addEventListener("change", (e) => { sortBy = e.target.value; drawCards(); });
$("#q").addEventListener("input", (e) => { query = e.target.value; drawCards(); });
$("#chips").addEventListener("click", (e) => {
  const b = e.target.closest("button"); if (!b) return;
  filter = b.dataset.f; document.querySelectorAll("#chips button").forEach((x) => x.classList.toggle("on", x === b)); drawCards();
});

// ---- scan a barcode for one ingredient line ----
async function useCode(n, code) {
  const set = (o) => { cur.items[n] = { ...cur.items[n], _found: null, _msg: "", _warn: false, ...o }; draw(); };
  set({ _msg: "Looking up " + code + "..." });
  try {
    const r = await api("/api/lookup/" + encodeURIComponent(code));
    if (r.mine) { if (!pantry.some((p) => p.id === r.mine.id)) pantry.push(r.mine); set({ ingredient_id: r.mine.id, general: null, _msg: "Matched to " + r.mine.name + "." }); touch(); }
    else set({ _found: r.candidate });
  } catch (err) { set({ _msg: err.message, _warn: true }); }
}
async function scanLine(n, how) {
  try {
    if (how === "photo") {
      const inp = document.createElement("input"); inp.type = "file"; inp.accept = "image/*"; inp.setAttribute("capture", "environment");
      inp.onchange = async () => { const f = inp.files[0]; if (!f) return; try { await useCode(n, await scanPhoto(f)); } catch (e) { cur.items[n] = { ...cur.items[n], _msg: e.message, _warn: true }; draw(); } };
      inp.click(); return;
    }
    await startScan((code) => useCode(n, code));
  } catch (e) { cur.items[n] = { ...cur.items[n], _msg: e.message, _warn: true }; draw(); }
}
$("#camClose").onclick = stopScan;

// ---- editor ----
function found(it) {
  const m = it._msg ? `<div class="${it._warn ? "warn" : "note"}">${esc(it._msg)}</div>` : "";
  const c = it._found;
  if (!c) return m;
  const src = { openfoodfacts: "Open Food Facts", usda: "USDA" }[c.source] || c.source;
  return m + `<div class="foundbox"><b>${esc(c.name)}${c.brand ? " (" + esc(c.brand) + ")" : ""}</b> <small>from ${esc(src)}. Not in your pantry yet.</small>
    <div><button type="button" data-act="addfound" class="mini">Add To Pantry And Use</button></div></div>`;
}
const guess = (t) => String(t || "").replace(/,.*$/, "").replace(/^[\d\s./\u00bc-\u00be-]+/, "").replace(/^(tsp|tbsp|teaspoons?|tablespoons?|cups?|g|grams?|oz|ounces?|lbs?|pounds?|ml|cans?|cloves?)\b\s*/i, "").replace(/\b(medium|large|small|fresh|chopped|diced|minced|sliced)\b/gi, "").trim();
const UNITS = ["g", "oz", "lb", "ml", "tsp", "tbsp", "cup", "each"];
function convNote(it, qv, qu, basis) {
  if (it.skip || qv === "" || qv == null || !(it.ingredient_id || it.general)) return "";
  if (it.amount == null) return qu === basis ? "" : `No conversion from ${qu} for this food. Use ${basis}, or add a serving size to the ingredient.`;
  return qu === basis ? "" : `= ${Math.round(it.amount * 10) / 10} ${basis}`;
}
function itemRow(it, n) {
  const opts = '<option value="">Not Matched</option>' + pantry.map((p) => `<option value="${esc(p.id)}"${p.id === it.ingredient_id ? " selected" : ""}>${esc(p.name)}${p.brand ? " (" + esc(p.brand) + ")" : ""}</option>`).join("");
  const matched = (it.ingredient_id || it.general) && it.amount != null;
  const basis = (pantry.find((p) => p.id === it.ingredient_id) || {}).basis_unit || (it.general || {}).basis_unit || it.unit || "g";
  const qv = it.entered_qty ?? it.qty ?? it.amount ?? "", qu = it.entered_unit || it.qunit || basis;
  const uopts = UNITS.map((u) => `<option value="${u}"${u === qu ? " selected" : ""}>${u}</option>`).join("");
  const st = it.skip ? "skip" : matched ? "ok" : "";
  const gen = it.general ? `<small class="gen">General food: ${esc(it.general.name)}</small>` : "";
  return `<div class="item line ${st}" data-n="${n}">
    <input class="ltext" data-f="text" value="${esc(it.text)}" placeholder="Line from the recipe">
    <div class="lrow"><select data-f="ingredient_id">${opts}</select>
      <input data-f="amount" type="number" step="any" min="0" value="${qv}" placeholder="Amount">
      <select data-f="qunit" class="unit">${uopts}</select>
      <button type="button" data-act="scan" class="mini">Scan</button>
      <label class="skipl"><input type="checkbox" data-f="skip"${it.skip ? " checked" : ""}> Skip</label>
      <details class="more"${!it.skip && !it.ingredient_id && !it.general ? " open" : ""}><summary>More</summary><div class="mbody">
        <div class="lgs"><input data-f="gsearch" placeholder="Search basic foods, such as olive oil" value="${esc(it.gq ?? (it.ingredient_id || it.general || it.skip ? "" : guess(it.text)))}"><button type="button" data-act="gs" class="mini">Search</button></div>
        <div class="lbtn"><button type="button" data-act="photo" class="mini">Photo Of Barcode</button><button type="button" data-act="rm" class="mini">Remove Line</button></div>
      </div></details></div>
    <small class="conv" data-r="conv">${convNote(it, qv, qu, basis)}</small>
    <div data-r="gres">${found(it)}</div>${gen}</div>`;
}
function draw() {
  $("#eTitle").textContent = cur.id ? cur.name || "Edit Recipe" : "New Recipe";
  const im = cur.id ? photo(cur) : "";
  $("#banner").hidden = !im; $("#banner").innerHTML = im ? `<img src="${im}" alt="" onerror="this.parentNode.hidden=true">` : "";
  $("[name=name]").value = cur.name || ""; $("[name=servings]").value = cur.servings || 1; $("[name=cooked]").value = cur.cooked_weight_g || "";
  $("#items").innerHTML = cur.items.map(itemRow).join("");
  drawTotals();
}
function drawTotals() {
  const t = cur.per_serving, p = cur.problems || [];
  const chip = (label, v, u) => (v != null ? `<div class="stat"><b>${Math.round(v * 10) / 10}${u}</b>${label}</div>` : "");
  $("#totals").innerHTML = t ? chip("Calories", t.energy, "") + chip("Protein", t.protein, " g") + chip("Carbs", t.carbohydrate, " g") + chip("Fat", t.fat, " g") +
    `<div class="stat"><b>${p.length ? p.length + " left" : "All matched"}</b>per serving</div>` : "";
}
function readForm() {
  const rows = [...document.querySelectorAll(".item")].map((el, n) => {
    const base = cur.items[n] || {};
    return { text: el.querySelector("[data-f=text]").value, key: base.key || null, skip: el.querySelector("[data-f=skip]").checked, ingredient_id: el.querySelector("[data-f=ingredient_id]").value || null,
      general: el.querySelector("[data-f=ingredient_id]").value ? null : base.general || null,
      amount: null, qty: el.querySelector("[data-f=amount]").value === "" ? null : Number(el.querySelector("[data-f=amount]").value), qunit: el.querySelector("[data-f=qunit]").value };
  });
  return { name: $("[name=name]").value, servings: Number($("[name=servings]").value) || 1, cooked_weight_g: Number($("[name=cooked]").value) || null, source: cur.source || null, mealie_slug: cur.mealie_slug || null, items: rows };
}
// ---- autosave ----
let saveT = null, saving = false, again = false;
function touch() {
  if (!$("[name=name]").value.trim()) return;
  clearTimeout(saveT); $("#rMsg").textContent = "Unsaved changes..."; saveT = setTimeout(autosave, 1200);
}
async function autosave() {
  clearTimeout(saveT); saveT = null;
  if (saving) { again = true; return; }
  const body = JSON.stringify(readForm());
  saving = true; $("#rMsg").textContent = "Saving...";
  try {
    const res = cur.id ? await api("/api/recipes/" + cur.id, { method: "PUT", body }) : await api("/api/recipes", { method: "POST", body });
    const keep = cur.items;
    cur = { ...res, items: res.items.map((x, i) => ({ ...x, _found: (keep[i] || {})._found, _msg: (keep[i] || {})._msg, _warn: (keep[i] || {})._warn })) };
    document.querySelectorAll(".item").forEach((el, i) => {
      const it = cur.items[i]; if (!it) return;
      const matched = (it.ingredient_id || it.general) && it.amount != null;
      el.classList.toggle("skip", !!it.skip); el.classList.toggle("ok", !it.skip && !!matched);
      const cv = el.querySelector("[data-r=conv]");
      if (cv) cv.textContent = convNote(it, it.entered_qty ?? "", it.entered_unit || it.unit, it.unit);
    });
    $("#eTitle").textContent = cur.name || "Edit Recipe";
    drawTotals();
    const p = res.publish;
    $("#rMsg").innerHTML = "Saved. " + (!p ? "" : p.status === "published" ? `Published to OpenNutrition (${esc(p.action)}).` : `<span class="warn">${esc(p.note)}</span>`);
  } catch (err) { $("#rMsg").innerHTML = `<div class="warn">Not saved yet: ${esc(err.message)}</div>`; }
  saving = false;
  if (again) { again = false; touch(); }
}
async function flush() { if (saveT) await autosave(); while (saving) await new Promise((r) => setTimeout(r, 100)); }
function openPanel(r) { cur = r || { id: null, items: [] }; $("#rMsg").textContent = ""; $("#panel").hidden = false; document.body.classList.add("noscroll"); draw(); }
async function closePanel() { await flush(); $("#panel").hidden = true; document.body.classList.remove("noscroll"); await refresh(); }
$("#closeP").onclick = closePanel;
$("#panel").addEventListener("click", (e) => { if (e.target.id === "panel") closePanel(); });
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !$("#panel").hidden) closePanel(); });
$("#newR").onclick = () => openPanel(null);
$("#addItem").onclick = () => { cur = { ...cur, ...readForm() }; cur.items.push({ text: "" }); draw(); };
$("#items").addEventListener("click", async (e) => {
  const el = e.target.closest(".item"), act = e.target.dataset.act; if (!el || !act) return;
  const n = Number(el.dataset.n); cur = { ...cur, ...readForm(), items: readForm().items.map((x, i) => ({ ...x, general: i === n ? null : (cur.items[i] || {}).general || null, _found: (cur.items[i] || {})._found || null })) };
  if (act === "rm") { cur.items.splice(n, 1); draw(); touch(); return; }
  if (act === "scan" || act === "photo") return scanLine(n, act);
  if (act === "addfound") {
    const c = cur.items[n]._found;
    try {
      const made = await api("/api/ingredients", { method: "POST", body: JSON.stringify({ ...c, verified: false, source: c.source || "scan" }) });
      pantry.push(made); pantry.sort((a, b) => a.name.localeCompare(b.name));
      cur.items[n] = { ...cur.items[n], ingredient_id: made.id, general: null, _found: null, _msg: "Added to your pantry as a draft. Check the numbers in Your Ingredients." };
    } catch (err) { cur.items[n] = { ...cur.items[n], _msg: err.message, _warn: true }; }
    draw(); touch(); return;
  }
  const q = el.querySelector("[data-f=gsearch]").value, box = el.querySelector("[data-r=gres]");
  try {
    const found = await api("/api/foods/search?q=" + encodeURIComponent(q));
    box.innerHTML = found.map((f, i) => `<div><a href="#" data-g="${i}">${esc(f.name)}${f.brand ? " (" + esc(f.brand) + ")" : ""}</a> <small>${esc(f.source)}</small> <a href="#" data-p="${i}" class="mini">Add To Pantry</a></div>`).join("") || "<small>Nothing found.</small>";
    box.onclick = async (ev) => {
      const pa = ev.target.closest("a[data-p]");
      if (pa) {
        ev.preventDefault(); const f = found[pa.dataset.p];
        try {
          const made = await api("/api/ingredients", { method: "POST", body: JSON.stringify({ name: f.name, brand: f.brand || null, basis_unit: "g", entered_per: "100", values: f.nutrients || {}, source: "opennutrition", verified: false }) });
          pantry.push(made); pantry.sort((x, y) => x.name.localeCompare(y.name));
          cur.items[n] = { ...cur.items[n], ingredient_id: made.id, general: null, _msg: "Added to your pantry as a draft." }; draw(); touch();
        } catch (err) { box.innerHTML = `<div class="warn">${esc(err.message)}</div>`; }
        return;
      }
      const a = ev.target.closest("a[data-g]"); if (!a) return; ev.preventDefault(); const f = found[a.dataset.g];
      cur.items[n] = { ...cur.items[n], ingredient_id: null, general: { food_id: f.food_id, name: f.name, nutrients: f.nutrients, basis_unit: f.basis_unit, servings: f.servings } }; draw(); touch(); };
  } catch (err) { box.innerHTML = `<div class="warn">${esc(err.message)}</div>`; }
});
$("#rf").addEventListener("input", (e) => { if (e.target.dataset.f !== "gsearch") touch(); });
$("#rf").addEventListener("change", (e) => { if (e.target.dataset.f !== "gsearch") touch(); });
$("#items").addEventListener("change", (e) => { if (e.target.dataset.f === "skip") e.target.closest(".item").classList.toggle("skip", e.target.checked); });
$("#rf").addEventListener("submit", async (e) => {
  e.preventDefault(); clearTimeout(saveT); saveT = null;
  try {
    const body = JSON.stringify(readForm());
    cur = cur.id ? await api("/api/recipes/" + cur.id, { method: "PUT", body }) : await api("/api/recipes", { method: "POST", body });
    const p = cur.publish;
    draw();
    $("#rMsg").innerHTML = "Saved. " + (!p ? "" : p.status === "published" ? `Published to OpenNutrition (${esc(p.action)}).` : `<span class="warn">${esc(p.note)}</span>`);
  } catch (err) { $("#rMsg").innerHTML = `<div class="warn">${esc(err.message)}</div>`; }
});
$("#del").onclick = async () => { if (!cur.id || !confirm("Delete this recipe here? OpenNutrition and Mealie are not touched.")) return; await api("/api/recipes/" + cur.id, { method: "DELETE" }); closePanel(); };
$("#pGo").onclick = async () => {
  if (!cur.id) { $("#rMsg").textContent = "Save it first."; return; }
  try {
    const r = await api(`/api/recipes/${cur.id}/publish`, { method: "POST", body: JSON.stringify({ dry_run: false }) });
    $("#rMsg").innerHTML = r.problems.length ? r.problems.map((x) => `<div class="warn">${esc(x)}</div>`).join("") : `<b>Published (${esc(r.action)}).</b>`;
  } catch (err) { $("#rMsg").innerHTML = `<div class="warn">${esc(err.message)}</div>`; }
};

// ---- sync ----
$("#sGo").onclick = async () => {
  $("#sMsg").textContent = "Syncing with Mealie...";
  try {
    const r = await api("/api/mealie/sync", { method: "POST", body: JSON.stringify({ dry_run: false, publish: true }) });
    $("#sMsg").textContent = "Done. " + (Object.entries(r.counts).map(([k, v]) => `${v} ${k}`).join(", ") || "Nothing to do.");
    await refresh();
  } catch (e) { $("#sMsg").innerHTML = `<span class="warn">${esc(e.message)}</span>`; }
  setTimeout(() => { $("#sMsg").textContent = ""; }, 8000);
};
refresh();
setInterval(() => { if ($("#panel").hidden) refresh().catch(() => {}); }, 60000);
