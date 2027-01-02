/* The Transfer form of a PC (equipment_transfer_form.html): the whole PC, or the components that are ticked. Components that go to a laboratory
   ask for the PC that receives them; only the PCs without a working one of what is ticked are offered. The System Unit is the PC itself: its internal parts
   go with it, and it gets a number of its own in the other laboratory. */
(function () {
    "use strict";
    var given = document.getElementById("transfer-parts"), form = given && given.closest("form");
    if (!form) return;
    var data = JSON.parse(given.textContent), to = form.elements.to, pc = form.elements.to_pc;
    var list = form.querySelector("[data-parts]"), field = form.querySelector("[data-to-pc]"), reason = form.elements.reason.closest(".field");

    function plain(name) { return name.toLowerCase().replace(/laboratory/g, "lab").replace(/[\W_]+/g, ""); }
    var unit = list.querySelector("input[value=system_unit]"), inside = Array.prototype.slice.call(list.querySelectorAll("[data-inside]"));
    // Locked, not disabled: a disabled box is grey whatever its colour.
    function locked(box) { return box.getAttribute("aria-disabled") === "true"; }
    function follow() {
        inside.forEach(function (box) {
            if (unit.checked && !locked(box)) { box.before_ = box.checked; box.checked = true; }
            if (!unit.checked && locked(box)) { box.checked = !!box.before_; }
            box.setAttribute("aria-disabled", String(unit.checked));
        });
    }
    list.addEventListener("click", function (event) { if (inside.indexOf(event.target) !== -1 && locked(event.target)) event.preventDefault(); });
    function refresh() {
        var parts = form.elements.what.value === "parts";
        list.hidden = !parts;
        follow();
        to.setAttribute("data-choices", JSON.stringify(parts && !unit.checked ? data.places : data.choices));
        var lab = Object.keys(data.receivers).filter(function (name) { return plain(name) === plain(to.value); })[0], asked = parts && !unit.checked && lab !== undefined;
        field.hidden = !asked;
        pc.disabled = !asked;
        reason.classList.toggle("is-two", asked);
        reason.classList.toggle("is-wide", !asked);
        if (!asked) return;
        var ticked = Array.prototype.filter.call(form.querySelectorAll("input[name=part]"), function (box) { return box.checked; });
        var found = data.receivers[lab].filter(function (one) { return ticked.every(function (box) { return one[1][box.value]; }); });
        var names = ticked.map(function (box) { return box.getAttribute("data-label"); });
        pc.setAttribute("data-choices", JSON.stringify(
            !ticked.length ? [["Select the components first", "", true]] :
            !found.length ? [["No PC here needs " + (names.length === 1 ? "a " + names[0] : "all of these components"), "", true]] :
            found.map(function (one) { return [one[0], ticked.map(function (box, i) { return names[i] + ": " + one[1][box.value]; }).join(", "), false]; })));
    }
    form.addEventListener("change", refresh);
    form.addEventListener("input", refresh);
    if (unit.checked) inside.forEach(function (box) { box.checked = false; });  // ticked only because they go with it
    refresh();
})();
