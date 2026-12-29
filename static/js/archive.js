/* Archive: a click anywhere on a row opens the record, except on its check box and buttons. */
(function () {
  "use strict";
  document.addEventListener("click", function (event) {
    var row = event.target.closest("tr[data-open]");
    if (!row || event.defaultPrevented || event.target.closest("a, button, input, label, form, .pick-cell, .col-actions")) { return; }
    if (String(window.getSelection())) { return; }  // selecting text is not opening
    var url = row.getAttribute("data-open");
    if (event.ctrlKey || event.metaKey) { window.open(url, "_blank", "noopener"); } else { window.location.assign(url); }
  });
})();
