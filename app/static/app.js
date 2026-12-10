import { startScan, stopScan, scanPhoto } from "/static/scan.js?v=2";
const NUT = [
  ["energy", "Energy (kcal)"], ["protein", "Protein (g)"], ["carbohydrate", "Carbs (g)"], ["sugars", "Sugars (g)"],
  ["fibre", "Fibre (g)"], ["fat", "Fat (g)"], ["saturated_fat", "Saturated Fat (g)"], ["sodium", "Sodium (mg)"],
];
const NUT2 = [
  ["trans_fat", "Trans Fat (g)"], ["cholesterol", "Cholesterol (mg)"], ["added_sugars", "Added Sugars (g)"], ["potassium", "Potassium (mg)"],
  ["calcium", "Calcium (mg)"], ["iron", "Iron (mg)"], ["magnesium", "Magnesium (mg)"], ["zinc", "Zinc (mg)"], ["phosphorus", "Phosphorus (mg)"],
  ["vitamin_a", "Vitamin A (mcg)"], ["vitamin_c", "Vitamin C (mg)"], ["vitamin_d", "Vitamin D (mcg)"], ["vitamin_b6", "Vitamin B6 (mg)"],
  ["vitamin_b12", "Vitamin B12 (mcg)"], ["thiamin", "Thiamin (mg)"], ["riboflavin", "Riboflavin (mg)"], ["niacin", "Niacin (mg)"],
  ["folate", "Folate (mcg)"], ["pantothenic_acid", "Pantothenic Acid (mg)"],
];
const ALLN = [...NUT, ...NUT2];
const $ = (s) => document.querySelector(s);
const f = $("#f");
let editing = null;

$("#nut").innerHTML = NUT.map(([k, l]) => `<label>${l}<input name="n_${k}" type="number" step="any" min="0"></label>`).join("");
$("#nut2").innerHTML = NUT2.map(([k, l]) => `<label>${l}<input name="n_${k}" type="number" step="any" min="0"></label>`).join("");

// Whole numbers for calories and sodium, one decimal for everything else.
function rnd(k, v) {
  if (v == null || v === "") return "";
  const n = Number(v); if (!isFinite(n)) return "";
  if (k === "energy" || k === "sodium") return String(Math.round(n));
  if (NUT2.some(([x]) => x === k) && n < 10) return String(Math.round(n * 100) / 100);
  return String(Math.round(n * 10) / 10);
}

function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

function payload() {
  const v = {};
  for (const [k] of ALLN) {
    const x = f.elements["n_" + k].value;
    v[k] = x === "" ? null : Number(x);
  }
  const size = f.serving_size.value;
  return {
    name: f.elements["name"].value, brand: f.brand.value || null, barcode: f.barcode.value || null,
    serving_label: f.serving_label.value || null, serving_size: size ? Number(size) : null,
    basis_unit: f.basis_unit.value, entered_per: f.entered_per.value, values: v,
    source: "manual", verified: f.verified.checked,
  };
}

async function api(path, opt) {
  const r = await fetch(path, { headers: { "Content-Type": "application/json" }, ...opt });
  if (r.status === 401) { location.href = "/login.html"; }
  if (!r.ok) { const e = new Error((await r.json().catch(() => ({}))).detail || r.statusText); e.status = r.status; throw e; }
  return r.status === 204 ? null : r.json();
}

let timer;
function schedulePreview() { clearTimeout(timer); timer = setTimeout(preview, 250); }
async function preview() {
  const p = payload(), box = $("#preview");
  if (!Object.values(p.values).some((x) => x !== null)) { box.textContent = ""; return; }
  try {
    const r = await api("/api/preview", { method: "POST", body: JSON.stringify({ serving_size: p.serving_size, entered_per: p.entered_per, values: p.values }) });
    box.innerHTML = r.warnings.length ? r.warnings.map((w) => `<div class="warn">${esc(w.message)}</div>`).join("") : '<div class="ok">Nothing looks off.</div>';
  } catch (e) { box.innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
}
f.addEventListener("input", schedulePreview);

f.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const m = $("#msg");
  try {
    const r = await api(editing ? `/api/ingredients/${editing}` : "/api/ingredients", { method: editing ? "PUT" : "POST", body: JSON.stringify(payload()) });
    m.innerHTML = `<span class="ok">Saved ${esc(r.name)}.</span>`;
    clearForm(); load(); closeSheet();
  } catch (e) { m.innerHTML = `<span class="warn">${esc(e.message)}</span>`; }
});

