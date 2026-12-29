/* The one file viewer of the system (templates/shared/_file_viewer.html).
   Any link with data-file-view opens it: the link's href is the file, data-file-name its name, data-file-size and
   data-file-meta extra details, data-file-download its download link. PDF and images are shown in the viewer, with
   zoom; a link with data-file-preview (a read-only HTML page of a Word, Excel or CSV file) shows that page; other
   types show their details and Download. Ctrl/Cmd-click or a middle click still opens a new tab.
   Only the Close button closes it (pop-ups are answered with their buttons); focus returns to the link. */
(function () {
    "use strict";

    var viewer = document.getElementById("file-viewer");
    if (!viewer || typeof viewer.showModal !== "function") return;

    var body = viewer.querySelector("[data-fv-body]");
    var nameEl = viewer.querySelector("[data-fv-name]");
    var metaEl = viewer.querySelector("[data-fv-meta]");
    var badge = viewer.querySelector("[data-fv-badge]");
    var zoomBar = viewer.querySelector("[data-fv-zoom]");
    var level = viewer.querySelector("[data-fv-fit]");
    var note = viewer.querySelector("[data-fv-note]");

    var IMAGES = ["png", "jpg", "jpeg", "gif", "webp"];
    var KINDS = {
        pdf: ["PDF document", "pdf"],
        doc: ["Word document", "word"], docx: ["Word document", "word"],
        xls: ["Excel workbook", "excel"], xlsx: ["Excel workbook", "excel"], csv: ["CSV file", "excel"],
        ppt: ["PowerPoint presentation", "slides"], pptx: ["PowerPoint presentation", "slides"]
    };
    var STEPS = [25, 50, 75, 100, 125, 150, 200, 300, 400];

    var opener = null;
    var current = null;   // {url, kind}
    var zoom = null;      // null: fit to the window; otherwise a percentage

    function extensionOf(name) {
        var match = /\.([a-z0-9]+)$/i.exec(name || "");
        return match ? match[1].toLowerCase() : "";
    }

    function kindOf(ext) {
        if (IMAGES.indexOf(ext) !== -1) return ["Image", "image"];
        return KINDS[ext] || [(ext ? ext.toUpperCase() + " file" : "File"), "file"];
    }

    function setLinks(selector, url, downloadName) {
        viewer.querySelectorAll(selector).forEach(function (a) {
            a.setAttribute("href", url);
            // A file in the browser (not saved yet) has no name in its link: data-file-download-name gives it one.
            if (downloadName) { a.setAttribute("download", downloadName); } else { a.removeAttribute("download"); }
        });
    }

    function el(tag, className, text) {
        var node = document.createElement(tag);
        if (className) node.className = className;
        if (text) node.textContent = text;
        return node;
    }

    // ------------------------------------------------------------ zoom
    function showLevel() {
        level.textContent = zoom === null ? "Fit" : zoom + "%";
        level.setAttribute("aria-pressed", zoom === null ? "true" : "false");
    }

    function fitScale(img) {
        var w = img.naturalWidth || 1, h = img.naturalHeight || 1;
        return Math.min((body.clientWidth - 32) / w, (body.clientHeight - 32) / h, 1);
    }

    function applyZoom() {
        showLevel();
        if (!current) return;
        if (current.kind === "image") {
            var img = body.querySelector("img");
            if (!img || !img.naturalWidth) return;
            var scale = zoom === null ? fitScale(img) : zoom / 100;
            img.style.width = Math.round(img.naturalWidth * scale) + "px";
            img.style.height = Math.round(img.naturalHeight * scale) + "px";
            body.classList.toggle("is-zoomed", zoom !== null && scale > fitScale(img));
        } else if (current.kind === "pdf") {
            // The browser's PDF viewer reads the zoom from the link; a new frame applies it.
            var frame = el("iframe");
            frame.title = nameEl.textContent;
            frame.src = current.url + (zoom === null ? "#view=FitH" : "#zoom=" + zoom);
            body.replaceChildren(frame);
        }
    }

    function step(direction) {
        if (!current) return;
        var now = zoom;
        if (now === null) {
            if (current.kind === "image") {
                var img = body.querySelector("img");
                now = img && img.naturalWidth ? Math.round(fitScale(img) * 100) : 100;
            } else {
                now = 100;
            }
        }
        var next = null;
        if (direction > 0) {
            next = STEPS.filter(function (s) { return s > now; })[0];
            if (next === undefined) next = STEPS[STEPS.length - 1];
        } else {
            var lower = STEPS.filter(function (s) { return s < now; });
            next = lower.length ? lower[lower.length - 1] : STEPS[0];
        }
        zoom = next;
        applyZoom();
    }

    // ------------------------------------------------------------ open and close
    function unavailable(title, text, ext) {
        var box = el("div", "fv-empty");
        var big = el("span", "fv-badge fv-badge-lg", (ext || "file").toUpperCase().slice(0, 4));
        big.setAttribute("data-kind", kindOf(ext)[1]);
        box.appendChild(big);
        box.appendChild(el("strong", "", title));
        box.appendChild(el("p", "", text));
        var download = el("a", "fv-btn fv-btn-primary");
        download.setAttribute("href", current ? current.download : "#");
        if (current && current.downloadName) download.setAttribute("download", current.downloadName);
        download.appendChild(document.createTextNode("Download"));
        box.appendChild(download);
        body.replaceChildren(box);
    }

    /* A frame cannot tell that its file is gone or damaged: ask the server, and say so instead of leaving it blank. */
    function check(url, ext) {
        if (/^(blob|data):/.test(url)) return;
        var shown = current;
        fetch(url, {method: "HEAD", credentials: "same-origin"}).then(function (response) {
            if (response.ok || current !== shown) return;
            zoomBar.hidden = true;
            note.hidden = true;
            viewer.querySelectorAll("[data-fv-open]").forEach(function (a) { a.hidden = true; });
            current.kind = null;
            unavailable("This file could not be shown.", response.status === 422
                ? "It could not be read for a preview. Download it to open it."
                : "It may have been moved or removed. Try downloading it instead.", ext);
        }).catch(function () { /* offline: the frame shows the browser's own message */ });
    }

    function open(link) {
        var url = link.getAttribute("href");
        var name = link.getAttribute("data-file-name") || "File";
        var ext = extensionOf(name) || extensionOf(url.split(/[?#]/)[0]);
        var kind = kindOf(ext);
        var download = link.getAttribute("data-file-download") || url;
        var page = link.getAttribute("data-file-preview");  // a read-only HTML preview of a Word or Excel file
        var preview = ext === "pdf" ? "pdf" : (IMAGES.indexOf(ext) !== -1 ? "image" : (page ? "page" : null));

        opener = link;
        var downloadName = link.getAttribute("data-file-download-name");
        current = {url: url, kind: preview, download: download, downloadName: downloadName};
        zoom = null;

        nameEl.textContent = name;
        nameEl.title = name;
        badge.textContent = (ext || "file").toUpperCase().slice(0, 4);
        badge.setAttribute("data-kind", kind[1]);
        metaEl.textContent = [kind[0], link.getAttribute("data-file-size"), link.getAttribute("data-file-meta")]
            .filter(Boolean).join(" \u00b7 ");
        setLinks("[data-fv-download]", download, downloadName);
        setLinks("[data-fv-open]", preview === "page" ? page : url);
        viewer.querySelectorAll("[data-fv-open]").forEach(function (a) { a.hidden = !preview; });
        zoomBar.hidden = !preview || preview === "page";
        note.hidden = preview !== "pdf";
        viewer.setAttribute("data-kind", preview || "other");
        body.classList.remove("is-zoomed");
        body.replaceChildren();

        if (preview === "image") {
            var img = el("img");
            img.alt = name;
            img.addEventListener("load", applyZoom);
            img.addEventListener("error", function () {
                zoomBar.hidden = true;
                unavailable("This file could not be shown.", "It may have been moved or removed. Try downloading it instead.", ext);
            });
            img.src = url;
            body.appendChild(img);
        } else if (preview === "pdf") {
            applyZoom();
            check(url, ext);
        } else if (preview === "page") {
            var frame = el("iframe");
            frame.title = name;
            frame.setAttribute("sandbox", "");  // the preview has no script; nothing in it may run
            frame.src = page;
            body.appendChild(frame);
            check(page, ext);
        } else {
            unavailable("No preview for this file type", kind[0] + " files cannot be shown in the browser. Download the file to open it.", ext);
        }
        showLevel();

        viewer.showModal();
        viewer.focus(); // no focus ring on a button the user did not choose; Tab reaches every control
        document.documentElement.classList.add("file-viewer-open");
    }

    function close() {
        if (viewer.open) viewer.close();
    }

    document.addEventListener("click", function (event) {
        var link = event.target.closest && event.target.closest("a[data-file-view]");
        if (!link || event.defaultPrevented) return;
        if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        event.preventDefault();
        open(link);
    });

    viewer.querySelector("[data-fv-close]").addEventListener("click", close);
    viewer.querySelector("[data-fv-zoom-in]").addEventListener("click", function () { step(1); });
    viewer.querySelector("[data-fv-zoom-out]").addEventListener("click", function () { step(-1); });
    level.addEventListener("click", function () { zoom = null; applyZoom(); });

    viewer.addEventListener("keydown", function (event) {
        if (!current || !current.kind || current.kind === "page" || event.ctrlKey || event.metaKey || event.altKey) return;
        if (event.target.closest && event.target.closest("input, textarea")) return;
        if (event.key === "+" || event.key === "=") { step(1); event.preventDefault(); }
        else if (event.key === "-") { step(-1); event.preventDefault(); }
        else if (event.key === "0") { zoom = null; applyZoom(); event.preventDefault(); }
    });

    viewer.addEventListener("close", function () {
        document.documentElement.classList.remove("file-viewer-open");
        body.replaceChildren(); // stop loading and free the file
        current = null;
        if (opener && document.contains(opener)) opener.focus();
        opener = null;
    });

    // A zoomed image can be dragged to move around it.
    var drag = null;
    body.addEventListener("pointerdown", function (event) {
        if (!body.classList.contains("is-zoomed") || event.button !== 0) return;
        drag = {x: event.clientX, y: event.clientY, left: body.scrollLeft, top: body.scrollTop};
        body.classList.add("is-dragging");
        body.setPointerCapture(event.pointerId);
        event.preventDefault();
    });
    body.addEventListener("pointermove", function (event) {
        if (!drag) return;
        body.scrollLeft = drag.left - (event.clientX - drag.x);
        body.scrollTop = drag.top - (event.clientY - drag.y);
    });
    function endDrag() { drag = null; body.classList.remove("is-dragging"); }
    body.addEventListener("pointerup", endDrag);
    body.addEventListener("pointercancel", endDrag);

    window.addEventListener("resize", function () {
        if (viewer.open && current && current.kind === "image" && zoom === null) applyZoom();
    });

    // A link such as /registrations/5#certificate-preview opens the file named by the hash straight away.
    if (window.location.hash.length > 1) {
        var linked = document.querySelector("a[data-file-view][data-file-hash='" + window.location.hash.slice(1).replace(/[^\w-]/g, "") + "']");
        if (linked) open(linked);
    }
})();
