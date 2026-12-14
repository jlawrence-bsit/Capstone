/* Delivery details: Record delivery.
   - Checks the receipt in the browser first (the server checks it again).
   - A receipt for the whole remaining quantity completes the order: the button becomes "Confirm Delivery" and
     submitting opens the Confirm Delivery Completion dialog. Only Confirm Delivery sends it (with confirm=1). */
(function () {
  var form = document.querySelector("[data-delivery-receipt]");
  var dialog = document.getElementById("delivery-confirm-dialog");
  if (!form) return;

  var remaining = parseInt(form.getAttribute("data-remaining"), 10) || 0;
  var unit = form.getAttribute("data-unit") || "";
  var qty = form.querySelector("[data-receipt-qty]");
  var date = form.querySelector("[data-receipt-date]");
  var receiver = form.querySelector("[data-receipt-receiver]");
  var confirmField = form.querySelector("[data-confirm-field]");
  var submit = form.querySelector("[data-receipt-submit]");
  var help = form.querySelector("[data-receipt-help]");

  function quantity() { return parseInt(qty.value, 10); }
  function completes() { return quantity() === remaining; }

  function sync() {
    var n = quantity();
    var label = completes() ? "Confirm Delivery" : "Record delivery";
    if (!submit.classList.contains("is-loading")) submit.textContent = label;
    if (help) {
      help.textContent = isNaN(n) || n < 1
        ? "Up to " + remaining.toLocaleString() + " " + unit + " remaining."
        : n > remaining
          ? "More than the " + remaining.toLocaleString() + " " + unit + " remaining."
          : (remaining - n).toLocaleString() + " " + unit + " will remain after this delivery.";
      help.classList.toggle("is-invalid", n > remaining);
    }
    qty.setCustomValidity(n > remaining ? "The quantity received cannot exceed the remaining " + remaining.toLocaleString() + "." : "");
  }

  function check() {
    if (date && date.value && date.value > date.max) date.setCustomValidity("The actual delivery date cannot be in the future.");
    else if (date) date.setCustomValidity("");
    receiver.value = receiver.value.trim();
    return form.reportValidity();
  }

  function formatDate(value) {
    var parts = (value || "").split("-");
    if (parts.length !== 3) return "—";
    return new Date(+parts[0], +parts[1] - 1, +parts[2]).toLocaleDateString(undefined, { year: "numeric", month: "long", day: "numeric" });
  }

  qty.addEventListener("input", sync);
  sync();

  form.addEventListener("submit", function (event) {
    if (confirmField.value === "1") return;  // confirmed in the dialog: let it go
    if (!check()) {
      event.preventDefault();
      event.stopPropagation();
      return;
    }
    if (!completes() || !dialog || typeof dialog.showModal !== "function") return;
    event.preventDefault();
    event.stopPropagation();  // keep the shared loading state off until it is confirmed
    dialog.querySelector("[data-confirm-delivered]").textContent = (remaining + (parseInt(form.getAttribute("data-delivered"), 10) || 0)).toLocaleString() + " " + unit;
    dialog.querySelector("[data-confirm-date]").textContent = formatDate(date.value);
    dialog.querySelector("[data-confirm-receiver]").textContent = receiver.value || "—";
    var proofInput = form.querySelector("[data-proof-input]");
    var proofFile = proofInput && proofInput.files[0];
    dialog.querySelector("[data-confirm-proof]").textContent = proofFile ? proofFile.name : "None attached";
    dialog.showModal();
    dialog.querySelector("[data-confirm-cancel]").focus();
  });

  if (!dialog) return;
  dialog.querySelector("[data-confirm-cancel]").addEventListener("click", function () { dialog.close(); });
  dialog.addEventListener("click", function (event) { if (event.target === dialog) dialog.close(); });
  dialog.addEventListener("close", function () { if (confirmField.value !== "1") qty.focus(); });
  dialog.querySelector("[data-confirm-accept]").addEventListener("click", function () {
    confirmField.value = "1";
    dialog.close();
    if (typeof form.requestSubmit === "function") form.requestSubmit(submit);
    else form.submit();
  });
})();

/* Proof of delivery: one file, chosen by drag and drop or browsing.
   - Checked before it is sent: PDF, PNG or JPG, not empty, within the size limit, and its contents really are that
     kind of file (the server checks all of this again).
   - The chosen file shows as a card with a thumbnail (images), its size, Preview, Replace and Remove. */
