/* Delivery and Acquisition: the upload and review steps (templates/property_officer/delivery_upload, delivery_review,
   acquisition_upload, acquisition_review).
   - Dropzones ([data-acq-drop]): several files per document (its pages, in order), dropped or chosen, listed, and
     checked before sending (type, size, count). The server checks them again.
   - Password-protected PDFs, as for every document the system reads: a chosen PDF is checked at once (check_document);
     a locked one opens the system's password dialog (pdf_password.js) and is checked with the password typed (asked
     again when it is wrong). Cancel leaves it locked, with Unlock beside it; Read waits until every file is unlocked
     or removed. The passwords are sent with the files only to read them, never kept.
   - Without scripts the server asks instead ([data-acq-locked]): the same dialog opens there on its own.
   - Review sheets: the notice as on the slip ([data-acq-columns]: add or remove a detail column) and the items
     ([data-acq-rows]: Add Row from a <template>, remove a row, the row count); description cells grow with their text.
   - Acquisition: a change to the rows asks to Compare Again; Confirm Acquisition asks first. */
(function () {
  "use strict";

  function size(bytes) {
    return bytes < 1024 * 1024 ? Math.max(1, Math.round(bytes / 1024)) + " KB" : (bytes / (1024 * 1024)).toFixed(1) + " MB";
  }

  /* ------------------------------------------------------------ dropzones */
  var uploadForm = document.querySelector("[data-acq-upload]");
  var checkHolder = uploadForm || document.querySelector("[data-acq-pick-form]");
  var checkUrl = checkHolder && checkHolder.getAttribute("data-check-url");
  var state = typeof WeakMap === "function" ? new WeakMap() : null;  // File -> {status, password, message}
  var asking = Promise.resolve();  // one password dialog at a time, across the dropzones
  var boxes = [];

  function info(file) {
    if (!state) { return { status: "ok" }; }
    if (!state.has(file)) { state.set(file, { status: "new", password: "" }); }
    return state.get(file);
  }

  /* Ask the server whether a chosen PDF is password-protected, and whether the password opens it. Nothing is kept. */
  function check(file, password) {
    var body = new FormData();
    body.append("csrf_token", document.querySelector('input[name="csrf_token"]').value);
    body.append("file", file);
    if (password !== undefined) { body.append("password", password); }
    return fetch(checkUrl, { method: "POST", body: body, credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
      .then(function (response) { if (!response.ok) { throw new Error(); } return response.json(); });
  }

  /* The system's password dialog (pdf_password.js), as for every document the system reads. Cancel leaves the file
     locked, with Unlock beside it. */
  function unlock(file, wrong, done) {
    asking = asking.then(function () {
      var entry = info(file);
      if (entry.removed || typeof window.askPdfPassword !== "function") { return; }
      return window.askPdfPassword(file.name, wrong).then(function (password) {
        if (password === null) { entry.status = "locked"; done(); return; }
        entry.status = "checking"; done();
        return check(file, password).then(function (result) {
          if (result.status === "locked") { entry.status = "locked"; done(); unlock(file, true, done); return; }
          entry.status = "unlocked"; entry.password = password; done();
        }).catch(function () { entry.status = "locked"; entry.message = "The file could not be checked. Try Unlock again."; done(); });
      });
    });
    return asking;
  }

  Array.prototype.forEach.call(document.querySelectorAll("[data-acq-drop]"), function (box) {
    var input = box.querySelector("[data-acq-input]"), zone = box.querySelector("[data-acq-zone]");
    var list = box.querySelector("[data-acq-list]"), error = box.querySelector("[data-acq-error]");
    var maxFiles = +input.getAttribute("data-max-files"), maxBytes = +input.getAttribute("data-max-mb") * 1024 * 1024;
    var allowed = input.getAttribute("data-extensions").split(",");
    var canSet = typeof DataTransfer === "function";
    boxes.push({ input: input, error: error, show: show });

    function ext(file) { return (file.name.split(".").pop() || "").toLowerCase(); }

    function problem(files) {
      if (files.length > maxFiles) { return "Choose at most " + maxFiles + " files (pages)."; }
      for (var i = 0; i < files.length; i++) {
        if (files[i].name.indexOf(".") < 0 || allowed.indexOf(ext(files[i])) < 0) { return "“" + files[i].name + "” is not a PDF, Excel (XLSX), JPG or PNG file."; }
        if (!files[i].size) { return "“" + files[i].name + "” is empty."; }
        if (files[i].size > maxBytes) { return "“" + files[i].name + "” is larger than " + input.getAttribute("data-max-mb") + " MB."; }
      }
      return "";
    }

    function set(files) {
      if (!canSet) { return; }
      var transfer = new DataTransfer();
      files.forEach(function (f) { transfer.items.add(f); });
      input.files = transfer.files;
    }

    /* A newly chosen PDF is checked at once; a locked one asks for its password. */
    function inspect(files) {
      if (!checkUrl || !state) { return; }
      files.forEach(function (file) {
        var entry = info(file);
        if (entry.status !== "new") { return; }
        if (ext(file) !== "pdf") { entry.status = "ok"; return; }
        entry.status = "checking";
        check(file).then(function (result) {
          if (entry.removed) { return; }
          if (result.status === "locked") { entry.status = "locked"; show(); unlock(file, false, show); return; }
          entry.status = "ok"; entry.message = result.status === "error" ? result.message : ""; show();
        }).catch(function () { entry.status = "ok"; show(); });  // the server checks it again on Read
      });
    }

    function show() {
      var files = Array.prototype.slice.call(input.files || []);
      var message = problem(files);
      error.textContent = message;
      error.hidden = !message;
      input.setCustomValidity(message);
      list.innerHTML = "";
      list.hidden = !files.length;
      zone.classList.toggle("has-files", files.length > 0);
      files.forEach(function (file, index) {
        var entry = info(file);
        var li = document.createElement("li");
        li.className = "acq-file is-" + entry.status;
        li.innerHTML = '<span class="file-badge"></span><span class="file-info"><span class="file-name"></span><span class="file-size"></span></span>' +
          (entry.status === "locked" ? '<button type="button" class="schedule-btn acq-unlock-btn">Unlock</button>' : "") +
          (canSet ? '<button type="button" class="file-remove" title="Remove">&times;</button>' : "");
        li.querySelector(".file-badge").textContent = ext(file).toUpperCase().slice(0, 4);
        li.querySelector(".file-name").textContent = (files.length > 1 ? "Page " + (index + 1) + " · " : "") + file.name;
        var note = { checking: "Checking…", locked: "Password-protected · enter the password to read it", unlocked: "Password-protected · unlocked" }[entry.status];
        li.querySelector(".file-size").textContent = size(file.size) + (note ? " · " + note : "") + (entry.message ? " · " + entry.message : "");
        var open = li.querySelector(".acq-unlock-btn");
        if (open) {
          open.setAttribute("aria-label", "Unlock " + file.name);
          open.addEventListener("click", function () { entry.message = ""; unlock(file, false, show); });
        }
        var remove = li.querySelector(".file-remove");
        if (remove) {
          remove.setAttribute("aria-label", "Remove " + file.name);
          remove.addEventListener("click", function () { entry.removed = true; files.splice(index, 1); set(files); show(); });
        }
        list.appendChild(li);
      });
    }

    function added(files) { inspect(files); show(); }

    input.addEventListener("change", function () { added(Array.prototype.slice.call(input.files || [])); });
    ["dragenter", "dragover"].forEach(function (type) {
      zone.addEventListener(type, function (e) { e.preventDefault(); zone.classList.add("is-over"); });
    });
    ["dragleave", "drop"].forEach(function (type) {
      zone.addEventListener(type, function () { zone.classList.remove("is-over"); });
    });
    zone.addEventListener("drop", function (e) {
      e.preventDefault();
      if (!e.dataTransfer || !e.dataTransfer.files.length) { return; }
      var dropped = Array.prototype.slice.call(e.dataTransfer.files);
      var files = Array.prototype.slice.call(input.files || []).concat(dropped);
      if (canSet) { set(files); } else { input.files = e.dataTransfer.files; }
      added(dropped);
    });
    show();
  });

  /* Reading: every locked file must be unlocked (or removed) first. The passwords go with the files, one per file in
     order, only to read them. */
  if (uploadForm) {
    uploadForm.addEventListener("submit", function (event) {
      Array.prototype.forEach.call(uploadForm.querySelectorAll("[data-acq-pw]"), function (el) { el.remove(); });
      for (var i = 0; i < boxes.length; i++) {
        var files = Array.prototype.slice.call(boxes[i].input.files || []);
        var waiting = files.filter(function (f) { var s = info(f).status; return s === "locked" || s === "checking"; });
        if (waiting.length) {
          event.preventDefault();
          event.stopImmediatePropagation();
          var first = waiting[0], busy = info(first).status === "checking";
          boxes[i].error.textContent = busy ? "“" + first.name + "” is still being checked. Please wait a moment."
            : "“" + first.name + "” is password-protected. Click Unlock to enter its password, or remove it.";
          boxes[i].error.hidden = false;
          boxes[i].error.scrollIntoView({ block: "center", behavior: "smooth" });
          return;
        }
        files.forEach(function (f) {
          var hidden = document.createElement("input");
          hidden.type = "hidden"; hidden.name = "password_for_" + boxes[i].input.name; hidden.value = info(f).password || "";
          hidden.setAttribute("data-acq-pw", "");
          uploadForm.appendChild(hidden);
        });
      }
    }, true);
  }

  /* ------------------------------------------------------------ one document from its section (new delivery)
     The section's Upload button (or its empty area, where a file can also be dropped) chooses the file; it is checked
     (type, size, a password-protected PDF asks for its password), then sent at once with the review form as it is,
     so the corrections already made are kept. */
  var review = document.querySelector("[data-acq-review]");
  var reading = document.querySelector("[data-acq-reading]");

  function pickError(input, message) {
    var section = document.querySelector('label[for="' + input.id + '"]').closest("section");
    var note = section.querySelector("[data-acq-pick-error]");
    if (!note) {
      note = document.createElement("p");
      note.className = "field-help is-invalid acq-pick-error";
      note.setAttribute("role", "alert");
      note.setAttribute("data-acq-pick-error", "");
      section.querySelector(".panel-body").prepend(note);
    }
    note.textContent = message;
    note.hidden = !message;
  }

  function pickProblem(input, files) {
    var max = +input.getAttribute("data-max-files"), maxMb = +input.getAttribute("data-max-mb");
    var allowed = input.getAttribute("data-extensions").split(",");
    if (!files.length) { return "Choose a file."; }
    if (files.length > max) { return "Choose at most " + max + " files (pages)."; }
    for (var i = 0; i < files.length; i++) {
      var ext = (files[i].name.split(".").pop() || "").toLowerCase();
      if (files[i].name.indexOf(".") < 0 || allowed.indexOf(ext) < 0) { return "“" + files[i].name + "” is not a PDF, Excel (XLSX), JPG or PNG file."; }
      if (!files[i].size) { return "“" + files[i].name + "” is empty."; }
      if (files[i].size > maxMb * 1024 * 1024) { return "“" + files[i].name + "” is larger than " + maxMb + " MB."; }
    }
    return "";
  }

  /* Each PDF checked in turn; a locked one asks for its password (again when wrong). Resolves when every file is
     open, or rejects with the name of one left locked. */
  function opened(files) {
    var chain = Promise.resolve();
    files.forEach(function (file) {
      chain = chain.then(function () {
        if (!checkUrl || !state || !/\.pdf$/i.test(file.name)) { return; }
        return check(file).then(function (result) {
          if (result.status === "error") { throw new Error(result.message || "“" + file.name + "” could not be read."); }
          if (result.status !== "locked") { return; }
          return askFor(file, false);
        });
      });
    });
    return chain;
  }

  /* The system's password dialog until the password opens the file; Cancel leaves it unread. */
  function askFor(file, wrong) {
    if (typeof window.askPdfPassword !== "function") {
      return Promise.reject(new Error("“" + file.name + "” is password-protected."));
    }
    return window.askPdfPassword(file.name, wrong).then(function (password) {
      if (password === null) { throw new Error("“" + file.name + "” is password-protected. Upload it again and enter its password."); }
      return check(file, password).then(function (result) {
        if (result.status === "locked") { return askFor(file, true); }
        info(file).password = password;
      });
    });
  }

  function sendPick(input) {
    var files = Array.prototype.slice.call(input.files || []);
    var problem = pickProblem(input, files);
    pickError(input, problem);
    if (problem) { input.value = ""; return; }
    opened(files).then(function () {
      var pickForm = input.form;
      Array.prototype.forEach.call(pickForm.querySelectorAll("[data-acq-copied]"), function (el) { el.remove(); });
      function carry(name, value) {
        var hidden = document.createElement("input");
        hidden.type = "hidden"; hidden.name = name; hidden.value = value;
        hidden.setAttribute("data-acq-copied", "");
        pickForm.appendChild(hidden);
      }
      if (review && review.querySelector('input[name="csrf_token"]') && pickForm.action.indexOf("/upload") > 0) {
        new FormData(review).forEach(function (value, name) {
          if (name !== "csrf_token" && !(value instanceof File)) { carry(name, value); }
        });
      }
      files.forEach(function (f) { carry("password_for_files", state ? (info(f).password || "") : ""); });
      if (review) { review.setAttribute("data-leaving", ""); }
      if (reading) {
        reading.querySelector("[data-acq-reading-text]").textContent = "Reading the " + input.getAttribute("data-title") + "…";
        reading.hidden = false;
      }
      pickForm.submit();
    }).catch(function (error) {
      input.value = "";
      pickError(input, error.message);
    });
  }

  Array.prototype.forEach.call(document.querySelectorAll("[data-acq-pick]"), function (input) {
    input.addEventListener("change", function () { sendPick(input); });
  });
  Array.prototype.forEach.call(document.querySelectorAll("[data-acq-pick-zone]"), function (zone) {
    var input = document.getElementById(zone.getAttribute("for"));
    ["dragenter", "dragover"].forEach(function (type) {
      zone.addEventListener(type, function (e) { e.preventDefault(); zone.classList.add("is-over"); });
    });
    ["dragleave", "drop"].forEach(function (type) {
      zone.addEventListener(type, function () { zone.classList.remove("is-over"); });
    });
    zone.addEventListener("drop", function (e) {
      e.preventDefault();
      if (!input || !e.dataTransfer || !e.dataTransfer.files.length || typeof DataTransfer !== "function") { return; }
      var transfer = new DataTransfer();
      Array.prototype.forEach.call(e.dataTransfer.files, function (f) { transfer.items.add(f); });
      input.files = transfer.files;
      sendPick(input);
    });
  });
  /* Back from another page (the browser's cache): the reading notice is taken away. */
  window.addEventListener("pageshow", function () {
    if (reading) { reading.hidden = true; }
    if (review) { review.removeAttribute("data-leaving"); }
  });

  /* A document that was not properly read: the dialog says so, and Reupload Document opens its file chooser (the
     click counts as the user's, so the browser allows it). Cancel leaves the file as it is. */
  var unread = document.querySelector("[data-acq-problem]");
  if (unread && typeof window.confirmAction === "function") {
    var unreadInput = document.getElementById("pick-" + unread.getAttribute("data-acq-problem"));
    window.confirmAction({
      title: unread.getAttribute("data-acq-problem-name") + ": not properly read",
      message: "This document was not properly read. Please reupload the document to ensure that its information can be correctly extracted.",
      accept: "Reupload Document",
      cancel: "Cancel",
      onAccept: function () { if (unreadInput) { unreadInput.click(); } }
    });
  }

  /* ------------------------------------------------------------ a locked PDF */
  var locked = document.querySelector("[data-acq-locked]");
  if (locked && typeof window.askPdfPassword === "function") {
    var unlock = locked.querySelector("[data-acq-unlock]"), cancel = document.querySelector("[data-acq-cancel]");
    window.askPdfPassword(locked.getAttribute("data-file"), locked.hasAttribute("data-wrong")).then(function (password) {
      if (password === null) {
        cancel.submit();
        return;
      }
      unlock.querySelector("[data-acq-password]").value = password;
      var button = unlock.querySelector("button.schedule-btn-primary");
      if (typeof unlock.requestSubmit === "function") { unlock.requestSubmit(button); } else { unlock.submit(); }
    });
  }

  /* ------------------------------------------------------------ review tables */
  var form = document.querySelector("[data-acq-review]");
  if (!form) { return; }
  var maxRows = +form.getAttribute("data-max-rows") || 300;
  var stale = form.querySelector("[data-acq-stale]");

  function refresh(kind) {
    var body = form.querySelector('[data-acq-rows="' + kind + '"]');
    if (!body) { return; }
    var count = form.querySelector('[data-acq-count="' + kind + '"]'), empty = form.querySelector('[data-acq-empty="' + kind + '"]');
    if (count) { count.textContent = body.children.length; }
    if (empty) { empty.hidden = body.children.length > 0; }
    var add = form.querySelector('[data-acq-add="' + kind + '"]');
    if (add) { add.disabled = body.children.length >= maxRows; }
  }

  function changed() {
    if (stale) { stale.hidden = false; }
  }

  /* The rows of a sheet, with the row Add Row copies (in its <template>), so a column is added or removed in all. */
  function itemRows(table) {
    var list = Array.prototype.slice.call(table.tBodies[0].rows);
    if (table.hasAttribute("data-acq-item-table")) {
      var template = form.querySelector('[data-acq-template="item"]');
      if (template) { list = list.concat(Array.prototype.slice.call(template.content.querySelectorAll("tr"))); }
    }
    return list;
  }

  /* Description cells grow with their text, like a spreadsheet cell with wrapping on. */
  function grow(area) { area.style.height = "auto"; area.style.height = area.scrollHeight + "px"; }
  Array.prototype.forEach.call(form.querySelectorAll("[data-acq-grow]"), grow);
  form.addEventListener("input", function (event) { if (event.target.matches("[data-acq-grow]")) { grow(event.target); } });

  form.addEventListener("click", function (event) {
    var typeItems = event.target.closest("[data-acq-type-items]");
    if (typeItems) {
      var emptyBox = form.querySelector("[data-acq-items-empty]"), itemsBody = form.querySelector("[data-acq-items-body]");
      if (emptyBox) { emptyBox.hidden = true; }
      if (itemsBody) { itemsBody.hidden = false; }
      var tools = form.querySelector("[data-acq-item-tools]");
      if (tools) { tools.hidden = false; }
      var addRow = form.querySelector('[data-acq-add="item"]');
      if (addRow && !form.querySelector('[data-acq-rows="item"]').children.length) { addRow.click(); }
      return;
    }
    /* The notice sheets: a detail is a column (label above, value below). */
    var addCol = event.target.closest("[data-acq-add-col]");
    if (addCol) {
      var place = addCol.getAttribute("data-acq-add-col");
      var sheet = form.querySelector('[data-acq-columns="' + place + '"]');
      var head = form.querySelector('[data-acq-col-head="' + place + '"]'), cell = form.querySelector('[data-acq-col-cell="' + place + '"]');
      if (!sheet || !head || !cell || form.querySelectorAll("[data-acq-fcard], [data-acq-columns] th").length >= 40) { return; }
      sheet.tHead.rows[0].appendChild(head.content.cloneNode(true));
      sheet.tBodies[0].rows[0].appendChild(cell.content.cloneNode(true));
      sheet.closest(".sheet-wrap").scrollLeft = 99999;
      sheet.tHead.rows[0].lastElementChild.querySelector("input[type=text]").focus();
      return;
    }
    /* The slip details: a detail is a labelled field in the grid. */
    var addField = event.target.closest("[data-acq-add-field]");
    if (addField) {
      var where = addField.getAttribute("data-acq-add-field");
      var grid = form.querySelector('[data-acq-fields="' + where + '"]');
      var card = form.querySelector('[data-acq-field-template="' + where + '"]');
      if (!grid || !card || form.querySelectorAll("[data-acq-fcard], [data-acq-columns] th").length >= 40) { return; }
      grid.appendChild(card.content.cloneNode(true));
      grid.lastElementChild.querySelector("input[type=text]").focus();
      form.dispatchEvent(new Event("input"));
      return;
    }
    var removeField = event.target.closest("[data-acq-remove-field]");
    if (removeField) {
      removeField.closest("[data-acq-fcard]").remove();
      form.dispatchEvent(new Event("input"));
      return;
    }
    /* The items table: a column of its own (Stock No., Remarks...) gets a cell in every row, and in Add Row's. */
    if (event.target.closest("[data-acq-add-item-col]")) {
      var items = form.querySelector("[data-acq-item-table]");
      var colHead = form.querySelector("[data-acq-item-col-head]"), colCell = form.querySelector("[data-acq-item-col-cell]");
      if (!items || !colHead || !colCell || items.tHead.rows[0].cells.length >= 26) { return; }
      var headRow = items.tHead.rows[0];
      /* After the document's columns, before the page's own (Match to, Remove). */
      var at = Array.prototype.findIndex.call(headRow.cells, function (cell) { return cell.matches(".acq-match-col, .acq-tools-col"); });
      if (at < 0) { at = headRow.cells.length; }
      headRow.insertBefore(colHead.content.cloneNode(true), headRow.cells[at] || null);
      itemRows(items).forEach(function (tr) { tr.insertBefore(colCell.content.cloneNode(true), tr.cells[at] || null); });
      headRow.cells[at].querySelector("input[type=text]").focus();
      items.closest(".sheet-wrap").scrollLeft = 99999;
      form.dispatchEvent(new Event("input"));
      return;
    }
    var removeCol = event.target.closest("[data-acq-remove-col]");
    if (removeCol) {
      var th = removeCol.closest("th"), table = th.closest("table"), at = th.cellIndex;
      th.remove();
      itemRows(table).forEach(function (tr) { if (tr.cells[at]) { tr.cells[at].remove(); } });
      form.dispatchEvent(new Event("input"));
      return;
    }
    var add = event.target.closest("[data-acq-add]");
    if (add) {
      var kind = add.getAttribute("data-acq-add");
      var template = form.querySelector('[data-acq-template="' + kind + '"]');
      var body = form.querySelector('[data-acq-rows="' + kind + '"]');
      if (!template || !body || body.children.length >= maxRows) { return; }
      body.appendChild(template.content.cloneNode(true));
      var row = body.lastElementChild;
      Array.prototype.forEach.call(row.querySelectorAll("[data-acq-grow]"), grow);
      var first = row.querySelector("input[type=text], textarea");
      if (first) { first.focus(); }
      refresh(kind);
      changed();
      return;
    }
    var remove = event.target.closest("[data-acq-remove]");
    if (remove) {
      var line = remove.closest("tr"), owner = line.parentElement.getAttribute("data-acq-rows");
      var next = line.nextElementSibling || line.previousElementSibling;
      line.remove();
      refresh(owner);
      changed();
      var focus = next && next.querySelector("input[type=text], textarea");
      if (focus) { focus.focus(); } else { var adder = form.querySelector('[data-acq-add="' + owner + '"]'); if (adder) { adder.focus(); } }
    }
  });

  var rows = form.querySelector('[data-acq-rows="item"]');
  if (rows) {
    rows.addEventListener("input", changed);
    rows.addEventListener("change", changed);
  }
  ["field", "item"].forEach(refresh);

  /* ------------------------------------------------------------ Confirm Acquisition */
  var confirm = form.querySelector("[data-acq-confirm]");
  if (!confirm || typeof window.confirmAction !== "function") { return; }
  confirm.addEventListener("click", function (event) {
    var reviewed = form.querySelector("[data-acq-reviewed]");
    if (reviewed && !reviewed.checked) {
      event.preventDefault();
      reviewed.setCustomValidity("Check the flagged rows, then tick this box.");
      reviewed.reportValidity();
      reviewed.addEventListener("change", function () { reviewed.setCustomValidity(""); }, { once: true });
      return;
    }
    if (!form.checkValidity()) { return; }  // the browser shows what is missing
    event.preventDefault();
    var compare = form.querySelector('button[name="action"][value="compare"]');
    if (stale && !stale.hidden && compare) {
      window.confirmAction({
        title: "Compare again first?",
        message: "The delivered rows changed after the last comparison. Compare again to see the result before confirming.",
        accept: "Compare Again", cancel: "Not now",
        onAccept: function () { form.requestSubmit(compare); }
      });
      return;
    }
    var complete = confirm.getAttribute("data-result") === "COMPLETE";
    window.confirmAction({
      title: "Confirm acquisition?",
      message: complete
        ? "The delivery will be recorded as complete, and the delivered quantities added to the record."
        : "The delivery will be recorded with its discrepancies, and the quantities received added to the record. Check the remarks, reason and follow-up actions first.",
      accept: "Confirm",
      onAccept: function () { form.requestSubmit(confirm); }  // no click: this check is not run again
    });
  });
})();
