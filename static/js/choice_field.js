/* A text field with choices: <input type="text" data-choices="One|Two|Three">. Opening it lists them; picking one fills the field, and anything
   else can be typed instead. Choices with a note, or that cannot be picked: data-choices='[["One", "its note", false], ["Two", "", true]]'. Arrow keys, Enter and Escape work as in a dropdown. The list is a popover, so a table never cuts it. */
(function () {
    "use strict";
    var list = null, field = null, at = -1;

    function options() { return list ? Array.prototype.slice.call(list.children) : []; }
    function close() {
        if (!list) return;
        field.setAttribute("aria-expanded", "false");
        field.removeAttribute("aria-activedescendant");
        list.remove();
        list = field = null;
        at = -1;
    }
    function place() {
        var box = field.getBoundingClientRect(), below = window.innerHeight - box.bottom;
        list.style.width = Math.max(box.width, 170) + "px";
        list.style.left = Math.max(8, Math.min(box.left, window.innerWidth - Math.max(box.width, 170) - 8)) + "px";
        list.style.top = (below < list.offsetHeight + 12 && box.top > list.offsetHeight + 12 ? box.top - list.offsetHeight - 6 : box.bottom + 6) + "px";
    }
    function mark(index) {
        at = index;
        options().forEach(function (option, i) { option.classList.toggle("is-active", i === at); });
        if (at < 0) field.removeAttribute("aria-activedescendant");
        else field.setAttribute("aria-activedescendant", options()[at].id);
    }
    function choose(option) { if (!option.classList.contains("is-disabled")) pick(option.getAttribute("data-value")); }
    function pick(text) {
        var input = field;
        input.value = text;
        input.removeAttribute("aria-invalid");
        close();
        input.dispatchEvent(new Event("input", { bubbles: true }));
        input.dispatchEvent(new Event("change", { bubbles: true }));
        input.focus();
        close();
    }
    function choices(input) {
        var given = input.getAttribute("data-choices");
        return given.charAt(0) === "[" ? JSON.parse(given) : given.split("|").map(function (text) { return [text, "", false]; });
    }
    function open(input) {
        if (field === input || input.disabled || input.readOnly) return;
        close();
        field = input;
        list = document.createElement("div");
        list.id = "choice-list";
        list.className = "smenu-list choice-list";
        list.setAttribute("role", "listbox");
        list.setAttribute("aria-label", "Choices");
        choices(input).forEach(function (choice, i) {
            var text = choice[0], option = document.createElement("div");
            option.id = "choice-" + i;
            option.className = "smenu-option";
            option.setAttribute("role", "option");
            option.setAttribute("aria-selected", String(text.toLowerCase() === input.value.trim().toLowerCase()));
            option.textContent = text + (choice[1] ? " (" + choice[1] + ")" : "");
            option.setAttribute("data-value", text);
            if (choice[2]) { option.classList.add("is-disabled"); option.setAttribute("aria-disabled", "true"); }
            list.appendChild(option);
        });
        document.body.appendChild(list);
        if (list.showPopover) { list.setAttribute("popover", "manual"); list.showPopover(); }
        input.setAttribute("aria-expanded", "true");
        place();
    }
    function wanted(target) { return target.closest && target.closest("input[data-choices]"); }

    document.querySelectorAll("input[data-choices]").forEach(function (input) {
        input.setAttribute("role", "combobox");
        input.setAttribute("aria-haspopup", "listbox");
        input.setAttribute("aria-controls", "choice-list");
        input.setAttribute("aria-expanded", "false");
    });
    document.addEventListener("mousedown", function (event) {
        var option = list && event.target.closest && event.target.closest("#choice-list .smenu-option");
        if (option) { event.preventDefault(); choose(option); }
        else if (list && !list.contains(event.target) && event.target !== field) close();
    });
    document.addEventListener("click", function (event) { var input = wanted(event.target); if (input) open(input); });
    document.addEventListener("focusout", function (event) { if (event.target === field) close(); });
    document.addEventListener("input", function (event) { if (event.target === field) close(); });  // typing something else
    document.addEventListener("keydown", function (event) {
        var input = wanted(event.target);
        if (!input) return;
        if (event.key === "ArrowDown" || event.key === "ArrowUp") {
            event.preventDefault();
            open(input);
            var count = options().length, step = event.key === "ArrowDown" ? 1 : -1;
            if (count) mark(at < 0 ? (step > 0 ? 0 : count - 1) : (at + step + count) % count);
        } else if (event.key === "Enter" && list && at >= 0) {
            event.preventDefault();  // the choice, not the form
            choose(options()[at]);
        } else if (event.key === "Escape" && list) {
            event.stopPropagation();
            close();
        }
    }, true);
    window.addEventListener("resize", close);
    document.addEventListener("scroll", function (event) { if (list && !list.contains(event.target)) close(); }, true);
})();
