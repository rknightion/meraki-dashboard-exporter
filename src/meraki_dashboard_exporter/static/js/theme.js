// Resolve the palette before the browser paints the first page.
(() => {
  const root = document.documentElement;
  const scheme = window.matchMedia("(prefers-color-scheme: dark)");
  let preference = root.dataset.theme;
  try {
    const saved = localStorage.getItem("mde-theme");
    if (saved === "dark" || saved === "light") preference = saved;
  } catch { /* The system setting also works without storage. */ }

  function update(announce = false) {
    root.dataset.theme = preference || (scheme.matches ? "dark" : "light");
    const dark = root.dataset.theme === "dark";
    const button = document.getElementById("theme-toggle");
    if (button) {
      button.lastElementChild.textContent = dark ? "Light" : "Dark";
      button.setAttribute("aria-label", dark ? "Switch to light theme" : "Switch to dark theme");
    }
    if (announce) {
      const status = document.getElementById("theme-status");
      if (status) {
        status.textContent = dark ? "Dark theme enabled" : "Light theme enabled";
      }
    }
  }

  update();
  scheme.addEventListener("change", () => update());
  document.addEventListener("DOMContentLoaded", () => {
    update();
    const button = document.getElementById("theme-toggle");
    if (button) {
      button.addEventListener("click", () => {
        preference = root.dataset.theme === "dark" ? "light" : "dark";
        update(true);
        try { localStorage.setItem("mde-theme", preference); } catch { /* Session only. */ }
      });
    }
  });
})();
