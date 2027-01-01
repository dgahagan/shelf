// Storage can be switched off (null) or full, and then the calls throw. A refused
// read gives the default; a refused write is dropped.
function scanPref(key) {
    try { return localStorage.getItem(key) || ''; } catch (e) { return ''; }
}
function setScanPref(key, value) {
    try {
        if (value === null) localStorage.removeItem(key);
        else localStorage.setItem(key, value);
    } catch (e) { /* storage refused */ }
}

// --- Cards of "Check before adding" ---
// A card with Add and Cancel, for an item that is found and not filed. It waits in
// the results list until it is answered, so a new history must not drop it.
function isCheckCard(el) {
    return el.nodeType === 1 && el.getAttribute('data-scan-status') === 'scan_check';
}

// Is the card's Add out? app.js marks the pressed button while its request is.
function checkCardBusy(card) {
    return !!card.querySelector('[aria-busy="true"]');
}

// Nothing was filed, so there is nothing to undo and the server is not told. Not
// while Add is out: the item may be filed already, and the answer needs its card.
function cancelCheckCard(card) {
    if (checkCardBusy(card)) return false;
    card.remove();
    showToast(t('Not added'), 'info');
    // scan-queue.js puts the focus in the barcode field, if the camera is not used.
    document.dispatchEvent(new CustomEvent('shelf:scan-cancelled'));
    return true;
}

document.addEventListener('click', function (e) {
    var btn = e.target.closest ? e.target.closest('[data-scan-check-cancel]') : null;
    if (btn) cancelCheckCard(btn.closest('.scan-result'));
});

// A picture that does not load is hidden, and the "?" under it shows. `load` undoes
// it: the overlay uses one element for one picture after another. Neither event bubbles.
['load', 'error'].forEach(function (type) {
    document.addEventListener(type, function (e) {
        if (e.target.matches && e.target.matches('[data-scan-picture]')) {
            e.target.style.visibility = type === 'error' ? 'hidden' : '';
        }
    }, true);
});

// The check card that the camera overlay shows, or null. Not in the component: Alpine
// would hand out a proxy of the element, and its methods refuse one.
var overlayCard = null;

// The line that counts them follows the list itself: a card comes, goes and is
// answered in many ways, and none of them has to tell.
(function () {
    var results = document.getElementById('scan-results');
    var line = document.querySelector('[data-scan-check-count]');
    if (!results || !line) return;
    new MutationObserver(function () {
        var n = Array.from(results.children).filter(isCheckCard).length;
        var text = !n ? '' : n === 1 ? t('1 scan waiting for Add')
            : t('{count} scans waiting for Add').replace('{count}', n);
        // Written only when it changes, so a screen reader hears it once.
        if (line.textContent !== text) line.textContent = text;
    }).observe(results, { childList: true });
})();

