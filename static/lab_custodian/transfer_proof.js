/* The proof of a transfer (_transfer_proof.html): files dropped or chosen are added to those already chosen, listed, and checked before they are sent.
   On the report of a transfer, Save shows only when there is something to save. The server checks the files again. */
(function () {
    "use strict";
    var box = document.querySelector("[data-proof]");
    if (!box || typeof DataTransfer !== "function") return;
    var input = box.querySelector("input[type=file]"), zone = box.querySelector(".dropzone"), list = box.querySelector("[data-proof-list]");
    var error = box.querySelector("[data-proof-error]"), save = input.form.querySelector("[data-proof-save]");
    var most = +input.getAttribute("data-most"), mb = +input.getAttribute("data-max-mb"), chosen = [];

    function kind(file) { return file.name.indexOf(".") < 0 ? "" : file.name.split(".").pop().toLowerCase(); }
    function size(bytes) { return bytes < 1048576 ? Math.max(1, Math.round(bytes / 1024)) + " KB" : (bytes / 1048576).toFixed(1) + " MB"; }
    function same(a) { return function (b) { return a.name === b.name && a.size === b.size && a.lastModified === b.lastModified; }; }
    function wrong(file) {
        if (["pdf", "jpg", "jpeg", "png"].indexOf(kind(file)) < 0) return "\u201c" + file.name + "\u201d is not a PDF, JPG or PNG file.";
        if (!file.size) return "\u201c" + file.name + "\u201d is empty.";
        return file.size > mb * 1048576 ? "\u201c" + file.name + "\u201d is larger than " + mb + " MB." : "";
    }
    function show(message) {
        var data = new DataTransfer();
        chosen.forEach(function (file) { data.items.add(file); });
        input.files = data.files;
        error.textContent = message || "";
        error.hidden = !message;
        list.hidden = !chosen.length;
        if (save) save.hidden = !chosen.length;
        list.replaceChildren.apply(list, chosen.map(function (file) {
            var row = document.createElement("li");
            row.innerHTML = '<span class="fv-badge" aria-hidden="true"></span><span class="file-info"><span class="file-name"></span><span class="file-size"></span></span><button type="button" class="file-remove" title="Remove">&times;</button>';
            row.firstChild.textContent = kind(file).toUpperCase();
            row.firstChild.setAttribute("data-kind", kind(file) === "pdf" ? "pdf" : "image");
            row.querySelector(".file-name").textContent = file.name;
            row.querySelector(".file-size").textContent = size(file.size);
            row.lastChild.setAttribute("aria-label", "Remove " + file.name);
            row.lastChild.addEventListener("click", function () { chosen.splice(chosen.indexOf(file), 1); show(); input.focus(); });
            return row;
        }));
    }
    function add(files) {
        var message = "";
        Array.prototype.forEach.call(files, function (file) {
            var problem = wrong(file);
            if (!problem && chosen.some(same(file))) return;
            if (!problem && chosen.length >= most) problem = "Attach up to " + most + (most === 1 ? " file" : " files") + " only.";
            if (problem) { message = message || problem; } else { chosen.push(file); }
        });
        show(message);
    }
    input.addEventListener("change", function () { add(Array.prototype.slice.call(input.files)); });
    ["dragenter", "dragover", "dragleave", "drop"].forEach(function (type) {
        zone.addEventListener(type, function (event) {
            event.preventDefault();
            zone.classList.toggle("is-over", type === "dragenter" || type === "dragover");
            if (type === "drop") add(event.dataTransfer.files);
        });
    });
    show();
})();
