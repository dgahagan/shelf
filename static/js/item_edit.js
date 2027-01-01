function coverDrop() {
    return {
        dragging: false,
        preview: false,
        ownedPreview: '',
        releasePreview() {
            if (this.ownedPreview) URL.revokeObjectURL(this.ownedPreview);
            this.ownedPreview = '';
        },
        destroy() {
            this.releasePreview();
        },
        handleDrop(e) {
            this.dragging = false;
            var file = e.dataTransfer.files[0];
            if (file && file.type.startsWith('image/')) {
                var dt = new DataTransfer();
                dt.items.add(file);
                this.$refs.coverInput.files = dt.files;
                this.handleFile({target: this.$refs.coverInput});
            }
        },
        handleFile(e) {
            var file = e.target.files[0];
            this.releasePreview();
            this.preview = false;
            if (file) {
                this.ownedPreview = URL.createObjectURL(file);
                this.preview = this.ownedPreview;
            }
        }
    };
}

function isbnCamera() {
    return {
        cameraActive: false,
        scanner: false,
        isZxingFallback: false,
        accepted: false,
        status: t('Point the camera at a 978 or 979 ISBN barcode.'),

        // After a wait: is this still the page's camera, and still open?
        ownsCamera(scanner) {
            return this.scanner === scanner && this.cameraActive;
        },

        async startCamera() {
            if (this.cameraActive) return;
            this.cameraActive = true;
            this.accepted = false;
            this.status = t('Starting camera…');
            var scanner = this.scanner;
            try {
                this.scanner = window.createBarcodeScanner({
                    html5ElId: 'edit-isbn-camera-reader',
                    videoEl: 'edit-isbn-zxing-video',
                    html5Config: { fps: 10, qrbox: { width: 280, height: 100 }, aspectRatio: 1.5 },
                    onDecode: (decodedText) => this.acceptDecoded(decodedText)
                });
                // Read back, because Alpine hands out a proxy that never equals the
                // object it wraps.
                scanner = this.scanner;
                this.isZxingFallback = scanner.engine === 'zxing';
                await this.$nextTick();
                if (!this.ownsCamera(scanner)) return;
                var live = await scanner.start();
                if (!live || !this.ownsCamera(scanner)) return;
                this.status = t('Point the camera at a 978 or 979 ISBN barcode.');
            } catch (err) {
                if (!this.ownsCamera(scanner)) return;
                this.scanner = false;
                this.cameraActive = false;
                this.isZxingFallback = false;
                if (!window.isSecureContext) {
                    showToast(t('Camera requires HTTPS. Open Shelf through an HTTPS reverse proxy, or leave SHELF_TLS on.'), 'error');
                } else {
                    showToast(t('Camera access denied. Check browser permissions for this site.'), 'error');
                }
            }
        },

        async stopCamera() {
            // The page's own state first, so nothing after the wait can undo a
            // camera opened meanwhile.
            var scanner = this.scanner;
            this.scanner = false;
            this.cameraActive = false;
            this.isZxingFallback = false;
            if (scanner) await scanner.stop();
        },

        acceptDecoded(decodedText) {
            if (this.accepted) return;
            var digits = String(decodedText || '').replace(/\D/g, '');
            if (digits.length !== 13 || (digits.slice(0, 3) !== '978' && digits.slice(0, 3) !== '979')) {
                this.status = t('That barcode is not a 978/979 ISBN. Try again.');
                return;
            }
            var input = document.getElementById('isbn');
            if (!input) return;
            this.accepted = true;
            input.value = digits;
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
            this.stopCamera().then(function () {
                input.focus();
                input.select();
            });
        }
    };
}

function validEan13(code) {
    if (!/^\d{13}$/.test(code)) return false;
    var total = 0;
    for (var i = 0; i < 12; i += 1) total += parseInt(code[i], 10) * (i % 2 ? 3 : 1);
    return ((10 - (total % 10)) % 10) === parseInt(code[12], 10);
}

function validUpcA(code) {
    if (!/^\d{12}$/.test(code)) return false;
    var total = 0;
    for (var i = 0; i < 11; i += 1) total += parseInt(code[i], 10) * (i % 2 ? 1 : 3);
    return ((10 - (total % 10)) % 10) === parseInt(code[11], 10);
}

function canonicalEditUpc(raw) {
    var digits = String(raw || '').replace(/\D/g, '');
    if (digits.length === 12 && validUpcA(digits)) return '0' + digits;
    if (digits.length === 13 && digits.slice(0, 3) !== '978' && digits.slice(0, 3) !== '979' && validEan13(digits)) return digits;
    return '';
}

