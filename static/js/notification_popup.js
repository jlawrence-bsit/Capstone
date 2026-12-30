/* Pop-up notifications: the dialog of the event reminder (#notice-dialog), for every other new notification, one after
   another on any page.
   - After signing in: the unread ones, and proposals that still need a follow-up (read or not). From then on each new one as it arrives (checked every POLL_MS while the tab is
     in view). What was answered is remembered per sign-in, so other pages and tabs do not show it again.
   - Dismiss and View mark the notification read, as in the event reminder.
   - It never opens over another dialog or while someone is typing.
   - The unread numbers on the bell and in the menu follow without a reload, and so does the number of PCs and
     equipment near the end of their serviceable life beside Laboratory Management (Laboratory Custodian). */
(function () {
  "use strict";
  var dialog = document.getElementById("notice-dialog");
  if (!dialog || !window.fetch || typeof dialog.showModal !== "function") { return; }
  var POLL_MS = 30000, QUIET_MS = 4000, STORE = "ccsfp-notice";
  var signIn = dialog.getAttribute("data-key"), listUrl = dialog.getAttribute("data-list-url");
  function part(name) { return dialog.querySelector("[data-notice-" + name + "]"); }
  var queue = [], total = 0, newest = 0, unread = 0, typedAt = 0, fallback = null, timer = null, busy = false;

  /* The last notification answered in this sign-in, or null. */
  function last() {
    var saved = fallback;
    try { saved = JSON.parse(localStorage.getItem(STORE)) || saved; } catch (e) { /* storage is off */ }
    return saved && saved.key === signIn ? saved.last : null;
  }
  function remember(id) {
    fallback = { key: signIn, last: Math.max(id, last() || 0) };
    try { localStorage.setItem(STORE, JSON.stringify(fallback)); } catch (e) { /* storage is off */ }
  }

  function badge(link, name) {
    var mark = link.querySelector("." + name);
    if (!unread) { if (mark) { mark.remove(); } return; }
    if (!mark) {
      mark = document.createElement("span");
      mark.className = name;
      link.appendChild(mark);
    }
    mark.textContent = unread < 100 ? unread : "99+";
  }
  function badges(count) {
    unread = Math.max(0, count);
    var bell = document.querySelector("a.topbar-notification");
    if (bell) {
      badge(bell, "notification-count");
      bell.setAttribute("aria-label", "Notifications" + (unread ? ", " + unread + " unread" : ""));
    }
    document.querySelectorAll(".sidebar a.sidebar-link").forEach(function (link) {
      if (listUrl && link.getAttribute("href") === listUrl) { badge(link, "nav-badge"); }
    });
  }

  /* The same badge as macros.html serviceable_life_badge: {count, text}. */
  function serviceableLife(serviceable) {
    var link = serviceable && document.querySelector(".sidebar a[data-serviceable-life-link]");
    if (!link) { return; }
    var mark = link.querySelector(".nav-badge");
    if (!serviceable.count) { if (mark) { mark.remove(); } return; }
    if (!mark) {
      mark = document.createElement("span");
      mark.className = "nav-badge";
      link.appendChild(mark);
    }
    if (mark.title === serviceable.text) { return; }
    var number = document.createElement("span"), words = document.createElement("span");
    number.setAttribute("aria-hidden", "true");
    number.textContent = serviceable.count < 100 ? serviceable.count : "99+";
    words.className = "visually-hidden";
    words.textContent = ", " + serviceable.text;
    mark.title = serviceable.text;
    mark.replaceChildren(number, words);
  }

  // Due today and overdue are the red chip here too, as in the lists.
  var DUE = /^(today|due today|\d[\d,]* days? overdue)$/i;
  function asDue(words) {
    var dot = document.createElement("span");
    dot.className = "due-today-dot";
    dot.setAttribute("aria-hidden", "true");
    words.className = "due-today-tag";
    words.insertBefore(dot, words.firstChild);
  }

  function fill(item) {
    dialog.setAttribute("data-urgency", item.urgency);
    part("type").textContent = item.type;
    part("title").textContent = item.heading;
    part("body").textContent = item.body;
    part("open").textContent = item.view;
    part("open").href = item.url;
    part("count").textContent = (total - queue.length + 1) + " of " + total;
    part("count").hidden = total < 2;
    part("rows").textContent = "";
    item.rows.forEach(function (row) {
      var line = document.createElement("div"), name = document.createElement("dt"), value = document.createElement("dd");
      var words = document.createElement("span");
      line.className = "rpop-row";
      name.textContent = row[0];
      words.textContent = row[1];
      if (DUE.test(row[1])) asDue(words);
      value.appendChild(words);
      if (row[2]) {
        var status = document.createElement("span");
        status.className = "rpop-status";
        status.textContent = row[2];
        if (DUE.test(row[2])) asDue(status);
        value.appendChild(status);
      }
      line.appendChild(name);
      line.appendChild(value);
      part("rows").appendChild(line);
    });
    part("rows").hidden = !item.rows.length;
  }

  function showNext() {
    if (!queue.length) { return; }
    var reminders = window.eventRemindersLeft && window.eventRemindersLeft();
    if (reminders || document.querySelector("dialog[open]") || Date.now() - typedAt < QUIET_MS) {
      window.setTimeout(showNext, 200);
      return;
    }
    fill(queue[0]);
    dialog.showModal();
    dialog.focus();
  }

  /* Dismiss or View: the notification is read and does not come back in this sign-in. */
  function answered() {
    var item = queue.shift();
    if (!item) { return; }
    remember(queue.length ? item.id : Math.max(item.id, newest));
    if (!item.read) { badges(unread - 1); }
    fetch(dialog.getAttribute("data-seen-url").replace("/0/", "/" + item.id + "/"), {
      method: "POST", credentials: "same-origin", keepalive: true,
      headers: { "X-CSRFToken": dialog.getAttribute("data-csrf"), Accept: "application/json" }
    }).catch(function () { /* it stays unread in the list */ });
  }
  part("dismiss").addEventListener("click", function () {
    dialog.close();
    answered();
    window.setTimeout(showNext, 250);
  });
  // As in the event reminder, Escape does not answer it.
  dialog.addEventListener("cancel", function (event) { event.preventDefault(); });

  part("open").addEventListener("click", function (event) {
    if (event.ctrlKey || event.metaKey || event.shiftKey) { return; }
    dialog.close();
    answered();
    queue = [];  // the others follow on the page that opens
  });

  function check() {
    window.clearTimeout(timer);
    timer = window.setTimeout(check, POLL_MS);
    if (document.hidden || busy) { return; }
    var after = last();
    busy = true;
    fetch(dialog.getAttribute("data-url") + (after === null ? "" : "?after=" + after), {
      credentials: "same-origin", cache: "no-store", headers: { Accept: "application/json" }
    })
      .then(function (response) {
        var type = response.headers.get("Content-Type") || "";
        return response.ok && type.indexOf("json") !== -1 ? response.json() : null;  // null: signed out
      })
      .then(function (data) {
        // The event reminders of this sign-in come first (procurement_officer/reminder_popup.js).
        return Promise.resolve(window.eventRemindersReady).then(function () { return data; });
      })
      .then(function (data) {
        if (!data) { window.clearTimeout(timer); return; }
        badges(data.unread);
        serviceableLife(data.serviceable_life);
        if (queue.length || last() !== after) { return; }  // still being answered, here or in another tab
        var popped = window.eventRemindersShown || [];
        queue = data.items.filter(function (item) { return popped.indexOf(item.id) === -1; });
        total = queue.length;
        newest = data.last;
        if (queue.length) { showNext(); } else { remember(newest); }
      })
      .catch(function () { /* offline: tried again at the next check */ })
      .then(function () { busy = false; });
  }

  document.addEventListener("input", function () { typedAt = Date.now(); }, true);
  document.addEventListener("visibilitychange", function () { if (!document.hidden) { check(); } });
  check();  // at once: right after signing in, the pop-ups open as soon as the server answers
})();
