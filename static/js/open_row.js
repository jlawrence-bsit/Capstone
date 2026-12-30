/* A click anywhere on a row with data-open="address" opens its record, except on its check box, links and buttons,
   and on a text that is cut off: a click there shows it in full (js/table_rows.js).
   A row with data-expand="id" shows the row of that id under it instead (Version History of the Terms). Used by every
   list whose records have a page of their own: no View button is needed. It listens on the document, so rows replaced by a search or
   filter keep working. The pointer over such a row is in css/table_rows.css. */
(function () {
  "use strict";
  document.addEventListener("click", function (event) {
    var row = event.target.closest("tr[data-open], tr[data-expand]");
    if (!row || event.defaultPrevented || event.target.closest("a, button:not(.row-link), input, select, textarea, summary, label, form, .pick-cell, .col-actions, td.is-cut")) { return; }
    if (String(window.getSelection())) { return; }  // selecting text is not opening
    if (row.hasAttribute("data-expand")) {
      var more = document.getElementById(row.getAttribute("data-expand")), button = row.querySelector("button.row-link");
      more.hidden = !more.hidden;
      if (button) { button.setAttribute("aria-expanded", String(!more.hidden)); }
      return;
    }
    var url = row.getAttribute("data-open");
    if (event.ctrlKey || event.metaKey) { window.open(url, "_blank", "noopener"); } else { window.location.assign(url); }
  });
})();
