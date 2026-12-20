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

  /* Import: the rows of an Excel file go into the sheet. An item already listed (same name and unit) gets the quantity
     of the file, the others are added. Nothing is saved until the form is. */
  function fillItems(items) {
    function identity(name, unit) { return name.trim().toLowerCase() + "|" + unit.trim().toLowerCase(); }
    var added = 0, updated = 0, left = 0, listed = {};
    all(itemRows, "[data-item-row]").forEach(function (row) {
      if (!isBlank(row)) { listed[identity(cells(row)[0].value, cells(row)[2].value)] = row; }
    });
    items.forEach(function (item) {
      var key = identity(item.name, item.unit), row = listed[key];
      if (row) {
        if (item.quantity !== "" && cells(row)[1].value !== String(item.quantity)) { cells(row)[1].value = item.quantity; updated++; }
        return;
      }
      row = all(itemRows, "[data-item-row]").filter(isBlank)[0];
      if (!row && itemRows.children.length < maxRows) { row = newRow(); }
      if (!row) { left++; return; }
      [item.name, item.quantity, item.unit].forEach(function (value, i) { cells(row)[i].value = value; });
      listed[key] = row;
      added++;
    });
    sync();
    return { added: added, updated: updated, left: left };
  }

  function setUpImport(button) {
    var input = form.querySelector("[data-import-items-file]"), status = form.querySelector("[data-import-items-status]");
    function say(message, isError) {
      status.textContent = message;
      status.hidden = !message;
      status.classList.toggle("is-error", !!isError);
    }
    button.addEventListener("click", function () { input.click(); });
    input.addEventListener("change", function () {
      var file = input.files[0], body = new FormData();
      if (!file) { return; }
      body.append("file", file);
      body.append("csrf_token", form.querySelector("[name=csrf_token]").value);
      input.value = "";  // the same file can be chosen again after it is corrected
      button.disabled = true;
      say("Reading “" + file.name + "”…");
      fetch(button.getAttribute("data-import-items"), { method: "POST", body: body, credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (response) {
          return response.json().catch(function () { throw new Error(); });  // signed out, or the file is too large
        })
        .then(function (data) {
          if (data.error) { say(data.error, true); return; }
          var done = fillItems(data.items), parts = [];
          if (done.added) { parts.push(done.added + (done.added === 1 ? " item" : " items") + " added"); }
          if (done.updated) { parts.push(done.updated + (done.updated === 1 ? " quantity" : " quantities") + " updated"); }
          var message = parts.length ? parts.join(", ") + ". Save the record to keep them." : "The list already has these items.";
          if (done.left) { data.problems.push(done.left + " not added: a record can have at most " + maxRows + " items."); }
          say([message].concat(data.problems).join(" "), data.problems.length > 0);
        })
        .catch(function () { say("The file could not be read. Check your connection and try again.", true); })
        .then(function () { button.disabled = false; });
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
  form.addEventListener("change", function (event) {
    // Spaces alone are not an answer: without them the browser asks for the field.
    if (event.target.matches("input[type=text]")) { event.target.value = event.target.value.trim(); }
    sync();
  });
  if (itemRows) {
    setUpSheet();
    var importButton = form.querySelector("[data-import-items]");  // only while importing is on
    if (importButton) { setUpImport(importButton); }
  }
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

/* Purchase order files on Add / Edit delivery record: several files, by drag and drop or browsing, like the event
   documents. New files are listed with their size and can be taken off before saving; saved files (Edit) can be
   marked for removal (po_remove) and brought back with Undo. At least one file in all when required, at most
   data-max-files. Checked here first and again on the server. */
(function () {
  "use strict";
  var field = document.querySelector("[data-po-files]");
  if (!field || !window.DataTransfer) { return; }
  var zone = field.querySelector("[data-po-zone]"), input = field.querySelector("[data-po-input]");
  var list = field.querySelector("[data-po-queue]"), status = field.querySelector("[data-po-status]");
  var maxFiles = parseInt(field.getAttribute("data-max-files"), 10) || 10;
  var maxMb = parseInt(field.getAttribute("data-max-mb"), 10) || 10;
  var extensions = (field.getAttribute("data-extensions") || "").toLowerCase().split(",");
  var required = field.hasAttribute("data-required");
  var queue = [];

  function ext(name) { var i = name.lastIndexOf("."); return i < 0 ? "" : name.slice(i + 1).toLowerCase(); }
  function size(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }
  function key(f) { return f.name + "|" + f.size + "|" + f.lastModified; }
  function kept() { return field.querySelectorAll("[data-po-saved]:not(.is-removing)").length; }
  function say(message, isError) {
    status.textContent = message || "";
    status.classList.toggle("is-error", !!isError);
  }
  /* Required and nothing left: saving stops here (see the "invalid" handler). */
  function need() { input.required = required && !kept() && !queue.length; }

  function sync() {
    var transfer = new DataTransfer();
    queue.forEach(function (f) { transfer.items.add(f); });
    input.files = transfer.files;
    list.hidden = !queue.length;
    list.innerHTML = "";
    queue.forEach(function (f, i) {
      var li = document.createElement("li");
      var badge = document.createElement("span"); badge.className = "file-badge"; badge.textContent = ext(f.name).toUpperCase().slice(0, 4);
      var info = document.createElement("span"); info.className = "file-info";
      var name = document.createElement("span"); name.className = "file-name"; name.textContent = f.name;
      var meta = document.createElement("span"); meta.className = "file-size"; meta.textContent = size(f.size);
      info.appendChild(name); info.appendChild(meta);
      var rm = document.createElement("button"); rm.type = "button"; rm.className = "file-remove";
      rm.title = "Remove"; rm.setAttribute("aria-label", "Remove " + f.name); rm.innerHTML = "&times;";
      rm.addEventListener("click", function () { queue.splice(i, 1); sync(); say(""); zone.focus(); });
      li.appendChild(badge); li.appendChild(info); li.appendChild(rm);
      list.appendChild(li);
    });
    need();
    // Lets the unsaved-changes check see the change (it reads the form when something is clicked).
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function add(files) {
    var problems = [];
    Array.prototype.forEach.call(files, function (f) {
      if (extensions.indexOf(ext(f.name)) < 0) { problems.push("“" + f.name + "” is not supported. Upload PDF, PNG or JPG files."); return; }
      if (!f.size) { problems.push("“" + f.name + "” is empty."); return; }
      if (f.size > maxMb * 1024 * 1024) { problems.push("“" + f.name + "” is larger than " + maxMb + " MB."); return; }
      if (queue.some(function (q) { return key(q) === key(f); })) { return; }
      if (kept() + queue.length >= maxFiles) { problems.push("A delivery record can hold at most " + maxFiles + " purchase order files."); return; }
      queue.push(f);
    });
    sync();
    problems = problems.filter(function (p, i) { return problems.indexOf(p) === i; });
    say(problems.join(" "), problems.length > 0);
  }

  input.addEventListener("invalid", function (event) {
    event.preventDefault();  // the browser's own message cannot point at a hidden file field
    say("Upload at least one purchase order file.", true);
    if (input.form.querySelector("input:invalid, textarea:invalid") === input) {
      zone.focus({ preventScroll: true });
      zone.scrollIntoView({ block: "center" });
    }
  });

  zone.addEventListener("click", function (event) { if (event.target !== input) { input.click(); } });
  zone.addEventListener("keydown", function (event) {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); input.click(); }
  });
  input.addEventListener("click", function (event) { event.stopPropagation(); });
  // The file dialog replaces the input's files: keep the ones already chosen and add the new ones.
  input.addEventListener("change", function () { var picked = Array.prototype.slice.call(input.files); add(picked); });
  ["dragenter", "dragover"].forEach(function (type) {
    zone.addEventListener(type, function (event) { event.preventDefault(); zone.classList.add("is-over"); });
  });
  ["dragleave", "drop"].forEach(function (type) {
    zone.addEventListener(type, function (event) { event.preventDefault(); zone.classList.remove("is-over"); });
  });
  zone.addEventListener("drop", function (event) { if (event.dataTransfer && event.dataTransfer.files.length) { add(event.dataTransfer.files); } });
  // A file dropped beside the zone should not make the browser leave the page.
  window.addEventListener("dragover", function (event) { if (field.contains(event.target)) { event.preventDefault(); } });

  // Saved files: Remove marks one to be taken off when the form is saved; Undo keeps it.
  field.querySelectorAll("[data-po-saved]").forEach(function (li) {
    var remove = li.querySelector("[data-po-remove]"), undo = li.querySelector("[data-po-undo]"), note = li.querySelector("[data-po-note]");
    var shown = note.getAttribute("data-shown") || (li.classList.contains("is-removing") ? "Saved" : note.textContent);
    function mark(on) {
      li.classList.toggle("is-removing", on);
      remove.hidden = on; undo.hidden = !on;
      note.textContent = on ? "Will be removed when you save" : shown;
      var hidden = li.querySelector("input[name=po_remove]");
      if (on && !hidden) {
        hidden = document.createElement("input"); hidden.type = "hidden"; hidden.name = "po_remove"; hidden.value = li.getAttribute("data-file-id");
        li.appendChild(hidden);
      } else if (!on && hidden) { hidden.remove(); }
      need();
      say("");
      (on ? undo : remove).focus();
    }
    remove.addEventListener("click", function () { mark(true); });
    undo.addEventListener("click", function () { mark(false); });
  });
  need();
})();
