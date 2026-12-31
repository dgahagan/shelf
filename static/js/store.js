/* Store Mode — offline "do I own this?" checks. See .devdocs/archive/completed/PWA_STORE_MODE.md.
 *
 * Library data lives in localStorage (fetched from /api/store/data whenever
 * online); scans are matched against it entirely client-side. Unknown books
 * queue in localStorage and flush to /api/store/queue when back online; any
 * other unknown barcode is only checked (`joinsQueue`). If
 * the browser refuses the write, the queue lives in memory until it syncs or
 * a later write succeeds, and the queue block says so.
 *
 * The cache holds two things: the active library's dataset (titles, authors,
 * owned/wishlist, what each item is, the shops' addresses) under DATA_KEY, in the short form of
 * `packData`, and — under ELSEWHERE_KEY — the owned codes
 * of the user's other libraries, by library name only (no titles). The second
 * only adds an "Also in <library>" line to a miss; it is written after the
 * first and is the one dropped when storage runs out.
 */
(function () {
    'use strict';

    // app.js's t(): Store Mode loads no app.js, so the same lookup lives here.
    var catalog = null;
    function t(message) {
        if (catalog === null) {
            var el = document.getElementById('i18n-catalog');
            try { catalog = el ? JSON.parse(el.textContent) : {}; } catch (e) { catalog = {}; }
        }
        return catalog[message] || message;
    }

    // The page carries the library and the user it was rendered for (D16).
    // The cached dataset is keyed by both, so a switch of library or of user
    // on this device never reads the other's titles; the queue is one list
    // whose entries each carry the library they were scanned in.
    var DATA_PREFIX = 'shelf-store-data';
    // Must not start with DATA_PREFIX: the sweep below and the E2E tests
    // count shelf-store-data* keys as the one dataset.
    var ELSEWHERE_PREFIX = 'shelf-store-elsewhere';
    var QUEUE_KEY = 'shelf-store-queue';
    // Codes an older queue held that were saved nowhere, by user. Kept at sign-out, as
    // the queue is: they are written down nowhere else.
    var NOT_SAVED_PREFIX = 'shelf-store-not-saved';
    var HOUSEHOLD_ID = parseInt(document.body.getAttribute('data-household-id'), 10);
    var USER_ID = parseInt(document.body.getAttribute('data-user-id'), 10);
    if (isNaN(HOUSEHOLD_ID)) HOUSEHOLD_ID = null;
    // A viewer may look, but the server refuses their queue. The page of an older
    // release does not say who may add; then a scan is queued as before.
    var MAY_ADD = document.body.getAttribute('data-may-add') !== '0';
    var DATA_KEY = DATA_PREFIX + ':' + HOUSEHOLD_ID + ':' + (isNaN(USER_ID) ? '' : USER_ID);
    var ELSEWHERE_KEY = ELSEWHERE_PREFIX + ':' + HOUSEHOLD_ID + ':' + (isNaN(USER_ID) ? '' : USER_ID);

    var index = {};            // normalized code -> {title, authors, owned, kind}
    var items = [];            // every item, also those with no code
    var searchTexts = null;    // items[n] as the search compares it; built on first use
    var elsewhere = {};        // normalized code -> [other library name, ...]
    var dataMeta = { generated_at: null, count: 0, barcodes: false };
    var refreshing = 0;        // list fetches that are out
    var refreshedAt = 0;       // when the list last came in
    var missRefreshAt = 0;     // when an unknown product last asked for it
    var MISS_REFRESH_MS = 5 * 60 * 1000;
    var priceLinks = [];       // [{name, url}], with {barcode} or {title} in the url
    var scanner = null;
    var lastScan = { code: null, at: 0 };
    var deferredInstall = null;
    var currentCode = null;    // the code the verdict card is showing
    var unsavedQueue = null;   // the queue, while storage lags behind it
    var trashed = {};          // codes of this library the server said are in Trash

    function $(id) { return document.getElementById(id); }

    function csrfToken() {
        var m = document.cookie.split('; ').find(function (r) { return r.indexOf('csrf_token=') === 0; });
        return m ? decodeURIComponent(m.split('=')[1]) : '';
    }

    function normalizeCode(raw) {
        return (raw || '').toUpperCase().replace(/[^0-9X]/g, '');
    }

    // --- Data cache -------------------------------------------------------

    function buildIndex(data) {
        index = {};
        items = data.items || [];
        priceLinks = data.price_links || [];   // absent from a list an older release stored
        searchTexts = null;
        items.forEach(function (item) {
            (item.codes || []).forEach(function (code) {
                // One code on two items: the one you own answers.
                if (index[code] && index[code].owned && !item.owned) return;
                index[code] = item;
            });
        });
        dataMeta = {
            generated_at: data.generated_at,
            count: data.count || 0,
            barcodes: !!data.barcodes,
        };
        // Absent from an older server, and from a list an older release stored.
        if (data.trashed) {
            trashed = {};
            data.trashed.forEach(function (code) { trashed[code] = true; });
        }
    }

    // The other forms of a 13-digit code, which the server sends beside it: an
    // ISBN-10, or a UPC of 12 digits.
    function shorterForms(code) {
        if (!/^\d{13}$/.test(code)) return [];
        if (code.charAt(0) === '0') return [code.slice(1)];
        if (code.slice(0, 3) !== '978') return [];
        var sum = 0;
        for (var i = 0; i < 9; i++) sum += (10 - i) * Number(code.charAt(3 + i));
        var check = (11 - sum % 11) % 11;
        return [code.slice(3, 12) + (check === 10 ? 'X' : check)];
    }

    // The dataset as it is stored: under half the size of the answer, so that a
    // large library fits in localStorage. Each item is a row, a kind is a place
    // in one list, and a code that `shorterForms` gives back is left out. There
    // is no `items` and no `count`, so a store.js from before this form (after a
    // downgrade) says that it has no data, and does not answer from an empty list.
    function packData(data) {
        var kinds = [];
        var places = {};
        var packed = {};
        Object.keys(data).forEach(function (k) {
            if (k !== 'items' && k !== 'count') packed[k] = data[k];
        });
        packed.rows = (data.items || []).map(function (item) {
            var kind = item.kind || '';
            if (!Object.prototype.hasOwnProperty.call(places, kind)) places[kind] = kinds.push(kind) - 1;
            var spare = {};
            (item.codes || []).forEach(function (code) {
                shorterForms(code).forEach(function (form) { spare[form] = true; });
            });
            return [item.title, item.authors || 0, item.owned ? 1 : 0, places[kind]].concat(
                (item.codes || []).filter(function (code) { return !spare[code]; }));
        });
        packed.kinds = kinds;
        return packed;
    }

    // Also reads the list an older store.js stored, which is the server's answer.
    function unpackData(stored) {
        if (!stored.rows) return stored;
        return {
            generated_at: stored.generated_at,
            barcodes: stored.barcodes,
            price_links: stored.price_links,
            trashed: stored.trashed,
            count: stored.rows.length,
            items: stored.rows.map(function (row) {
                var codes = row.slice(4);
                codes.slice().forEach(function (code) {
                    codes = codes.concat(shorterForms(code));
                });
                return {
                    title: row[0], authors: row[1] || null, owned: !!row[2],
                    kind: stored.kinds[row[3]], codes: codes,
                };
            }),
        };
    }

    // Rebuilt whole from each answer, never merged: a library the user left,
    // or a copy since traded away, must not linger in the note.
    function buildElsewhere(list) {
        elsewhere = {};
        (list || []).forEach(function (lib) {
            (lib.codes || []).forEach(function (code) {
                (elsewhere[code] = elsewhere[code] || []).push(lib.name);
            });
        });
    }

    // Every dataset but this library's, for this user, goes: the legacy
    // unkeyed one and any other library's or user's. localStorage is small
    // and a stale copy of another library's titles is worse than none.
    function dropForeignDatasets() {
        try {
            var doomed = [];
            for (var i = 0; i < localStorage.length; i++) {
                var k = localStorage.key(i);
                if (k && k.indexOf(DATA_PREFIX) === 0 && k !== DATA_KEY) doomed.push(k);
                else if (k && k.indexOf(ELSEWHERE_PREFIX) === 0 && k !== ELSEWHERE_KEY) doomed.push(k);
            }
            doomed.forEach(function (k) { localStorage.removeItem(k); });
        } catch (e) { /* storage unavailable */ }
    }

    // A queued scan from before libraries existed has no household_id. The
    // device then had one library, so the current one adopts it (D16).
    function adoptLegacyQueue() {
        var q = getQueue();
        var changed = false;
        q.forEach(function (e) {
            if (e.household_id === undefined || e.household_id === null) {
                e.household_id = HOUSEHOLD_ID;
                changed = true;
            }
        });
        if (changed) setQueue(q);
    }

    function loadLocalData() {
        try {
            var raw = localStorage.getItem(DATA_KEY);
            if (raw) buildIndex(unpackData(JSON.parse(raw)));
        } catch (e) { /* corrupted cache — refresh will replace it */ }
        // Its own try: a corrupt note cache must not cost the own index.
        try {
            var rawElsewhere = localStorage.getItem(ELSEWHERE_KEY);
            if (rawElsewhere) buildElsewhere(JSON.parse(rawElsewhere));
        } catch (e) { /* corrupted cache — refresh will replace it */ }
    }

    // The page's library and user are those it was rendered for, which a
    // page left open (or served offline from the service worker) can outlive:
    // the active library may have been switched in another tab. The dataset
    // answers for the server's active library and names it, so the page
    // adopts that library before it writes anything — another library's
    // titles are never stored under this key or shown as this library's.
    // What the page shows then follows the server: the index, the status
    // line and the verdict card on screen are that library's, and new scans
    // queue under it. Scans already queued keep the library they were made
    // in; the next flush answers them 409 and says to switch back.
    function adoptIdentity(data) {
        var hid = data.household_id;
        var uid = data.user_id;
        if (typeof hid !== 'number' || typeof uid !== 'number') return false;
        if (hid === HOUSEHOLD_ID && uid === USER_ID) return false;
        HOUSEHOLD_ID = hid;
        USER_ID = uid;
        DATA_KEY = DATA_PREFIX + ':' + HOUSEHOLD_ID + ':' + USER_ID;
        ELSEWHERE_KEY = ELSEWHERE_PREFIX + ':' + HOUSEHOLD_ID + ':' + USER_ID;
        document.body.setAttribute('data-household-id', String(HOUSEHOLD_ID));
        document.body.setAttribute('data-user-id', String(USER_ID));
        dropForeignDatasets();
        trashed = {};
        loadNotSaved();
        return true;
    }

    function refreshData() {
        if (!navigator.onLine) return Promise.resolve();
        refreshing++;
        return fetch(shelfUrl('/api/store/data'), { headers: { 'Accept': 'application/json' } })
            .then(function (r) { if (!r.ok) throw new Error(r.status); return r.json(); })
            .then(function (data) {
                var switched = adoptIdentity(data);
                var others = data.elsewhere || [];
                var own = {};
                Object.keys(data).forEach(function (k) { if (k !== 'elsewhere') own[k] = data[k]; });
                // Index the answer before storing it: a refused write then
                // costs only the offline copy.
                buildIndex(own);
                buildElsewhere(others);
                refreshedAt = Date.now();
                // The own dataset is stored first. The other libraries' codes
                // come second and, if storage is full, are the ones dropped: a
                // later offline reload then shows no note rather than a stale
                // one. The quota is one budget for the whole origin, so the
                // codes stored by an earlier visit can be what makes the own
                // write throw. Those are the expendable bytes: free them and
                // retry once, or the own dataset would stay stale on every
                // later refresh while the note kept its space.
                var ownJson = JSON.stringify(packData(own));
                var ownStored = false;
                try {
                    try { localStorage.setItem(DATA_KEY, ownJson); }
                    catch (e) {
                        localStorage.removeItem(ELSEWHERE_KEY);
                        localStorage.setItem(DATA_KEY, ownJson);
                    }
                    ownStored = true;
                } catch (e) { /* storage full or unavailable */ }
                try {
                    if (ownStored && others.length) {
                        localStorage.setItem(ELSEWHERE_KEY, JSON.stringify(others));
                    } else if (!others.length) {
                        localStorage.removeItem(ELSEWHERE_KEY);
                    }
                } catch (e) {
                    try { localStorage.removeItem(ELSEWHERE_KEY); } catch (e2) { /* storage unavailable */ }
                }
                // The card of a product follows the new list too: the item may
                // have been added since the last one.
                if (currentCode && (switched || barcodeClass(currentCode) !== 'book')) {
                    renderVerdict(currentCode);
                }
                renderSearch();
                updateStatus();
            })
            .catch(function () { updateStatus(); })
            .then(function () { refreshing--; });
    }

    // An unknown product may only be new since the list was fetched. A book does
    // not need this: the server answers its queued scan.
    function refreshAfterMiss() {
        var now = Date.now();
        if (!navigator.onLine || refreshing) return;
        if (now - Math.max(refreshedAt, missRefreshAt) < MISS_REFRESH_MS) return;
        missRefreshAt = now;
        refreshData();
    }

    // --- Queue ------------------------------------------------------------

    function storedQueue() {
        try { return JSON.parse(localStorage.getItem(QUEUE_KEY)) || []; }
        catch (e) { return []; }   // corrupted, blocked, or no localStorage at all
    }

    function getQueue() {
        return unsavedQueue || storedQueue();
    }

    // Never throws: a scan must not be lost because storage is full or
    // blocked. A scan matters more than the other libraries' codes, so those
    // are freed for one retry; after that the queue is kept in memory, and
    // every later write tries storage again.
    function setQueue(q) {
        var json = JSON.stringify(q);
        try {
            try { localStorage.setItem(QUEUE_KEY, json); }
            catch (e) {
                localStorage.removeItem(ELSEWHERE_KEY);
                localStorage.setItem(QUEUE_KEY, json);
            }
            unsavedQueue = null;
        } catch (e) {
            unsavedQueue = q;
        }
        renderQueue();
    }

    // Whether a queued scan exists only in memory. A refused removal leaves
    // extra entries in storage, which is not that. A stored entry with no
    // library is from before libraries and belongs to this one.
    function hasUnsavedScan() {
        if (!unsavedQueue) return false;
        var saved = storedQueue();
        return unsavedQueue.some(function (e) {
            return !saved.some(function (s) {
                var hid = (s.household_id === undefined || s.household_id === null)
                    ? HOUSEHOLD_ID : s.household_id;
                return s.isbn === e.isbn && hid === e.household_id;
            });
        });
    }

    // Queue identity is (household_id, isbn): the same book scanned in two
    // libraries is two pending scans.
    function isQueued(code) {
        return getQueue().some(function (e) {
            return e.isbn === code && e.household_id === HOUSEHOLD_ID;
        });
    }

    function enqueue(code) {
        var q = getQueue();
        if (isQueued(code)) return;
        q.push({ isbn: code, at: new Date().toISOString(), household_id: HOUSEHOLD_ID });
        setQueue(q);
    }

    // One flush in flight at a time. A caller that arrives while it is out
    // gets the same promise; a scan made mid-flight is enqueued and picked up
    // by the next round. The drain stops on an empty queue or a failed
    // round. A round that removed nothing blocks its library for the rest of
    // the flush, as a 409 does (so a code the server answers but the client
    // cannot match never loops, and never holds back another library).
    var inflight = null;

    function flushQueue() {
        if (inflight) return inflight;
        if (!getQueue().length || !navigator.onLine) return Promise.resolve();
        $('sync-hint').classList.add('hidden');

        var totals = { unreadable: 0, restored: 0, rounds: 0 };
        // Libraries whose batch the server refused (409) during this flush:
        // not retried this flush, and never allowed to hold back the others.
        var blocked = {};
        var settle;
        inflight = new Promise(function (resolve) { settle = resolve; });

        function stop() {
            // Cleared here, in the callback that decides to stop, so a scan
            // event never sees a settled promise still parked in `inflight`.
            inflight = null;
            if (totals.rounds) {
                showSyncResult(totals.unreadable, totals.restored);
                updateStatus();
            } else {
                renderQueue();
            }
            settle();
        }

        // The next batch to send: up to 50 entries of one library, this
        // library's first, skipping any library already refused.
        function nextBatch() {
            var q = getQueue().filter(function (e) { return !blocked[e.household_id]; });
            if (!q.length) return null;
            var hid = q.some(function (e) { return e.household_id === HOUSEHOLD_ID; })
                ? HOUSEHOLD_ID : q[0].household_id;
            return { hid: hid, entries: q.filter(function (e) { return e.household_id === hid; }).slice(0, 50) };
        }

        function round() {
            var next = nextBatch();
            if (!next || !navigator.onLine) { stop(); return; }
            flushRound(next.entries, next.hid, totals, blocked).then(function (removed) {
                totals.rounds++;
                if (removed === 0) blocked[next.hid] = true;
                if (nextBatch()) round();
                else stop();
            }, stop);
        }

        round();
        return inflight;
    }

    // The answers to a queued scan that put it on the wishlist now.
    var NEW_WISH = ['wishlisted', 'added_bare'];

    // Send one batch and index what the server says about each code. The
    // server echoes the string sent as `code` and the row's real `owned` on
    // every result, so there is no per-status branch here: every answered
    // code is indexed under what was sent and under its ISBN-13, and dropped
    // from the queue by what was sent. A failed round throws before anything
    // is written (G137), so the index only ever holds answers. `unknown` holds the
    // codes that are no book's and that the library does not know. An older copy of
    // this script queued them. They leave the queue too, are saved nowhere, and are
    // named on screen, since the queue was the only record of them.
    function flushRound(batch, hid, totals, blocked) {
        var isbns = batch.map(function (e) { return e.isbn; });
        return fetch(shelfUrl('/api/store/queue'), {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': csrfToken() },
            body: JSON.stringify({ isbns: isbns, household_id: hid }),
        }).then(function (r) {
            if (r.status === 409) {
                // The server is in another library than these scans were made
                // in. Keep them (G73), say why, and carry on with the rest.
                return r.json().catch(function () { return null; }).then(function (body) {
                    if (!body || body.error !== 'library_mismatch') throw new Error(r.status);
                    blocked[hid] = true;
                    var hint = $('sync-hint');
                    hint.textContent = t('These scans were made in another library. Switch to it to sync them.');
                    hint.classList.remove('hidden');
                    return { results: [], mismatch: true };
                });
            }
            // Without a session the request ends on the sign-in page, with a 200 (G117).
            var signedOut = r.redirected || r.status === 401;
            if (signedOut || r.status === 403) {
                var hint = $('sync-hint');
                return r.json().catch(function () { return null; }).then(function (body) {
                    hint.textContent = signedOut
                        ? t('Sign in to Shelf to sync your queued scans.')
                        : body && body.error === 'feature_disabled'
                            ? t('Store Mode is turned off on this Shelf. Your queued scans are kept.')
                            : t('Your role in this library cannot add to the wishlist. Your queued scans are kept.');
                    hint.classList.remove('hidden');
                    throw new Error('auth');
                });
            }
            if (!r.ok) throw new Error(r.status);
            return r.json();
        }).then(function (data) {
            var handled = {};
            var wished = {};
            (data.results || []).forEach(function (res) {
                if (res.status === 'unreadable') totals.unreadable++;
                if (res.status === 'restored') totals.restored++;
                var key = normalizeCode(res.code || res.isbn);
                handled[key] = true;
                if (hid !== HOUSEHOLD_ID) return;
                var entry = {
                    title: res.title || ('ISBN ' + res.isbn),
                    authors: null,
                    owned: !!res.owned,
                };
                if (NEW_WISH.indexOf(res.status) !== -1) wished[key] = true;
                var isbnKey = normalizeCode(res.isbn);
                // New here, so the title search must find it as well.
                if (!index[key] && !index[isbnKey]) {
                    items.push(entry);
                    searchTexts = null;
                }
                if (key) index[key] = entry;
                if (isbnKey) index[isbnKey] = entry;
            });
            var unknown = {};
            var inTrash = data.trashed || [];   // absent from an older server
            (data.unknown || []).forEach(function (code) {
                unknown[normalizeCode(code)] = handled[normalizeCode(code)] = true;
                if (hid === HOUSEHOLD_ID && inTrash.indexOf(code) !== -1) trashed[normalizeCode(code)] = true;
            });
            // Written down before they leave the queue.
            if ((data.unknown || []).length) addNotSaved(data.unknown, inTrash);
            var before = getQueue();
            var after = before.filter(function (e) {
                return !(e.household_id === hid && handled[normalizeCode(e.isbn)]);
            });
            setQueue(after);
            // The card still showing a code this round answered now shows
            // the server's answer. A card moved on to another code is left
            // alone (G39: prove ownership before writing).
            if (hid === HOUSEHOLD_ID && currentCode && handled[currentCode] && (index[currentCode] || unknown[currentCode])) {
                var titleBefore = $('verdict-title').textContent;
                renderVerdict(currentCode);
                // Without this, the card reads as if the wish was there before.
                if (wished[currentCode]) $('verdict-note').textContent = t('Just added to your wishlist.');
                sayVerdict(titleBefore);
            }
            return before.length - after.length;
        });
    }

    // An ISBN that failed its check digit is still saved, as a titled
    // wishlist row with no ISBN. Say so: the queue block that would otherwise
    // carry the news hides itself the moment the flush empties it.
    function showSyncResult(unreadable, restored) {
        var el = $('sync-result');
        if (!el) return;
        var parts = [];
        if (unreadable) {
            parts.push(unreadable === 1
                ? t("1 barcode didn't scan cleanly — saved to your wishlist to fix later.")
                : t("{count} barcodes didn't scan cleanly — saved to your wishlist to fix later.").replace('{count}', unreadable));
        }
        if (restored) {
            parts.push(restored === 1
                ? t('1 restored from Trash.')
                : t('{count} restored from Trash.').replace('{count}', restored));
        }
        if (!$('not-saved')) parts = parts.concat(notSavedLines().join('. ') || []);   // an older copy of the page
        if (!parts.length) { el.classList.add('hidden'); el.textContent = ''; return; }
        el.textContent = parts.join(' ');
        el.classList.remove('hidden');
    }

    // The codes of an older queue that were saved nowhere. The line stays, also over a
    // reload, until it is dismissed or something new is scanned.
    var notSaved = { codes: [], trashed: [] };

    function notSavedKey() { return NOT_SAVED_PREFIX + ':' + (isNaN(USER_ID) ? '' : USER_ID); }

    function loadNotSaved() {
        var stored = null;
        try { stored = JSON.parse(localStorage.getItem(notSavedKey())); } catch (e) { /* corrupted or blocked */ }
        notSaved = {
            codes: stored && Array.isArray(stored.codes) ? stored.codes : [],
            trashed: stored && Array.isArray(stored.trashed) ? stored.trashed : [],
        };
        renderNotSaved();
    }

    // If the browser refuses the write, the line lives as long as the page.
    function setNotSaved(codes, inTrash) {
        notSaved = { codes: codes, trashed: inTrash };
        try {
            if (codes.length) localStorage.setItem(notSavedKey(), JSON.stringify(notSaved));
            else localStorage.removeItem(notSavedKey());
        } catch (e) { /* storage full or unavailable */ }
        renderNotSaved();
    }

    function addNotSaved(codes, inTrash) {
        function join(old, more) {
            return old.concat(more.filter(function (c) { return old.indexOf(c) === -1; }));
        }
        setNotSaved(join(notSaved.codes, codes), join(notSaved.trashed, inTrash));
    }

    function clearNotSaved() {
        if (notSaved.codes.length) setNotSaved([], []);
    }

    // True of every code the server did not save: a disc, a misread, a magazine, eight digits.
    function notSavedLines() {
        var rest = notSaved.codes.filter(function (c) { return notSaved.trashed.indexOf(c) === -1; });
        var lines = [];
        if (rest.length) {
            lines.push(t('Older scans that were not saved: {codes}').replace('{codes}', rest.join(', ')));
        }
        if (notSaved.trashed.length) {
            lines.push(t('Not saved, because the item is in Trash: {codes}').replace('{codes}', notSaved.trashed.join(', ')));
        }
        return lines;
    }

    function renderNotSaved() {
        var box = $('not-saved');
        if (!box) { showSyncResult(0, 0); return; }   // an older copy of the page
        var text = notSavedLines().join('. ');
        box.classList.toggle('hidden', !text);
        // Written only when it changes: written again, it is spoken again.
        if ($('not-saved-text').textContent !== text) $('not-saved-text').textContent = text;
    }

    function renderQueue() {
        var q = getQueue();
        $('queue-section').classList.toggle('hidden', q.length === 0);
        $('queue-count').textContent = q.length;
        var list = $('queue-list');
        list.textContent = '';
        q.forEach(function (e) {
            var li = document.createElement('li');
            li.textContent = e.isbn;
            list.appendChild(li);
        });
        // Absent when the service worker serves an older copy of the page.
        var unsaved = $('queue-unsaved');
        if (unsaved) unsaved.classList.toggle('hidden', !hasUnsavedScan());
    }

    // --- Verdict ----------------------------------------------------------

    // The last digit of an EAN-13, from the twelve before it.
    function checkDigit(ean) {
        var sum = 0;
        for (var i = 0; i < 12; i++) sum += Number(ean.charAt(i)) * (i % 2 ? 3 : 1);
        return String((10 - sum % 10) % 10);
    }

    // What a code is, by its digits alone. 'book' takes everything that is not
    // clearly something else, so an odd code is still kept for the server.
    function barcodeClass(code) {
        // EAN-8 or UPC-E, on small goods: never a book.
        if (/^\d{8}$/.test(code)) return 'short';
        // A magazine's code can carry the 2 or 5 digits printed beside it.
        var magazine = /^977\d{10}(\d{2}|\d{5})?$/.test(code);
        if (!magazine && (!/^\d{12,13}$/.test(code) || /^97[89]\d{10}$/.test(code))) return 'book';
        var ean = magazine ? code.slice(0, 13) : (code.length === 12 ? '0' + code : code);
        if (checkDigit(ean) !== ean.charAt(12)) return 'misread';
        return magazine ? 'magazine' : 'product';
    }

    // Whether an unknown code is put on the wishlist by itself. THE place to
    // change that for discs, games and music: add 'product' here, and the card
    // stops saying "Not saved". People scan many discs only to check them. The
    // server files none of them, so change that first (`store_queue` in
    // app/routers/store.py).
    function joinsQueue(code) {
        return MAY_ADD && barcodeClass(code) === 'book';
    }

    // How long the card of a new code waits for the answer to its sync before it is said.
    var ANSWER_MS = 600;
    var sayLater = null;   // the timer, while the card is not said yet

    function showVerdict(rawCode) {
        var code = normalizeCode(rawCode);
        if (!code) return;
        currentCode = code;
        clearNotSaved();
        if (renderVerdict(code)) { sayVerdict(); return; }
        if (!joinsQueue(code)) {
            if (trashed[code] && navigator.onLine) { askAboutTrash(code); return; }
            sayVerdict();
            refreshAfterMiss();
            return;
        }

        var note = $('verdict-note');
        var added = !isQueued(code);
        if (!added) {
            note.textContent = t('Already queued for your wishlist.');
        } else {
            enqueue(code);
            note.textContent = navigator.onLine
                ? t('Added to sync queue — syncing now…')
                : t('Queued — will be added to your wishlist when back online.');
        }
        if (added && navigator.onLine) {
            // The answer often comes at once, and then it is the only thing to say.
            clearTimeout(sayLater);
            sayLater = setTimeout(sayVerdict, ANSWER_MS);
            flushQueue();
        } else {
            sayVerdict();
        }
    }

    // The item may have been restored since the list came in, so the server is asked each
    // time. The card says In Trash until the answer corrects it, and is said once: with
    // the answer, or after ANSWER_MS. An answer that changes it later is said again.
    function askAboutTrash(code) {
        clearTimeout(sayLater);
        sayLater = setTimeout(sayVerdict, ANSWER_MS);
        var label = $('verdict-label').textContent;
        refreshData().then(function () {
            if (currentCode !== code) return;
            if (sayLater !== null || $('verdict-label').textContent !== label) sayVerdict();
        });
    }

    // The card for a screen reader, without the author. Called for every check, also
    // of the same barcode again, which leaves the card as it was. The answer to a sync
    // passes the title the card had. It is left out if it was said already.
    function sayVerdict(titleSaid) {
        if (sayLater !== null) titleSaid = '';
        clearTimeout(sayLater);
        sayLater = null;
        if (!window.shelfAnnounce) return;   // a page cached before announce.js
        var words = ['verdict-label', 'verdict-title', 'verdict-kind', 'verdict-also-in', 'verdict-note']
            .map(function (id) { return $(id) ? $(id).textContent : ''; });
        if (titleSaid && words[1] === titleSaid) words[1] = '';
        window.shelfAnnounce(words.filter(Boolean).join('. '));
    }

    // Paint the card for `code` from the index. No queueing, no flush —
    // safe to call again when a flush answers the code on screen. Returns
    // whether the code is in the library.
    function renderVerdict(code) {
        var card = $('verdict');
        var label = $('verdict-label');
        var title = $('verdict-title');
        var authors = $('verdict-authors');
        var note = $('verdict-note');
        var kind = $('verdict-kind');   // absent on an older copy of the page
        var alsoIn = $('verdict-also-in');

        // Cleared on every call: a flush re-renders currentCode, and a note
        // for one code must never survive onto another code's card.
        alsoIn.textContent = '';
        alsoIn.classList.add('hidden');

        card.classList.remove('hidden', 'border-shelf-success', 'border-shelf-warning', 'border-shelf-border',
                              'bg-shelf-success/10', 'bg-shelf-warning/10', 'bg-shelf-card');
        label.classList.remove('text-shelf-success', 'text-shelf-warning', 'text-shelf-muted');
        title.textContent = ''; authors.textContent = ''; note.textContent = '';

        renderPriceLinks();
        var hit = index[code];
        if (kind) {
            kind.textContent = (hit && hit.kind) || '';
            kind.classList.toggle('hidden', !kind.textContent);
        }
        if (hit && hit.owned) {
            card.classList.add('border-shelf-success', 'bg-shelf-success/10');
            label.classList.add('text-shelf-success');
            label.textContent = t('OWNED');
            title.textContent = hit.title;
            authors.textContent = hit.authors || '';
        } else if (hit) {
            card.classList.add('border-shelf-warning', 'bg-shelf-warning/10');
            label.classList.add('text-shelf-warning');
            label.textContent = t('ON WISHLIST');
            title.textContent = hit.title;
            authors.textContent = hit.authors || '';
        } else {
            card.classList.add('border-shelf-border', 'bg-shelf-card');
            label.classList.add('text-shelf-muted');
            var type = barcodeClass(code);
            title.textContent = (type === 'book' ? t('ISBN {code}') : t('Barcode {code}')).replace('{code}', code);
            // Four cards with no verdict, because there is none to give.
            label.textContent = '';
            if (type === 'misread') {
                note.textContent = t('This barcode was not read correctly. Scan it again.');
                return false;
            }
            if (type === 'magazine') {
                note.textContent = t('A magazine barcode does not say which issue it is. Search your titles below.');
                return false;
            }
            if (type === 'short') {
                note.textContent = t('Shelf cannot check a barcode of eight digits. Search your titles below.');
                return false;
            }
            if (type === 'product' && !dataMeta.barcodes) {
                note.textContent = noBarcodesText();
                return false;
            }
            label.textContent = trashed[code] ? t('IN TRASH') : t('NOT IN LIBRARY');
            if (trashed[code]) {
                note.textContent = t('Not saved, because the item is in Trash. You can restore it there.');
            } else if (!joinsQueue(code)) {
                note.textContent = type === 'book' && isQueued(code)   // before the role changed
                    ? t('Already queued for your wishlist.')
                    : type === 'book' ? t('Not saved, because you can only look in this library.')
                    : t('Not saved. The same title can have another barcode, so search your titles below.');
            }
            var names = elsewhere[code];
            if (names && names.length) {
                alsoIn.textContent = t('Also in {libraries}').replace('{libraries}', function () {
                    return names.join(', ');   // a function: a '$&' in a name stays literal
                });
                alsoIn.classList.remove('hidden');
            }
        }
        return !!hit;
    }

    // The list on the device is from an older release, or there is none.
    function noBarcodesText() {
        return t('This device has no list of your discs, games and music yet. Open Store Mode once while it can reach Shelf.');
    }

    // --- Title search -----------------------------------------------------
    // Runs on the device only, over this library's list.

    var SEARCH_SHOWN = 10;
    var searchTimer = null;
    var sayFoundTimer = null;
    var byTitle = new Intl.Collator(undefined, { numeric: true });   // season 2 before season 10

    // The main part of `fold` in app/services/word_search.py: no case, accents
    // or punctuation, "&" as "and", one space around each word.
    function fold(text) {
        return ' ' + String(text || '').toLowerCase().normalize('NFKD')
            .replace(/[\u0300-\u036f\u0483-\u0489\u0591-\u05c7\u0610-\u061a\u064b-\u065f\u0670\u06d6-\u06ed\u20d0-\u20ff\ufe00-\ufe0f]/g, '')
            .normalize('NFC')
            .replace(/[\u0142\u00f8\u0111\u00e6\u0153\u00df\u0131]/g, function (c) {
                return { '\u0142': 'l', '\u00f8': 'o', '\u0111': 'd', '\u00e6': 'ae',
                         '\u0153': 'oe', '\u00df': 'ss', '\u0131': 'i' }[c];
            })
            .replace(/&/g, ' and ')
            // "L'\u00e9t\u00e9" is two words, "O'Connor" is one.
            .replace(/(^|[^a-z0-9])(l|d|j|n|s|c|m|t|qu|un|all|dall|dell|nell|sull|quell)['\u2019\u2018\u02bc`](?=[a-z0-9])/g, '$1$2 ')
            .replace(/\b([a-z]\.)\s+(?=[a-z]\.)/g, '$1')   // "J. R. R." as "J.R.R."
            .replace(/['\u2019\u2018\u02bc`".\u201c\u201d\u201e\u200c\u200d]/g, '')
            .replace(/[\u0000-\u002f\u003a-\u0060\u007b-\u00bf\u2000-\u206f\u3000-\u3004\u3008-\u3020\u30fb]+/g, ' ')
            .trim() + ' ';
    }

    // Chinese, Japanese, Thai, Lao, Khmer and Burmese put no space between words.
    var UNSPACED = /[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3040-\u30ff\u3400-\u9fff]/;

    // Every typed word starts a word of the title or the author. The very title
    // comes first, so that the limit cannot hide it, then what you own.
    function searchItems(query) {
        var phrase = fold(query);
        var words = phrase.trim().split(' ').filter(Boolean);
        if (!words.length) return null;
        if (!searchTexts) {
            searchTexts = items.map(function (item) {
                var title = fold(item.title);
                return { title: title, all: title + fold(item.authors) };
            });
        }
        var found = [];
        searchTexts.forEach(function (text, n) {
            var all = words.every(function (w) {
                return text.all.indexOf(UNSPACED.test(w) ? w : ' ' + w) !== -1;
            });
            if (!all) return;
            var rank = (text.title === phrase ? 0 : 4) + (items[n].owned ? 0 : 2)
                + (text.title.indexOf(phrase.trimEnd()) === 0 ? 0 : 1);
            found.push({ item: items[n], rank: rank, title: text.title });
        });
        found.sort(function (a, b) {
            return a.rank - b.rank || byTitle.compare(a.title, b.title);
        });
        return found.map(function (f) { return f.item; });
    }

    function renderSearch() {
        var input = $('title-search');
        if (!input) return;   // an older copy of the page
        var list = $('title-results');
        var note = $('title-search-note');
        var found = searchItems(input.value);
        var text = '';
        list.textContent = '';
        list.classList.toggle('hidden', !found || !found.length);
        (found || []).slice(0, SEARCH_SHOWN).forEach(function (item) {
            var li = document.createElement('li');
            var title = document.createElement('p');
            var about = document.createElement('p');
            title.className = 'text-sm text-shelf-text wrap-anywhere';
            about.className = 'text-xs text-shelf-muted wrap-anywhere';
            title.textContent = item.title;
            about.textContent = [item.kind, item.authors, item.owned ? t('Owned') : t('On wishlist')]
                .filter(Boolean).join(' · ');
            li.appendChild(title);
            li.appendChild(about);
            list.appendChild(li);
        });
        if (found && found.length > SEARCH_SHOWN) {
            text = t('and {count} more').replace('{count}', found.length - SEARCH_SHOWN);
        } else if (found && !found.length) {
            text = dataMeta.barcodes
                ? t('No title on this device matches. Check the spelling.')
                : noBarcodesText();
        }
        // Written only when it changes: written again, it is spoken again.
        if (note.textContent !== text) note.textContent = text;
        note.classList.toggle('hidden', !text);
        renderPriceLinks();
    }

    // How many titles the search found, for a screen reader. Not in renderSearch, which
    // runs while somebody types: `wait` lets the typing end. The note loses its mark
    // here, and not in the page, because an older copy of this script needs it.
    function sayFound(wait) {
        clearTimeout(sayFoundTimer);
        if (!window.shelfAnnounce) return;   // a page cached before announce.js
        sayFoundTimer = setTimeout(function () {
            var found = searchItems($('title-search').value);
            if (!found) return;
            window.shelfAnnounce(!found.length ? $('title-search-note').textContent
                : (found.length === 1 ? t('{count} item') : t('{count} items')).replace('{count}', found.length));
        }, wait);
    }

    // --- Price links ------------------------------------------------------
    // Plain links to a shop: nothing is sent until one is opened, and the phone
    // then goes there itself, so they work where Shelf cannot be reached.

    // The address with its values in place, or '' when one of them is not known.
    function filledIn(url, values) {
        var whole = /^https?:\/\//i.test(url);
        var filled = String(url).replace(/\{(barcode|title)\}/g, function (match, key) {
            // Half an emoji, which encodeURIComponent throws on, is left out.
            var value = (values[key] || '').replace(/[\ud800-\udfff]/gu, '');
            if (!value) whole = false;
            return encodeURIComponent(value);
        });
        return whole ? filled : '';
    }

    // The code as a shop lists it: without the 2 or 5 digits printed beside it, an
    // ISBN-10 as the ISBN-13 of the barcode, a UPC without the zero in front.
    function shopCode(code) {
        var parts = /^(\d{12,13})(\d{2}|\d{5})$/.exec(code);
        if (parts && checkDigit(parts[1].padStart(13, '0')) === parts[1].slice(-1)) code = parts[1];
        if (code.length === 10) {
            var isbn = '978' + code.slice(0, 9);
            isbn += checkDigit(isbn);
            if (shorterForms(isbn)[0] === code) code = isbn;
        }
        return code.replace(/^0(?=\d{12}$)/, '');
    }

    function renderPriceLinks() {
        var hit = index[currentCode];
        var search = $('title-search');
        // A misread code names nothing.
        var code = currentCode && (hit || barcodeClass(currentCode) !== 'misread')
            ? shopCode(currentCode) : '';
        // "Unknown \u2014 ISBN 978\u2026" is what an item is called until Shelf knows its title.
        var title = hit && !/\d{10}/.test(hit.title) ? hit.title : '';
        fillPriceLinks($('price-links'), { barcode: code, title: title });
        fillPriceLinks($('title-price-links'), { title: search ? search.value.trim() : '' });
    }

    function fillPriceLinks(box, values) {
        if (!box) return;   // an older copy of the page
        var online = navigator.onLine;
        var links = priceLinks.map(function (link) {
            return { name: link.name, url: filledIn(link.url, values) };
        }).filter(function (link) { return link.url; });
        // Drawn only when it changes, so that a refresh does not take away a
        // link that is about to be tapped.
        var state = JSON.stringify([online, links]);
        if (box.getAttribute('data-state') === state) return;
        box.setAttribute('data-state', state);
        box.classList.toggle('hidden', !links.length);
        box.querySelector('[data-price-label]').classList.toggle('hidden', !online);
        box.querySelector('[data-price-offline]').classList.toggle('hidden', online);
        var list = box.querySelector('[data-price-list]');
        list.textContent = '';
        if (!online) return;
        links.forEach(function (link) {
            var a = document.createElement('a');
            a.href = link.url;
            a.target = '_blank';
            a.rel = 'noopener noreferrer';
            a.className = 'py-2 text-shelf-accent2 hover:underline wrap-anywhere';
            a.textContent = link.name;
            list.appendChild(a);
        });
    }

    // --- Camera -----------------------------------------------------------

    function toggleCamera() {
        var btn = $('camera-toggle');
        var readerEl = $('reader');
        var zxingEl = $('store-zxing-container');
        if (scanner) {
            scanner.stop().catch(function () {}).then(function () {
                scanner = null;
                readerEl.classList.add('hidden');
                zxingEl.classList.add('hidden');
                btn.textContent = t('Scan with Camera');
            });
            return;
        }
        scanner = window.createBarcodeScanner({
            html5ElId: 'reader',
            videoEl: 'store-zxing-video',
            html5Config: { fps: 10, qrbox: { width: 240, height: 140 } },
            onDecode: function (decoded) {
                var now = Date.now();
                if (decoded === lastScan.code && now - lastScan.at < 3000) return;
                lastScan = { code: decoded, at: now };
                if (navigator.vibrate) navigator.vibrate(60);
                showVerdict(decoded);
            }
        });
        var activeEl = scanner.engine === 'zxing' ? zxingEl : readerEl;
        activeEl.classList.remove('hidden');
        btn.textContent = t('Stop Camera');
        scanner.start().catch(function () {
            readerEl.classList.add('hidden');
            zxingEl.classList.add('hidden');
            btn.textContent = t('Scan with Camera');
            scanner = null;
            var note = $('verdict-note');
            var card = $('verdict');
            card.classList.remove('hidden');
            card.classList.add('border-shelf-border');
            note.textContent = t('Camera unavailable — use manual entry.');
            if (window.shelfAnnounce) window.shelfAnnounce(note.textContent, true);
        });
    }

    // --- PWA install ------------------------------------------------------
    // Chrome never reliably shows its own install banner; capture the event
    // and surface a button instead. Browsers without the event (iOS Safari,
    // already-installed, untrusted origin) simply never reveal the button.

    window.addEventListener('beforeinstallprompt', function (e) {
        e.preventDefault();
        deferredInstall = e;
        var btn = $('install-app');
        if (btn) btn.classList.remove('hidden');
    });

    window.addEventListener('appinstalled', function () {
        deferredInstall = null;
        var btn = $('install-app');
        if (btn) btn.classList.add('hidden');
    });

    function promptInstall() {
        if (!deferredInstall) return;
        var evt = deferredInstall;
        deferredInstall = null;
        $('install-app').classList.add('hidden');
        evt.prompt();
    }

    // --- Status -----------------------------------------------------------

    function updateStatus() {
        var online = navigator.onLine;
        var dot = $('net-dot');
        dot.classList.toggle('bg-shelf-success', online);
        dot.classList.toggle('bg-shelf-error', !online);
        dot.classList.remove('bg-shelf-muted');

        var parts = [];
        parts.push(dataMeta.count > 0 ? (dataMeta.count === 1 ? t('{count} title cached') : t('{count} titles cached')).replace('{count}', dataMeta.count) : t('No library data cached yet'));
        if (dataMeta.generated_at) {
            parts.push(t('synced {when}').replace('{when}', new Date(dataMeta.generated_at).toLocaleString()));
        }
        parts.push(online ? t('online') : t('offline'));
        $('status-line').textContent = parts.join(' · ');
        renderPriceLinks();
        renderQueue();
    }

    // --- Init -------------------------------------------------------------

    document.addEventListener('DOMContentLoaded', function () {
        dropForeignDatasets();
        adoptLegacyQueue();
        loadLocalData();
        loadNotSaved();
        updateStatus();

        $('manual-form').addEventListener('submit', function (e) {
            e.preventDefault();
            var v = $('isbn-input').value;
            if (v.trim()) { showVerdict(v); $('isbn-input').value = ''; }
        });
        // Absent when the service worker serves an older copy of the page. The
        // block starts hidden, because an older store.js would not run it.
        if ($('title-search')) {
            $('title-search-block').classList.remove('hidden');
            if (window.shelfAnnounce) $('title-search-note').removeAttribute('data-announce');
            $('title-search').addEventListener('input', function () {
                clearTimeout(searchTimer);
                searchTimer = setTimeout(renderSearch, 150);
                sayFound(700);
            });
            $('title-search-form').addEventListener('submit', function (e) {
                e.preventDefault();
                clearTimeout(searchTimer);
                renderSearch();
                sayFound(0);
                $('title-search').blur();   // puts the phone's keyboard away
            });
        }
        $('camera-toggle').addEventListener('click', toggleCamera);
        $('sync-now').addEventListener('click', function () { flushQueue(); });
        $('install-app').addEventListener('click', promptInstall);
        if ($('not-saved-dismiss')) $('not-saved-dismiss').addEventListener('click', function () {
            clearNotSaved();
            $('camera-toggle').focus();   // the button is gone; the text field would open the keyboard
        });
        // Another tab wrote or dismissed the line: a tab with an old copy would undo it.
        window.addEventListener('storage', function (e) {
            if (e.key === notSavedKey()) loadNotSaved();
        });

        window.addEventListener('online', function () { updateStatus(); flushQueue().then(refreshData); });
        window.addEventListener('offline', updateStatus);

        flushQueue().then(refreshData, refreshData);

        if ('serviceWorker' in navigator) {
            navigator.serviceWorker.register(shelfUrl('/sw.js')).catch(function () {
                // Untrusted cert or unsupported browser — page still works online
            });
        }
    });
})();
