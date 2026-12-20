/* General settings: the browser tab shows the name while it is typed. Use Default Name empties the field. */
(function () {
    "use strict";

    var field = document.getElementById("system_name");
    var view = document.querySelector("[data-name-view]");
    var reset = document.querySelector("[data-name-default]");
    if (!field || !view || !reset) return;

    function show() {
        view.textContent = field.value.trim() || field.placeholder;
        reset.hidden = !field.value.trim();
    }

    field.addEventListener("input", show);
    reset.addEventListener("click", function () {
        field.value = "";
        field.dispatchEvent(new Event("input", { bubbles: true }));
        field.focus();
    });
})();
