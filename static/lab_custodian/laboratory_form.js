/* Add and Edit Laboratory (templates/lab_custodian/laboratory_form.html): the stations file, chosen or dropped on its side
   of the panel. The chosen file is read at once (records.count_lab_stations reads it and keeps
   nothing): it is listed in the Stations File row (name, size, its number of stations, × to remove it) with its
   rows under it, and the button becomes Confirm Import: the laboratory is saved with its stations at once. On Edit
   the laboratory's own records are shown under the field until a file is chosen. */
(function () {
    "use strict";
    var input = document.querySelector("[data-lab-file]");
    if (!input) return;
    var zone = document.querySelector("[data-lab-zone]");
    var list = document.querySelector("[data-lab-file-list]");
    var error = document.querySelector("[data-lab-file-error]");
    var submit = document.querySelector("[data-lab-submit]");
    var preview = document.querySelector("[data-lab-preview]");
    var head = document.querySelector("[data-lab-preview-head]");
    var body = document.querySelector("[data-lab-preview-body]");
    var more = document.querySelector("[data-lab-preview-more]");
    var current = document.querySelector("[data-lab-current]");
    var imported = document.querySelector("[data-lab-imported]");  // the file last imported (Edit), with Replace or Choose File
    var replace = document.querySelector("[data-lab-replace]");
    var count = document.querySelector("[data-lab-count]");  // Add: the number of stations of the chosen file
    replace.addEventListener("click", function () { input.click(); });
    var maxBytes = (parseInt(input.getAttribute("data-max-mb"), 10) || 10) * 1024 * 1024;
    var label = submit.textContent;
    var asked = 0, stations = "";

    function ext(file) { return (file.name.split(".").pop() || "").toLowerCase(); }
    function size(bytes) {
        return bytes < 1024 * 1024 ? Math.max(1, Math.round(bytes / 1024)) + " KB" : (bytes / 1024 / 1024).toFixed(1) + " MB";
    }
    function say(text) {
        error.textContent = text || "";
        error.hidden = !text;
    }
    function problem(file) {
        if (["xlsx", "csv"].indexOf(ext(file)) < 0) return "“" + file.name + "” is not an Excel (.xlsx) or CSV file.";
        if (!file.size) return "“" + file.name + "” is empty.";
        if (file.size > maxBytes) return "“" + file.name + "” is larger than " + input.getAttribute("data-max-mb") + " MB.";
        return "";
    }

    /* The chosen file in the Stations File row. */
    function show() {
        var file = input.files && input.files[0];
        list.innerHTML = "";
        list.hidden = !file;
        imported.hidden = !!file;
        if (count) count.textContent = file && /^\d/.test(stations) ? parseInt(stations, 10) : "—";
        submit.textContent = file ? "Confirm Import" : label;
        if (current) current.hidden = !!file;
        submit.setAttribute("data-loading-text", file ? "Importing..." : "Saving...");
        if (!file) return;
        var li = document.createElement("li");
        li.innerHTML = '<span class="file-badge"></span><span class="file-info"><span class="file-name"></span>' +
            '<span class="file-size"></span></span><button type="button" class="file-remove" title="Remove">&times;</button>';
        li.querySelector(".file-badge").textContent = ext(file).toUpperCase().slice(0, 4);
        li.querySelector(".file-name").textContent = file.name;
        li.querySelector(".file-size").textContent = size(file.size) + (stations ? " · " + stations : "");
        var remove = li.querySelector(".file-remove");
        remove.setAttribute("aria-label", "Remove " + file.name);
        remove.addEventListener("click", function () { input.value = ""; chosen(); replace.focus(); });
        list.appendChild(li);
    }

    /* The file's own columns and rows, as read on the server (text only: nothing in it runs). */
    function display(result) {
        head.innerHTML = "";
        body.innerHTML = "";
        preview.hidden = !result;
        if (!result) return;
        result.headers.forEach(function (text) {
            var th = document.createElement("th");
            th.textContent = text;
            head.appendChild(th);
        });
        result.rows.forEach(function (cells) {
            var tr = document.createElement("tr");
            cells.forEach(function (text, index) {
                var td = document.createElement("td");
                td.textContent = text;
                td.setAttribute("data-label", result.headers[index] || "");
                tr.appendChild(td);
            });
            body.appendChild(tr);
        });
        var rest = result.total - result.rows.length;
        more.hidden = rest <= 0;
        more.textContent = rest > 0 ? "and " + rest.toLocaleString() + " more rows" : "";
    }

    function counted(file) {
        var ticket = ++asked;
        stations = "";
        display(null);
        if (!file) return;
        stations = "counting stations…";
        var body = new FormData();
        body.append("file", file);
        var token = document.querySelector('input[name="csrf_token"]');
        if (token) body.append("csrf_token", token.value);
        fetch(input.getAttribute("data-count-url"), {
            method: "POST", body: body, credentials: "same-origin",
            headers: {"X-CSRFToken": token ? token.value : "", "Accept": "application/json"}
        }).then(function (response) {
            return response.json().catch(function () { return {error: "The file could not be read."}; });
        }).then(function (result) {
            if (ticket !== asked) return;  // another file was chosen meanwhile
            if (result.error) { stations = ""; say(result.error); }
            else {
                stations = result.stations + " station" + (result.stations === 1 ? "" : "s");
                display(result);
            }
            show();
        }).catch(function () {
            if (ticket !== asked) return;
            stations = "";
            show();
        });
    }

    function chosen() {
        var file = input.files && input.files[0];
        say("");
        if (file) {
            var wrong = problem(file);
            if (wrong) { input.value = ""; file = null; say(wrong); }
        }
        counted(file);
        show();
    }

    input.addEventListener("change", chosen);
    ["dragenter", "dragover", "dragleave", "drop"].forEach(function (type) {
        zone.addEventListener(type, function (event) {
            event.preventDefault();
            zone.classList.toggle("is-over", type === "dragenter" || type === "dragover");
            if (type !== "drop") return;
            var files = event.dataTransfer && event.dataTransfer.files;
            if (!files || !files.length) return;
            if (files.length > 1) { say("Import one file at a time."); return; }
            if (typeof DataTransfer !== "function") return;
            var transfer = new DataTransfer();
            transfer.items.add(files[0]);
            input.files = transfer.files;
            chosen();
        });
    });
    window.addEventListener("pageshow", chosen);
})();
