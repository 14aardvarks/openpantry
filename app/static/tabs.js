// Bottom tab bar shared by every signed-in page.
(function () {
  const path = location.pathname, here = path.endsWith("recipes.html") ? "recipes" : path.endsWith("admin.html") ? "admin" : "pantry";
  const tab = (id, href, label, icon, extra = "") =>
    `<a ${id ? `id="${id}" ` : ""}href="${href}" class="${here === (id || label.toLowerCase()) ? "on" : ""}"${extra}><span class="ti">${icon}</span>${label}</a>`;
  const nav = document.createElement("nav");
  nav.className = "tabs";
  nav.innerHTML = tab("", "/", "Pantry", "&#129364;") + tab("", "/recipes.html", "Recipes", "&#127858;") +
    tab("adminLink", "/admin.html", "Admin", "&#9881;", " hidden") + `<a id="logout" href="#"><span class="ti">&#10162;</span>Sign Out</a>`;
  document.body.appendChild(nav);
  document.getElementById("logout").addEventListener("click", async (e) => {
    e.preventDefault(); await fetch("/api/auth/logout", { method: "POST" }); location.href = "/login.html";
  });
  fetch("/api/auth/state").then((r) => r.json()).then((s) => {
    if (s.user && s.user.role === "admin") document.getElementById("adminLink").hidden = false;
  }).catch(() => {});
})();
