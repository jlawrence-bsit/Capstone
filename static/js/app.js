(function () {
    "use strict";

    /* Same notification as the server-rendered flashes, for messages raised in the browser. */
    window.showToast = function (type, message) {
        var kind = type === "success" ? "success" : (type === "warning" ? "warning" : (type === "info" ? "info" : "error"));
        var titles = { success: "Success!", error: "Something went wrong", warning: "Attention required", info: "Information" };
        var glyphs = { success: "\u2713", error: "!", warning: "!", info: "i" };
        var container = document.getElementById("flashNotifications");

        if (!container) {
            container = document.createElement("div");
            container.className = "flashes";
            container.id = "flashNotifications";
            container.setAttribute("role", "region");
            container.setAttribute("aria-label", "Notifications");
            container.setAttribute("aria-live", "polite");
            document.body.appendChild(container);
        }

        var toast = document.createElement("div");
        toast.className = "flash flash-" + kind;
        toast.setAttribute("role", kind === "error" ? "alert" : "status");
        toast.setAttribute("aria-atomic", "true");
        toast.innerHTML = '<span class="flash-icon" aria-hidden="true"></span>' +
            '<div class="flash-content"><strong class="flash-title"></strong><span class="flash-message"></span></div>' +
            '<button type="button" class="flash-close" aria-label="Dismiss notification" title="Dismiss notification"><span aria-hidden="true">&times;</span></button>';
        toast.querySelector(".flash-icon").textContent = glyphs[kind];
        toast.querySelector(".flash-title").textContent = titles[kind];
        toast.querySelector(".flash-message").textContent = message;
        container.appendChild(toast);

        function remove() {
            toast.classList.add("is-hiding");
            window.setTimeout(function () {
                toast.remove();
                if (!container.querySelector(".flash")) container.remove();
            }, 320);
        }

        toast.querySelector(".flash-close").addEventListener("click", remove);
        window.setTimeout(remove, kind === "error" ? 8000 : 6000);
    };

    /* =====================================================
       FLASH NOTIFICATIONS
       ===================================================== */

    document.querySelectorAll("[data-toast]").forEach(function (notification) {
        var closeButton = notification.querySelector(".flash-close");
        var duration = notification.classList.contains("flash-error") ? 8000 : 6000;

        var remaining = duration;
        var timer = null;
        var startedAt = 0;
        var isClosing = false;

        var pauseReasons = {
            hover: false,
            focus: false
        };

        function isPaused() {
            return pauseReasons.hover || pauseReasons.focus;
        }

        function removeNotification() {
            if (isClosing) return;

            isClosing = true;
            clearTimeout(timer);

            notification.classList.add("is-hiding");

            function finishRemoval() {
                notification.remove();

                var container = notification.closest(".flashes");

                if (container && !container.querySelector("[data-toast]")) {
                    container.remove();
                }
            }

            notification.addEventListener("animationend", finishRemoval, {
                once: true
            });

            setTimeout(function () {
                if (notification.isConnected) {
                    finishRemoval();
                }
            }, 350);
        }

        function startTimer() {
            if (isClosing || isPaused() || timer) return;

            startedAt = Date.now();
            timer = setTimeout(removeNotification, Math.max(0, remaining));
        }

        function pauseTimer() {
            if (!timer) return;

            clearTimeout(timer);
            remaining -= Date.now() - startedAt;
            timer = null;
        }

        function updateTimer() {
            if (isPaused()) {
                pauseTimer();
            } else {
                startTimer();
            }
        }

        if (closeButton) {
            closeButton.addEventListener("click", removeNotification);
        }

        notification.addEventListener("mouseenter", function () {
            pauseReasons.hover = true;
            updateTimer();
        });

        notification.addEventListener("mouseleave", function () {
            pauseReasons.hover = false;
            updateTimer();
        });

        notification.addEventListener("focusin", function () {
            pauseReasons.focus = true;
            updateTimer();
        });

        notification.addEventListener("focusout", function () {
            pauseReasons.focus = false;
            updateTimer();
        });

        updateTimer();
    });

    /* =====================================================
       APPROVE / REJECT DIALOGS
       ===================================================== */

    document.querySelectorAll("[data-open]").forEach(function (button) {
        button.addEventListener("click", function () {
            var dialog = document.getElementById(button.dataset.open);

            if (!dialog) return;

            var form = dialog.querySelector("form");
            var nameElement = dialog.querySelector(".js-name");

            if (form && button.dataset.action) {
                form.action = button.dataset.action;
            }

            if (nameElement) {
                nameElement.textContent = button.dataset.name || "";
            }

            if (typeof dialog.showModal === "function") {
                dialog.showModal();
            }
        });
    });

    /* =====================================================
       CLOSE DIALOGS
       ===================================================== */

    document.querySelectorAll("dialog").forEach(function (dialog) {
        dialog.querySelectorAll("[data-close]").forEach(function (button) {
            button.addEventListener("click", function () {
                dialog.close();
            });
        });

        dialog.addEventListener("click", function (event) {
            if (event.target === dialog) {
                dialog.close();
            }
        });
    });

    /* =====================================================
       MOBILE SIDEBAR
       ===================================================== */

    var menuButton = document.getElementById("menu-btn");
    var sidebar = document.getElementById("sidebar");

    if (!menuButton || !sidebar) return;

    function openSidebar() {
        sidebar.classList.add("open");
        menuButton.setAttribute("aria-expanded", "true");
        document.body.classList.add("sidebar-open");
    }

    function closeSidebar() {
        sidebar.classList.remove("open");
        menuButton.setAttribute("aria-expanded", "false");
        document.body.classList.remove("sidebar-open");
    }

    function toggleSidebar() {
        if (sidebar.classList.contains("open")) {
            closeSidebar();
        } else {
            openSidebar();
        }
    }

    menuButton.addEventListener("click", toggleSidebar);

    sidebar.querySelectorAll("a").forEach(function (link) {
        link.addEventListener("click", function () {
            if (window.innerWidth <= 800) {
                closeSidebar();
            }
        });
    });

    document.addEventListener("click", function (event) {
        if (window.innerWidth > 800) return;
        if (!sidebar.classList.contains("open")) return;

        if (
            !sidebar.contains(event.target) &&
            !menuButton.contains(event.target)
        ) {
            closeSidebar();
        }
    });

    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && sidebar.classList.contains("open")) {
            closeSidebar();
            menuButton.focus();
        }
    });

    window.addEventListener("resize", function () {
        if (window.innerWidth > 800) {
            closeSidebar();
        }
    });

    closeSidebar();

})();

