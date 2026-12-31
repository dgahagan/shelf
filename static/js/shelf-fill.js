// Storage can be switched off (null) or full, and then the calls throw. A refused
// read gives the default; a refused write is dropped.
function fillPref(key) {
    try { return localStorage.getItem(key) || ''; } catch (e) { return ''; }
}
function setFillPref(key, value) {
    try {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
    } catch (e) { /* storage refused */ }
}

// The page's shelf picker. Read from the DOM, never from component state (G2).
function picker() { return document.getElementById('shelf-fill-location'); }

// Every Shelf Fill request carries a page-wide sequence number in
// X-Shelf-Fill-Seq (#278); the server echoes it on the summary it renders as
// data-fill-seq. The htmx requests are stamped in the configRequest listener
// below, the camera's fetch in onScan.
var fillSeq = 0;
function nextFillSeq() { fillSeq += 1; return String(fillSeq); }

// The page root; the open session rides on it (data-fill-session). The session
// list's rows carry the same attribute, so the selector names the component.
function fillRoot() { return document.querySelector('[x-data="shelfFillPage"]'); }
function fillSessionId() {
    var root = fillRoot();
    return root ? (root.getAttribute('data-fill-session') || '') : '';
}

// The request key (decision 4). One pending key per (path, code, shelf): a
// request repeating the triple while one is pending repeats its key, so the
// server answers a double-send from the first one's record. An answered
// request clears it; a failed one keeps it, so the retry is the same request.
// A typed scan is the exception: scan-queue.js holds its key with the scan, so
// two quick scans of one barcode have two keys and Send again repeats its own.
// It enters the map only when it fails, so that a rescan shares the key.
// crypto.getRandomValues, because randomUUID is absent on plain http.
var pendingKeys = {};
function newFillKey() {
    var out = '';
    try {
        var bytes = new Uint8Array(16);
        crypto.getRandomValues(bytes);
        for (var i = 0; i < bytes.length; i++) out += ('0' + bytes[i].toString(16)).slice(-2);
    } catch (err) {
        for (var j = 0; j < 32; j++) out += Math.floor(Math.random() * 16).toString(16);
    }
    return out;
}
function fillTriple(path, code, shelf) { return path + '|' + code + '|' + shelf; }
function fillKeyFor(path, code, shelf) {
    var triple = fillTriple(path, code, shelf);
    if (!pendingKeys[triple]) pendingKeys[triple] = newFillKey();
    return pendingKeys[triple];
}
function clearFillKey(key) {
    Object.keys(pendingKeys).forEach(function (triple) {
        if (pendingKeys[triple] === key) delete pendingKeys[triple];
    });
}

// Replies carry the session's counts and panel out of band, each with the
// request's sequence. One older than the last applied is dropped, like the
// shelf summary's (#278).
var FILL_OOB_IDS = ['fill-session-counts', 'fill-session-panel'];
var lastFillOob = {};
// The counts or panel element an out-of-band swap brings, or null. htmx hands
// htmx:oobBeforeSwap a DocumentFragment, whose id is undefined, so the
// element is looked up inside it; the camera path passes the element itself
// (codex B5).
function fillOobElement(frag) {
    for (var i = 0; i < FILL_OOB_IDS.length; i++) {
        if (frag.id === FILL_OOB_IDS[i]) return frag;
        var inner = frag.querySelector && frag.querySelector('#' + FILL_OOB_IDS[i]);
        if (inner) return inner;
    }
    return null;
}
function fillOobIsNewest(frag) {
    var raw = frag.getAttribute && frag.getAttribute('data-fill-seq');
    var seq = raw ? parseInt(raw, 10) : NaN;
    if (isNaN(seq)) return true;
    if (seq < (lastFillOob[frag.id] || 0)) return false;
    lastFillOob[frag.id] = seq;
    return true;
}

// The highest sequence applied to the panel, per shelf (data-location-id).
var lastApplied = {};

