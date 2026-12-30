/* Appearance & Branding: colors and images are shown in the page and in the preview before they are saved. */
(function () {
    "use strict";

    var HEX = /^#[0-9A-Fa-f]{6}$/;
    var TYPES = ["image/jpeg", "image/png", "image/webp"];
    var MAX_SIZE = 5 * 1024 * 1024;

    function notify(message) {
        if (typeof window.showToast === "function") window.showToast("error", message);
    }

    // ---------------------------------------------------------------- sign-in page preview
    var holder = document.querySelector("[data-login-frame]");
    var frame = holder.querySelector("iframe");
    var chosenImages = {};

    function fit() { holder.style.setProperty("--pv-scale", holder.clientWidth / 1366); }
    function updateLogin() {
        var page = frame.contentDocument;
        var hero = page && page.querySelector(".auth-hero");
        if (!hero) return;
        ["--theme-primary", "--theme-accent"].forEach(function (variable) {
            page.documentElement.style.setProperty(variable, document.documentElement.style.getPropertyValue(variable));
        });
        if (chosenImages.logo) page.querySelectorAll(".brand img, .auth-hero-logo").forEach(function (image) { image.src = chosenImages.logo; });
        if (chosenImages.background) hero.style.setProperty("--auth-hero-image", 'url("' + chosenImages.background + '")');
    }
    frame.addEventListener("load", updateLogin);
    window.addEventListener("resize", fit);
    fit();

    // ---------------------------------------------------------------- colors
    var presets = document.querySelectorAll("[data-theme-preset]");
    var colors = [["primary_color", "--theme-primary"], ["secondary_color", "--theme-accent"]].map(function (pair) {
        return { text: document.getElementById(pair[0]), picker: document.getElementById(pair[0] + "_picker"), variable: pair[1] };
    });

    function show() {
        colors.forEach(function (color) {
            var valid = HEX.test(color.text.value);
            color.text.setAttribute("aria-invalid", valid ? "false" : "true");
            if (!valid) return;
            color.picker.value = color.text.value.toLowerCase();
            document.documentElement.style.setProperty(color.variable, color.text.value);
        });
        presets.forEach(function (preset) {
            var same = preset.dataset.primary.toUpperCase() === colors[0].text.value.toUpperCase()
                && preset.dataset.accent.toUpperCase() === colors[1].text.value.toUpperCase();
            preset.setAttribute("aria-pressed", same ? "true" : "false");
        });
        updateLogin();
    }
    function set(color, value) {
        color.text.value = value.toUpperCase();
        color.text.dispatchEvent(new Event("input", { bubbles: true }));
    }

    colors.forEach(function (color) {
        color.text.addEventListener("input", show);
        color.picker.addEventListener("input", function () { set(color, color.picker.value); });
    });
    presets.forEach(function (preset) {
        preset.addEventListener("click", function () {
            set(colors[0], preset.dataset.primary);
            set(colors[1], preset.dataset.accent);
        });
    });
    show();

    // ---------------------------------------------------------------- logo and login background
    document.querySelectorAll("[data-image-panel]").forEach(function (panel) {
        var input = panel.querySelector("[data-image-input]");
        var now = panel.querySelector("[data-image-now]");
        var name = panel.querySelector("[data-image-name]");
        var save = panel.querySelector("[data-image-save]");
        var cancel = panel.querySelector("[data-image-cancel]");
        var reset = panel.querySelector("[data-image-reset]");
        var previews = document.querySelectorAll('[data-preview="' + panel.dataset.imagePanel + '"]');
        var temporary = null;

        function display(source, label, chosen) {
            now.src = source;
            previews.forEach(function (image) { image.src = source; });
            chosenImages[panel.dataset.imagePanel] = now.src;
            updateLogin();
            name.textContent = label;
            save.hidden = cancel.hidden = !chosen;
            if (reset) reset.hidden = chosen;
        }
        function forget() {
            if (temporary) URL.revokeObjectURL(temporary);
            temporary = null;
        }
        function clear() {
            input.value = "";
            forget();
            display(now.dataset.savedSrc, name.dataset.savedName, false);
        }

        input.addEventListener("change", function () {
            var file = input.files && input.files[0];
            if (!file) { clear(); return; }
            if (TYPES.indexOf(file.type) === -1) { notify("Choose a JPG, PNG or WebP image."); clear(); return; }
            if (file.size > MAX_SIZE) { notify("The image must not exceed 5 MB."); clear(); return; }
            forget();
            temporary = URL.createObjectURL(file);
            display(temporary, file.name, true);
        });
        cancel.addEventListener("click", clear);
    });
})();
