/* Dropdowns and calendars open above everything on the page, whole: a short table, a panel's edge or a scrolling area
   never cuts them off, and no record shows through or over them. Used by select_menu.js and date_range.js.
   floatOpen(box, anchor, end) shows `box` under `anchor` (above it when there is more room there), its right edge at the
   anchor's when `end`; it stays with the anchor while the page scrolls. floatClose(box) puts it back.
   A browser without popovers keeps the ordinary placement of the style sheets. */
(function () {
  "use strict";
  var GAP = 6, EDGE = 8, able = "showPopover" in HTMLElement.prototype, open = [];
  var USED = ["position", "inset", "margin", "min-width", "max-height"];

  function place(item) {
    var box = item.box, at = item.anchor.getBoundingClientRect();
    var width = document.documentElement.clientWidth, height = window.innerHeight;
    var below = height - at.bottom - GAP - EDGE, above = at.top - GAP - EDGE;
    box.style.setProperty("max-height", item.most || "none", "important");
    var need = box.offsetHeight, up = need > below && above > below;
    var room = Math.max(up ? above : below, 120);
    if (need > room) { box.style.setProperty("max-height", room + "px", "important"); box.style.overflowY = "auto"; }
    var left = item.end ? at.right - box.offsetWidth : at.left;
    if (left + box.offsetWidth > width - EDGE) { left = at.right - box.offsetWidth; }
    left = Math.max(EDGE, Math.min(left, width - box.offsetWidth - EDGE));
    var top = up ? at.top - GAP - Math.min(need, room) : at.bottom + GAP;
    box.style.setProperty("inset", top + "px auto auto " + left + "px", "important");
  }
  function follow(event) {
    open = open.filter(function (item) { return item.box.isConnected && item.anchor.isConnected; });
    open.forEach(function (item) { if (!event || !(event.target instanceof Node) || !item.box.contains(event.target)) { place(item); } });
  }
  window.addEventListener("scroll", follow, true);
  window.addEventListener("resize", follow);

  window.floatOpen = function (box, anchor, end) {
    if (!able) { return false; }
    var wide = Math.max(anchor.offsetWidth, box.querySelector(".smenu-find") ? 260 : 0);
    var most = getComputedStyle(box).maxHeight;
    box.setAttribute("popover", "manual");
    box.style.setProperty("position", "fixed", "important");
    box.style.setProperty("margin", "0", "important");
    if (box.getAttribute("role") === "listbox") { box.style.setProperty("min-width", wide + "px", "important"); }
    box.showPopover();
    var item = { box: box, anchor: anchor, end: !!end, most: most };
    open.push(item);
    place(item);
    return true;
  };
  window.floatClose = function (box) {
    if (!box.hasAttribute("popover")) { return; }
    open = open.filter(function (item) { return item.box !== box; });
    if (box.isConnected && box.matches(":popover-open")) { box.hidePopover(); }
    box.removeAttribute("popover");
    USED.forEach(function (name) { box.style.removeProperty(name); });
    box.style.overflowY = "";
  };
})();
