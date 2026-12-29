/* Registration positions: the picker, the color code and the suggested colors of a position follow each other, and its
   card shows the color before it is saved. A color that would be refused is explained in its card right away: the rules
   are those of color_problem in services/shared/positions.py, which checks them again when the colors are saved. */
(function () {
    "use strict";

    var HEX = /^#[0-9A-F]{6}$/;
    var form = document.querySelector("form[data-min-contrast]");
    if (!form) return;
    var minContrast = Number(form.dataset.minContrast);
    var minDistance = Number(form.dataset.minDistance);

    function rgb(color) {
        return [1, 3, 5].map(function (at) { return parseInt(color.slice(at, at + 2), 16); });
    }
    function contrastWithWhite(color) {
        var light = rgb(color).map(function (c) {
            c /= 255;
            return c <= 0.03928 ? c / 12.92 : Math.pow((c + 0.055) / 1.055, 2.4);
        });
        return 1.05 / (0.2126 * light[0] + 0.7152 * light[1] + 0.0722 * light[2] + 0.05);
    }
    function similar(first, second) {
        var a = rgb(first), b = rgb(second);
        return Math.sqrt(a.reduce(function (sum, x, i) { return sum + Math.pow(x - b[i], 2); }, 0)) < minDistance;
    }

    var rows = Array.from(form.querySelectorAll("[data-position-row]")).map(function (card) {
        var text = card.querySelector("[data-color-text]");
        return {
            card: card,
            name: card.dataset.positionName,
            text: text,
            saved: text.dataset.saved.toUpperCase(),
            picker: card.querySelector("[data-color-picker]"),
            badge: card.querySelector(".position-badge"),
            undo: card.querySelector("[data-color-undo]"),
            problem: card.querySelector("[data-color-problem]"),
            swatches: card.querySelectorAll("[data-swatch]")
        };
    });

    function colorOf(row) { return row.text.value.trim().toUpperCase(); }

    /* The other position whose color is too close to this one, if any. */
    function tooClose(row, color) {
        return rows.find(function (other) {
            return other !== row && HEX.test(colorOf(other)) && similar(color, colorOf(other));
        });
    }

    function problemOf(row, color) {
        if (color === row.saved) return "";  // like the server: only a changed color is checked
        if (!HEX.test(color)) return "Enter a six-digit color code, like #0F766E.";
        if (contrastWithWhite(color) < minContrast) return "This color is too light to read on white. Choose a darker one.";
        var other = tooClose(row, color);
        return other ? "This color is too close to \"" + other.name + "\". Each position needs its own color." : "";
    }

    function show(row) {
        var color = colorOf(row);
        var problem = problemOf(row, color);
        row.text.setCustomValidity(problem);
        row.text.setAttribute("aria-invalid", problem ? "true" : "false");
        if (row.problem.textContent !== problem) row.problem.textContent = problem;
        row.undo.hidden = color === row.saved;
        row.swatches.forEach(function (swatch) {
            var chosen = swatch.value === color;
            var other = chosen ? null : tooClose(row, swatch.value);
            var label = swatch.dataset.label || (swatch.dataset.label = swatch.title);
            swatch.setAttribute("aria-pressed", chosen ? "true" : "false");
            swatch.disabled = !!other;
            swatch.title = other ? label + ": too close to " + other.name : label;
            swatch.setAttribute("aria-label", swatch.title);
        });
        if (!HEX.test(color)) return;
        row.picker.value = color.toLowerCase();
        row.card.style.setProperty("--position-color", color);
        if (row.badge) row.badge.style.setProperty("--position-color", color);
    }
    function showAll() { rows.forEach(show); }  // a color also decides what the other positions may use

    rows.forEach(function (row) {
        function choose(color) {
            row.text.value = color.toUpperCase();
            row.text.dispatchEvent(new Event("input", { bubbles: true }));
        }
        row.picker.addEventListener("input", function () { choose(row.picker.value); });
        row.swatches.forEach(function (swatch) {
            swatch.addEventListener("click", function () { choose(swatch.value); });
        });
        row.undo.addEventListener("click", function () {
            choose(row.saved);
            row.text.focus();
        });
        row.text.addEventListener("input", showAll);
        row.text.addEventListener("change", function () {  // a code pasted without its #
            var code = row.text.value.trim();
            if (/^#?[0-9A-Fa-f]{6}$/.test(code)) choose("#" + code.replace("#", ""));
        });
    });
    window.addEventListener("pageshow", showAll);
    showAll();
})();
