const NUT = [
  ["energy", "Energy (kcal)"], ["protein", "Protein (g)"], ["carbohydrate", "Carbs (g)"], ["sugars", "Sugars (g)"],
  ["fibre", "Fibre (g)"], ["fat", "Fat (g)"], ["saturated_fat", "Saturated Fat (g)"], ["sodium", "Sodium (mg)"],
];
const $ = (s) => document.querySelector(s);
const f = $("#f");
let editing = null;

$("#nut").innerHTML = NUT.map(([k, l]) => `<label>${l}<input name="n_${k}" type="number" step="any" min="0"></label>`).join("");

function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }

function payload() {
  const v = {};
  for (const [k] of NUT) {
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
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).detail || r.statusText);
  return r.status === 204 ? null : r.json();
}

let timer;
function schedulePreview() { clearTimeout(timer); timer = setTimeout(preview, 250); }
async function preview() {
  const p = payload(), box = $("#preview");
  if (!Object.values(p.values).some((x) => x !== null)) { box.textContent = ""; return; }
  try {
    const r = await api("/api/preview", { method: "POST", body: JSON.stringify({ serving_size: p.serving_size, entered_per: p.entered_per, values: p.values }) });
    const per = NUT.map(([k, l]) => (r.per100[k] == null ? "" : `${l.split(" (")[0]} ${r.per100[k]}`)).filter(Boolean).join(" · ");
    box.innerHTML = `<div>Per 100 ${esc(p.basis_unit)}: ${esc(per)}</div>` +
      (r.warnings.length ? r.warnings.map((w) => `<div class="warn">${esc(w.message)}</div>`).join("") : '<div class="ok">Nothing looks off.</div>');
  } catch (e) { box.innerHTML = `<div class="warn">${esc(e.message)}</div>`; }
}
f.addEventListener("input", schedulePreview);

f.addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const m = $("#msg");
  try {
    const r = await api(editing ? `/api/ingredients/${editing}` : "/api/ingredients", { method: editing ? "PUT" : "POST", body: JSON.stringify(payload()) });
    m.innerHTML = `<span class="ok">Saved ${esc(r.name)}.</span>`;
    clearForm(); load();
  } catch (e) { m.innerHTML = `<span class="warn">${esc(e.message)}</span>`; }
});

function clearForm() {
  f.reset(); editing = null; $("#formTitle").textContent = "Add Ingredient"; $("#preview").textContent = "";
}
$("#reset").onclick = () => { clearForm(); $("#msg").textContent = ""; };

async function load() {
  const rows = await api("/api/ingredients?q=" + encodeURIComponent($("#q").value));
  $("#list").innerHTML = rows.map((r) => {
    const n = r.nutrients;
    return `<div class="item" data-id="${esc(r.id)}"><b>${esc(r.name)}</b><span class="tag ${r.status}">${r.status}</span>` +
      `<small>${esc(r.brand || "")} ${r.barcodes[0] ? "· " + esc(r.barcodes[0]) : ""}</small>` +
      `<small>Per 100 ${esc(r.basis_unit)}: ${n.energy ?? "?"} kcal · P ${n.protein ?? "?"} · C ${n.carbohydrate ?? "?"} · F ${n.fat ?? "?"}</small></div>`;
  }).join("") || "<small>Nothing Saved Yet.</small>";
}
$("#q").addEventListener("input", load);

$("#list").addEventListener("click", async (ev) => {
  const el = ev.target.closest(".item"); if (!el) return;
  const r = await api("/api/ingredients/" + el.dataset.id);
  editing = r.id; $("#formTitle").textContent = "Edit Ingredient";
  f.elements["name"].value = r.name; f.brand.value = r.brand || ""; f.barcode.value = r.barcodes[0] || "";
  f.serving_size.value = r.serving_size ?? ""; f.basis_unit.value = r.basis_unit; f.serving_label.value = r.serving_label || "";
  f.entered_per.value = "100"; f.verified.checked = r.status === "verified";
  for (const [k] of NUT) f.elements["n_" + k].value = r.nutrients[k] ?? "";
  preview(); window.scrollTo({ top: 0, behavior: "smooth" });
});
load();