function scanPage() {
    return {
        mode: scanPref('shelf_scan_mode') || 'add',
        // Auto for a *new* user. A stored value is deliberately never
        // migrated: "book" is also what someone who scans books chose, and
        // reinterpreting that as "no choice" is guessing at intent. The
        // barcode rule (§1) is what reaches those users instead. The one
        // exception is `kids_book`: that option no longer exists, so a
        // device whose cache still holds it is normalized to `book` here
        // and the stored value corrected, not merely reinterpreted.
        mediaType: (function () {
            var v = scanPref('shelf_media_type') || 'auto';
            if (v === 'kids_book') {
                v = 'book';
                setScanPref('shelf_media_type', v);
            }
            return v;
        })(),
        platform: scanPref('shelf_platform') || '',
        location: scanPref('shelf_location') || '',
        readingStatus: (function () {
            // Validated against the server's status values in init(), once
            // data-status-labels has been parsed.
            return scanPref('shelf_reading_status') || '';
        })(),
        // The default-status words for the current media type, and whether
        // that type carries a status at all (refreshStatusLabels).
        statusLabelSets: {},
        statusWords: {
            want_to_read: t('Want to'), reading: t('In progress'),
            paused: t('Paused'), dnf: t('Did not finish'), read: t('Finished')
        },
        statusTypeOk: true,
        statusDisabled: false,
        checkFirst: scanPref('shelf_scan_check') === 'on',
        borrowerId: '',
        cameraActive: false,
        scanPaused: false,
        scanLoading: false,
        scanResult: false,
        checkBusy: false,  // an Add pressed in the overlay is out
        scanner: false,
        lastScanned: '',
        lastScanTime: 0,
        // The open audit session's id ('' when none), mirrored to
        // localStorage so a reload resumes it. The strip is the authority:
        // syncAuditFromStrip() overwrites this from every fragment it renders.
        auditId: (function() {
            return scanPref('shelf_audit_id');
        })(),
        isZxingFallback: false,
        manualOpen: false,
        recentScansRequest: 0,

        modes: [
            {id: 'add', label: t('Add')},
            {id: 'wishlist', label: t('Wishlist')},
            {id: 'lend', label: t('Lend')},
            {id: 'return', label: t('Return')},
            {id: 'move', label: t('Move')},
            {id: 'inventory', label: t('Inventory')},
            {id: 'lookup', label: t('Lookup')},
            {id: 'quick_rate', label: t('Quick Rate')},
        ],

        // Alpine's CSP build can't call t() in an expression: the scan form's
        // mode- and type-dependent wording comes from these getters.
        get locationLabel() {
            return this.mode === 'move' ? t('Target Location') : this.mode === 'inventory' ? t('Auditing Location') : t('Location');
        },
        get barcodeOnly() {
            return ['lend', 'return', 'move', 'inventory', 'lookup', 'quick_rate'].indexOf(this.mode) !== -1;
        },
        get barcodeLabel() { return this.barcodeOnly ? t('Barcode') : t('ISBN / UPC'); },
        get barcodePlaceholder() {
            if (this.barcodeOnly) return t('Scan barcode...');
            if (this.mediaType === 'auto') return t('Scan any barcode...');
            return ['video_game', 'board_game', 'puzzle'].indexOf(this.mediaType) !== -1 ? t('Scan UPC barcode...') : t('Scan or type ISBN...');
        },
        get titlePlaceholder() {
            return {auto: t('Title or author...'), video_game: t('Game title...'), board_game: t('Game title...'), dvd: t('Movie or TV title...')}[this.mediaType] ||
                t('Book title or author...');
        },
        get resultsHeading() {
            return {add: t('Recently Added'), wishlist: t('Added to Wishlist'), lend: t('Checked Out'), 'return': t('Returned'),
                    move: t('Moved'), inventory: t('Scanned Items'), lookup: t('Lookup Results'),
                    quick_rate: t('Marked as finished')}[this.mode] || t('Results');
        },

        get modeConfig() {
            var configs = {
                add: {heading: t('Add Items'), description: t('Scan barcodes to add items to your collection.')},
                wishlist: {heading: t('Add to Wishlist'), description: t('Scan to save items you want but haven\'t bought yet.')},
                lend: {heading: t('Lend Items'), description: t('Select a borrower, then scan items to check them out.')},
                'return': {heading: t('Return Items'), description: t('Scan items to check them back in.')},
                move: {heading: t('Move Items'), description: t('Select a target location, then scan items to move them.')},
                inventory: {heading: t('Inventory Audit'), description: t('Select a location and scan every item you find there. Start an audit to get a report.')},
                lookup: {heading: t('Lookup'), description: t('Scan to check if an item is in your collection. No changes are made.')},
                quick_rate: {heading: t('Quick Rate'), description: t('Scan to mark items as read or completed.')},
            };
            return configs[this.mode] || configs.add;
        },

        loadRecentScans(m) {
            var self = this;
            var request = ++this.recentScansRequest;
            var results = document.getElementById('scan-results');
            var newest = function() {
                return Array.from(results.children).find(function(el) { return !isCheckCard(el); });
            };
            var newestResult = newest();
            fetch(shelfUrl('/api/recent-scans?mode=' + encodeURIComponent(m)))
                .then(function(r) {
                    if (!r.ok) throw new Error('HTTP ' + r.status);
                    // An expired session follows its redirect to the sign-in page, a 200.
                    if (r.redirected) throw new Error('signed out');
                    return r.text();
                })
                .then(function(html) {
                    // A newer history load or an inserted scan card makes this snapshot stale.
                    // Check cards are no history. They stay on top, in place, so the focus
                    // and an Add that is out are not disturbed.
                    if (request === self.recentScansRequest && newest() === newestResult) {
                        Array.from(results.childNodes).forEach(function(node) {
                            if (!isCheckCard(node)) node.remove();
                        });
                        results.insertAdjacentHTML('beforeend', html);
                        htmx.process(results);
                    }
                })
                .catch(function() {
                    showToast(t('Could not load recent scans'), 'error');
                });
        },

        toggleManual() {
            this.manualOpen = !this.manualOpen;
        },

        setMode(m) {
            this.mode = m;
            setScanPref('shelf_scan_mode', m);
            this.loadRecentScans(m);
            if (m === 'inventory') this.refreshAudit();
            clearTitleSearch();
        },

        // @change handlers (CSP build: no localStorage/document in templates)
        persistMediaType() {
            setScanPref('shelf_media_type', this.mediaType);
            clearTitleSearch();
        },

        persistLocation() {
            setScanPref('shelf_location', this.location);
        },

        persistPlatform() {
            setScanPref('shelf_platform', this.platform);
        },

        persistReadingStatus() {
            setScanPref('shelf_reading_status', this.readingStatus);
        },

        persistCheckFirst() {
            setScanPref('shelf_scan_check', this.checkFirst ? 'on' : null);
        },

        // The neutral pairs, for a page whose data-status-labels is missing
        // or malformed (G91): the control must still offer every state.
        statusFallbackPairs() {
            return [['want_to_read', t('Want to')], ['reading', t('In progress')],
                    ['paused', t('Paused')], ['dnf', t('Did not finish')],
                    ['read', t('Finished')]];
        },

        // Auto gets the neutral words; a type outside the map has no status,
        // so the control is disabled and keeps the neutral words.
        refreshStatusLabels() {
            var sets = this.statusLabelSets;
            var pairs = sets[this.mediaType] || sets.auto || this.statusFallbackPairs();
            this.statusTypeOk = this.mediaType === 'auto' || !!sets[this.mediaType];
            if (!this.statusTypeOk) pairs = sets.auto || this.statusFallbackPairs();
            var words = {};
            pairs.forEach(function (p) { words[p[0]] = p[1]; });
            this.statusWords = words;
            this.statusDisabled = (this.mode !== 'add' && this.mode !== 'wishlist') || !this.statusTypeOk;
        },

        // Client-side validation before form submit
        init() {
            var self = this;

            // Lending off (or any feature whose scan_modes the registry
            // disabled) removes its modes from the row. Read through the
            // root's data attribute, tolerating its absence or an empty
            // value (G91: no throw inside init()). If the mode restored
            // from localStorage above is no longer offered, fall back to
            // 'add' the same way the manual-panel normalization below
            // does — this also tidies any other unknown stored value,
            // since an id that matches nothing in `this.modes` is caught
            // by the same check regardless of why it is unknown.
            var offEl = document.querySelector('[data-off-modes]');
            var offModes = (offEl && offEl.dataset.offModes) ? offEl.dataset.offModes.split(' ') : [];
            this.modes = this.modes.filter(function(m) { return offModes.indexOf(m.id) === -1; });
            // An audit report's Add link seeds Add mode and a code on the
            // root; a location page's Audit link seeds Inventory mode and a
            // location. A seed wins over the stored value. The code is put in
            // the input and never submitted, and no audit is started. Absent
            // or empty is fine.
            var seedEl = document.querySelector('[data-seed-mode]');
            var seedMode = seedEl ? seedEl.dataset.seedMode : '';
            if (seedMode === 'add' || seedMode === 'inventory') {
                this.mode = seedMode;
                setScanPref('shelf_scan_mode', seedMode);
            }
            // An audit still open in this browser selects its own location
            // when its strip arrives (syncAuditFromStrip), over this one.
            var locationEl = document.querySelector('[data-seed-location]');
            var seedLocation = locationEl ? (locationEl.dataset.seedLocation || '') : '';
            if (seedLocation) {
                this.location = seedLocation;
                try { this.persistLocation(); } catch (err) { /* private mode */ }
            }
            // Read once: a reload must not undo a later choice.
            var address = new URL(window.location.href);
            if (address.searchParams.has('location')) {
                address.searchParams.delete('location');
                if (seedMode === 'inventory') address.searchParams.delete('mode');
                history.replaceState(history.state, '', address);
            }
            var codeEl = document.querySelector('[data-seed-code]');
            var seedCode = codeEl ? (codeEl.dataset.seedCode || '') : '';
            if (!this.modes.some(function(m) { return m.id === self.mode; })) {
                this.mode = 'add';
                setScanPref('shelf_scan_mode', 'add');
            }

            // The manual panel's open state is seeded server-side from
            // ?add=manual, so there is no URL parsing here and no
            // open-then-populate flash.
            var seed = document.querySelector('[data-manual-open]');
            this.manualOpen = !!(seed && seed.dataset.manualOpen === 'true');

            // Default-status words per media type, from the root (G91: absence
            // or a bad value never throws). A watch, not a hook in
            // persistMediaType(): auto-detect and restore change it too.
            var labelsEl = document.querySelector('[data-status-labels]');
            try {
                this.statusLabelSets = JSON.parse((labelsEl && labelsEl.dataset.statusLabels) || '{}') || {};
            } catch (err) {
                this.statusLabelSets = {};
            }
            // The stored default must be one of the server's status values;
            // anything else (an old or hand-edited value) becomes none.
            var okPairs = this.statusLabelSets.auto || this.statusFallbackPairs();
            var okValues = [''].concat(okPairs.map(function (p) { return p[0]; }));
            if (okValues.indexOf(this.readingStatus) === -1) this.readingStatus = '';

            // ...but `mode` is restored from localStorage above, and six of
            // the eight modes hide the panel AND its only toggle. Without
            // this, every returning user whose last mode was Lookup follows
            // Home's "Add by hand" link and sees nothing change. Normalize
            // before Alpine paints. A seeded 'wishlist' is preserved:
            // arriving by deep link must not move someone off wishlist mode.
            if (this.manualOpen && this.mode !== 'add' && this.mode !== 'wishlist') {
                this.mode = 'add';
                setScanPref('shelf_scan_mode', 'add');
            }
            this.loadRecentScans(this.mode);
            // The page opens in the mode used last. Whoever cannot see the row must hear
            // that a scan will not add. Add, the first mode, needs no word.
            if (this.mode !== 'add' && window.shelfAnnounce) window.shelfAnnounce(this.modeConfig.heading);

            if (seedCode) {
                var isbnInput = document.getElementById('isbn-input');
                if (isbnInput) {
                    isbnInput.value = seedCode;
                    isbnInput.focus();
                }
            }

            // Both inputs to the default-status control change from more than
            // one place (setMode, auto-detect, the restore above), so watch them.
            this.refreshStatusLabels();
            this.$watch('mediaType', function () { self.refreshStatusLabels(); });
            this.$watch('mode', function () { self.refreshStatusLabels(); });
            // scan-queue.js leaves the barcode field alone while the camera is open.
            this.$watch('cameraActive', function (open) {
                document.dispatchEvent(new CustomEvent('shelf:camera-open', { detail: open }));
            });

            // One delegated listener for every way in (#120). A button in a
            // swapped-in search-result fragment has no reliable Alpine scope
            // and the CSP forbids inline onclick, so each way in is a plain
            // button carrying three data attributes and no JS of its own —
            // and it survives every HTMX swap.
            document.addEventListener('click', function (e) {
                var btn = e.target.closest ? e.target.closest('[data-manual-add]') : null;
                if (!btn) return;
                e.preventDefault();
                self.manualOpen = true;
                window.dispatchEvent(new CustomEvent('shelf:manual-add', {
                    detail: {
                        title: btn.dataset.manualAddTitle || '',
                        media_type: btn.dataset.manualAddType || ''
                    }
                }));
            });
            var form = document.querySelector('form[hx-post="' + shelfUrl('/api/scan') + '"]');
            if (form) {
                // scan-queue.js asks before it takes a scan. Read the values it
                // will send, not component state, so the two cannot disagree (G2).
                form.addEventListener('shelf:scan-submit', function(e) {
                    var values = e.detail.values;
                    if (values.mode === 'lend' && !values.borrower_id) {
                        e.preventDefault();
                        showToast(t('Select a borrower first'), 'error');
                    } else if ((values.mode === 'move' || values.mode === 'inventory') && !values.location_id) {
                        e.preventDefault();
                        showToast(t('Select a location first'), 'error');
                    }
                });
            }

            // One listener for the audit strip (G6: afterSwap, not
            // afterSettle). (a) A strip fragment landed: sync auditId from it.
            // (b) A scan card landed in Inventory mode with an audit open —
            // typed form or a legacy card's repost, both /api/scan — so the
            // strip's counts are stale. The camera path refreshes itself.
            document.body.addEventListener('htmx:afterSwap', function(e) {
                var detail = e.detail || {};
                var target = detail.target;
                if (target && target.id === 'audit-strip') {
                    self.syncAuditFromStrip(target);
                    return;
                }
                var path = detail.requestConfig && detail.requestConfig.path;
                if (path === shelfUrl('/api/scan') && self.mode === 'inventory' && self.auditId) {
                    self.refreshAudit();
                }
            });
            // The card in the overlay can be answered in the list below as well.
            // Then there is nothing left to ask, and the camera goes on.
            var list = document.getElementById('scan-results');
            if (list) {
                new MutationObserver(function() {
                    if (self.scanPaused && overlayCard && !overlayCard.isConnected && !self.checkBusy) self.resumeScanning();
                }).observe(list, { childList: true });
            }
            var strip = document.getElementById('audit-strip');
            if (strip) {
                strip.addEventListener('click', function(e) {
                    if (e.target.closest && e.target.closest('[data-audit-leave]')) self.leaveAudit();
                });
            }
            if (this.mode === 'inventory') this.refreshAudit();
        },

        // The selected location's name, for the whole-library strip: there
        // every scan files the book at this location, so it must stay in view
        // as the user walks from room to room (QA audit-sessions Obs 1).
        get scanLocationName() {
            var id = this.location;
            var select = document.getElementById('location');
            if (!id || !select) return t('no location');
            for (var i = 0; i < select.options.length; i++) {
                if (select.options[i].value === id) return select.options[i].textContent.trim();
            }
            return t('no location');
        },

        // Ask the server for the strip: the open session's summary, or the
        // start-or-join view when auditId is empty, finished or deleted.
        refreshAudit() {
            var url = shelfUrl('/api/audits/summary?audit_id=' + encodeURIComponent(this.auditId || ''));
            htmx.ajax('GET', url, {target: '#audit-strip', swap: 'innerHTML'});
        },

        syncAuditFromStrip(strip) {
            var root = strip.firstElementChild;
            if (!root || !root.dataset) return;
            var id = root.dataset.auditId || '';
            var auditLocation = root.dataset.auditLocation || '';
            this.auditId = id;
            setScanPref('shelf_audit_id', id || null);
            // A location audit takes scans only at its own location, so
            // starting, joining or resuming one selects it — through state,
            // so x-model keeps the select in step.
            if (id && auditLocation && this.location !== auditLocation) {
                this.location = auditLocation;
                this.persistLocation();
            }
        },

        // Leave: this device stops scanning into the audit; the audit stays open.
        leaveAudit() {
            this.auditId = '';
            setScanPref('shelf_audit_id', null);
            this.refreshAudit();
        },

        async toggleCamera() {
            if (this.cameraActive) {
                await this.stopCamera();
            } else {
                await this.startCamera();
            }
        },

        // After a wait: is this still the page's camera, and still open?
        ownsCamera(scanner) {
            return this.scanner === scanner && this.cameraActive;
        },

        async startCamera() {
            var scanner = this.scanner;
            try {
                this.cameraActive = true;
                this.scanPaused = false;
                this.scanResult = false;
                overlayCard = null;

                this.scanner = window.createBarcodeScanner({
                    html5ElId: 'camera-reader',
                    videoEl: 'zxing-video',
                    html5Config: { fps: 10, qrbox: { width: 280, height: 100 }, aspectRatio: 1.5 },
                    onDecode: (decodedText) => this.onScan(decodedText)
                });
                // Read back, because Alpine hands out a proxy that never equals the
                // object it wraps.
                scanner = this.scanner;
                this.isZxingFallback = scanner.engine === 'zxing';
                this.scanLoading = this.isZxingFallback;

                // Let the paired x-show containers settle before the engine
                // grabs its target element.
                await this.$nextTick();
                if (!this.ownsCamera(scanner)) return;

                var live = await scanner.start();
                if (!live || !this.ownsCamera(scanner)) return;
                this.scanLoading = false;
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
            this.scanLoading = false;
            if (!window.isSecureContext) {
                showToast(t('Camera requires HTTPS. Open Shelf through an HTTPS reverse proxy, or leave SHELF_TLS on.'), 'error');
            } else {
                showToast(t('Camera access denied. Check browser permissions for this site.'), 'error');
            }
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
            overlayCard = null;
            this.checkBusy = false;
            if (scanner) await scanner.stop();
        },

        // What the overlay shows of a card.
        overlayResult(outcome, card, code) {
            var check = outcome.status === 'scan_check';
            var type = check && card.querySelector('[data-scan-type="overridden"]');
            var add = check && card.querySelector('form button[type="submit"]');
            return {
                ok: outcome.ok,
                warn: outcome.warn,
                info: outcome.info,
                label: outcome.label || t('done'),
                title: outcome.title,
                authors: outcome.authors,
                notice: outcome.notice,
                cover: outcome.cover,
                coverShape: outcome.coverShape,
                type: type ? type.textContent.trim() : '',
                addWord: add ? add.textContent.trim() : '',
                check: check,
                isbn: code
            };
        },

        // Add in the overlay sends the card's own form, so the page treats it like
        // any Add. After a failure the card is still there, and so are the buttons;
        // app.js has said what happened.
        overlayAdd() {
            var self = this, card = overlayCard;
            if (this.checkBusy || !card) return;
            if (checkCardBusy(card)) return; // pressed in the list already
            var form = card.querySelector('form'), xhr = null;
            var started = function(e) { if (e.detail.elt === form) xhr = e.detail.xhr; };
            this.checkBusy = true;
            // htmx sends at once or not at all.
            document.body.addEventListener('htmx:beforeSend', started);
            form.requestSubmit(form.querySelector('button[type="submit"]'));
            document.body.removeEventListener('htmx:beforeSend', started);
            if (!xhr) {
                this.checkBusy = false;
                return;
            }
            // loadend comes after htmx has put the answer in the card's place.
            xhr.addEventListener('loadend', function() {
                if (overlayCard !== card) return; // the camera was closed meanwhile
                self.checkBusy = false;
                var answer = xhr.status >= 200 && xhr.status < 300 && scanReplyCard(xhr.responseText);
                if (!answer) return;
                overlayCard = null;
                self.scanResult = self.overlayResult(scanCardOutcome(answer), answer, self.scanResult.isbn);
            }, { once: true });
        },

        overlayCancel() {
            var card = overlayCard;
            if (this.checkBusy || !card || !cancelCheckCard(card)) return;
            var code = this.scanResult.isbn;
            this.resumeScanning();
            // The item is still in front of the camera: do not ask again at once.
            this.lastScanned = code;
            this.lastScanTime = Date.now();
        },

        async resumeScanning() {
            overlayCard = null;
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
            if (this.scanPaused) return;

            // Client-side validation
            if (this.mode === 'lend' && !this.borrowerId) {
                showToast(t('Select a borrower first'), 'error');
                return;
            }
            if ((this.mode === 'move' || this.mode === 'inventory') && !this.location) {
                showToast(t('Select a location first'), 'error');
                return;
            }

            var now = Date.now();
            if (code === this.lastScanned && now - this.lastScanTime < 3000) {
                this.lastScanTime = now; // still in view: it counts again once it was away for 3 s
                return;
            }
            this.lastScanned = code;
            this.lastScanTime = now;

            // Pause scanner immediately
            this.scanPaused = true;
            this.scanLoading = true;
            this.scanResult = false;
            if (this.scanner) {
                try { await this.scanner.pause(); } catch(e) {}
            }

            document.dispatchEvent(new CustomEvent('shelf:camera-scan'));
            // Submit scan via fetch so we can capture the result
            var form = document.querySelector('form[hx-post="' + shelfUrl('/api/scan') + '"]');
            var formData = new FormData(form);
            formData.set('isbn', code);
            formData.set('mode', this.mode);
            if (this.mode === 'lend') formData.set('borrower_id', this.borrowerId);
            var outcome = null;
            try {
                var resp = await fetch(shelfUrl('/api/scan'), { method: 'POST', headers: window.withReadingAs({ 'X-CSRF-Token': window.csrfToken() }), body: formData });
                // 409: this page was drawn for another person or library.
                // Nothing was written, and the page stays (app.js, `refuse`).
                if (resp.status === 409) {
                    this.scanResult = { ok: false, warn: false, info: false, label: t('error'), title: announceDrawnForAnother(), isbn: code };
                    return;
                }
                // fetch follows an expired session's 303 to the sign-in page's
                // 200, so `redirected` is tested before `ok`.
                if (resp.redirected || resp.status === 401) {
                    announceSignedOut();
                    this.scanResult = { ok: false, warn: false, info: false, label: t('error'), title: t('You are signed out. Sign in and try again.'), signedOut: true, isbn: code };
                    return;
                }
                var refused = await refusalSentence(resp);
                if (refused) {
                    this.scanResult = { ok: false, warn: false, info: false, label: t('error'), title: refused, isbn: code };
                    return;
                }
                if (!resp.ok) throw new Error('HTTP ' + resp.status);
                var html = await resp.text();

                // Find the card before anything is inserted: a reply without
                // one is not a scan result, so it goes to the catch below.
                var card = scanReplyCard(html);
                if (!card) throw new Error('no scan card in the reply');

                // Insert result into the scan results list
                var results = document.getElementById('scan-results');
                results.insertAdjacentHTML('afterbegin', html);
                var inserted = results.firstElementChild;
                htmx.process(inserted);
                // insertAdjacentHTML fires no htmx:afterSwap, so mirror the
                // session tags / reading status into the new card by hand.
                syncDefaultTags();
                syncDefaultReadingStatus();

                // Read the card to show in the overlay. scanCardOutcome (app.js)
                // reads the card's own data-scan-* attributes; it is the same
                // reader the typed/Enter toast uses, so the two paths cannot
                // drift apart the way two class-substring parsers did.
                outcome = scanCardOutcome(card);

                // Both legacy cards require the user's interaction with the
                // card below the camera — an ambiguous choice, or the five
                // typed digits. Stop scanning so another frame cannot enqueue
                // a second unresolved choice and swap the card out from
                // under the user.
                if (outcome && (outcome.status === 'legacy_ambiguous' || outcome.status === 'legacy_incomplete' || outcome.status === 'board_game_choice' || outcome.status === 'music_choice' || outcome.status === 'film_choice')) {
                    if (this.scanner) {
                        try { await this.scanner.stop(); } catch (e) {}
                        this.scanner = false;
                    }
                    this.cameraActive = false;
                    this.scanPaused = false;
                    this.scanLoading = false;
                    this.scanResult = false;
                    showToast(outcome.status === 'board_game_choice' ? t('Choose the matching game below')
                        : outcome.status === 'music_choice' ? t('Choose the matching release below')
                        : outcome.status === 'film_choice' ? t('Choose the matching title below')
                        : outcome.status === 'legacy_ambiguous' ? t('Choose the matching book below') : t('Type the five digits below'),
                        (outcome.status === 'music_choice' || outcome.status === 'film_choice') ? 'info' : 'warning');
                    return;
                }

                // An item found and not filed: the overlay asks, and the camera stays.
                overlayCard = outcome.status === 'scan_check' ? inserted : null;
                this.scanResult = this.overlayResult(outcome, card, code);

                // The server recorded the scan into the open audit; refresh
                // the strip's counts (the typed path does this on afterSwap).
                if (this.mode === 'inventory' && this.auditId) this.refreshAudit();
            } catch (err) {
                outcome = null;
                this.scanResult = { ok: false, warn: false, info: false, label: t('error'), title: t('Scan failed'), isbn: code };
            } finally {
                // First, so a missing scan-sound.js cannot leave the spinner up.
                this.scanLoading = false;
                announceOverlay(this.scanResult);
                playScanSound(scanSoundFor(outcome));
            }
        }
    }
}

// CSP build has no global fallback — register so x-data="scanPage" resolves.
document.addEventListener('alpine:init', function () {
    Alpine.data('scanPage', scanPage);
});
