/* Delivery Monitoring: the items of a record (Add and Edit Record, a spreadsheet-like table) or the quantities of a
   new delivery (Update).
   - The Items List on Update follows the quantities as they are typed.
   - A quantity beyond what remains is flagged at once. The server checks everything again (services/delivery.py). */
(function () {
  "use strict";
  var form = document.querySelector("[data-delivery-form]");
  if (!form) { return; }
  var itemRows = form.querySelector("[data-item-rows]");
  var txItems = form.querySelector("[data-tx-items]");  // only on Update
  var maxRows = parseInt(form.getAttribute("data-max-rows"), 10) || 100;
  var addItem = form.querySelector("[data-add-item]");
  var count = 0;

  function all(root, selector) { return Array.prototype.slice.call(root.querySelectorAll(selector)); }
  function number(value) { var n = parseInt(value, 10); return isNaN(n) ? 0 : n; }
  function text(n) { return n.toLocaleString("en-US"); }

  /* A new, empty item row with its own key. */
  function newRow() {
    var uid = Date.now().toString(36) + (++count);
    var box = document.createElement("template");  // a <div> would drop table rows
    box.innerHTML = form.querySelector("[data-item-template]").innerHTML.replace(/__uid__/g, uid);
    var row = box.content.firstElementChild;
    itemRows.appendChild(row);
    return row;
  }

  function readItems() {
    return all(itemRows, "[data-item-row]").map(function (row) {
      return {
        row: row,
        ordered: number(row.querySelector("[data-item-quantity]").value),
        delivered: number(row.getAttribute("data-delivered"))
      };
    });
  }

  function syncItems() {
    var items = readItems(), filled = items.filter(function (item) { return !isBlank(item.row); });
    items.forEach(function (item, index) {
      // Blank rows are ignored when saving, but a record needs at least one item.
      var used = filled.indexOf(item) >= 0 || (!filled.length && !index);
      cells(item.row).forEach(function (cell) { cell.required = used; });
      item.row.querySelector("[data-item-delivered]").textContent = item.ordered ? text(item.delivered) : "";
      item.row.querySelector("[data-item-remaining]").textContent = item.ordered ? text(Math.max(0, item.ordered - item.delivered)) : "";
    });
    all(itemRows, "[data-remove-item]").forEach(function (button) { button.disabled = items.length < 2; });
    form.querySelector("[data-item-count]").textContent = filled.length;
    addItem.disabled = items.length >= maxRows;
  }

  /* Update: the Items List above shows the figures as they will be after saving. */
  function syncDelivery() {
    var problems = [], picks = all(form, "[data-tx-pick]"), chosen = {};
    picks.forEach(function (pick) { chosen[pick.value] = pick.checked; });
    all(txItems, "[data-tx-item]").forEach(function (row) {
      var input = row.querySelector("[data-tx-quantity]"), picked = chosen[row.getAttribute("data-tx-item")];
      var amount = picked ? Math.max(0, number(input.value)) : 0;
      row.hidden = !picked;  // only a chosen item has a row and a quantity
      input.disabled = !picked;
      input.required = picked;
      if (!picked) { input.value = ""; }
      var ordered = number(row.getAttribute("data-ordered")), before = number(row.getAttribute("data-delivered"));
      var unit = row.getAttribute("data-unit"), problem = "";
      if (amount > ordered - before) {
        problem = "Only " + text(ordered - before) + (unit ? " " + unit : "") + " of " + row.getAttribute("data-name") + " remaining.";
        problems.push(problem);
      }
      input.setCustomValidity(problem);
      input.classList.toggle("is-invalid", !!problem);

      var line = form.querySelector('[data-sheet-item="' + row.getAttribute("data-tx-item") + '"]'), bar = line.querySelector("progress");
      var delivered = Math.min(ordered, before + amount);
      var percent = delivered ? Math.max(1, Math.floor(delivered * 100 / ordered)) : 0;  // as in models.py
      line.querySelector("[data-item-delivered]").textContent = text(delivered);
      line.querySelector("[data-item-remaining]").textContent = text(ordered - delivered);
      line.querySelector("[data-item-percent]").textContent = percent + "%";
      bar.value = percent;
      bar.classList.toggle("dstatus-partial", delivered > 0 && delivered < ordered);
      bar.classList.toggle("dstatus-delivered", delivered === ordered);
    });
    var none = !picks.some(function (pick) { return pick.checked; });
    picks[0].setCustomValidity(none ? "Choose at least one item that was delivered." : "");
    var help = form.querySelector("[data-tx-help]");
    help.textContent = problems.join(" ");
    help.hidden = !problems.length;
  }
  function sync() { if (itemRows) { syncItems(); } else if (txItems) { syncDelivery(); } }

  /* The Item Name heading opens a checklist of the items; each ticked item gets a row with its own quantity. */
  function setUpDelivery() {
    var choose = form.querySelector("[data-tx-choose]"), menu = choose.querySelector("[data-tx-menu]");
    var opener = choose.querySelector("[data-tx-open]"), picks = all(menu, "[data-tx-pick]"), stopped = false;

    function show(open) {
      menu.hidden = !open;
      opener.setAttribute("aria-expanded", String(open));
      if (open) { (picks.filter(function (pick) { return pick.checked; })[0] || picks[0]).focus(); }
    }
    function quantities() { return all(txItems, "[data-tx-quantity]:enabled"); }

    opener.addEventListener("click", function () { show(menu.hidden); });
    ["mousedown", "focusin"].forEach(function (type) {
      document.addEventListener(type, function (event) {
        if (!menu.hidden && !choose.contains(event.target)) { show(false); }
      });
    });
    /* Pressing on an item's name must not move the focus to the page behind, which would close the checklist. */
    menu.addEventListener("mousedown", function (event) { if (event.target !== menu) { event.preventDefault(); } });
    /* In the checklist: the arrows move, Enter goes on to the quantities, Escape closes. */
    menu.addEventListener("keydown", function (event) {
      var move = { ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (move) {
        event.preventDefault();
        (picks[picks.indexOf(event.target) + move] || event.target).focus();
      } else if (event.key === "Enter" || event.key === "Escape") {
        event.preventDefault();
        show(false);
        var inputs = quantities();
        (event.key === "Enter" && (inputs.filter(function (input) { return !input.value; })[0] || inputs[0]) || opener).focus();
      }
    });
    /* Saving with nothing chosen opens the checklist: the browser cannot point at a box inside a closed one. */
    form.addEventListener("invalid", function (event) {
      if (event.target === picks[0]) {
        stopped = true;
        setTimeout(function () {
          stopped = false;
          show(true);
          var help = form.querySelector("[data-tx-help]");
          help.textContent = picks[0].validationMessage;
          help.hidden = false;
        });
      }
      if (stopped) { event.preventDefault(); }
    }, true);
    /* Enter and the arrows move between the quantities; Enter never saves. */
    txItems.addEventListener("keydown", function (event) {
      var move = { Enter: event.shiftKey ? -1 : 1, ArrowDown: 1, ArrowUp: -1 }[event.key];
      if (!move || !event.target.matches("[data-tx-quantity]") || event.isComposing || event.ctrlKey || event.altKey || event.metaKey) { return; }
      event.preventDefault();
      var inputs = quantities(), next = inputs[inputs.indexOf(event.target) + move];
      if (next) { next.focus(); next.select(); }
    });
  }

  /* ---- the items sheet: typing, moving and pasting as in a spreadsheet ---- */
  function cells(row) { return all(row, "[data-cell]"); }
  /* A row added here and left empty. A saved item (key "i…") is never blank: it has to be removed instead. */
  function isBlank(row) {
    return row.querySelector("[data-item-key]").value.charAt(0) !== "i" &&
      cells(row).every(function (cell) { return !cell.value.trim() && !cell.validity.badInput; });
  }
  /* The row at `index`, added when it is the next one. Undefined above the first row and past the limit. */
  function rowAt(index) {
    if (index === itemRows.children.length && index < maxRows) { newRow(); }
    return itemRows.children[index];
  }
  function go(index, column) {
    var row = rowAt(index);
    if (!row) { return; }
    sync();
    var cell = cells(row)[column];
    cell.focus();
    cell.select();
  }

  /* Cells copied from Excel or Google Sheets: tabs between columns, line breaks between rows, quotes around a cell
     that has either inside. */
  function readCells(source) {
    var rows = [[""]], quoted = false;
    source = source.replace(/\r\n?/g, "\n").replace(/\n$/, "");
    for (var i = 0; i < source.length; i++) {
      var c = source.charAt(i), row = rows[rows.length - 1], last = row.length - 1;
      if (quoted) {
        if (c !== '"') { row[last] += c; }
        else if (source.charAt(i + 1) === '"') { row[last] += c; i++; }
        else { quoted = false; }
      }
      else if (c === '"' && !row[last] && /^"(?:[^"]|"")*"(?:[\t\n]|$)/.test(source.slice(i))) { quoted = true; }
      else if (c === "\t") { row.push(""); }
      else if (c === "\n") { rows.push([""]); }
      else { row[last] += c; }
    }
    return rows;
  }

  function setUpSheet() {
    while (itemRows.children.length < number(itemRows.getAttribute("data-min-rows"))) { newRow(); }

    itemRows.addEventListener("keydown", function (event) {
      var cell = event.target;
      if (!cell.matches("[data-cell]") || event.isComposing || event.ctrlKey || event.altKey || event.metaKey) { return; }
      var row = cell.closest("[data-item-row]"), index = Array.prototype.indexOf.call(itemRows.children, row);
      var column = cells(row).indexOf(cell), last = cells(row).length - 1;
      if (event.key === "Enter") {  // never saves the form; from the last column, on to the start of the next row
        event.preventDefault();
        if (event.shiftKey) { go(index - 1, column); } else { go(index + 1, column === last ? 0 : column); }
      } else if ((event.key === "ArrowDown" || event.key === "ArrowUp") && !cell.list) {  // Unit: its suggestions
        event.preventDefault();
        var next = index + (event.key === "ArrowDown" ? 1 : -1);
        if (next < itemRows.children.length) { go(next, column); }
      }
    });

    itemRows.addEventListener("paste", function (event) {
      if (!event.target.matches("[data-cell]")) { return; }
      var rows = readCells(event.clipboardData.getData("text/plain")), row = event.target.closest("[data-item-row]");
      var isNumber = event.target.type === "number";
      if (rows.length === 1 && rows[0].length === 1 && !isNumber) { return; }  // plain text: the browser pastes it
      event.preventDefault();
      var first = Array.prototype.indexOf.call(itemRows.children, row), column = cells(row).indexOf(event.target);
      rows.forEach(function (values, r) {
        var target = rowAt(first + r);
        if (!target) { return; }
        cells(target).slice(column).forEach(function (cell, c) {
          if (c >= values.length) { return; }
          var value = values[c].replace(/\s+/g, " ").trim();
          if (cell.type === "number") { value = value.replace(/[, ]/g, "").replace(/\.0+$/, ""); }  // 1,000.00
          cell.value = value;
        });
      });
      sync();
    });
  }

  form.addEventListener("click", function (event) {
    var button = event.target.closest("button");
    if (!button || button.disabled) { return; }
    if (button === addItem) {
      var row = newRow();
      sync();
      cells(row)[0].focus();
    } else if (button.hasAttribute("data-remove-item")) {
      button.closest("[data-item-row]").remove(); sync(); addItem.focus();
    }
  });
  form.addEventListener("input", sync);
  form.addEventListener("change", sync);
  if (itemRows) { setUpSheet(); }
  if (txItems) { setUpDelivery(); }
  sync();
})();

