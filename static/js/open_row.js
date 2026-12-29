/* A click anywhere on a row with data-open="address" opens its record, except on its check box, links and buttons.
   Used by the Archive and the Procurement Officer's lists. It listens on the document, so rows replaced by a search or
   filter keep working. The pointer over such a row is in css/table_rows.css. */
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