const VIEWS = ["vOptions", "vType", "vBasic", "vDescribe"];
function openSheet() { $("#sheet").hidden = false; document.body.style.overflow = "hidden"; }
function closeSheet() { $("#sheet").hidden = true; document.body.style.overflow = ""; stopScan(); }
function show(v) {
  openSheet();
  VIEWS.forEach((id) => { $("#" + id).hidden = id !== v; });
  f.hidden = v !== "form"; $("#backOpts").hidden = v === "vOptions"; $("#delIng").hidden = !editing;
  if (v === "vOptions") { $("#formTitle").textContent = "Add Ingredient"; say(""); }
}
function clearForm() {
  f.reset(); editing = null; $("#formTitle").textContent = "Add Ingredient"; $("#preview").textContent = "";
}
$("#clearBtn").onclick = () => { clearForm(); $("#msg").textContent = ""; show("vOptions"); };
$("#addBtn").onclick = () => { clearForm(); show("vOptions"); };
$("#scanTop").onclick = () => { clearForm(); show("vOptions"); $("#scanBtn").click(); };
$("#sheetClose").onclick = closeSheet;
$("#delIng").onclick = async () => {
  if (!editing) return;
  const name = f.elements["name"].value || "this ingredient";
  if (!confirm(`Delete ${name}? Recipes that use it will need a new match. This cannot be undone.`)) return;
  try { await api("/api/ingredients/" + editing, { method: "DELETE" }); closeSheet(); clearForm(); load(); }
  catch (e) { $("#msg").innerHTML = `<span class="warn">${esc(e.message)}</span>`; }
};
$("#backOpts").onclick = () => show("vOptions");
$("#typeOpen").onclick = () => { show("vType"); $("#typed").focus(); };
$("#basicOpen").onclick = () => { show("vBasic"); $("#bfQ").focus(); };
$("#descOpen").onclick = () => show("vDescribe");
$("#handBtn").onclick = () => { clearForm(); show("form"); f.elements["name"].focus(); };

function per(r) {
  const n = r.nutrients || {}, size = Number(r.serving_size) || 100, k = size / 100;
  const v = (key, d) => (n[key] == null ? "?" : String(d ? Math.round(n[key] * k * 10) / 10 : Math.round(n[key] * k)));
  const label = r.serving_label || `${size} ${r.basis_unit}`;
  return `Per ${esc(label)}: ${v("energy")} kcal · P ${v("protein", 1)} · C ${v("carbohydrate", 1)} · F ${v("fat", 1)}`;
}
async function load() {
  const rows = await api("/api/ingredients?q=" + encodeURIComponent($("#q").value));
  $("#list").innerHTML = rows.map((r) => {
    const n = r.nutrients;
    return `<div class="srow"><div class="sdel">Delete</div><div class="item" data-id="${esc(r.id)}" data-name="${esc(r.name)}"><b>${esc(r.name)}</b><span class="tag ${r.status}">${r.status}</span>` +
      `<small>${esc(r.brand || "")} ${r.barcodes[0] ? "· " + esc(r.barcodes[0]) : ""}</small>` +
      `<small>${per(r)}</small></div></div>`;
  }).join("") || "<small>Nothing Saved Yet.</small>";
}
$("#q").addEventListener("input", load);

// Swipe a pantry row left to delete it.
{
  let el = null, x0 = 0, y0 = 0, dx = 0, lock = null;
  const L = $("#list");
  L.addEventListener("touchstart", (e) => {
    el = e.target.closest(".item"); if (!el) return;
    x0 = e.touches[0].clientX; y0 = e.touches[0].clientY; dx = 0; lock = null; el.style.transition = "none";
  }, { passive: true });
  L.addEventListener("touchmove", (e) => {
    if (!el) return;
    const mx = e.touches[0].clientX - x0, my = e.touches[0].clientY - y0;
    if (!lock && (Math.abs(mx) > 8 || Math.abs(my) > 8)) lock = Math.abs(mx) > Math.abs(my) ? "x" : "y";
    if (lock !== "x") return;
    dx = Math.min(0, mx); el.style.transform = `translateX(${dx}px)`;
  }, { passive: true });
  L.addEventListener("touchend", async () => {
    if (!el) return;
    const it = el; el = null; it.style.transition = "transform .2s";
    if (lock === "x" && dx < -90) {
      it.dataset.swiped = "1"; setTimeout(() => delete it.dataset.swiped, 400);
      it.style.transform = "translateX(-100%)";
      const name = it.dataset.name || "this ingredient";
      if (!confirm(`Delete ${name}? Recipes that use it will need a new match. This cannot be undone.`)) { it.style.transform = ""; return; }
      try { await api("/api/ingredients/" + it.dataset.id, { method: "DELETE" }); load(); }
      catch (e) { it.style.transform = ""; $("#msg").innerHTML = `<span class="warn">${esc(e.message)}</span>`; }
    } else { if (lock === "x") { it.dataset.swiped = "1"; setTimeout(() => delete it.dataset.swiped, 400); } it.style.transform = ""; }
  });
}

