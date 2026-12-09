/* Shared helpers: fetch wrapper, formatting, the mobile menu. */
(function () {
  "use strict";

  async function api(path, options) {
    const init = Object.assign({ credentials: "same-origin" }, options || {});
    if (init.json !== undefined) {
      init.method = init.method || "POST";
      init.headers = Object.assign({ "Content-Type": "application/json" }, init.headers);
      init.body = JSON.stringify(init.json);
      delete init.json;
    }
    const response = await fetch(path, init);
    let data = null;
    const type = response.headers.get("content-type") || "";
    if (type.includes("application/json")) data = await response.json();
    if (!response.ok) {
      if (response.status === 401 && !location.pathname.startsWith("/login") && !(init.quiet401)) {
        location.href = "/login";
      }
      let message = (data && (data.detail || data.message)) || response.statusText;
      if (Array.isArray(message)) message = message.map((m) => m.msg).join(" ");
      const error = new Error(message);
      error.status = response.status;
      throw error;
    }
    return data;
  }

  function formatSize(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
    return (bytes / 1024 / 1024).toFixed(1) + " MB";
  }

  function formatDuration(seconds) {
    if (seconds == null) return "";
    if (seconds < 60) return seconds.toFixed(0) + " s";
    const m = Math.floor(seconds / 60);
    return m + " min " + String(Math.round(seconds % 60)).padStart(2, "0") + " s";
  }

  function formatWhen(iso) {
    const date = new Date(iso);
    if (isNaN(date)) return "";
    const now = new Date();
    const sameDay = date.toDateString() === now.toDateString();
    const opts = sameDay ? { hour: "2-digit", minute: "2-digit" } : { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" };
    return date.toLocaleString(undefined, opts);
  }

  function h(tag, attrs, children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs || {})) {
      if (value == null || value === false) continue;
      if (key === "text") node.textContent = value;
      else if (key === "html") node.innerHTML = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of [].concat(children || [])) {
      if (child == null || child === false) continue;
      node.append(child.nodeType ? child : document.createTextNode(child));
    }
    return node;
  }

  const toggle = document.getElementById("nav-toggle");
  const links = document.getElementById("nav-links");
  if (toggle && links) {
    toggle.addEventListener("click", () => {
      const open = links.dataset.open !== "true";
      links.dataset.open = String(open);
      toggle.setAttribute("aria-expanded", String(open));
    });
  }

  // Show the app version next to the brand in the nav bar.
  api("/api/config").then((c) => {
    const brand = document.querySelector(".site-nav .brand");
    if (!brand || !c.version) return;
    const badge = document.createElement("small");
    badge.className = "version-badge";
    badge.textContent = "v" + c.version;
    badge.title = "CHESS version " + c.version;
    brand.appendChild(badge);
  }).catch(() => {});

  window.RA = { api, formatSize, formatDuration, formatWhen, h };
})();
