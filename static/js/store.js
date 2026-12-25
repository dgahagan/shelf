/* Store Mode — offline "do I own this?" checks. See .devdocs/archive/completed/PWA_STORE_MODE.md.
 *
 * Library data lives in localStorage (fetched from /api/store/data whenever
 * online); scans are matched against it entirely client-side. Unknown scans
 * queue in localStorage and flush to /api/store/queue when back online. If
 * the browser refuses the write, the queue lives in memory until it syncs or
 * a later write succeeds, and the queue block says so.
 *
 * The cache holds two things: the active library's dataset (titles, authors,
 * owned/wishlist) under DATA_KEY, and — under ELSEWHERE_KEY — the owned codes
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
    var HOUSEHOLD_ID = parseInt(document.body.getAttribute('data-household-id'), 10);
    var USER_ID = parseInt(document.body.getAttribute('data-user-id'), 10);
    if (isNaN(HOUSEHOLD_ID)) HOUSEHOLD_ID = null;
    var DATA_KEY = DATA_PREFIX + ':' + HOUSEHOLD_ID + ':' + (isNaN(USER_ID) ? '' : USER_ID);
    var ELSEWHERE_KEY = ELSEWHERE_PREFIX + ':' + HOUSEHOLD_ID + ':' + (isNaN(USER_ID) ? '' : USER_ID);

    var index = {};            // normalized code -> {title, authors, owned}
    var elsewhere = {};        // normalized code -> [other library name, ...]
    var dataMeta = { generated_at: null, count: 0 };
    var scanner = null;
    var lastScan = { code: null, at: 0 };
    var deferredInstall = null;
    var currentCode = null;    // the code the verdict card is showing
    var unsavedQueue = null;   // the queue, while storage lags behind it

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
        (data.items || []).forEach(function (item) {
            (item.codes || []).forEach(function (code) {
                index[code] = item;
            });
        });
        dataMeta = { generated_at: data.generated_at, count: data.count || 0 };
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
            if (raw) buildIndex(JSON.parse(raw));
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
        return true;
    }

    function refreshData() {
        if (!navigator.onLine) return Promise.resolve();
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
                // The own dataset is stored first. The other libraries' codes
                // come second and, if storage is full, are the ones dropped: a
                // later offline reload then shows no note rather than a stale
                // one. The quota is one budget for the whole origin, so the
                // codes stored by an earlier visit can be what makes the own
                // write throw. Those are the expendable bytes: free them and
                // retry once, or the own dataset would stay stale on every
                // later refresh while the note kept its space.
                var ownJson = JSON.stringify(own);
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
                if (switched && currentCode) renderVerdict(currentCode);
                updateStatus();
            })
            .catch(function () { updateStatus(); });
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

    // Send one batch and index what the server says about each code. The
    // server echoes the string sent as `code` and the row's real `owned` on
    // every result, so there is no per-status branch here: every answered
    // code is indexed under what was sent and under its ISBN-13, and dropped
    // from the queue by what was sent. A failed round throws before anything
    // is written (G137), so the index only ever holds answers.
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
            if (r.status === 401 || r.status === 403) {
                var hint = $('sync-hint');
                return r.json().catch(function () { return null; }).then(function (body) {
                    hint.textContent = (r.status === 403 && body && body.error === 'feature_disabled')
                        ? t('Store Mode is turned off on this Shelf. Your queued scans are kept.')
                        : t('Sign in to Shelf to sync your queued scans.');
                    hint.classList.remove('hidden');
                    throw new Error('auth');
                });
            }
            if (!r.ok) throw new Error(r.status);
            return r.json();
        }).then(function (data) {
            var handled = {};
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
                if (key) index[key] = entry;
                var isbnKey = normalizeCode(res.isbn);
                if (isbnKey) index[isbnKey] = entry;
            });
            var before = getQueue();
            var after = before.filter(function (e) {
                return !(e.household_id === hid && handled[normalizeCode(e.isbn)]);
            });
            setQueue(after);
            // The card still showing a code this round answered now shows
            // the server's answer. A card moved on to another code is left
            // alone (G39: prove ownership before writing).
            if (hid === HOUSEHOLD_ID && currentCode && handled[currentCode] && index[currentCode]) {
                renderVerdict(currentCode);
            }
            return before.length - after.length;
        });
    }

    // A barcode that failed its check digit is still saved, as a titled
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
        if (!parts.length) { el.classList.add('hidden'); el.textContent = ''; return; }
        el.textContent = parts.join(' ');
        el.classList.remove('hidden');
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

    function showVerdict(rawCode) {
        var code = normalizeCode(rawCode);
        if (!code) return;
        currentCode = code;
        if (renderVerdict(code)) return;

        var note = $('verdict-note');
        if (isQueued(code)) {
            note.textContent = t('Already queued for your wishlist.');
        } else {
            enqueue(code);
            note.textContent = navigator.onLine
                ? t('Added to sync queue — syncing now…')
                : t('Queued — will be added to your wishlist when back online.');
            if (navigator.onLine) flushQueue();
        }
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
        var alsoIn = $('verdict-also-in');

        // Cleared on every call: a flush re-renders currentCode, and a note
        // for one code must never survive onto another code's card.
        alsoIn.textContent = '';
        alsoIn.classList.add('hidden');

        card.classList.remove('hidden', 'border-shelf-success', 'border-shelf-warning', 'border-shelf-border',
                              'bg-shelf-success/10', 'bg-shelf-warning/10', 'bg-shelf-card');
        label.classList.remove('text-shelf-success', 'text-shelf-warning', 'text-shelf-muted');
        title.textContent = ''; authors.textContent = ''; note.textContent = '';

        var hit = index[code];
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
            label.textContent = t('NOT IN LIBRARY');
            title.textContent = t('ISBN {code}').replace('{code}', code);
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
        renderQueue();
    }

    // --- Init -------------------------------------------------------------

    document.addEventListener('DOMContentLoaded', function () {
        dropForeignDatasets();
        adoptLegacyQueue();
        loadLocalData();
        updateStatus();

        $('manual-form').addEventListener('submit', function (e) {
            e.preventDefault();
            var v = $('isbn-input').value;
            if (v.trim()) { showVerdict(v); $('isbn-input').value = ''; }
        });
        $('camera-toggle').addEventListener('click', toggleCamera);
        $('sync-now').addEventListener('click', function () { flushQueue(); });
        $('install-app').addEventListener('click', promptInstall);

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
