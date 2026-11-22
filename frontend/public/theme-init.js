// Apply the theme chosen in Settings before the first paint. Keep in step with src/theme/theme.ts.
// A file, not an inline script, so the Content-Security-Policy needs no exception for it.
try {
  var t = localStorage.getItem("bonnetje:theme");
  if (t === "light" || t === "dark") {
    document.documentElement.setAttribute("data-theme", t);
    document.querySelectorAll('meta[name="theme-color"]').forEach(function (m) {
      m.setAttribute("content", t === "dark" ? "#161412" : "#f6f6f4");
    });
  }
} catch (e) {}