// The newer-reply half of the rule. A summary whose sequence is below the last
// one applied for its shelf is older than what the panel shows, so it is
// dropped. The sequence is stamped when a request is SENT, but a mutating
// request commits when the server finishes it: a camera scan of an unknown
// barcode awaits the whole Add pipeline and can commit after a later typed
// scan. Its dropped reply may then describe a shelf state the panel has not
// shown, so a dropped reply from a mutating request (scan, place, a pick)
// re-fetches the panel once through the picker; a dropped GET re-fetches
// nothing, because the newer reply it lost to already read the committed state.
// A reply with no sequence applies, as before #278. Every applied sequence
// is recorded here, so the caller must swap when this returns true.
function summaryIsNewest(incoming, mutating) {
    var tag = incoming.getAttribute('data-location-id') || '';
    var raw = incoming.getAttribute('data-fill-seq');
    if (!raw) return true;
    var seq = parseInt(raw, 10);
    if (isNaN(seq)) return true;
    if (seq < (lastApplied[tag] || 0)) {
        var sel = picker();
        if (mutating && sel && sel.value) htmx.trigger(sel, 'shelf-fill-summary-refresh');
        return false;
    }
    lastApplied[tag] = seq;
    return true;
}

// One rule for whether a shelf summary from a scan reply may replace the panel,
// shared by the typed path (htmx's out-of-band swap, #255) and the camera path
// (onScan, #268), so the two cannot drift. A summary tagged with another shelf
// than the picker's is refused, and the panel is re-fetched through the picker.
// Then a summary older than the one shown for its shelf is refused (#278,
// summaryIsNewest). Both are scan replies, so mutating. It reads the picker's
// DOM value, never component state (G2), and it is module-level because the
// rule is about the page, not one instance (G91).
function summaryMaySwap(incoming) {
    var sel = picker();
    if (!sel) return true;
    var tag = incoming.getAttribute('data-location-id') || '';
    if (tag && tag !== sel.value) {
        if (sel.value) htmx.trigger(sel, 'shelf-fill-summary-refresh');
        return false;
    }
    return summaryIsNewest(incoming, true);
}

