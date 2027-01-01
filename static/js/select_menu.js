/* Styled dropdown for <select data-menu>. The native select stays in the form (hidden) so submission, change events
   and server-side handling are unchanged. Keyboard: arrows, Home/End, Enter/Space, Escape, type-ahead.
   A select can have data-prefix: the button reads "Prefix: choice", or the prefix alone.
   An option can have data-count (its records, at the right) and data-level ("area", or an "item" under it).
   A list of more than FIND_FROM options opens with a box to find one by typing.
   data-many (the filters): each choice has a checkbox, several can be ticked and the menu stays open; the first option
   ("All Laboratories") takes the ticks away. The button names the choice, or says how many there are ("2 Laboratories"). */
(function () {
  "use strict";
  var uid = 0, FIND_FROM = 10;
  // One document listener closes every open dropdown on an outside click. Dropdowns removed by an
  // in-place page update are dropped from the list, so repeated updates do not pile up listeners.
  var outsideClosers = [];
  document.addEventListener("click", function (e) {
    outsideClosers = outsideClosers.filter(function (c) { return c.wrap.isConnected; });
    outsideClosers.forEach(function (c) { if (!c.wrap.contains(e.target)) { c.close(); } });
  });

  function enhance(select) {
    if (select.dataset.menuReady) { return; }
    select.dataset.menuReady = "1";
    var many = select.hasAttribute("data-many");
    if (many) {  // all the choices that the page came with, not only the last one
      select.multiple = true;
      Array.prototype.forEach.call(select.options, function (opt) { opt.selected = opt.defaultSelected; });
    }
    var id = "smenu-" + (++uid);
    var wrap = document.createElement("div"); wrap.className = "smenu";
    var trigger = document.createElement("button"); trigger.type = "button"; trigger.className = "smenu-trigger";
    trigger.setAttribute("aria-haspopup", "listbox"); trigger.setAttribute("aria-expanded", "false"); trigger.setAttribute("aria-controls", id + "-list");
    var label = select.getAttribute("aria-label");
    if (label) { trigger.setAttribute("aria-label", label); }
    // A field with a written label: the label names the button, and a click on it goes there.
    var named = !label && select.id && document.querySelector('label[for="' + select.id + '"]');
    if (named) { trigger.id = select.id + "-button"; named.htmlFor = trigger.id; }
    var value = document.createElement("span"); value.className = "smenu-value";
    var chev = document.createElement("span"); chev.className = "smenu-chevron"; chev.setAttribute("aria-hidden", "true");
    chev.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';
    trigger.appendChild(value); trigger.appendChild(chev);
    var list = document.createElement("ul"); list.className = "smenu-list"; list.id = id + "-list"; list.setAttribute("role", "listbox"); list.tabIndex = -1; list.hidden = true;
    if (many) { wrap.classList.add("is-many"); list.setAttribute("aria-multiselectable", "true"); }

    select.removeAttribute("required");
    select.parentNode.insertBefore(wrap, select);
    wrap.appendChild(select); wrap.appendChild(trigger); wrap.appendChild(list);
    select.classList.add("smenu-native"); select.tabIndex = -1; select.setAttribute("aria-hidden", "true");

    var items = [], texts = [], counts = [], active = -1, typed = "", typedAt = 0;
    var find = null, none = null;

    if (select.options.length > FIND_FROM) {
      var head = document.createElement("li"); head.className = "smenu-find"; head.setAttribute("role", "presentation");
      find = document.createElement("input"); find.type = "text"; find.placeholder = "Find"; find.autocomplete = "off"; find.maxLength = 60;
      find.setAttribute("aria-label", "Find in the list"); find.setAttribute("aria-controls", id + "-list");
      head.appendChild(find); list.appendChild(head);
      none = document.createElement("li"); none.className = "smenu-none"; none.setAttribute("role", "presentation"); none.textContent = "No match"; none.hidden = true;
      // It only narrows the list on screen: the form is not told.
      ["input", "change"].forEach(function (type) { find.addEventListener(type, function (e) { e.stopPropagation(); }); });
      find.addEventListener("input", narrow);
      find.addEventListener("keydown", onKey);
    }

    Array.prototype.forEach.call(select.options, function (opt, i) {
      var li = document.createElement("li"); li.setAttribute("role", "option"); li.id = id + "-o" + i; li.dataset.index = i;
      li.className = "smenu-option" + (opt.value === "" ? " is-placeholder" : "");
      if (many && opt.value !== "") {
        var box = document.createElement("i"); box.className = "smenu-box"; box.setAttribute("aria-hidden", "true");
        box.innerHTML = '<svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="3.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>';
        li.appendChild(box);
      }
      var text = document.createElement("span"); text.textContent = opt.textContent; li.appendChild(text);
      texts.push(opt.textContent.trim().toLowerCase());
      if (opt.dataset.level) { li.classList.add("is-" + opt.dataset.level); }
      if (opt.dataset.count !== undefined) { counts[i] = document.createElement("small"); li.appendChild(counts[i]); }
      var tick = document.createElement("span"); tick.className = "smenu-tick"; tick.setAttribute("aria-hidden", "true");
      tick.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>';
      li.appendChild(tick);
      if (opt.disabled) { li.setAttribute("aria-disabled", "true"); li.classList.add("is-disabled"); }
      li.addEventListener("mousedown", function (e) { e.preventDefault(); });
      li.addEventListener("click", function () { if (!opt.disabled) { choose(i); } });
      li.addEventListener("mousemove", function () { setActive(i); });
      list.appendChild(li); items.push(li);
    });
    if (none) { list.appendChild(none); }

    function skipped(li) { return li.hidden || li.classList.contains("is-disabled"); }
    // The choices with the typed words; an area is kept above the actions found in it.
    function narrow() {
      var words = find.value.trim().toLowerCase(), area = -1, first = -1;
      items.forEach(function (li, i) {
        var fits = !words || (i > 0 || select.options[0].value !== "") && texts[i].indexOf(words) >= 0;
        if (li.classList.contains("is-area")) { area = i; }
        if (words && !fits && li.classList.contains("is-item") && texts[area].indexOf(words) >= 0) { fits = true; }
        li.hidden = !fits;
        if (fits && words && li.classList.contains("is-item")) { items[area].hidden = false; }
        if (fits && first < 0) { first = i; }
      });
      none.hidden = first >= 0;
      if (first >= 0) { setActive(words ? first : Math.max(select.selectedIndex, 0)); }
      else if (items[active]) { items[active].classList.remove("is-active"); active = -1; }
    }

    function ticked() { return Array.prototype.filter.call(select.options, function (o) { return o.selected && o.value !== ""; }); }
    // "All Laboratories" with two ticked: "2 Laboratories"; "Performed By": "Performed By (2)".
    function howMany(n) {
      var every = select.options[0].textContent.trim(), plural = /^All (.+s)$/.exec(every);
      if (select.name === "status") return n + " Statuses";
      return plural ? n + " " + plural[1] : every.replace(/^All (?=.)/, "") + " (" + n + ")";
    }
    function paint() {
      var chosen = many ? ticked() : [], opt = many ? chosen[0] || select.options[0] : select.options[select.selectedIndex];
      var name = select.dataset.prefix;
      value.textContent = !opt ? "" : chosen.length > 1 ? (name ? name + " (" + chosen.length + ")" : howMany(chosen.length))
        : !name ? opt.textContent : opt.value ? name + ": " + opt.textContent : name;
      trigger.title = chosen.length > 1 ? chosen.map(function (o) { return o.textContent.trim(); }).join(", ") : name && opt && opt.value ? value.textContent : "";
      wrap.classList.toggle("is-empty", !opt || opt.value === "");
      items.forEach(function (li, i) { li.setAttribute("aria-selected", (many ? i ? select.options[i].selected : !chosen.length : i === select.selectedIndex) ? "true" : "false"); });
      counts.forEach(function (small, i) {
        var n = Number(select.options[i].dataset.count) || 0;
        small.textContent = n.toLocaleString("en-US");
        items[i].classList.toggle("is-none", !n);
      });
    }
    function setActive(i) {
      if (i < 0 || i >= items.length) { return; }
      if (items[active]) { items[active].classList.remove("is-active"); }
      active = i; items[i].classList.add("is-active");
      (find || trigger).setAttribute("aria-activedescendant", items[i].id);
      var top = items[i].offsetTop - (find ? find.parentNode.offsetHeight : 0), bottom = items[i].offsetTop + items[i].offsetHeight;
      if (top < list.scrollTop) { list.scrollTop = top; } else if (bottom > list.scrollTop + list.clientHeight) { list.scrollTop = bottom - list.clientHeight; }
    }
    function step(from, dir) {
      var i = from + dir;
      while (i >= 0 && i < items.length && skipped(items[i])) { i += dir; }
      return i >= 0 && i < items.length ? i : from;
    }
    function open() {
      if (!list.hidden || select.disabled) { return; }
      document.querySelectorAll(".smenu.is-open .smenu-trigger").forEach(function (t) { if (t !== trigger) { t.click(); } });
      wrap.dataset.ticks = 0;
      list.hidden = false; wrap.classList.add("is-open"); trigger.setAttribute("aria-expanded", "true");
      if (!window.floatOpen || !window.floatOpen(list, trigger, wrap.closest(".sort-field, .pager-size"))) { placeInPage(); }
      setActive(select.selectedIndex >= 0 ? select.selectedIndex : 0);
      if (find) { find.focus({ preventScroll: true }); }
    }
    function placeInPage() {
      var rect = trigger.getBoundingClientRect(), need = list.offsetHeight + 14;
      wrap.classList.toggle("opens-up", window.innerHeight - rect.bottom < need && rect.top > window.innerHeight - rect.bottom);
      wrap.classList.toggle("opens-left", !wrap.closest(".sort-field, .pager-size") && list.getBoundingClientRect().right > document.documentElement.clientWidth - 8);
    }
    function close() {
      if (list.hidden) { return; }
      if (find && find.value) { find.value = ""; narrow(); }
      if (find && document.activeElement === find) { trigger.focus({ preventScroll: true }); }
      if (window.floatClose) { window.floatClose(list); }
      list.hidden = true; wrap.classList.remove("is-open"); trigger.setAttribute("aria-expanded", "false"); trigger.removeAttribute("aria-activedescendant");
    }
    function tick(i) {
      var opt = select.options[i], on = !opt.selected, before = ticked().length;
      if (opt.value === "") {
        if (!before) { return; }
        Array.prototype.forEach.call(select.options, function (o) { o.selected = false; });
      } else {
        select.options[0].selected = false;
        opt.selected = on;
        if (on && opt.dataset.level) { overlap(i); }
      }
      wrap.dataset.ticks = Number(wrap.dataset.ticks || 0) + 1;
      paint();
      select.dispatchEvent(new Event("change", { bubbles: true }));
    }
    // An area stands for all of its items: ticking it takes their ticks away, and ticking one of them that of the area.
    function overlap(i) {
      var level = select.options[i].dataset.level, n;
      if (level === "area") {
        for (n = i + 1; n < items.length && select.options[n].dataset.level === "item"; n++) { select.options[n].selected = false; }
      } else {
        for (n = i - 1; n >= 0 && select.options[n].dataset.level === "item"; n--) { /* up to its area */ }
        if (n >= 0) { select.options[n].selected = false; }
      }
    }
    function choose(i) {
      if (many) { tick(i); return; }
      var changed = select.selectedIndex !== i;
      select.selectedIndex = i; paint(); close(); trigger.focus();
      if (changed) { select.dispatchEvent(new Event("change", { bubbles: true })); }
    }

    trigger.addEventListener("click", function () { if (list.hidden) { open(); } else { close(); } });
    outsideClosers.push({ wrap: wrap, close: close });
    function onKey(e) {
      var k = e.key;
      if (k === "ArrowDown" || k === "ArrowUp") {
        e.preventDefault();
        if (list.hidden) { open(); } else { setActive(step(active, k === "ArrowDown" ? 1 : -1)); }
      } else if (k === "Home" && !list.hidden && e.target !== find) { e.preventDefault(); setActive(step(-1, 1)); }
      else if (k === "End" && !list.hidden && e.target !== find) { e.preventDefault(); setActive(step(items.length, -1)); }
      else if (k === "Enter" || (k === " " && e.target !== find)) {
        if (!list.hidden) { e.preventDefault(); if (active >= 0) { choose(active); } }
        else if (k === " ") { e.preventDefault(); open(); }
      } else if (k === "Escape") { if (!list.hidden) { e.preventDefault(); e.stopPropagation(); close(); } }
      else if (k === "Tab") { close(); }
      else if (k.length === 1 && !find && !e.ctrlKey && !e.metaKey && !e.altKey) {
        var now = Date.now(); typed = (now - typedAt > 700 ? "" : typed) + k.toLowerCase(); typedAt = now;
        for (var n = 0; n < items.length; n++) {
          if (!items[n].classList.contains("is-disabled") && texts[n].indexOf(typed) === 0) { if (list.hidden) { open(); } setActive(n); break; }
        }
      }
    }
    trigger.addEventListener("keydown", onKey);
    select.addEventListener("change", paint);
    select.addEventListener("menu-sync", paint);
    if (select.form) { select.form.addEventListener("reset", function () { setTimeout(paint, 0); }); }
    paint();
  }

  // Also used after an in-place page update (js/app.js) for dropdowns in the new content.
  window.enhanceSelectMenus = function (root) {
    (root || document).querySelectorAll("select[data-menu]").forEach(enhance);
  };
  window.enhanceSelectMenus(document);

  // A form marked data-require-choice keeps its submit button off until its dropdown has a value.
  document.querySelectorAll("form[data-require-choice]").forEach(function (form) {
    var select = form.querySelector("select"), button = form.querySelector("[data-choice-submit]");
    if (!select || !button) { return; }
    function sync() { button.disabled = !select.value; }
    select.addEventListener("change", sync); sync();
  });
})();
