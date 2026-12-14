/* Date range filter field: one button that opens a two-month calendar with quick presets.
   Markup comes from the date_range() macro in templates/macros.html.
   - Click a start day, then an end day: the ISO dates go into the hidden from/to inputs.
   - A preset either fills a hidden "range" input (pages whose server knows the preset keys)
     or, when there is no such input, fills from/to with the matching dates.
   A "change" event is fired on the form so filter bars apply it straight away. */
(function () {
  "use strict";
  var MONTHS = ["January","February","March","April","May","June","July","August","September","October","November","December"];
  var SHORT = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
  var DOW = ["Su","Mo","Tu","We","Th","Fr","Sa"];

  function iso(y, m, d) { return y + "-" + String(m + 1).padStart(2, "0") + "-" + String(d).padStart(2, "0"); }
  function isoDate(dt) { return iso(dt.getFullYear(), dt.getMonth(), dt.getDate()); }
  function parse(s) { var p = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s || ""); return p ? { y: +p[1], m: +p[2] - 1, d: +p[3] } : null; }
  function pretty(s) { var p = parse(s); return p ? SHORT[p.m] + " " + p.d + ", " + p.y : ""; }

  // One document listener for every date field (see select_menu.js): fields replaced by an in-place
  // page update are dropped, so their listeners do not pile up.
  var outsideClosers = [];
  document.addEventListener("click", function (e) {
    outsideClosers = outsideClosers.filter(function (c) { return c.root.isConnected; });
    outsideClosers.forEach(function (c) { if (!c.pop.hidden && !c.root.contains(e.target)) { c.close(); } });
  });

  function init(root) {
    if (root.dataset.rangeReady) { return; }
    root.dataset.rangeReady = "1";

    var from = root.querySelector("[data-range-from]");
    var to = root.querySelector("[data-range-to]");
    var preset = root.querySelector("[data-range-preset]");
    var trigger = root.querySelector(".range-trigger");
    var label = root.querySelector("[data-range-label]");
    var pop = root.querySelector(".range-pop");
    var placeholder = root.getAttribute("data-placeholder") || "Any date";
    var presets = [];
    try { presets = JSON.parse(root.getAttribute("data-presets") || "[]"); } catch (e) { presets = []; }

    var now = new Date();
    var today = isoDate(now);
    var view = { y: now.getFullYear(), m: now.getMonth() };
    var pending = null; /* first click, waiting for the end day */

    function presetLabel(key) {
      for (var i = 0; i < presets.length; i++) { if (presets[i][0] === key) { return presets[i][1]; } }
      return "";
    }

    /* The dates a preset stands for: [from, to] (ISO). */
    function presetDates(p) {
      if (p[3]) { return [p[3], p[4] || p[3]]; }
      return [isoDate(new Date(now.getFullYear(), now.getMonth(), now.getDate() - (p[2] || 0))), today];
    }

    /* Key of the preset whose dates equal the chosen range, if any. */
    function matchingPreset() {
      if (preset && preset.value) { return preset.value; }
      if (preset || !from.value) { return ""; }
      for (var i = 0; i < presets.length; i++) {
        var d = presetDates(presets[i]);
        if (d[0] === from.value && d[1] === to.value) { return presets[i][0]; }
      }
      return "";
    }

    function text() {
      var a = from.value, b = to.value, p = matchingPreset(), t;
      if (p && presetLabel(p)) { t = presetLabel(p); }
      else if (a && b) { t = a === b ? pretty(a) : pretty(a) + " – " + pretty(b); }
      else if (a) { t = "From " + pretty(a); }
      else if (b) { t = "Until " + pretty(b); }
      else { t = placeholder; }
      label.textContent = t;
      label.classList.toggle("is-empty", t === placeholder);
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
      var current = matchingPreset();
      var chips = presets.length ? '<div class="range-presets">' + presets.map(function (p) {
        return '<button type="button" data-preset="' + p[0] + '" class="' + (p[0] === current ? "is-active" : "") + '">' + p[1] + '</button>';
      }).join("") + '</div>' : "";
      pop.innerHTML = chips + '<div class="range-months">' + month(view.y, view.m, true, false) + month(n.y, n.m, false, true) + '</div>' +
        '<div class="range-foot"><span>' + (pending ? "Now pick the end date" : "Pick a start date, then an end date") + '</span>' +
        '<button type="button" data-reset>Clear</button></div>';
    }

    function place() {
      pop.style.left = "0"; pop.style.right = "auto";
      var box = (root.closest(".panel, .schedule-panel") || document.body).getBoundingClientRect();
      var r = pop.getBoundingClientRect();
      if (r.right > box.right - 8) { pop.style.left = "auto"; pop.style.right = "0"; r = pop.getBoundingClientRect(); }
      if (r.left < box.left + 8) { pop.style.left = (-(root.getBoundingClientRect().left - box.left - 8)) + "px"; pop.style.right = "auto"; }
    }

    function open() {
      var p = parse(from.value);
      view = p ? { y: p.y, m: p.m } : { y: now.getFullYear(), m: now.getMonth() };
      pending = null; render(); pop.hidden = false; trigger.setAttribute("aria-expanded", "true"); place();
    }

    function close() { pop.hidden = true; pending = null; trigger.setAttribute("aria-expanded", "false"); }

    function commit(a, b, key) {
      if (b && b < a) { var t = a; a = b; b = t; }
      key = key || "";
      var changed = from.value !== a || to.value !== (b || "") || (preset && preset.value !== key);
      from.value = a; to.value = b || "";
      if (preset) { preset.value = key; }
      text();
      if (changed) { from.dispatchEvent(new Event("change", { bubbles: true })); }
    }

    /* Preset entries: [key, label, days back] or [key, label, 0, from, to] with fixed dates. */
    function applyPreset(key) {
      if (preset) { commit("", "", key); return; }
      var chosen = null;
      presets.forEach(function (p) { if (p[0] === key) { chosen = p; } });
      if (!chosen) { return; }
      var d = presetDates(chosen);
      commit(d[0], d[1], "");
    }

    trigger.addEventListener("click", function () { if (pop.hidden) { open(); } else { close(); } });
    pop.addEventListener("click", function (e) {
      e.stopPropagation(); /* the popup re-renders; keep the outside-click handler from seeing a detached target */
      var nav = e.target.closest("[data-nav]"), day = e.target.closest("[data-day]"), chip = e.target.closest("[data-preset]");
      if (nav) {
        view.m += +nav.getAttribute("data-nav");
        if (view.m < 0) { view.m = 11; view.y--; } else if (view.m > 11) { view.m = 0; view.y++; }
        render();
      } else if (chip) {
        close(); applyPreset(chip.getAttribute("data-preset"));
      } else if (day) {
        var k = day.getAttribute("data-day");
        if (!pending) { pending = k; render(); }
        else { var a = pending; close(); commit(a, k, ""); }
      } else if (e.target.closest("[data-reset]")) {
        close(); commit("", "", "");
      }
    });
    outsideClosers.push({ root: root, pop: pop, close: close });
    root.addEventListener("keydown", function (e) { if (e.key === "Escape" && !pop.hidden) { close(); trigger.focus(); } });
    root.addEventListener("range-sync", text);
    text();
  }

  /* Single date field (date_field() macro): the same calendar with one month and one day to pick.
     data-min / data-max (ISO) make the days outside them unselectable; a required field has no Clear.
     The ISO date goes into the hidden input, which fires "input" and "change" so page scripts see it. */
  function initSingle(root) {
    if (root.dataset.rangeReady) { return; }
    root.dataset.rangeReady = "1";

    var input = root.querySelector("[data-date-value]");
    var trigger = root.querySelector(".range-trigger");
    var label = root.querySelector("[data-range-label]");
    var pop = root.querySelector(".range-pop");
    var placeholder = root.getAttribute("data-placeholder") || "Select a date";
    var min = root.getAttribute("data-min") || "";
    var max = root.getAttribute("data-max") || "";
    var required = root.hasAttribute("data-required");
    var now = new Date();
    var today = isoDate(now);
    var view = { y: now.getFullYear(), m: now.getMonth() };

    function allowed(k) { return (!min || k >= min) && (!max || k <= max); }
    function monthKey(y, m) { return y * 12 + m; }
    function bound(s) { var p = parse(s); return p ? monthKey(p.y, p.m) : null; }

    function text() {
      var t = pretty(input.value) || placeholder;
      label.textContent = t;
      label.classList.toggle("is-empty", !input.value);
    }

    function render() {
      var y = view.y, m = view.m, lead = new Date(y, m, 1).getDay(), days = new Date(y, m + 1, 0).getDate();
      var lo = bound(min), hi = bound(max), here = monthKey(y, m);
      var h = '<div class="range-month"><div class="range-head">' +
        '<button type="button" data-nav="-1" aria-label="Previous month"' + (lo !== null && here <= lo ? " disabled" : "") + '>‹</button>' +
        '<span>' + MONTHS[m] + " " + y + '</span>' +
        '<button type="button" data-nav="1" aria-label="Next month"' + (hi !== null && here >= hi ? " disabled" : "") + '>›</button>' +
        '</div><div class="range-grid">';
      DOW.forEach(function (d) { h += '<span class="dow">' + d + '</span>'; });
      for (var i = 0; i < lead; i++) { h += "<i></i>"; }
      for (var d = 1; d <= days; d++) {
        var k = iso(y, m, d), c = [];
        if (k === input.value) { c.push("is-edge", "is-start", "is-end"); }
        if (k === today) { c.push("is-today"); }
        h += '<button type="button" data-day="' + k + '" class="' + c.join(" ") + '"' +
          (k === input.value ? ' aria-pressed="true"' : "") + (allowed(k) ? "" : " disabled") +
          ' aria-label="' + MONTHS[m] + " " + d + ", " + y + '">' + d + '</button>';
      }
      h += '</div></div>';
      var actions = (allowed(today) ? '<button type="button" data-today>Today</button>' : "") +
        (required ? "" : '<button type="button" data-reset>Clear</button>');
      pop.innerHTML = h + '<div class="range-foot"><span>' + (input.value ? pretty(input.value) : "Pick a date") + '</span>' +
        (actions ? '<span class="range-foot-actions">' + actions + '</span>' : "") + '</div>';
    }

    function place() {
      pop.style.left = "0"; pop.style.right = "auto";
      var r = pop.getBoundingClientRect();
      if (r.right > window.innerWidth - 8) { pop.style.left = "auto"; pop.style.right = "0"; }
    }

    function open() {
      var p = parse(input.value) || parse(max && today > max ? max : (min && today < min ? min : today));
      view = { y: p.y, m: p.m };
      render(); pop.hidden = false; trigger.setAttribute("aria-expanded", "true"); place();
      var focus = pop.querySelector("[data-day][aria-pressed]") || pop.querySelector("[data-day].is-today:not(:disabled)") || pop.querySelector("[data-day]:not(:disabled)");
      if (focus) { focus.focus(); }
    }

    function close() { pop.hidden = true; trigger.setAttribute("aria-expanded", "false"); }

    function commit(k) {
      var changed = input.value !== k;
      input.value = k; text();
      if (changed) {
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
      }
    }

    trigger.addEventListener("click", function () { if (pop.hidden) { open(); } else { close(); } });
    pop.addEventListener("click", function (e) {
      e.stopPropagation();
      var nav = e.target.closest("[data-nav]"), day = e.target.closest("[data-day]");
      if (nav) {
        if (nav.disabled) { return; }
        view.m += +nav.getAttribute("data-nav");
        if (view.m < 0) { view.m = 11; view.y--; } else if (view.m > 11) { view.m = 0; view.y++; }
        render();
      } else if (day) {
        if (day.disabled) { return; }
        close(); commit(day.getAttribute("data-day")); trigger.focus();
      } else if (e.target.closest("[data-today]")) {
        close(); commit(today); trigger.focus();
      } else if (e.target.closest("[data-reset]")) {
        close(); commit(""); trigger.focus();
      }
    });
    outsideClosers.push({ root: root, pop: pop, close: close });
    root.addEventListener("keydown", function (e) { if (e.key === "Escape" && !pop.hidden) { e.preventDefault(); close(); trigger.focus(); } });
    root.addEventListener("range-sync", text);
    text();
  }

  // Also used after an in-place page update (js/app.js) for date fields in the new content.
  window.initDateRanges = function (root) {
    (root || document).querySelectorAll("[data-date-range]").forEach(init);
    (root || document).querySelectorAll("[data-date-single]").forEach(initSingle);
  };
  window.initDateRanges(document);
})();