function shelfFillPage() {
    return {
        // The badge's fallback word; a CSP-build expression can't call t().
        get shelvedLabel() { return t('shelved'); },
        location: fillPref('shelf_fill_location') || '',
        // `kids_book` no longer exists as an option; normalize a cached
        // reading of it to `book` and correct the stored value.
        mediaType: (function () {
            var v = fillPref('shelf_fill_media_type') || 'auto';
            if (v === 'kids_book') {
                v = 'book';
                setFillPref('shelf_fill_media_type', v);
            }
            return v;
        })(),
        platform: fillPref('shelf_fill_platform') || '',
        cameraActive: false,
        scanPaused: false,
        scanLoading: false,
        scanResult: false,
        scanner: false,
        isZxingFallback: false,
        lastScanned: '',
        lastScanTime: 0,

        init() {
            // scan-queue.js leaves the barcode field alone while the camera is open.
            this.$watch('cameraActive', function (open) {
                document.dispatchEvent(new CustomEvent('shelf:camera-open', { detail: open }));
            });
            // A location page's Shelf Fill link seeds the shelf on the root.
            // It wins over the stored one and is stored like a pick. Absent
            // or empty is fine (G91).
            var seedEl = document.querySelector('[data-seed-location]');
            var seedLocation = seedEl ? (seedEl.dataset.seedLocation || '') : '';
            if (seedLocation) {
                this.location = seedLocation;
                try { this.persistLocation(); } catch (err) { /* private mode */ }
                // After the tick the picker holds the seed. Alpine can get
                // here before htmx has wired the page, so wire the picker
                // first or the event is lost; a second process() is a no-op.
                this.$nextTick(function () {
                    var sel = picker();
                    if (!sel) return;
                    htmx.process(sel);
                    htmx.trigger(sel, 'shelf-fill-summary-refresh');
                });
            }
            // An open session's root also seeds the type, platform and tags.
            // They win over the stored ones and are stored like a pick (G91:
            // read through dataset, absent is fine). A session whose shelf is
            // gone has an empty seed: no shelf, nothing filed until one is
            // chosen (R9).
            var root = fillRoot();
            if (root && root.getAttribute('data-fill-session')) {
                var d = root.dataset;
                if (d.seedLocation === '' && !seedLocation) {
                    this.location = '';
                    try { this.persistLocation(); } catch (err) { /* private mode */ }
                    this.$nextTick(function () {
                        var sel = picker();
                        if (!sel) return;
                        htmx.process(sel);
                        htmx.trigger(sel, 'shelf-fill-summary-refresh');
                    });
                }
                if (d.seedMediaType) {
                    this.mediaType = d.seedMediaType;
                    try { this.persistMediaType(); } catch (err) { /* private mode */ }
                }
                if (d.seedPlatform !== undefined) {
                    this.platform = d.seedPlatform;
                    try { this.persistPlatform(); } catch (err) { /* private mode */ }
                }
                if (d.seedTags !== undefined) {
                    // tag-suggest.js restores the stored value on
                    // DOMContentLoaded, after this init may have run; set the
                    // field last, and let its input listener store it.
                    var seedTags = d.seedTags;
                    var applyTags = function () {
                        var field = document.getElementById('default-tags');
                        if (!field) return;
                        field.value = seedTags;
                        field.dispatchEvent(new Event('input'));
                    };
                    if (document.readyState === 'loading') {
                        document.addEventListener('DOMContentLoaded', applyTags);
                    } else {
                        setTimeout(applyTags, 0);
                    }
                }
            }
            // Read once (session= stays: it names the open session): a reload must not undo a later choice.
            var address = new URL(window.location.href);
            if (address.searchParams.has('location')) {
                address.searchParams.delete('location');
                history.replaceState(history.state, '', address);
            }
            var form = document.getElementById('shelf-fill-form');
            if (form) {
                // scan-queue.js asks before it takes a scan. Read the values it
                // will send, not component state, so the two cannot disagree (G2).
                form.addEventListener('shelf:scan-submit', function (e) {
                    if (!e.detail.values.location_id) {
                        e.preventDefault();
                        showToast(t('Choose a shelf location first'), 'error');
                    }
                });
                // The scan's request key, chosen when it is made: a lost scan's
                // key if this is a rescan of it, or else a new one.
                form.addEventListener('shelf:scan-queued', function (e) {
                    if (!fillSessionId()) return;
                    var values = e.detail.values;
                    var triple = fillTriple(shelfUrl('/api/shelf-fill/scan'), values.isbn, values.location_id);
                    e.detail.headers['X-Shelf-Fill-Key'] = pendingKeys[triple] || newFillKey();
                });
            }
        },

        persistLocation() { setFillPref('shelf_fill_location', this.location); },
        persistMediaType() { setFillPref('shelf_fill_media_type', this.mediaType); },
        persistPlatform() { setFillPref('shelf_fill_platform', this.platform); },

        async toggleCamera() {
            if (this.cameraActive) await this.stopCamera();
            else await this.startCamera();
        },

        // After a wait: is this still the page's camera, and still open?
        ownsCamera(scanner) {
            return this.scanner === scanner && this.cameraActive;
        },

        async startCamera() {
            if (!this.location) {
                showToast(t('Choose a shelf location first'), 'error');
                return;
            }
            var scanner = this.scanner;
            try {
                this.cameraActive = true;
                this.scanPaused = false;
                this.scanResult = false;
                this.scanner = window.createBarcodeScanner({
                    html5ElId: 'shelf-fill-camera-reader',
                    videoEl: 'shelf-fill-zxing-video',
                    html5Config: {fps: 10, qrbox: {width: 280, height: 100}, aspectRatio: 1.5},
                    onDecode: (decodedText) => this.onScan(decodedText)
                });
                // Read back, because Alpine hands out a proxy that never equals the
                // object it wraps.
                scanner = this.scanner;
                this.isZxingFallback = scanner.engine === 'zxing';
                await this.$nextTick();
                if (!this.ownsCamera(scanner)) return;
                await scanner.start();
            } catch (err) {
                this.cameraFailed(scanner);
            }
        },

        // The camera did not open, or did not open again after a scan.
        cameraFailed(scanner) {
            if (!this.ownsCamera(scanner)) return;
            this.scanner = false;
            this.cameraActive = false;
            this.scanPaused = false;
            showToast(t('Camera access failed. Check browser permissions and HTTPS.'), 'error');
        },

        async stopCamera() {
            // The page's own state first, so nothing after the wait can undo a
            // camera opened meanwhile.
            var scanner = this.scanner;
            this.scanner = false;
            this.cameraActive = false;
            this.scanPaused = false;
            this.scanLoading = false;
            this.scanResult = false;
            if (scanner) await scanner.stop();
        },

        async resumeScanning() {
            this.scanResult = false;
            this.scanLoading = false;
            this.lastScanned = '';
            var scanner = this.scanner;
            try {
                if (scanner) await scanner.resume();
            } catch (err) {
                this.cameraFailed(scanner);
            }
            if (this.scanner === scanner) this.scanPaused = false;
        },

        async onScan(code) {
            if (this.scanPaused || !this.location) return;
            var now = Date.now();
            if (code === this.lastScanned && now - this.lastScanTime < 3000) return;
            this.lastScanned = code;
            this.lastScanTime = now;
            this.scanPaused = true;
            this.scanLoading = true;
            this.scanResult = false;
            try { if (this.scanner) await this.scanner.pause(); } catch (err) {}

            document.dispatchEvent(new CustomEvent('shelf:camera-scan'));
            var form = document.getElementById('shelf-fill-form');
            var formData = new FormData(form);
            formData.set('isbn', code);
            formData.set('location_id', this.location);
            formData.set('media_type', this.mediaType);
            formData.set('platform', this.platform);
            formData.set('tags', (document.getElementById('default-tags') || {}).value || '');
            var outcome = null;
            var scanHeaders = {};
            var sessionId = fillSessionId();
            var scanKey = '';
            var scanPath = shelfUrl('/api/shelf-fill/scan');
            if (sessionId) {
                scanKey = fillKeyFor(scanPath, code, String(this.location));
                scanHeaders['X-Shelf-Fill-Session'] = sessionId;
                scanHeaders['X-Shelf-Fill-Key'] = scanKey;
            }
            try {
                var resp = await fetch(scanPath, {
                    method: 'POST',
                    headers: window.withReadingAs({'X-CSRF-Token': window.csrfToken(), 'X-Shelf-Fill-Seq': nextFillSeq(), ...scanHeaders}),
                    body: formData
                });
                // 409: this page was drawn for another person or library.
                // Nothing was written, and the page stays (app.js, `refuse`).
                if (resp.status === 409) {
                    this.scanResult = {title: announceDrawnForAnother(), label: t('error'), code: code};
                    return;
                }
                // fetch follows an expired session's 303 to the sign-in page's
                // 200, so `redirected` is tested before `ok`.
                if (resp.redirected || resp.status === 401) {
                    announceSignedOut();
                    this.scanResult = {title: t('You are signed out. Sign in and try again.'), label: t('error'), signedOut: true, code: code};
                    return;
                }
                var refused = await refusalSentence(resp);
                if (refused) {
                    this.scanResult = {title: refused, label: t('error'), code: code};
                    return;
                }
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                var html = await resp.text();
                // Parse once. The reply's out-of-band summary is not a card:
                // take it out before the rest goes into the results list, and
                // let it replace the panel only under the #255 rule (#268).
                var tpl = document.createElement('template');
                tpl.innerHTML = html;
                // Checked before the list or the panel is touched: a reply with
                // no card is not a scan result, so it goes to the catch below.
                var card = tpl.content.querySelector('.scan-result');
                if (!card) throw new Error('no scan card in the reply');
                var results = document.getElementById('shelf-fill-results');
                var incoming = tpl.content.querySelector('#shelf-fill-summary');
                if (incoming) {
                    incoming.remove();
                    incoming.removeAttribute('hx-swap-oob');
                }
                // The session's counts and panel ride out of band too: take
                // them out of the list, and apply the newer ones in place.
                var oobs = [];
                FILL_OOB_IDS.forEach(function (id) {
                    var el = tpl.content.querySelector('#' + id);
                    if (!el) return;
                    el.remove();
                    el.removeAttribute('hx-swap-oob');
                    oobs.push(el);
                });
                outcome = scanCardOutcome(card);
                results.insertBefore(tpl.content, results.firstChild);
                htmx.process(card);
                // Inserting by hand fires no htmx:afterSwap (see app.js, G201).
                syncDefaultTags();
                syncDefaultReadingStatus();
                // The card is parsed: this request is answered.
                if (scanKey) clearFillKey(scanKey);
                oobs.forEach(function (el) {
                    var live = document.getElementById(el.id);
                    if (live && fillOobIsNewest(el)) {
                        live.replaceWith(el);
                        htmx.process(el);
                    }
                });
                if (incoming && summaryMaySwap(incoming)) {
                    var panel = document.getElementById('shelf-fill-summary');
                    if (panel) {
                        panel.replaceWith(incoming);
                        htmx.process(incoming);
                    }
                }

                this.scanResult = {
                    ok: outcome && outcome.ok,
                    warn: outcome && outcome.warn,
                    info: outcome && outcome.info,
                    title: outcome && outcome.title,
                    // "Already recorded" and "Already decided" cards carry no
                    // badge; without one the overlay would say "shelved".
                    label: outcome && (outcome.label || outcome.detail),
                    code: code
                };
            } catch (err) {
                outcome = null;
                this.scanResult = {title: t('Scan failed'), label: t('error'), code: code};
            } finally {
                // First, so a missing scan-sound.js cannot leave the spinner up.
                this.scanLoading = false;
                announceOverlay(this.scanResult);
                playScanSound(scanSoundFor(outcome));
            }
        }
    };
}

