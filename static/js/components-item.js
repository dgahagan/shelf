// Registered Alpine components (CSP-build compatible) — item/series/intake pages.
//
// Same rules as components.js: the Alpine CSP build cannot evaluate arrow
// functions, template literals, or globals (fetch/window/document/JSON/...)
// in template attributes, so that logic lives here. Jinja-templated initial
// state is passed via data-* attributes on the component root and read in
// init() from this.$el.dataset.
//
// Reaching the component's root element: $el is whichever element the running
// directive sits on, so it is the root only while a directive on the root
// itself evaluates — i.e. in init(). A method reached from a child's @click
// sees that child instead, and $root is no better here (it resolves to the
// nearest element carrying a data stack, which inside an x-for is the loop
// element). Both were live bugs: the copy-from picker silently copied nothing
// and the series filter chips filtered nothing. So components that need their
// root later capture it in init() via a closure variable from the Alpine.data
// factory, which runs once per component instance.

// The fields of a JSON answer. `null` or a number has none, and reading one off `null`
// would throw the error that stands for a lost connection below (G296). A refusal is no
// JSON, so its status is looked at first (`refusalSentence`, app.js).
async function answerFields(response, forbidden) {
    var refused = await refusalSentence(response, forbidden);
    if (refused) return {ok: false, message: refused};
    var d = await response.json();
    return (d && typeof d === 'object') ? d : {};
}

// Why a `fetch` brought no result, as a sentence. Without an error Shelf answered and
// gave no reason; a SyntaxError is an answer that is no JSON (a 500). Any other
// error is `fetch`'s own: no answer came.
function failureSentence(err) {
    return !err || err instanceof SyntaxError
        ? t('That did not work. Reload the page to see what is saved, then try again.')
        : t('No reply from Shelf. If you made a change, reload to check whether it was saved.');
}

// The toast for a press that failed. The same sentence again renews the one that is up.
var failureToast = {text: '', toast: null};
function showFailure(text) {
    if (failureToast.toast && failureToast.text === text && failureToast.toast.renew()) return;
    failureToast = {text: text, toast: showToast(text, 'error')};
}

// Call it at the press, before anything disables or hides `button`: that drops the
// keyboard focus. The function it returns gives the focus to the button again, or to
// what `find` returns, once Alpine has drawn the answer. Only when the button had it,
// and never when the person has moved on since. `x-show` shows an element a moment
// after $nextTick, so `find` is asked again for a few frames.
function focusKeeper(button) {
    var had = document.activeElement === button;
    return function (find) {
        if (!had) return;
        function give(tries) {
            var active = document.activeElement;
            if (active && active !== document.body && active !== button) return;
            var el = find ? find() : button;
            if (el) el.focus({preventScroll: true});
            else if (tries > 0) requestAnimationFrame(function () { give(tries - 1); });
        }
        Alpine.nextTick(function () { give(10); });
    };
}

// A series name as the server compares it (mergeTarget says how).
function foldSeriesName(s) {
    return s.trim().replace(/[A-Z]/g, c => c.toLowerCase());
}

// The ids of a series' tags, from the page's one list of series names.
function seriesTagIds(name) {
    var list = document.getElementById('series-names');
    var option = Array.from(list ? list.options : [])
        .find(o => foldSeriesName(o.value) === foldSeriesName(name));
    return option && option.dataset.tagIds ? option.dataset.tagIds.split(' ') : [];
}

// The missing books of a series list that the library holds already, perhaps under
// another series name: id -> the item's address.
function heldBooks(result) {
    var held = {};
    (result ? result.books : []).forEach(b => {
        if (b.held_item_id) held[b.hardcover_book_id] = shelfUrl('/item/' + b.held_item_id);
    });
    return held;
}

