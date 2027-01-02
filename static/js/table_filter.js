/* Filters of a table whose rows are all on the page and whose columns depend on an imported file: the newest import,
   one import, the stations of a laboratory. Markup: table_filter() in templates/shared/macros.html, then a table marked
   data-filter-table.
   - The filters come from the table itself: a column gets a dropdown when its values repeat (Clean, Working, Office,
     Serviceable Life, ...). A date column gets the calendar of the other lists (date_range.js), a cost its ranges. Descriptions and
     numbers of one item are left to the search box. Another file, with other columns, gets other filters.
   - data-filter-facts on the table names filters whose value is not in a column: {"type": "Type"} reads data-fact-type of
     each row. A column of the same name takes its place.
   - data-more on a row holds what the search also finds: the columns of the file that the table does not show.
   - A search is first looked for as it is typed ("Laboratory 1"); when no row has it, the rows with at least one of its words are
     shown, those with more of them first (services/shared/search.py does the same for the other lists).
   - data-filter-skip on the table names a column that gets no filter; "all": the search box only.
   - A cell can name its value for the filter with data-filter; a field in it counts by what is typed.
   - table_pages.js shows the rows that match 25 at a time; the search, the filters and the counts are always about all
     the rows.
   - How many rows each choice has follows the other filters. The choices come back when the user returns from a record. */
