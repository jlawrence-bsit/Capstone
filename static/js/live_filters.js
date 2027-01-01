/* Live list filters: <form data-live-filters data-results="<id>"> reloads only the results element in place
   (the server answers X-Requested-With: fetch with just the results). Used by Archive and Delivery and Acquisition.
   - A select left on its first option is its default and is left out of the URL.
   - Fields marked data-not-a-filter (sort) are kept by "Clear" and do not make it appear.
   Any problem falls back to a normal page load. */
(function () {
  "use strict";
  /* Export (data-with-filters) follows the filters in use: they change without a page load. */
  document.addEventListener("click", function (event) {
    var link = event.target.closest("a[data-with-filters]");
    if (link) { link.search = window.location.search; }
  });
  var form = document.querySelector("[data-live-filters]");
  var results = form && document.getElementById(form.getAttribute("data-results"));
  if (!form || !results || !window.fetch) { return; }
  var clear = form.querySelector("[data-filter-clear]");
  var base = form.getAttribute("action") || window.location.pathname;
  var token = 0, pending = null;

  function defaults() {
    var map = {};
    form.querySelectorAll("select[name]").forEach(function (s) { if (s.options.length) { map[s.name] = s.options[0].value; } });
    return map;
  }
  function query(page) {
    var params = new URLSearchParams(new FormData(form)), first = defaults();
    form.querySelectorAll("input[type=search][name]").forEach(function (i) { params.set(i.name, i.value.trim()); });
    form.querySelectorAll("select[multiple][name]").forEach(function (s) { params.set(s.name, window.chosenOf(s)); });
    Array.from(params.keys()).forEach(function (k) { if (!params.get(k) || params.get(k) === first[k]) { params.delete(k); } });
    if (page && page > 1) { params.set("page", page); }
    return params.toString();
  }
  function active() {
    var p = new URLSearchParams(query());
    form.querySelectorAll("[data-not-a-filter][name]").forEach(function (f) { p.delete(f.name); });
    return p.toString() !== "";
  }
  // Only an update that takes a while dims the results; quick ones swap in one step.
  var dimTimer = null;
  function busy(on) {
    clearTimeout(dimTimer);
    if (on) { dimTimer = setTimeout(function () { results.classList.add("is-loading"); }, 300); }
    if (!on) { results.classList.remove("is-loading"); }
  }
  function get(url, signal) {
    return fetch(url, { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin", signal: signal })
      .then(function (r) { if (!r.ok) { throw new Error(r.status); } return r.text(); });
  }
  function show(html, url) {
    // Only what differs is changed (app.js morphChildren), so rows that stay the same are not redrawn.
    var fresh = document.createElement("div");
    fresh.innerHTML = html;
    if (window.morphChildren) { window.morphChildren(results, fresh); } else { results.replaceChildren.apply(results, Array.from(fresh.childNodes)); }
    if (window.enhanceSelectMenus) { window.enhanceSelectMenus(results); }
    recount();
    if (clear) { clear.hidden = !active(); }
    window.history.replaceState(null, "", url);
  }
  // The number of records beside each choice comes with the results (macros.html, filter_counts).
  function recount() {
    var sent = results.querySelector("template[data-filter-counts]");
    if (!sent) { return; }
    var counts = JSON.parse(sent.getAttribute("data-filter-counts"));
    Object.keys(counts).forEach(function (name) {
      var select = form.querySelector('select[name="' + name + '"]');
      if (!select) { return; }
      Array.from(select.options).forEach(function (o) {
        if (o.dataset.count !== undefined) { o.dataset.count = String(counts[name][o.value] || 0); }
      });
      select.dispatchEvent(new Event("menu-sync"));
    });
  }
  function address(qs) { return base + (qs ? "?" + qs : ""); }
  function cancel() { token++; if (pending) { pending.abort(); pending = null; } busy(false); }

  // Typing (app.js createLiveSearch): the results on screen stay as they are until the new ones arrive.
  var search = window.createLiveSearch({
    url: function () { return address(query()); },
    blank: function () {
      var p = new URLSearchParams(query());
      form.querySelectorAll("input[type=search][name]").forEach(function (i) { p.delete(i.name); });
      return address(p.toString());
    },
    get: get, show: show,
    fail: function (url) { window.location.href = url; },
    busy: function () {}
  });

  function load(qs) {
    var url = address(qs);
    // Only the newest choice counts: an older answer still on its way is cancelled.
    search.stop();
    cancel();
    var mine = token;
    pending = new AbortController();
    busy(true);
    get(url, pending.signal)
      .then(function (html) {
        if (mine !== token) { return; }
        busy(false);
        show(html, url);
      })
      .catch(function (error) {
        if ((error && error.name === "AbortError") || mine !== token) { return; }
        window.location.href = url;
      });
  }
  function refresh() { load(query()); }

  document.addEventListener("rows-chosen", function () { if (form.isConnected) { refresh(); } });
  form.addEventListener("submit", function (e) { e.preventDefault(); refresh(); });
  form.addEventListener("change", refresh);
  form.addEventListener("input", function (e) {
    if (e.target.type === "search") { cancel(); search.typed(); }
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
