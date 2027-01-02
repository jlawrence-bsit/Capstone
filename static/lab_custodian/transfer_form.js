/* The Transfer form of a PC (equipment_transfer_form.html): the whole PC, the components that are ticked, or the one it was opened for. Components that go to a laboratory
   ask for the PC that receives them; only the PCs without a working one of what is ticked are offered. */
(function () {
    "use strict";
    var given = document.getElementById("transfer-parts"), form = given && given.closest("form");
    if (!form) return;
    var data = JSON.parse(given.textContent), to = form.elements.to, pc = form.elements.to_pc;
    var list = form.querySelector("[data-parts]"), field = form.querySelector("[data-to-pc]"), reason = form.elements.reason.closest(".field");

    function plain(name) { return name.toLowerCase().replace(/laboratory/g, "lab").replace(/[\W_]+/g, ""); }
    function refresh() {
        var parts = form.elements.what.value === "parts";
        if (list) list.hidden = !parts;
        to.setAttribute("data-choices", JSON.stringify(parts ? data.places : data.choices));
        var lab = Object.keys(data.receivers).filter(function (name) { return plain(name) === plain(to.value); })[0], asked = parts && lab !== undefined;
        field.hidden = !asked;
        pc.disabled = !asked;
        reason.classList.toggle("is-two", asked);
        reason.classList.toggle("is-wide", !asked);
        if (!asked) return;
        var ticked = Array.prototype.filter.call(form.querySelectorAll("input[name=part]"), function (box) { return box.type === "hidden" || box.checked; });
        var found = data.receivers[lab].filter(function (one) { return ticked.every(function (box) { return one[1][box.value]; }); });
        var names = ticked.map(function (box) { return box.getAttribute("data-label"); });
        pc.setAttribute("data-choices", JSON.stringify(
            !ticked.length ? [["Select the components first", "", true]] :
            !found.length ? [["No PC here needs " + (names.length === 1 ? "a " + names[0] : "all of these components"), "", true]] :
            found.map(function (one) { return [one[0], ticked.map(function (box, i) { return names[i] + ": " + one[1][box.value]; }).join(", "), false]; })));
    }
    form.addEventListener("change", refresh);
    form.addEventListener("input", refresh);
    refresh();
})();