function fillForm(r, per) {
  f.elements["name"].value = r.name || ""; f.brand.value = r.brand || ""; f.barcode.value = r.barcode || (r.barcodes && r.barcodes[0]) || "";
  // The form always shows what the label says, per serving. Anything stored or looked up per 100 is scaled to the serving here.
  let size = Number(r.serving_size) || null, factor = 1;
  if (per === "100") { if (size) factor = size / 100; else size = 100; }
  f.serving_size.value = size ?? ""; f.basis_unit.value = r.basis_unit || "g";
  f.serving_label.value = r.serving_label || (per === "100" && !r.serving_size ? "100 " + (r.basis_unit || "g") : "");
  const vals = r.values || r.nutrients || {};
  for (const [k] of ALLN) f.elements["n_" + k].value = rnd(k, vals[k] == null ? null : vals[k] * factor);
  $("#micro").open = NUT2.some(([k]) => f.elements["n_" + k].value !== "");
  preview(); show("form");
}

$("#list").addEventListener("click", async (ev) => {
  const el = ev.target.closest(".item"); if (!el || el.dataset.swiped) return;
  const r = await api("/api/ingredients/" + el.dataset.id);
  editing = r.id; $("#formTitle").textContent = "Edit Ingredient";
  fillForm(r, "100"); f.verified.checked = r.status === "verified";
});

const lm = $("#lookupMsg");
function say(html) { lm.hidden = !html; lm.innerHTML = html || ""; }

async function lookupCode(code) {
  say("Looking up " + esc(code) + "...");
  try {
    const r = await api("/api/lookup/" + encodeURIComponent(code));
    if (r.mine) {
      editing = r.mine.id; $("#formTitle").textContent = "Edit Ingredient";
      fillForm(r.mine, "100"); f.verified.checked = r.mine.status === "verified";
      say("Already in your pantry. Opened it for editing.");
    } else {
      const c = r.candidate; editing = null; $("#formTitle").textContent = "Add Ingredient";
      fillForm(c, "100"); f.verified.checked = false;
      const label = { openfoodfacts: "Open Food Facts", usda: "USDA" }[c.source] || c.source;
      say(`Found in ${esc(label)}. Check every number against the label before saving.` +
        (c.source_url ? ` <a href="${esc(c.source_url)}" target="_blank" rel="noopener">Source</a>` : ""));
    }
  } catch (e) {
    if (e.status !== 422) f.barcode.value = code;
    show(e.status === 422 ? "vType" : "form");
    say(`<span class="warn">${esc(e.message)}</span>`);
  }
}

$("#scanBtn").onclick = async () => {
  try { await startScan((code) => lookupCode(code)); } catch (e) { say(`<span class="warn">${esc(e.message)}</span>`); }
};
$("#camClose").onclick = stopScan;
$("#photoBtn").onclick = () => $("#photoIn").click();
$("#photoIn").onchange = async (ev) => {
  const file = ev.target.files[0]; ev.target.value = ""; if (!file) return;
  try { lookupCode(await scanPhoto(file)); } catch (e) { say(`<span class="warn">${esc(e.message)}</span>`); }
};
$("#typedBtn").onclick = () => { const v = $("#typed").value.trim(); if (v) lookupCode(v); };
$("#typed").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); $("#typedBtn").click(); } });
load();

// ---- Claude (optional) ----
async function claudeStatus() {
  const s = await api("/api/claude/status");
  $("#claudeBox").hidden = !s.configured;
}

function showCandidate(c, how) {
  editing = null; $("#formTitle").textContent = "Add Ingredient";
  fillForm(c, c.entered_per || "serving"); f.verified.checked = false;
  say(c.source === "claude_estimate"
    ? '<span class="warn">These are estimates from Claude, not label values. Replace them with the real label before you mark it checked.</span>'
    : `${how} Check every number against the label before saving.`);
}

