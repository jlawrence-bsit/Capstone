/* Live list filters: <form data-live-filters data-results="<id>"> reloads only the results element in place
   (the server answers X-Requested-With: fetch with just the results). Used by Archive and Delivery Monitoring.
   - A select left on its first option is its default and is left out of the URL.
   - Fields marked data-not-a-filter (rows per page) do not count as an active filter for "Clear all".
   Any problem falls back to a normal page load. */
(function () {
  "use strict";
  var form = document.querySelector("[data-live-filters]");
  var results = form && document.getElementById(form.getAttribute("data-results"));
  if (!form || !results || !window.fetch) { return; }
  var clear = form.querySelector("[data-filter-clear]");
  var base = form.getAttribute("action") || window.location.pathname;
  var timer = null, token = 0;

  function defaults() {
    var map = {};
    form.querySelectorAll("select[name]").forEach(function (s) { if (s.options.length) { map[s.name] = s.options[0].value; } });
    return map;
  }
  function query(page) {
    var params = new URLSearchParams(new FormData(form)), first = defaults();
    Array.from(params.keys()).forEach(function (k) { if (!params.get(k) || params.get(k) === first[k]) { params.delete(k); } });
    if (page && page > 1) { params.set("page", page); }
    return params.toString();
  }
  function active() {
    var p = new URLSearchParams(query());
    form.querySelectorAll("[data-not-a-filter][name]").forEach(function (f) { p.delete(f.name); });
    return p.toString() !== "";
  }
  function load(qs) {
    var url = base + (qs ? "?" + qs : "");
    var mine = ++token;
    results.classList.add("is-loading");
    fetch(url, { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" })
      .then(function (r) { if (!r.ok) { throw new Error(r.status); } return r.text(); })
      .then(function (html) {
        if (mine !== token) { return; }
        results.innerHTML = html;
        results.classList.remove("is-loading");
        if (clear) { clear.hidden = !active(); }
        window.history.replaceState(null, "", url);
      })
      .catch(function () { window.location.href = url; });
  }
  function refresh() { load(query()); }

  form.addEventListener("submit", function (e) { e.preventDefault(); refresh(); });
  form.addEventListener("change", refresh);
  form.addEventListener("input", function (e) {
    if (e.target.type === "search") { clearTimeout(timer); timer = setTimeout(refresh, 300); }
  });
  if (clear) {
    clear.addEventListener("click", function (e) {
      e.preventDefault();
      form.querySelectorAll("input[type=search], input[data-range-from], input[data-range-to]").forEach(function (i) { i.value = ""; });
      form.querySelectorAll("[data-date-range]").forEach(function (r) { r.dispatchEvent(new Event("range-sync")); });
      form.querySelectorAll("select").forEach(function (s) {
        if (s.hasAttribute("data-not-a-filter")) { return; }
        s.selectedIndex = 0;
        s.dispatchEvent(new Event("menu-sync"));
      });
      refresh();
    });
  }
  results.addEventListener("click", function (e) {
    var link = e.target.closest(".pager a");
    if (!link) { return; }
    e.preventDefault();
    load(new URL(link.href).search.replace(/^\?/, ""));
  });
  window.addEventListener("pageshow", function (e) { if (e.persisted) { refresh(); } });
})();