(function () {
    "use strict";

    /* =====================================================
       LOGOUT CONFIRMATION DIALOG
       ===================================================== */

    var dialog = document.getElementById("logout-dialog");
    var openButton = document.getElementById("open-logout-dialog");
    var cancelButton = document.getElementById("cancel-logout");

    if (!dialog || !openButton || !cancelButton) return;

    openButton.addEventListener("click", function () {
        if (typeof dialog.showModal === "function") {
            dialog.showModal();
            cancelButton.focus();
        }
    });

    cancelButton.addEventListener("click", function () {
        dialog.close();
        openButton.focus();
    });

    dialog.addEventListener("click", function (event) {
        if (event.target === dialog) {
            dialog.close();
            openButton.focus();
        }
    });

    dialog.addEventListener("close", function () {
        openButton.focus();
    });
})();

(function () {
    "use strict";

    /* =====================================================
       LIVE SYSTEM THEME (primary / accent colours)
       ===================================================== */

    var THEME_ENDPOINT = document.body.getAttribute("data-theme-endpoint");
    var REFRESH_INTERVAL = 5000;
    var isRefreshing = false;

    if (!THEME_ENDPOINT) return;

    function isValidColor(value) {
        return typeof value === "string" && /^#[0-9A-Fa-f]{6}$/.test(value);
    }

    function applyTheme(theme) {
        if (!theme || typeof theme !== "object") return;

        var root = document.documentElement;

        if (isValidColor(theme.primary_color)) {
            root.style.setProperty("--theme-primary", theme.primary_color);
        }

        if (isValidColor(theme.secondary_color)) {
            root.style.setProperty("--theme-accent", theme.secondary_color);
        }
    }

    async function refreshSystemTheme() {
        if (document.hidden || isRefreshing) return;

        isRefreshing = true;

        try {
            var response = await fetch(THEME_ENDPOINT, {
                method: "GET",
                credentials: "same-origin",
                cache: "no-store",
                headers: { "Accept": "application/json" }
            });

            if (!response.ok) return;

            applyTheme(await response.json());
        } catch (error) {
            console.warn("Unable to refresh system appearance:", error);
        } finally {
            isRefreshing = false;
        }
    }

    refreshSystemTheme();
    setInterval(refreshSystemTheme, REFRESH_INTERVAL);

    document.addEventListener("visibilitychange", function () {
        if (!document.hidden) refreshSystemTheme();
    });
})();


