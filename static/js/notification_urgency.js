/* Live urgency marks on notification panels (lists, the Super Administrator dashboard, details pages).
   The server decides the mark (services/shared/notification_urgency.py) from the record's current state; this
   script only asks again and redraws, so a mark appears, turns from orange to red, or goes away without a
   page refresh. It never changes the notification itself: read/unread and timestamps stay as they are.
   Read/unread is left alone here; urgency and whether the action is still open come from the server.

   Markup: a [data-urgency-scope data-urgency-url] element holding [data-notification-id] items, each with a
   [data-urgency-slot] where the tag goes (templates/shared/macros.html urgency_tag / urgency_class). */
(function () {
  "use strict";

  var POLL_MS = 60 * 1000;          // the action may be taken elsewhere (an event submitted, a registration approved)
  var MAX_WAIT_MS = 6 * 60 * 60 * 1000;

  var LABELS = { urgent: "needs action now", soon: "needs attention soon" };

  function tagHtml(mark) {
    var span = document.createElement("span");
    span.className = "urgency-tag urgency-" + mark.color;
    span.setAttribute("data-urgency-tag", "");
    var dot = document.createElement("span");
    dot.className = "urgency-dot";
    dot.setAttribute("aria-hidden", "true");
    var hidden = document.createElement("span");
    hidden.className = "visually-hidden";
    hidden.textContent = ", " + (LABELS[mark.level] || "");
    span.appendChild(dot);
    span.appendChild(document.createTextNode(mark.label));
    span.appendChild(hidden);
    return span;
  }

  // Urgency only: read/unread is never touched here, and a read notification keeps its mark.
  function apply(item, mark) {
    item.classList.remove("has-urgency", "has-urgency-red", "has-urgency-orange", "has-urgency-amber");
    item.querySelectorAll("[data-urgency-slot]").forEach(function (slot) {
      slot.textContent = "";
      if (mark) { slot.appendChild(tagHtml(mark)); }
    });
    item.querySelectorAll("[data-urgency-none]").forEach(function (el) { el.hidden = !!mark; });
    if (mark) { item.classList.add("has-urgency", "has-urgency-" + mark.color); }
  }

  // The chip of where the concern stands (templates/shared/macros.html action_tag).
  var ACTION_TAGS = { resolved: ["done", "Completed"], gone: ["gone", "No longer applicable"], open: ["open", "Action required"] };

  function applyActionTag(item, action, mark) {
    if (!action) { return; }
    item.querySelectorAll("[data-action-slot]").forEach(function (slot) {
      slot.textContent = "";
      var tag = ACTION_TAGS[action.state];
      if (!tag || (action.state === "open" && mark)) { return; }
      var span = document.createElement("span");
      span.className = "action-tag action-" + tag[0];
      span.textContent = tag[1];
      slot.appendChild(span);
    });
  }

  // Whether the action is still open: the details page shows its Action line only then.
  function applyAction(item, action) {
    if (!action) { return; }
    // Where no urgency mark shows: "Completed" once the concern is done, otherwise "Not urgent".
    item.querySelectorAll("[data-urgency-none]").forEach(function (el) {
      var done = action.state === "resolved";
      el.textContent = done ? "Completed" : "Not urgent";
      el.className = done ? "notif-completed" : "notif-muted";
    });
    item.querySelectorAll("[data-solve]").forEach(function (link) { link.hidden = action.state !== "open"; });
    item.querySelectorAll("[data-action-row]").forEach(function (row) {
      row.hidden = action.state !== "open";
      var note = row.querySelector("[data-action-note]");
      if (note && action.state === "open") { note.textContent = action.note || "Action required"; }
    });
  }

  function setUp(scope) {
    var url = scope.getAttribute("data-urgency-url");
    if (!url) { return; }
    var timer = null;

    function items() {
      var list = [];
      if (scope.hasAttribute("data-notification-id")) { list.push(scope); }
      scope.querySelectorAll("[data-notification-id]").forEach(function (el) { list.push(el); });
      return list;
    }

    function schedule(ms) {
      clearTimeout(timer);
      timer = setTimeout(refresh, Math.max(1000, Math.min(ms, MAX_WAIT_MS)));
    }

    function refresh() {
      if (!scope.isConnected) { return; }
      if (document.hidden) { schedule(POLL_MS); return; }   // caught up on visibilitychange
      var list = items();
      if (!list.length) { return; }
      var ids = list.map(function (el) { return el.getAttribute("data-notification-id"); }).join(",");
      fetch(url + (url.indexOf("?") < 0 ? "?" : "&") + "ids=" + encodeURIComponent(ids), {
        credentials: "same-origin",
        headers: { "Accept": "application/json", "X-Requested-With": "fetch" }
      })
        .then(function (r) { return r.ok ? r.json() : Promise.reject(r.status); })
        .then(function (data) {
          var next = POLL_MS, now = Date.now();
          list.forEach(function (el) {
            var id = el.getAttribute("data-notification-id");
            if (!(id in (data.items || {}))) { return; }   // not returned: leave it as the server drew it
            var mark = data.items[id];
            apply(el, mark);
            applyAction(el, (data.actions || {})[id]);
            applyActionTag(el, (data.actions || {})[id], mark);
            // Ask again the moment a mark is due to change on time alone (e.g. midnight, end of the hour).
            if (mark && mark.until) { next = Math.min(next, new Date(mark.until).getTime() - now + 1500); }
          });
          schedule(next);
        })
        .catch(function () { schedule(POLL_MS * 2); });
    }

    document.addEventListener("visibilitychange", function () { if (!document.hidden) { refresh(); } });
    schedule(POLL_MS);
  }

  // On load, and for a page swapped in by the sidebar (app.js): each panel is set up once.
  window.initUrgencyScopes = function (root) {
    (root || document).querySelectorAll("[data-urgency-scope]:not([data-urgency-ready])").forEach(function (scope) {
      scope.setAttribute("data-urgency-ready", "");
      setUp(scope);
    });
  };
  window.initUrgencyScopes(document);
})();