function upcCamera() {
    return {
        cameraActive: false,
        scanner: false,
        isZxingFallback: false,
        accepted: false,
        status: t('Point the camera at a UPC-A or EAN-13 retail barcode.'),

        // After a wait: is this still the page's camera, and still open?
        ownsCamera(scanner) {
            return this.scanner === scanner && this.cameraActive;
        },

        async startCamera() {
            if (this.cameraActive) return;
            this.cameraActive = true;
            this.accepted = false;
            this.status = t('Starting camera…');
            var scanner = this.scanner;
            try {
                this.scanner = window.createBarcodeScanner({
                    html5ElId: 'edit-upc-camera-reader',
                    videoEl: 'edit-upc-zxing-video',
                    html5Config: { fps: 10, qrbox: { width: 280, height: 100 }, aspectRatio: 1.5 },
                    onDecode: (decodedText) => this.acceptDecoded(decodedText)
                });
                // Read back, because Alpine hands out a proxy that never equals the
                // object it wraps.
                scanner = this.scanner;
                this.isZxingFallback = scanner.engine === 'zxing';
                await this.$nextTick();
                if (!this.ownsCamera(scanner)) return;
                var live = await scanner.start();
                if (!live || !this.ownsCamera(scanner)) return;
                this.status = t('Point the camera at a UPC-A or EAN-13 retail barcode.');
            } catch (err) {
                if (!this.ownsCamera(scanner)) return;
                this.scanner = false;
                this.cameraActive = false;
                this.isZxingFallback = false;
                if (!window.isSecureContext) {
                    showToast(t('Camera requires HTTPS. Open Shelf through an HTTPS reverse proxy, or leave SHELF_TLS on.'), 'error');
                } else {
                    showToast(t('Camera access denied. Check browser permissions for this site.'), 'error');
                }
            }
        },

        async stopCamera() {
            // The page's own state first, so nothing after the wait can undo a
            // camera opened meanwhile.
            var scanner = this.scanner;
            this.scanner = false;
            this.cameraActive = false;
            this.isZxingFallback = false;
            if (scanner) await scanner.stop();
        },

        acceptDecoded(decodedText) {
            if (this.accepted) return;
            var canonical = canonicalEditUpc(decodedText);
            if (!canonical) {
                this.status = t('That is not a valid UPC-A / EAN-13 retail barcode. Try again.');
                return;
            }
            var input = document.getElementById('upc');
            if (!input) return;
            this.accepted = true;
            input.value = canonical;
            input.dispatchEvent(new Event('input', { bubbles: true }));
            input.dispatchEvent(new Event('change', { bubbles: true }));
            this.stopCamera().then(function () {
                input.focus();
                input.select();
            });
        }
    };
}

function updateEditSectionVisibility(root) {
    var mediaSelect = root.querySelector('#media_type');
    if (!mediaSelect) return;
    var mediaType = mediaSelect.value;
    root.querySelectorAll('[data-media-types]').forEach(function (element) {
        var supported = (element.dataset.mediaTypes || '').split(/\s+/).filter(Boolean);
        var alwaysVisible = element.dataset.alwaysVisible === 'true';
        element.hidden = !alwaysVisible && supported.indexOf(mediaType) === -1;
    });
}

// A minimum of players above the maximum is held back here, so the reason stands at
// the field and nothing is sent. The route checks again. As in the route, a pair that
// the form was opened with does not stop another edit. A hidden field never holds a
// save back: the browser could not show why.
function checkPlayerLimits(root) {
    var block = root.querySelector('[data-players-order]');
    if (!block) return;
    var min = block.querySelector('#min_players'), max = block.querySelector('#max_players');
    var wrong = !max.closest('[hidden]') && min.value !== '' && max.value !== '' &&
        Number(min.value) > Number(max.value) &&
        (min.value !== min.defaultValue || max.value !== max.defaultValue);
    max.setCustomValidity(wrong ? block.dataset.playersOrder : '');
}

document.addEventListener('DOMContentLoaded', function () {
    var root = document.querySelector('[data-item-edit-sections]');
    if (!root) return;
    var mediaSelect = root.querySelector('#media_type');
    updateEditSectionVisibility(root);
    if (mediaSelect) {
        mediaSelect.addEventListener('change', function () {
            updateEditSectionVisibility(root);
            checkPlayerLimits(root);
        });
    }
    root.addEventListener('input', function () { checkPlayerLimits(root); });
    // Before the browser judges the form. Enter in a field clicks this button too, and
    // values that Back restored came without an input event.
    var save = root.querySelector('#item-edit-form [type="submit"]');
    if (save) save.addEventListener('click', function () { checkPlayerLimits(root); });
});

// After a save the page leaves, but that load can be stopped, and the old form can save
// again. Its hidden fields then have to say what is stored now: the route drops a blank in
// a field drawn empty, and a rating or visibility that did not change. By what was sent,
// because the person may have typed since. A name sent blank stays on the list.
function redrawSavedForm(form, sent) {
    var drawn = form.elements.drawn_empty;
    var returned = lostItsPlace(form, sent);
    drawn.value = drawn.value.split(/\s+/).filter(function (name) {
        return name && !String(sent.get(name) || '').trim();
    }).join(' ');
    [['original_rating', 'rating'], ['original_visibility', 'visibility'],
     ['drawn_media_type', 'media_type'], ['original_owned', 'owned'],
     ['original_location_id', 'location_id'],
     ['original_lender', 'lender'], ['original_borrowed_due', 'borrowed_due']].forEach(function (pair) {
        // The last one: a tick box posts a hidden 0 before its 1.
        if (form.elements[pair[0]] && sent.has(pair[1])) form.elements[pair[0]].value = sent.getAll(pair[1]).pop();
    });
    if (!returned) return;
    // Back fills a fresh form with what this one held, so the old place would look like a
    // new choice and put the book back on its shelf. With `autocomplete` off the browser
    // leaves this one field as the server drew it. A place picked since the save stays.
    var place = form.elements.location_id;
    if (place.value === sent.get('location_id')) {
        place.value = '';
        place.autocomplete = 'off';
    }
    form.elements.original_location_id.value = '';
    drawn.value += ' location_id';
}

