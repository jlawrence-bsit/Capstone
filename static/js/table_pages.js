/* Pages of every table whose rows are all on the page: 25 rows at a time (services/shared/listing.py ROWS_PER_PAGE), or as
   many as the user chose, with the page bar under it only when there are more than 25.
   - A list the server cuts into pages has its own bar under it ([data-from-server], macros.html pager): left as it is.
   - Nothing to set for a table: any .card-table gets it, also one added later or loaded by a search.
   - A row hidden by a search or a filter ([hidden]) does not count. When other rows match, the first page shows again.
   - A heading between the rows (a day, one cell over all the columns) is not a record: it goes with the row under it.
   - What a row shows under itself (.row-content, js/open_row.js) is not a record either: it goes with the row above it.
   - Rows of other pages stay in the table (.off-page), so ticks, totals and what is typed in them are kept and sent.
     Printing shows every row.
   Left out: tables being filled in row by row (.sd-form), and the sheets of a document, which are not .card-table. */
(function () {
  "use strict";
  var TABLES = "table.card-table:not(.sd-form, .is-measuring)";
  var template = document.getElementById("table-pager");
  if (!template) return;
  var USUAL = +template.dataset.rows, chosen = +template.content.querySelector("select").value, states = new WeakMap();

  function isHeading(row) { return row.cells.length === 1 && row.cells[0].matches("th[colspan]"); }
  function matching(table) {
    return Array.from(table.tBodies[0].rows).filter(function (row) { return !row.hidden && !row.matches(".col-sizer, .row-content") && !isHeading(row); });
  }

  // The bar of a list that comes in pages from the server belongs to the last table before it.
  function fromServer(table) {
    var tables = Array.from(document.querySelectorAll(TABLES));
    return Array.from(document.querySelectorAll(".pager-bar[data-from-server]")).some(function (bar) {
      return tables.filter(function (one) { return one.compareDocumentPosition(bar) & Node.DOCUMENT_POSITION_FOLLOWING; }).pop() === table;
    });
  }
  function sizeFor(state) { return state.rows.length > USUAL ? chosen : USUAL; }

  function show(table, state) {
    var rows = state.rows, many = rows.length > USUAL && !fromServer(table), size = many ? sizeFor(state) : Infinity;
    var pages = Math.max(1, Math.ceil(rows.length / size)), before = state.shown;
    state.page = Math.min(Math.max(1, state.page), pages);
    rows.forEach(function (row, i) { row.classList.toggle("off-page", Math.floor(i / size) !== state.page - 1); });
    Array.from(table.tBodies[0].rows).filter(isHeading).forEach(function (heading) {
      var next = heading.nextElementSibling;
      heading.classList.toggle("off-page", !!next && next.classList.contains("off-page"));
    });
    Array.from(table.tBodies[0].querySelectorAll(":scope > .row-content")).forEach(function (content) {  // it goes with the row above it
      content.classList.toggle("off-page", content.previousElementSibling.classList.contains("off-page"));
    });
    if (many && !(state.bar && state.bar.isConnected)) addBar(table, state);  // a search can have replaced what is under the table
    if (state.bar) {
      state.bar.hidden = !many;
      state.bar.querySelector(".pager").hidden = pages === 1;  // all of them at once: only the rows per page stay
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
    var menu = state.bar.querySelector("select");
    menu.value = String(chosen);
    after.after(state.bar);
    if (window.enhanceSelectMenus) window.enhanceSelectMenus(state.bar);
    // Not a change to the form the table can be in, and nothing to load: the rows are all here.
    state.bar.addEventListener("change", function (event) { event.stopPropagation(); window.chooseRows(menu.value); });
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
    if (rows.length !== state.rows.length || !rows.every(function (row, i) { return row === state.rows[i]; })) {
      state.rows = rows;
      state.page = 1;
    } else if (!state.bar || state.bar.isConnected) return;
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
    if (state && row.classList.contains("off-page")) go(table, Math.floor(state.rows.indexOf(row) / sizeFor(state)) + 1);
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

  document.addEventListener("rows-chosen", function (event) {
    chosen = event.detail;
    document.querySelectorAll(TABLES).forEach(function (table) {
      var state = states.get(table);
      if (!state) return;
      state.page = 1;
      if (state.bar) {
        state.bar.querySelector("select").value = String(chosen);
        state.bar.querySelector("select").dispatchEvent(new Event("menu-sync"));
      }
      show(table, state);
    });
  });

  window.tablePages = {
    refresh: refresh, go: go, reveal: reveal,
    current: function (table) { var state = states.get(table); return state ? state.page : 1; }
  };
  watch(document.body);
  // Runs before the page is drawn, so the rows of the other pages are never seen.
  new MutationObserver(function (changes) {
    changes.forEach(function (change) {
      // A list loaded again without its page bar, while its table stayed.
      if (Array.from(change.removedNodes).some(function (node) { return node.nodeType === 1 && node.matches(".pager-bar"); })) {
        document.querySelectorAll(TABLES).forEach(refresh);
      }
      change.addedNodes.forEach(function (node) { if (node.nodeType === 1 && node.isConnected && !node.closest("table:not(:scope)")) watch(node); });
    });
  }).observe(document.body, { childList: true, subtree: true });
})();