(function () {
    "use strict";

    /* =====================================================
       CONFIRMATION DIALOG  (<form data-confirm="Message" data-confirm-title data-confirm-label>)
       LOADING STATE        (<button data-loading-text="Working...">)
       ===================================================== */

    var dialog = document.getElementById("confirm-dialog");
    var titleEl = document.getElementById("confirm-dialog-title");
    var messageEl = document.getElementById("confirm-dialog-message");
    var acceptButton = document.getElementById("confirm-dialog-accept");
    var cancelButton = document.getElementById("confirm-dialog-cancel");
    var pending = null;

    function startLoading(form, submitter) {
        var button = submitter || form.querySelector("[data-loading-text]");

        if (!button || !button.getAttribute("data-loading-text")) return;

        button.setAttribute("data-original-text", button.textContent);
        button.setAttribute("aria-busy", "true");
        button.classList.add("is-loading");
        button.textContent = button.getAttribute("data-loading-text");

        // Disable after the browser has collected the form data for this submission.
        window.setTimeout(function () { button.disabled = true; }, 0);
    }

    function resetLoading() {
        document.querySelectorAll("button.is-loading").forEach(function (button) {
            button.disabled = false;
            button.classList.remove("is-loading");
            button.removeAttribute("aria-busy");
            button.textContent = button.getAttribute("data-original-text") || button.textContent;
        });
    }

    window.addEventListener("pageshow", resetLoading);

    document.addEventListener("submit", function (event) {
        var form = event.target;

        if (!(form instanceof HTMLFormElement)) return;

        if (form.hasAttribute("data-confirm") && form.getAttribute("data-confirmed") !== "1" && dialog &&
            typeof dialog.showModal === "function") {
            event.preventDefault();
            pending = { form: form, submitter: event.submitter || null };
            titleEl.textContent = form.getAttribute("data-confirm-title") || "Please confirm";
            messageEl.textContent = form.getAttribute("data-confirm");
            acceptButton.textContent = form.getAttribute("data-confirm-label") || "Confirm";
            dialog.classList.toggle("is-centered", form.getAttribute("data-confirm-position") === "center");
            dialog.showModal();
            cancelButton.focus();
            return;
        }

        form.removeAttribute("data-confirmed");
        startLoading(form, event.submitter);
    });

    if (!dialog) return;

    acceptButton.addEventListener("click", function () {
        var target = pending;

        pending = null;
        dialog.close();

        if (!target) return;

        target.form.setAttribute("data-confirmed", "1");

        if (typeof target.form.requestSubmit === "function") {
            target.form.requestSubmit(target.submitter || undefined);
        } else {
            target.form.submit();
        }
    });

    cancelButton.addEventListener("click", function () {
        pending = null;
        dialog.close();
    });

    dialog.addEventListener("click", function (event) {
        if (event.target === dialog) {
            pending = null;
            dialog.close();
        }
    });
})();

(function () {
    "use strict";

    /* =====================================================
       FILTER TOOLBARS  (<form data-autosubmit>)
       - selects apply instantly, search applies after a short pause
       - controls inside [data-no-autosubmit] wait for their own Apply button
       - empty fields are left out so the address stays short and shareable
       ===================================================== */

    document.querySelectorAll("form[data-autosubmit]").forEach(function (form) {
        var timer = null;

        function submit() {
            if (typeof form.requestSubmit === "function") {
                form.requestSubmit();
            } else {
                form.submit();
            }
        }

        form.addEventListener("change", function (event) {
            var target = event.target;

            if (target.closest("[data-no-autosubmit]") || target.type === "search") return;

            submit();
        });

        form.addEventListener("input", function (event) {
            if (event.target.type !== "search") return;

            window.clearTimeout(timer);
            timer = window.setTimeout(submit, 450);
        });

        form.addEventListener("submit", function () {
            form.querySelectorAll("input[name], select[name]").forEach(function (field) {
                // Leave out empty fields and selects still on their first (default) option.
                var isDefault = field.tagName === "SELECT" ? field.selectedIndex === 0 : field.value === "";

                if (isDefault && field.type !== "submit") {
                    field.setAttribute("data-was-empty", "1");
                    field.disabled = true;
                }
            });
        });

        // Put the cursor back at the end of the search box after the page reloads.
        var search = form.querySelector("[data-keep-focus]");

        if (search && search.value && /[?&]q=/.test(window.location.search)) {
            search.focus();
            search.setSelectionRange(search.value.length, search.value.length);
        }
    });

    window.addEventListener("pageshow", function () {
        document.querySelectorAll("[data-was-empty]").forEach(function (field) {
            field.disabled = false;
            field.removeAttribute("data-was-empty");
        });
    });

    // Close any open dropdown (export, more filters) on outside click or Escape.
    document.addEventListener("click", function (event) {
        document.querySelectorAll("details.menu[open]").forEach(function (menu) {
            if (!menu.contains(event.target)) menu.removeAttribute("open");
        });
    });

    document.addEventListener("keydown", function (event) {
        if (event.key !== "Escape") return;

        document.querySelectorAll("details.menu[open]").forEach(function (menu) {
            menu.removeAttribute("open");
        });
    });
})();

/* Collapsible sidebar groups (e.g. System Configuration and its sub-pages). */
(function () {
  "use strict";
  document.querySelectorAll("[data-nav-group]").forEach(function (group) {
    var toggle = group.querySelector(".sidebar-group-toggle");
    var panel = group.querySelector(".sidebar-subnav");
    if (!toggle || !panel) { return; }
    toggle.addEventListener("click", function () {
      var open = toggle.getAttribute("aria-expanded") !== "true";
      toggle.setAttribute("aria-expanded", open ? "true" : "false");
      group.classList.toggle("is-open", open);
      panel.hidden = !open;
    });
  });
})();
