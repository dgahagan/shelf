// Why the server refused a press in the bulk bar, or null when it did not.
async function bulkRefusal(resp) {
    // An expired session is a 303 that fetch follows to the sign-in page's 200, so
    // `redirected` is tested before `ok`.
    if (resp.redirected || resp.status === 401) {
        return {stop: 'signed-out', cause: t('You are signed out. Sign in and try again.')};
    }
    if (resp.status === 403) return {stop: 'refused', cause: t('Shelf did not allow it.')};
    if (resp.status === 409) {
        // This page was drawn for another person or library.
        var refusal = await resp.json().catch(function () { return null; });
        return {stop: 'elsewhere', cause: (refusal && refusal.message) || drawnForAnotherText()};
    }
    if (resp.status === 429) {
        return {stop: 'rate', cause: t('Too many requests — try again in {n} s')
            .replace('{n}', String(Number(resp.headers.get('Retry-After')) || 1))};
    }
    return null;
}

// The answer to a bulk edit: the server's own fields, or a sentence in `message`. A
// refusal and a server error can be plain text or a page, so the JSON is only tried.
async function bulkAnswer(resp, failed) {
    var data = await resp.clone().json().catch(function () { return null; });
    if (data && (data.ok || data.message)) return data;
    var refused = await bulkRefusal(resp);
    return {ok: false, message: refused ? failed + ': ' + refused.cause : failureSentence()};
}

