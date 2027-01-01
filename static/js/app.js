(function () {
    "use strict";

    /* On a wide screen the page scrolls inside its content area, under the top bar (css/layout.css), so its scrollbar
       starts below the top bar; on a narrow one the window scrolls. These read and set the page's scroll either way. */
    window.pageScroller = function () {
        var content = document.querySelector(".admin-main > .content");
        return content && getComputedStyle(content).overflowY === "auto" ? content : null;
    };
    window.pageScrollY = function () {
        var scroller = window.pageScroller();
        return scroller ? scroller.scrollTop : window.scrollY;
    };
    window.pageScrollTo = function (top) {
        var scroller = window.pageScroller();
        if (scroller) scroller.scrollTop = top; else window.scrollTo(0, top);
    };
    window.pageScrollBy = function (by) {
        var scroller = window.pageScroller();
        if (scroller) scroller.scrollTop += by; else window.scrollBy({ top: by, behavior: "instant" });
    };
    // Where an element starts, in the page's scroll (under the top bar when the content area scrolls).
    window.pageTopOf = function (element) {
        var scroller = window.pageScroller(), top = element.getBoundingClientRect().top;
        return scroller ? top - scroller.getBoundingClientRect().top + scroller.scrollTop : top + window.scrollY - 90;
    };

    /* A pop-up is answered with its own buttons: a click outside it does nothing (no page closes one that way), and
       Escape does not close it either. Escape still reaches the pop-up's own menus and fields. */
    document.addEventListener("cancel", function (event) {
        if (event.target instanceof HTMLDialogElement) event.preventDefault();
    }, true);
    document.addEventListener("keydown", function (event) {
        if (event.key === "Escape" && document.querySelector("dialog[open]")) event.preventDefault();
    }, true);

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

            notification.addEventListener("animationend", function (event) {
                if (!event.pseudoElement) finishRemoval();  // not the time-left bar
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

    });
    }

    /* Wire up notifications and dialogs: on load, and for content swapped in by an in-place update. */
    window.initPageUI = function (root) {
        root = root || document;
        initToasts(root);
        initDialogs(root);
        if (typeof window.enhanceSelectMenus === "function") window.enhanceSelectMenus(root);
        if (typeof window.initDateRanges === "function") window.initDateRanges(root);
        if (typeof window.initUrgencyScopes === "function") window.initUrgencyScopes(root);
    };
    initToasts(document);
    initDialogs(document);

    /* =====================================================
       MOBILE SIDEBAR
       ===================================================== */

    var menuButton = document.getElementById("menu-btn");
    var sidebar = document.getElementById("sidebar");

    // The page that is open may be further down the menu than what fits.
    var current = sidebar && sidebar.querySelector(".sidebar-nav [aria-current]");
    if (current) {
        // On a new page its group is open from the start: it does not unfold, or the menu would be measured half open.
        var fold = current.closest(".sidebar-subnav");
        if (fold && fold.getAnimations) fold.getAnimations().forEach(function (unfolding) { unfolding.finish(); });
        current.scrollIntoView({ block: "nearest" });
    }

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

    // The button is there on phones only; on wider screens the sidebar is always shown.
    menuButton.addEventListener("click", function () {
        if (window.innerWidth <= 800) toggleSidebar();
    });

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
        if (window.innerWidth > 800 && sidebar.classList.contains("open")) {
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
       "{choice}" in the message becomes the option chosen in the form's list. Deleting and the like is red with a
       warning sign; every other action is green (markGo) and has no sign, or an amber sign with data-confirm-tone="warning".
       LOADING STATE        (<button data-loading-text="Working...">)
       ===================================================== */

    var dialog = document.getElementById("confirm-dialog");
    var titleEl = document.getElementById("confirm-dialog-title");
    var messageEl = document.getElementById("confirm-dialog-message");
    var acceptButton = document.getElementById("confirm-dialog-accept");
    var cancelButton = document.getElementById("confirm-dialog-cancel");

    // Its button is green, as every Confirm and Save (look.css), unless it refuses, ends or leaves something.
    function markGo() {
        dialog.classList.toggle("is-go", !/^(Delete|Suspend|Deactivate|Reverse|Reject|Sign Out|End|Leave|Discard)/.test(acceptButton.textContent));
    }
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
            cancelButton.textContent = "Cancel";
            titleEl.textContent = form.getAttribute("data-confirm-title") || "Please confirm";
            var choice = form.querySelector("select");
            messageEl.textContent = form.getAttribute("data-confirm").replace("{choice}", function () {
                return choice && choice.selectedIndex >= 0 ? choice.options[choice.selectedIndex].text : "";
            });
            acceptButton.textContent = form.getAttribute("data-confirm-label") || "Confirm";
            dialog.classList.toggle("is-danger", /^(Delete|Suspend|Deactivate|Reverse)/.test(acceptButton.textContent));
            markGo();
            dialog.classList.toggle("is-warning", form.getAttribute("data-confirm-tone") === "warning");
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

        if (target.action) {
            target.action();
            return;
        }

        target.form.setAttribute("data-confirmed", "1");

        if (typeof target.form.requestSubmit === "function") {
            target.form.requestSubmit(target.submitter || undefined);
        } else {
            target.form.submit();
        }
    });

    /* The same dialog for a script: {title, message, accept, cancel, onAccept}, with the amber sign. */
    window.confirmAction = function (options) {
        pending = { action: options.onAccept };
        titleEl.textContent = options.title;
        messageEl.textContent = options.message;
        acceptButton.textContent = options.accept;
        cancelButton.textContent = options.cancel || "Cancel";
        dialog.classList.remove("is-danger");
        markGo();
        dialog.classList.add("is-warning");
        if (!dialog.open) dialog.showModal();
        cancelButton.focus();
    };

    cancelButton.addEventListener("click", function () {
        pending = null;
        dialog.close();
    });
})();

