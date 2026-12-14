/* Delivery item form:
   - Unit of Measure only offers the units of the chosen Type (Supply or Property), with "Other…" for a typed unit.
   - Remaining Quantity = Ordered - Delivered, worked out as the ordered quantity is typed.
   - The revised date and the reason for the delay show (and the reason is required) only when the status is Delayed. */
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

  var qty = document.querySelector("[data-qty]");
  if (qty) {
    var ordered = qty.querySelector("[data-ordered]");
    var remaining = qty.querySelector("[data-remaining]");
    var delivered = parseInt(qty.getAttribute("data-delivered"), 10) || 0;
    var updateRemaining = function () {
      var n = parseInt(ordered.value, 10);
      remaining.textContent = isNaN(n) ? "—" : Math.max(n - delivered, 0).toLocaleString();
    };
    ordered.addEventListener("input", updateRemaining);
    updateRemaining();
  }

  var status = document.querySelector("[data-delivery-status]");
  if (status) {
    var syncDelay = function () {
      var delayed = status.value === "DELAYED";
      document.querySelectorAll("[data-delay-field]").forEach(function (field) { field.hidden = !delayed; });
      var reason = document.querySelector("[data-delay-reason]");
      if (reason) reason.required = delayed;
    };
    status.addEventListener("change", syncDelay);
    syncDelay();
  }
})();
