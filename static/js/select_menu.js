/* Styled dropdown for <select data-menu>. The native select stays in the form (hidden) so submission, change events
   and server-side handling are unchanged. Keyboard: arrows, Home/End, Enter/Space, Escape, type-ahead. */
(function () {
  "use strict";
  var uid = 0;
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
    var id = "smenu-" + (++uid);
    var wrap = document.createElement("div"); wrap.className = "smenu";
    var trigger = document.createElement("button"); trigger.type = "button"; trigger.className = "smenu-trigger";
    trigger.setAttribute("aria-haspopup", "listbox"); trigger.setAttribute("aria-expanded", "false"); trigger.setAttribute("aria-controls", id + "-list");
    var label = select.getAttribute("aria-label");
    if (label) { trigger.setAttribute("aria-label", label); }
    var value = document.createElement("span"); value.className = "smenu-value";
    var chev = document.createElement("span"); chev.className = "smenu-chevron"; chev.setAttribute("aria-hidden", "true");
    chev.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="m6 9 6 6 6-6"/></svg>';
    trigger.appendChild(value); trigger.appendChild(chev);
    var list = document.createElement("ul"); list.className = "smenu-list"; list.id = id + "-list"; list.setAttribute("role", "listbox"); list.tabIndex = -1; list.hidden = true;

    select.removeAttribute("required");
    select.parentNode.insertBefore(wrap, select);
    wrap.appendChild(select); wrap.appendChild(trigger); wrap.appendChild(list);
    select.classList.add("smenu-native"); select.tabIndex = -1; select.setAttribute("aria-hidden", "true");

    var items = [], active = -1, typed = "", typedAt = 0;

    Array.prototype.forEach.call(select.options, function (opt, i) {
      var li = document.createElement("li"); li.setAttribute("role", "option"); li.id = id + "-o" + i; li.dataset.index = i;
      li.className = "smenu-option" + (opt.value === "" ? " is-placeholder" : "");
      var text = document.createElement("span"); text.textContent = opt.textContent; li.appendChild(text);
      var tick = document.createElement("span"); tick.className = "smenu-tick"; tick.setAttribute("aria-hidden", "true");
      tick.innerHTML = '<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 5 5L20 7"/></svg>';
      li.appendChild(tick);
      if (opt.disabled) { li.setAttribute("aria-disabled", "true"); li.classList.add("is-disabled"); }
      li.addEventListener("mousedown", function (e) { e.preventDefault(); });
      li.addEventListener("click", function () { if (!opt.disabled) { choose(i); } });
      li.addEventListener("mousemove", function () { setActive(i); });
      list.appendChild(li); items.push(li);
    });

    function paint() {
      var opt = select.options[select.selectedIndex];
      value.textContent = opt ? opt.textContent : "";
      wrap.classList.toggle("is-empty", !opt || opt.value === "");
      items.forEach(function (li, i) { li.setAttribute("aria-selected", i === select.selectedIndex ? "true" : "false"); });
    }
    function setActive(i) {
      if (i < 0 || i >= items.length) { return; }
      if (items[active]) { items[active].classList.remove("is-active"); }
      active = i; items[i].classList.add("is-active");
      trigger.setAttribute("aria-activedescendant", items[i].id);
      var top = items[i].offsetTop, bottom = top + items[i].offsetHeight;
      if (top < list.scrollTop) { list.scrollTop = top; } else if (bottom > list.scrollTop + list.clientHeight) { list.scrollTop = bottom - list.clientHeight; }
    }
    function step(from, dir) {
      var i = from + dir;
      while (i >= 0 && i < items.length && items[i].classList.contains("is-disabled")) { i += dir; }
      return i >= 0 && i < items.length ? i : from;
    }
    function open() {
      if (!list.hidden || select.disabled) { return; }
      document.querySelectorAll(".smenu.is-open .smenu-trigger").forEach(function (t) { if (t !== trigger) { t.click(); } });
      list.hidden = false; wrap.classList.add("is-open"); trigger.setAttribute("aria-expanded", "true");
      var rect = trigger.getBoundingClientRect(), need = Math.min(list.scrollHeight, 264) + 14;
      wrap.classList.toggle("opens-up", window.innerHeight - rect.bottom < need && rect.top > window.innerHeight - rect.bottom);
      setActive(select.selectedIndex >= 0 ? select.selectedIndex : 0);
    }
    function close() {
      if (list.hidden) { return; }
      list.hidden = true; wrap.classList.remove("is-open"); trigger.setAttribute("aria-expanded", "false"); trigger.removeAttribute("aria-activedescendant");
    }
    function choose(i) {
      var changed = select.selectedIndex !== i;
      select.selectedIndex = i; paint(); close(); trigger.focus();
      if (changed) { select.dispatchEvent(new Event("change", { bubbles: true })); }
    }

    trigger.addEventListener("click", function () { if (list.hidden) { open(); } else { close(); } });
    outsideClosers.push({ wrap: wrap, close: close });
    trigger.addEventListener("keydown", function (e) {
      var k = e.key;
      if (k === "ArrowDown" || k === "ArrowUp") {
        e.preventDefault();
        if (list.hidden) { open(); } else { setActive(step(active, k === "ArrowDown" ? 1 : -1)); }
      } else if (k === "Home" && !list.hidden) { e.preventDefault(); setActive(step(-1, 1)); }
      else if (k === "End" && !list.hidden) { e.preventDefault(); setActive(step(items.length, -1)); }
      else if (k === "Enter" || k === " ") {
        if (!list.hidden) { e.preventDefault(); if (active >= 0) { choose(active); } }
        else if (k === " ") { e.preventDefault(); open(); }
      } else if (k === "Escape") { if (!list.hidden) { e.preventDefault(); e.stopPropagation(); close(); } }
      else if (k === "Tab") { close(); }
      else if (k.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
        var now = Date.now(); typed = (now - typedAt > 700 ? "" : typed) + k.toLowerCase(); typedAt = now;
        for (var n = 0; n < items.length; n++) {
          if (!items[n].classList.contains("is-disabled") && items[n].textContent.toLowerCase().indexOf(typed) === 0) { if (list.hidden) { open(); } setActive(n); break; }
        }
      }
    });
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