(function () {
    "use strict";

    /* =====================================================
       FILTER TOOLBARS  (<form data-autosubmit>)
       - selects apply instantly, search follows every letter (createLiveSearch below)
       - controls inside [data-no-autosubmit] wait for their own Apply button
       - empty fields are left out so the address stays short and shareable
       SOFT NAVIGATION
       Filters, tabs (nav.tabs) and list pages (.pager) of the same page update the content in place:
       the new page is fetched, and the content area is replaced in one step. The sidebar, top bar, the
       filter bar being used (with its focus, caret and open state) and the scroll position stay as they
       are, so nothing blinks or jumps. On any problem it falls back to an ordinary page load.
       ===================================================== */

    /* Search as you type, for every list the server searches (the filter bars below and live_filters.js).
       - The first letter is sent at once. While an answer is on its way, further letters wait for it, or for a short
         pause (GAP), so the results keep moving during fast typing and no more than MOST requests run together.
       - Answers are shown in the order they were asked; one overtaken by a newer answer is dropped.
       - A search seen a moment ago (letters deleted, the box cleared) is shown at once from memory and checked again.
       options: url() the address of what is in the box now; blank() the address without a search; get(href, signal) a
       promise of the HTML; show(html, href); fail(href); busy(on). */
    window.createLiveSearch = function (options) {
        var GAP = 150, MOST = 2, FRESH = 60000, KEPT = 30;
        var flying = [], sent = 0, shown = 0, latest = null, onScreen = null, onAddress = null, waiting = false, timer = null;
        var kept = new Map();

        function keep(href, html) {
            kept.delete(href);
            kept.set(href, { html: html, at: Date.now() });
            if (kept.size > KEPT) kept.delete(kept.keys().next().value);
        }
        function recent(href) {
            var found = kept.get(href);
            return found && Date.now() - found.at < FRESH ? found.html : null;
        }
        function put(html, href) {
            if (html === onScreen && href === onAddress) return;   // the same answer again
            onScreen = html;
            onAddress = href;
            options.show(html, href);
        }
        // The full list is fetched once in the background, so clearing the box brings it back at once.
        function readyBlank() {
            var href = options.blank();
            if (!href || href === latest || recent(href) !== null) return;
            keep(href, "");
            options.get(href).then(function (html) { keep(href, html); }, function () { kept.delete(href); });
        }
        function send() {
            window.clearTimeout(timer);
            waiting = false;
            var mine = { number: ++sent, href: latest, controller: new AbortController() };
            flying.push(mine);
            options.busy(true);

            function landed() {
                flying.splice(flying.indexOf(mine), 1);
                if (waiting) send();
                else if (!flying.length) { options.busy(false); readyBlank(); }
            }
            options.get(mine.href, mine.controller.signal).then(function (html) {
                if (mine.controller.signal.aborted) return;
                keep(mine.href, html);
                if (mine.number > shown) { shown = mine.number; put(html, mine.href); }
                landed();
            }).catch(function () {
                if (mine.controller.signal.aborted) return;
                if (mine.href === latest) { stop(); options.fail(mine.href); } else landed();
            });
        }
        function stop() {
            window.clearTimeout(timer);
            if (flying.length) options.busy(false);
            flying.forEach(function (one) { one.controller.abort(); });
            flying = [];
            waiting = false;
            latest = onScreen = onAddress = null;
        }
        function typed() {
            var href = options.url();
            if (href === latest) return;   // e.g. a space at the end
            latest = href;
            var known = recent(href);
            if (known) { shown = sent; put(known, href); }   // answers to older letters no longer matter
            waiting = true;
            window.clearTimeout(timer);
            if (!flying.length) send();
            else timer = window.setTimeout(function () { if (flying.length < MOST) send(); }, GAP);
        }
        document.addEventListener("rows-chosen", function () { kept.clear(); });   // they have the other number of rows
        return { typed: typed, stop: stop };
    };

    var content = document.querySelector(".content");
    var canSoftLoad = !!(content && window.fetch && window.DOMParser && window.history && history.pushState);
    var request = null;     // the AbortController of the update in progress
    var currentPage = Date.now();   // tells the history entries of the page on screen apart from those of other pages
    var busyTimer = null;

    /* What a filter has in use, as one text: its choices with "||" between them (services/shared/filtering.py), "" for none. */
    window.chosenOf = function (select) {
        return Array.prototype.filter.call(select.options, function (option) { return option.selected && option.value !== ""; })
            .map(function (option) { return option.value; }).join("||");
    };

    function filterUrl(form) {
        var url = new URL(form.getAttribute("action") || window.location.pathname, window.location.href);
        var params = new URLSearchParams();

        Array.prototype.forEach.call(form.elements, function (field) {
            if (!field.name || field.disabled || field.type === "submit" || field.type === "button") return;
            if ((field.type === "checkbox" || field.type === "radio") && !field.checked) return;
            // Leave out empty fields and selects still on their first (default) option.
            var value = field.type === "search" ? field.value.trim() : field.multiple ? window.chosenOf(field) : field.value;
            if (field.tagName === "SELECT" && !field.multiple ? field.selectedIndex <= 0 : value === "") return;
            params.append(field.name, value);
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

    /* Put the new content in place by changing only what differs, so nothing that stays the same is redrawn:
       an element equal to its new version is left alone, one with the same tag and attributes is updated inside,
       a child no longer there is removed and a new one put in its place. Form fields are always swapped (their
       typed value or tick is not in the markup).
       keep: {old, twin}, an element left exactly as it is where twin would go (the filter bar being typed in). */
    var FIELD_TAGS = /^(INPUT|SELECT|TEXTAREA|OPTION)$/;

    function sameShell(a, b) {
        if (a.nodeType !== 1 || b.nodeType !== 1 || a.tagName !== b.tagName || FIELD_TAGS.test(a.tagName)) return false;
        if (a.attributes.length !== b.attributes.length) return false;
        for (var i = 0; i < a.attributes.length; i++) {
            if (b.getAttribute(a.attributes[i].name) !== a.attributes[i].value) return false;
        }
        return true;
    }

    function pairs(o, n, keep) {
        if (keep && o === keep.old) return n === keep.twin;
        if (o.nodeType !== n.nodeType) return false;
        if (o.nodeType === 3 || o.nodeType === 8) return true;
        return sameShell(o, n);
    }

    function morph(oldParent, newParent, keep) {
        var olds = Array.prototype.slice.call(oldParent.childNodes);
        var news = Array.prototype.slice.call(newParent.childNodes);
        var oi = 0;
        news.forEach(function (n) {
            // A child that is gone (e.g. a row no longer matching) is dropped; a new one is put in place.
            var at = -1;
            for (var j = oi; j < olds.length; j++) { if (pairs(olds[j], n, keep)) { at = j; break; } }
            if (at < 0) { oldParent.insertBefore(n, olds[oi] || null); return; }
            for (; oi < at; oi++) olds[oi].remove();
            var o = olds[oi++];
            if (keep && o === keep.old) return;
            if (o.nodeType === 3 || o.nodeType === 8) { if (o.data !== n.data) o.data = n.data; return; }
            if (!o.isEqualNode(n)) morph(o, n, keep);
        });
        for (; oi < olds.length; oi++) olds[oi].remove();
    }
    window.morphChildren = morph;

    // A filter that depends on another one (Verification, of pending accounts) comes and goes in a bar that stays as it is.
    function followChoices(bar, twin) {
        function named(form) { return Array.prototype.slice.call(form.querySelectorAll("select[data-menu][name]")); }
        function in_(form, name) { return named(form).filter(function (one) { return one.name === name; })[0]; }
        function whole(select) { return select.closest(".smenu") || select; }
        named(bar).forEach(function (one) { if (!in_(twin, one.name)) whole(one).remove(); });
        named(twin).forEach(function (one, i, all) {
            var before = i && in_(bar, all[i - 1].name);
            if (before && !in_(bar, one.name)) whole(before).after(document.importNode(one, true));
        });
    }

    function setBusy(on, quiet) {
        window.clearTimeout(busyTimer);
        if (on && quiet) {
            // Typing: the results on screen stay as they are until the new ones arrive, with no dimming.
            content.setAttribute("aria-busy", "true");
        } else if (on) {
            // Only dim when the update is noticeably slow; fast updates swap with no intermediate state.
            busyTimer = window.setTimeout(function () { content.classList.add("is-updating"); }, 180);
            content.setAttribute("aria-busy", "true");
        } else {
            content.classList.remove("is-updating");
            content.removeAttribute("aria-busy");
        }
    }

    // The page at `url` as HTML. Signed out, redirected elsewhere or an error page: the browser shows it normally.
    function getPage(url, signal) {
        return fetch(url.href, {
            credentials: "same-origin",
            headers: { "Accept": "text/html", "X-Soft-Navigation": "1" },
            signal: signal
        }).then(function (response) {
            var landed = new URL(response.url || url.href);
            var type = response.headers.get("Content-Type") || "";
            if (!response.ok || landed.pathname !== url.pathname || type.indexOf("text/html") === -1) {
                throw new Error("fallback");
            }
            return response.text();
        });
    }

    /* Swap the content area for the one in `html`. keepForm: the filter form in use (its search box is kept).
       keepBar: that form stays as it is, with its open menu (several choices are ticked one after the other).
       mode: "push" (new history entry), "replace" (typing in search) or "none" (back / forward). */
    function showPage(url, html, options) {
        var typing = !!options.keepForm && (options.mode === "replace" || !!options.keepBar);
        var doc = new DOMParser().parseFromString(html, "text/html");
        var next = doc.querySelector(".content");
        if (!next) throw new Error("fallback");

        var fragment = document.createDocumentFragment();
        while (next.firstChild) fragment.appendChild(document.adoptNode(next.firstChild));

        // While typing, the filter bar stays exactly as it is (only the search changed, and nothing in
        // the bar depends on it but "Clear"), so the box keeps its text, focus and caret and the
        // dropdowns are not rebuilt. Otherwise the bar comes from the server (its conditional filters
        // follow the other choices) and only the search box is carried over.
        var keep = options.keepForm, focused = null, caret = null, openedBy = null, keepPair = null;
        if (keep && content.contains(keep)) {
            // The dropdown just used keeps the focus, so the keyboard can go on from it.
            var used = document.activeElement;
            if (!typing && keep.contains(used) && used.matches(".smenu-trigger")) openedBy = used.getAttribute("aria-label");
            var forms = Array.prototype.slice.call(content.querySelectorAll("form[data-autosubmit]"));
            var twin = fragment.querySelectorAll("form[data-autosubmit]")[forms.indexOf(keep)];
            if (typing && twin) {
                var clearNow = keep.querySelector("[data-filter-clear]");
                var clearNew = twin.querySelector("[data-filter-clear]");
                if (clearNow && clearNew) {
                    clearNow.hidden = clearNew.hidden;
                    clearNow.setAttribute("href", clearNew.getAttribute("href"));
                }
                if (keep.contains(document.activeElement)) {
                    focused = document.activeElement;
                    try { caret = [focused.selectionStart, focused.selectionEnd]; } catch (e) { caret = null; }
                }
                // How many records each choice has follows the search.
                keep.querySelectorAll("select[data-menu][name]").forEach(function (select) {
                    var fresh = twin.querySelector('select[name="' + select.name + '"]');
                    if (!fresh) return;
                    Array.prototype.forEach.call(select.options, function (option) {
                        var now = Array.prototype.filter.call(fresh.options, function (o) { return o.value === option.value; })[0];
                        if (option.dataset.count !== undefined) option.dataset.count = now && now.dataset.count || "0";
                    });
                    select.dispatchEvent(new Event("menu-sync"));
                });
                if (options.keepBar) followChoices(keep, twin);
                keepPair = { old: keep, twin: twin };
                twin = null;   // nothing is moved out of the bar
            }
            var search = keep.querySelector("input[type=search][name]");
            var twinSearch = twin && search
                ? twin.querySelector('input[type=search][name="' + search.name + '"]') : null;
            if (twinSearch) {
                focused = document.activeElement === search ? search : null;
                caret = focused ? [search.selectionStart, search.selectionEnd] : null;
                twinSearch.replaceWith(search);
            }
        }

        var scrollY = window.pageScrollY();
        morph(content, fragment, keepPair);
        // Something around the bar changed shape: the new bar took its place, so put the one in use back.
        if (keepPair && !keep.isConnected && keepPair.twin.isConnected) keepPair.twin.replaceWith(keep);
        if (!options.scrollTop) window.pageScrollTo(scrollY);

        // Moving the form detaches it for a moment, which drops focus: give it back where it was.
        if (focused && focused.isConnected && document.activeElement !== focused) {
            focused.focus({ preventScroll: true });
            try { if (caret) focused.setSelectionRange(caret[0], caret[1]); } catch (e) { /* not a text field */ }
        }

        if (doc.title) document.title = doc.title;
        if (options.mode === "push") history.pushState({ soft: true, page: currentPage }, "", url.href);
        else if (options.mode === "replace") history.replaceState({ soft: true, page: currentPage }, "", url.href);

        window.initPageUI(content);
        initFilterForms(content);
        if (openedBy) {
            var again = content.querySelector('.smenu-trigger[aria-label="' + openedBy + '"]');
            if (again) again.focus({ preventScroll: true });
        }

        if (options.scrollTop) {
            var top = window.pageTopOf(content) - (window.pageScroller() ? 16 : 0);
            if (window.pageScrollY() > top) window.pageScrollTo(Math.max(0, top));
        }
    }

    /* Load `url` and swap the content area (options: showPage). */
    function softLoad(url, options) {
        options = options || {};
        if (!canSoftLoad || !sameScreen(url)) { hardLoad(url); return; }

        liveSearch.stop();
        if (request) request.abort();
        var controller = new AbortController();
        request = controller;
        setBusy(true);

        getPage(url, controller.signal)
            .then(function (html) {
                if (request === controller) showPage(url, html, options);   // otherwise a newer update replaced it
            })
            .catch(function (error) {
                if (error && error.name === "AbortError") return;
                hardLoad(url);
            })
            .finally(function () {
                if (request === controller) { request = null; setBusy(false); }
            });
    }

    // Typing in the search box of a filter bar.
    var typingIn = null;
    var liveSearch = window.createLiveSearch({
        url: function () { return filterUrl(typingIn).href; },
        blank: function () {
            var url = filterUrl(typingIn);
            typingIn.querySelectorAll("input[type=search][name]").forEach(function (box) { url.searchParams.delete(box.name); });
            return url.href;
        },
        get: function (href, signal) { return getPage(new URL(href), signal); },
        show: function (html, href) { showPage(new URL(href), html, { keepForm: typingIn, mode: "replace" }); },
        fail: hardLoad,
        busy: function (on) { setBusy(on, true); }
    });

    function initFilterForms(root) {
        root.querySelectorAll("form[data-autosubmit]:not([data-filter-ready])").forEach(function (form) {
            form.setAttribute("data-filter-ready", "1");

            function apply(mode, keepBar) {
                softLoad(filterUrl(form), { keepForm: form, mode: mode || "push", keepBar: keepBar });
            }

            form.addEventListener("change", function (event) {
                var target = event.target;

                if (target.closest("[data-no-autosubmit]") || target.type === "search") return;

                // Ticking in an open menu: the first tick is a step of Back, those after it go with it.
                var open = target.multiple && target.closest(".smenu.is-open");
                apply(open && open.dataset.ticks > 1 ? "replace" : "push", !!open);
            });

            form.addEventListener("input", function (event) {
                if (event.target.type !== "search") return;

                // The search box may have moved into a newer filter bar meanwhile: that one counts.
                typingIn = event.target.form;
                if (!typingIn || !canSoftLoad || !sameScreen(filterUrl(typingIn))) return;
                if (request) { request.abort(); request = null; setBusy(false); }
                liveSearch.typed();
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

    // "Clear" in the search box of a list: there as soon as something is typed; afterwards the cursor is back in the box.
    document.addEventListener("input", function (event) {
        if (event.target.type !== "search" || !event.target.value.trim()) return;
        var clear = event.target.parentNode.querySelector("[data-filter-clear]");
        if (clear) clear.hidden = false;
    });
    document.addEventListener("click", function (event) {
        var clear = event.target.closest(".filter-search [data-filter-clear]");
        if (!clear || event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        var search = clear.parentNode.querySelector("input[type=search]");
        search.value = "";
        search.focus({ preventScroll: true });
    }, true);

    // Typing counts as activity (idle sign-out in Security Policy): said at most every four minutes.
    var lastTyped = 0;
    document.addEventListener("input", function () {
        if (!document.body.hasAttribute("data-theme-endpoint") || Date.now() - lastTyped < 240000) return;
        lastTyped = Date.now();
        fetch("/api/still-here", { credentials: "same-origin" }).catch(function () {});
    });

    // "clear the search" in the message of a list that finds nothing (macros.html no_match): the same as "Clear".
    document.addEventListener("click", function (event) {
        var link = event.target.closest("a[data-clear-search]");
        var clear = link && document.querySelector("[data-filter-clear], [data-table-clear]");
        if (!clear || event.ctrlKey || event.metaKey || event.shiftKey) return;
        event.preventDefault();
        clear.click();
    });

    /* Rows per page: one choice for every list, kept in this browser for the user who is signed in
       (services/shared/listing.py reads it). A list the server cut into pages loads again from its first page. */
    window.chooseRows = function (size) {
        var name = document.getElementById("table-pager").dataset.cookie;
        document.cookie = name + "=" + size + "; path=/; max-age=31536000; samesite=lax" + (window.location.protocol === "https:" ? "; secure" : "");
        document.dispatchEvent(new CustomEvent("rows-chosen", { detail: +size }));
    };
    document.addEventListener("change", function (event) {
        var menu = event.target.closest("select[data-page-size]");
        if (!menu) return;
        window.chooseRows(menu.value);
        if (document.querySelector("[data-live-filters]")) return;  // live_filters.js loads it
        var url = new URL(window.location.href);
        url.searchParams.delete("page");
        softLoad(url, { mode: "replace" });
    });

    if (canSoftLoad) {
        // Tabs, list pages and the filter bar's "Clear" of the same screen.
        content.addEventListener("click", function (event) {
            var link = event.target.closest(".tabs a[href], .pager a[href], a[data-filter-clear][href], a[data-soft-link]");
            if (!link || event.defaultPrevented || event.button !== 0 ||
                event.metaKey || event.ctrlKey || event.shiftKey || event.altKey || link.target) return;

            var url = new URL(link.href, window.location.href);
            if (!sameScreen(url)) return;

            event.preventDefault();
            var tabs = link.closest(".tabs");
            if (tabs) {
                // A tab chosen while still typing keeps the newest search text, not the one the tab was drawn with.
                var box = content.querySelector("form[data-autosubmit] input[type=search][name=q]");
                if (box) {
                    if (box.value.trim()) url.searchParams.set("q", box.value.trim()); else url.searchParams.delete("q");
                }
                // Show the chosen tab as active straight away, so the indicator never lags behind.
                tabs.querySelectorAll("a").forEach(function (a) {
                    var on = a === link;
                    a.classList.toggle("active", on);
                    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
                });
            }
            // "Clear" keeps the (emptied) search box in use, with the cursor in it.
            softLoad(url, { mode: "push", scrollTop: !!link.closest(".pager"),
                keepForm: link.matches("[data-filter-clear]") ? link.closest("form[data-autosubmit]") : null });
        });

        history.replaceState(stateWithScroll(), "", window.location.href);

        window.addEventListener("popstate", function (event) {
            if (!event.state || !event.state.soft) return;
            var url = new URL(window.location.href);
            if (!sameScreen(url) || event.state.page !== currentPage) {
                // Back/forward to another page opened from the sidebar: it comes back where it was scrolled to.
                openPage(url, { mode: "none", scroll: event.state.scroll || 0, page: event.state.page });
                return;
            }
            // Back/forward between filter states: the filter bar must show those values, so it is not kept.
            softLoad(url, { mode: "none" });
        });

        // A page left by an ordinary load and come back to with Back: put it where it was scrolled to.
        var entry = performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
        if (entry && entry.type === "back_forward" && history.state && history.state.scroll) {
            window.pageScrollTo(history.state.scroll);
        }
        window.addEventListener("pagehide", function () {
            try { history.replaceState(stateWithScroll(), "", window.location.href); } catch (e) { /* ignore */ }
        });
    }

    /* =====================================================
       SIDEBAR NAVIGATION
       A page chosen in the sidebar replaces only the content area, like the filters above: the sidebar, top bar and
       everything else stay on screen, so rapid clicking never makes the screen flash.
       - Clicking the page already open does nothing; clicking a page already on its way is not sent again.
       - Only the last page chosen is shown: a newer click cancels the request before it (no page in between flashes).
       - The item clicked is marked active at once; the server's sidebar (badges, active item) follows with the page.
       - Back and Forward return to each page with its filters and scroll position.
       A page is swapped in place only when it needs exactly the scripts of the page on screen and those scripts can
       stay loaded (the shared ones re-run their setup through initPageUI). Any other page, a page with a form that
       guards unsaved changes, or any problem, is opened by an ordinary page load, which is remembered for that page.
       ===================================================== */

    // Loaded by the shell on every page (some only when they have something to show once). A script of
    // layouts/app_shell.html that is missing here makes every page load in full (tests/test_page_moves.py).
    var SHELL_SCRIPTS = ["js/app.js", "js/slide_bars.js", "js/file_viewer.js", "js/table_pages.js", "js/table_columns.js", "js/table_rows.js", "js/open_row.js", "js/import_send.js", "js/floating.js", "js/select_menu.js", "js/date_range.js",
        "js/notification_urgency.js", "js/notification_popup.js", "js/terms_notice.js"];
    // Page scripts that can stay loaded for the next page: they only listen on the document, or act once on opening.
    var KEEPABLE_SCRIPTS = ["js/unsaved.js", "procurement_officer/reminder_popup.js"];

    function scriptPath(src) {
        var path = new URL(src, window.location.href).pathname;
        return path.replace(/^\/static\//, "");
    }

    // What a page needs besides its stylesheets: its own scripts.
    function pageKind(doc) {
        var scripts = Array.prototype.map.call(doc.querySelectorAll("script[src]"), function (s) {
            return scriptPath(s.getAttribute("src"));
        }).filter(function (s) { return SHELL_SCRIPTS.indexOf(s) === -1; });
        var inline = doc.querySelectorAll("script:not([src])").length;
        var swappable = !inline && scripts.every(function (s) { return KEEPABLE_SCRIPTS.indexOf(s) !== -1; });
        return { key: scripts.join(",") + "|" + inline, swappable: swappable };
    }

    // Read once the page is fully parsed: this script runs before the script tags that follow it exist.
    var hereKind = null;
    function here() {
        if (!hereKind) hereKind = pageKind(document);
        return hereKind;
    }
    var KIND_STORE = "softPageKinds";
    var known = {};
    try { known = JSON.parse(sessionStorage.getItem(KIND_STORE) || "{}"); } catch (e) { known = {}; }
    function remember(path, key) {
        known[path] = key;
        try { sessionStorage.setItem(KIND_STORE, JSON.stringify(known)); } catch (e) { /* storage full or off */ }
    }
    if (document.readyState === "loading") {
        document.addEventListener("DOMContentLoaded", function () { remember(window.location.pathname, here().key); });
    } else {
        remember(window.location.pathname, here().key);
    }

    function stateWithScroll() {
        return Object.assign({}, history.state || {}, { soft: true, scroll: window.pageScrollY(), page: currentPage });
    }

    var sidebar = document.querySelector(".sidebar");
    var pending = null;     // {href, controller} of the page on its way
    var leaving = null;     // href of an ordinary page load already started

    function guarded() {
        return !!content.querySelector("form[data-guard-changes], form.event-edit");
    }

    function canSwapTo(url) {
        if (!canSoftLoad || !here().swappable || guarded()) return false;
        var key = known[url.pathname];
        return !key || key === here().key;
    }

    // An ordinary page load under way: a second click on the same link does not start it again.
    function noteLeaving(url) {
        leaving = url.href;
        window.setTimeout(function () { if (leaving === url.href) leaving = null; }, 4000);
    }

    function hardOpen(url, replace) {
        if (leaving === url.href) return;
        noteLeaving(url);
        if (replace) window.location.replace(url.href); else window.location.assign(url.href);
    }

    // The sidebar shows the chosen page as active straight away.
    function markActive(url) {
        if (!sidebar) return;
        sidebar.querySelectorAll("a[href]").forEach(function (a) {
            var on = new URL(a.href, window.location.href).pathname === url.pathname;
            if (!a.classList.contains("sidebar-link") && !a.classList.contains("sidebar-sublink")) return;
            a.classList.toggle("active", on);
            if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
        });
    }

    // The tabs of the page on screen. When Back brings a page as it was left, its sidebar shows that page again, not the
    // one that was clicked there.
    var settled = [];
    function noteSettled() { settled = sidebar ? Array.prototype.slice.call(sidebar.querySelectorAll("a.active")) : []; }
    noteSettled();
    window.addEventListener("pageshow", function (event) {
        leaving = null;
        if (!event.persisted || !sidebar) return;
        sidebar.querySelectorAll("a.sidebar-link, a.sidebar-sublink").forEach(function (a) {
            var on = settled.indexOf(a) !== -1;
            a.classList.toggle("active", on);
            if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
        });
    });

    // The sidebar and top bar of the new page: active item, open group, badges, page title. Elements are updated, not
    // replaced, so their listeners (group toggles, the mobile menu) keep working.
    function syncShell(doc) {
        var newSidebar = doc.querySelector(".sidebar");
        if (sidebar && newSidebar) {
            var olds = sidebar.querySelectorAll("a[href]");
            var news = newSidebar.querySelectorAll("a[href]");
            if (olds.length === news.length) {
                Array.prototype.forEach.call(olds, function (a, i) {
                    var n = news[i];
                    a.className = n.className;
                    if (n.hasAttribute("aria-current")) a.setAttribute("aria-current", n.getAttribute("aria-current"));
                    else a.removeAttribute("aria-current");
                    var badgeOld = a.querySelector(".nav-badge"), badgeNew = n.querySelector(".nav-badge");
                    if (badgeOld && !badgeNew) badgeOld.remove();
                    else if (badgeNew && (!badgeOld || !badgeOld.isEqualNode(badgeNew))) {
                        var copy = document.importNode(badgeNew, true);
                        if (badgeOld) badgeOld.replaceWith(copy); else a.appendChild(copy);
                    }
                });
            }
            var groups = sidebar.querySelectorAll("[data-nav-group]");
            var newGroups = newSidebar.querySelectorAll("[data-nav-group]");
            Array.prototype.forEach.call(groups, function (g, i) {
                var n = newGroups[i];
                if (!n) return;
                g.classList.toggle("is-current", n.classList.contains("is-current"));
                if (n.classList.contains("is-open") && !g.classList.contains("is-open")) {
                    var toggle = g.querySelector(".sidebar-group-toggle");
                    if (toggle) toggle.click();
                }
            });
        }
        [".topbar-page-title", ".topbar-notification", ".topbar-account"].forEach(function (selector) {
            var old = document.querySelector(selector), now = doc.querySelector(selector);
            if (old && now && !old.isEqualNode(now)) {
                if (old.tagName === now.tagName) {
                    Array.prototype.slice.call(old.attributes).forEach(function (at) { old.removeAttribute(at.name); });
                    Array.prototype.forEach.call(now.attributes, function (at) { old.setAttribute(at.name, at.value); });
                    old.replaceChildren.apply(old, Array.prototype.map.call(now.childNodes, function (c) { return document.importNode(c, true); }));
                } else {
                    old.replaceWith(document.importNode(now, true));
                }
            }
        });
        var style = doc.documentElement.getAttribute("style");
        if (style !== null && style !== document.documentElement.getAttribute("style")) {
            document.documentElement.setAttribute("style", style);
        }
    }

    /* The new page's stylesheets, in its order. Missing ones are loaded first without applying (media "not all"),
       so the switch happens in one step with every rule ready; sheets the new page does not use are removed then. */
    function prepareStyles(doc, base) {
        var head = document.head;
        var have = {};
        Array.prototype.forEach.call(head.querySelectorAll("link[rel=stylesheet]"), function (l) { have[l.href] = l; });
        var wanted = Array.prototype.map.call(doc.head.querySelectorAll("link[rel=stylesheet]"), function (l) {
            return { href: new URL(l.getAttribute("href"), base).href, attr: l.getAttribute("href"), media: l.getAttribute("media") };
        });
        // The sheets both pages use must keep their order, or the rules would cascade differently.
        var shared = wanted.filter(function (w) { return have[w.href]; }).map(function (w) { return w.href; });
        var current = Object.keys(have).filter(function (h) { return shared.indexOf(h) !== -1; });
        if (shared.join() !== current.join()) return null;

        var added = [];
        var loads = wanted.map(function (w, i) {
            if (have[w.href]) return Promise.resolve();
            var link = document.createElement("link");
            link.rel = "stylesheet";
            link.setAttribute("href", w.attr);
            link.media = "not all";
            link.setAttribute("data-soft-style", "");
            // Put it after the sheet before it on the new page, so the cascade matches an ordinary load.
            var prev = null;
            for (var j = i - 1; j >= 0 && !prev; j--) prev = have[wanted[j].href] || null;
            for (var k = 0; k < added.length && prev; k++) if (added[k].index === i - 1) prev = added[k].link;
            var anchor = prev ? prev.nextSibling : head.querySelector("link[rel=stylesheet]");
            head.insertBefore(link, anchor);
            have[w.href] = link;
            added.push({ index: i, link: link, media: w.media });
            return new Promise(function (resolve, reject) {
                link.onload = resolve;
                link.onerror = reject;
            });
        });
        return Promise.all(loads).then(function () {
            return function apply() {
                added.forEach(function (a) { if (a.media) a.link.media = a.media; else a.link.removeAttribute("media"); });
                var keep = wanted.map(function (w) { return w.href; });
                Array.prototype.forEach.call(head.querySelectorAll("link[rel=stylesheet]"), function (l) {
                    if (keep.indexOf(l.href) === -1) l.remove();
                });
            };
        }, function (error) {
            added.forEach(function (a) { a.link.remove(); });
            throw error;
        });
    }

    function openPage(url, options) {
        options = options || {};
        if (!canSwapTo(url)) { hardOpen(url, options.mode === "none"); return; }
        if (pending && pending.href === url.href) return;        // already on its way

        liveSearch.stop();
        if (request) request.abort();
        var controller = new AbortController();
        request = controller;
        pending = { href: url.href, controller: controller };
        markActive(url);
        setBusy(true);

        var finished = false;
        fetch(url.href, {
            credentials: "same-origin",
            headers: { "Accept": "text/html", "X-Soft-Navigation": "1" },
            signal: controller.signal
        })
            .then(function (response) {
                var landed = new URL(response.url || url.href);
                var type = response.headers.get("Content-Type") || "";
                if (!response.ok || landed.pathname !== url.pathname || type.indexOf("text/html") === -1) {
                    throw new Error("fallback");
                }
                return response.text();
            })
            .then(function (html) {
                if (request !== controller) return null;
                var doc = new DOMParser().parseFromString(html, "text/html");
                var next = doc.querySelector(".content");
                var kind = pageKind(doc);
                remember(url.pathname, kind.key);
                if (!next || kind.key !== here().key || !kind.swappable) throw new Error("fallback");
                var styles = prepareStyles(doc, url);
                if (!styles) throw new Error("fallback");
                return styles.then(function (applyStyles) { return { doc: doc, next: next, applyStyles: applyStyles }; });
            })
            .then(function (page) {
                if (!page || request !== controller) return;
                finished = true;

                // Leaving: remember where this page was scrolled to, for Back.
                history.replaceState(stateWithScroll(), "", window.location.href);
                history.scrollRestoration = "manual";

                // Everything changes in one step: styles, content, sidebar and top bar.
                page.applyStyles();
                Array.prototype.slice.call(content.attributes).forEach(function (at) { content.removeAttribute(at.name); });
                Array.prototype.forEach.call(page.next.attributes, function (at) { content.setAttribute(at.name, at.value); });
                var fragment = document.createDocumentFragment();
                while (page.next.firstChild) fragment.appendChild(document.adoptNode(page.next.firstChild));
                content.replaceChildren(fragment);
                // The new page settles in (refine.css); the class goes once that short animation is over.
                content.classList.add("page-enter");
                window.clearTimeout(content.enterTimer);
                content.enterTimer = window.setTimeout(function () { content.classList.remove("page-enter"); }, 260);
                syncShell(page.doc);
                noteSettled();
                if (page.doc.title) document.title = page.doc.title;

                currentPage = options.page || Date.now();
                if (options.mode !== "none") history.pushState({ soft: true, scroll: 0, page: currentPage }, "", url.href);
                else history.replaceState(Object.assign({}, history.state, { page: currentPage }), "", url.href);
                window.pageScrollTo(options.scroll || 0);

                window.initPageUI(content);
                initFilterForms(content);
                document.dispatchEvent(new CustomEvent("soft:page", { detail: { url: url.href } }));
            })
            .catch(function (error) {
                if (error && error.name === "AbortError") return;
                if (request !== controller) return;
                if (error && error.message !== "fallback" && window.console) console.warn("Sidebar page swap:", error);
                hardOpen(url, options.mode === "none");
            })
            .finally(function () {
                if (pending && pending.controller === controller) pending = null;
                if (request === controller) { request = null; if (finished || !leaving) setBusy(false); }
            });
    }

    if (sidebar) {
        sidebar.addEventListener("click", function (event) {
            var link = event.target.closest("a[href]");
            if (!link || event.defaultPrevented || event.button !== 0 ||
                event.metaKey || event.ctrlKey || event.shiftKey || event.altKey ||
                (link.target && link.target !== "_self") || link.hasAttribute("download")) return;
            var url = new URL(link.href, window.location.href);
            if (url.origin !== window.location.origin) return;

            if (guarded()) return;   // the unsaved-changes check of the form decides (unsaved_changes.js, unsaved.js)

            // The page already open (with any filters in use) is not loaded again.
            var here = url.pathname === window.location.pathname;
            if (here && !pending) { event.preventDefault(); return; }
            if (here && pending) {
                // Back to the page on screen while another was loading: stop that one.
                event.preventDefault();
                if (request) request.abort();
                request = null;
                pending = null;
                setBusy(false);
                markActive(url);
                return;
            }
            if (leaving === url.href) { event.preventDefault(); return; }   // an ordinary load of it is under way
            if (!canSwapTo(url)) {
                // The browser opens it; a page still on its way must not be swapped in meanwhile.
                if (request) request.abort();
                request = null;
                pending = null;
                noteLeaving(url);
                markActive(url);
                return;
            }

            event.preventDefault();
            openPage(url, { mode: "push" });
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

/* A click while one page still fades into the next (css/motion.css) is not lost: the browser gives it to the fading
   picture, so the fade ends at once and the link or button under the pointer gets the click. */
(function () {
    "use strict";
    if (!document.startViewTransition) return;
    var during = false;
    // A fade that is cut short by a newer click is no error.
    ["pageswap", "pagereveal"].forEach(function (name) {
        window.addEventListener(name, function (event) {
            if (event.viewTransition) [event.viewTransition.ready, event.viewTransition.updateCallbackDone, event.viewTransition.finished].forEach(function (p) { p.catch(function () {}); });
        });
    });
    window.addEventListener("pointerdown", function () {
        var fades = document.getAnimations().filter(function (a) {
            return a.effect && String(a.effect.pseudoElement || "").indexOf("::view-transition") === 0;
        });
        during = fades.length > 0;
        fades.forEach(function (a) { a.finish(); });
    }, true);
    window.addEventListener("click", function (event) {
        if (!during || event.target !== document.documentElement) return;
        during = false;
        if (event.button !== 0 || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
        requestAnimationFrame(function () {
            requestAnimationFrame(function () {
                var under = document.elementFromPoint(event.clientX, event.clientY);
                var control = under && under.closest("a[href], button, summary, input, select, textarea");
                if (!control) return;
                if (control.matches("input, select, textarea")) control.focus();
                control.click();
            });
        });
    }, true);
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

/* The "..." of a long log entry (macros.html log_text): opens the rest of it, and closes it again. */
document.addEventListener("click", function (event) {
    var button = event.target.closest && event.target.closest(".log-more");
    if (!button) return;
    var rest = button.previousElementSibling, open = rest.hidden;
    rest.hidden = !open;
    button.textContent = open ? "Show less" : "\u2026";
    button.setAttribute("aria-expanded", open ? "true" : "false");
    ["aria-label", "title"].forEach(function (name) {
        button.setAttribute(name, open ? "Show less" : "Show the full details");
    });
});
