/* Registration details: opens the appointment certificate in an in-page viewer.
   The file is requested only the first time the viewer opens. Escape, the close button or a click on the
   dimmed background closes it, and focus returns to the certificate entry. */
(function () {
    "use strict";

    var viewer = document.getElementById("cert-viewer");
    var opener = document.querySelector("[data-cert-open]");
    if (!viewer || !opener || typeof viewer.showModal !== "function") return;

    var frame = viewer.querySelector("[data-src]");

    function open() {
        if (frame && !frame.getAttribute("src")) frame.setAttribute("src", frame.getAttribute("data-src"));
        viewer.showModal();
        viewer.focus(); // no focus ring on a button the user did not choose; Tab reaches every control
        document.documentElement.classList.add("cert-viewer-open");
    }

    function close() {
        viewer.close();
    }

    opener.addEventListener("click", open);

    viewer.querySelectorAll("[data-cert-close]").forEach(function (button) {
        button.addEventListener("click", close);
    });

    // A click on the backdrop lands on the dialog element itself, outside its content box.
    viewer.addEventListener("click", function (event) {
        if (event.target !== viewer) return;
        var box = viewer.getBoundingClientRect();
        var inside = event.clientX >= box.left && event.clientX <= box.right &&
                     event.clientY >= box.top && event.clientY <= box.bottom;
        if (!inside) close();
    });

    viewer.addEventListener("close", function () {
        document.documentElement.classList.remove("cert-viewer-open");
        opener.focus();
    });

    // Links such as /registrations/5#certificate open the viewer straight away.
    if (window.location.hash === "#certificate-preview") open();
})();
