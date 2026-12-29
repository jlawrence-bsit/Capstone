/* Proposal page: the tables of a document that was not read yet are asked for once the page is open, because reading takes
   a few seconds (longer for a scan). */
(function () {
  "use strict";
  var place = document.querySelector("[data-budget-url]");
  if (!place) { return; }
  fetch(place.getAttribute("data-budget-url"), { credentials: "same-origin", headers: { "X-Requested-With": "fetch" } })
    .then(function (response) {
      if (!response.ok || response.redirected) { throw new Error(); }
      return response.text();
    })
    .then(function (html) { place.innerHTML = html; })
    .catch(function () { place.innerHTML = '<p class="empty-line">The tables could not be loaded. Refresh the page to try again.</p>'; })
    .then(function () { place.removeAttribute("aria-busy"); });
})();
