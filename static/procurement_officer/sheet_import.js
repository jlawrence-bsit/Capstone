/* Import of an edited Excel file: choosing or dropping the file opens the review at once. Nothing is saved until it is
   confirmed there, and the server checks the file again (services/shared/sheets.py). */
(function () {
  "use strict";
  var form = document.querySelector("[data-import-form]");
  if (!form) { return; }
  var zone = form.querySelector("[data-import-zone]"), input = form.querySelector("[data-import-input]");
  var status = form.querySelector("[data-import-status]"), busy = false;
  var maxMb = parseInt(form.getAttribute("data-max-mb"), 10) || 4;

  function say(message, isError) {
    status.textContent = message || "";
    status.classList.toggle("is-error", !!isError);
  }
  function accept(file) {
    if (!file || busy) { return; }
    var problem = "";
    if (!/\.xlsx$/i.test(file.name)) { problem = "is not an Excel Workbook (.xlsx)."; }
    else if (!file.size) { problem = "is empty."; }
    else if (file.size > maxMb * 1024 * 1024) { problem = "is larger than " + maxMb + " MB."; }
    if (problem) { input.value = ""; say("“" + file.name + "” " + problem, true); return; }
    busy = true;
    zone.classList.add("is-busy");
    say("Checking “" + file.name + "”…");
    form.submit();
  }

  zone.addEventListener("click", function (event) { if (event.target !== input && !busy) { input.click(); } });
  zone.addEventListener("keydown", function (event) {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); if (!busy) { input.click(); } }
  });
  input.addEventListener("change", function () { accept(input.files[0]); });
  ["dragenter", "dragover", "dragleave", "drop"].forEach(function (type) {
    zone.addEventListener(type, function (event) {
      event.preventDefault();
      zone.classList.toggle("is-over", type === "dragenter" || type === "dragover");
      if (type !== "drop" || busy) { return; }
      if (event.dataTransfer.files.length > 1) { say("Import one file at a time.", true); return; }
      input.files = event.dataTransfer.files;
      accept(input.files[0]);
    });
  });
  /* Back from the review: the page may come from the browser's memory, still showing "Checking". */
  window.addEventListener("pageshow", function (event) {
    if (event.persisted) { busy = false; input.value = ""; zone.classList.remove("is-busy"); say(""); }
  });
})();
