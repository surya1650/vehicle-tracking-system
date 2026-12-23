// Applies a saved theme before first paint. The rest of the toggle lives in src/theme.ts.
try {
  document.querySelector('meta[name="color-scheme"]').content = localStorage.getItem("color-scheme") ?? "light dark";
} catch { /* Storage is blocked, so follow the system. */ }
