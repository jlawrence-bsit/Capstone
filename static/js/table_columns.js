/* Column widths of every table, worked out the same way everywhere: also for tables made from an imported file, and for
   any table added later (nothing to set for them).
   - A column is as wide as its heading and its longest value need; the room that is left is shared equally, so the
     space between the columns is the same all along the table.
   - Columns of one kind (dates, statuses, numbers, names) have the same least width in every table (KINDS), also when their
     cells are empty, and there is always the same space between two of them (GAP).
   - Long texts give way first when the page is narrow; what does not fit ends in "..." (table_rows.js).
     A table with data-fit first brings its columns closer together (.is-close).
     The values of a data-whole column (its heading has it) are never cut.
     A table whose columns do not fit with these widths slides sideways, and its actions stay in view (.is-sliding).
   - The widths stay the same on every page of a list and while it is searched or filtered.
   The widths in css/tables.css and css/table_rows.css only stand until this has run. Phones show rows as cards: no widths.
   Left out: sheets being filled in, whose cells grow with what is typed, and data-own-columns. */
(function () {
  "use strict";
  var LEFT_OUT = "[role=presentation], [data-own-columns], .acq-form .sheet:not(.sheet-view), dialog table, .is-measuring";
  var KINDS = [  // [heading, least width]; the first one that fits
    [/^#$/, 64],
    [/\b(description|particulars|details|remarks|work done|specifications?)\b/i, 200],
    [/\b(date|time|updated?|created|deleted|uploaded|published|imported|registered|last|next|due|deadline|signed|recorded|latest)\b/i, 140],
    [/\b(name|title|item|office|location|building|person|user|assigned|performed|account|record|file|work|supplier|category|property|code)\b/i, 150],
    [/\b(status|condition|severity|type|state|progress|interval)\b/i, 130],
    [/\bid$|^(no\.?|qty|quantity|items?|rows|pcs|pc (#|no\.?)|size|unit|times|total|count|order|added|skipped|removed|active|pending|records|average|slowest|opened|failed)$/i, 100]
  ];
  var LEAST = 120, CLOSE = 100, GAP = 32, TEXT = 260, TEXT_LEAST = 220, TEXT_SHORT = 170, TEXT_MOST = 420, EXTRA_ACTIONS = 36, CLOSER = 18, YIELDS = 110;
  var wide = window.matchMedia("(min-width: 761px)");
  var known = {};  // list -> what its columns need

  function headings(table) {
    var row = table.tHead && table.tHead.rows.length === 1 && table.tHead.rows[0];
    var cells = row ? Array.from(row.cells) : [];
    if (cells.length < 2 || cells.some(function (cell) { return cell.colSpan > 1; })) return null;
    return cells;
  }
  function bodyRows(table, columns) {
    return Array.from(table.tBodies).reduce(function (all, body) { return all.concat(Array.from(body.rows)); }, [])
      .filter(function (row) { return row.cells.length === columns; });
  }
  // Every row of the list is on the page (or its widest values are: .col-sizer), so nothing has to be remembered.
  function complete(table) { return table.matches("[data-filter-table], [data-import-rows]") || !!table.querySelector(".col-sizer"); }
  function nameOf(table, heads) {
    return "columns-3:" + location.pathname + "|" + heads.map(function (head) { return head.textContent.trim(); }).join("|");
  }

  /* What each column needs, measured on a copy that is never seen: the headings and, for each column, its longest values. */
  function measure(table, heads) {
    var rows = bodyRows(table, heads.length), chosen = new Set(rows.slice(0, 1));
    heads.forEach(function (_, at) {
      var action = heads[at].matches(".col-actions, :last-child");
      rows.map(function (row) { return [action ? row.cells[at].innerHTML.length : row.cells[at].textContent.trim().length, row]; })
        .sort(function (a, b) { return b[0] - a[0]; }).slice(0, 4).forEach(function (pair) { chosen.add(pair[1]); });
    });
    var copy = table.cloneNode(false), head = table.tHead.cloneNode(true), body = table.tBodies[0] ? table.tBodies[0].cloneNode(false) : null;
    copy.removeAttribute("id");
    copy.removeAttribute("style");
    copy.classList.remove("is-balanced", "is-sliding", "is-close");
    copy.classList.add("is-measuring");
    copy.setAttribute("aria-hidden", "true");
    copy.append(head);
    if (body) {
      chosen.forEach(function (row) {
        var twin = row.cloneNode(true);
        twin.hidden = false;
        twin.classList.remove("is-open", "col-sizer", "off-page");
        body.append(twin);
      });
      copy.append(body);
    }
    Array.from(copy.tHead.rows[0].cells).forEach(function (cell) { cell.style.removeProperty("width"); });
    copy.querySelectorAll("[name], [id]").forEach(function (one) { one.removeAttribute("name"); one.removeAttribute("id"); });
    table.parentNode.append(copy);
    var line = Array.from(copy.tHead.rows[0].cells), width = function (cell) { return Math.ceil(cell.getBoundingClientRect().width); };
    if (body) body.style.display = "none";
    var heading = line.map(width);
    copy.classList.add("is-wrapping");
    var word = line.map(width);
    copy.classList.remove("is-wrapping");
    if (body) body.style.display = "";
    copy.tHead.classList.add("is-flat");
    var value = line.map(width);
    copy.remove();
    return heads.map(function (cell, at) {
      var text = cell.textContent.trim(), pick = cell.matches(".pick-cell") || (!text && !!cell.querySelector("input"));
      var action = cell.matches(".col-actions") || /^(actions?|review|view)$/i.test(text);
      var kind = KINDS.find(function (one) { return one[0].test(text); });
      // The copy has no space inside its cells: every column of every table gets the same.
      return { pick: pick, action: action, whole: cell.hasAttribute("data-whole"), hidden: !cell.getClientRects().length, heading: heading[at] + GAP, word: word[at] + GAP, value: value[at] + (pick ? 0 : GAP),
               least: pick ? 46 : action ? 100 : kind ? kind[1] : LEAST };
    });
  }

  function needsOf(table, heads) {
    var name = nameOf(table, heads), every = complete(table), rows = bodyRows(table, heads.length).length;
    var kept = known[name];
    if (!every && !kept) {
      try { kept = JSON.parse(sessionStorage.getItem(name) || "null"); } catch (e) { kept = null; }
      if (kept && kept.columns.length !== heads.length) kept = null;
      if (kept) known[name] = kept;
    }
    // A search that left a few rows does not decide the widths of the whole list.
    if (kept && (every ? kept.rows === rows : kept.rows >= 5 || rows <= kept.rows)) return kept.columns;
    known[name] = { rows: rows, columns: measure(table, heads) };
    if (!every && fontsReady) {
      try { sessionStorage.setItem(name, JSON.stringify(known[name])); } catch (e) { /* storage off */ }
    }
    return known[name].columns;
  }

  /* The widths, in pixels, for a table with this much room. No column gets less than CLOSE, and no text is closer
     to the next one than GAP: a table that does not fit then slides sideways. */
  function share(columns, room) {
    function sum(list) { return list.reduce(function (a, b) { return a + b; }, 0); }
    function whole(c) { return Math.max(c.least, c.value); }  // actions and boxes are never cut
    var fixed = function (c) { return c.action || c.pick; };
    var full = columns.map(function (c) { return fixed(c) ? whole(c) : Math.max(c.least, Math.min(c.value, TEXT), c.heading); });
    var wrapped = columns.map(function (c) { return fixed(c) ? whole(c) : Math.max(c.least, Math.min(c.value, TEXT), c.word); });  // headings on two lines
    var tight = columns.map(function (c, i) { return fixed(c) ? wrapped[i] : Math.max(c.least, Math.min(c.value, TEXT_LEAST), c.word); });  // and long texts cut
    // Columns with short values give their spare room, down to CLOSE, before the table slides for a few pixels.
    // (A small table in a narrow panel: down to what its texts need.)
    var floor = columns.length <= 5 ? 0 : CLOSE;
    function closest(text) { return columns.map(function (c, i) { return fixed(c) ? wrapped[i] : Math.max(Math.min(c.least, floor), c.whole ? c.value : Math.min(c.value, text), c.word); }); }
    var close = closest(TEXT_LEAST), short = closest(TEXT_SHORT);
    if (sum(close) > room && sum(short) <= room) close = short;  // long texts give a little more, so nothing is hidden behind the actions
    // It slides: a little, with headings on two lines and long texts cut, when that nearly fits; else with full widths.
    if (sum(close) > room && sum(tight) <= room * 1.2) return tight;
    if (sum(close) > room) return columns.map(function (c, i) { return fixed(c) ? full[i] : Math.max(full[i], Math.min(c.value, 340)); });
    var widths = sum(full) <= room ? full : sum(wrapped) <= room ? wrapped : sum(tight) <= room ? tight : close;
    var wish = widths === close ? tight : widths === tight ? wrapped : widths === wrapped ? full : null;
    function grow(limits) {  // the room that is left, in equal parts, each column up to its limit
      for (var turn = 0; turn < 30; turn++) {
        var left = room - sum(widths), open = columns.map(function (_, i) { return i; }).filter(function (i) { return widths[i] < limits[i] - .5; });
        if (left < 1 || !open.length) return;
        open.forEach(function (i) { widths[i] = Math.min(limits[i], widths[i] + left / open.length); });
      }
    }
    widths = widths.slice();
    if (wish) grow(wish);
    grow(columns.map(function (c, i) { return c.action || c.pick ? widths[i] : Math.max(widths[i], Math.min(c.value + 4, TEXT_MOST)); }));  // texts still cut
    grow(columns.map(function (c, i) { return c.pick ? widths[i] : c.action ? widths[i] + EXTRA_ACTIONS : Infinity; }));
    return widths;
  }

  function clear(table) {
    var group = table.querySelector(":scope > colgroup[data-balanced]");
    if (!group) return;
    group.remove();
    table.classList.remove("is-balanced", "is-sliding", "is-close");
    ["table-layout", "width", "min-width"].forEach(function (name) { table.style.removeProperty(name); });
    Array.from(table.tHead.rows[0].cells).forEach(function (cell) { cell.style.removeProperty("width"); });
  }

  function balance(table) {
    if (!table.isConnected || table.matches(LEFT_OUT) || table.closest("dialog")) return;
    var heads = headings(table);
    if (!heads) return;
    if (!wide.matches) { clear(table); return; }
    var room = table.parentNode.clientWidth - parseFloat(getComputedStyle(table.parentNode).paddingLeft) - parseFloat(getComputedStyle(table.parentNode).paddingRight);
    if (room < 200 || !table.getClientRects().length) return;  // not shown now: when it is, its size changes
    var needs = needsOf(table, heads), columns = needs.filter(function (c) { return !c.hidden; });
    heads = heads.filter(function (_, i) { return !needs[i].hidden; });
    function sum(list) { return list.reduce(function (a, b) { return a + b; }, 0); }
    var widths = share(columns, room), near = false;
    if (table.matches("[data-fit]") && sum(widths) > room + 1) {
      // Then, on a small screen, short columns only get what they need and the text of a data-yields column is cut sooner.
      near = [84, 0].some(function (least) {
        var closer = share(columns.map(function (c, i) {
          var value = c.value - CLOSER;
          if (!least && heads[i].hasAttribute("data-yields")) value = Math.min(value, YIELDS);
          return c.pick ? c : Object.assign({}, c, { heading: c.heading - CLOSER, word: c.word - CLOSER, value: value, least: least });
        }), room);
        if (sum(closer) > room + 1) return false;
        widths = closer;
        return true;
      });
    }
    var total = Math.max(room, sum(widths));
    var shares = widths.map(function (w) { return (w / total * 100).toFixed(3) + "%"; }), key = Math.round(total) + (near ? "c" : "") + ":" + shares.join();
    var group = table.querySelector(":scope > colgroup[data-balanced]");
    if (group && group.dataset.balanced === key && table.style.minWidth && heads[0].style.width) return;
    table.querySelectorAll(":scope > colgroup").forEach(function (one) { one.remove(); });
    group = document.createElement("colgroup");
    group.dataset.balanced = key;
    shares.forEach(function (w, i) {
      var col = document.createElement("col");
      col.style.width = w;
      group.append(col);
      heads[i].style.setProperty("width", w, "important");  // over the widths of the stylesheets
    });
    table.prepend(group);
    table.style.setProperty("table-layout", "fixed", "important");
    table.style.setProperty("width", "100%", "important");
    var slides = total > room + 1;
    table.classList.add("is-balanced");
    table.classList.toggle("is-sliding", slides);
    table.classList.toggle("is-close", near);
    if (slides && getComputedStyle(table.parentNode).overflowX === "visible") table.parentNode.style.overflowX = "auto";
    table.style.setProperty("min-width", total > room + 1 ? Math.round(total) + "px" : "0px", "important");
  }

  var fontsReady = !document.fonts || document.fonts.status === "loaded";
  function all() { document.querySelectorAll("table").forEach(balance); }

  var rooms = new ResizeObserver(function (changes) {
    changes.forEach(function (change) { change.target.querySelectorAll(":scope > table").forEach(balance); });
  });
  function watch(root) {
    var tables = Array.from(root.querySelectorAll("table"));
    if (root.matches("table")) tables.push(root);
    tables.forEach(function (table) {
      if (!table.isConnected || table.matches(LEFT_OUT)) return;
      balance(table);
      rooms.observe(table.parentNode);
    });
  }
  watch(document.body);
  // Runs before the page is drawn again, so a list that was just reloaded never shows other widths first.
  new MutationObserver(function (changes) {
    var touched = new Set();
    changes.forEach(function (change) {
      var table = change.target.nodeType === 1 && change.target.closest("table");
      if (table) touched.add(table);
      change.addedNodes.forEach(function (node) { if (node.nodeType === 1 && node.isConnected && !node.closest("table:not(:scope)")) watch(node); });
    });
    touched.forEach(balance);
  }).observe(document.body, { childList: true, subtree: true });
  wide.addEventListener("change", all);
  if (!fontsReady) document.fonts.ready.then(function () { fontsReady = true; known = {}; all(); });
})();
