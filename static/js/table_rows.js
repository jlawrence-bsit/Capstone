/* Table rows of one height (css/table_rows.css): finds the cells whose text is cut off, in every table and also after a
   search, a filter or another page has loaded. A click on one (or Enter) opens its row in place, another closes it.
   In a row that opens its record (js/open_row.js) a click always does that: resting the mouse on the text shows it in full. */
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

  /* ---- Nothing is shown in halves ---- */
  var MARKS = '.pill, [class*="tag"], [class*="badge"], [class*="chip"]';  // the same as in table_rows.css

  // A mark that runs out of the side of its cell goes on a line of its own, under the text.
  function marksOut(cell) {
    var marks = cell.querySelectorAll(MARKS);
    if (!marks.length) return false;
    var edge = cell.getBoundingClientRect().right - parseFloat(getComputedStyle(cell).paddingRight) + 1;
    return Array.from(marks).some(function (one) { return one.getClientRects().length && one.getBoundingClientRect().right > edge; });
  }

  // Anything drawn as a box (a background or a border), whatever its class.
  function drawn(one) {
    var look = getComputedStyle(one);
    return look.backgroundColor !== "rgba(0, 0, 0, 0)" || parseFloat(look.borderBottomWidth) > 0;
  }

  // The height that ends after the last whole line or mark of a block that is taller than its row (0: it fits).
  function wholeLines(block) {
    if (block.scrollHeight <= block.clientHeight + 1) return 0;
    var box = block.getBoundingClientRect(), end = box.bottom, lines = [], range = document.createRange();
    var walk = document.createTreeWalker(block, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT), node;
    while ((node = walk.nextNode())) {
      if (node.nodeType === 1) {
        if (drawn(node)) lines.push([node.getBoundingClientRect(), 1]);
      } else if (node.data.trim()) {
        range.selectNodeContents(node);
        Array.from(range.getClientRects()).forEach(function (rect) { lines.push([rect, 4]); });  // 4: the empty space under the letters
      }
    }
    lines.sort(function (a, b) { return b[0].bottom - a[0].bottom; }).forEach(function (line) {
      if (line[0].height && line[0].bottom > end + line[1] && line[0].top < end) end = line[0].top;
    });
    return end > box.top + 8 && end < box.bottom ? Math.floor(end - box.top) : 0;
  }

  function fit(table) {
    table.querySelectorAll(".has-marks-below").forEach(function (cell) { cell.classList.remove("has-marks-below"); cell.style.removeProperty("--mark-side"); });
    table.querySelectorAll("[data-fits]").forEach(function (block) { block.style.removeProperty("--row-fits"); delete block.dataset.fits; });
    table.querySelectorAll("[data-drawn]").forEach(function (block) { delete block.dataset.drawn; });
    table.querySelectorAll(".is-long-mark").forEach(function (one) { one.classList.remove("is-long-mark"); });
    if (!wide.matches) return;
    var cells = Array.from(table.querySelectorAll(CELLS)).filter(function (cell) {
      return !cell.parentElement.classList.contains("is-open") && !cell.querySelector("input:not([type=hidden]), select, textarea");
    });
    cells.filter(marksOut).forEach(function (cell) {
      if (/center/.test(getComputedStyle(cell).textAlign)) cell.style.setProperty("--mark-side", "auto");
      cell.classList.add("has-marks-below");
    });
    var blocks = cells.reduce(function (all, cell) { return all.concat(Array.from(cell.querySelectorAll(":scope > :is(div, p, ul)"))); }, []);
    cells.forEach(function (cell) {
      cell.querySelectorAll(MARKS).forEach(function (one) { if (one.clientWidth && one.scrollWidth > one.clientWidth + 1 && !one.querySelector("[class*=name]")) one.classList.add("is-long-mark"); });
    });
    blocks.filter(function (block) {
      return block.scrollHeight > block.clientHeight + 1 && Array.from(block.querySelectorAll("*")).some(drawn);
    }).forEach(function (block) { block.dataset.drawn = ""; });
    var heights = blocks.map(wholeLines);
    blocks.forEach(function (block, i) {
      if (heights[i]) { block.style.setProperty("--row-fits", heights[i] + "px"); block.dataset.fits = ""; }
    });
  }

  function mark(table) {
    if (!table.matches(".budget-sheet, .acq-form .sheet:not(.sheet-view), .is-measuring")) fit(table);
    if (table.closest("dialog") || table.matches(".budget-sheet, .acq-form .sheet:not(.sheet-view)")) return;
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

  document.addEventListener("page-change", function (event) { if (event.target.matches("table")) later(event.target); });

  /* ---- Open a row in place, and close it again ---- */
  function toggle(cell) {
    var row = cell.parentElement, open = row.classList.toggle("is-open");
    row.querySelectorAll("[data-cut-title]").forEach(function (one) { one.title = open ? LESS : MORE; });
    later(row.closest("table"));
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

  /* ---- The full text beside a cell, when the mouse rests on it ----
     For the cells of a row that opens its record, and for [data-desc-tip] (its data-tip, or its own text when it is cut off).
     It waits a moment, takes no clicks, and is gone as soon as the mouse is pressed or leaves. */
  var REST = 350, hovers = window.matchMedia("(hover: hover)");
  var tip = null, shownFor = null, timer = null;

  function tipCell(target) {
    if (!target.closest || !hovers.matches) return null;
    var cell = target.closest("[data-desc-tip], tr:is([data-open], [data-expand]) > td.is-cut");
    if (!cell || target.closest(".col-actions")) return null;
    if (cell.hasAttribute("data-tip")) return cell;
    var titled = target.closest("[title]");
    if (titled && cell.contains(titled)) return null;  // the browser shows that one
    return cell.closest("td.is-cut") || cell.scrollWidth > cell.clientWidth + 1 ? cell : null;
  }
  function showTip(cell) {
    var text = (cell.getAttribute("data-tip") || cell.innerText || "").trim().replace(/\n{2,}/g, "\n");
    if (!text || !cell.isConnected) return;
    if (!tip) {
      tip = document.createElement("div");
      tip.className = "desc-tip";
      tip.id = "cell-tip";
      tip.setAttribute("role", "tooltip");
    }
    if (!tip.isConnected) document.body.appendChild(tip);
    tip.textContent = text;
    tip.hidden = false;
    cell.setAttribute("aria-describedby", tip.id);
    var at = cell.getBoundingClientRect(), gap = 4, below = at.bottom + gap;
    tip.style.left = Math.max(8, Math.min(at.left, window.innerWidth - tip.offsetWidth - 8)) + "px";
    tip.style.top = Math.max(8, below + tip.offsetHeight <= window.innerHeight - 8 ? below : at.top - gap - tip.offsetHeight) + "px";
    tip.classList.add("is-shown");
  }
  function hideTip() {
    clearTimeout(timer);
    if (shownFor) shownFor.removeAttribute("aria-describedby");
    shownFor = null;
    if (tip) { tip.classList.remove("is-shown"); tip.hidden = true; }
  }
  document.addEventListener("mouseover", function (event) {
    var cell = tipCell(event.target);
    if (cell === shownFor) return;
    hideTip();
    if (!cell) return;
    shownFor = cell;
    timer = setTimeout(function () { showTip(cell); }, REST);
  });
  document.addEventListener("mouseleave", hideTip);
  ["mousedown", "click", "keydown", "scroll"].forEach(function (type) { window.addEventListener(type, hideTip, true); });
})();
