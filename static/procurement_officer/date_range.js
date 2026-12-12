/* One date-range filter field: a single button that opens a two-month calendar.
   Click a start day, then an end day. Writes ISO dates to the hidden from/to inputs and fires "change". */
(function () {
  "use strict";
  var MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
  var SHORT = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  var DOW = ["Su","Mo","Tu","We","Th","Fr","Sa"];

  function iso(y, m, d) { return y + "-" + String(m + 1).padStart(2, "0") + "-" + String(d).padStart(2, "0"); }
  function parse(s) { var p = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || ""); return p ? { y: +p[1], m: +p[2] - 1, d: +p[3] } : null; }
  function pretty(s) { var p = parse(s); return p ? SHORT[p.m] + " " + String(p.d).padStart(2, "0") + ", " + p.y : ""; }

  document.querySelectorAll("[data-date-range]").forEach(function (root) {
    var from = root.querySelector("[data-range-from]");
    var to = root.querySelector("[data-range-to]");
    var trigger = root.querySelector(".range-trigger");
    var label = root.querySelector("[data-range-label]");
    var pop = root.querySelector(".range-pop");
    var now = new Date();
    var today = iso(now.getFullYear(), now.getMonth(), now.getDate());
    var view = { y: now.getFullYear(), m: now.getMonth() };
    var pending = null; /* first click waiting for the end day */

    function text() {
      var a = from.value, b = to.value, t;
      if (a && b) { t = a === b ? pretty(a) : pretty(a) + " – " + pretty(b); }
      else if (a) { t = "From " + pretty(a); }
      else if (b) { t = "Until " + pretty(b); }
      else { t = "Deleted date"; }
      label.textContent = t;
      label.classList.toggle("is-empty", !a && !b);
    }
    function month(y, m, first, last) {
      var lead = new Date(y, m, 1).getDay(), days = new Date(y, m + 1, 0).getDate();
      var h = '<div class="range-month"><div class="range-head">' +
        (first ? '<button type="button" data-nav="-1" aria-label="Previous month">‹</button>' : '<span class="spacer"></span>') +
        '<span>' + MONTHS[m] + " " + y + '</span>' +
        (last ? '<button type="button" data-nav="1" aria-label="Next month">›</button>' : '<span class="spacer"></span>') +
        '</div><div class="range-grid">';
      DOW.forEach(function (d) { h += '<span class="dow">' + d + '</span>'; });
      for (var i = 0; i < lead; i++) { h += "<i></i>"; }
      var a = pending || from.value, b = pending ? "" : to.value;
      for (var d = 1; d <= days; d++) {
        var k = iso(y, m, d), c = [];
        if (a && b && k > a && k < b) { c.push("in-range"); }
        if (k === a) { c.push("is-edge", "is-start"); }
        if (b && k === b) { c.push("is-edge", "is-end"); }
        if (k === a && (!b || b === a)) { c.push("is-end"); }
        if (k === today) { c.push("is-today"); }
        h += '<button type="button" data-day="' + k + '" class="' + c.join(" ") + '">' + d + '</button>';
      }
      return h + "</div></div>";
    }
    function render() {
      var n = view.m === 11 ? { y: view.y + 1, m: 0 } : { y: view.y, m: view.m + 1 };
      pop.innerHTML = '<div class="range-months">' + month(view.y, view.m, true, false) + month(n.y, n.m, false, true) + '</div>' +
        '<div class="range-foot"><span>' + (pending ? "Now pick the end date" : "Pick a start date, then an end date") + '</span>' +
        '<button type="button" data-reset>Clear</button></div>';
    }
    function open() {
      var p = parse(from.value);
      if (p) { view = { y: p.y, m: p.m }; }
      pending = null; render(); pop.hidden = false; trigger.setAttribute("aria-expanded", "true");
      pop.style.left = "0"; pop.style.right = "auto";
      var panel = root.closest(".schedule-panel") || document.body, pr = panel.getBoundingClientRect(), r = pop.getBoundingClientRect();
      if (r.right > pr.right - 8) { pop.style.left = "auto"; pop.style.right = "0"; r = pop.getBoundingClientRect(); }
      if (r.left < pr.left + 8) { pop.style.left = (-(root.getBoundingClientRect().left - pr.left - 8)) + "px"; pop.style.right = "auto"; }
    }
    function close() { pop.hidden = true; pending = null; trigger.setAttribute("aria-expanded", "false"); }
    function commit(a, b) {
      if (b && b < a) { var t = a; a = b; b = t; }
      var changed = from.value !== a || to.value !== (b || "");
      from.value = a; to.value = b || ""; text();
      if (changed) { from.dispatchEvent(new Event("change", { bubbles: true })); }
    }

    trigger.addEventListener("click", function () { if (pop.hidden) { open(); } else { close(); } });
    pop.addEventListener("click", function (e) {
      e.stopPropagation(); /* the popup re-renders; keep the outside-click handler from seeing a detached target */
      var nav = e.target.closest("[data-nav]"), day = e.target.closest("[data-day]");
      if (nav) {
        view.m += +nav.getAttribute("data-nav");
        if (view.m < 0) { view.m = 11; view.y--; } else if (view.m > 11) { view.m = 0; view.y++; }
        render();
      } else if (day) {
        var k = day.getAttribute("data-day");
        if (!pending) { pending = k; render(); }
        else { var a = pending; close(); commit(a, k); }
      } else if (e.target.closest("[data-reset]")) {
        close(); commit("", "");
      }
    });
    document.addEventListener("click", function (e) { if (!pop.hidden && !root.contains(e.target)) { close(); } });
    root.addEventListener("keydown", function (e) { if (e.key === "Escape" && !pop.hidden) { close(); trigger.focus(); } });
    root.addEventListener("range-sync", function () { text(); });
    text();
  });
})();
