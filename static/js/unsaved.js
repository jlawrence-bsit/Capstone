/* Forms that take a while to fill in (form.event-edit): the browser asks before the page is left with changes that
   were not saved. Saving, or leaving without having changed anything, never asks. */
(function () {
  "use strict";
  var changed = false;
  function inForm(event) { return event.target.closest && event.target.closest("form.event-edit"); }
  ["input", "change"].forEach(function (type) {
    document.addEventListener(type, function (event) { if (event.isTrusted && inForm(event)) { changed = true; } });
  });
  document.addEventListener("submit", function () { changed = false; });
  window.addEventListener("beforeunload", function (event) {
    if (changed) { event.preventDefault(); event.returnValue = ""; }
  });
})();