function browsePage() {
    // The message of a Move to Trash that was refused because the page was drawn for
    // another person or library. A repeat of that refusal renews it. showToast does
    // not, because the counts stand before the sentence.
    var trashRefused = null;
    // The message that says what a bulk edit left alone. It stays until somebody closes
    // it, or presses Apply again.
    var leftAlone = null;
    function showFlash(flash) {
        var toast = showToast(flash.message, flash.type, '', false, flash.stays);
        if (flash.stays) leftAlone = toast;
    }
    // A remove or clear button that was pressed, until its answer is here: see keepFocus.
    var pressed = null;
    var countTimer = null;
    function say(text) {
        if (window.shelfAnnounce) window.shelfAnnounce(text);   // absent on an older page
    }
    return {
        selectMode: false,
        selectedIds: [],
        // True while a bulk action is out. Each one reloads the page when it
        // succeeds, so a second would be cut off, or lose its selection.
        bulkBusy: false,
        // Raised when the cards under #item-grid change, so that selectedLabel
        // is worked out again.
        gridVersion: 0,
        showSelectTip: false,
        bulkLocationVal: '',
        bulkTypeVal: '',
        bulkStatusVal: '',
        bulkWishlistVal: '',
        bulkSeriesVal: '',
        bulkLanguageVal: '',
        bulkDiscFormatVal: '',
        bulkTagVal: '',
        bulkVisibilityVal: '',
        bulkDigitizationVal: '',
        bulkLenderVal: '',
        bulkBorrowedDueVal: '',
        bulkNotOwnedVal: false,
        filterPills: [],
        viewMode: localStorage.getItem('shelf-view') || 'grid',
        // viewMode is the only thing that decides whether the list view
        // exists at all; visibleCols only decides which cells of an existing
        // list are shown. Keep that distinction straight -- it is easy to
        // gate the wrong behaviour on the wrong flag.
        visibleCols: {},
        columnsOpen: false,
        savedOpen: false,
        bulkOpen: false,
        filtersOpen: false,
        // Bound (x-model) to BOTH the mobile and desktop search inputs, which
        // share name="q". Keeping them in lockstep is what stops hx-include
        // from sending "q=typed&q=" — Starlette's QueryParams.get() returns the
        // LAST duplicate, so an empty second input used to wipe the search.
        searchQuery: '',
        searching: false,
        // Clear all was pressed and no sort picked since. updateUrl() stores it
        // with the filter set, for a reload, Back and the way back to Browse.
        sortCleared: false,

        // Getters: an Alpine CSP expression can't call t().
        get selectedLabel() {
            var rest = this.countNotInList();
            var message = rest ? t('{count} selected, {rest} not in the list') : t('{count} selected');
            return message.replace('{count}', this.selectedIds.length).replace('{rest}', rest);
        },
        get selectModeLabel() { return this.selectMode ? t('Done') : t('Select'); },

        init() {
            // Must run before anything else touches the DOM. visibleCols needs
            // a key for EVERY registered column before Alpine's first render:
            // a missing key makes visibleCols.foo evaluate undefined (renders
            // the column hidden -- wrong, but silent), while a missing object
            // throws on every row, because the Alpine CSP build's evaluator
            // dereferences a member on something that is == null.
            // loadColumns() always returns a complete object, so it must run
            // first rather than being populated lazily.
            this.visibleCols = this.loadColumns();
            this.searchQuery = this.$el.dataset.initialQuery || '';
            // Before the restores below, which may search.
            this.dropLateReplies();
            // Returning to a bare /browse re-applies the last filter set.
            // Falls through to the sort-only restore when there's nothing stored
            // (sessionStorage is per-tab, so a new tab always lands here).
            this.searching = !!this.searchQuery.trim();
            this.sortCleared = this.wasSortCleared();
            if (!this.restoreFilters()) this.restoreSort();
            this.syncFilters();
            // Capture before htmx serializes either type control. Explicitly
            // choosing one transport replaces the other; URLs containing both
            // are refused server-side rather than silently repaired.
            this._exclusiveFilterHandler = (event) => {
                var other = event.target.dataset ? event.target.dataset.clearsFilter : '';
                if (other) this.setControlValue(other, '');
            };
            document.addEventListener('change', this._exclusiveFilterHandler, true);
            // Sync filter pills and URL after every HTMX swap.
            // afterSwap, not afterSettle: htmx fires afterSettle on a 20ms
            // timer, so navigating away right after changing a filter cancels
            // it and the querystring never reaches sessionStorage — which
            // would silently defeat restoreFilters(). afterSwap fires on the
            // same elements, the same number of times, but synchronously.
            document.body.addEventListener('htmx:afterSwap', (event) => {
                // The Saved searches panel changes no filter.
                if (event.detail.target && event.detail.target.id === 'saved-searches') return;
                // The random pick answers 204, which htmx 2.0.4 does not swap, so
                // this does not run today. It stops a future reply body from
                // rewriting the address and dropping an explicit sort (G247).
                if (event.detail.target && event.detail.target.id === 'browse-random') return;
                // Nor does the header's notice bell.
                if (event.detail.target && event.detail.target.id === 'notice-bell-list') return;
                // htmx does not re-process the filter selects swapped in via
                // hx-swap-oob — their change triggers die with the replaced
                // node, so every dropdown change after the first would
                // silently do nothing. Re-process any filter control htmx
                // doesn't know about (guarded, so live controls are
                // untouched).
                this.filterNames().forEach(function(name) {
                    document.querySelectorAll('[name="' + name + '"]').forEach(function(el) {
                        if (!el['htmx-internal-data']) htmx.process(el);
                    });
                });
                this.syncFilters();
                this.updateUrl();
                this.keepFocus();
                this.sayCount(event.detail);
            });
            // The pick leaves the page, so Back must land on the values it sent.
            // A click inside the search's 300 ms debounce would otherwise leave
            // the history entry on the previous address.
            document.body.addEventListener('htmx:beforeRequest', (event) => {
                if (event.detail.elt && event.detail.elt.id === 'browse-random') this.updateUrl();
            });
            // Persist sort preference on change
            document.querySelector('[name="sort"]')?.addEventListener('change', (e) => {
                this.sortCleared = false;
                // "Best match" belongs to one search, so the device's own sort stays.
                if (e.target.value !== 'best') localStorage.setItem('shelf-sort', e.target.value);
            });
            // $nextTick: the bar is a child, so its x-ref does not exist yet.
            this.$nextTick(() => this.keepToastsAboveBulkBar());
            var flash = this.takeBulkFlash();
            if (flash) {
                showFlash(flash);
                // The items of a bulk edit, or those bulkDelete could not move, come
                // back selected. Not for somebody else: another person may have signed
                // in, or the library changed, before this page was drawn.
                if (flash.owner && flash.owner === window.shelfPageOwner()
                        && Array.isArray(flash.ids) && flash.ids.length) {
                    this.selectMode = true;
                    this.selectedIds = flash.ids;
                    // Typed once, and needed again for what was left alone.
                    this.bulkLenderVal = flash.lender || '';
                    this.bulkBorrowedDueVal = flash.due || '';
                }
            }
            // Show keyboard shortcut hint on first visit, to keyboards only. The
            // flag is written when the hint shows, not before: a page left inside
            // the delay keeps the hint for the next visit. It is read again in the
            // timer so a second tab opened meanwhile does not show it twice. It is
            // not written where the media check fails, so a tablet that later gets
            // a mouse still sees the hint once.
            if (window.matchMedia && window.matchMedia('(hover: hover) and (pointer: fine)').matches
                    && !localStorage.getItem('shelf-shortcuts-seen')) {
                setTimeout(function() {
                    if (localStorage.getItem('shelf-shortcuts-seen')) return;
                    localStorage.setItem('shelf-shortcuts-seen', '1');
                    showToast(t('Press ? for keyboard shortcuts'), 'info');
                }, 1500);
            }
            // Browse-page keyboard shortcuts
            this._keyHandler = (e) => this.handleKey(e);
            document.addEventListener('keydown', this._keyHandler);
            this.watchGridForHtmx();
            // Every way to empty the selection ends here. Without the reset, the
            // next first tap would open the panel by itself, over the next card.
            this.$watch('selectedIds', (ids) => { if (!ids.length) this.bulkOpen = false; });
        },

        // The controls cancel each other's searches (hx-sync on each one), so
        // a late reply from one of them cannot arrive. This is for the
        // searches no control owns: runSearch uses htmx.ajax, which has no
        // element to sync on. A reply also replaces the filter selects, so a
        // late one would put back a choice the user has since changed. Only
        // the reply to the newest request may swap. That request is kept after
        // it completes, since an older one can still arrive. Load-more targets
        // itself, so neither listener sees it.
        dropLateReplies() {
            var newest = null;
            var forResults = function(event) {
                return !!event.detail.target && event.detail.target.id === 'item-grid';
            };
            this._searchSentHandler = function(event) {
                if (forResults(event)) newest = event.detail.xhr;
            };
            this._searchReplyHandler = function(event) {
                if (forResults(event) && event.detail.xhr !== newest) event.preventDefault();
            };
            document.addEventListener('htmx:beforeSend', this._searchSentHandler);
            document.addEventListener('htmx:beforeSwap', this._searchReplyHandler);
        },

        // How many items a search or filter found, for a screen reader. Said once the
        // typing has stopped (followSearch ends the wait). A search that the page sent
        // itself, to restore the last filters, has no event, and Grid/List is no search.
        sayCount(detail) {
            var by = detail.target && detail.target.id === 'item-grid' && detail.requestConfig
                && detail.requestConfig.triggeringEvent;
            if (!by || by.detail === 'view') return;
            clearTimeout(countTimer);
            countTimer = setTimeout(function() {
                var shown = document.getElementById('collection-count');
                var count = shown ? shown.textContent.replace(/\D/g, '') : '';
                var none = document.querySelector('#item-grid [data-testid="empty-state"] p');
                if (count === '0' && none) say(none.textContent);
                else if (count) say((count === '1' ? t('{count} item') : t('{count} items')).replace('{count}', count));
            }, 700);
        },

        // The button that removes a filter goes away with it. The focus then goes to the
        // next pill, or to the search field. After a mouse or a finger it goes to the row
        // of pills (shelfGiveFocus, app.js), and never to the field, which would open the
        // keyboard.
        rememberPress(event, name) {
            if (!event) return;
            var at = this.filterPills.findIndex(function(pill) { return pill.name === name; });
            pressed = {button: event.currentTarget, name: name, at: Math.max(at, 0), byKey: event.detail === 0};
        },

        keepFocus() {
            var was = pressed;
            pressed = null;
            if (!was) return;
            this.$nextTick(function() {
                var now = document.activeElement;
                // Somebody has moved on in the meantime.
                if (now && now !== document.body && now !== was.button) return;
                var pills = Array.from(document.querySelectorAll('[data-remove-filter]'));
                if (pills.some(function(el) { return el.dataset.removeFilter === was.name; })) return;
                var next = pills[Math.min(was.at, pills.length - 1)];
                if (!next && was.byKey) {
                    next = Array.from(document.querySelectorAll('[data-testid="search-input"]'))
                        .find(function(el) { return el.getClientRects().length; });
                }
                if (next && window.shelfGiveFocus) window.shelfGiveFocus(next, was.byKey);
            });
        },

        // Selected items with no card or row in the list: a filter hides them, or
        // their batch is not loaded yet. Read from the DOM, which is not reactive,
        // so gridVersion says when to look again.
        countNotInList() {
            void this.gridVersion;
            var shown = new Set();
            document.querySelectorAll('#item-grid [data-item-id]').forEach(function(el) {
                shown.add(Number(el.dataset.itemId));
            });
            return this.selectedIds.filter(function(id) { return !shown.has(id); }).length;
        },

        // Both branches of item_grid.html live inside <template x-if="viewMode
        // === ...">. Alpine clones that content into the DOM at runtime, and
        // htmx does not observe DOM mutations — it only wires elements it swaps
        // itself or that htmx.process() is called on. Without this, the
        // load-more sentinel's hx-trigger="revealed" is never registered and
        // infinite scroll silently does nothing, in EITHER view.
        // The same observer tells selectedLabel that the cards changed: it sees
        // swaps, further batches and the grid/list switch, each after Alpine has
        // cloned the cards, which an htmx event would come before.
        watchGridForHtmx() {
            var grid = document.getElementById('item-grid');
            if (!grid || !window.MutationObserver) return;
            var self = this;
            var observer = new MutationObserver(function(records) {
                self.gridVersion++;
                records.forEach(function(rec) {
                    rec.addedNodes.forEach(function(node) {
                        // ELEMENT_NODE only; htmx.process ignores text nodes.
                        // Re-processing an already-wired element is a no-op for
                        // htmx, so overlapping mutations are safe.
                        if (node.nodeType === 1) htmx.process(node);
                    });
                });
            });
            observer.observe(grid, {childList: true, subtree: true});
            this._gridObserver = observer;
        },

        // While the bulk bar is on screen, messages show above it: its fields are
        // still needed when the message of the last edit is up. The bar is higher
        // or lower with its panel, its wrapping row and the length of a short list,
        // so its place is measured. With no bar, the class in base.html decides.
        keepToastsAboveBulkBar() {
            var bar = this.$refs.bulkBar;
            var toasts = document.getElementById('toast-container');
            if (!bar || !toasts || !window.ResizeObserver) return;
            var place = function() {
                var box = bar.getBoundingClientRect();
                toasts.style.bottom = box.height ? Math.max(window.innerHeight - box.top + 8, 16) + 'px' : '';
            };
            // The bar's own size, hidden included, and the list that pushes it down.
            this._barObserver = new ResizeObserver(place);
            this._barObserver.observe(bar);
            this._barObserver.observe(this.$root);
            window.addEventListener('resize', place);
            this._placeToasts = place;
        },

        destroy() {
            if (this._barObserver) this._barObserver.disconnect();
            if (this._placeToasts) window.removeEventListener('resize', this._placeToasts);
            if (this._exclusiveFilterHandler) document.removeEventListener('change', this._exclusiveFilterHandler, true);
            if (this._searchSentHandler) document.removeEventListener('htmx:beforeSend', this._searchSentHandler);
            if (this._searchReplyHandler) document.removeEventListener('htmx:beforeSwap', this._searchReplyHandler);
            if (this._keyHandler) document.removeEventListener('keydown', this._keyHandler);
            if (this._gridObserver) this._gridObserver.disconnect();
        },

        handleKey(e) {
            // app.js listens first, and cancels the press that closes the keyboard
            // help. That press belongs to the help alone, not to what lies under it.
            if (e.key === 'Escape' && e.defaultPrevented) return;
            // First, so it also works from the panel's text fields, and so one
            // press never closes the panel and leaves Select mode too.
            if (e.key === 'Escape' && this.savedOpen) {
                this.savedOpen = false;
                this.$refs.savedButton.focus();
                e.preventDefault();
                return;
            }
            var tag = document.activeElement.tagName;
            if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') {
                // Escape blurs the focused input
                if (e.key === 'Escape') { document.activeElement.blur(); e.preventDefault(); }
                return;
            }
            // Leave Ctrl/Cmd/Alt combos to the browser (find-in-page, etc.); Escape still works.
            if (e.key !== 'Escape' && (e.ctrlKey || e.metaKey || e.altKey)) return;
            if (e.key === 'Escape') {
                // Only where Actions is on screen: in a wide window bulkOpen has no effect.
                if (this.bulkOpen && this.$refs.bulkActions.getClientRects().length) {
                    this.bulkOpen = false;
                    this.$refs.bulkActions.focus();
                    e.preventDefault();
                    return;
                }
                if (this.selectMode) { this.selectMode = false; this.selectedIds = []; e.preventDefault(); }
            } else if (e.key === 'e') {
                this.selectMode = !this.selectMode;
                if (!this.selectMode) this.selectedIds = [];
                else say(this.selectedLabel);
                e.preventDefault();
            } else if (e.key === 'g') {
                this.setView(this.viewMode === 'grid' ? 'list' : 'grid');
                e.preventDefault();
            } else if (e.key === 'f') {
                this.filtersOpen = !this.filtersOpen;
                e.preventDefault();
            } else if (e.key === 'x') {
                this.clearAllFilters();
                e.preventDefault();
            }
        },

        // The filter set, read from the JSON block browse.html renders from
        // app/browse_filters.py. It used to be a literal here, and had already
        // drifted -- it was missing 'view', so the view mode was dropped from
        // the URL and from restoreFilters(). Server and client now read the
        // same declaration.
        filterDefs() {
            if (this._filterDefs) return this._filterDefs;
            var el = document.getElementById('browse-filter-config');
            this._filterDefs = el ? JSON.parse(el.textContent) : [];
            return this._filterDefs;
        },

        // Every filter control, for the htmx re-process loop.
        filterNames() {
            return this.filterDefs().map(function(def) { return def.name; });
        },

        // The Browse list-view column set, read from the JSON block
        // browse.html renders from app/browse_columns.py. Same shape, same
        // cache-on-this, same reason as filterDefs() above -- one shared
        // declaration instead of a second hand-maintained list that drifts.
        columnDefs() {
            if (this._columnDefs) return this._columnDefs;
            var el = document.getElementById('browse-column-config');
            this._columnDefs = el ? JSON.parse(el.textContent) : [];
            return this._columnDefs;
        },

        // {name: bool} covering every registered column. Locked columns are
        // always true. A stored value only wins when the blob parses to a
        // plain object AND holds an actual boolean for that name -- anything
        // else (missing key, wrong type, unknown name) falls back to the
        // column's defaultOn. Unknown names in the stored blob are simply
        // never looked at.
        loadColumns() {
            var stored = null;
            try {
                var raw = localStorage.getItem('shelf-columns');
                var parsed = raw ? JSON.parse(raw) : null;
                // A blob that fails to parse, or parses to something other
                // than a plain object (null, an array, a string), is exactly
                // the failure class this is guarding against -- treat it the
                // same as "nothing stored" rather than letting it throw.
                if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) stored = parsed;
            } catch (e) { /* corrupt blob -- fall through to defaults */ }
            var cols = {};
            this.columnDefs().forEach(function(def) {
                if (def.locked) { cols[def.name] = true; return; }
                var val = stored ? stored[def.name] : undefined;
                cols[def.name] = typeof val === 'boolean' ? val : def.defaultOn;
            });
            return cols;
        },

        // Only the non-locked names are worth persisting -- locked columns
        // are always true and are cheaper to reconstruct than to store.
        //
        // Persists the object it is HANDED, not this.visibleCols, because a
        // second Browse tab is a concurrent writer of the same key: writing a
        // snapshot this tab loaded minutes ago would silently undo whatever
        // the other tab has changed since. toggleCol() passes a state built on
        // the latest stored value; resetColumns() deliberately replaces the
        // whole key and does not come through here at all.
        saveColumns(cols) {
            var out = {};
            this.columnDefs().forEach(function(def) {
                if (!def.locked) out[def.name] = cols[def.name];
            });
            localStorage.setItem('shelf-columns', JSON.stringify(out));
        },

        toggleCol(name) {
            var def = this.columnDefs().find(function(d) { return d.name === name; });
            if (!def || def.locked) return;
            // Flip against the LATEST stored state, not this tab's in-memory
            // copy -- two open Browse tabs each hold a complete object, so
            // toggling from a stale snapshot resurrects a column the other tab
            // hid. loadColumns() re-reads localStorage and already falls back
            // to defaults for anything missing or corrupt.
            var latest = this.loadColumns();
            var next = Object.assign({}, latest, {[name]: !latest[name]});
            // Reassign the whole object rather than mutate a key in place --
            // Alpine's reactivity only picks up a change when the object
            // identity itself changes.
            this.visibleCols = next;
            this.saveColumns(next);
        },

        resetColumns() {
            var cols = {};
            this.columnDefs().forEach(function(def) {
                cols[def.name] = def.locked ? true : def.defaultOn;
            });
            this.visibleCols = cols;
            // What was just built is definitionally the all-default set, so
            // there is nothing here worth persisting -- an absent key already
            // means "use defaults" in loadColumns(), and writing the defaults
            // out explicitly would just be a slower way of saying that.
            localStorage.removeItem('shelf-columns');
        },

        // Only those mirrored into the address bar, in the order updateUrl()
        // writes them. 'view' is excluded -- localStorage owns it.
        urlFilterNames() {
            return this.filterDefs()
                .filter(function(def) { return def.inUrl; })
                .map(function(def) { return def.name; });
        },

        // Write a value into every input sharing this name. Used instead of
        // assigning Alpine state alone because htmx serializes the form
        // synchronously on `change`, before Alpine flushes its DOM effects.
        setControlValue(name, value) {
            document.querySelectorAll('[name="' + name + '"]').forEach(function(el) {
                if (el.multiple) {
                    var selected = (value || '').split(',');
                    Array.from(el.options).forEach(function(option) { option.selected = selected.includes(option.value); });
                } else if (el.type === 'checkbox') {
                    // Its .value is what it sends when ticked, so leave that alone.
                    el.checked = value === el.value;
                } else el.value = value;
            });
        },

        controlValue(el) {
            if (el.type === 'checkbox') return el.checked ? el.value : '';
            return el.multiple ? Array.from(el.selectedOptions).map(function(option) { return option.value; }).join(',') : el.value;
        },

        // Whether the `sort=newest` in the address, or in the set restoreFilters()
        // replays, was put there by Clear all and not chosen. Only for the very
        // address it was stored with: a link that names newest means it.
        wasSortCleared() {
            var stored = sessionStorage.getItem('shelf-browse-qs');
            return !!stored && sessionStorage.getItem('shelf-browse-sort-cleared') === '1'
                && (!window.location.search || window.location.search === '?' + stored);
        },

        // What the list is sorted by when nobody chose a sort.
        defaultSort() { return this.searching ? 'best' : 'newest'; },

        // A search that starts from the default sort is ranked, and clearing it
        // goes back to the device's own sort, or newest. A sort that was chosen
        // stays, and so does one the address names. Only a start or an end counts,
        // so "Most Recent" picked during a search survives typing on. After Clear
        // all, the address may name newest only to outlive a reload (updateUrl).
        followSearch() {
            clearTimeout(countTimer);
            var searching = !!this.searchQuery.trim();
            if (searching === this.searching) return;
            this.searching = searching;
            var cleared = this.sortCleared;
            this.sortCleared = false;
            if (searching && !cleared && new URLSearchParams(window.location.search).get('sort')) return;
            var sort = document.querySelector('[name="sort"]');
            if (!sort || sort.value !== (searching ? 'newest' : 'best')) return;
            var saved = searching ? 'best' : localStorage.getItem('shelf-sort');
            var known = Array.from(sort.options).some(function(option) { return option.value === saved; });
            this.setControlValue('sort', known ? saved : 'newest');
        },

        // Issue #13: the sort-only fallback set the select's value but fired the
        // request with htmx.trigger, which restoreFilters() had already learned
        // is unreliable at init time (see its comment below) -- so the dropdown
        // showed the saved sort while the rows stayed in the server's default
        // newest-first order. Same htmx.ajax route as restoreFilters().
        restoreSort() {
            // A sort in the URL was already honoured by the server-rendered page.
            if (new URLSearchParams(window.location.search).get('sort')) return;
            var saved = localStorage.getItem('shelf-sort');
            if (!saved || saved === 'newest') return;
            var sortEl = document.querySelector('[name="sort"]');
            if (!sortEl || !sortEl.querySelector('option[value="' + saved + '"]')) return;
            this.setControlValue('sort', saved);
            var params = new URLSearchParams(window.location.search);
            params.set('sort', saved);
            this.runSearch(params);
        },

        // Shared by restoreSort() and restoreFilters(). `view` is mandatory:
        // without it the server renders grid cards that get swapped into a list
        // table (the #7 bug).
        // The Search all my libraries scope: a rider, not a filter, so it is
        // read by name here and never enters the filter registry.
        allLibrariesOn() {
            var el = document.querySelector('[name="all_libraries"]');
            return !!(el && el.checked);
        },

        // `pressed`: a person asked for it, so a failure gets the toast of a
        // failed press. app.js knows a press by its event (sentByAPress). htmx.ajax
        // rejects when no reply came, and nobody waits for it here. `what` goes with the
        // press, for sayCount.
        runSearch(params, pressed, what) {
            params.set('view', this.viewMode);
            if (this.allLibrariesOn()) params.set('all_libraries', '1');
            htmx.ajax('GET', shelfUrl('/api/search?' + params.toString()),
                      {target: '#item-grid', swap: 'innerHTML', event: pressed ? new CustomEvent('click', {detail: what}) : undefined})
                .catch(function() {});
        },

        // The library this page was drawn for (empty when the server named none).
        libraryId() {
            var root = document.querySelector('[x-data="browsePage"]');
            return (root && root.dataset.household) || '';
        },

        // Issue #8: filters lived only in DOM controls + history.replaceState,
        // so leaving Browse and coming back via a bare href="/browse" showed
        // stale control values with nothing re-applying them. updateUrl()
        // mirrors the querystring into sessionStorage; this replays it.
        // Returns true when a restore was performed (and a search fired).
        restoreFilters() {
            if (window.location.search) return false;
            var stored = sessionStorage.getItem('shelf-browse-qs');
            if (!stored) return false;
            // The stored set belongs to the library it was made in. After a
            // switch, its ids (a location, an author) name nothing here.
            var library = this.libraryId();
            var storedLibrary = sessionStorage.getItem('shelf-browse-lib');
            if (storedLibrary !== null && storedLibrary !== library) {
                sessionStorage.removeItem('shelf-browse-qs');
                sessionStorage.removeItem('shelf-browse-lib');
                return false;
            }
            var params = new URLSearchParams(stored);
            // The server refuses a type key it does not know with a plain 422
            // page, so a replay of one would lead there on every visit. Drop
            // the multi-type list as a unit when this page cannot select it.
            var multi = document.querySelector('select[name="media_types_filter"]');
            if (params.get('media_types_filter')) {
                var keys = params.get('media_types_filter').split(',');
                var known = multi && keys.every(function(key) {
                    return Array.prototype.some.call(multi.options, function(o) { return o.value === key; });
                });
                if (!known) params.delete('media_types_filter');
            }
            // Decide on navigation before touching a control. A value with no
            // control, or no option in it, loads as a full page: the server
            // then keeps the filter visible (a stale one gets its own option),
            // where a fragment replay would show the whole library with no
            // chip. #117b: the author chip's name also comes from the server.
            var author = document.querySelector('[name="author_filter"]');
            var needsPage = !!(params.get('author_filter') && author && !author.dataset.label);
            this.urlFilterNames().forEach(function(name) {
                var val = params.get(name);
                if (needsPage || val === null || val === '' || name === 'q') return;
                var el = document.querySelector('[name="' + name + '"]');
                if (!el) { needsPage = true; return; }
                if (el.tagName === 'SELECT') {
                    var choices = el.multiple ? val.split(',') : [val];
                    needsPage = !choices.every(function(choice) {
                        return Array.prototype.some.call(el.options, function(o) { return o.value === choice; });
                    });
                }
            });
            if (needsPage) {
                // Cannot loop: restoreFilters returns at once on a URL with a query.
                window.location.replace(shelfUrl('/browse?' + params.toString()));
                return true;
            }
            var applied = new URLSearchParams();
            var any = false;
            var self = this;
            // The scope alone restores its state and fires no search.
            var scope = document.querySelector('[name="all_libraries"]');
            if (scope && params.get('all_libraries') === '1') scope.checked = true;
            this.urlFilterNames().forEach(function(name) {
                var val = params.get(name);
                if (val === null || val === '') return;
                if (name === 'q') {
                    self.searchQuery = val;
                    self.setControlValue('q', val);
                    applied.set('q', val);
                    any = true;
                    return;
                }
                self.setControlValue(name, val);
                applied.set(name, val);
                any = true;
            });
            if (!any) return false;
            this.searching = !!this.searchQuery.trim();
            if (!params.get('sort')) this.setControlValue('sort', this.defaultSort());
            // htmx.ajax rather than htmx.trigger on a control: htmx wires its
            // listeners on DOMContentLoaded, which races Alpine's deferred
            // init, so a synthetic 'change' here can land before htmx is
            // listening and be silently dropped. This fires the identical
            // request (same target and swap as the filter controls) and the
            // response's OOB swaps still refresh the filter-count dropdowns.
            this.runSearch(applied);
            return true;
        },

        setView(mode) {
            this.viewMode = mode;
            localStorage.setItem('shelf-view', mode);
            // Re-trigger search to get correct template
            var params = new URLSearchParams();
            this.urlFilterNames().forEach((name) => {
                var el = document.querySelector('[name="' + name + '"]');
                if (el && this.controlValue(el)) params.set(name, this.controlValue(el));
            });
            this.runSearch(params, true, 'view');
        },

        syncFilters() {
            var pills = [];
            var self = this;
            this.filterDefs().forEach(function(def) {
                if (!def.chip) return;
                var el = document.querySelector('[name="' + def.name + '"]');
                var usual = def.name === 'sort' ? self.defaultSort() : def.default || '';
                if (!el || !self.controlValue(el) || self.controlValue(el) === usual) return;
                var label;
                var gone = el.tagName === 'SELECT'
                    ? Array.from(el.selectedOptions).some(function(opt) { return opt.hasAttribute('data-gone'); })
                    : el.hasAttribute('data-gone');
                if (el.tagName === 'SELECT') {
                    label = Array.from(el.selectedOptions).map(function(opt) {
                        return opt.text.replace(/ \(\d+\)$/, '');
                    }).join(', ');
                } else {
                    // A hidden control or a checkbox may carry a display label
                    // (the author filter's name) in place of its raw value.
                    var shown = el.dataset.label || el.value;
                    var prefix = def.prefix;
                    if (def.name === 'author_filter') {
                        // Author/Artist/Director/Developer, as the sort option
                        // already switches with the Type filter.
                        var creator = document.getElementById('sort-option-author');
                        if (creator && creator.text) prefix = creator.text;
                    }
                    label = prefix && !gone ? prefix + ': ' + shown : shown;
                }
                if (def.prefix && el.tagName === 'SELECT' && !gone) label = def.prefix + ': ' + label;
                // A function: a '$&' in a title stays literal.
                var remove = t('Remove filter: {filter}').replace('{filter}', function() { return label; });
                pills.push({name: def.name, label: label, remove: remove});
            });
            this.filterPills = pills;
        },

        // The default sort (newest, or best for a search) normally stays out of
        // the address. It stays in when the address already names it, or when
        // this device's own sort is another one: restoreSort() would apply that
        // on Back or reload.
        updateUrl() {
            var params = new URLSearchParams();
            var deviceSort = localStorage.getItem('shelf-sort');
            var usual = this.defaultSort();
            var keepSort = (deviceSort && deviceSort !== 'newest')
                || new URLSearchParams(window.location.search).get('sort') === usual;
            var self = this;
            this.urlFilterNames().forEach(function(name) {
                var el = document.querySelector('[name="' + name + '"]');
                if (!el) return;
                if (name === 'sort' && el.value === usual && !keepSort) return;
                var value = self.controlValue(el);
                if (value) params.set(name, value);
            });
            if (this.allLibrariesOn()) params.set('all_libraries', '1');
            var qs = params.toString();
            var url = window.location.pathname + (qs ? '?' + qs : '');
            // Keep the state: it holds the id restoreBrowsePlace() looks up.
            history.replaceState(history.state, '', url);
            // Session-scoped so filters survive a trip to /series and back,
            // but not a new browser session. restoreFilters() replays this.
            // The library goes with it: its ids mean nothing in another one.
            if (qs) {
                sessionStorage.setItem('shelf-browse-qs', qs);
                sessionStorage.setItem('shelf-browse-lib', this.libraryId());
            } else {
                sessionStorage.removeItem('shelf-browse-qs');
                sessionStorage.removeItem('shelf-browse-lib');
            }
            if (qs && this.sortCleared) sessionStorage.setItem('shelf-browse-sort-cleared', '1');
            else sessionStorage.removeItem('shelf-browse-sort-cleared');
        },

        clearFilter(name, event) {
            this.rememberPress(event, name);
            if (name === 'q') {
                this.searchQuery = '';
                this.followSearch();
                this.setControlValue('q', '');
                // Not an input event on the box: this sends at once.
                this.updateUrl();
                this.runSearch(new URLSearchParams(window.location.search), true);
                return;
            }
            var def = this.filterDefs().find(function(d) { return d.name === name; });
            var el = document.querySelector('[name="' + name + '"]');
            if (el) {
                this.setControlValue(name, name === 'sort' ? this.defaultSort() : def ? def.clearTo : '');
                // A hidden control's label names the value just cleared. A
                // checkbox's label is fixed, for the next time it is ticked.
                if (el.type === 'hidden' && el.dataset.label) el.dataset.label = '';
                el.removeAttribute('data-gone');
                // Every filter but the search, handled above, listens for change.
                htmx.trigger(el, 'change');
            }
        },

        clearAllFilters(event) {
            this.rememberPress(event, '');
            var self = this;
            this.searchQuery = '';
            this.searching = false;
            // A sort picked before is cleared too, so updateUrl must not keep it.
            var address = new URL(window.location.href);
            address.searchParams.delete('sort');
            history.replaceState(history.state, '', address);
            this.sortCleared = true;
            // clearTo is null for controls clearing must not touch (the
            // grid/list view), and 'newest' for sort -- which is why there is
            // no longer a hand-written exception for sort here.
            this.filterDefs().forEach(function(def) {
                if (def.clearTo === null) return;
                self.setControlValue(def.name, def.clearTo);
            });
            var author = document.querySelector('[name="author_filter"]');
            if (author) {
                author.dataset.label = '';
                author.removeAttribute('data-gone');
            }
            sessionStorage.removeItem('shelf-browse-qs');
            sessionStorage.removeItem('shelf-browse-lib');
            // runSearch, not a change event on a select: it sends at once and
            // does not depend on which control's search is out.
            this.runSearch(new URLSearchParams(), true);
        },

        toggleSelectMode() {
            this.selectMode = !this.selectMode;
            if (!this.selectMode) this.selectedIds = [];
            else say(this.selectedLabel);
            localStorage.setItem('shelf-select-used', '1');
        },

        maybeShowSelectTip() {
            this.showSelectTip = !localStorage.getItem('shelf-select-used');
        },

        // item_row / item_card fragments: tap toggles selection in select
        // mode, otherwise navigates to the item detail page. Ctrl/cmd-click
        // opens a new tab instead (middle-click is handled natively by the
        // anchor markup, which never reaches this handler).
        openOrToggle(id, url, event) {
            if (this.selectMode) { this.toggleItem(id); return; }
            if (event && (event.ctrlKey || event.metaKey)) window.open(url, '_blank');
            else window.location = url;
        },

        toggleItem(id) {
            var idx = this.selectedIds.indexOf(id);
            if (idx >= 0) this.selectedIds.splice(idx, 1);
            else this.selectedIds.push(id);
            say(this.selectedLabel);
        },

        selectAll() {
            var self = this;
            document.querySelectorAll('[data-item-id]').forEach(function(el) {
                var id = parseInt(el.dataset.itemId);
                if (self.selectedIds.indexOf(id) < 0) self.selectedIds.push(id);
            });
            say(this.selectedLabel);
        },

        deselectAll() {
            this.selectedIds = [];
            say(this.selectedLabel);
        },

        // Alpine's CSP evaluator has no access to browser globals, so the
        // template's bare parseInt(...) call must resolve on component scope.
        // Keep the conversion here rather than weakening script-src.
        parseInt(value) {
            return Number.parseInt(value, 10);
        },

        // A reload wipes a toast shown before it, and the selection. init() shows
        // this message in the page that comes back, and selects `ids` again.
        // `more`: `stays` for a message with reasons, `lender` and `due` to fill in again.
        // False when the browser refuses to store it.
        storeBulkFlash(message, type, ids, more) {
            try {
                sessionStorage.setItem('shelf-bulk-flash', JSON.stringify(Object.assign({
                    message: message, type: type, ids: ids, owner: window.shelfPageOwner()
                }, more)));
                return true;
            } catch (e) {
                return false;
            }
        },

        // The stored record, or null. It is removed, so it is used once.
        takeBulkFlash() {
            try {
                var flash = sessionStorage.getItem('shelf-bulk-flash');
                sessionStorage.removeItem('shelf-bulk-flash');
                return JSON.parse(flash);
            } catch (e) {
                return null;
            }
        },

        // bulkBusy stays set while the new page loads: a press before the old one
        // goes would start a run the reload cuts off. If this page is still here
        // after 10 seconds, the load was stopped or is very slow. End it first, so
        // that it cannot cut off the next run. The record is then this page's own:
        // left behind, a later visit to Browse would select its items again.
        reloadAfterBulk() {
            location.reload();
            setTimeout(() => {
                window.stop();
                var flash = this.takeBulkFlash();
                if (flash) showFlash(flash);
                this.bulkBusy = false;
            }, 10000);
        },

        // A saved edit of `ids`. Without the record a reload would lose the message
        // and the selection, so then the page stays as it is.
        finishBulkEdit(message, type, ids, more) {
            if (this.storeBulkFlash(message, type, ids, more)) {
                this.reloadAfterBulk();
                return;
            }
            this.bulkBusy = false;
            showFlash(Object.assign({message: message, type: type}, more));
        },

        async bulkUpdate(updates) {
            if (this.bulkBusy || !this.selectedIds.length) return;
            // A copy, taken before the await (G2): toggling a card changes
            // selectedIds in place while the request is out.
            var ids = this.selectedIds.slice();
            this.bulkBusy = true;
            try {
                var resp = await fetch(shelfUrl('/api/items/bulk-update'), {
                    method: 'POST',
                    headers: window.withReadingAs({'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()}),
                    body: JSON.stringify({item_ids: ids, updates: updates})
                });
                var data = await bulkAnswer(resp, t('Update failed'));
                if (data.ok) {
                    this.finishBulkEdit((data.updated === 1 ? t('Updated {count} item') : t('Updated {count} items')).replace('{count}', data.updated), 'success', ids);
                } else {
                    this.bulkBusy = false;
                    showToast(data.message, 'error');
                }
            } catch (e) {
                this.bulkBusy = false;
                showToast(failureSentence(e), 'error');
            }
        },

        async bulkTags(mode) {
            if (this.bulkBusy) return;
            // Capture both before the await, the ids as a copy --
            // selectedIds/bulkTagVal can change (or the component re-render)
            // while the fetch is in flight (G2).
            var name = (this.bulkTagVal || '').trim();
            if (!name || !this.selectedIds.length) return;
            var ids = this.selectedIds.slice();
            this.bulkBusy = true;
            try {
                var resp = await fetch(shelfUrl('/api/items/bulk-tags'), {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()},
                    body: JSON.stringify({
                        item_ids: ids,
                        add: mode === 'add' ? [name] : [],
                        remove: mode === 'remove' ? [name] : []
                    })
                });
                var data = await bulkAnswer(resp, t('Tag update failed'));
                if (data.ok) {
                    this.bulkTagVal = '';
                    this.finishBulkEdit(data.message, data.updated ? 'success' : 'info', ids);
                } else {
                    this.bulkBusy = false;
                    showToast(data.message, 'error');
                }
            } catch (e) {
                this.bulkBusy = false;
                showToast(failureSentence(e), 'error');
            }
        },

        async bulkVisibility() {
            if (this.bulkBusy) return;
            // Capture before the await, the ids as a copy (G2): the selection
            // and the chosen value can change while the fetch is in flight.
            var visibility = this.bulkVisibilityVal;
            var ids = this.selectedIds.slice();
            if (!visibility || !ids.length) return;
            this.bulkBusy = true;
            try {
                var resp = await fetch(shelfUrl('/api/items/bulk-visibility'), {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()},
                    body: JSON.stringify({item_ids: ids, visibility: visibility})
                });
                var data = await bulkAnswer(resp, t('Update failed'));
                if (data.ok) {
                    this.bulkVisibilityVal = '';
                    this.finishBulkEdit((data.updated === 1 ? t('Updated {count} item') : t('Updated {count} items')).replace('{count}', data.updated), 'success', ids);
                } else {
                    this.bulkBusy = false;
                    showToast(data.message, 'error');
                }
            } catch (e) {
                this.bulkBusy = false;
                showToast(failureSentence(e), 'error');
            }
        },

        async bulkDigitization() {
            if (this.bulkBusy) return;
            // Capture before the await, the ids as a copy (G2).
            var state = this.bulkDigitizationVal;
            var ids = this.selectedIds.slice();
            if (!state || !ids.length) return;
            this.bulkBusy = true;
            try {
                var resp = await fetch(shelfUrl('/api/digitization/bulk'), {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()},
                    body: JSON.stringify({item_ids: ids, state: state})
                });
                var data = await bulkAnswer(resp, t('Update failed'));
                if (data.ok) {
                    // The message is the server's, which names what was left.
                    this.bulkDigitizationVal = '';
                    this.finishBulkEdit(data.message, 'success', ids);
                } else {
                    this.bulkBusy = false;
                    showToast(data.message, 'error');
                }
            } catch (e) {
                this.bulkBusy = false;
                showToast(failureSentence(e), 'error');
            }
        },

        async bulkBorrowed() {
            if (this.bulkBusy) return;
            // Capture before the await, the ids as a copy (G2).
            var lender = this.bulkLenderVal.trim();
            var due = this.bulkBorrowedDueVal;
            var notOwned = this.bulkNotOwnedVal;
            var ids = this.selectedIds.slice();
            if (!(lender || due) || !ids.length) return;
            this.bulkBusy = true;
            if (leftAlone) leftAlone.close();
            try {
                var resp = await fetch(shelfUrl('/api/borrowings/bulk'), {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()},
                    body: JSON.stringify({item_ids: ids, lender: lender, due_date: due, not_owned: notOwned})
                });
                var data = await bulkAnswer(resp, t('Update failed'));
                // The message is the server's. What was left alone stays selected, so the
                // page shows which items those are, and the name and the date stay for the
                // next press. The box does not: it takes ownership off, so it is ticked
                // for each press.
                var left = data.skipped_ids || [];
                if (data.ok) {
                    this.bulkNotOwnedVal = false;
                    if (left.length) {
                        this.finishBulkEdit(data.message, 'warning', left, {stays: true, lender: lender, due: due});
                    } else {
                        this.bulkLenderVal = '';
                        this.bulkBorrowedDueVal = '';
                        this.finishBulkEdit(data.message, data.updated ? 'success' : 'info', ids);
                    }
                } else {
                    this.bulkBusy = false;
                    showFlash({message: data.message, type: 'error', stays: left.length > 0});
                }
            } catch (e) {
                this.bulkBusy = false;
                showToast(failureSentence(e), 'error');
            }
        },

        // One DELETE per item, in order. Only a confirmed move is counted, and
        // the items that did not move stay selected for a retry.
        async bulkDelete() {
            if (this.bulkBusy || !this.selectedIds.length) return;
            const n = this.selectedIds.length;
            if (!confirm((n === 1 ? t('Move {count} item to Trash?') : t('Move {count} items to Trash?')).replace('{count}', n))) return;
            // A copy, taken before the first await (G2): toggling a card
            // changes selectedIds in place while the run is out.
            var ids = this.selectedIds.slice();
            var unmoved = [];
            var stop = '';
            var cause = '';
            this.bulkBusy = true;
            for (var i = 0; i < ids.length && !stop; i++) {
                var resp = null;
                try {
                    resp = await fetch(shelfUrl('/api/items/' + ids[i]), {method: 'DELETE', headers: {'X-CSRF-Token': window.csrfToken()}});
                } catch (e) {}
                if (!resp) {
                    stop = 'no-reply';
                    cause = t('No reply from Shelf. One item may have moved; you can try again.');
                } else {
                    var stopped = await bulkRefusal(resp);
                    if (stopped) { stop = stopped.stop; cause = stopped.cause; }
                }
                if (stop || !resp.ok) unmoved.push(ids[i]);
            }
            // A stopped run never tried the rest.
            unmoved = unmoved.concat(ids.slice(i));
            var moved = ids.length - unmoved.length;

            if (!unmoved.length) {
                // No ids: nothing is left to select, so select mode ends.
                this.storeBulkFlash((moved === 1 ? t('Moved {count} item to Trash') : t('Moved {count} items to Trash')).replace('{count}', moved), 'success');
                this.selectedIds = [];
                this.reloadAfterBulk();
                return;
            }

            var message;
            if (moved && stop === 'no-reply') {
                message = t('Confirmed moves to Trash: {count}. Still selected for retry: {rest}.');
            } else if (moved) {
                message = t('Moved to Trash: {count}. Not moved and still selected: {rest}.');
            } else if (stop === 'no-reply') {
                // The lost one may have moved, so do not claim none did.
                message = '';
            } else {
                message = t('No items were moved to Trash.');
            }
            message = message.replace('{count}', moved).replace('{rest}', unmoved.length);
            message = [message, cause].filter(Boolean).join(' ');

            // Before a reload too: if it is stopped, this page goes on with them.
            this.selectedIds = unmoved;
            this.selectMode = true;

            // Reload only when Browse is sure to come back and show the message:
            // signed out, not allowed or offline may land somewhere else, and a page
            // of another person or library would come back as theirs.
            if (moved && (!stop || stop === 'rate') && this.storeBulkFlash(message, 'error', unmoved)) {
                this.reloadAfterBulk();
                return;
            }
            this.bulkBusy = false;
            if (stop !== 'elsewhere') showToast(message, 'error');
            else if (!trashRefused || !trashRefused.renew(message)) trashRefused = showToast(message, 'error');
        }
    }
}