(function () {
    "use strict";

    var bar = document.querySelector("[data-table-filter]");
    var table = document.querySelector("[data-filter-table]");
    if (!bar || !table || !table.tBodies[0]) return;

    var MOST = 8, MOST_VALUES = 40, LONGEST = 40, BLANK = "(blank)";
    // Columns people look records up by come first when a file has more than MOST that can be filtered.
    var WANTED = /status|condition|issue|working|clean|shelf|serviceable|cost|person|office|location|room|building|department|type|brand|categor|date|year|acqui|property number/i;
    var rows = Array.prototype.slice.call(table.tBodies[0].rows);
    var search = bar.querySelector("input[type=search]");
    var clear = bar.querySelector("[data-table-clear]");
    var end = bar.querySelector("[data-table-dates]");  // the filters go before it
    var none = document.querySelector("[data-find-none]");
    var count = document.querySelector("[data-find-count]");
    var columns = [];

    function tidy(text) { return (text || "").replace(/\s+/g, " ").trim(); }
    function cellText(row, at) {
        if (typeof at === "string") return tidy(row.getAttribute("data-fact-" + at));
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
    var MOST_RANGES = 6;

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
    /* The ranges of these amounts, [[from, below, words]]: they start and end where the amounts do, rounded (51,450 to 298,283 is
       50,000 to 300,000), and break at round amounts between. Ranges without any amount are left out; when there are too many,
       there are fewer breaks. */
    function rangesOf(amounts) {
        function unit(n) { return n < 1 ? 1 : Math.pow(10, Math.floor(Math.log10(n))); }
        function says(n) { return n.toLocaleString("en-US"); }
        var least = Math.min.apply(null, amounts), most = Math.max.apply(null, amounts), fine = Math.max(1, unit(most) / 10);
        var top = Math.ceil(most / fine) * fine, bottom = Math.floor(least / unit(least)) * unit(least), ranges = [];
        [[1, 2, 5], [1, 5], [1]].some(function (steps, last) {
            var breaks = [bottom];
            for (var ten = unit(bottom); ten < top; ten *= 10) {
                steps.forEach(function (step) { if (step * ten > bottom && step * ten < most) breaks.push(step * ten); });
            }
            ranges = breaks.map(function (from, i) {
                var end = i === breaks.length - 1, below = end ? Infinity : breaks[i + 1], to = end ? top : below - 1;
                return [from, below, to > from ? says(from) + " to " + says(to) : says(from)];
            }).filter(function (range) { return amounts.some(function (n) { return n >= range[0] && n < range[1]; }); });
            return ranges.length <= MOST_RANGES || last === 2;
        });
        return ranges;
    }
    function byRange(column, filled) {
        var amounts = filled.map(amountOf).filter(function (n) { return !isNaN(n); });
        if (!amounts.length || amounts.length < filled.length * .8) return null;
        var ranges = rangesOf(amounts);
        function rangeOf(text) {
            var amount = amountOf(text), found = ranges.filter(function (range) { return amount >= range[0] && amount < range[1]; })[0];
            return found ? found[2] : "";
        }
        column.options = ranges.map(function (range) {
            return { value: range[2], text: range[2] };
        });
        column.read = function (row) { var range = rangeOf(valueOf(row, column.at)); return range ? [range] : []; };
        return column.options.length > 1 ? column : null;
    }

    // One person written with and without the middle initial (ANA CRUZ, Ana M. Cruz) is one choice, unless two initials are used.
    function samePerson(texts) {
        var initials = {}, bare = function (text) { return tidy(text.toLowerCase().replace(/(^|\s)[a-z]\.?(?=\s)/g, " ")); };
        texts.forEach(function (text) {
            var found = (text.toLowerCase().match(/(?:^|\s)[a-z](?=\.?\s)/g) || []).join("").replace(/\s/g, ""), key = bare(text);
            initials[key] = initials[key] || {};
            if (found) initials[key][found] = true;
        });
        return function (text) { var key = bare(text); return Object.keys(initials[key] || {}).length < 2 ? key : text.toLowerCase(); };
    }
    var CODE = /^(?=.*\d)(?=.*[-\/.])[\w\/.-]+$/;  // F-16-00003

    function byText(column) {
        var texts = rows.map(function (row) { return valueOf(row, column.at); }).filter(Boolean);
        var keyOf = /person|assigned|custodian|officer|employee/i.test(column.name) ? samePerson(texts) : function (text) { return text.toLowerCase(); };
        function read(row) { var text = valueOf(row, column.at); return text ? [keyOf(text)] : []; }
        var seen = {}, filled = texts.length;
        texts.forEach(function (text) {
            var key = keyOf(text);
            if (!seen[key] || text.length > seen[key].length) seen[key] = text;  // the fullest way it is written
        });
        var values = Object.keys(seen), n = values.length;
        if (!n || n + (filled < rows.length ? 1 : 0) < 2 || n > MOST_VALUES) return null;
        if (n > 2 && n > filled * .6) return null;                                        // nearly one for each item
        if (n === filled && texts.every(function (text) { return CODE.test(text); })) return null;  // codes of single items
        if (values.some(function (text) { return text.length > LONGEST; })) return null;  // sentences
        if (values.every(function (text) { return /^[\d.,\s]+$/.test(text); })) return null;
        // The serviceable life goes from the most urgent: passed, less than a year, then the years left.
        var urgency = [/^beyond/, /^less than/, /\bleft$/];
        function turn(value) {
            var i = urgency.findIndex(function (test) { return test.test(value); });
            return column.name !== "Serviceable Life" ? 0 : i < 0 ? urgency.length : i;
        }
        var lab = /^(computer |com )?lab(oratory)?\b/;  // the laboratories first, then the other places
        column.options = values.sort(function (a, b) {
            return turn(a) - turn(b) || lab.test(b) - lab.test(a) || a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
        }).map(function (value) { return { value: value, text: seen[value] }; });
        column.read = read;
        return column;
    }
    var headers = Array.prototype.map.call(table.tHead.rows[0].cells, function (th) {
        if (th.matches(".col-actions, [data-no-filter]")) return "";
        var title = th.cloneNode(true);
        var name = named(tidy(title.textContent));
        return name.toLowerCase() === table.dataset.filterSkip ? "" : name;
    });

    // The filter of one column, or null.
    function readColumn(name, at) {
        if (/cost/i.test(name)) name = name.split("/")[0].trim();  // Acquisition Cost/ Unit Value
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
        }).reverse().slice(0, 8);
        // What was acquired is looked up by its year, not by "Yesterday" or "Last 7 days".
        if (/acqui|purchas/i.test(column.name)) presets = presets.filter(function (choice) { return /year/i.test(choice[1]); });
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
    function picks(column) {
        return Array.prototype.filter.call(column.select.options, function (o) { return o.selected && o.value; }).map(function (o) { return o.value; });
    }
    function inUse(column) { return column.dates ? !!(column.from.value || column.to.value) : picks(column).length > 0; }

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
        // A fact that a row does not have does not apply to it (the serviceable life of a printer): no Blank choice.
        if (typeof column.at !== "string" && rows.some(function (row) { return !column.read(row).length; })) addOption(select, BLANK, "Blank").dataset.count = "0";
        if (select.options.length > 2) select.setAttribute("data-many", "");
        bar.insertBefore(select, end);
        column.select = select;
    }

    if (rows.length > 1 && table.dataset.filterSkip !== "all") {
        var facts = JSON.parse(table.dataset.filterFacts || "{}"), own = {};
        columns = headers.map(readColumn).filter(Boolean);
        columns.forEach(function (column) { own[column.name.toLowerCase()] = true; });
        var more = Object.keys(facts).filter(function (key) { return !own[facts[key].toLowerCase()]; }).map(function (key) {
            return byText({ at: key, name: facts[key] });
        }).filter(Boolean);
        columns = columns.sort(function (a, b) {
            return WANTED.test(b.name) - WANTED.test(a.name) || a.at - b.at;
        }).slice(0, MOST - more.length).sort(function (a, b) { return a.at - b.at; });
        // The kind of item first, the others that are in no column last.
        columns = more.filter(function (column) { return column.at === "type"; }).concat(
            columns, more.filter(function (column) { return column.at !== "type"; }));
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
                text: tidy(Array.prototype.map.call(row.cells, function (cell) { return cell.textContent; })
                    .concat(row.getAttribute("data-fact-type") || "", row.getAttribute("data-more") || "", typed).join(" ")).toLowerCase(),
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
        var wanted = picks(column);
        return choicesOf(row, column).some(function (value) { return wanted.indexOf(value) !== -1; });
    }
    // Whether a row has what is searched: as it is typed when a row has it so ("Laboratory 1", not "Laboratory 10"), else at least one of
    // the words: how many of them it has, or 0. Little words, single characters and numbers of one or two digits (whole numbers) are in
    // nearly every row: they only bring the better rows to the top.
    function whole(word) {
        return new RegExp("(^|[^a-z0-9])" + word.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![a-z0-9]|\\.\\d)");
    }
    var LITTLE = /^(a|an|and|at|for|in|of|on|or|the|to|with|.|\d\d)$/;
    function finder(wanted) {
        var words = wanted.split(" ");
        if (words.length > 1) {
            var exact = whole(wanted);
            if (/\d$/.test(wanted) && rows.some(function (row) { return exact.test(about(row).text); })) {
                return function (text) { return exact.test(text) ? 1 : 0; };
            }
            if (rows.some(function (row) { return about(row).text.indexOf(wanted) !== -1; })) {
                return function (text) { return text.indexOf(wanted) !== -1 ? 1 : 0; };
            }
        }
        var telling = words.map(function (word) { return !LITTLE.test(word); });
        if (telling.indexOf(true) === -1) telling = words.map(function () { return true; });
        var tests = words.map(function (word) {
            var number = words.length > 1 && /^\d{1,2}$/.test(word) && whole(word);
            return number ? function (text) { return number.test(text); } : function (text) { return text.indexOf(word) !== -1; };
        });
        return function (text) {
            var has = tests.map(function (test) { return test(text); });
            return has.some(function (yes, i) { return yes && telling[i]; }) ? has.filter(Boolean).length : 0;
        };
    }
    // The rows in this order. A table with headings between its rows (a file as it is) stays as it is.
    var body = table.tBodies[0], order = rows;
    var fixed = rows.some(function (row) { return Array.prototype.some.call(row.cells, function (cell) { return cell.colSpan > 1; }); });
    function arrange(wanted) {
        if (fixed || wanted.every(function (row, i) { return row === order[i]; })) return;
        order = wanted;
        var all = document.createDocumentFragment();
        order.forEach(function (row) { all.appendChild(row); });
        body.appendChild(all);
    }
    function apply() {
        var wanted = tidy(search.value).toLowerCase(), found = finder(wanted), shown = 0;
        var tally = columns.map(function () { return {}; }), scores = new Map();
        rows.forEach(function (row) {
            var base = wanted ? found(about(row).text) : 1;
            scores.set(row, base);
            var misses = base ? columns.filter(function (column) { return !fits(row, column); }) : [];
            var hide = !base || misses.length > 0;
            if (!hide) shown += 1;
            if (row.hidden !== hide) row.hidden = hide;
            if (!base || misses.length > 1) return;
            // A row counts for a dropdown when every other filter lets it through.
            columns.forEach(function (column, i) {
                if (column.dates || (misses.length && misses[0] !== column)) return;
                choicesOf(row, column).forEach(function (value) { tally[i][value] = (tally[i][value] || 0) + 1; });
            });
        });
        arrange(rows.slice().sort(function (a, b) { return scores.get(b) - scores.get(a); }));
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
        if (window.tablePages) window.tablePages.refresh(table);
        remember();
    }

    /* Opening a record of the list and coming back keeps the filters; opening the page afresh starts without any. */
    var STORE = "table-filter:" + window.location.pathname;
    function remember() {
        var page = window.tablePages ? window.tablePages.current(table) : 1;
        try {
            if (clear.hidden && page === 1) { sessionStorage.removeItem(STORE); return; }
            var state = { q: search.value, picks: {}, page: page };
            columns.forEach(function (column) {
                if (inUse(column)) state.picks[column.name] = column.dates ? [column.from.value, column.to.value] : picks(column);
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
        columns.forEach(function (column) {
            var value = (state.picks || {})[column.name];
            if (column.dates) { if (Array.isArray(value)) setDates(column, value[0], value[1]); return; }
            var kept = [].concat(value || []);
            if (kept.length) Array.prototype.forEach.call(column.select.options, function (o) { o.selected = kept.indexOf(o.value) !== -1; });
        });
        return state.page;
    }

    // The bar can stand inside a form (Edit Laboratory): choosing a filter is not a change to save.
    ["input", "change"].forEach(function (type) {
        bar.addEventListener(type, function (event) { event.stopPropagation(); apply(); });
    });
    search.addEventListener("keydown", function (event) { if (event.key === "Enter") event.preventDefault(); });
    clear.addEventListener("click", function () {
        search.value = "";
        columns.forEach(function (column) { if (column.dates) setDates(column, "", ""); else column.select.value = ""; });
        apply();
        search.focus();
    });

    var opened = restore();
    apply();
    if (opened > 1 && window.tablePages) window.tablePages.go(table, opened);
    table.addEventListener("page-change", remember);
})();
