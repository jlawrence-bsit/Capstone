(function () {
    "use strict";

    /* Same notification as the server-rendered flashes, for messages raised in the browser. */
    window.showToast = function (type, message) {
        var kind = type === "success" ? "success" : (type === "warning" ? "warning" : (type === "info" ? "info" : "error"));
        var titles = { success: "Success", error: "Something went wrong", warning: "Attention required", info: "Information" };
        var paths = {
            success: '<path d="M5 12.5l4.2 4.2L19 7"/>',
            error: '<path d="M7 7l10 10M17 7L7 17"/>',
            warning: '<path d="M12 6.5v7"/><path d="M12 17.6v.01"/>',
            info: '<path d="M12 10.5v7"/><path d="M12 6.6v.01"/>'
        };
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
            '<div class="flash-content"><strong class="flash-title"></strong><span class="flash-message"></span></div>';
        toast.querySelector(".flash-icon").innerHTML = '<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2.6" stroke-linecap="round" stroke-linejoin="round">' + paths[kind] + '</svg>';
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

        window.setTimeout(remove, kind === "error" ? 8000 : 6000);
    };

    /* =====================================================
       FLASH NOTIFICATIONS
       ===================================================== */

    function initToasts(root) {
    root.querySelectorAll("[data-toast]:not([data-toast-ready])").forEach(function (notification) {
        notification.setAttribute("data-toast-ready", "1");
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
    }

    /* =====================================================
       APPROVE / REJECT DIALOGS
       ===================================================== */

    function initDialogs(root) {
    root.querySelectorAll("[data-open]:not([data-open-ready])").forEach(function (button) {
        button.setAttribute("data-open-ready", "1");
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

    root.querySelectorAll("dialog:not([data-dialog-ready])").forEach(function (dialog) {
        dialog.setAttribute("data-dialog-ready", "1");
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
    }

    /* Wire up notifications and dialogs: on load, and for content swapped in by an in-place update. */
    window.initPageUI = function (root) {
        root = root || document;
        initToasts(root);
        initDialogs(root);
        if (typeof window.enhanceSelectMenus === "function") window.enhanceSelectMenus(root);
        if (typeof window.initDateRanges === "function") window.initDateRanges(root);
    };
    initToasts(document);
    initDialogs(document);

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

    /* The page is rendered with the current colours already, so nothing is fetched on load. Colours saved
       by an administrator in another tab are picked up once a minute, or when this tab is shown again.
       The Appearance page is left alone: its live preview sets the same variables and must not be undone. */
    var THEME_ENDPOINT = document.body.getAttribute("data-theme-endpoint");
    var REFRESH_INTERVAL = 60000;
    var isRefreshing = false;
    var lastCheck = Date.now();

    if (!THEME_ENDPOINT || document.getElementById("primary_color_picker")) return;

    function isValidColor(value) {
        return typeof value === "string" && /^#[0-9A-Fa-f]{6}$/.test(value);
    }

    function setIfChanged(name, value) {
        if (!isValidColor(value)) return;
        var root = document.documentElement;
        if (root.style.getPropertyValue(name).trim().toLowerCase() !== value.toLowerCase()) {
            root.style.setProperty(name, value);
        }
    }

    function applyTheme(theme) {
        if (!theme || typeof theme !== "object") return;
        setIfChanged("--theme-primary", theme.primary_color);
        setIfChanged("--theme-accent", theme.secondary_color);
    }

    async function refreshSystemTheme() {
        if (document.hidden || isRefreshing) return;

        isRefreshing = true;
        lastCheck = Date.now();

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

    setInterval(refreshSystemTheme, REFRESH_INTERVAL);

    document.addEventListener("visibilitychange", function () {
        if (!document.hidden && Date.now() - lastCheck > 15000) refreshSystemTheme();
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
       SOFT NAVIGATION
       Filters, tabs (nav.tabs) and list pages (.pager) of the same page update the content in place:
       the new page is fetched, and the content area is replaced in one step. The sidebar, top bar, the
       filter bar being used (with its focus, caret and open state) and the scroll position stay as they
       are, so nothing blinks or jumps. On any problem it falls back to an ordinary page load.
       ===================================================== */

    var content = document.querySelector(".content");
    var canSoftLoad = !!(content && window.fetch && window.DOMParser && window.history && history.pushState);
    var request = null;     // the AbortController of the update in progress
    var busyTimer = null;
    var typingTimer = null; // one search pause for every filter bar, so a replaced bar cannot fire late

    function filterUrl(form) {
        var url = new URL(form.getAttribute("action") || window.location.pathname, window.location.href);
        var params = new URLSearchParams();

        Array.prototype.forEach.call(form.elements, function (field) {
            if (!field.name || field.disabled || field.type === "submit" || field.type === "button") return;
            if ((field.type === "checkbox" || field.type === "radio") && !field.checked) return;
            // Leave out empty fields and selects still on their first (default) option.
            if (field.tagName === "SELECT" ? field.selectedIndex <= 0 : field.value === "") return;
            params.append(field.name, field.value);
        });

        url.search = params.toString();
        return url;
    }

    function sameScreen(url) {
        return url.origin === window.location.origin && url.pathname === window.location.pathname;
    }

    function hardLoad(url) {
        window.location.assign(url.href || url);
    }

    function setBusy(on) {
        window.clearTimeout(busyTimer);
        if (on) {
            // Only dim when the update is noticeably slow; fast updates swap with no intermediate state.
            busyTimer = window.setTimeout(function () { content.classList.add("is-updating"); }, 180);
            content.setAttribute("aria-busy", "true");
        } else {
            content.classList.remove("is-updating");
            content.removeAttribute("aria-busy");
        }
    }

    /* Load `url` and swap the content area. keepForm: the filter form in use (its search box is kept).
       mode: "push" (new history entry), "replace" (typing in search) or "none" (back / forward). */
    function softLoad(url, options) {
        options = options || {};
        if (!canSoftLoad || !sameScreen(url)) { hardLoad(url); return; }

        if (request) request.abort();
        var controller = new AbortController();
        request = controller;
        setBusy(true);

        fetch(url.href, {
            credentials: "same-origin",
            headers: { "Accept": "text/html", "X-Soft-Navigation": "1" },
            signal: controller.signal
        })
            .then(function (response) {
                var landed = new URL(response.url || url.href);
                var type = response.headers.get("Content-Type") || "";
                // Signed out, redirected elsewhere or an error page: let the browser show it normally.
                if (!response.ok || landed.pathname !== url.pathname || type.indexOf("text/html") === -1) {
                    throw new Error("fallback");
                }
                return response.text();
            })
            .then(function (html) {
                if (request !== controller) return;   // a newer update already replaced this one

                var doc = new DOMParser().parseFromString(html, "text/html");
                var next = doc.querySelector(".content");
                if (!next) throw new Error("fallback");

                var fragment = document.createDocumentFragment();
                while (next.firstChild) fragment.appendChild(document.adoptNode(next.firstChild));

                // The filter bar comes from the server too (its counts, Clear link and conditional filters
                // follow the results). Only the live search box is carried over, so typing is never
                // interrupted: it keeps its newest text, focus and caret.
                var keep = options.keepForm, focused = null, caret = null;
                if (keep && content.contains(keep)) {
                    var forms = Array.prototype.slice.call(content.querySelectorAll("form[data-autosubmit]"));
                    var twin = fragment.querySelectorAll("form[data-autosubmit]")[forms.indexOf(keep)];
                    var search = keep.querySelector("input[type=search][name]");
                    var twinSearch = twin && search
                        ? twin.querySelector('input[type=search][name="' + search.name + '"]') : null;
                    if (twinSearch) {
                        focused = document.activeElement === search ? search : null;
                        caret = focused ? [search.selectionStart, search.selectionEnd] : null;
                        twinSearch.replaceWith(search);
                    }
                }

                var scrollY = window.scrollY;
                content.replaceChildren(fragment);
                if (!options.scrollTop) window.scrollTo(0, scrollY);

                // Moving the form detaches it for a moment, which drops focus: give it back where it was.
                if (focused && focused.isConnected && document.activeElement !== focused) {
                    focused.focus({ preventScroll: true });
                    try { focused.setSelectionRange(caret[0], caret[1]); } catch (e) { /* not a text field */ }
                }

                if (doc.title) document.title = doc.title;
                if (options.mode === "push") history.pushState({ soft: true }, "", url.href);
                else if (options.mode === "replace") history.replaceState({ soft: true }, "", url.href);

                window.initPageUI(content);
                initFilterForms(content);

                if (options.scrollTop) {
                    var top = content.getBoundingClientRect().top + window.scrollY - 90;
                    if (window.scrollY > top) window.scrollTo(0, Math.max(0, top));
                }
            })
            .catch(function (error) {
                if (error && error.name === "AbortError") return;
                hardLoad(url);
            })
            .finally(function () {
                if (request === controller) { request = null; setBusy(false); }
            });
    }

    function initFilterForms(root) {
        root.querySelectorAll("form[data-autosubmit]:not([data-filter-ready])").forEach(function (form) {
            form.setAttribute("data-filter-ready", "1");

            function apply(mode) {
                window.clearTimeout(typingTimer);
                softLoad(filterUrl(form), { keepForm: form, mode: mode || "push" });
            }

            form.addEventListener("change", function (event) {
                var target = event.target;

                if (target.closest("[data-no-autosubmit]") || target.type === "search") return;

                apply("push");
            });

            form.addEventListener("input", function (event) {
                if (event.target.type !== "search") return;

                window.clearTimeout(typingTimer);
                typingTimer = window.setTimeout(function () {
                    // The search box may have moved into a newer filter bar meanwhile: apply that one.
                    var current = event.target.form;
                    if (current) softLoad(filterUrl(current), { keepForm: current, mode: "replace" });
                }, 350);
            });

            // Enter in the search box, or an explicit Apply button.
            form.addEventListener("submit", function (event) {
                event.preventDefault();
                apply("push");
            });
        });

        // After a full page load, put the cursor back at the end of the search box.
        var search = root.querySelector("form[data-autosubmit] [data-keep-focus]");

        if (root === document && search && search.value && /[?&]q=/.test(window.location.search)) {
            search.focus();
            search.setSelectionRange(search.value.length, search.value.length);
        }
    }

    initFilterForms(document);

    if (canSoftLoad) {
        // Tabs, list pages and the filter bar's "Clear all" of the same screen.
        content.addEventListener("click", function (event) {
            var link = event.target.closest(".tabs a[href], .pager a[href], a[data-filter-clear][href], a[data-soft-link]");
            if (!link || event.defaultPrevented || event.button !== 0 ||
                event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || link.target) return;

            var url = new URL(link.href, window.location.href);
            if (!sameScreen(url)) return;

            event.preventDefault();
            var tabs = link.closest(".tabs");
            if (tabs) {
                // Show the chosen tab as active straight away, so the indicator never lags behind.
                tabs.querySelectorAll("a").forEach(function (a) {
                    var on = a === link;
                    a.classList.toggle("active", on);
                    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
                });
            }
            softLoad(url, { mode: "push", scrollTop: !!link.closest(".pager") });
        });

        history.replaceState({ soft: true }, "", window.location.href);

        window.addEventListener("popstate", function (event) {
            if (!event.state || !event.state.soft) return;
            var url = new URL(window.location.href);
            // Back/forward between filter states: the filter bar must show those values, so it is not kept.
            softLoad(url, { mode: "none" });
        });
    }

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
