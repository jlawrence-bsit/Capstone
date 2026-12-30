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

  var placed = ready("placed-pcs"), ask = ready("assign-pcs");
  if (ask) {
    var button = document.querySelector("[data-assign-open]"), form = ask.querySelector("form");
    if (button) { button.addEventListener("click", function () { open(ask); }); }
    form.addEventListener("submit", function () {  // one press is enough; the answer comes with the next page
      setTimeout(function () { form.querySelectorAll("button").forEach(function (one) { one.disabled = true; }); });
    });
  }
  if (placed) { open(placed); } else if (ask && ask.hasAttribute("data-ask")) { open(ask); }
})();