/* Proof of delivery: one optional file, checked here first and again on the server. */
(function () {
  "use strict";
  var form = document.querySelector("[data-delivery-form]");
  if (!form) { return; }

  function paint(field, problem) {
    var file = field.querySelector("[data-proof-input]").files[0], error = field.querySelector("[data-proof-error]");
    error.textContent = problem || "";
    error.hidden = !problem;
    field.querySelector("[data-proof-name]").textContent = file ? file.name : "";
    field.querySelector("[data-proof-empty]").hidden = !!file;
    field.querySelector("[data-proof-zone]").classList.toggle("has-file", !!file);
    field.querySelector("[data-proof-clear]").hidden = !file;
  }

  form.addEventListener("change", function (event) {
    if (!event.target.matches("[data-proof-input]")) { return; }
    var input = event.target, field = input.closest("[data-proof]"), file = input.files[0], problem = "";
    var maxMb = parseInt(field.getAttribute("data-max-mb"), 10) || 10;
    if (file) {
      var extension = file.name.split(".").pop().toLowerCase();
      if (field.getAttribute("data-extensions").split(",").indexOf(extension) < 0) { problem = "“" + file.name + "” is not supported. Attach a PDF, PNG or JPG file."; }
      else if (!file.size) { problem = "“" + file.name + "” is empty."; }
      else if (file.size > maxMb * 1024 * 1024) { problem = "“" + file.name + "” is larger than " + maxMb + " MB."; }
      if (problem) { input.value = ""; }
    }
    paint(field, problem);
  });
  ["dragenter", "dragover", "dragleave", "drop"].forEach(function (type) {
    form.addEventListener(type, function (event) {
      var field = event.target.closest("[data-proof]");
      if (!field) { return; }
      event.preventDefault();
      field.querySelector("[data-proof-zone]").classList.toggle("is-over", type === "dragenter" || type === "dragover");
      if (type !== "drop" || !event.dataTransfer.files.length) { return; }
      if (event.dataTransfer.files.length > 1) { paint(field, "Attach one file per delivery."); return; }
      var input = field.querySelector("[data-proof-input]");
      input.files = event.dataTransfer.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
    });
  });
  form.addEventListener("click", function (event) {
    var button = event.target.closest("[data-proof-clear]");
    if (!button) { return; }
    var field = button.closest("[data-proof]"), input = field.querySelector("[data-proof-input]");
    input.value = "";
    paint(field);
    input.focus();
  });
})();