// Did this save end the loan, and with it the place? As `borrowings.form_change` decides:
// a place that was changed in the same save stays, and so does that of a bought item.
// Asked before the hidden fields change.
function lostItsPlace(form, sent) {
    return !!sent.get('borrowing_id') && sent.getAll('borrowed').pop() === '0'
        && sent.getAll('owned').pop() !== '1' && !!sent.get('location_id')
        && sent.get('location_id') === form.elements.original_location_id.value;
}

// Unticking Borrowed is the same as Returned, so it asks the same question. Buying the
// item keeps the locations, and a page that stays after the save does not ask again.
document.addEventListener('htmx:confirm', function (event) {
    var form = event.detail.elt;
    if (form.id !== 'item-edit-form') return;
    var boxes = form.querySelector('[data-return-confirm]');
    if (!boxes || boxes.querySelector('[type=checkbox][name=borrowed]').checked
        || boxes.querySelector('[type=checkbox][name=owned]').checked) return;
    if (!confirm(boxes.dataset.returnConfirm)) event.preventDefault();
});

document.addEventListener('htmx:afterRequest', function (event) {
    var form = event.detail.elt, xhr = event.detail.xhr;
    if (form.id !== 'item-edit-form' || xhr.status !== 200 || !xhr.getResponseHeader('HX-Redirect')) return;
    redrawSavedForm(form, event.detail.requestConfig.formData);
    var boxes = form.querySelector('[data-return-confirm]');
    if (boxes) boxes.removeAttribute('data-return-confirm');
});

// Back draws the page afresh, and the browser then fills in what the form held. A loan that
// ended since (Returned on the item's page) came back that way: the next save opened a new
// one on the old shelf. So a tick that the server did not draw goes, with its name, date and
// location, and "I own this" is as the server has it. Other fields keep what was typed.
// Only for an item that had a loan before, and never after a plain visit, where a person
// may tick the box before the page has loaded.
function dropEndedLoan(event) {
    var form = document.getElementById('item-edit-form');
    var box = form && form.querySelector('#edit-borrowed');
    var visit = performance.getEntriesByType('navigation')[0];
    if (!box || event.persisted || !visit || visit.type === 'navigate') return;
    if (form.elements.borrowing_id.value || form.elements.newest_borrowing_id.value === '0'
        || !box.checked || box.defaultChecked) return;
    [box, form.querySelector('[type=checkbox][name=owned]')].forEach(function (one) {
        if (one.checked === one.defaultChecked) return;
        one.checked = one.defaultChecked;
        one.dispatchEvent(new Event('change', { bubbles: true }));  // x-model reads it
    });
    form.elements.lender.value = form.elements.lender.defaultValue;
    form.elements.borrowed_due.value = form.elements.borrowed_due.defaultValue;
    var place = form.elements.location_id;
    var drawn = Array.from(place.options).findIndex(function (option) { return option.defaultSelected; });
    place.selectedIndex = Math.max(drawn, 0);
}

document.addEventListener('DOMContentLoaded', function () {
    window.addEventListener('pageshow', dropEndedLoan);
});

// The edit form's ownership checkboxes (#125, #368). Owned and wishlisted are
// independent, except that an owned item cannot be on the wishlist: the
// wishlist box is disabled while "I own this" is checked, and checking it
// clears the wishlist box. Owned and borrowed switch each other off; a merge can
// leave both on, and then the form shows both until one changes. Initial state comes from data attributes, read
// synchronously (G2).
function ownershipBoxes() {
    return {
        owned: false,
        wishlisted: false,
        borrowed: false,
        init() {
            this.owned = this.$el.dataset.owned === '1';
            this.wishlisted = this.$el.dataset.wishlisted === '1';
            this.borrowed = this.$el.dataset.borrowed === '1';
            this.$watch('owned', (value) => {
                if (value) this.wishlisted = this.borrowed = false;
            });
            this.$watch('borrowed', (value) => {
                if (value) this.owned = false;
            });
        }
    };
}

// CSP build has no global fallback — register so x-data components resolve.
document.addEventListener('alpine:init', function () {
    Alpine.data('coverDrop', coverDrop);
    Alpine.data('isbnCamera', isbnCamera);
    Alpine.data('upcCamera', upcCamera);
    Alpine.data('ownershipBoxes', ownershipBoxes);
});
