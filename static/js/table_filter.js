/* Filters of a table whose rows are all on the page and whose columns depend on an imported file: the newest import,
   one import, the stations of a laboratory. Markup: table_filter() in templates/shared/macros.html, then a table marked
   data-filter-table.
   - The filters come from the table itself: a column gets a dropdown when its values repeat (Clean, Working, Office,
     Shelf Life, ...). A date column gets the calendar of the other lists (date_range.js), a cost its ranges. Descriptions and
     numbers of one item are left to the search box. Another file, with other columns, gets other filters.
   - data-filter-skip on the table names a column that gets no filter; "all": the search box only.
   - A cell can name its value for the filter with data-filter; a field in it counts by what is typed.
   - With table_pager() in the page, the rows that match are shown a page at a time; the search, the filters and the
     counts are always about all the rows.
   - How many rows each choice has follows the other filters. The choices come back when the user returns from a record. */
(function () {
    "use strict";

    var bar = document.querySelector("[data-table-filter]");
    var table = document.querySelector("[data-filter-table]");
    if (!bar || !table || !table.tBodies[0]) return;

    var MOST = 7, MOST_VALUES = 40, LONGEST = 40, BLANK = "(blank)";
    // Columns people look records up by come first when a file has more than MOST that can be filtered.
    var WANTED = /status|condition|issue|working|clean|shelf|office|location|room|building|department|type|brand|categor|date|year|acqui|property number/i;
    var rows = Array.prototype.slice.call(table.tBodies[0].rows);
    var search = bar.querySelector("input[type=search]");
    var clear = bar.querySelector("[data-table-clear]");
    var end = bar.querySelector("[data-table-dates]");  // the filters go before it
    var none = document.querySelector("[data-find-none]");
    var count = document.querySelector("[data-find-count]");
    var columns = [];
    var pager = document.querySelector("[data-table-pager]"), page = 1;
    var sizes = pager && pager.querySelector("[data-table-size]"), usual = sizes ? sizes.value : "";

    function tidy(text) { return (text || "").replace(/\s+/g, " ").trim(); }
    function cellText(row, at) {
        var cell = row.cells[at], field = cell && cell.querySelector("input, textarea");
        if (!cell) return "";
        return tidy(cell.hasAttribute("data-filter") ? cell.getAttribute("data-filter") : field ? field.value : cell.textContent);
    }
    function valueOf(row, at) {
        var text = cellText(row, at);
        return text === "—" || text === "-" ? "" : text;
    }
    // "PERIPHERALS" reads "Peripherals"; short ones (PC, OS) stay.
    function named(header) {
        return header !== header.toUpperCase() ? header : header.replace(/[A-Z]{3,}/g, function (word) {
            return word[0] + word.slice(1).toLowerCase();
        });
    }

    // ---- What a column can be filtered by. Each filter has read(row), the choices a row belongs to, and its options.
    var MONTHS = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
    var RANGES = [[1000, "Below 1,000"], [10000, "1,000 to 9,999"], [50000, "10,000 to 49,999"], [Infinity, "50,000 and above"]];

    function iso(y, m, d) { return y + "-" + String(m).padStart(2, "0") + "-" + String(d).padStart(2, "0"); }
    // The first and the last day meant by 05/01/2025, 2025-05-01, May 1, 2025, May 2025 or 2025, or null.
    function daysOf(text, dayFirst) {
        var found = /\b((?:19|20)\d{2})[-\/.](\d{1,2})(?:[-\/.](\d{1,2}))?\b/.exec(text), y, m = 0, d = 0;
        if (found) { y = +found[1]; m = +found[2]; d = +found[3] || 0; }
        else if ((found = /\b(\d{1,2})[-\/.](\d{1,2})[-\/.]((?:19|20)\d{2})\b/.exec(text))) {
            y = +found[3]; m = +found[dayFirst ? 2 : 1]; d = +found[dayFirst ? 1 : 2];
        } else if ((found = /\b(?:19|20)\d{2}\b/.exec(text))) {
            y = +found[0];
            var word = /\b(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\b/i.exec(text);
            var day = word && /\b(\d{1,2})\b/.exec(text.replace(found[0], " "));
            if (word) m = MONTHS.indexOf(word[1].toLowerCase()) + 1;
            if (day) d = +day[1];
        } else return null;
        if (m > 12 || d > 31) return null;
        return [iso(y, m || 1, d || 1), iso(y, m || 12, d || new Date(y, m || 12, 0).getDate())];
    }
    function byDate(column, filled) {
        var dayFirst = filled.some(function (text) { return /^(1[3-9]|2\d|3[01])[-\/.]\d{1,2}[-\/.]\d{4}/.test(text); });
        var read = filled.map(function (text) { return daysOf(text, dayFirst); }).filter(Boolean);
        if (!read.length || read.length < filled.length * .8 || !bar.querySelector("[data-table-dates]")) return null;
        column.days = read.map(function (days) { return days[1]; }).sort();
        column.read = function (row) { return daysOf(valueOf(row, column.at), dayFirst); };
        return column;
    }

    function amountOf(text) { return /^(?:₱|\$|php|p)?\s*[\d,]+(?:\.\d+)?$/i.test(text) ? parseFloat(text.replace(/[^\d.]/g, "")) : NaN; }
    function byRange(column, filled) {
        function rangeOf(text) {
            var amount = amountOf(text);
            return isNaN(amount) ? "" : RANGES.filter(function (range) { return amount < range[0]; })[0][1];
        }
        var used = filled.map(rangeOf).filter(Boolean);
        if (used.length < filled.length * .8) return null;
        column.options = RANGES.filter(function (range) { return used.indexOf(range[1]) !== -1; }).map(function (range) {
            return { value: range[1], text: range[1] };
        });
        column.read = function (row) { var range = rangeOf(valueOf(row, column.at)); return range ? [range] : []; };
        return column.options.length > 1 ? column : null;
    }

    function byText(column) {
        function read(row) { var text = valueOf(row, column.at); return text ? [text.toLowerCase()] : []; }
        var seen = {}, filled = 0;
        rows.forEach(function (row) {
            var text = valueOf(row, column.at);
            if (text) { filled += 1; seen[text.toLowerCase()] = seen[text.toLowerCase()] || text; }
        });
        var values = Object.keys(seen), n = values.length;
        if (!n || n + (filled < rows.length ? 1 : 0) < 2 || n > MOST_VALUES) return null;
        if (n > 2 && n > filled * .6) return null;                                        // nearly one for each item
        if (values.some(function (text) { return text.length > LONGEST; })) return null;  // sentences
        if (values.every(function (text) { return /^[\d.,\s]+$/.test(text); })) return null;
        column.options = values.sort(function (a, b) {
            return a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
        }).map(function (value) { return { value: value, text: seen[value] }; });
        column.read = read;
        return column;
    }
    var headers = Array.prototype.map.call(table.tHead.rows[0].cells, function (th) {
        if (th.matches(".col-actions, [data-no-filter]")) return "";
        var title = th.cloneNode(true);
        title.querySelectorAll(".col-note").forEach(function (note) { note.remove(); });
        var name = named(tidy(title.textContent));
        return name.toLowerCase() === table.dataset.filterSkip ? "" : name;
    });

    // The filter of one column, or null.
    function readColumn(name, at) {
        var filled = name ? rows.map(function (row) { return valueOf(row, at); }).filter(Boolean) : [];
        if (!filled.length) return null;
        if (/cost|amount|price|value/i.test(name)) {
            var cost = byRange({ at: at, name: name }, filled);
            if (cost) return cost;
        } else if (/date|year|acqui/i.test(name)) {
            var date = byDate({ at: at, name: name }, filled);
            if (date) return date;
        }
        return byText({ at: at, name: name });
    }

    function addOption(select, value, text) {
        var option = document.createElement("option");
        option.value = value;
        option.textContent = text;
        select.appendChild(option);
        return option;
    }
    // The calendar of the other lists, named after the column. It opens on the newest date of the file, and the years of
    // the file are quick choices too.
    function buildDates(column) {
        var root = bar.querySelector("[data-table-dates]").content.querySelector("[data-date-range]").cloneNode(true);
        var today = root.dataset.today, newest = column.days[column.days.length - 1], presets = JSON.parse(root.dataset.presets);
        var years = column.days.map(function (day) { return day.slice(0, 4); }).filter(function (year, i, all) {
            return all.indexOf(year) === i && year < today.slice(0, 4);
        }).reverse().slice(0, 3);
        root.dataset.presets = JSON.stringify(presets.concat(years.map(function (year) {
            return [year, year, null, year + "-01-01", year + "-12-31"];
        })));
        root.dataset.placeholder = column.name;
        root.dataset.open = newest;
        if (newest > today) root.removeAttribute("data-max");  // e.g. the end of a warranty
        root.querySelector("[data-range-label]").textContent = column.name;
        root.querySelector(".range-trigger").setAttribute("aria-label", "Filter by " + column.name);
        root.querySelector(".range-pop").setAttribute("aria-label", column.name);
        root.querySelector("[data-range-clear]").setAttribute("aria-label", "Clear " + column.name);
        bar.insertBefore(root, end);
        column.dates = root;
        column.from = root.querySelector("[data-range-from]");
        column.to = root.querySelector("[data-range-to]");
    }
    function setDates(column, from, to) {
        column.from.value = from;
        column.to.value = to;
        column.dates.dispatchEvent(new Event("range-sync"));
    }
    function inUse(column) { return column.dates ? !!(column.from.value || column.to.value) : !!column.select.value; }

    function build(column) {
        if (column.days) { buildDates(column); return; }
        var select = document.createElement("select");
        select.setAttribute("data-menu", "");
        select.setAttribute("data-prefix", column.name);
        select.setAttribute("aria-label", "Filter by " + column.name);
        addOption(select, "", "All");
        column.options.forEach(function (choice) {
            var option = addOption(select, choice.value, choice.text);
            option.dataset.count = "0";
        });
        if (rows.some(function (row) { return !column.read(row).length; })) addOption(select, BLANK, "Blank").dataset.count = "0";
        bar.insertBefore(select, end);
        column.select = select;
    }

    if (rows.length > 1 && table.dataset.filterSkip !== "all") {
        columns = headers.map(readColumn).filter(Boolean);
        columns = columns.slice().sort(function (a, b) {
            return WANTED.test(b.name) - WANTED.test(a.name) || a.at - b.at;
        }).slice(0, MOST).sort(function (a, b) { return a.at - b.at; });
        columns.forEach(build);
        if (window.enhanceSelectMenus) window.enhanceSelectMenus(bar);
        if (window.initDateRanges) window.initDateRanges(bar);
    }

    // What a row says is read once and kept until something is typed in it, so a long table keeps up with the typing.
    var known = new Map();
    function about(row) {
        var facts = known.get(row);
        if (!facts) {
            var typed = Array.prototype.map.call(row.querySelectorAll("input:not([type=checkbox]), textarea"), function (f) { return f.value; }).join(" ");
            facts = {
                text: tidy(row.textContent + " " + typed).toLowerCase(),
                read: columns.map(function (column) { return column.read(row); })
            };
            known.set(row, facts);
        }
        return facts;
    }
    ["input", "change"].forEach(function (type) {
        table.addEventListener(type, function (event) { known.delete(event.target.closest("tr")); });
    });
    function readOf(row, column) { return about(row).read[columns.indexOf(column)]; }
    function choicesOf(row, column) { var read = readOf(row, column); return read.length ? read : [BLANK]; }
    function fits(row, column) {
        if (!inUse(column)) return true;
        if (column.dates) {
            var days = readOf(row, column);
            return !!days && (!column.from.value || days[1] >= column.from.value) && (!column.to.value || days[0] <= column.to.value);
        }
        return choicesOf(row, column).indexOf(column.select.value) !== -1;
    }
    // Of the rows that match, only those of the page.
    function paginate(found) {
        var size = sizes ? +sizes.value : found.length || 1, pages = Math.max(1, Math.ceil(found.length / size));
        page = Math.min(Math.max(1, page), pages);
        found.forEach(function (row, i) {
            var hide = i < (page - 1) * size || i >= page * size;
            if (row.hidden !== hide) row.hidden = hide;
        });
        pager.hidden = !found.length;
        pager.querySelector(".pager-now").textContent = "Page " + page.toLocaleString("en-US") + " of " + pages.toLocaleString("en-US");
        pager.querySelector("[data-page-step='-1']").disabled = page === 1;
        pager.querySelector("[data-page-step='1']").disabled = page === pages;
    }
    function apply() {
        var wanted = tidy(search.value).toLowerCase(), words = wanted.split(" "), shown = 0, found = [];
        var tally = columns.map(function () { return {}; });
        rows.forEach(function (row) {
            var base = !wanted || words.every(function (word) { return about(row).text.indexOf(word) !== -1; });
            var misses = base ? columns.filter(function (column) { return !fits(row, column); }) : [];
            var hide = !base || misses.length > 0;
            if (!hide) { shown += 1; found.push(row); }
            if (pager ? hide && !row.hidden : row.hidden !== hide) row.hidden = hide;
            if (!base || misses.length > 1) return;
            // A row counts for a dropdown when every other filter lets it through.
            columns.forEach(function (column, i) {
                if (column.dates || (misses.length && misses[0] !== column)) return;
                choicesOf(row, column).forEach(function (value) { tally[i][value] = (tally[i][value] || 0) + 1; });
            });
        });
        if (pager) paginate(found);
        columns.forEach(function (column, i) {
            if (column.dates) return;
            Array.prototype.forEach.call(column.select.options, function (option) {
                if (option.value) option.dataset.count = String(tally[i][option.value] || 0);
            });
            column.select.dispatchEvent(new Event("menu-sync"));
        });

        var used = !!wanted || columns.some(inUse);
        clear.hidden = !used;
        // Nothing found: the message takes the place of the table and of its count.
        if (none) none.hidden = shown > 0;
        table.closest(".table-wrap").hidden = shown === 0;
        if (count) {
            var noun = count.dataset.noun + (rows.length === 1 ? "" : "s");
            count.hidden = !used && count.hasAttribute("data-only-filtered");
            count.textContent = (used ? shown.toLocaleString("en-US") + " of " : "") + rows.length.toLocaleString("en-US") + " " + noun;
            var line = count.closest(".asset-total");
            if (line !== count) line.hidden = shown === 0;
            else if (!shown) count.hidden = true;
            else if (!count.hasAttribute("data-only-filtered")) count.hidden = false;
        }
        remember(used);
    }

    /* Opening a record of the list and coming back keeps the filters; opening the page afresh starts without any. */
    var STORE = "table-filter:" + window.location.pathname;
    function remember(used) {
        try {
            if (!used && page === 1 && (!sizes || sizes.value === usual)) { sessionStorage.removeItem(STORE); return; }
            var state = { q: search.value, picks: {}, page: page, size: sizes ? sizes.value : "" };
            columns.forEach(function (column) {
                if (inUse(column)) state.picks[column.name] = column.dates ? [column.from.value, column.to.value] : column.select.value;
            });
            sessionStorage.setItem(STORE, JSON.stringify(state));
        } catch (e) { /* storage off: nothing is kept */ }
    }
    function restore() {
        var from = "", state = null, move = window.performance && performance.getEntriesByType("navigation")[0];
        try {
            from = document.referrer ? new URL(document.referrer).pathname : "";
            if (/\/it-assets\/\d+|\/laboratories\/stations\/\d+/.test(from) || (move && move.type !== "navigate")) {
                state = JSON.parse(sessionStorage.getItem(STORE) || "null");
            }
        } catch (e) { state = null; }
        if (!state) return;
        search.value = state.q || "";
        page = state.page || 1;
        if (sizes && state.size) { sizes.value = state.size; sizes.dispatchEvent(new Event("menu-sync")); }
        columns.forEach(function (column) {
            var value = (state.picks || {})[column.name];
            if (column.dates) { if (Array.isArray(value)) setDates(column, value[0], value[1]); return; }
            if (value && Array.prototype.some.call(column.select.options, function (o) { return o.value === value; })) column.select.value = value;
        });
    }

    // The bar can stand inside a form (Edit Laboratory): choosing a filter is not a change to save.
    ["input", "change"].forEach(function (type) {
        bar.addEventListener(type, function (event) { event.stopPropagation(); page = 1; apply(); });
    });
    search.addEventListener("keydown", function (event) { if (event.key === "Enter") event.preventDefault(); });
    clear.addEventListener("click", function () {
        search.value = "";
        columns.forEach(function (column) { if (column.dates) setDates(column, "", ""); else column.select.value = ""; });
        page = 1;
        apply();
        search.focus();
    });
    if (pager) {
        pager.addEventListener("click", function (event) {
            var step = event.target.closest("[data-page-step]");
            if (!step) return;
            page += +step.getAttribute("data-page-step");
            apply();
            if (bar.getBoundingClientRect().top < 0) bar.scrollIntoView({ block: "center" });  // the first rows of the new page
        });
        pager.addEventListener("change", function () { page = 1; apply(); });
    }

    restore();
    apply();
})();
