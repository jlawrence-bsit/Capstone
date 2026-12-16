/* Event document uploader: drag and drop, multiple files, queue with per-file remove, upload progress. */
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

  var maxFiles = parseInt(form.dataset.maxFiles, 10) || 10;
  var maxBytes = (parseInt(form.dataset.maxMb, 10) || 20) * 1024 * 1024;
  var extensions = (form.dataset.extensions || "").toLowerCase().split(",");
  var existing = parseInt(form.dataset.existing, 10) || 0;
  var maxTotal = parseInt(form.dataset.maxTotal, 10) || 50;
  var queue = [];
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

  function sync() {
    var dt = new DataTransfer();
    queue.forEach(function (f) { dt.items.add(f); });
    input.files = dt.files;
    list.hidden = actions.hidden = !queue.length;
    list.innerHTML = "";
    queue.forEach(function (f, i) {
      var li = document.createElement("li");
      var badge = document.createElement("span"); badge.className = "file-badge"; badge.textContent = ext(f.name).toUpperCase().slice(0, 4);
      var info = document.createElement("span"); info.className = "file-info";
      var name = document.createElement("span"); name.className = "file-name"; name.textContent = f.name;
      var meta = document.createElement("span"); meta.className = "file-size"; meta.textContent = size(f.size);
      info.appendChild(name); info.appendChild(meta);
      var rm = document.createElement("button"); rm.type = "button"; rm.className = "file-remove"; rm.setAttribute("aria-label", "Remove " + f.name); rm.innerHTML = "&times;";
      rm.addEventListener("click", function () { if (!busy) { queue.splice(i, 1); sync(); } });
      li.appendChild(badge); li.appendChild(info); li.appendChild(rm);
      list.appendChild(li);
    });
    submit.textContent = queue.length > 1 ? "Upload " + queue.length + " Documents" : "Upload Document";
  }

  function add(files) {
    var problems = [];
    Array.prototype.forEach.call(files, function (f) {
      if (extensions.indexOf(ext(f.name)) < 0) { problems.push("“" + f.name + "” is not an allowed file type."); return; }
      if (f.size > maxBytes) { problems.push("“" + f.name + "” is larger than " + form.dataset.maxMb + " MB."); return; }
      if (f.size === 0) { problems.push("“" + f.name + "” is empty."); return; }
      if (queue.some(function (q) { return key(q) === key(f); })) { return; }
      if (queue.length >= maxFiles) { problems.push("Only " + maxFiles + " files can be uploaded at a time."); return; }
      if (existing + queue.length >= maxTotal) { problems.push("An event can hold at most " + maxTotal + " documents."); return; }
      queue.push(f);
    });
    sync();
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
    if (!window.XMLHttpRequest || !window.FormData) { return; }
    e.preventDefault();
    busy = true; zone.classList.add("is-busy"); submit.disabled = true; progress.hidden = false; bar.style.width = "0%";
    say("Uploading " + queue.length + (queue.length === 1 ? " document…" : " documents…"));
    var data = new FormData(form);
    var xhr = new XMLHttpRequest();
    xhr.open("POST", form.action);
    xhr.upload.addEventListener("progress", function (ev) { if (ev.lengthComputable) { bar.style.width = Math.round(ev.loaded / ev.total * 100) + "%"; } });
    xhr.addEventListener("load", function () { window.location.assign((xhr.responseURL || window.location.href).split("#")[0]); });
    xhr.addEventListener("error", function () {
      busy = false; zone.classList.remove("is-busy"); submit.disabled = false; progress.hidden = true;
      say("The upload could not be completed. Check your connection and try again.", true);
    });
    xhr.send(data);
  });
})();
