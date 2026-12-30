/* IT Asset Management: the pop-up that asks whether to assign the waiting PCs to the laboratories (opened after an import, and by
   the button over the list), and the one that says where they were put (_pc_assignment_dialogs.html). */
(function () {
  "use strict";
  function ready(id) {
    var dialog = document.getElementById(id);
    if (!dialog || typeof dialog.showModal !== "function") { return null; }
    dialog.querySelector("[data-dialog-close]").addEventListener("click", function () { dialog.close(); });
    return dialog;
  }
  function open(dialog) { dialog.showModal(); dialog.focus(); }

  // Which PCs each laboratory would get: read once, when the pop-up opens, so a click shows them at once.
  function list(dialog) {
    var labs = dialog.querySelector("[data-pcs-url]");
    if (!labs || labs.dataset.read) { return; }
    labs.dataset.read = "1";
    function each(fill) {
      labs.querySelectorAll("[data-lab]").forEach(function (lab) {
        var items = lab.querySelector("ol");
        items.textContent = "";
        fill(lab.dataset.lab, items);
      });
    }
    function line(items, words) {
      var item = document.createElement("li");
      words.forEach(function (word) {
        var part = document.createElement("span");
        part.textContent = word;
        item.appendChild(part);
      });
      items.appendChild(item);
    }
    fetch(labs.dataset.pcsUrl, { headers: { "X-Requested-With": "fetch" }, credentials: "same-origin" }).then(function (answer) {
      if (!answer.ok) { throw new Error(); }
      return answer.json();
    }).then(function (found) {
      each(function (name, items) {
        (found[name] || []).forEach(function (pc) { line(items, pc); });
        if (!found[name]) { line(items, ["The list has changed. Refresh the page."]); }
      });
    }).catch(function () {
      delete labs.dataset.read;  // tried again the next time it opens
      each(function (name, items) { line(items, ["Unable to load the PCs. Close this and try again."]); });
    });
  }

  var placed = ready("placed-pcs"), ask = ready("assign-pcs");
  if (ask) {
    var button = document.querySelector("[data-assign-open]"), form = ask.querySelector("form");
    if (button) { button.addEventListener("click", function () { open(ask); list(ask); }); }
    form.addEventListener("submit", function () {  // one press is enough; the answer comes with the next page
      setTimeout(function () { form.querySelectorAll("button").forEach(function (one) { one.disabled = true; }); });
    });
  }
  if (placed) { open(placed); } else if (ask && ask.hasAttribute("data-ask")) { open(ask); list(ask); }
})();
