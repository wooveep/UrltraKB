(() => {
  try {
    const mode = localStorage.getItem("ultrakb-theme");
    const meta = document.querySelector('meta[name="color-scheme"]');
    const dark = mode === "dark" || (
      mode === "system" && window.matchMedia?.("(prefers-color-scheme: dark)").matches
    );
    if (meta) meta.content = mode === "system" ? "light dark" : dark ? "dark" : "light";
    document.documentElement.classList.toggle("dark", Boolean(dark));
  } catch {
    // Storage can be unavailable before the app starts. Keep the default light theme.
  }
})();
