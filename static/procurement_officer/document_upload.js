/* Event document uploader: drag and drop, multiple files, queue with per-file remove, upload progress.
   Each chosen file's official Proposal No. is read by the server (data-read-numbers) and shown in the queue for the
   Procurement Officer to check or type before uploading; it becomes the PROP NO. when the event is submitted.
   Every file needs a valid Proposal No. that is not used yet (checked with data-check-numbers, and again on upload). */
(function () {
  "use strict";
  var form = document.querySelector("[data-uploader]");
  if (!form || !window.DataTransfer) { return; }

  var zone = form.querySelector("[data-dropzone]");
  var input = form.querySelector(".dropzone-input");
  var list = form.querySelector("[data-queue]");
  var actions = form.querySelector("[data-actions]");
  var statusEl = form.querySelector(".upload-status");
  var progress = form.querySelector("[data-progress]");
  var bar = form.querySelector("[data-progress-bar]");
  var submit = form.querySelector("[data-submit]");
  var readUrl = form.getAttribute("data-read-numbers"), checkUrl = form.getAttribute("data-check-numbers");
  var csrf = form.querySelector("[name=csrf_token]").value;

  var maxFiles = parseInt(form.dataset.maxFiles, 10) || 10;
  var maxBytes = (parseInt(form.dataset.maxMb, 10) || 20) * 1024 * 1024;
  var extensions = (form.dataset.extensions || "").toLowerCase().split(",");
  var existing = parseInt(form.dataset.existing, 10) || 0;
  var maxTotal = parseInt(form.dataset.maxTotal, 10) || 50;
  var FORMAT = /^[A-Za-z0-9]+(?:[./-][A-Za-z0-9]+)*$/;
  var queue = [];   // {file, number, status (reading | found | check | missing | duplicate | locked | typed | ok | bad), message}
  var busy = false;

  function ext(name) { var i = name.lastIndexOf("."); return i < 0 ? "" : name.slice(i + 1).toLowerCase(); }
  function size(n) { return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : Math.max(1, Math.round(n / 1024)) + " KB"; }
  function key(f) { return f.name + "|" + f.size + "|" + f.lastModified; }

  function say(message, isError) {
    if (isError && typeof window.showToast === "function") {
      statusEl.hidden = true; statusEl.textContent = "";
      window.showToast("error", message);
      return;
    }
    statusEl.hidden = !message;
    statusEl.textContent = message || "";
    statusEl.className = "upload-status";
  }

  function formatProblem(number) {
    if (!number) { return "Type the Proposal No. written on the document."; }
    if (number.length > 50) { return "The Proposal No. can have at most 50 characters."; }
    if (number.length < 3 || !FORMAT.test(number) || !/[0-9]/.test(number)) {
      return "Use letters and digits, with - / or . between them (e.g. 2027-CCSFP-03).";
    }
    return "";
  }
  function twin(entry) {
    var mine = entry.number.toUpperCase();
    return mine && queue.some(function (other) { return other !== entry && other.number.toUpperCase() === mine; });
  }
  function ready(entry) {
    return ["found", "check", "ok"].indexOf(entry.status) >= 0 && !formatProblem(entry.number) && !twin(entry);
  }

  /* The Proposal No. line of one queued file: what was read and whether it can be used. */
  function paint(entry) {
    var row = entry.row;
    if (!row) { return; }
    var note = row.querySelector("[data-number-note]"), field = row.querySelector("[data-number]");
    var text = entry.message || "", tone = "";
    if (entry.status === "reading") { text = "Reading the Proposal No.…"; tone = "is-reading"; }
    else if (twin(entry)) { text = "The same Proposal No. is given to another file."; tone = "is-bad"; }
    else if (entry.status === "found" || entry.status === "ok") { tone = "is-ok"; }
    else if (entry.status === "check") { tone = "is-check"; }
    else if (entry.status === "typed") { text = "Checking…"; tone = "is-reading"; }
    else { tone = "is-bad"; }
    note.textContent = text;
    note.className = "doc-number-note " + tone;
    field.classList.toggle("is-invalid", tone === "is-bad");
    field.setAttribute("aria-invalid", tone === "is-bad" ? "true" : "false");
    field.disabled = entry.status === "reading" || busy;
    row.querySelector("[data-unlock]").hidden = entry.status !== "locked";
    if (document.activeElement !== field) { field.value = entry.number; }
  }

  function refresh() {
    queue.forEach(paint);
    var reading = queue.some(function (e) { return e.status === "reading" || e.status === "typed"; });
    submit.disabled = busy || reading;
    submit.textContent = reading ? "Reading Proposal Nos.…" : (queue.length > 1 ? "Upload " + queue.length + " Documents" : "Upload Document");
  }

  function sync() {
    var dt = new DataTransfer();
    queue.forEach(function (entry) { dt.items.add(entry.file); });
    input.files = dt.files;
    list.hidden = actions.hidden = !queue.length;
    list.innerHTML = "";
    queue.forEach(function (entry, i) {
      var f = entry.file;
      var li = document.createElement("li"); li.className = "doc-queue-item";
      var top = document.createElement("div"); top.className = "doc-queue-file";
      var badge = document.createElement("span"); badge.className = "file-badge"; badge.textContent = ext(f.name).toUpperCase().slice(0, 4);
      var info = document.createElement("span"); info.className = "file-info";
      var name = document.createElement("span"); name.className = "file-name"; name.textContent = f.name;
      var meta = document.createElement("span"); meta.className = "file-size"; meta.textContent = size(f.size);
      info.appendChild(name); info.appendChild(meta);
      var rm = document.createElement("button"); rm.type = "button"; rm.className = "file-remove"; rm.setAttribute("aria-label", "Remove " + f.name); rm.innerHTML = "&times;";
      rm.addEventListener("click", function () { if (!busy) { queue.splice(i, 1); sync(); } });
      top.appendChild(badge); top.appendChild(info); top.appendChild(rm);

      var line = document.createElement("div"); line.className = "doc-number";
      var id = "proposal-number-" + i;
      var label = document.createElement("label"); label.setAttribute("for", id); label.textContent = "Proposal No.";
      var field = document.createElement("input");
      field.type = "text"; field.id = id; field.name = "proposal_number"; field.maxLength = 50; field.required = true;
      field.autocomplete = "off"; field.spellcheck = false; field.setAttribute("data-number", "");
      field.placeholder = "e.g. 2027-CCSFP-03";
      var note = document.createElement("p"); note.setAttribute("data-number-note", ""); note.id = id + "-note";
      field.setAttribute("aria-describedby", note.id);
      field.addEventListener("input", function () { typed(entry, field.value.trim()); });
      // A password-protected PDF whose password was not entered: Unlock asks for it again.
      var open = document.createElement("button"); open.type = "button"; open.className = "schedule-btn doc-number-unlock";
      open.textContent = "Unlock"; open.hidden = true; open.setAttribute("data-unlock", "");
      open.setAttribute("aria-label", "Enter the password of " + f.name);
      open.addEventListener("click", function () { if (!busy) { unlock(entry, false); } });
      line.appendChild(label); line.appendChild(field); line.appendChild(note); line.appendChild(open);

      li.appendChild(top); li.appendChild(line);
      list.appendChild(li);
      entry.row = li;
    });
    refresh();
  }

  /* A typed or corrected number: checked for its form here, then against the saved ones on the server. */
  function typed(entry, number) {
    entry.number = number;
    clearTimeout(entry.timer);
    var problem = formatProblem(number);
    if (problem) { entry.status = "bad"; entry.message = problem; refresh(); return; }
    entry.status = "typed"; refresh();
    entry.timer = setTimeout(function () {
      var body = new FormData();
      body.append("number", number); body.append("csrf_token", csrf);
      fetch(checkUrl, { method: "POST", body: body, credentials: "same-origin", headers: { Accept: "application/json" } })
        .then(function (r) { return r.json(); })
        .then(function (data) {
          if (entry.number !== number) { return; }  // typed again since
          var found = data.problems && data.problems[number];
          entry.status = found ? "bad" : "ok";
          entry.message = found || "Typed by you: not used by another proposal.";
          refresh();
        })
        .catch(function () {
          if (entry.number !== number) { return; }
          entry.status = "ok"; entry.message = "Could not check now; it is checked again when you upload."; refresh();
        });
    }, 350);
  }

  function post(entries, password) {
    var body = new FormData();
    entries.forEach(function (entry) { body.append("documents", entry.file, entry.file.name); });
    if (password !== null) { body.append("password", password); }
    body.append("csrf_token", csrf);
    return fetch(readUrl, { method: "POST", body: body, credentials: "same-origin", headers: { Accept: "application/json" } })
      .then(function (r) {
        if (r.status === 429) { throw new Error("Too many files read in a short time. Type the Proposal Nos."); }
        return r.json().catch(function () { throw new Error("The Proposal Nos. could not be read. Type them."); });
      })
      .then(function (data) {
        if (data.error) { throw new Error(data.error); }
        return data;
      });
  }

  function apply(entry, result) {
    entry.number = result.number || "";
    entry.status = result.status || "missing";
    entry.message = result.message || "";
  }

  /* Ask the server for the Proposal No. of newly chosen files. A password-protected PDF comes back "locked": its
     password is asked for (pdf_password.js) and the file is read again with it. */
  function read(entries) {
    post(entries, null)
      .then(function (data) {
        entries.forEach(function (entry, i) {
          if (entry.status !== "reading") { return; }  // typed while it was being read
          apply(entry, data.results[i] || {});
        });
        refresh();
        return entries.filter(function (e) { return e.status === "locked"; }).reduce(function (chain, entry) {
          return chain.then(function () { return unlock(entry, false); });
        }, Promise.resolve());
      })
      .then(function () {
        var first = queue.filter(function (e) { return !ready(e); })[0];
        if (first && first.row) { first.row.querySelector("[data-number]").focus(); }
      })
      .catch(function (error) {
        entries.forEach(function (entry) {
          if (entry.status === "reading") { entry.status = "missing"; entry.message = error.message || "Type the Proposal No."; }
        });
        refresh();
      });
  }

  function unlock(entry, wrong) {
    if (queue.indexOf(entry) < 0) { return Promise.resolve(); }  // removed meanwhile
    var ask = typeof window.askPdfPassword === "function" ? window.askPdfPassword(entry.file.name, wrong) : Promise.resolve(null);
    return ask.then(function (password) {
      if (password === null) {
        entry.status = "locked";
        entry.message = "Password-protected: the Proposal No. was not read. Click Unlock to enter the password, or type it.";
        refresh();
        return;
      }
      entry.status = "reading"; refresh();
      return post([entry], password).then(function (data) {
        var result = data.results[0] || {};
        if (entry.status !== "reading") { return; }
        if (result.status === "locked") { entry.status = "locked"; refresh(); return unlock(entry, true); }  // incorrect password
        apply(entry, result);
        refresh();
      }).catch(function (error) {
        if (entry.status === "reading") { entry.status = "missing"; entry.message = error.message || "Type the Proposal No."; refresh(); }
      });
    });
  }

  function add(files) {
    var problems = [], added = [];
    Array.prototype.forEach.call(files, function (f) {
      if (extensions.indexOf(ext(f.name)) < 0) { problems.push("“" + f.name + "” is not an allowed file type."); return; }
      if (f.size > maxBytes) { problems.push("“" + f.name + "” is larger than " + form.dataset.maxMb + " MB."); return; }
      if (f.size === 0) { problems.push("“" + f.name + "” is empty."); return; }
      if (queue.some(function (q) { return key(q.file) === key(f); })) { return; }
      if (queue.length >= maxFiles) { problems.push("Only " + maxFiles + " files can be uploaded at a time."); return; }
      if (existing + queue.length >= maxTotal) { problems.push("An event can hold at most " + maxTotal + " documents."); return; }
      var entry = { file: f, number: "", status: "reading", message: "" };
      queue.push(entry); added.push(entry);
    });
    sync();
    if (added.length) { read(added); }
    var unique = problems.filter(function (p, i) { return problems.indexOf(p) === i; });
    say(unique.join(" "), unique.length > 0);
  }

  zone.addEventListener("click", function (e) { if (!busy && e.target !== input) { input.click(); } });
  zone.addEventListener("keydown", function (e) { if ((e.key === "Enter" || e.key === " ") && !busy) { e.preventDefault(); input.click(); } });
  input.addEventListener("click", function (e) { e.stopPropagation(); });
  input.addEventListener("change", function () { var picked = Array.prototype.slice.call(input.files); add(picked); });

  var depth = 0;
  ["dragenter", "dragover"].forEach(function (t) {
    zone.addEventListener(t, function (e) { e.preventDefault(); if (t === "dragenter") { depth++; } zone.classList.add("is-over"); });
  });
  zone.addEventListener("dragleave", function () { depth = Math.max(0, depth - 1); if (!depth) { zone.classList.remove("is-over"); } });
  zone.addEventListener("drop", function (e) {
    e.preventDefault(); depth = 0; zone.classList.remove("is-over");
    if (!busy && e.dataTransfer && e.dataTransfer.files.length) { add(e.dataTransfer.files); }
  });
  // A file dropped beside the zone should not make the browser navigate away from the page.
  window.addEventListener("dragover", function (e) { e.preventDefault(); });
  window.addEventListener("drop", function (e) { e.preventDefault(); });

  form.querySelector("[data-clear]").addEventListener("click", function () { if (!busy) { queue = []; sync(); say(""); } });

  // Saving or submitting the event reloads it: do not silently drop files that are not uploaded yet.
  document.addEventListener("submit", function (e) {
    if (e.target === form || !e.target.closest(".schedule-page") || (!queue.length && !busy)) { return; }
    e.preventDefault(); e.stopImmediatePropagation();
    say(busy ? "Wait for the upload to finish." : "Upload the selected documents first, or clear them.", true);
  }, true);

  form.addEventListener("submit", function (e) {
    if (busy) { e.preventDefault(); return; }
    if (!queue.length) { e.preventDefault(); say("Choose or drop at least one document.", true); return; }
    var unready = queue.filter(function (entry) { return !ready(entry); });
    if (unready.length) {
      e.preventDefault();
      say("Check the Proposal No. of every document: " + unready.length + (unready.length === 1 ? " needs" : " need") + " a valid number that is not used yet.", true);
      unready[0].row.querySelector("[data-number]").focus();
      return;
    }
    if (!window.XMLHttpRequest || !window.FormData) { return; }
    e.preventDefault();
    var data = new FormData(form);  // files and Proposal Nos. in the same order
    busy = true; zone.classList.add("is-busy"); refresh(); progress.hidden = false; bar.style.width = "0%";
    say("Uploading " + queue.length + (queue.length === 1 ? " document…" : " documents…"));
    var xhr = new XMLHttpRequest();
    xhr.open("POST", form.action);
    xhr.upload.addEventListener("progress", function (ev) { if (ev.lengthComputable) { bar.style.width = Math.round(ev.loaded / ev.total * 100) + "%"; } });
    xhr.addEventListener("load", function () { window.location.assign((xhr.responseURL || window.location.href).split("#")[0]); });
    xhr.addEventListener("error", function () {
      busy = false; zone.classList.remove("is-busy"); progress.hidden = true; refresh();
      say("The upload could not be completed. Check your connection and try again.", true);
    });
    xhr.send(data);
  });
})();

/* Proposal No. of an uploaded document (Proposal Documents table, before Submit): Save shows once it is changed. */
(function () {
  "use strict";
  document.querySelectorAll(".doc-number-form").forEach(function (form) {
    var field = form.querySelector("[name=proposal_number]"), save = form.querySelector("[data-number-save]");
    var saved = field.value;
    field.addEventListener("input", function () { save.hidden = field.value.trim() === saved; });
  });
})();
