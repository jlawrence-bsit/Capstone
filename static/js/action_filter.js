/* Actions filter of the activity logs. Markup: action_filter() in templates/macros.html.

   - Every tick applies at once and the list stays open (js/app.js keeps it while the results reload behind it);
     quick ticks in a row are sent together.
   - The list shows the areas; the arrow opens the choices of one. An area's box takes or drops all of them.
   - The choice goes into one hidden field as CODE,CODE. A choice stands for one or more codes.
   - Keys: arrows move through the boxes, Right and Left open and close an area, Space ticks,
     Escape closes. */
(function () {
  "use strict";
  var PAUSE = 300;

  // One document listener for every filter: those replaced by an in-place page update are dropped.
  var open = [];
  document.addEventListener("click", function (e) {
    open = open.filter(function (f) { return f.root.isConnected; });
    open.slice().forEach(function (f) { if (!f.root.contains(e.target)) { f.close(); } });
  });

  function init(root) {
    if (root.dataset.afReady) { return; }
    root.dataset.afReady = "1";

    var field = root.querySelector("[data-af-value]");
    var trigger = root.querySelector(".af-trigger");
    var label = root.querySelector("[data-af-label]");
    var clear = root.querySelector("[data-af-clear]");
    var reset = root.querySelector("[data-af-reset]");
    var pop = root.querySelector(".af-pop");
    var noun = root.getAttribute("data-noun");
    var items = Array.prototype.slice.call(root.querySelectorAll(".af-item input"));
    var areas = Array.prototype.map.call(root.querySelectorAll(".af-area"), function (el) {
      return {
        el: el,
        name: el.getAttribute("aria-label"),
        box: el.querySelector("[data-af-area]"),       // not there for an area of one choice, or the only area
        more: el.querySelector("[data-af-more]"),
        items: items.filter(function (i) { return el.contains(i); })
      };
    });
    var timer = null;
    var entry = { root: root, close: close };

    function picked(list) { return list.filter(function (i) { return i.checked; }); }
    function nameOf(item) { return item.parentNode.querySelector("span").textContent; }

    function text() {
      var on = picked(items);
      if (!on.length) { return ""; }
      if (on.length === 1) { return nameOf(on[0]); }
      var whole = areas.filter(function (a) { return a.items.length === on.length && picked(a.items).length === on.length; })[0];
      return whole ? whole.name : on.length + " " + noun + "s";
    }

    function marks() {
      areas.forEach(function (a) {
        if (!a.box) { return; }
        var n = picked(a.items).length;
        a.box.checked = n === a.items.length;
        a.box.indeterminate = n > 0 && n < a.items.length;
      });
    }
    function unfold(area, on) {
      area.el.classList.toggle("is-open", on);
      area.more.setAttribute("aria-expanded", on ? "true" : "false");
    }

    function draw() {
      var t = text();
      label.textContent = t || root.getAttribute("data-all");
      trigger.title = t;
      root.classList.toggle("has-value", !!t);
      clear.hidden = !t;
      reset.disabled = !t;
      marks();
    }

    function send() {
      window.clearTimeout(timer);
      var value = picked(items).map(function (i) { return i.value; }).join(",");
      if (value === field.value) { return; }
      field.value = value;
      field.dispatchEvent(new Event("change", { bubbles: true }));
    }
    function later() { draw(); window.clearTimeout(timer); timer = window.setTimeout(send, PAUSE); }
    function none() { items.forEach(function (i) { i.checked = false; }); draw(); send(); }

    function show() {
      pop.hidden = false;
      root.classList.add("is-open");
      trigger.setAttribute("aria-expanded", "true");
      pop.style.left = ""; pop.style.right = "";
      // In line with the right side of the button, which stays put when the name on it changes (see components.css).
      if (pop.getBoundingClientRect().left < 8) { pop.style.right = "auto"; pop.style.left = (8 - root.getBoundingClientRect().left) + "px"; }
      open.push(entry);
    }

    function close() {
      if (pop.hidden) { return; }
      pop.hidden = true;
      root.classList.remove("is-open");
      trigger.setAttribute("aria-expanded", "false");
      open = open.filter(function (f) { return f !== entry; });
      send();
    }

    trigger.addEventListener("click", function () { if (pop.hidden) { show(); } else { close(); } });
    clear.addEventListener("click", function () { none(); trigger.focus(); });
    reset.addEventListener("click", none);
    root.querySelector("[data-af-done]").addEventListener("click", function () { trigger.focus(); close(); });

    // The boxes are not fields of the filter form: only send() speaks to it.
    pop.addEventListener("change", function (e) {
      e.stopPropagation();
      areas.forEach(function (a) {
        if (a.box === e.target) { a.items.forEach(function (i) { i.checked = a.box.checked; }); }
      });
      later();
    });
    areas.forEach(function (a) {
      if (a.more) { a.more.addEventListener("click", function () { unfold(a, !a.el.classList.contains("is-open")); }); }
    });

    root.addEventListener("keydown", function (e) {
      if (pop.hidden) { return; }
      if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); trigger.focus(); close(); return; }
      var side = e.key === "ArrowRight" || e.key === "ArrowLeft";
      var here = side && areas.filter(function (a) { return a.more && a.el.contains(e.target); })[0];
      if (here) {
        e.preventDefault();
        if (e.key === "ArrowLeft") { here.box.focus(); }
        unfold(here, e.key === "ArrowRight");
        return;
      }
      if (e.key !== "ArrowDown" && e.key !== "ArrowUp") { return; }
      var boxes = Array.prototype.filter.call(pop.querySelectorAll("input[type=checkbox]"), function (b) { return b.offsetParent; });
      var at = boxes.indexOf(document.activeElement), next = at + (e.key === "ArrowDown" ? 1 : -1);
      e.preventDefault();
      if (boxes[next]) { boxes[next].focus(); }
    });

    marks();
  }

  // Also used after an in-place page update (js/app.js).
  window.initActionFilters = function (root) {
    (root || document).querySelectorAll("[data-action-filter]").forEach(init);
  };
  window.initActionFilters(document);
})();
