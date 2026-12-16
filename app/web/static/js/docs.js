/* The documentation page: three parts behind tabs, a table of contents built from the
   open part, deep links by anchor (every old #section link still works), and Mermaid
   diagrams rendered once per panel.

   Diagrams in a hidden panel are rendered during a short warm-up: the panel is taken out
   of the flow and made invisible rather than display:none, because Mermaid needs a laid
   out box to size an SVG. */
(function () {
  "use strict";

  const tabs = Array.from(document.querySelectorAll(".doc-tabs [role=tab]"));
  const panels = tabs.map((tab) => document.getElementById(tab.getAttribute("aria-controls")));
  const toc = document.getElementById("toc");
  if (!tabs.length || !toc) return;

  const headings = (panel) => Array.from(panel.querySelectorAll("h2[id], h3[id]"));

  // Every anchor on the page, mapped to the tab that holds it, so a link such as
  // #glossary or the old /resources redirect opens the right part first.
  const owner = new Map();
  panels.forEach((panel, i) => {
    owner.set(panel.id, i);
    panel.querySelectorAll("[id]").forEach((node) => owner.set(node.id, i));
  });

  // A wide table scrolls inside its own box instead of widening the page on a narrow
  // screen; the reference tables are wider than a phone.
  document.querySelectorAll(".doc table").forEach(function (table) {
    const box = document.createElement("div");
    box.className = "table-scroll";
    table.replaceWith(box);
    box.appendChild(table);
  });

  // The contents list sticks below the tab bar, whose height depends on the font and
  // the zoom level, so the bar reports its own height to the stylesheet.
  const tabBar = document.querySelector(".doc-tabs");
  function measureTabs() {
    const height = Math.round(tabBar.getBoundingClientRect().height);
    document.documentElement.style.setProperty("--doc-tabs-h", height + "px");
  }
  measureTabs();
  if (window.ResizeObserver) new ResizeObserver(measureTabs).observe(tabBar);
  else addEventListener("resize", measureTabs);

  let links = [];

  function buildToc(panel) {
    toc.textContent = "";
    links = headings(panel).map((node) => {
      const link = document.createElement("a");
      link.href = "#" + node.id;
      link.textContent = node.dataset.short || node.textContent;
      if (node.tagName === "H3") link.className = "sub";
      toc.appendChild(link);
      return { link: link, target: node };
    });
    markCurrent();
  }

  // Highlight the section the reader is in: the last heading above the fold.
  let ticking = false;
  function markCurrent() {
    const top = (document.querySelector(".site-nav")?.offsetHeight || 0) + 24;
    let active = links.length ? links[0] : null;
    for (const entry of links) {
      if (entry.target.getBoundingClientRect().top - top <= 1) active = entry;
    }
    for (const entry of links) {
      if (entry === active) entry.link.setAttribute("aria-current", "true");
      else entry.link.removeAttribute("aria-current");
    }
  }
  addEventListener("scroll", function () {
    if (ticking) return;
    ticking = true;
    requestAnimationFrame(function () { ticking = false; markCurrent(); });
  }, { passive: true });

  const drawn = new WeakSet();
  async function draw(panel) {
    if (drawn.has(panel)) return;
    drawn.add(panel);
    const nodes = Array.from(panel.querySelectorAll("pre.mermaid"));
    if (!nodes.length || !window.mermaid) return;
    const wasHidden = panel.hidden;
    if (wasHidden) { panel.hidden = false; panel.classList.add("offstage"); }
    try {
      await window.mermaid.run({ nodes: nodes });
    } catch (error) {
      // Leave the diagram source in place; the page stays readable without the picture.
    }
    if (wasHidden) { panel.classList.remove("offstage"); panel.hidden = true; }
  }

  function show(index, focusPanel) {
    tabs.forEach(function (tab, i) {
      const on = i === index;
      tab.setAttribute("aria-selected", String(on));
      tab.tabIndex = on ? 0 : -1;
      panels[i].hidden = !on;
    });
    buildToc(panels[index]);
    draw(panels[index]);
    if (focusPanel) panels[index].focus({ preventScroll: true });
  }

  function openHash(hash, scroll) {
    const id = (hash || "").replace(/^#/, "");
    const index = owner.has(id) ? owner.get(id) : 0;
    const selected = tabs.findIndex((tab) => tab.getAttribute("aria-selected") === "true");
    if (index !== selected) show(index, false);
    const target = id && document.getElementById(id);
    if (target && scroll) requestAnimationFrame(function () { target.scrollIntoView(); markCurrent(); });
    return Boolean(target);
  }

  tabs.forEach(function (tab, i) {
    tab.addEventListener("click", function () {
      show(i, false);
      const first = headings(panels[i])[0];
      history.replaceState(null, "", first ? "#" + first.id : location.pathname);
      window.scrollTo({ top: 0 });
      markCurrent();
    });
    tab.addEventListener("keydown", function (event) {
      const step = { ArrowRight: 1, ArrowLeft: -1, Home: -tabs.length, End: tabs.length }[event.key];
      if (step === undefined) return;
      event.preventDefault();
      const next = Math.min(tabs.length - 1, Math.max(0, i + step));
      tabs[next].focus();
      tabs[next].click();
    });
  });

  // An in-page link to another part: open that part, then jump.
  document.addEventListener("click", function (event) {
    const link = event.target.closest && event.target.closest("a[href^='#']");
    if (!link || link.closest(".doc-tabs")) return;
    const id = link.getAttribute("href").slice(1);
    if (!id || !owner.has(id)) return;
    event.preventDefault();
    history.replaceState(null, "", "#" + id);
    openHash(id, true);
  });

  addEventListener("hashchange", function () { openHash(location.hash, true); });

  // First paint: open the part the anchor belongs to, and build its contents list.
  show(0, false);
  openHash(location.hash, true);

  // Render the diagrams of the parts that are still closed, so switching is instant and
  // printing shows all three.
  requestAnimationFrame(async function () {
    for (const panel of panels) await draw(panel);
  });
})();
