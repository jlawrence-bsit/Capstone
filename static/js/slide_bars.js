/* Every slide bar (tables, lists, pop-ups, the page): dragged with a mouse, it glides after the hand and is less sensitive.
   The browser's own bar stays and is what is seen: a clear strip lies over it while the mouse is there and does the
   dragging. Touch, the keyboard and the wheel up and down are the browser's; the wheel sideways over a wide table is slower. */
(function () {
    "use strict";

    var EASE = 90;          // ms: how softly it follows (more: softer)
    var WHEEL = 0.5;        // sideways wheel: this part of the browser's distance
    var SHORTEST = 18;      // px: the browser's shortest thumb
    var WIDE = "[data-hscroll-source], .table-wrap, .sheet-wrap, .budget-wrap";
    var still = window.matchMedia("(prefers-reduced-motion: reduce)");

    // ---------------------------------------------------------------- one moving element at a time
    var move = null;  // {el, axis, at, to, last}

    function limit(el, axis) { return axis === "x" ? el.scrollWidth - el.clientWidth : el.scrollHeight - el.clientHeight; }
    function place(el, axis, value) {
        el.scrollTo(axis === "x" ? { left: value, behavior: "instant" } : { top: value, behavior: "instant" });
    }
    function now(el, axis) { return axis === "x" ? el.scrollLeft : el.scrollTop; }

    function glide(el, axis, to) {
        to = Math.max(0, Math.min(limit(el, axis), to));
        if (still.matches) { move = null; place(el, axis, to); return; }
        if (move && move.el === el && move.axis === axis) { move.to = to; return; }
        var running = !!move;
        move = { el: el, axis: axis, at: now(el, axis), to: to, last: performance.now() };
        if (!running) requestAnimationFrame(step);
    }
    function step(time) {
        if (!move) return;
        var passed = Math.max(0, Math.min(50, time - move.last));
        move.last = time;
        move.at += (move.to - move.at) * (1 - Math.exp(-passed / EASE));
        var there = Math.abs(move.to - move.at) < 0.5;
        place(move.el, move.axis, there ? move.to : move.at);
        if (there) move = null; else requestAnimationFrame(step);
    }

    // ---------------------------------------------------------------- the strip over a bar
    var strip = document.createElement("div");
    strip.setAttribute("aria-hidden", "true");
    strip.style.cssText = "position:fixed;z-index:2147483000;margin:0;padding:0;background:transparent;touch-action:none;cursor:default";
    var over = null;  // {bar: the element whose bar it is, el: the one that moves, axis, start, length}
    var drag = null;  // {from, hand, id}

    // The table of a bar pinned to the bottom of the screen (it_assets.js), else the element itself.
    function moved(bar) { return bar.hasAttribute("data-hscroll") ? bar.previousElementSibling || bar : bar; }

    // The bar under the mouse: {bar, axis, box} or null.
    function barAt(el, x, y) {
        if (!el || el.nodeType !== 1 || el === document.documentElement || el === document.body) return null;
        if (el.matches("textarea, input, select")) return null;
        var r = el.getBoundingClientRect(), left = r.left + el.clientLeft, top = r.top + el.clientTop;
        var right = left + el.clientWidth, bottom = top + el.clientHeight;
        var style = getComputedStyle(el);
        var endX = r.right - parseFloat(style.borderRightWidth), endY = r.bottom - parseFloat(style.borderBottomWidth);
        if (limit(el, "y") > 0 && endX - right > 3 && x >= right && x < endX && y >= top && y < bottom)
            return { bar: el, axis: "y", box: [right, top, endX - right, el.clientHeight] };
        if (limit(el, "x") > 0 && endY - bottom > 3 && y >= bottom && y < endY && x >= left && x < right)
            return { bar: el, axis: "x", box: [left, bottom, el.clientWidth, endY - bottom] };
        return null;
    }

    function hide() {
        if (over) over.bar.classList.remove("is-sliding");
        over = drag = null;
        strip.remove();
    }

    document.addEventListener("pointermove", function (event) {
        if (event.pointerType !== "mouse" || drag || event.buttons || event.target === strip) return;
        var found = barAt(event.target, event.clientX, event.clientY);
        if (!found) { if (over) hide(); return; }
        if (over) hide();
        (found.bar.closest("dialog[open]") || document.body).appendChild(strip);
        strip.style.left = strip.style.top = "0px";
        strip.style.width = found.box[2] + "px";
        strip.style.height = found.box[3] + "px";
        var zero = strip.getBoundingClientRect();  // not 0, 0 inside a pop-up that is being moved
        strip.style.left = found.box[0] - zero.left + "px";
        strip.style.top = found.box[1] - zero.top + "px";
        found.bar.classList.add("is-sliding");
        over = { bar: found.bar, el: moved(found.bar), axis: found.axis,
                 start: found.axis === "x" ? found.box[0] : found.box[1], length: found.axis === "x" ? found.box[2] : found.box[3] };
    }, { passive: true });

    strip.addEventListener("pointerdown", function (event) {
        event.stopPropagation();
        if (event.button || !over) return;
        var hand = (over.axis === "x" ? event.clientX : event.clientY) - over.start;
        var most = limit(over.el, over.axis), from = now(over.el, over.axis);
        var shown = over.axis === "x" ? over.el.clientWidth : over.el.clientHeight;
        var thumb = Math.max(SHORTEST, over.length * shown / (shown + most)), thumbAt = (over.length - thumb) * from / (most || 1);
        if (hand < thumbAt || hand > thumbAt + thumb) {  // beside the thumb: nearly a screen that way
            glide(over.el, over.axis, from + (hand < thumbAt ? -0.85 : 0.85) * shown);
            return;
        }
        move = null;
        drag = { from: from, hand: hand };
        strip.setPointerCapture(event.pointerId);
    });
    strip.addEventListener("pointermove", function (event) {
        if (!drag) return;
        // From where it was taken to the end of the bar is from where the table is to its end: less than the browser's, and all of it is reached.
        var by = (over.axis === "x" ? event.clientX : event.clientY) - over.start - drag.hand;
        var most = limit(over.el, over.axis);
        var room = by > 0 ? over.length - drag.hand : drag.hand, way = by > 0 ? most - drag.from : drag.from;
        glide(over.el, over.axis, drag.from + way * Math.max(-1, Math.min(1, by / Math.max(1, room))));
    });
    function drop(event) {
        if (event) event.stopPropagation();
        if (!drag) return;
        drag = null;
        if (!strip.matches(":hover")) hide();
    }
    strip.addEventListener("pointerup", drop);
    strip.addEventListener("lostpointercapture", drop);
    strip.addEventListener("pointerleave", function () { if (!drag) hide(); });
    // A press on a bar is no click on the page: it closes no list and takes no focus.
    ["mousedown", "mouseup", "click", "dblclick"].forEach(function (name) {
        strip.addEventListener(name, function (event) { event.stopPropagation(); event.preventDefault(); });
    });
    strip.addEventListener("wheel", function (event) {  // over the bar the wheel goes on working
        if (!over || drag || event.ctrlKey) return;
        event.preventDefault();
        var sideways = over.axis === "x" && (event.shiftKey || Math.abs(event.deltaX) > Math.abs(event.deltaY));
        var target = over.axis === "y" || sideways ? over.el : null, axis = over.axis;
        if (!target) {  // up and down over a table's bar: the page
            axis = "y";
            for (target = over.bar.parentElement; target && !(limit(target, "y") > 0 && /auto|scroll/.test(getComputedStyle(target).overflowY)); target = target.parentElement);
            target = target || document.scrollingElement;
        }
        push(target, axis, distance(event, target, axis) * (sideways ? WHEEL : 1));
        if (axis !== over.axis) hide();
    }, { passive: false });

    // ---------------------------------------------------------------- the wheel sideways over a wide table
    function distance(event, el, axis) {
        var by = axis === "x" ? event.deltaX || event.deltaY : event.deltaY;
        return by * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? el.clientHeight : 1);
    }
    function push(el, axis, by) {
        var going = move && move.el === el && move.axis === axis;
        glide(el, axis, (going ? move.to : now(el, axis)) + by);
    }
    document.addEventListener("pointerover", function (event) {
        var wide = event.pointerType === "mouse" && event.target.closest && event.target.closest(WIDE);
        if (!wide || wide.dataset.slides) return;
        wide.dataset.slides = "1";
        wide.addEventListener("wheel", function (turn) {
            if (turn.ctrlKey || limit(wide, "x") <= 0) return;
            if (!turn.shiftKey && Math.abs(turn.deltaX) <= Math.abs(turn.deltaY)) return;  // up and down: the page
            turn.preventDefault();
            push(wide, "x", distance(turn, wide, "x") * WHEEL);
        }, { passive: false });
    }, { passive: true });
})();
