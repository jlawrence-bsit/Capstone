/* After an IT asset import: the pop-up with the laboratories its PCs were put in (_placed_pcs_dialog.html), opened once. */
(function () {
  "use strict";
  var dialog = document.getElementById("placed-pcs");
  if (!dialog || typeof dialog.showModal !== "function") { return; }
  dialog.querySelector("[data-dialog-close]").addEventListener("click", function () { dialog.close(); });
  dialog.showModal();
  dialog.focus();
})();
