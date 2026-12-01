// =====================================================================
// SHARED JAVASCRIPT — loaded on every logged-in page by base.html
// Gives every page: the light/dark toggle, a safe fetch() helper that
// sends the CSRF token, small toast messages, and HTML escaping.
// =====================================================================

// ---------- Light / dark theme ----------
// The saved theme is applied by a tiny script in base.html's <head> (so the
// page never flashes the wrong colors). This wires up the toggle button.
const THEME_KEY = "jobKeeperTheme";
const MOON_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><path d="M21 12.8A9 9 0 1 1 11.2 3 7 7 0 0 0 21 12.8Z"/></svg>';
const SUN_ICON = '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8"><circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/></svg>';

function applyTheme(theme) {
  document.documentElement.dataset.theme = theme;
  try { localStorage.setItem(THEME_KEY, theme); } catch (error) { /* storage blocked: theme just won't be remembered */ }
  const button = document.getElementById("themeToggle");
  if (!button) return;
  const isDark = theme === "dark";
  // Show the icon for the mode you'd switch TO
  button.querySelector(".theme-icon").innerHTML = isDark ? SUN_ICON : MOON_ICON;
  button.querySelector(".theme-label").textContent = isDark ? "Light mode" : "Dark mode";
  button.title = isDark ? "Switch to light mode" : "Switch to dark mode";
}

document.getElementById("themeToggle")?.addEventListener("click", () => {
  applyTheme(document.documentElement.dataset.theme === "dark" ? "light" : "dark");
});
applyTheme(document.documentElement.dataset.theme || "dark");

// ---------- API helper ----------
// Use api("/api/...", {method: "POST", body: {...}}) instead of fetch().
// It adds the CSRF token header the server requires (see security.py),
// turns the body into JSON, and always gives back {ok, status, data}.
const CSRF_TOKEN = document.querySelector('meta[name="csrf-token"]')?.content || "";

async function api(url, options = {}) {
  const request = {
    method: options.method || "GET",
    headers: { "X-CSRFToken": CSRF_TOKEN },
  };
  if (options.body !== undefined) {
    request.headers["Content-Type"] = "application/json";
    request.body = JSON.stringify(options.body);
  }
  let response;
  try {
    response = await fetch(url, request);
  } catch (error) {
    // fetch() itself only fails when there's no connection at all
    return { ok: false, status: 0, data: { error: "Can't reach the server. Check your connection." } };
  }
  let data = {};
  if (response.status !== 204) {               // 204 = "done, nothing to send back"
    try { data = await response.json(); } catch (error) { data = {}; }
  }
  if (response.status === 401) window.location.href = "/login";  // logged out: go log in
  return { ok: response.ok, status: response.status, data };
}

// ---------- Toast messages ----------
// toast("Saved!") shows a small message at the bottom for ~2.5 seconds.
// toast("Deleted", {action: "Undo", onAction: fn}) adds a button and stays
// up longer (7 seconds) so there's time to click it.
let toastTimer;
function toast(message, options = {}) {
  let element = document.getElementById("toast");
  if (!element) {
    element = document.createElement("div");
    element.id = "toast";
    element.className = "toast";
    element.setAttribute("role", "status");   // screen readers announce it
    document.body.append(element);
  }
  element.replaceChildren(document.createTextNode(message));
  if (options.action) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "toast-action";
    button.textContent = options.action;
    button.addEventListener("click", () => {
      element.classList.remove("show");
      options.onAction();
    });
    element.append(button);
  }
  element.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => element.classList.remove("show"), options.action ? 7000 : 2500);
}

// ---------- Dates ----------
// The server stores times in UTC like "2026-11-30 20:48:00" (no time zone).
// Adding "Z" tells JavaScript it's UTC, so it converts to your local time.
function parseServerTime(value) {
  return value ? new Date(value.replace(" ", "T") + "Z") : null;
}

// Interview times come from the date+time picker as local time, "2026-12-03T14:00"
function parseLocalTime(value) {
  return value ? new Date(value) : null;
}

// "Today", "Tomorrow", "In 5 days", "3 days ago"
function relativeDay(date) {
  const startOfDay = d => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((startOfDay(date) - startOfDay(new Date())) / 86400000);
  if (days === 0) return "Today";
  if (days === 1) return "Tomorrow";
  if (days === -1) return "Yesterday";
  return days > 0 ? `In ${days} days` : `${-days} days ago`;
}

// "Wed, Dec 3 · 2:00 PM"
function formatDateTime(date) {
  const day = date.toLocaleDateString("en-US", { weekday: "short", month: "short", day: "numeric" });
  const time = date.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  return `${day} · ${time}`;
}

// ---------- Escaping ----------
// Turns text like <script> into &lt;script&gt; so user-typed text is shown
// as text and never run as code when we build HTML strings. Quotes are
// escaped too, so it's also safe inside attributes like title="...".
const HTML_ESCAPES = { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" };
function escapeHtml(text) {
  return String(text ?? "").replace(/[&<>"']/g, character => HTML_ESCAPES[character]);
}
