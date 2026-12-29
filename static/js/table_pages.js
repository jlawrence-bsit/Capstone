/* Pages of every table whose rows are all on the page: 25 rows at a time (services/shared/listing.py ROWS_PER_PAGE), with
   the page bar under it only when there are more. Lists the server cuts into pages never have more rows than that.
   - Nothing to set for a table: any .card-table gets it, also one added later or loaded by a search.
   - A row hidden by a search or a filter ([hidden]) does not count. When other rows match, the first page shows again.
   - A heading between the rows (a day, one cell over all the columns) is not a record: it goes with the row under it.
   - Rows of other pages stay in the table (.off-page), so ticks, totals and what is typed in them are kept and sent.
     Printing shows every row.
   Left out: tables being filled in row by row (.sd-form), and the sheets of a document, which are not .card-table. */
(function () {
  "use strict";
  var TABLES = "table.card-table:not(.sd-form, .is-measuring)";
  var template = document.getElementById("table-pager");
  if (!template) return;
  var SIZE = +template.dataset.rows, states = new WeakMap();

  function isHeading(row) { return row.cells.length === 1 && row.cells[0].matches("th[colspan]"); }
  function matching(table) {
    return Array.from(table.tBodies[0].rows).filter(function (row) { return !row.hidden && !row.classList.contains("col-sizer") && !isHeading(row); });
  }

  function show(table, state) {
    var rows = state.rows, pages = Math.max(1, Math.ceil(rows.length / SIZE)), before = state.shown;
    state.page = Math.min(Math.max(1, state.page), pages);
    rows.forEach(function (row, i) { row.classList.toggle("off-page", Math.floor(i / SIZE) !== state.page - 1); });
    Array.from(table.tBodies[0].rows).filter(isHeading).forEach(function (heading) {
      var next = heading.nextElementSibling;
      heading.classList.toggle("off-page", !!next && next.classList.contains("off-page"));
    });
    if (pages > 1 && !state.bar) addBar(table, state);
    if (state.bar) {
      state.bar.hidden = pages === 1;
      state.bar.querySelector(".pager-now").textContent = "Page " + state.page.toLocaleString("en-US") + " of " + pages.toLocaleString("en-US");
      state.bar.querySelector("[data-page-step='-1']").disabled = state.page === 1;
      state.bar.querySelector("[data-page-step='1']").disabled = state.page === pages;
    }
    state.shown = state.page;
    if (before && before !== state.page) table.dispatchEvent(new CustomEvent("page-change", { bubbles: true }));
  }

  function addBar(table, state) {
    state.bar = template.content.firstElementChild.cloneNode(true);
    var after = table.closest(".table-wrap") || table, next = after.nextElementSibling;
    if (next && next.matches("[data-hscroll]")) after = next;  // the sideways scrollbar belongs to the table
    after.after(state.bar);
    state.bar.addEventListener("click", function (event) {
      var step = event.target.closest("[data-page-step]");
      if (!step) return;
      go(table, state.page + +step.dataset.pageStep);
      if (table.getBoundingClientRect().top < 0) table.scrollIntoView({ block: "start" });  // the first rows of the new page
    });
  }

  function refresh(table) {
    var state = states.get(table);
    if (!state) return;
    var rows = matching(table);
    if (rows.length === state.rows.length && rows.every(function (row, i) { return row === state.rows[i]; })) return;
    state.rows = rows;
    state.page = 1;
    show(table, state);
  }
  function go(table, page) {
    var state = states.get(table);
    if (!state) return;
    state.page = page;
    show(table, state);
  }
  // The page a row is on, e.g. for a field in it that is not filled in right.
  function reveal(row) {
    var table = row.closest("table"), state = table && states.get(table);
    if (state && row.classList.contains("off-page")) go(table, Math.floor(state.rows.indexOf(row) / SIZE) + 1);
  }

  function watch(root) {
    var tables = Array.from(root.querySelectorAll(TABLES));
    if (root.matches(TABLES)) tables.push(root);
    tables.forEach(function (table) {
      if (states.has(table) || !table.tBodies[0]) return;
      states.set(table, { rows: [], page: 1, shown: 0, bar: null });
      refresh(table);
      new MutationObserver(function () { refresh(table); })
        .observe(table.tBodies[0], { childList: true, subtree: true, attributes: true, attributeFilter: ["hidden"] });
      table.addEventListener("invalid", function (event) { reveal(event.target.closest("tr")); }, true);
    });
  }

  window.tablePages = {
    refresh: refresh, go: go, reveal: reveal,
    current: function (table) { var state = states.get(table); return state ? state.page : 1; }
  };
  watch(document.body);
  // Runs before the page is drawn, so the rows of the other pages are never seen.
  new MutationObserver(function (changes) {
    changes.forEach(function (change) {
      change.addedNodes.forEach(function (node) { if (node.nodeType === 1 && node.isConnected && !node.closest("table:not(:scope)")) watch(node); });
    });
  }).observe(document.body, { childList: true, subtree: true });
})();
