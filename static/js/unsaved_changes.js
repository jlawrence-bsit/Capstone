/* Unsaved changes (form[data-guard-changes]): leaving the page without saving asks first, but only when something in
   the form is different from what was opened. data-changed: the form came back with changes that were not saved.
   data-guard-always: asks also when nothing was changed yet, as the page is an item's own page with its fields open.
   data-guard-ignore: names of fields that are kept for the next item and are no change by themselves.
   - Links, and buttons that send another form (Logout), ask in the system's own dialog.
   - Closing or reloading the tab and the browser's Back button can only ask in the browser's own one. */
(function () {
  "use strict";
  var form = document.querySelector("form[data-guard-changes]");
  if (!form || typeof window.confirmAction !== "function") { return; }
  var leaving = false, ignored = ["csrf_token", "item_key"].concat((form.getAttribute("data-guard-ignore") || "").split(" "));

  /* What would be saved. Empty fields and the keys of rows are left out, so an added blank row is not a change. */
  function content() {
    var parts = [];
    new FormData(form).forEach(function (value, name) {
      if (ignored.indexOf(name) !== -1) { return; }
      if (value instanceof File) { value = value.name ? [value.name, value.size, value.lastModified].join("|") : ""; }
      value = value.trim();
      if (value) { parts.push([name, value]); }
    });
    return JSON.stringify(parts);
  }
  var opened = content();
  // data-leaving: the page sends the form's contents on with another form (they are kept, not lost).
  function changed() { return !leaving && !form.hasAttribute("data-leaving") && (form.hasAttribute("data-changed") || content() !== opened); }

  function asks() { return changed() || (!leaving && form.hasAttribute("data-guard-always")); }

  function ask(event, go) {
    var unsaved = changed();
    event.preventDefault();
    event.stopImmediatePropagation();
    window.confirmAction({
      title: unsaved ? "Unsaved Changes" : "Leave This Page?",
      message: unsaved ? "You have changes that are not saved. Do you want to leave without saving them?" : "You are still editing. Nothing has been changed yet.",
      cancel: "Stay",
      accept: unsaved ? "Leave Without Saving" : "Leave",
      onAccept: function () { leaving = true; go(); }
    });
  }

  window.addEventListener("click", function (event) {
    var link = event.target.closest && event.target.closest("a[href]");
    if (!link || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) { return; }
    if (link.hasAttribute("download") || (link.target && link.target !== "_self") || !/^https?:$/.test(link.protocol)) { return; }
    if (link.hash && link.href.split("#")[0] === window.location.href.split("#")[0]) { return; }
    if (asks()) { ask(event, function () { window.location.assign(link.href); }); }
  }, true);

  window.addEventListener("submit", function (event) {
    if (event.target === form) { return; }  // saving: decided below, once the page's own checks have run
    var other = event.target, button = event.submitter;
    if (asks()) { ask(event, function () { other.requestSubmit(button || undefined); }); }
  }, true);
  // Saving leaves without asking, but only if the save really goes ahead: a check on the page (a missing field, a
  // warning that asks first) may stop it, and then leaving must still ask.
  window.addEventListener("submit", function (event) {
    if (event.target === form && !event.defaultPrevented) { leaving = true; }
  });

  window.addEventListener("beforeunload", function (event) {
    if (changed()) { event.preventDefault(); event.returnValue = ""; }
  });
  window.addEventListener("pageshow", function (event) { if (event.persisted) { leaving = false; } });
})();