$("#labelBtn").onclick = () => $("#labelIn").click();
$("#labelIn").onchange = async (ev) => {
  const file = ev.target.files[0]; ev.target.value = ""; if (!file) return;
  say("Claude is reading the label...");
  const fd = new FormData(); fd.append("image", file);
  try {
    const r = await fetch("/api/claude/label", { method: "POST", body: fd });
    const j = await r.json(); if (!r.ok) throw new Error(j.detail || r.statusText);
    showCandidate(j.candidate, "Read by Claude from your photo.");
  } catch (e) { say(`<span class="warn">${esc(e.message)}</span>`); }
};
$("#descBtn").onclick = async () => {
  const text = $("#descText").value.trim(); if (!text) return;
  say("Claude is drafting...");
  try { showCandidate((await api("/api/claude/describe", { method: "POST", body: JSON.stringify({ text }) })).candidate); }
  catch (e) { say(`<span class="warn">${esc(e.message)}</span>`); }
};
claudeStatus();

fetch("/api/auth/state").then((r) => r.json()).then((s) => {
  if (!s.signed_in) { location.href = "/login.html"; return; }
}).catch(() => {});

async function publish(dry) {
  const out = document.getElementById("pubOut");
  out.textContent = dry ? "Checking..." : "Publishing...";
  try {
    const r = await api("/api/publish", { method: "POST", body: JSON.stringify({ dry_run: dry }) });
    const lines = r.plan.map((e) => `<div>${esc(e.action)}: ${esc(e.name)}${e.notes.map((n) => `<div class="warn">${esc(n)}</div>`).join("")}</div>`);
    out.innerHTML = (dry ? "<b>Preview, nothing written.</b>" : `<b>Done. ${r.result.created} created, ${r.result.updated} updated, ${r.result.unchanged} unchanged.</b>` + (r.backup ? "<div>First run, so a backup of existing Mine foods was saved on the server.</div>" : "")) +
      (r.skipped_unverified ? `<div>${r.skipped_unverified} not checked yet, skipped.</div>` : "") + lines.join("");
  } catch (e) { out.innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
}
document.getElementById("pubPreview").addEventListener("click", () => publish(true));
document.getElementById("pubGo").addEventListener("click", () => { if (confirm("Write these ingredients into OpenNutrition?")) publish(false); });

document.getElementById("restoreIn").addEventListener("change", async (e) => {
  const f = e.target.files[0]; if (!f) return;
  try {
    const r = await api("/api/import", { method: "POST", body: await f.text() });
    alert(`Restored ${r.ingredients_added} ingredients and ${r.recipes_added} recipes.`); location.reload();
  } catch (err) { alert(err.message); }
  e.target.value = "";
});


// ---- basic foods (no barcode) ----
let bf = [];
async function bfSearch() {
  const q = $("#bfQ").value.trim(); if (q.length < 2) return;
  $("#bfOut").innerHTML = "<small>Searching...</small>";
  try {
    bf = await api("/api/foods/search?q=" + encodeURIComponent(q));
    $("#bfOut").innerHTML = bf.map((f, i) => `<div class="item"><b>${esc(f.name)}</b>${f.brand ? " (" + esc(f.brand) + ")" : ""} <small>${esc(f.source)}${f.nutrients && f.nutrients.energy != null ? ", " + Math.round(f.nutrients.energy) + " kcal per 100 " + esc(f.basis_unit || "g") : ""}</small>
      <button type="button" class="btn ghost" data-bf="${i}" style="margin-top:6px">Add To Pantry</button></div>`).join("") || "<small>Nothing found.</small>";
  } catch (e) { $("#bfOut").innerHTML = `<span class="warn">${esc(e.message)}</span>`; }
}
$("#bfGo").onclick = bfSearch;
$("#bfQ").addEventListener("keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); bfSearch(); } });
$("#bfOut").addEventListener("click", async (e) => {
  const b = e.target.closest("button[data-bf]"); if (!b) return;
  const f = bf[b.dataset.bf];
  try {
    await api("/api/ingredients", { method: "POST", body: JSON.stringify({ name: f.name, brand: f.brand || null, basis_unit: f.basis_unit || "g", entered_per: "100", values: f.nutrients || {}, source: "opennutrition", verified: false }) });
    b.textContent = "Added"; b.disabled = true; load();
  } catch (err) { b.insertAdjacentHTML("afterend", ` <span class="warn">${esc(err.message)}</span>`); }
});
