(async () => {
  const status = document.getElementById("status");
  const manual = document.getElementById("manual");
  try {
    if ("serviceWorker" in navigator) {
      const regs = await navigator.serviceWorker.getRegistrations();
      await Promise.all(regs.map((r) => r.unregister()));
    }
    if (window.caches) {
      const keys = await caches.keys();
      await Promise.all(keys.map((k) => caches.delete(k)));
    }
    status.textContent = "Old cache cleared. Opening the latest version...";
    setTimeout(() => location.replace("./?reset=" + Date.now()), 350);
  } catch (err) {
    status.textContent = "Could not clear the cache automatically.";
    manual.style.display = "inline-block";
  }
})();
