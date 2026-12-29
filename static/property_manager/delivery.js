/* Delivery and Acquisition: the items of a record (Add and Edit Record) or the quantities of a new delivery (Update).
   - The Items List of Add and Edit is read-only: its rows come only from Import from Proposal and cannot be typed,
     changed or removed. Each value is a hidden field (sent with the form) shown as text.
   - The Items List on Update follows the quantities as they are typed.
   - A quantity beyond what remains is flagged at once. The server checks everything again (services/property_manager/delivery.py). */
(function () {
  "use strict";
  var form = document.querySelector("[data-delivery-form]");
  if (!form) { return; }
  var itemRows = form.querySelector("[data-item-rows]");
  var txItems = form.querySelector("[data-tx-delivered]") ? form : null;  // only on Update: the Delivered fields
  var maxRows = parseInt(form.getAttribute("data-max-rows"), 10) || 100;
  var count = 0;

  function all(root, selector) { return Array.prototype.slice.call(root.querySelectorAll(selector)); }
  function number(value) { var n = parseInt(value, 10); return isNaN(n) ? 0 : n; }
  function text(n) { return n.toLocaleString("en-US"); }
  function peso(n) { return "₱" + n.toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 }); }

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
        cost: parseFloat(row.querySelector("[data-item-cost]").value)
      };
    });
  }

  /* The hidden values of a row, shown as text: Qty with thousands separators, Unit Cost with two decimals. */
  function show(row) {
    cells(row).forEach(function (cell) {
      var shown = cell.parentNode.querySelector("[data-show]"), value = cell.value.trim(), kind = cell.getAttribute("data-format");
      if (!shown) { return; }
      if (value && kind === "count" && !isNaN(parseInt(value, 10))) { value = text(parseInt(value, 10)); }
      if (value && kind === "money" && !isNaN(parseFloat(value))) {
        value = parseFloat(value).toLocaleString("en-US", { minimumFractionDigits: 2, maximumFractionDigits: 2 });
      }
      shown.textContent = value;
    });
  }

  function syncItems() {
    var items = readItems(), filled = items.filter(function (item) { return !isBlank(item.row); }), grand = 0, priced = 0;
    items.forEach(function (item) {
      show(item.row);
      // Total = Qty x Unit Cost, in centavos so that it adds up as the server does.
      var known = item.ordered > 0 && !isNaN(item.cost) && item.cost >= 0, total = known ? Math.round(item.cost * 100) * item.ordered : 0;
      item.row.querySelector("[data-item-total]").textContent = known ? peso(total / 100) : "";
      if (known) { grand += total; priced++; }
    });
    form.querySelector("[data-items-total]").textContent = priced ? peso(grand / 100) : "";
    form.querySelector("[data-item-count]").textContent = filled.length;
    var empty = form.querySelector("[data-items-empty]");
    if (empty) { empty.hidden = items.length > 0; }
  }

  /* Update: each item's Delivered figure is typed in the Items List (the new total delivered); Remaining and Progress
     show what it will be after saving. Lower than what is already delivered, or more than ordered, is refused. */
  function syncDelivery() {
    var problems = [], inputs = all(form, "[data-tx-delivered]"), changed = 0;
    inputs.forEach(function (input) {
      var line = input.closest("[data-sheet-item]"), bar = line.querySelector("progress");
      var ordered = number(input.getAttribute("data-ordered")), before = number(input.getAttribute("data-before"));
      var name = input.getAttribute("data-name"), unit = input.getAttribute("data-unit"), typed = input.value.trim();
      var total = typed === "" ? before : Number(typed), problem = "";
      function amount(n) { return text(n) + (unit ? " " + unit : ""); }
      if (input.validity.badInput || (typed !== "" && !/^\d+$/.test(typed))) {
        problem = name + ": enter the Delivered quantity as a whole number.";
      } else if (total < before) {
        problem = name + ": " + amount(before) + " already delivered, so Delivered cannot be lower.";
      } else if (total > ordered) {
        problem = name + ": Delivered cannot be more than the " + amount(ordered) + " ordered.";
      }
      if (problem) { problems.push(problem); } else if (total > before) { changed++; }
      input.setCustomValidity(problem);
      input.classList.toggle("is-invalid", !!problem);
      input.closest("td").classList.toggle("is-changed", !problem && total > before);

      var delivered = problem ? before : total;
      var percent = delivered ? Math.max(1, Math.floor(delivered * 100 / ordered)) : 0;  // as in models.py
      line.querySelector("[data-item-remaining]").textContent = text(ordered - delivered);
      line.querySelector("[data-item-percent]").textContent = percent + "%";
      bar.value = percent;
      bar.classList.toggle("dstatus-partial", delivered > 0 && delivered < ordered);
      bar.classList.toggle("dstatus-delivered", delivered === ordered);
    });
    // Nothing typed yet: saving points at the first Delivered field.
    if (inputs.length && !problems.length) {
      inputs[0].setCustomValidity(changed ? "" : "Enter the new Delivered quantity of at least one item.");
    }
    var help = form.querySelector("[data-tx-help]");
    help.textContent = problems.join(" ");
    help.hidden = !problems.length;
  }
  function sync() { if (itemRows) { syncItems(); } else if (txItems) { syncDelivery(); } }

  /* The page opens on the first Delivered field. Enter and the arrows move between the fields; Enter never saves. */
  function setUpDelivery() {
    var inputs = all(form, "[data-tx-delivered]");
    inputs.forEach(function (input) {
      input.addEventListener("focus", function () { input.select(); });  // typing replaces the figure
      input.addEventListener("keydown", function (event) {
        var move = { Enter: event.shiftKey ? -1 : 1, ArrowDown: 1, ArrowUp: -1 }[event.key];
        if (!move || event.isComposing || event.ctrlKey || event.altKey || event.metaKey) { return; }
        event.preventDefault();  // also keeps the arrows from changing the number
        var next = inputs[inputs.indexOf(input) + move];
        if (next) { next.focus(); }
      });
    });
    var first = inputs.filter(function (input) { return input.classList.contains("is-invalid"); })[0] || inputs[0];
    if (first) {
      first.focus({ preventScroll: true });
      first.closest("[data-sheet-item]").scrollIntoView({ block: "nearest" });
    }
  }

  /* ---- the items sheet (read-only) ---- */
  function cells(row) { return all(row, "[data-cell]"); }
  /* A row added here and left empty. A saved item (key "i…") is never blank: it has to be removed instead. */
  function isBlank(row) {
    return row.querySelector("[data-item-key]").value.charAt(0) !== "i" &&
      cells(row).every(function (cell) { return !cell.value.trim() && !cell.validity.badInput; });
  }
  /* Import: the rows of an Excel file go into the sheet. An item already listed (same name and unit) gets the quantity, unit cost
     and AIP Ref. No. of the file, the others are added. Nothing is saved until the form is. */
  function fillItems(items) {
    function identity(name, unit) { return name.trim().toLowerCase() + "|" + unit.trim().toLowerCase(); }
    var added = 0, updated = 0, left = 0, listed = {};
    all(itemRows, "[data-item-row]").forEach(function (row) {
      if (!isBlank(row)) { listed[identity(cells(row)[0].value, cells(row)[2].value)] = row; }
    });
    items.forEach(function (item) {
      var key = identity(item.name, item.unit), row = listed[key];
      if (row) {
        var changed = false;
        if (item.quantity !== "" && cells(row)[1].value !== String(item.quantity)) { cells(row)[1].value = item.quantity; changed = true; }
        if (item.unit_cost !== "" && cells(row)[3].value !== String(item.unit_cost)) { cells(row)[3].value = item.unit_cost; changed = true; }
        if (item.aip_reference_number && cells(row)[4].value !== item.aip_reference_number) { cells(row)[4].value = item.aip_reference_number; changed = true; }
        if (changed) { updated++; }
        return;
      }
      row = all(itemRows, "[data-item-row]").filter(isBlank)[0];
      if (!row && itemRows.children.length < maxRows) { row = newRow(); }
      if (!row) { left++; return; }
      [item.name, item.quantity, item.unit, item.unit_cost, item.aip_reference_number].forEach(function (value, i) { cells(row)[i].value = value; });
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
          if (done.updated) { parts.push(done.updated + (done.updated === 1 ? " item" : " items") + " updated"); }
          var message = parts.length ? parts.join(", ") + ". Save the record to keep them." : "The list already has these items.";
          if (done.left) { data.problems.push(done.left + " not added: a record can have at most " + maxRows + " items."); }
          say([message].concat(data.problems).join(" "), data.problems.length > 0);
        })
        .catch(function () { say("The file could not be read. Check your connection and try again.", true); })
        .then(function () { button.disabled = false; });
    });
  }

  /* ---- Import from Proposal (Add Delivery Record): the PROCUREMENT items of proposal files, read on the server ----
     Each item becomes a read-only row after those already listed. Nothing is saved until Save Record. */
  function addProposalRows(rows) {
    var added = 0, left = 0;
    rows.forEach(function (item) {
      var row = all(itemRows, "[data-item-row]").filter(isBlank)[0];
      if (!row && itemRows.children.length < maxRows) { row = newRow(); }
      if (!row) { left++; return; }
      // A number field refuses text that is not a number: it stays empty, and the warning says what the file had.
      [item.particulars, item.qty, item.unit, item.unit_cost, item.aip_ref].forEach(function (value, i) { cells(row)[i].value = value || ""; });
      row.querySelector("[data-item-class]").value = item.category || "";
      var tag = row.querySelector("[data-item-class-tag]");
      tag.textContent = item.category || "";
      tag.hidden = !item.category;
      row.setAttribute("data-proposal-total", item.total || "");
      flag(row, item.warning);
      added++;
    });
    sync();
    return { added: added, left: left };
  }

  /* A row to check: tinted, with the reason as its tooltip. */
  function flag(row, warning) {
    row.classList.toggle("is-flagged", !!warning);
    if (warning) { row.title = "Check this item: " + warning; } else { row.removeAttribute("title"); }
  }

  /* The import's result for `file` when it was read (not an error), found by the name the server shows. Photos read
     as the pages of one proposal share one result, named after the first photo with "(+N pages)". Each file read is
     marked with its SHA-256 (proposalHash), so the same proposal chosen again is not attached twice. */
  function wasRead(file, results) {
    var name = file.name.slice(0, 120), photo = /\.(jpe?g|png|tiff?|bmp|webp)$/i.test(file.name);
    return results.some(function (result) {
      if (result.status === "error" || result.status === "locked") { return false; }
      if (result.file_name === name) { file.proposalHash = result.file_hash; return true; }
      return photo && / \(\+\d+ pages?\)$/.test(result.file_name);
    });
  }

  function setUpProposalImport(button) {
    var input = form.querySelector("[data-proposal-files]"), status = form.querySelector("[data-proposal-status]");
    var pages = form.querySelector("[data-proposal-pages]"), imported = form.querySelector("[data-proposal-imported]");
    var label = button.querySelector("[data-import-proposal-label]");
    var maxFiles = number(input.getAttribute("data-max-files")), maxBytes = number(input.getAttribute("data-max-mb")) * 1024 * 1024;

    function hashes() { return imported.value ? imported.value.split(",") : []; }
    function show(lines) {
      status.textContent = "";
      var list = document.createElement("ul");
      lines.forEach(function (line) {
        var entry = document.createElement("li");
        entry.className = line[0];
        entry.textContent = line[1];
        list.appendChild(entry);
      });
      status.appendChild(list);
      status.hidden = !lines.length;
    }
    function busy(on, count) {
      button.disabled = on;
      button.setAttribute("aria-busy", on ? "true" : "false");
      label.textContent = on ? "Reading…" : "Import from Proposal";
      if (on) {
        show([["", "Reading " + count + (count === 1 ? " file" : " files") + "… Scanned proposals can take up to a minute."]]);
      }
    }

    button.addEventListener("click", function () { input.click(); });
    input.addEventListener("change", function () {
      var files = Array.prototype.slice.call(input.files);
      input.value = "";  // the same file can be chosen again
      if (!files.length) { return; }
      if (files.length > maxFiles) { show([["is-error", "Choose at most " + maxFiles + " files at a time."]]); return; }
      var tooLarge = files.filter(function (file) { return file.size > maxBytes; });
      if (tooLarge.length) {
        show(tooLarge.map(function (file) { return ["is-error", file.name + ": larger than " + (maxBytes / 1048576) + " MB."]; }));
        return;
      }
      // A password-protected PDF comes back "locked": its password is asked for (pdf_password.js) and the file is
      // sent again alone with it, until it opens or the dialog is cancelled.
      var state = { lines: [], added: 0, sources: [], read: [], locked: [] };
      busy(true, files.length);
      post(files, null)
        .then(function (data) {
          take(data.results, files, state, true);
          return state.locked.reduce(function (chain, file) {
            return chain.then(function () { return unlock(file, false, state); });
          }, Promise.resolve());
        })
        .then(function () { finish(state); })
        .catch(function (error) {
          finish(state);
          show(state.lines.concat([["is-error", error && error.message && error.message.indexOf("Failed to fetch") < 0 ? error.message
            : "The files could not be sent. Check your connection and try again."]]));
        })
        .then(function () { busy(false); });
    });

    function post(files, password) {
      var body = new FormData();
      files.forEach(function (file) { body.append("files", file, file.name); });
      if (pages && pages.checked) { body.append("photos_one_proposal", "1"); }
      hashes().forEach(function (hash) { body.append("imported", hash); });
      if (password !== null) { body.append("password", password); }
      body.append("csrf_token", form.querySelector("[name=csrf_token]").value);
      return fetch(button.getAttribute("data-import-proposal"), { method: "POST", body: body, credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (response) {
          if (response.status === 429) { throw new Error("Too many imports in a short time. Wait a few minutes and try again."); }
          if (response.status === 413) { throw new Error("The files are too large to upload together."); }
          return response.json().catch(function () { throw new Error("The files could not be read. Reload the page (you may have been signed out) and try again."); });
        })
        .then(function (data) {
          if (data.error) { throw new Error(data.error); }
          return data;
        });
    }

    /* The results of one request: rows added to the Items List, what needs attention kept in state.lines. */
    function take(results, files, state, first) {
      var known = hashes();
      results.forEach(function (result) {
        if (result.status === "locked") {
          var file = files.filter(function (f) { return f.name.slice(0, 120) === result.file_name; })[0];
          if (first && file) { state.locked.push(file); }
          return;
        }
        if (result.status === "skipped") { state.lines.push(["is-skipped", result.file_name + ": already imported, skipped"]); return; }
        if (result.status !== "ok") { state.lines.push(["is-error", result.file_name + ": " + result.message]); return; }
        var done = addProposalRows(result.rows), checks = result.rows.filter(function (r) { return r.warning; }).length;
        if (done.added) { state.added += done.added; state.sources.push(result.file_name); }
        var notes = [];
        if (checks) { notes.push(checks + (checks === 1 ? " row" : " rows") + " to check (tinted; point at a row to see why)"); }
        if (done.left) { notes.push(done.left + " not added: a record can have at most " + maxRows + " items"); }
        if (notes.length) { state.lines.push(["is-check", result.file_name + ": " + notes.join("; ")]); }
        if (done.added && known.indexOf(result.file_hash) < 0) { known.push(result.file_hash); }
      });
      imported.value = known.join(",");
      files.forEach(function (file) { if (wasRead(file, results)) { state.read.push(file); } });
    }

    function unlock(file, wrong, state) {
      var ask = typeof window.askPdfPassword === "function" ? window.askPdfPassword(file.name, wrong) : Promise.resolve(null);
      return ask.then(function (password) {
        if (password === null) {
          state.lines.push(["is-error", file.name + ": not read. The document is password-protected and its password was not entered."]);
          return;
        }
        show([["", "Unlocking and reading " + file.name + "…"]]);
        return post([file], password).then(function (data) {
          var result = data.results[0];
          if (result && result.status === "locked") { return unlock(file, true, state); }  // incorrect password: ask again
          take(data.results, [file], state, false);
        });
      });
    }

    function finish(state) {
      // What was added is told in a success pop-up; the list keeps only what needs attention.
      show(state.lines);
      if (state.added && typeof window.showToast === "function") {
        window.showToast("success", "Added " + state.added + (state.added === 1 ? " item" : " items") + " from " +
          (state.sources.length === 1 ? "\u201c" + state.sources[0] + "\u201d" : state.sources.length + " proposals") + ".");
      }
      // The proposals read (and those already imported, after the form came back with an error) are saved with
      // the record: the Purchase Order Information list (below) keeps them for Save Record.
      var field = document.querySelector("[data-po-files]");
      if (state.read.length && field) { field.dispatchEvent(new CustomEvent("po:add", { detail: { files: state.read } })); }
      state.read = [];
    }
  }

  form.addEventListener("input", sync);
  form.addEventListener("change", function (event) {
    // Spaces alone are not an answer: without them the browser asks for the field.
    if (event.target.matches("input[type=text]")) { event.target.value = event.target.value.trim(); }
    sync();
  });
  if (itemRows) {
    // A record needs at least one item, and items come only from a proposal.
    form.addEventListener("submit", function (event) {
      if (itemRows.querySelector("[data-item-row]")) { return; }
      event.preventDefault();
      if (typeof window.showToast === "function") { window.showToast("error", "Import a proposal to add its items before saving."); }
      var where = form.querySelector("[data-import-proposal]") || itemRows;
      where.scrollIntoView({ block: "center" });
      if (where.focus) { where.focus({ preventScroll: true }); }
    });
    var importButton = form.querySelector("[data-import-items]");  // only while importing is on
    if (importButton) { setUpImport(importButton); }
    var proposalButton = form.querySelector("[data-import-proposal]");  // only on Add Delivery Record
    if (proposalButton) { setUpProposalImport(proposalButton); }
  }
  sync();
  if (txItems) { setUpDelivery(); }  // after sync, so a refused figure is the one focused
})();

