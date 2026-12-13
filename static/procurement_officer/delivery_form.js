/* Delivery item form:
   - Status only offers the statuses of the chosen Stage.
   - Unit of Measure only offers the units of the chosen Type (Supply or Property), with "Other…" for a typed unit. */
(function () {
  // Show only the <optgroup> of `list` whose data-<attr> matches `control`, and keep a valid option selected.
  function linkGroups(control, list, attr, onChange) {
    if (!control || !list) return;
    function sync() {
      var keep = false;
      list.querySelectorAll("optgroup").forEach(function (group) {
        var active = group.getAttribute("data-" + attr) === control.value;
        group.hidden = !active;
        group.disabled = !active;
        var chosen = list.selectedOptions[0];
        if (active && chosen && chosen.parentNode === group) keep = true;
      });
      if (!keep) {
        var first = list.querySelector('optgroup[data-' + attr + '="' + control.value + '"] option');
        if (first) first.selected = true;
      }
      if (onChange) onChange();
    }
    control.addEventListener("change", sync);
    sync();
  }

  linkGroups(
    document.querySelector("[data-delivery-stage]"),
    document.querySelector("[data-delivery-status]"),
    "stage"
  );

  var type = document.querySelector("[data-delivery-type]");
  var unit = document.querySelector("[data-delivery-unit]");
  var other = document.querySelector("[data-delivery-unit-other]");

  function syncUnitExtras() {
    if (other && unit) {
      var isOther = unit.value === "__OTHER__";
      other.hidden = !isOther;
      other.required = isOther;
    }
    document.querySelectorAll("[data-unit-help]").forEach(function (help) {
      help.hidden = !type || help.getAttribute("data-unit-help") !== type.value;
    });
  }

  linkGroups(type, unit, "type", syncUnitExtras);
  if (unit) unit.addEventListener("change", syncUnitExtras);
})();
