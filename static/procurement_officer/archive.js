/* Archive filters: update the list in place (no page navigation); fall back to a normal page load on any problem. */
(function () {
  "use strict";
  var form = document.querySelector("[data-archive-filters]");
  var results = document.getElementById("archive-results");
  if (!form || !results || !window.fetch) { return; }
  var clear = form.querySelector("[data-filter-clear]");
  var base = form.getAttribute("action") || window.location.pathname;
  var timer = null, token = 0;

  function query(page) {
    var params = new URLSearchParams(new FormData(form));
    Array.from(params.keys()).forEach(function (k) { if (!params.get(k)) { params.delete(k); } });
    if (params.get("sort") === "newest") { params.delete("sort"); }
    if (params.get("per_page") === "10") { params.delete("per_page"); }
    if (page && page > 1) { params.set("page", page); }
    return params.toString();
  }
  function active() {
    var p = new URLSearchParams(query());
    p.delete("per_page");
    return p.toString() !== "";
  }
  function load(qs, push) {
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
        if (push !== false) { window.history.replaceState(null, "", url); }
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
