/* Table rows of one height (css/table_rows.css): finds the cells whose text is cut off, in every table and also after a
   search, a filter or another page has loaded. A click on one (or Enter) opens its row in place, another closes it. */
(function () {
  "use strict";
  var CELLS = "tbody > tr > td:not(.empty, [colspan], .col-actions, .pick-cell)";
  var wide = window.matchMedia("(min-width: 761px)");
  var MORE = "Click to show the full text", LESS = "Click to show less";
  var waiting = new Set();

  /* ---- Which cells are cut off ---- */
  function cutOff(cell) {
    var parts = [cell].concat(Array.from(cell.querySelectorAll(":not(svg, svg *, input, select, textarea, button)"))), found = "";
    for (var i = 0; i < parts.length; i++) {
      var part = parts[i];
      if (!part.clientWidth) continue;  // plain inline text: its cell answers for it
      if (part !== cell && part.scrollHeight > part.clientHeight + 6) return "below";
      if (part.scrollWidth > part.clientWidth + 1) found = "end";
    }
    return found;
  }

  function mark(table) {
    if (table.closest("dialog") || table.matches(".acq-form .sheet:not(.sheet-view)")) return;
    var cells = Array.from(table.querySelectorAll(CELLS)).filter(function (cell) { return !cell.parentElement.classList.contains("is-open"); });
    var cuts = cells.map(function (cell) { return wide.matches && !cell.querySelector("input:not([type=hidden]), select, textarea") ? cutOff(cell) : ""; });
    cells.forEach(function (cell, i) {
      var cut = cuts[i], was = cell.classList.contains("is-cut");
      cell.classList.toggle("is-cut", !!cut);
      cell.classList.toggle("is-cut-below", cut === "below");
      if (cut && !was && !cell.closest("tr[data-open]")) {
        cell.tabIndex = 0;
        if (!cell.title && !cell.querySelector("[title], [data-desc-tip]") && !cell.matches("[data-desc-tip]")) { cell.title = MORE; cell.dataset.cutTitle = ""; }
      } else if (!cut && was) {
        cell.removeAttribute("tabindex");
        if ("cutTitle" in cell.dataset) { cell.removeAttribute("title"); delete cell.dataset.cutTitle; }
      }
    });
  }

  function later(table) {
    if (!waiting.size) requestAnimationFrame(function () {
      var tables = Array.from(waiting);
      waiting.clear();
      tables.forEach(function (one) { if (one.isConnected) mark(one); });
    });
    waiting.add(table);
  }

  var sizes = new ResizeObserver(function (changes) { changes.forEach(function (change) { later(change.target); }); });
  function watch(root) {
    if (root.matches && root.matches("table")) sizes.observe(root);
    root.querySelectorAll("table").forEach(function (table) { sizes.observe(table); });
  }
  watch(document.body);
  new MutationObserver(function (changes) {
    changes.forEach(function (change) {
      var table = change.target.nodeType === 1 && change.target.closest("table");
      if (table) later(table);
      change.addedNodes.forEach(function (node) { if (node.nodeType === 1) watch(node); });
    });
  }).observe(document.body, { childList: true, subtree: true });

  /* ---- Open a row in place, and close it again ---- */
  function toggle(cell) {
    var row = cell.parentElement, open = row.classList.toggle("is-open");
    row.querySelectorAll("[data-cut-title]").forEach(function (one) { one.title = open ? LESS : MORE; });
    if (!open) later(row.closest("table"));
  }

  /* Links, buttons and boxes in a cell keep doing what they do; so does a row that opens its record (the Archive). */
  function cellOf(event) {
    var cell = event.target.closest && event.target.closest("td.is-cut");
    if (!cell || event.defaultPrevented || cell.closest("tr[data-open]")) return null;
    var control = event.target.closest("a, button, input, select, textarea, label, summary");
    return control && cell.contains(control) ? null : cell;
  }
  document.addEventListener("click", function (event) {
    var cell = cellOf(event);
    if (cell && !String(window.getSelection())) toggle(cell);
  });
  document.addEventListener("keydown", function (event) {
    if ((event.key === "Enter" || event.key === " ") && event.target.matches && event.target.matches("td.is-cut") && cellOf(event)) {
      event.preventDefault();
      toggle(event.target);
    }
  });
})();
