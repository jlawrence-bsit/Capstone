/* Date fields. Markup: date_range() and date_field() in templates/shared/macros.html.

   Date filter of the list pages (init): one month at a time beside a list of quick choices.
   - A quick choice, or a first and a last day, applies at once: the ISO dates go into the hidden from/to inputs and a
     "change" event is fired so the filter bar reloads the list. Pointing at a day shows the period it would make.
   - From and To can also be typed ("Nov 5", "11/5/2026", "2026-11-05"); one of them alone means "since" or "until".
     With To selected, a click on a day changes only the last day.
   - The × on the button clears the dates without opening the calendar.
   - The month name opens the twelve months of the year; "Whole month" takes the month on screen.
   - Keys: arrows move by day and week, Page Up / Page Down by month, Enter picks, Escape closes.
   - data-max: the last day that can be picked (records of the past end today).
   - data-open: a day of the month shown first when no dates are chosen (otherwise this month).

   Date field of a form (initSingle): one month and one day. */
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

  var CHEVRON = { "-1": "m15 18-6-6 6-6", "1": "m9 18 6-6-6-6" };
  function navButton(step, name, off) {
    return '<button type="button" class="rf-nav" data-nav="' + step + '" aria-label="' + name + '"' + (off ? " disabled" : "") +
      '><svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="' + CHEVRON[step] + '"/></svg></button>';
  }
  function plusDays(k, n) { var p = parse(k); return isoDate(new Date(p.y, p.m, p.d + n)); }
  function dayCount(a, b) {
    var p = parse(a), q = parse(b);
    return Math.round((Date.UTC(q.y, q.m, q.d) - Date.UTC(p.y, p.m, p.d)) / 864e5) + 1;
  }

  /* A typed date as ISO, or "" when it is not a date. Without a year: this year, or last year if that is after `max`. */
  function readDate(value, today, max) {
    var s = value.trim().toLowerCase().replace(/,/g, " ").replace(/\s+/g, " "), p, y, m, d;
    if (s === "today") { return today; }
    if (s === "yesterday") { return plusDays(today, -1); }
    if ((p = /^(\d{4})[-\/.](\d{1,2})[-\/.](\d{1,2})$/.exec(s))) { y = +p[1]; m = +p[2] - 1; d = +p[3]; }
    else if ((p = /^(\d{1,2})[-\/. ](\d{1,2})(?:[-\/. ](\d{4}|\d{2}))?$/.exec(s))) { m = +p[1] - 1; d = +p[2]; y = p[3]; }
    else if ((p = /^([a-z]{3,9})\.? ?(\d{1,2})(?: (\d{4}))?$/.exec(s)) || (p = /^(\d{1,2}) ([a-z]{3,9})\.?(?: (\d{4}))?$/.exec(s))) {
      var word = /\d/.test(p[1]) ? p[2] : p[1];
      d = +(word === p[1] ? p[2] : p[1]); y = p[3]; m = -1;
      MONTHS.forEach(function (name, i) { if (name.toLowerCase().indexOf(word) === 0) { m = i; } });
    } else { return ""; }
    var guess = !y;
    y = guess ? +today.slice(0, 4) : (+y < 100 ? 2000 + +y : +y);
    var at = new Date(y, m, d);
    if (m < 0 || y < 1900 || at.getMonth() !== m || at.getDate() !== d) { return ""; }
    return guess && max && iso(y, m, d) > max ? iso(y - 1, m, d) : iso(y, m, d);
  }

  function init(root) {
    if (root.dataset.rangeReady) { return; }
    root.dataset.rangeReady = "1";

    var from = root.querySelector("[data-range-from]");
    var to = root.querySelector("[data-range-to]");
    var preset = root.querySelector("[data-range-preset]");
    var trigger = root.querySelector(".range-trigger");
    var label = root.querySelector("[data-range-label]");
    var pop = root.querySelector(".range-pop");
    var clear = root.querySelector("[data-range-clear]");
    var placeholder = root.getAttribute("data-placeholder") || "Any date";
    var today = root.getAttribute("data-today") || isoDate(new Date());
    var max = root.getAttribute("data-max") || "";
    var presets = []; /* [key, label, days back or null, from, to] */
    try { presets = JSON.parse(root.getAttribute("data-presets") || "[]"); } catch (e) { presets = []; }

    var view = { y: 0, m: 0 };
    var pending = "";     /* first day picked, waiting for the last one */
    var months = false;   /* the twelve months are shown instead of the days */
    var cursor = "";      /* the day the arrow keys are on */
    var typed = null;     /* what is written in From and To, before it is applied: {from, to} as ISO, "" or null (not a date) */
    var edge = "from";    /* the field a click on a day fills when a first day is already known */

    /* The quick choice in use, if any. */
    function current() {
      var key = preset ? preset.value : "";
      for (var i = 0; i < presets.length; i++) {
        var p = presets[i];
        if (key ? p[0] === key : (from.value && p[3] === from.value && p[4] === to.value)) { return p; }
      }
      return null;
    }

    /* The period in use: [from, to]; either may be empty. */
    function chosen() {
      var p = current();
      return p ? [p[3], p[4]] : [from.value, to.value];
    }

    function period(a, b) {
      if (a && b) {
        if (a === b) { return pretty(a); }
        return (a.slice(0, 4) === b.slice(0, 4) ? pretty(a).replace(/, \d+$/, "") : pretty(a)) + " – " + pretty(b);
      }
      return a ? "From " + pretty(a) : b ? "Until " + pretty(b) : "";
    }

    function text() {
      var p = current(), t = p ? p[1] : period(from.value, to.value);
      var year = today.slice(0, 4);
      if (!p && [from.value, to.value].every(function (k) { return !k || k.slice(0, 4) === year; })) {
        t = t.replace(", " + year, ""); /* this year goes without saying: a short button keeps the filters on one line */
      }
      label.textContent = t || placeholder;
      label.classList.toggle("is-empty", !t);
      root.classList.toggle("has-value", !!t);
      if (clear) { clear.hidden = !t; }
    }

    function monthOff(y, m) { return !!max && iso(y, m, 1) > max; }
    function shift(step) {
      var at = new Date(view.y, view.m + step, 1);
      if (step > 0 && monthOff(at.getFullYear(), at.getMonth())) { return; }
      view = { y: at.getFullYear(), m: at.getMonth() };
    }

    function daysHtml() {
      var y = view.y, m = view.m, lead = new Date(y, m, 1).getDay(), count = new Date(y, m + 1, 0).getDate();
      var h = '<div class="rf-head">' + navButton(-1, "Previous month") +
        '<button type="button" class="rf-title" data-months aria-label="' + MONTHS[m] + " " + y + ', choose another month">' + MONTHS[m] + " " + y + "</button>" +
        navButton(1, "Next month", monthOff(m === 11 ? y + 1 : y, (m + 1) % 12)) + '</div><div class="rf-grid">';
      DOW.forEach(function (d) { h += '<span class="rf-dow" aria-hidden="true">' + d + "</span>"; });
      for (var i = 0; i < lead; i++) { h += "<i></i>"; }
      for (var d = 1; d <= count; d++) {
        var k = iso(y, m, d);
        h += '<button type="button" data-day="' + k + '" tabindex="-1"' + (max && k > max ? " disabled" : "") +
          (k === today ? ' aria-current="date"' : "") + ' aria-label="' + MONTHS[m] + " " + d + ", " + y + '">' + d + "</button>";
      }
      return h + "</div>";
    }

    function monthsHtml() {
      var h = '<div class="rf-head">' + navButton(-1, "Previous year") + '<span class="rf-title">' + view.y + "</span>" +
        navButton(1, "Next year", monthOff(view.y + 1, 0)) + '</div><div class="rf-months">';
      SHORT.forEach(function (name, m) {
        h += '<button type="button" data-month="' + m + '" aria-label="' + MONTHS[m] + " " + view.y + '"' + (monthOff(view.y, m) ? " disabled" : "") +
          ' class="' + (m === view.m ? "is-active" : "") + '">' + name + "</button>";
      });
      return h + "</div>";
    }

    /* The period on screen: being picked, being typed, or the one in use. */
    function shown(over) {
      if (pending) { var b = over || ""; return b && b < pending ? [b, pending] : [pending, b]; }
      if (typed) {
        var x = typed.from || "", y = typed.to || "";
        return x && y && y < x ? [y, x] : [x, y];
      }
      return chosen();
    }

    function field(name) { return pop.querySelector('[data-edge="' + name + '"]'); }

    /* Colours the days of the period and writes it in the fields and below; `over` is the day pointed at. */
    function paint(over) {
      var s = shown(over), a = s[0], b = s[1], single = pending && !b;
      pop.querySelectorAll("[data-day]").forEach(function (cell) {
        var k = cell.getAttribute("data-day");
        var inside = (a || b) && (!a || k >= a) && (!b || k <= b) && (!single || k === a) && !cell.disabled;
        cell.classList.toggle("in-range", !!inside);
        cell.classList.toggle("is-start", !!inside && (k === a || k.slice(8) === "01"));
        cell.classList.toggle("is-end", !!inside && (k === b || (single && k === a)));
        cell.classList.toggle("is-edge", k === a || k === b);
        cell.setAttribute("aria-pressed", k === a || k === b ? "true" : "false");
        cell.tabIndex = k === cursor ? 0 : -1;
      });
      [["from", a], ["to", b]].forEach(function (x) {
        var input = field(x[0]);
        if (!typed) { input.value = pretty(x[1]); }
        input.setAttribute("aria-invalid", typed && typed[x[0]] === null ? "true" : "false");
        input.parentNode.classList.toggle("is-next", pending ? x[0] === "to" : document.activeElement === input);
      });

      var bad = typed && (typed.from === null || typed.to === null), total = a && b ? dayCount(a, b) : 0;
      var note = pop.querySelector("[data-summary]");
      note.classList.toggle("is-error", !!bad);
      note.textContent = bad ? (max ? "Enter a date up to today, like " + pretty(today) : "Enter a date like " + pretty(today))
        : months ? "Select a month"
        : pending && !over ? "Select the last day"
        : total ? total + (total === 1 ? " day" : " days")
        : a ? "Since " + pretty(a) : b ? "Until " + pretty(b) : "Select the first day";

      pop.querySelector("[data-apply]").hidden = !typed;
      pop.querySelector("[data-apply]").disabled = !!bad;
      pop.querySelector("[data-whole]").hidden = !!typed || months || !!pending;
      pop.querySelector("[data-reset]").hidden = !(pending || typed || a || b);
    }

    /* The frame is written once; changing the month replaces only the month, so a date being typed is kept. */
    function frame() {
      function input(name, text) {
        return "<label><span>" + text + '</span><input type="text" data-edge="' + name + '" placeholder="Any" autocomplete="off" spellcheck="false" maxlength="20"></label>';
      }
      pop.innerHTML = '<div class="rf-body">' +
        (presets.length ? '<div class="rf-presets" role="group" aria-label="Quick choices">' + presets.map(function (q) {
          return '<button type="button" data-preset="' + q[0] + '">' + q[1] + "</button>";
        }).join("") + "</div>" : "") +
        '<div class="rf-main"><div class="rf-fields">' + input("from", "From") + input("to", "To") + '</div><div class="rf-calendar"></div></div></div>' +
        '<div class="rf-foot"><span data-summary aria-live="polite"></span><span class="rf-actions">' +
        '<button type="button" data-reset>Clear</button><button type="button" data-whole>Whole month</button>' +
        '<button type="button" class="rf-apply" data-apply>Apply</button></span></div>';
    }

    function render() {
      var p = current(), key = p && !pending && !typed ? p[0] : "";
      pop.querySelectorAll("[data-preset]").forEach(function (button) {
        button.setAttribute("aria-pressed", button.getAttribute("data-preset") === key ? "true" : "false");
      });
      pop.querySelector(".rf-calendar").innerHTML = months ? monthsHtml() : daysHtml();
      if (!months) {
        var inView = iso(view.y, view.m, 1).slice(0, 8);
        if (cursor.slice(0, 8) !== inView) { cursor = today.slice(0, 8) === inView ? today : iso(view.y, view.m, 1); }
      }
      paint("");
    }

    function show(k) { var p = parse(k); view = { y: p.y, m: p.m }; cursor = k; }

    function focusOn(selector) { var el = pop.querySelector(selector); if (el && !el.disabled) { el.focus({ preventScroll: true }); } }

    function place() {
      /* Left edges line up; the calendar moves left only as far as needed to stay in its panel. */
      if (window.floatOpen && window.floatOpen(pop, trigger)) { return; }
      pop.style.left = "0"; pop.style.right = "auto";
      var box = (root.closest(".panel, .schedule-panel") || document.body).getBoundingClientRect();
      var r = pop.getBoundingClientRect(), at = root.getBoundingClientRect().left;
      var limit = Math.min(box.right, document.documentElement.clientWidth) - 8;
      if (r.right > limit) { pop.style.left = Math.max(limit - r.width, Math.max(box.left, 0) + 8) - at + "px"; }
    }

    function open() {
      var c = chosen();
      show(c[1] || c[0] || root.getAttribute("data-open") || today);
      pending = ""; months = false; typed = null; edge = "from";
      frame(); render(); pop.hidden = false; trigger.setAttribute("aria-expanded", "true"); place();
      focusOn('[data-day="' + cursor + '"]');
    }

    function close(back) {
      if (window.floatClose) { window.floatClose(pop); } pop.hidden = true; pending = ""; typed = null; trigger.setAttribute("aria-expanded", "false");
      if (back) { trigger.focus(); }
    }

    function commit(a, b, key) {
      var changed = from.value !== a || to.value !== b || (preset && preset.value !== key);
      from.value = a; to.value = b;
      if (preset) { preset.value = key; }
      text();
      close(true);
      if (changed) { from.dispatchEvent(new Event("change", { bubbles: true })); }
    }

    function pick(k) {
      var first = pending || (edge === "to" || typed ? shown("")[0] : "");
      if (!first || edge === "from" && !pending && !typed) {
        pending = cursor = k; typed = null; render(); focusOn('[data-day="' + k + '"]'); return;
      }
      if (k < first) { commit(k, first, ""); } else { commit(first, k, ""); }
    }

    /* From and To as they are written now. */
    function read() {
      typed = {};
      ["from", "to"].forEach(function (name) {
        var value = field(name).value, k = value.trim() ? readDate(value, today, max) : "";
        typed[name] = value.trim() && (!k || (max && k > max)) ? null : k;
      });
    }

    function apply() {
      if (!typed || typed.from === null || typed.to === null) { return; }
      var s = shown("");
      commit(s[0], s[1], "");
    }

    function applyPreset(key) {
      var p = presets.filter(function (q) { return q[0] === key; })[0];
      if (!p) { return; }
      if (preset && p[2] !== null) { commit("", "", key); } else { commit(p[3], p[4], ""); }
    }

    trigger.addEventListener("click", function () { if (pop.hidden) { open(); } else { close(); } });

    pop.addEventListener("click", function (e) {
      e.stopPropagation(); /* the popup re-renders; keep the outside-click handler from seeing a detached target */
      var button = e.target.closest("button");
      if (!button || button.disabled) { return; }
      if (button.hasAttribute("data-nav")) {
        var step = +button.getAttribute("data-nav");
        if (months) { view.y += step; while (monthOff(view.y, view.m)) { view.m--; } } else { shift(step); }
        render(); focusOn('[data-nav="' + step + '"]');
      } else if (button.hasAttribute("data-months")) {
        months = true; render(); focusOn("[data-month].is-active");
      } else if (button.hasAttribute("data-month")) {
        view.m = +button.getAttribute("data-month"); months = false; render(); focusOn("[data-months]");
      } else if (button.hasAttribute("data-preset")) {
        applyPreset(button.getAttribute("data-preset"));
      } else if (button.hasAttribute("data-day")) {
        pick(button.getAttribute("data-day"));
      } else if (button.hasAttribute("data-whole")) {
        var last = iso(view.y, view.m, new Date(view.y, view.m + 1, 0).getDate());
        commit(iso(view.y, view.m, 1), max && last > max ? max : last, "");
      } else if (button.hasAttribute("data-reset")) {
        commit("", "", "");
      } else if (button.hasAttribute("data-apply")) {
        apply();
      }
    });

    /* The two fields have no name and are not sent: their events stay here, away from the filter bar. */
    pop.addEventListener("change", function (e) { e.stopPropagation(); });
    pop.addEventListener("input", function (e) {
      e.stopPropagation();
      pending = "";
      read();
      var k = typed[e.target.getAttribute("data-edge")];
      if (k) { show(k); months = false; }
      render();
    });
    pop.addEventListener("focusin", function (e) {
      if (!e.target.hasAttribute("data-edge")) { return; }
      edge = e.target.getAttribute("data-edge");
      e.target.select();
      pop.querySelectorAll(".rf-fields label").forEach(function (box) { box.classList.toggle("is-next", box.contains(e.target)); });
    });

    if (clear) { clear.addEventListener("click", function () { commit("", "", ""); }); }

    function preview(e) {
      var day = pending && e.target.closest("[data-day]");
      if (pending && !day && e.type === "mouseover") { paint(""); return; }
      if (day && !day.disabled) { paint(day.getAttribute("data-day")); }
    }
    pop.addEventListener("mouseover", preview);
    pop.addEventListener("focusin", preview);

    var STEPS = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    root.addEventListener("keydown", function (e) {
      if (pop.hidden) { return; }
      if (e.key === "Escape") { e.preventDefault(); close(true); return; }
      if (e.target.hasAttribute("data-edge")) {
        if (e.key === "Enter") { e.preventDefault(); apply(); }
        else if (e.key === "ArrowDown") { e.preventDefault(); focusOn('[data-day="' + cursor + '"]'); }
        return;
      }
      var day = e.target.closest("[data-day]");
      if (!day) { return; }
      var k = day.getAttribute("data-day"), next = "";
      if (STEPS[e.key]) { next = plusDays(k, STEPS[e.key]); }
      else if (e.key === "PageUp" || e.key === "PageDown") {
        var p = parse(k), at = new Date(p.y, p.m + (e.key === "PageUp" ? -1 : 1), 1);
        next = iso(at.getFullYear(), at.getMonth(), Math.min(p.d, new Date(at.getFullYear(), at.getMonth() + 1, 0).getDate()));
      } else { return; }
      e.preventDefault();
      if (max && next > max) { next = max; }
      cursor = next;
      var q = parse(next);
      if (q.y !== view.y || q.m !== view.m) { view = { y: q.y, m: q.m }; render(); }
      paint(pending ? next : "");
      focusOn('[data-day="' + next + '"]');
    });

    outsideClosers.push({ root: root, pop: pop, close: close });
    root.addEventListener("range-sync", text);
    text();
  }

  /* Single date field (date_field() macro): the same calendar with one month and one day to pick.
     data-min / data-max (ISO) make the days outside them unselectable; a required field has no Clear.
     data-expected (ISO) is the date used when none is picked: it is shown, and the calendar opens on it.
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
      var t = pretty(input.value) || pretty(root.getAttribute("data-expected") || "");
      label.textContent = t || placeholder;
      label.classList.toggle("is-empty", !t);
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
      if (window.floatOpen && window.floatOpen(pop, trigger)) { return; }
      pop.style.left = "0"; pop.style.right = "auto";
      var r = pop.getBoundingClientRect();
      if (r.right > window.innerWidth - 8) { pop.style.left = "auto"; pop.style.right = "0"; }
    }

    function open() {
      var p = parse(input.value) || parse(root.getAttribute("data-expected") || "") || parse(max && today > max ? max : (min && today < min ? min : today));
      view = { y: p.y, m: p.m };
      render(); pop.hidden = false; trigger.setAttribute("aria-expanded", "true"); place();
      var focus = pop.querySelector("[data-day][aria-pressed]") || pop.querySelector("[data-day].is-today:not(:disabled)") || pop.querySelector("[data-day]:not(:disabled)");
      if (focus) { focus.focus(); }
    }

    function close() { if (window.floatClose) { window.floatClose(pop); } pop.hidden = true; trigger.setAttribute("aria-expanded", "false"); }

    function commit(k) {
      var changed = input.value !== k;
      input.value = k; text();
      if (k) { showMissing(root, false); }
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

  /* A required date field (date_field(required=True)) keeps its value in a hidden input, which the browser does not
     check: an empty one stops the save here, before any other submit handler (loading state, unsaved-changes check). */
  function showMissing(root, on) {
    var note = root.nextElementSibling && root.nextElementSibling.matches("[data-date-error]") ? root.nextElementSibling : null;
    root.classList.toggle("is-invalid", on);
    if (!on) { if (note) { note.remove(); } return; }
    if (!note) {
      var trigger = root.querySelector(".range-trigger");
      var labelId = trigger ? (trigger.getAttribute("aria-labelledby") || "").split(" ")[0] : "";
      var label = labelId && document.getElementById(labelId) ? document.getElementById(labelId).textContent.replace("*", "").trim() : "date";
      note = document.createElement("p");
      note.className = "date-field-error"; note.setAttribute("data-date-error", ""); note.setAttribute("role", "alert");
      note.textContent = "Choose the " + label + ".";
      root.insertAdjacentElement("afterend", note);
    }
  }

  window.addEventListener("submit", function (event) {
    var form = event.target;
    if (!(form instanceof HTMLFormElement) || form.noValidate) { return; }
    var missing = Array.prototype.filter.call(form.querySelectorAll("[data-date-single][data-required]"), function (root) {
      var input = root.querySelector("[data-date-value]");
      return input && !input.disabled && !input.value && !root.closest("[hidden]");
    });
    missing.forEach(function (root) { showMissing(root, true); });
    if (!missing.length) { return; }
    event.preventDefault();
    event.stopPropagation();
    var trigger = missing[0].querySelector(".range-trigger");
    missing[0].scrollIntoView({ block: "center" });
    if (trigger) { trigger.focus({ preventScroll: true }); }
  }, true);

  // Also used after an in-place page update (js/app.js) for date fields in the new content.
  window.initDateRanges = function (root) {
    (root || document).querySelectorAll("[data-date-range]").forEach(init);
    (root || document).querySelectorAll("[data-date-single]").forEach(initSingle);
  };
  window.initDateRanges(document);
})();
