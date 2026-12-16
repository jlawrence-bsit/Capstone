/* Event Details: Edit swaps the overview for the configuration form in the same place. */
(function () {
    "use strict";
    var button = document.getElementById("edit-event-btn");
    var overview = document.getElementById("overview");
    var panel = document.getElementById("configuration");
    if (!button || !overview || !panel) return;

    button.addEventListener("click", function () {
        overview.hidden = true;
        panel.hidden = false;
        var actions = document.querySelector("[data-view-actions]");  // Edit and Submit belong to the overview
        if (actions) actions.hidden = true;
        var title = panel.querySelector('input[name="event_title"]');
        if (title) title.focus();
    });
})();