// CSP build has no global fallback — register so x-data="browsePage" resolves.
document.addEventListener('alpine:init', function () {
    Alpine.data('browsePage', browsePage);
});

// Back and reload return to the same place in the list. The browser alone stops
// at the end of the first batch, because the later ones are not loaded yet.
// Places are kept per history entry: a tag link leads from one Browse page to
// another, and each has its own.
(function restoreBrowsePlace() {
    var KEY = 'shelf-browse-place';
    var KEPT = 10;
    var INPUTS = ['wheel', 'touchstart', 'pointerdown'];

    function here() { return window.location.pathname + window.location.search; }

    function places() {
        try {
            var stored = JSON.parse(sessionStorage.getItem(KEY));
            return Array.isArray(stored) ? stored.filter(Boolean) : [];
        } catch (e) { return []; }
    }

    var id = history.state && history.state.shelfBrowseId;
    if (!id) {
        id = Date.now().toString(36) + Math.random().toString(36).slice(2);
        history.replaceState({...history.state, shelfBrowseId: id}, '');
    }

    var place = null;
    var armed = false;

    window.addEventListener('pagehide', function () {
        var kept = places().filter(function (p) { return p.id !== id; });
        // Left before the restore was done (a second reload): the aim is still the place.
        kept.push({id: id, url: here(), y: armed ? place.y : Math.round(window.scrollY)});
        try {
            sessionStorage.setItem(KEY, JSON.stringify(kept.slice(-KEPT)));
        } catch (e) { /* not stored: Back then does not restore */ }
    });

    var nav = performance.getEntriesByType('navigation')[0];
    if (!nav || (nav.type !== 'back_forward' && nav.type !== 'reload')) return;
    place = places().find(function (p) { return p.id === id && p.url === here(); });
    if (!place || typeof place.y !== 'number' || !(place.y > 0)) return;

    armed = true;

    function end() {
        armed = false;
        window.removeEventListener('load', queueStep);
        document.removeEventListener('htmx:afterSettle', queueStep);
        INPUTS.forEach(function (name) { window.removeEventListener(name, end); });
        window.removeEventListener('keydown', onKey);
    }

    // Keys that scroll nothing: a modifier alone, reload, Back and Forward.
    // Not every Ctrl or Cmd combination: Ctrl+Home and Cmd+Down do scroll.
    function scrollsNothing(e) {
        if (['Shift', 'Control', 'Alt', 'Meta', 'F5'].indexOf(e.key) !== -1) return true;
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'r') return true;
        if (e.altKey && (e.key === 'ArrowLeft' || e.key === 'ArrowRight')) return true;
        return e.metaKey && (e.key === '[' || e.key === ']');
    }

    function onKey(e) { if (!scrollsNothing(e)) end(); }

    // A page still too short scrolls to its end. That reveals the sentinel,
    // which loads the next batch, and the step runs again when it settles.
    function step() {
        if (!armed) return;
        window.scrollTo(0, place.y);
        if (Math.abs(window.scrollY - place.y) <= 1 || !document.getElementById('load-more')) end();
    }

    function queueStep() { requestAnimationFrame(step); }

    // Not before load: until Alpine starts there is no #load-more, and the
    // first step would take that for the end of the list.
    window.addEventListener('load', queueStep);
    document.addEventListener('htmx:afterSettle', queueStep);
    // The reader's own input ends the restore.
    INPUTS.forEach(function (name) { window.addEventListener(name, end, {passive: true}); });
    window.addEventListener('keydown', onKey);
})();
