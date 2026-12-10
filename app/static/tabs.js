// Bottom tab bar shared by every signed-in page: Recipes (home), Pantry, Settings.
(function () {
  const link = document.createElement("link");
  link.rel = "stylesheet"; link.href = "/static/tabs.css?v=2"; document.head.appendChild(link);
  const path = location.pathname;
  const here = path.endsWith("pantry.html") ? "pantry" : path.endsWith("settings.html") || path.endsWith("admin.html") ? "settings" : "recipes";
  const tab = (id, href, label) => `<a href="${href}" class="${here === id ? "on" : ""}">${label}</a>`;
  const nav = document.createElement("nav");
  nav.className = "tabs";
  nav.innerHTML = tab("recipes", "/", "Recipes") + tab("pantry", "/pantry.html", "Pantry") + tab("settings", "/settings.html", "Settings");
  document.body.appendChild(nav);
})();