/* Purchase order file on Add / Edit delivery record: one file, by drag and drop or browsing. Checked here first and
   again on the server. The chosen (or saved) file shows as a card with View, Replace and Remove. */
(function () {
  "use strict";
  var field = document.querySelector("[data-po-file]");
  if (!field) { return; }
  function part(name) { return field.querySelector("[data-po-" + name + "]"); }
  var zone = part("zone"), input = part("input"), card = part("card"), status = part("status"), open = part("open");
  var removeField = part("remove-field");
  var maxMb = parseInt(field.getAttribute("data-max-mb"), 10) || 10;
  var extensions = (field.getAttribute("data-extensions") || "").split(",");
  var current = field.getAttribute("data-current"), currentUrl = open.getAttribute("href"), url = null;

  function say(message, isError) {
    status.textContent = message || "";
    status.classList.toggle("is-error", !!isError);
  }
  function show(name, href) {
    part("name").textContent = name;
    open.href = href;
    card.hidden = !name;
    zone.hidden = !!name;
  }
  /* Back to the saved file when there is one, otherwise to the empty upload box. */
  function reset() {
    if (url) { URL.revokeObjectURL(url); url = null; }
    input.value = "";
    if (current && removeField.value !== "1") { show(current, currentUrl); } else { show("", "#"); }
  }
  function accept(file) {
    if (!file) { return; }
    var problem = "";
    if (extensions.indexOf(file.name.split(".").pop().toLowerCase()) < 0) { problem = "is not supported. Upload a PDF, PNG or JPG file."; }
    else if (!file.size) { problem = "is empty."; }
    else if (file.size > maxMb * 1024 * 1024) { problem = "is larger than " + maxMb + " MB."; }
    if (problem) { reset(); say("“" + file.name + "” " + problem, true); return; }
    if (input.files[0] !== file) {
      var transfer = new DataTransfer();
      transfer.items.add(file);
      input.files = transfer.files;
    }
    if (url) { URL.revokeObjectURL(url); }
    url = URL.createObjectURL(file);
    show(file.name, url);
    say("");
  }

  zone.addEventListener("click", function (event) { if (event.target !== input) { input.click(); } });
  zone.addEventListener("keydown", function (event) {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); input.click(); }
  });
  input.addEventListener("change", function () {
    if (input.files.length) { accept(input.files[0]); } else { reset(); }  // cancelled the file dialog
  });
  ["dragenter", "dragover"].forEach(function (type) {
    field.addEventListener(type, function (event) { event.preventDefault(); zone.classList.add("is-over"); });
  });
  ["dragleave", "drop"].forEach(function (type) {
    field.addEventListener(type, function (event) { event.preventDefault(); zone.classList.remove("is-over"); });
  });
  field.addEventListener("drop", function (event) {
    var files = event.dataTransfer.files;
    if (files.length > 1) { say("Upload one file only.", true); return; }
    accept(files[0]);
  });
  part("replace").addEventListener("click", function () { input.click(); });
  part("remove").addEventListener("click", function () {
    if (!input.files.length) { removeField.value = "1"; }  // the saved file goes when the form is saved
    reset();
    say(zone.hidden ? "" : "File removed.");
    if (!zone.hidden) { zone.focus(); }
  });
})();
