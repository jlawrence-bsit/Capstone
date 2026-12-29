/* Proposal page: the tables of a document that was not read yet are asked for once the page is open, because reading takes
   a few seconds (longer for a scan). A password-protected PDF shows Unlock, which asks for its password with the
   system's dialog (js/pdf_password.js), again when it is incorrect. The password is only sent to read the file. */
(function () {
  "use strict";
  var place = document.querySelector("[data-budget-url]");
  if (!place) { return; }

  function load(password) {
    var options = { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } };
    if (password) {
      options.method = "POST";
      options.body = new FormData();
      options.body.append("csrf_token", place.getAttribute("data-csrf"));
      options.body.append("password", password);
      place.innerHTML = '<p class="budget-loading">Reading the tables of the document\u2026</p>';
    }
    place.setAttribute("aria-busy", "true");
    return fetch(place.getAttribute("data-budget-url"), options)
      .then(function (response) {
        if (response.status === 429) { throw new Error("Too many tries. Wait a while, then refresh the page."); }
        if (!response.ok || response.redirected) { throw new Error(); }
        return response.text();
      })
      .then(function (html) {
        place.innerHTML = html;
        var locked = place.querySelector("[data-budget-unlock][data-wrong]");
        if (locked) { unlock(locked); }
      })
      .catch(function (error) {
        place.innerHTML = '<p class="empty-line"></p>';
        place.firstChild.textContent = error.message.indexOf("Too many") === 0 ? error.message
          : "The tables could not be loaded. Refresh the page to try again.";
      })
      .then(function () { place.removeAttribute("aria-busy"); });
  }

  function unlock(button) {
    window.askPdfPassword(button.getAttribute("data-file"), button.hasAttribute("data-wrong")).then(function (password) {
      if (password) { load(password); } else { button.removeAttribute("data-wrong"); }
    });
  }

  place.addEventListener("click", function (event) {
    var button = event.target.closest("[data-budget-unlock]");
    if (button) { unlock(button); }
  });
  load();
})();
