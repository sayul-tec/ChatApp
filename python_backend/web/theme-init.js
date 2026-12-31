(function () {
  try {
    var t = localStorage.getItem("chatapp_theme") || "system";
    var dark = t === "dark" || (t === "system" && !(window.matchMedia && matchMedia("(prefers-color-scheme: light)").matches));
    document.documentElement.dataset.theme = dark ? "dark" : "light";
    if (localStorage.getItem("chatapp_compact") === "1") document.documentElement.classList.add("compact-mode");
  } catch (e) {}
})();