document.addEventListener('alpine:init', function () {

    // series.html — per-series card: Hardcover completeness check + add-to-wishlist
    Alpine.data('seriesCard', function () {
        // Alpine.data's factory runs once per component instance, so this is
        // per-card state that init() can fill and later methods can trust.
        var rootEl = null;
        return {
            checking: false, result: false, error: '', added: {},
            // Books the server found in the library already: id -> the item's address.
            held: {},
            seriesName: '',
            // Series synopsis (issue #6): read/edit state for the inline editor.
            description: '', editing: false, draft: '', saving: false,
            fetching: false, descError: '',
            // Series membership management: rename/merge and disband.
            menuOpen: false, renaming: false, confirmingRemove: false,
            renameDraft: '', renameError: '', renameSaving: false,
            removing: false, removeError: '', itemCount: 0, seriesNames: [],
            // Completeness (issue #15): manual override, then the stored
            // Hardcover check. Both arrive as data-* attributes; '' means
            // "unknown", which is not the same as 0 or false.
            complete: false, hcMissing: null, hcCut: false, hcCheckedAt: '', markingComplete: false,
            // Release radar: whether this series is watched for new volumes.
            watched: false, watchState: '', watching: false,
            // The single-series page (data-series-host="page") rather than
            // one card of many on /series (G91): every page-only behaviour
            // below is gated on it.
            onPage: false,
            // The next-volume line and its Up Next button are server-rendered.
            // An add that may change them hides them until the next load
            // (addToWishlist). nextPosition is the number in a "Next for you"
            // line, null for "You are on"; nextOther is true when the line
            // names a film or a game.
            nextPosition: null, nextOther: false, nextStale: false,
            // The counts and gaps below the name are server-rendered too, and any
            // add makes them old. They go in the same way.
            countsStale: false,
            // What an add answered while a check was out: its list may be older.
            addedMeanwhile: [],
            init() {
                rootEl = this.$el;
                var next = rootEl.dataset.nextPosition;
                this.nextPosition = next === undefined ? null : Number(next);
                this.nextOther = rootEl.dataset.nextOther === '1';
                this.onPage = rootEl.dataset.seriesHost === 'page';
                // The page embeds the stored, server-labelled Hardcover list so
                // it can show what is missing with no click. Only the page
                // host carries the attribute; an absent one leaves result null.
                if (this.onPage) {
                    this.result = JSON.parse(rootEl.dataset.storedResult || 'null');
                    this.held = heldBooks(this.result);
                }
                this.seriesName = this.$el.dataset.seriesName || '';
                this.description = this.$el.dataset.description || '';
                this.itemCount = parseInt(this.$el.dataset.itemCount || '0', 10);
                this.complete = this.$el.dataset.complete === '1';
                var missing = this.$el.dataset.hcMissing;
                this.hcMissing = missing === '' || missing === undefined
                    ? null : parseInt(missing, 10);
                // On the page the stored list is labelled on each load, so its
                // own count is the current one; the stored hc_missing is only
                // as new as the last check (QA Observation 1).
                if (this.onPage && this.result) this.hcMissing = this.result.missing;
                this.hcCut = this.$el.dataset.hcCut === '1';
                this.hcCheckedAt = this.$el.dataset.hcCheckedAt || '';
                this.watched = this.$el.dataset.watched === '1';
                this.watchState = this.$el.dataset.watchState || '';
                // The page renders one shared <datalist> of every series name
                // (series.html); reuse it rather than repeating the list on
                // every card as a data-* attribute.
                var list = document.getElementById('series-names');
                this.seriesNames = list
                    ? Array.prototype.map.call(list.options, o => o.value)
                    : [];
            },
            toggleMenu() {
                this.menuOpen = !this.menuOpen;
            },
            // Cheapest truth first: a manual override wins, then a stored
            // Hardcover check. Local gap detection stays server-rendered as the
            // fallback, and an unknown series claims nothing either way. Nor does a
            // list that Hardcover cut off: there may be volumes nobody counted.
            get isComplete() {
                return this.complete || (this.hcMissing === 0 && !this.hcCut);
            },
            get showMissing() {
                return !this.complete && this.hcMissing > 0;
            },
            get missingLabel() {
                var label = this.hcMissing === 1 ? t('1 missing') : t('{count} missing').replace('{count}', this.hcMissing);
                // Stored counts age; saying when it was checked keeps an old
                // number from reading as current truth.
                return this.hcCheckedAt ? label + ' · ' + t('checked {date}').replace('{date}', this.hcCheckedAt.slice(0, 10)) : label;
            },
            get completeLabel() {
                if (this.markingComplete) return t('Saving…');
                return this.complete ? t('Unmark complete') : t('Mark complete');
            },
            get watchLabel() {
                if (this.watching) return t('Saving…');
                return this.watched ? t('Watching') : t('Watch for new volumes');
            },
            get watchPressed() {
                return this.watched ? 'true' : 'false';
            },
            toggleWatch() {
                this.watching = true;
                var self = this;
                var body = new URLSearchParams();
                body.set('watch', this.watched ? '0' : '1');
                fetch(shelfUrl('/api/series/' + encodeURIComponent(this.seriesName) + '/watch'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRF-Token': window.csrfToken() },
                    body: body.toString()
                })
                    .then(answerFields)
                    .then(d => {
                        self.watching = false;
                        if (!d.ok) { showFailure(d.message || failureSentence()); return; }
                        self.watched = d.watched;
                        showToast(d.watched ? t('Watching for new volumes') : t('Stopped watching'));
                        // Reload so the not-found line and the filter read fresh state.
                        setTimeout(() => location.reload(), 600);
                    })
                    .catch(err => { self.watching = false; showFailure(failureSentence(err)); });
            },
            toggleComplete() {
                this.markingComplete = true;
                var self = this;
                var target = this.complete ? '0' : '1';
                var body = new URLSearchParams();
                body.set('complete', target);
                fetch(shelfUrl('/api/series/' + encodeURIComponent(this.seriesName) + '/complete'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRF-Token': window.csrfToken() },
                    body: body.toString()
                })
                    .then(answerFields)
                    .then(d => {
                        self.markingComplete = false;
                        self.menuOpen = false;
                        if (!d.ok) { showFailure(d.message || failureSentence()); return; }
                        showToast(d.complete ? t('Marked complete') : t('Completeness cleared'));
                        // Reload for the same reason rename/disband do: the
                        // badge and the filter both read server-rendered state.
                        setTimeout(() => location.reload(), 600);
                    })
                    .catch(err => { self.markingComplete = false; showFailure(failureSentence(err)); });
            },
            startRename() {
                this.menuOpen = false;
                this.confirmingRemove = false;
                this.renameDraft = this.seriesName;
                this.renameError = '';
                this.renaming = true;
            },
            cancelRename() {
                this.renaming = false;
                this.renameError = '';
            },
            get mergeTarget() {
                // The server's identity is TRIM + NOCASE: outer spaces trimmed,
                // ASCII A-Z folded, nothing else (so Élan and élan differ).
                // Match the same way here. The card's own name is a no-op
                // rename, not a merge.
                var draft = foldSeriesName(this.renameDraft);
                if (!draft || draft === foldSeriesName(this.seriesName)) return '';
                return this.seriesNames.find(n => foldSeriesName(n) === draft) || '';
            },
            // A target with tags keeps its own, and those of this series go
            // (series_defaults.renaming). False when the target has all of them.
            get mergeDropsTags() {
                var target = this.mergeTarget;
                if (!target) return false;
                var theirs = seriesTagIds(target);
                return theirs.length > 0 && seriesTagIds(this.seriesName).some(id => !theirs.includes(id));
            },
            get renameLabel() {
                if (this.renameSaving) return t('Saving…');
                return this.mergeTarget ? t('Merge into {name}').replace('{name}', this.mergeTarget) : t('Rename');
            },
            submitRename() {
                this.renameSaving = true;
                this.renameError = '';
                var self = this;
                var body = new URLSearchParams();
                body.set('new_name', this.renameDraft);
                fetch(shelfUrl('/api/series/' + encodeURIComponent(this.seriesName) + '/rename'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRF-Token': window.csrfToken() },
                    body: body.toString()
                })
                    .then(answerFields)
                    .then(d => {
                        if (!d.ok) {
                            self.renameSaving = false;
                            self.renameError = d.message || t('Rename failed');
                            return;
                        }
                        showToast(d.merged
                            ? t('Merged {books} into {name}').replace('{books}', self._books(d.count)).replace('{name}', d.name)
                            : t('Series renamed to {name}').replace('{name}', d.name));
                        // On the page, land on the new name's own page; d.name
                        // is the server's trimmed name, not the draft. On the
                        // list the grouping just changed — reload rather than
                        // regroup client-side (same call bulkUpdate() makes).
                        if (self.onPage) {
                            setTimeout(() => { location.href = shelfUrl('/series/' + encodeURIComponent(d.name)); }, 600);
                        } else {
                            setTimeout(() => location.reload(), 600);
                        }
                    })
                    .catch(() => { self.renameSaving = false; self.renameError = t('Rename failed'); });
            },
            startRemoveAll() {
                this.menuOpen = false;
                this.renaming = false;
                this.removeError = '';
                this.confirmingRemove = true;
            },
            cancelRemoveAll() {
                this.confirmingRemove = false;
                this.removeError = '';
            },
            get removeCountLabel() {
                return this._books(this.itemCount);
            },
            submitRemoveAll() {
                this.removing = true;
                this.removeError = '';
                var self = this;
                fetch(shelfUrl('/api/series/' + encodeURIComponent(this.seriesName) + '/remove-all'), {
                    method: 'POST',
                    headers: { 'X-CSRF-Token': window.csrfToken() }
                })
                    .then(answerFields)
                    .then(d => {
                        if (!d.ok) {
                            self.removing = false;
                            self.removeError = d.message || t('Remove failed');
                            return;
                        }
                        showToast(t('Removed {books} from the series').replace('{books}', self._books(d.count)));
                        // The page's series no longer exists: land on the list.
                        if (self.onPage) {
                            setTimeout(() => { location.href = shelfUrl('/series'); }, 600);
                        } else {
                            setTimeout(() => location.reload(), 600);
                        }
                    })
                    .catch(() => { self.removing = false; self.removeError = t('Remove failed'); });
            },
            _books(n) {
                return n === 1 ? t('1 book') : t('{count} books').replace('{count}', n);
            },
            startEdit() {
                this.draft = this.description;
                this.descError = '';
                this.editing = true;
            },
            cancelEdit() {
                this.editing = false;
                this.descError = '';
            },
            saveDescription() {
                this.saving = true;
                this.descError = '';
                var self = this;
                // Endpoint takes a Form body (mirrors tags.py), not JSON.
                var body = new URLSearchParams();
                body.set('description', this.draft);
                fetch(shelfUrl('/api/series/' + encodeURIComponent(this.seriesName) + '/description'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/x-www-form-urlencoded', 'X-CSRF-Token': window.csrfToken() },
                    body: body.toString()
                })
                    .then(answerFields)
                    .then(d => {
                        self.saving = false;
                        if (d.ok) {
                            self.description = d.description || '';
                            self.editing = false;
                            showToast(t('Synopsis saved'));
                        } else {
                            self.descError = d.message || t('Save failed');
                        }
                    })
                    .catch(() => { self.saving = false; self.descError = t('Save failed'); });
            },
            fetchDescription() {
                var giveFocus = focusKeeper(this.$el);
                this.fetching = true;
                var self = this;
                fetch(shelfUrl('/api/series/' + encodeURIComponent(this.seriesName) + '/fetch-description'), {
                    method: 'POST',
                    headers: { 'X-CSRF-Token': window.csrfToken() }
                })
                    .then(answerFields)
                    .then(d => {
                        self.fetching = false;
                        if (d.ok) {
                            self.description = d.description || '';
                            showToast(t('Synopsis fetched from Hardcover'));
                        } else if (d.empty) {
                            // Hardcover simply has no description for this
                            // series — a normal outcome, not a failure. Open
                            // the editor so writing one is the obvious step.
                            showToast(d.message, 'info');
                            self.startEdit();
                        } else {
                            showToast(d.message || t('No synopsis found'), 'error');
                        }
                    })
                    .catch(() => { self.fetching = false; showToast(t('Fetch failed'), 'error'); })
                    .then(() => giveFocus());
            },
            get missingBooks() {
                return this.result ? this.result.books.filter(x => x.status === 'missing') : [];
            },
            // The page shows every Hardcover book with its status; a list card
            // shows only the missing ones.
            get shownBooks() {
                return this.onPage ? (this.result ? this.result.books : []) : this.missingBooks;
            },
            check() {
                this.checking = true; this.error = '';
                this.addedMeanwhile = [];
                var self = this;
                fetch(shelfUrl('/api/series/check?name=' + encodeURIComponent(this.seriesName)))
                    .then(answerFields)
                    .then(d => {
                        self.checking = false;
                        if (!d.ok) { self.error = d.message; return; }
                        self.result = d;
                        // The new list knows better: a book marked here since the
                        // last check can be in Trash by now.
                        self.held = heldBooks(d);
                        self.added = {};
                        // The server just cached this result, so reflect it on
                        // the badge now rather than making the user reload. The
                        // dataset is updated too — the filter chips read the
                        // card elements, not this component's state.
                        self.hcMissing = d.missing;
                        self.hcCut = d.cut === true;
                        self.hcCheckedAt = '';
                        if (rootEl) {
                            rootEl.dataset.hcCut = self.hcCut ? '1' : '';
                            rootEl.dataset.hcMissing = String(d.missing);
                            rootEl.dataset.hcTotal = String(d.total);
                        }
                        self.addedMeanwhile.forEach(a => self.markAdded(a.id, a.answer));
                    })
                    .catch(() => { self.checking = false; self.error = t('Check failed'); });
            },
            // Shows what an add answered on the book's row. The page shows every
            // row's status and the summary counts, so there the row moves from
            // missing to wishlist (diff triage codex-m1), or to owned when the book
            // came back from Trash as one you own. A list card shows missing rows
            // only and keeps the row until reload, marked Wishlisted, or with the
            // link to the book you own. The row is looked up in the list of now,
            // because a refresh may have brought a new one, and a row that is not
            // missing there is counted already.
            markAdded(id, d) {
                if (!d.ok || d.owned) {
                    this.held[id] = shelfUrl('/item/' + d.item_id);
                } else {
                    this.added[id] = true;
                }
                // Held already, perhaps under another series name: nothing was
                // added, so the row and the counts stay.
                if (!d.ok) return;
                var row = this.onPage && this.result &&
                    this.result.books.find(x => x.hardcover_book_id === id);
                if (row && row.status === 'missing') {
                    row.status = d.owned ? 'owned' : 'wishlist';
                    this.result.missing = Math.max(0, this.result.missing - 1);
                    if (!d.owned) this.result.wishlisted = (this.result.wishlisted || 0) + 1;
                    this.hcMissing = this.result.missing;
                }
            },
            addToWishlist(b) {
                // `b`, `self`, the button and its row are captured before the await (G2).
                var self = this;
                var giveFocus = focusKeeper(this.$el);
                var rowEl = this.$el.closest('[data-series-book]');
                fetch(shelfUrl('/api/hardcover/add-to-shelf'), {
                    method: 'POST',
                    headers: window.withReadingAs({ 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() }),
                    body: JSON.stringify({ title: b.title, authors: b.authors, cover_url: b.cover_url, hardcover_book_id: b.hardcover_book_id, series_name: b.series_name, series_position: b.series_position })
                })
                    .then(answerFields)
                    .then(d => {
                        if (d.ok || d.item_id) {
                            self.markAdded(b.hardcover_book_id, d);
                            if (self.checking) self.addedMeanwhile.push({ id: b.hardcover_book_id, answer: d });
                            // The pressed button goes, so what it became takes the focus.
                            giveFocus(() => Array.from(rowEl.querySelectorAll('[data-book-state]'))
                                .find(el => el.getClientRects().length));
                        }
                        if (!d.ok && d.item_id) {
                            showToast(d.message, 'info');
                        } else if (d.ok) {
                            self.countsStale = true;
                            // Only a new row answers restored: false. Any other
                            // row has a number and a status of its own. A new
                            // one is a book, and books come before films and
                            // games. Whole numbers are compared because "3.10"
                            // arrives here as 3.1 and yet comes after 3.9.
                            if (d.restored !== false || self.nextOther ||
                                    (self.nextPosition !== null && b.series_position !== null &&
                                     Math.floor(b.series_position) <= Math.floor(self.nextPosition))) {
                                self.nextStale = true;
                            }
                            showToast(d.restored ? t('Restored from Trash') : t('Added to wishlist'));
                        } else {
                            showFailure(d.message || failureSentence());
                        }
                    })
                    .catch(err => showFailure(failureSentence(err)));
            }
        };
    });

    // upcoming.html — one announced volume. + Wishlist sends exactly the
    // payload seriesCard.addToWishlist does, read off this row's own data-*
    // (G91), then reloads so the now-held row drops off the page. The row that takes
    // its place gets the keyboard focus, or the heading when none is left.
    Alpine.data('upcomingRow', function () {
        var rootEl = null;
        return {
            busy: false,
            init() {
                rootEl = this.$el;
            },
            addToWishlist() {
                var self = this;
                if (!rootEl) return;
                var d = rootEl.dataset;
                var pos = d.seriesPosition === '' ? null : Number(d.seriesPosition);
                var button = this.$el;
                var giveFocus = focusKeeper(button);
                self.busy = true;
                fetch(shelfUrl('/api/hardcover/add-to-shelf'), {
                    method: 'POST',
                    headers: window.withReadingAs({ 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() }),
                    body: JSON.stringify({ title: d.title, authors: d.authors || null, cover_url: d.coverUrl || null, hardcover_book_id: Number(d.hardcoverBookId), series_name: d.seriesName, series_position: pos })
                })
                    .then(answerFields)
                    .then(res => {
                        // Before the reload too: it can be stopped (G287).
                        self.busy = false;
                        if (res.ok || res.item_id) {
                            // A held book has an item_id and no `ok`. The toast is
                            // shown by the next load (G267).
                            var detail = res.ok
                                ? { message: res.restored ? t('Restored from Trash') : t('Added to wishlist'), type: 'success' }
                                : { message: res.message, type: 'info' };
                            var active = document.activeElement;
                            if (!active || active === document.body || active === button) {
                                var beside = rootEl.nextElementSibling || rootEl.previousElementSibling;
                                detail.focus = beside
                                    ? beside.querySelector('[data-testid="upcoming-row-title"]').id
                                    : 'upcoming-heading';
                            }
                            document.body.dispatchEvent(new CustomEvent('shelfReloadWithToast', { detail: detail }));
                        } else {
                            showFailure(res.message || failureSentence());
                        }
                        giveFocus(); // after a refusal, or when the reload is stopped
                    })
                    .catch(err => { self.busy = false; showFailure(failureSentence(err)); giveFocus(); });
            }
        };
    });

    // series.html — All | Complete | Incomplete chips (issue #15). The page
    // already renders every series, so this filters the rendered cards rather
    // than round-tripping to the server. Each card is its own Alpine component,
    // so the filter reads completeness off the card elements' data-* attributes
    // instead of reaching into their state.
    Alpine.data('seriesFilter', function () {
        var rootEl = null;
        return {
            filter: 'all',
            init() {
                rootEl = this.$el;
            },
            setFilter(value) {
                this.filter = value;
                if (!rootEl) return;
                var cards = rootEl.querySelectorAll('[data-testid="series-card"]');
                Array.prototype.forEach.call(cards, function (card) {
                    var missing = card.dataset.hcMissing;
                    // Unknown counts as incomplete: the library has no evidence
                    // the series is done, and claiming otherwise is the one
                    // thing the three-state model must never do.
                    var complete = card.dataset.complete === '1' ||
                        (missing !== '' && missing !== undefined && parseInt(missing, 10) === 0 && card.dataset.hcCut !== '1');
                    var show = value === 'all' || (value === 'complete' ? complete : !complete);
                    card.style.display = show ? '' : 'none';
                });
                // The Unassigned block (issue #31) is not a series and makes no
                // completeness claim either way, so it shows under All only — never
                // filed under Incomplete by the unknown-counts-as-incomplete rule above.
                var unassigned = rootEl.querySelector('[data-testid="unassigned-card"]');
                if (unassigned) unassigned.style.display = value === 'all' ? '' : 'none';
            }
        };
    });

    // item_detail.html — "Fetch synopsis" button
    Alpine.data('synopsisFetcher', function () {
        return {
            fetching: false, failure: '', closest: '',
            itemId: '',
            init() {
                this.itemId = this.$el.dataset.itemId || '';
            },
            fetchSynopsis() {
                var giveFocus = focusKeeper(this.$el);
                this.fetching = true; this.failure = ''; this.closest = '';
                fetch(shelfUrl('/api/items/' + this.itemId + '/fetch-synopsis'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() } })
                    .then(answerFields)
                    .then(d => { this.fetching = false; if (d.ok) { document.body.dispatchEvent(new CustomEvent('shelfReloadWithToast', { detail: { message: t('Synopsis saved'), type: 'success', focus: 'item-synopsis' } })); } else { this.failure = d.message || failureSentence(); this.closest = d.closest || ''; giveFocus(); } })
                    .catch(err => { this.failure = failureSentence(err); this.fetching = false; giveFocus(); });
            }
        };
    });

    // item_detail.html — "Push to Hardcover" button
    Alpine.data('hardcoverPush', function () {
        return {
            hcPushing: false, hcResult: false,
            itemId: '',
            init() {
                this.itemId = this.$el.dataset.itemId || '';
            },
            push() {
                this.hcPushing = true; this.hcResult = false;
                fetch(shelfUrl('/api/hardcover/push/' + this.itemId), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() } })
                    .then(answerFields)
                    .then(d => { this.hcResult = d; this.hcPushing = false; if (d.ok) showToast(t('Synced to Hardcover')); })
                    .catch(() => { this.hcResult = { ok: false, message: t('Connection failed') }; this.hcPushing = false; });
            }
        };
    });

    // fragments/hardcover_search_results.html — per-result card (swapped into
    // discover.html's #hc-results via hx-get=/api/hardcover/search).
    // The book payload rides on the button's data-book attribute.
    Alpine.data('hcResultCard', function () {
        return {
            adding: false, added: false, error: '',
            init() {
                this.added = this.$el.dataset.added === '1';
            },
            addBook(ev) {
                this.adding = true; this.error = '';
                var d = JSON.parse(ev.currentTarget.dataset.book);
                fetch(shelfUrl('/api/hardcover/add-to-shelf'), {
                    method: 'POST',
                    headers: window.withReadingAs({ 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() }),
                    body: JSON.stringify(d)
                })
                    .then(answerFields)
                    .then(r => { this.adding = false; if (r.ok) { this.added = true; showToast(r.restored ? t('Restored from Trash') : t('Added to wishlist')); } else { this.error = r.message || failureSentence(); if (r.item_id) this.added = true; } })
                    .catch(err => { this.adding = false; this.error = failureSentence(err); });
            }
        };
    });

    // fragments/scan_result.html (status == 'not_found') — the manual entry
    // form, plus the "Copy from…" picker from issue #19. Several scan results
    // can sit on the page at once, so every DOM lookup is scoped to this
    // component's own root rather than the document.
    Alpine.data('manualAddForm', function () {
        var rootEl = null;
        var isPanel = false;
        var creatorLabels = {};
        var publisherLabels = {};
        // What "Copy from" may fill besides the type, which has its own rules.
        var COPY_FIELDS = ['authors', 'publisher', 'publish_year', 'platform',
                           'series_name', 'location_id'];

        function hasOption(sel, value) {
            return Array.prototype.some.call(sel.options, function (o) { return o.value === value; });
        }

        // The panel's opening media type. A nested Alpine component shadows
        // the parent's state name and inherits nothing from it, so reading
        // the <select> alone recovers only what the *server* marked selected
        // — which for a panel opened without `?from=` is the first option,
        // Book. A user whose Scan page has been set to DVD for months then
        // saw Book here and stored a Book on an unchanged submit.
        // Source: diff-review codex B2.
        function initialMediaType(sel) {
            if (!sel) return 'book';
            // A server prefill (`?from=<id>`) is an explicit answer about
            // this item and outranks the page's standing preference.
            var marked = sel.querySelector('option[selected]');
            if (marked) return marked.value;
            var stored = '';
            try {
                stored = localStorage.getItem('shelf_media_type') || '';
                if (stored === 'kids_book') {
                    stored = 'book';
                    localStorage.setItem('shelf_media_type', stored);
                }
            } catch (e) {
                stored = '';
            }
            // `auto` means "detect it from the barcode" and there is no
            // barcode here; a value that is not one of the options is
            // equally no answer. Both fall through to the first option.
            if (stored && stored !== 'auto' && hasOption(sel, stored)) return stored;
            return sel.value || 'book';
        }
        return {
            showForm: true,
            copyQuery: '', suggestions: [], copiedFrom: '', copyError: '', copyKept: false,
            searchTimer: 0,
            // The newest search and the newest pick. An older answer writes nothing.
            searchRun: 0, pickRun: 0,
            // Only the panel host binds this; the card's media type is fixed
            // by the scan and rendered server-side.
            mediaType: '',
            // On the panel a magazine gets the form for an issue (scan.html), while
            // Periodicals is on and nobody asked for the plain one.
            hasIssueForm: false, plainMagazine: false,
            get showsIssueForm() {
                return this.hasIssueForm && this.mediaType === 'magazine' && !this.plainMagazine;
            },
            get showsPlainMagazine() {
                return this.hasIssueForm && this.mediaType === 'magazine' && this.plainMagazine;
            },
            init() {
                var self = this;
                rootEl = this.$el;

                // Everything below is panel-only, and the gate is not
                // decoration: this same component is mounted by every
                // not_found card, and several can sit on one page at once.
                // A card host carries no data-creator-labels, so an
                // unguarded JSON.parse would throw inside init() and kill
                // the copy picker on every card; and one window listener per
                // instance would mean opening the panel mutates every card's
                // form.
                isPanel = !!rootEl.querySelector('[data-manual-host="panel"]');
                if (!isPanel) return;
                this.hasIssueForm = !!rootEl.querySelector('[data-issue-panel]');

                try {
                    creatorLabels = JSON.parse(rootEl.dataset.creatorLabels || '{}');
                } catch (e) {
                    creatorLabels = {};
                }
                try {
                    publisherLabels = JSON.parse(rootEl.dataset.publisherLabels || '{}');
                } catch (e) {
                    publisherLabels = {};
                }

                var sel = rootEl.querySelector('[name="media_type"]');
                this.mediaType = initialMediaType(sel);
                // x-model pushes state to the control after init(), but the
                // panel is also read by tests and by the platform :disabled
                // binding before that settles; keep the two in step here.
                if (sel) sel.value = this.mediaType;

                window.addEventListener('shelf:manual-add', function (e) {
                    var d = (e && e.detail) ? e.detail : {};
                    var title = rootEl.querySelector('[name="title"]');
                    if (title) title.value = d.title || '';
                    if (d.media_type) self.setMediaType(d.media_type);
                    var publication = rootEl.querySelector('[name="publication_title"]');
                    if (publication && d.title) publication.value = d.title;
                    if (title) title.focus();
                });
            },

            // The label follows the selected type on the panel. A getter
            // rather than a computed field — scanPage.modeConfig is the
            // precedent for one under the CSP build.
            get creatorLabel() {
                return creatorLabels[this.mediaType] || t('Author(s)');
            },
            get publisherLabel() {
                return publisherLabels[this.mediaType] || t('Publisher');
            },

            // The title goes in through a function, because it may hold `$&` (G206).
            get copiedLine() {
                var title = this.copiedFrom;
                if (!title) return '';
                return t('Copied fields from {title} — edit anything below before adding.')
                    .replace('{title}', function () { return title; });
            },

            // Every programmatic type change goes through here, so
            // this.mediaType, the select, the creator label and the platform
            // x-show/:disabled can never disagree with what is submitted.
            setMediaType(value) {
                if (!value) return;
                var sel = rootEl ? rootEl.querySelector('[name="media_type"]') : null;
                if (sel && !hasOption(sel, value)) return;
                this.mediaType = value;
            },
            onCopyInput() {
                var self = this;
                clearTimeout(this.searchTimer);
                this.searchRun += 1;
                this.copyError = '';
                var q = this.copyQuery.trim();
                if (q.length < 2) { this.suggestions = []; return; }
                this.searchTimer = setTimeout(function () { self.search(q); }, 200);
            },
            search(q) {
                var self = this;
                var run = this.searchRun;
                fetch(shelfUrl('/api/items/suggest?q=' + encodeURIComponent(q)), {
                    headers: { 'X-CSRF-Token': window.csrfToken() }
                })
                    .then(r => r.json())
                    .then(d => { if (run === self.searchRun) self.suggestions = Array.isArray(d) ? d : []; })
                    .catch(() => { if (run === self.searchRun) self.suggestions = []; });
            },
            pick(s) {
                var self = this;
                clearTimeout(this.searchTimer);
                this.searchRun += 1;
                var run = ++this.pickRun;
                this.suggestions = [];
                this.copyQuery = '';
                this.copyError = '';
                this.copyKept = false;
                this.copiedFrom = '';
                var before = this.currentFields();
                fetch(shelfUrl('/api/items/' + s.id + '/copy-template'), {
                    headers: { 'X-CSRF-Token': window.csrfToken() }
                })
                    .then(r => r.json())
                    .then(d => {
                        if (run !== self.pickRun) return;
                        if (!d || d.error) { self.copyError = t('Could not copy from that item.'); return; }
                        self.applyTemplate(d, before);
                        self.copiedFrom = s.title;
                    })
                    .catch(() => { if (run === self.pickRun) self.copyError = t('Could not copy from that item.'); });
            },
            // `before` is what currentFields() read at the pick. A field that no
            // longer holds that value was changed while the answer was out, so
            // it is left alone and `copyKept` says so.
            applyTemplate(d, before) {
                var root = rootEl;
                if (!root) return;
                var now = this.currentFields();
                var mt = root.querySelector('[name="media_type"]');
                // media_type applies only where the field is a <select> — a
                // feature test on the element, not a host flag.
                //
                // On the not_found CARD it is a hidden input fixed by the
                // scanner for this scan, and the platform select is rendered
                // from it server-side, so writing it here would silently
                // change the saved type with nothing on screen to show it.
                // The platform is then a field like the others.
                var choosesType = !!mt && mt.tagName === 'SELECT';
                var kept = false;
                COPY_FIELDS.forEach(function (name) {
                    if (name === 'platform' && choosesType) return;
                    if (d[name] === null || d[name] === undefined) return;
                    var el = root.querySelector('[name="' + name + '"]');
                    if (!el) return;
                    if (now[name] !== before[name]) { kept = true; return; }
                    el.value = d[name];
                });
                // On the PANEL the type is a select the user can see change, so
                // applying it is the point. Type and platform are one pair:
                // both are copied, an empty platform included, or neither. The
                // type goes through setMediaType rather than el.value: the
                // select carries x-model, and a direct assignment would leave
                // this.mediaType stale, so the creator label and the platform
                // x-show/:disabled would disagree with what gets submitted.
                if (choosesType && hasOption(mt, d.media_type)) {
                    if (now.media_type !== before.media_type || now.platform !== before.platform) {
                        kept = true;
                    } else {
                        this.setMediaType(d.media_type);
                        var platform = root.querySelector('[name="platform"]');
                        if (platform) platform.value = d.platform || '';
                    }
                }
                this.copyKept = kept;
            },
            // The value of every field a copy may fill, by name. The type is
            // the component's: the select follows it a moment later.
            currentFields() {
                var values = { media_type: this.mediaType };
                COPY_FIELDS.forEach(function (name) {
                    var el = rootEl ? rootEl.querySelector('[name="' + name + '"]') : null;
                    values[name] = el ? el.value : null;
                });
                return values;
            }
        };
    });

});
