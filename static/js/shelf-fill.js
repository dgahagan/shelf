// The page's shelf picker. Read from the DOM, never from component state (G2).
function picker() { return document.getElementById('shelf-fill-location'); }

// Every Shelf Fill request carries a page-wide sequence number in
// X-Shelf-Fill-Seq (#278); the server echoes it on the summary it renders as
// data-fill-seq. The htmx requests are stamped in the configRequest listener
// below, the camera's fetch in onScan.
var fillSeq = 0;
function nextFillSeq() { fillSeq += 1; return String(fillSeq); }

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
        location: localStorage.getItem('shelf_fill_location') || '',
        // `kids_book` no longer exists as an option; normalize a cached
        // reading of it to `book` and correct the stored value.
        mediaType: (function () {
            var v = localStorage.getItem('shelf_fill_media_type') || 'auto';
            if (v === 'kids_book') {
                v = 'book';
                localStorage.setItem('shelf_fill_media_type', v);
            }
            return v;
        })(),
        platform: localStorage.getItem('shelf_fill_platform') || '',
        cameraActive: false,
        scanPaused: false,
        scanLoading: false,
        scanResult: false,
        scanner: false,
        isZxingFallback: false,
        lastScanned: '',
        lastScanTime: 0,

        init() {
            var self = this;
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
            // Read once: a reload must not undo a later choice.
            var address = new URL(window.location.href);
            if (address.searchParams.has('location')) {
                address.searchParams.delete('location');
                history.replaceState(history.state, '', address);
            }
            var form = document.getElementById('shelf-fill-form');
            if (form) {
                form.addEventListener('htmx:beforeRequest', function (e) {
                    if (!self.location) {
                        e.preventDefault();
                        showToast(t('Choose a shelf location first'), 'error');
                        return false;
                    }
                });
            }
        },

        persistLocation() { localStorage.setItem('shelf_fill_location', this.location); },
        persistMediaType() { localStorage.setItem('shelf_fill_media_type', this.mediaType); },
        persistPlatform() { localStorage.setItem('shelf_fill_platform', this.platform); },

        async toggleCamera() {
            if (this.cameraActive) await this.stopCamera();
            else await this.startCamera();
        },

        async startCamera() {
            if (!this.location) {
                showToast(t('Choose a shelf location first'), 'error');
                return;
            }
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
                this.isZxingFallback = this.scanner.engine === 'zxing';
                await this.$nextTick();
                await this.scanner.start();
            } catch (err) {
                this.scanner = false;
                this.cameraActive = false;
                showToast(t('Camera access failed. Check browser permissions and HTTPS.'), 'error');
            }
        },

        async stopCamera() {
            if (this.scanner) {
                await this.scanner.stop();
                this.scanner = false;
            }
            this.cameraActive = false;
            this.scanPaused = false;
            this.scanLoading = false;
            this.scanResult = false;
        },

        async resumeScanning() {
            this.scanResult = false;
            this.scanLoading = false;
            this.lastScanned = '';
            try { if (this.scanner) await this.scanner.resume(); } catch (err) {}
            this.scanPaused = false;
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

            var form = document.getElementById('shelf-fill-form');
            var formData = new FormData(form);
            formData.set('isbn', code);
            formData.set('location_id', this.location);
            formData.set('media_type', this.mediaType);
            formData.set('platform', this.platform);
            formData.set('tags', (document.getElementById('default-tags') || {}).value || '');
            var outcome = null;
            try {
                var resp = await fetch(shelfUrl('/api/shelf-fill/scan'), {
                    method: 'POST',
                    headers: {'X-CSRF-Token': window.csrfToken(), 'X-Shelf-Fill-Seq': nextFillSeq()},
                    body: formData
                });
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                var html = await resp.text();
                // Parse once. The reply's out-of-band summary is not a card:
                // take it out before the rest goes into the results list, and
                // let it replace the panel only under the #255 rule (#268).
                var tpl = document.createElement('template');
                tpl.innerHTML = html;
                // Checked before the list or the panel is touched: a reply with
                // no card is not a scan result (an expired session brings back
                // the sign-in page), so it goes to the catch below.
                var card = tpl.content.querySelector('.scan-result');
                if (!card) throw new Error('no scan card in the reply');
                var results = document.getElementById('shelf-fill-results');
                var incoming = tpl.content.querySelector('#shelf-fill-summary');
                if (incoming) {
                    incoming.remove();
                    incoming.removeAttribute('hx-swap-oob');
                }
                outcome = scanCardOutcome(card);
                results.insertBefore(tpl.content, results.firstChild);
                htmx.process(card);
                // Inserting by hand fires no htmx:afterSwap (see app.js, G201).
                syncDefaultTags();
                syncDefaultReadingStatus();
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
                    label: outcome && outcome.label,
                    code: code
                };
            } catch (err) {
                outcome = null;
                this.scanResult = {title: t('Scan failed'), label: t('error'), code: code};
            } finally {
                // First, so a missing scan-sound.js cannot leave the spinner up.
                this.scanLoading = false;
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
    });

    document.addEventListener('htmx:oobBeforeSwap', function (evt) {
        var frag = evt.detail.fragment;
        if (!frag) return;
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
})();