(function () {
  var field = document.querySelector("[data-proof]");
  if (!field) return;
  var zone = field.querySelector("[data-proof-zone]");
  var input = field.querySelector("[data-proof-input]");
  var card = field.querySelector("[data-proof-card]");
  var thumb = field.querySelector("[data-proof-thumb]");
  var nameEl = field.querySelector("[data-proof-name]");
  var metaEl = field.querySelector("[data-proof-meta]");
  var openLink = field.querySelector("[data-proof-open]");
  var status = field.querySelector("[data-proof-status]");
  var maxBytes = (parseInt(field.getAttribute("data-max-mb"), 10) || 10) * 1024 * 1024;
  var extensions = (field.getAttribute("data-extensions") || "pdf,png,jpg,jpeg").split(",");
  var url = null;

  function extensionOf(name) {
    var dot = name.lastIndexOf(".");
    return dot < 0 ? "" : name.slice(dot + 1).toLowerCase();
  }
  function size(bytes) {
    if (bytes < 1024) return bytes + " B";
    if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(0) + " KB";
    return (bytes / (1024 * 1024)).toFixed(1) + " MB";
  }
  function say(text, isError) {
    status.textContent = text || "";
    status.hidden = !text;
    status.classList.toggle("is-error", !!isError);
  }
  function release() {
    if (url) URL.revokeObjectURL(url);
    url = null;
  }
  function clear() {
    release();
    input.value = "";
    card.hidden = true;
    zone.hidden = false;
  }
  // The first bytes must match the type the name claims (a renamed file is refused).
  function signatureOk(file, extension) {
    return file.slice(0, 8).arrayBuffer().then(function (buffer) {
      var b = new Uint8Array(buffer);
      if (extension === "pdf") return b[0] === 0x25 && b[1] === 0x50 && b[2] === 0x44 && b[3] === 0x46;
      if (extension === "png") return b[0] === 0x89 && b[1] === 0x50 && b[2] === 0x4E && b[3] === 0x47;
      return b[0] === 0xFF && b[1] === 0xD8 && b[2] === 0xFF;
    }).catch(function () { return true; });
  }
  function show(file, extension) {
    release();
    url = URL.createObjectURL(file);
    thumb.textContent = "";
    thumb.className = "proof-thumb proof-thumb-" + (extension === "pdf" ? "pdf" : "image");
    if (extension === "pdf") {
      thumb.textContent = "PDF";
    } else {
      var img = document.createElement("img");
      img.src = url;
      img.alt = "";
      thumb.appendChild(img);
    }
    nameEl.textContent = file.name;
    nameEl.title = file.name;
    metaEl.textContent = (extension === "pdf" ? "PDF document" : extension.toUpperCase() + " image") + " · " + size(file.size);
    openLink.href = url;
    zone.hidden = true;
    card.hidden = false;
    say("");
  }
  function accept(file) {
    if (!file) return;
    var extension = extensionOf(file.name);
    if (extensions.indexOf(extension) < 0) {
      clear(); say("“" + file.name + "” is not supported. Attach a PDF, PNG or JPG file.", true); return;
    }
    if (!file.size) { clear(); say("“" + file.name + "” is empty.", true); return; }
    if (file.size > maxBytes) {
      clear(); say("“" + file.name + "” is " + size(file.size) + ". The limit is " + size(maxBytes) + ".", true); return;
    }
    signatureOk(file, extension).then(function (ok) {
      if (!ok) { clear(); say("“" + file.name + "” does not look like a valid " + extension.toUpperCase() + " file.", true); return; }
      if (input.files[0] !== file && typeof DataTransfer === "function") {
        var transfer = new DataTransfer();
        transfer.items.add(file);
        input.files = transfer.files;
      }
      show(file, extension);
    });
  }

  zone.addEventListener("click", function () { input.click(); });
  zone.addEventListener("keydown", function (event) {
    if (event.key === "Enter" || event.key === " ") { event.preventDefault(); input.click(); }
  });
  input.addEventListener("change", function () { accept(input.files[0]); });
  ["dragenter", "dragover"].forEach(function (type) {
    zone.addEventListener(type, function (event) { event.preventDefault(); zone.classList.add("is-over"); });
  });
  ["dragleave", "drop"].forEach(function (type) {
    zone.addEventListener(type, function (event) { event.preventDefault(); zone.classList.remove("is-over"); });
  });
  zone.addEventListener("drop", function (event) {
    var files = event.dataTransfer && event.dataTransfer.files;
    if (!files || !files.length) return;
    if (files.length > 1) say("Only one file can be attached. The first one was used.", false);
    accept(files[0]);
  });
  field.querySelector("[data-proof-replace]").addEventListener("click", function () { input.click(); });
  field.querySelector("[data-proof-remove]").addEventListener("click", function () {
    clear(); say("File removed."); zone.focus();
  });
  window.addEventListener("pagehide", release);
})();