document.addEventListener('alpine:init', function () {
    Alpine.data('shelfFillPage', shelfFillPage);
});

// A placing scan answers with the summary of ITS shelf, out of band. A late
// answer (a pick made on a choice card for shelf A, after the picker moved to
// B) must not replace B's summary (#255). summaryMaySwap above holds the rule;
// onScan applies the same one to camera scans (#268). These listeners are module-level
// because the check is about the page, not one component instance (G91), and
// they read the picker's DOM value, never component state (G2).
//
// The cancelled fragment is discarded by htmx. The panel is then re-fetched
// through the picker itself, not with htmx.ajax: the picker's hx-sync
// ("this:queue last") makes its own change request and this refresh one queue, so
// two GETs can never both hold the same swap target.
(function () {
    // An emptied picker sends "", which the summary route's integer argument
    // refuses; send 0 ("no shelf") so the panel empties instead of going stale.
    document.addEventListener('htmx:configRequest', function (evt) {
        if (evt.detail.elt === picker() && !evt.detail.parameters['location_id']) {
            evt.detail.parameters['location_id'] = '0';
        }
        // Stamp every Shelf Fill request, in the order htmx issues it (#278).
        if ((evt.detail.path || '').indexOf(shelfUrl('/api/shelf-fill/')) !== -1) {
            evt.detail.headers['X-Shelf-Fill-Seq'] = nextFillSeq();
        }
        // An open session's requests carry its id and the request key
        // (decisions 4 and 5): the Shelf Fill routes, and the two shared
        // routes a Shelf Fill card posts to.
        var path = evt.detail.path || '';
        var sessionId = fillSessionId();
        if (sessionId && [shelfUrl('/api/shelf-fill/'), shelfUrl('/api/items/manual'),
                          shelfUrl('/api/board-games/add')].some(function (p) {
            return path.indexOf(p) !== -1;
        })) {
            var params = evt.detail.parameters || {};
            var code = params['isbn'] || params['upc'] || params['item_id'] || params['fill_entry'] || '';
            var shelf = params['location_id'] || '';
            evt.detail.headers['X-Shelf-Fill-Session'] = sessionId;
            if (!evt.detail.headers['X-Shelf-Fill-Key']) {
                evt.detail.headers['X-Shelf-Fill-Key'] = fillKeyFor(path, String(code), String(shelf));
            }
            // The shared routes' replies carry the counts and panel too (codex B4).
            if (!evt.detail.headers['X-Shelf-Fill-Seq']) evt.detail.headers['X-Shelf-Fill-Seq'] = nextFillSeq();
        }
    });

    // An answered request clears its pending key; a failed one keeps it, so
    // the retry repeats the request.
    document.addEventListener('htmx:afterRequest', function (evt) {
        var cfg = evt.detail.requestConfig || {};
        var key = (cfg.headers || {})['X-Shelf-Fill-Key'];
        var xhr = evt.detail.xhr;
        if (!key || !xhr) return;
        // A card route is answered only by a card.
        var needsCard = (cfg.path || '').indexOf(shelfUrl('/api/shelf-fill/sessions/')) === -1;
        if (xhr.status >= 200 && xhr.status <= 299
            && (!needsCard || (xhr.responseText || '').indexOf('scan-result') !== -1)) {
            clearFillKey(key);
            return;
        }
        // A lost typed scan's key is not in the map yet. From now on a rescan,
        // typed or by camera, repeats it.
        var params = cfg.parameters || {};
        if (cfg.path === shelfUrl('/api/shelf-fill/scan')) {
            var triple = fillTriple(cfg.path, params['isbn'] || '', params['location_id'] || '');
            if (!pendingKeys[triple]) pendingKeys[triple] = key;
        }
    });

    document.addEventListener('htmx:oobBeforeSwap', function (evt) {
        var frag = evt.detail.fragment;
        if (!frag) return;
        var fillEl = fillOobElement(frag);
        if (fillEl && !fillOobIsNewest(fillEl)) {
            evt.detail.shouldSwap = false;
            evt.preventDefault();
            return;
        }
        var incoming = frag.id === 'shelf-fill-summary' ? frag
            : (frag.querySelector && frag.querySelector('#shelf-fill-summary'));
        if (!incoming) return;
        if (!summaryMaySwap(incoming)) {
            evt.detail.shouldSwap = false;
            evt.preventDefault();
        }
    });

    // A direct GET into the panel (the picker's change request, the recovery
    // refresh) can be answered late, after the picker moved on. Its reply is
    // tagged with its shelf: drop one that is not the picker's current shelf,
    // without a re-fetch (the picker's own queued request is the newer one).
    // Then drop one older than the summary shown for its shelf (#278); a GET
    // changes nothing, so a dropped one re-fetches nothing.
    document.addEventListener('htmx:beforeSwap', function (evt) {
        var target = evt.detail.target;
        if (!target || target.id !== 'shelf-fill-summary') return;
        var sel = picker();
        if (!sel) return;
        var tmp = document.createElement('div');
        tmp.innerHTML = evt.detail.serverResponse || '';
        var incoming = tmp.querySelector('#shelf-fill-summary');
        if (!incoming) return;
        var tag = incoming.getAttribute('data-location-id') || '';
        if (tag && tag !== sel.value) {
            evt.detail.shouldSwap = false;
            return;
        }
        var verb = ((evt.detail.requestConfig || {}).verb || 'get').toLowerCase();
        if (!summaryIsNewest(incoming, verb !== 'get')) evt.detail.shouldSwap = false;
    });

    // A confirmed magazine is filed on the shelf of its card, and the answer is
    // that card alone: it carries no summary. So the panel is fetched again.
    document.addEventListener('htmx:afterRequest', function (evt) {
        var path = (evt.detail.requestConfig || {}).path || '';
        if (!evt.detail.successful || path.indexOf(shelfUrl('/api/periodicals/confirm')) !== 0) return;
        var sel = picker();
        if (sel && sel.value) htmx.trigger(sel, 'shelf-fill-summary-refresh');
    });
})();
