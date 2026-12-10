// Bottom tab bar shared by every signed-in page: Recipes (home), Pantry, Settings.
(function () {
  const path = location.pathname;
  const here = path.endsWith("pantry.html") ? "pantry" : path.endsWith("settings.html") || path.endsWith("admin.html") ? "settings" : "recipes";
  const tab = (id, href, label, icon) => `<a href="${href}" class="${here === id ? "on" : ""}"><span class="ti">${icon}</span>${label}</a>`;
  const nav = document.createElement("nav");
  nav.className = "tabs";
  nav.innerHTML = tab("recipes", "/", "Recipes", "&#127858;") + tab("pantry", "/pantry.html", "Pantry", "&#129364;") + tab("settings", "/settings.html", "Settings", "&#9881;");
  document.body.appendChild(nav);
})();
