/* System Configuration forms (form[data-dirty-form]): Save can only be pressed once something has changed, and Cancel
   (optional, [data-dirty-reset]) puts the saved values back. A field may give its saved value in data-saved. data-dirty-now on the
   form: what it shows is not saved yet, Save can be pressed at once. */
(function () {
    "use strict";

    document.querySelectorAll("form[data-dirty-form]").forEach(function (form) {
        // form.elements also has the buttons that stand outside the form with form="its id".
        var all = Array.prototype.slice.call(form.elements);
        var save = all.find(function (item) { return item.hasAttribute("data-dirty-save"); });
        var cancel = all.find(function (item) { return item.hasAttribute("data-dirty-reset"); });
        var fields = all.filter(function (item) { return item.name && item.tagName !== "BUTTON" && item.type !== "hidden"; });

        function saved(field) {
            return field.hasAttribute("data-saved") ? field.getAttribute("data-saved") : field.defaultValue;
        }
        function value(field, text) {
            return field.pattern ? text.trim().toUpperCase() : text.trim();  // color codes: capital letters do not matter
        }
        function update() {
            var changed = fields.some(function (field) { return value(field, field.value) !== value(field, saved(field)); });
            if (save) save.disabled = !changed && !form.hasAttribute("data-dirty-now");
            if (cancel) cancel.hidden = !changed;
        }

        form.addEventListener("input", update);
        form.addEventListener("change", update);
        if (cancel) {
            cancel.addEventListener("click", function () {
                fields.forEach(function (field) {
                    field.value = saved(field);
                    field.dispatchEvent(new Event("input", { bubbles: true }));
                    if (field.tagName === "SELECT") field.dispatchEvent(new Event("menu-sync"));
                });
            });
        }
        window.addEventListener("pageshow", update);
        update();
    });
})();