/* Proof of delivery: one file, required, checked here first and again on the server. */
(function () {
  "use strict";
  var form = document.querySelector("[data-delivery-form]");
  if (!form) { return; }

  function size(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }
  /* The dropzone while there is no file; the chosen file (badge, name, size, ×) instead of it once there is one. */
  function paint(field, problem) {
    var file = field.querySelector("[data-proof-input]").files[0], error = field.querySelector("[data-proof-error]");
    error.textContent = problem || "";
    error.hidden = !problem;
    field.querySelector("[data-proof-zone]").hidden = !!file;
    field.querySelector("[data-proof-file]").hidden = !file;
    field.querySelector("[data-proof-name]").textContent = file ? file.name : "";
    field.querySelector("[data-proof-size]").textContent = file ? size(file.size) : "";
    field.querySelector("[data-proof-badge]").textContent = file ? file.name.split(".").pop().toUpperCase().slice(0, 4) : "";
    if (file) { field.querySelector("[data-proof-zone]").classList.remove("is-missing"); }
  }

  form.addEventListener("change", function (event) {
    if (!event.target.matches("[data-proof-input]")) { return; }
    var input = event.target, field = input.closest("[data-proof]"), file = input.files[0], problem = "";
    var maxMb = parseInt(field.getAttribute("data-max-mb"), 10) || 10;
    if (file) {
      var extension = file.name.split(".").pop().toLowerCase();
      if (field.getAttribute("data-extensions").split(",").indexOf(extension) < 0) { problem = "“" + file.name + "” is not supported. Attach a PDF file."; }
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
  /* Saving without it: the browser cannot point at the hidden file field, so the dropzone says it. */
  form.addEventListener("invalid", function (event) {
    if (!event.target.matches || !event.target.matches("[data-proof-input]")) { return; }
    event.preventDefault();
    var field = event.target.closest("[data-proof]");
    paint(field, "Attach the proof of delivery.");
    field.querySelector("[data-proof-zone]").classList.add("is-missing");
    if (form.querySelector(":invalid:not(fieldset)") === event.target) { field.scrollIntoView({ block: "center" }); }
  }, true);
  form.addEventListener("click", function (event) {
    var button = event.target.closest("[data-proof-clear]");
    if (!button) { return; }
    var field = button.closest("[data-proof]"), input = field.querySelector("[data-proof-input]");
    input.value = "";
    paint(field);
    input.focus();
  });
})();

/* Purchase Order Information on Add / Edit delivery record: the project proposals read by Import from Proposal
   ("po:add" from the import) are listed with their size and saved with the record, and open in the file viewer before
   saving too. They cannot be removed, here or
   on Edit (saved files). At least one file in all when required, at most data-max-files. Checked here first and
   again on the server. */
(function () {
  "use strict";
  var field = document.querySelector("[data-po-files]");
  if (!field || !window.DataTransfer) { return; }
  var input = field.querySelector("[data-po-input]"), empty = field.querySelector("[data-po-empty]");
  var importButton = document.querySelector("[data-import-proposal]");
  var list = field.querySelector("[data-po-queue]"), status = field.querySelector("[data-po-status]");
  var maxFiles = parseInt(field.getAttribute("data-max-files"), 10) || 10;
  var maxMb = parseInt(field.getAttribute("data-max-mb"), 10) || 10;
  var extensions = (field.getAttribute("data-extensions") || "").toLowerCase().split(",");
  var required = field.hasAttribute("data-required");
  var previewUrl = field.getAttribute("data-preview-url");
  var previewable = (field.getAttribute("data-preview-extensions") || "").toLowerCase().split(",");
  var viewIcon = field.querySelector("[data-po-view-icon]");
  var queue = [];

  function ext(name) { var i = name.lastIndexOf("."); return i < 0 ? "" : name.slice(i + 1).toLowerCase(); }
  function size(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }
  function key(f) { return f.name + "|" + f.size + "|" + f.lastModified; }
  function kept() { return field.querySelectorAll("[data-po-saved]").length; }
  function say(message, isError) {
    status.textContent = message || "";
    status.classList.toggle("is-error", !!isError);
  }
  /* Required and nothing left: saving stops here (see the "invalid" handler). */
  function need() {
    input.required = required && !kept() && !queue.length;
    if (empty) { empty.hidden = !!(queue.length || field.querySelector("[data-po-saved]")); }
  }
  function home() { (importButton || field).focus(); }

  /* A file not saved yet, opened in the file viewer (static/js/file_viewer.js) from the browser's own copy. A Word,
     Excel or CSV file is first made into the viewer's read-only page by the server (nothing is saved there). */
  function viewLink(f, className) {
    if (!f.viewUrl) { f.viewUrl = URL.createObjectURL(f); }
    var a = document.createElement("a");
    a.className = className;
    a.href = f.viewUrl;
    a.target = "_blank"; a.rel = "noopener";
    a.setAttribute("aria-haspopup", "dialog");
    a.setAttribute("data-file-view", "");
    a.setAttribute("data-file-name", f.name);
    a.setAttribute("data-file-size", size(f.size));
    a.setAttribute("data-file-meta", "Not saved yet");
    a.setAttribute("data-file-download", f.viewUrl);
    a.setAttribute("data-file-download-name", f.name);
    if (f.previewUrl) { a.setAttribute("data-file-preview", f.previewUrl); }
    a.addEventListener("click", function (event) {
      if (f.previewUrl || f.previewTried || previewable.indexOf(ext(f.name)) < 0 || !previewUrl) { return; }
      if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) { return; }
      event.preventDefault();  // the viewer opens once the page is ready
      if (a.getAttribute("aria-busy") === "true") { return; }
      a.setAttribute("aria-busy", "true");
      var body = new FormData();
      body.append("file", f, f.name);
      body.append("csrf_token", input.form.querySelector("[name=csrf_token]").value);
      fetch(previewUrl, { method: "POST", body: body, credentials: "same-origin" })
        .then(function (response) { return response.ok ? response.text() : null; })
        .catch(function () { return null; })
        .then(function (page) {
          f.previewTried = true;
          if (page) {
            f.previewUrl = URL.createObjectURL(new Blob([page], { type: "text/html" }));
            field.querySelectorAll("[data-file-view]").forEach(function (link) {
              if (link.href === f.viewUrl) { link.setAttribute("data-file-preview", f.previewUrl); }
            });
          }
          a.removeAttribute("aria-busy");
          a.click();  // without a page the viewer offers Download
        });
    });
    return a;
  }

  function sync() {
    var transfer = new DataTransfer();
    queue.forEach(function (f) { transfer.items.add(f); });
    input.files = transfer.files;
    list.hidden = !queue.length;
    list.innerHTML = "";
    queue.forEach(function (f) {
      var li = document.createElement("li");
      var badge = document.createElement("span"); badge.className = "file-badge"; badge.textContent = ext(f.name).toUpperCase().slice(0, 4);
      var info = document.createElement("span"); info.className = "file-info";
      var name = viewLink(f, "file-name"); name.textContent = f.name; name.title = "View " + f.name;
      var meta = document.createElement("span"); meta.className = "file-size"; meta.textContent = size(f.size);
      info.appendChild(name); info.appendChild(meta);
      var view = viewLink(f, "view-btn btn-icon"); view.title = "View"; view.setAttribute("aria-label", "View " + f.name);
      if (viewIcon) { view.innerHTML = viewIcon.innerHTML; }
      li.appendChild(badge); li.appendChild(info); li.appendChild(view);
      list.appendChild(li);
    });
    need();
    // Lets the unsaved-changes check see the change (it reads the form when something is clicked).
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }

  function add(files) {
    var problems = [];
    Array.prototype.forEach.call(files, function (f) {
      if (extensions.indexOf(ext(f.name)) < 0) { problems.push("“" + f.name + "” cannot be saved with the record."); return; }
      if (!f.size) { problems.push("“" + f.name + "” is empty."); return; }
      if (f.size > maxMb * 1024 * 1024) { problems.push("“" + f.name + "” is larger than " + maxMb + " MB."); return; }
      if (queue.some(function (q) { return key(q) === key(f) || (f.proposalHash && q.proposalHash === f.proposalHash); })) { return; }
      if (kept() + queue.length >= maxFiles) { problems.push("A delivery record can hold at most " + maxFiles + " files; “" + f.name + "” is not attached."); return; }
      queue.push(f);
    });
    sync();
    problems = problems.filter(function (p, i) { return problems.indexOf(p) === i; });
    say(problems.join(" "), problems.length > 0);
  }

  input.addEventListener("invalid", function (event) {
    event.preventDefault();  // the browser's own message cannot point at a hidden file field
    say(importButton ? "Import at least one project proposal: its file is saved with the record."
      : "Keep at least one file of this record.", true);
    if (input.form.querySelector("input:invalid, textarea:invalid") === input) {
      field.scrollIntoView({ block: "center" });
      home();
    }
  });

  field.addEventListener("po:add", function (event) { add(event.detail.files); });

  need();
})();
