// --- Scan result card: the one reader of a scan fragment ---
//
// Both consumers of `fragments/scan_result.html` — the typed/Enter path's
// toast below, and the camera overlay in scan.js — used to re-derive the
// outcome by substring-matching Tailwind class names out of the raw HTML
// (`html.indexOf('bg-shelf-warning')`) and to pull fields by first-match-in-
// DOM-order (`.font-medium` -> title, `.text-sm.text-shelf-muted` -> authors).
//
// Two copies of the same guess, and both are one class token away from being
// wrong: any element inside a *successful* card that happens to carry a
// `bg-shelf-warning` background flips the whole card to a failure, and any
// muted small-text paragraph added above the authors line becomes the author.
// The card now states its outcome outright in `data-scan-status`, and names
// each field it wants read. This function is the only place that knows how.
// `data-scan-error` (issue #50) was the last field still read by class: the
// toast picked its text with `.text-shelf-error:not(span)`, which also matched
// the empty `x-text="copyError"` paragraph in the not_found arm's manual-add
// form and rendered a blank pill. Nothing here matches a class any more.
//
// Keep the status lists below in step with the badge's class ternary at the
// foot of fragments/scan_result.html — and with two more consumers that
// classify the same status: the camera overlay's :class ternary in
// scan.html, and the persisted history row in fragments/recent_scans.html.
// All four are halves of one contract, and three of them treat an unlisted
// status as an ERROR, so a status added here and nowhere else renders a
// successful scan in red (issue #116).
var SCAN_OK_STATUSES = [
    'added', 'wishlisted', 'returned', 'confirmed', 'marked_read',
    'checked_out', 'moved', 'found', 'relocated', 'promoted', 'restored',
    'copy_added'
];
var SCAN_WARN_STATUSES = [
    'duplicate', 'already_checked_out', 'not_checked_out', 'legacy_ambiguous',
    'legacy_incomplete', 'in_trash', 'copy_left'
];
// Neither success nor failure: the scan worked and the answer is a report.
// 'elsewhere' is Inventory mode declining to guess which of several copies
// the barcode named, which is the correct outcome, not a warning.
// 'periodical_confirm' is a 977 scan waiting for the user to confirm the
// publication and issue: nothing is filed yet, so neither success nor error.
// 'board_game_choice' is a board game barcode GameUPC could not pin to one
// game: the card below lists the candidates and nothing is filed yet.
// 'music_choice' is a music barcode with several MusicBrainz pressings:
// the card below lists them and nothing is filed yet.
// 'film_choice' is a film barcode whose TMDb match is doubtful: the card
// below lists the candidates and nothing is filed yet.
// 'scan_check' is a scan made with "Check before adding" on: the card shows what
// was found, and nothing is filed before Add.
var SCAN_INFO_STATUSES = ['elsewhere', 'periodical_confirm', 'board_game_choice', 'music_choice', 'film_choice', 'scan_check', 'put_aside'];

// `ok` promises that nothing is left to do, so an item filed without its place
// on the shelf is a `warn`, whatever its status:
// - Shelf Fill's unplaced card carries the scan's own status ('added', say)
//   under an amber badge; its data-shelf-fill-unplaced mark outranks the lists.
// - `needsPlacement` is for a caller whose card replaces one on Shelf Fill. A
//   placed item comes back as 'moved', so 'added', 'promoted' or 'restored'
//   there means filed with no position. The card's own Restore asks for no
//   place, so there the caller passes false.
function scanCardOutcome(root, needsPlacement) {
    if (!root) return null;
    var status = root.getAttribute('data-scan-status') || '';
    var unplaced = root.hasAttribute('data-shelf-fill-unplaced') ||
        (!!needsPlacement && ['added', 'promoted', 'restored'].indexOf(status) !== -1);
    var titleEl = root.querySelector('[data-scan-title]');
    var authorsEl = root.querySelector('[data-scan-authors]');
    var coverEl = root.querySelector('[data-scan-cover]');
    var badgeEl = root.querySelector('[data-scan-badge]');
    var detailEl = root.querySelector('[data-scan-detail]');
    var moreEl = root.querySelector('[data-scan-more]');
    var noticeEl = root.querySelector('[data-search-status]');
    return {
        status: status,
        ok: !unplaced && SCAN_OK_STATUSES.indexOf(status) !== -1,
        warn: unplaced || SCAN_WARN_STATUSES.indexOf(status) !== -1,
        info: !unplaced && SCAN_INFO_STATUSES.indexOf(status) !== -1,
        label: badgeEl ? badgeEl.textContent.trim() : '',
        title: titleEl ? titleEl.textContent.trim() : null,
        authors: authorsEl ? authorsEl.textContent.trim() : null,
        detail: detailEl ? detailEl.textContent.trim() : null,
        // A second sentence of the detail: where a bought wish went, or what to do next.
        more: moreEl ? moreEl.textContent.trim() : null,
        // On a check card: a source that did not answer, or refused.
        notice: noticeEl ? noticeEl.textContent.trim() : null,
        cover: coverEl ? coverEl.getAttribute('src') : null,
        coverShape: coverEl ? coverEl.getAttribute('data-cover-shape') : null
    };
}

// The scan card in a reply's text, or null. A reply without one is not a scan
// result: after an expired session the camera's fetch() follows the redirect and
// brings back the sign-in page with a 200 (htmx gets a 401 instead). Parsed in a
// <template>, so nothing loads.
function scanReplyCard(html) {
    var tpl = document.createElement('template');
    tpl.innerHTML = html || '';
    return tpl.content.querySelector('.scan-result');
}

// What the last answer left for the next page to say (app/next_page.py), or undefined.
// Taken once: the cookie goes with it.
function takeNextPageMessage() {
    var NEXT = 'shelf_next_page_says=';
    var said = document.cookie.split('; ').find(function(c) { return c.startsWith(NEXT); });
    if (!said) return;
    document.cookie = NEXT + '; Max-Age=0; Path=' + (shelfUrl('') || '/');
    return said.slice(NEXT.length);
}

// Are there unsent scans that a reload of this page would lose? scan-queue.js
// marks its form while the browser refuses to store them.
function scansOnlyInMemory() {
    return !!document.querySelector('form[data-scan-queue-memory-only]');
}

// Two refusals that scan-queue.js listens for. `xhr` is the htmx request that was
// refused; a camera scan has none.
// The server answered a scan, a pick, a camera scan or an Add into the results list
// with "signed out", or any request while unsent scans exist only in memory.
function announceSignedOut(xhr) {
    document.dispatchEvent(new CustomEvent('shelf:signed-out', { detail: { xhr: xhr } }));
}
// What a page says when the server refused its write because it was drawn for another
// person or library. The server's 409 says the same.
function drawnForAnotherText() {
    return t('This page is open for another person or library. Nothing was saved. Reload the page to go on as you are now.');
}
// The server refused a write for that reason. Returns the message. scan-queue.js, on
// Scan and Shelf Fill, sets `unsent` while a scan is not answered or not sent: a
// reload can lose it, and the list has advice of its own, so the message then says
// nothing about reloading.
function announceDrawnForAnother(xhr) {
    var detail = { xhr: xhr, unsent: false };
    document.dispatchEvent(new CustomEvent('shelf:drawn-for-another', { detail: detail }));
    return detail.unsent ? t('This page is open for another person or library. Nothing was saved.')
        : drawnForAnotherText();
}

// Is this htmx request a scan, or the follow-up of a scan card (a pick, the
// five digits, Restore)? Ask at htmx:beforeSend only: there detail.elt is the
// sender, but at htmx:beforeSwap htmx has rewritten it to the swap target.
function isScanRequest(detail) {
    var cfg = detail && detail.requestConfig;
    if (!cfg || !cfg.verb || String(cfg.verb).toLowerCase() === 'get') return false;
    var elt = detail.elt, target = detail.target;
    if (elt && elt.getAttribute && elt.getAttribute('data-after-request') === 'clear-scan-input') return true;
    return !!(target && target.classList && target.classList.contains('scan-result'));
}

// Look up again, in Shelf Fill's session panel, scans too. It is not in
// isScanRequest because scan-sound.js shares that, and this button is silent.
function isLookUpAgain(detail) {
    var cfg = detail && detail.requestConfig;
    return !!cfg && String(cfg.verb).toLowerCase() === 'post' &&
        cfg.path === shelfUrl('/api/shelf-fill/scan') &&
        !!detail.target && detail.target.id === 'shelf-fill-results';
}

// Is this htmx request an item added from elsewhere on Scan or Shelf Fill: a change,
// not sent by the barcode form, whose reply goes into that form's results list? Add on
// a title search result, Add by hand, and Look up again. Ask at htmx:beforeRequest or
// htmx:beforeSend only, as for isScanRequest.
function isAddToResults(detail) {
    var cfg = detail && detail.requestConfig;
    var form = document.querySelector('form[data-scan-queue]');
    return !!form && !!cfg && String(cfg.verb).toLowerCase() !== 'get' && detail.elt !== form &&
        !!detail.target && detail.target === document.querySelector(form.getAttribute('hx-target'));
}

// A notice is a line, not a page: a title can run to 1,500 characters and
// would push the detail (the borrower, the shelf) off the screen. Cap it at
// 80. Array.from counts whole characters, so an emoji is never cut in half.
function capScanTitle(title) {
    var chars = Array.from(title);
    if (chars.length <= 80) return title;
    return chars.slice(0, 79).join('').trimEnd() + '\u2026';
}

// Build the typed-scan toast from a card. Split out of the clear-scan-input
// handler so it is reachable from a test without driving a real scan — the
// same reason scanCardOutcome is a named function rather than inline.
function scanCardToast(root) {
    var outcome = scanCardOutcome(root);
    // The error arm declares its own line; it replaces the assembled string
    // rather than appending to it, because it IS the whole message.
    var errEl = root.querySelector('[data-scan-error]');
    var label = outcome.label || t('Done');
    // The badge reads lower-case ('added', 'lent'); the toast is a sentence,
    // so it opens capitalised the way the server string did.
    label = label.charAt(0).toUpperCase() + label.slice(1);
    var text;
    if (errEl) {
        text = errEl.textContent.trim();
    } else {
        text = label + (outcome.title ? ': ' + capScanTitle(outcome.title) : '');
        // The detail line carries the second party the title cannot: the
        // borrower on a lend, the destination on a move, the shelf on a find.
        if (outcome.detail) text += ' — ' + outcome.detail;
        if (outcome.more) text += '. ' + outcome.more;
    }
    // A card is a failure when its own status says so — not when some element
    // inside it happens to be styled with a warning colour. 'info' is the
    // third answer: the scan worked and reported something, so styling it as
    // a warning would be as wrong as styling it as an error.
    var type = 'warning';
    if (outcome.ok) type = 'success';
    else if (outcome.info) type = 'info';
    // The toast of a red card is a warning too, but it interrupts like an error: the
    // person is about to scan the next one.
    return {text: text, type: type, spoken: spokenCard(outcome, label, text, !!errEl),
        urgent: !outcome.ok && !outcome.warn && !outcome.info};
}

// What a screen reader hears of a card: the same as the toast, and the notice about a
// source that did not answer, which is read on the card. While more scans wait, only
// the status and the title, or the voice falls far behind the scanner.
function spokenCard(outcome, label, text, isError) {
    if (isError) return text;
    if (!document.querySelector('form[data-scan-queue-waiting]')) {
        return text + (outcome.notice ? '. ' + outcome.notice : '');
    }
    return label + (outcome.title ? ': ' + capScanTitle(outcome.title) : '');
}

// The camera overlay raises no toast, so its result is said here. The caller passes
// the object it shows, and nothing when it raised a toast in its place.
function announceOverlay(result) {
    if (!result || !window.shelfAnnounce) return;
    var title = result.title || result.isbn || result.code;
    shelfAnnounce([result.label, title && capScanTitle(title)].filter(Boolean).join(': ') +
        (result.notice ? '. ' + result.notice : ''),
        !result.ok && !result.warn && !result.info);
}

// --- Translation ---
// The UI-language strings for this page, rendered into base.html as the
// #i18n-catalog JSON block (app/i18n.py js_catalog). Keyed by the English
// text, so a string with no entry, or any string in English, comes back as is.
var _i18nCatalog = null;
function t(message) {
    if (_i18nCatalog === null) {
        var el = document.getElementById('i18n-catalog');
        try { _i18nCatalog = el ? JSON.parse(el.textContent) : {}; } catch (e) { _i18nCatalog = {}; }
    }
    return _i18nCatalog[message] || message;
}

// --- Copy buttons ---

// Copy a text; the promise says whether it worked. Over plain HTTP a browser has
// no navigator.clipboard, and elsewhere it can refuse, so the older command is
// the second way. Some browsers allow that one only in the same step as the
// click, so nothing is awaited before it when there is no clipboard.
function copyText(text) {
    if (!navigator.clipboard) return Promise.resolve(copyBySelection(text));
    return navigator.clipboard.writeText(text).then(
        function () { return true; },
        function () { return copyBySelection(text); });
}

function copyBySelection(text) {
    var focused = document.activeElement;
    var box = document.createElement('textarea');
    box.value = text;
    box.readOnly = true;
    box.style.position = 'fixed';
    box.style.top = '0';
    box.style.opacity = '0';
    document.body.appendChild(box);
    try {
        box.focus({preventScroll: true});
        box.setSelectionRange(0, text.length);
        return document.execCommand('copy');
    } catch (e) {
        return false;
    } finally {
        box.remove();
        if (focused && focused.focus) focused.focus({preventScroll: true});
    }
}

// Copy a link, or show it in the browser's own prompt, ready to copy by hand.
function copyLink(link) {
    return copyText(link).then(function (copied) {
        if (!copied) window.prompt(t('Copy this link:'), link);
        return copied;
    });
}

// --- "Tick all" button for a group of checkboxes ---
// <button type="button" data-check-all="NAME"> ticks every enabled checkbox named NAME in its form.
document.addEventListener('click', function(evt) {
    var btn = evt.target && evt.target.closest ? evt.target.closest('[data-check-all]') : null;
    if (!btn || !btn.form) return;
    var name = btn.getAttribute('data-check-all');
    shelfAnnounce(t('All boxes ticked'));
    Array.prototype.forEach.call(btn.form.querySelectorAll('input[type=checkbox]'), function(box) {
        if (box.name === name && !box.disabled && !box.checked) {
            box.checked = true;
            box.dispatchEvent(new Event('change', {bubbles: true}));
        }
    });
});

// --- Number pad on the barcode fields ---
// A typed ISBN or copy barcode is digits (plus an ISBN-10's X, which a number
// pad lacks, and a SHF- copy code), so the fields open the number pad and a
// button beside them switches to the full keyboard. The choice is per device:
// 'text' in localStorage means full keyboard, absent means number pad.
(function() {
    var KEY = 'shelf_keypad';

    function savedFull() {
        try { return localStorage.getItem(KEY) === 'text'; } catch (e) { return false; }
    }

    function save(full) {
        try {
            if (full) localStorage.setItem(KEY, 'text');
            else localStorage.removeItem(KEY);
        } catch (e) { /* storage blocked: the choice lasts for this page only */ }
    }

    function apply(full) {
        var fields = document.querySelectorAll('[data-keypad-field]');
        for (var i = 0; i < fields.length; i++) {
            fields[i].setAttribute('inputmode', full ? 'text' : 'numeric');
        }
        var toggles = document.querySelectorAll('[data-keypad-toggle]');
        for (var j = 0; j < toggles.length; j++) {
            toggles[j].setAttribute('aria-pressed', full ? 'true' : 'false');
            toggles[j].textContent = full ? t('Number pad') : t('Full keyboard');
        }
    }

    function init() { apply(savedFull()); }
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();

    document.addEventListener('click', function(e) {
        var btn = e.target.closest ? e.target.closest('[data-keypad-toggle]') : null;
        if (!btn) return;
        var field = document.getElementById(btn.getAttribute('aria-controls'));
        // Read the mode from the field, not storage, so the button still works
        // when storage is blocked.
        var full = field ? field.getAttribute('inputmode') !== 'text' : !savedFull();
        save(full);
        apply(full);
        // A phone opens the keyboard that matches the new inputmode on refocus.
        if (field) { field.blur(); field.focus(); }
    });
})();

// --- Toast notifications ---
// The top layer is ordered by entry, so hide-then-show lifts the container
// above a dialog opened since the last toast. Every toast does it, with no
// check for an open dialog. A browser without showPopover also throws on the
// :popover-open selector, so that is tested only behind this check.
function liftToasts(container) {
    if (!container.showPopover) return;
    if (container.matches(':popover-open')) container.hidePopover();
    container.showPopover();
}

// Returns a handle, so a caller whose message repeats can renew the toast it
// already has up instead of adding another:
//   isUp()      - the toast is still on the page;
//   close()     - takes it away now;
//   renew(text) - lifts it and starts its time again, with the new text if one
//                 is given. False when the toast has gone.
// Each toast is also spoken (announce.js), an error at once and the rest in turn, and
// `spoken` and `urgent` are for a scan card, which says less or interrupts. A renewed toast is
// spoken again, since somebody pressed again, but at most once a second: a burst of
// refused polls is one sentence. Nothing else may write to #toast-container
// (tests/test_announce.py).
// An error whose sentence is still up is renewed here, for every caller. It goes to
// the end, where a new one would stand, and blinks once, so a press is answered. At 8 s each, nine equal ones cover the Scan button of
// a phone. Other words, and every other type, get a toast of their own.
// `stays` is for a message that lists reasons: it has a Close button and no time of its
// own. Its height is limited, so the bulk bar below it leaves room for all of it.
var errorsUp = [];  // the toasts of the errors that are still up
function showToast(message, type, spoken, urgent, stays) {
    // Structural, not belt-and-braces: makes a pill with nothing in it impossible from any caller.
    message = (message || '').toString().trim() || t('Done');
    if (type === 'error') {
        errorsUp = errorsUp.filter(function(up) { return up.isUp(); });
        for (var i = 0; i < errorsUp.length; i++) {
            if (errorsUp[i].says(message)) {
                errorsUp[i].renew('', spoken, urgent);
                errorsUp[i].toTheEnd();
                return errorsUp[i];
            }
        }
    }
    var container = document.getElementById('toast-container');
    // The page's own ground as the text colour: these fills are light in the dark theme.
    var colors = {success: 'bg-shelf-success', error: 'bg-shelf-error', warning: 'bg-shelf-warning', info: 'bg-shelf-accent2'};
    var el = document.createElement('div');
    el.className = (colors[type] || 'bg-shelf-accent2') + ' text-shelf-bg px-4 py-2 rounded-lg shadow-lg text-sm font-medium transition-opacity duration-300';
    var words = el;
    if (stays) {
        el.className += ' max-w-xl max-h-[40vh] overflow-y-auto pointer-events-auto';
        words = el.appendChild(document.createElement('p'));
        var shut = el.appendChild(document.createElement('button'));
        shut.type = 'button';
        shut.className = 'mt-1 py-1 underline font-bold';
        shut.textContent = t('Close');
        shut.addEventListener('click', takeAway);
    }
    words.textContent = message;
    container.appendChild(el);
    liftToasts(container);
    var saidAt = 0;
    function announce(text) {
        if (!window.shelfAnnounce) return;
        saidAt = Date.now();
        shelfAnnounce(text, urgent || type === 'error');
    }
    announce(spoken || message);
    // An error stays longer: it is often a whole sentence, and says what to do.
    var life = type === 'error' ? 8000 : 3000;
    var fadeTimer, removeTimer;
    function takeAway() {
        el.remove();
        // The last toast takes the empty container out of the top layer.
        if (container.showPopover && !container.children.length && container.matches(':popover-open')) container.hidePopover();
    }
    function startTimers() {
        if (stays) return;
        fadeTimer = setTimeout(function() { el.style.opacity = '0'; }, life - 300);
        removeTimer = setTimeout(takeAway, life);
    }
    startTimers();
    var toast = {
        isUp: function() { return el.isConnected; },
        close: takeAway,
        says: function(text) { return words.textContent === text; },
        toTheEnd: function() {
            container.appendChild(el);
            if (el.animate) el.animate([{opacity: 0.3}, {opacity: 1}], 300);
        },
        renew: function(text, say, now) {
            if (!el.isConnected) return false;
            // Blank text keeps the old sentence, so a pill is never empty here either.
            var next = (text || '').toString().trim();
            if (next && next !== words.textContent) words.textContent = next;
            liftToasts(container);
            if (now) urgent = true;
            if (Date.now() - saidAt >= 1000) announce(say || words.textContent);
            // It may already be fading out.
            el.style.opacity = '1';
            clearTimeout(fadeTimer);
            clearTimeout(removeTimer);
            startTimers();
            return true;
        }
    };
    if (type === 'error') errorsUp.push(toast);
    return toast;
}

// Listen for HX-Trigger showToast events from server
document.body.addEventListener('showToast', function(e) {
    var d = e.detail || {};
    showToast(d.message || t('Done'), d.type || 'success');
});

// A reply that changed more of the page than its own fragment (a copy's
// departure that also changed whether the item is owned) sends this event in
// place of showToast. A toast shown now would die with the reload, so it is
// saved and shown by the next load (G267). Blocked storage costs only the
// toast. Browse keeps its own key, whose value also carries a selection.
// A save that opens another page is said there: the answer brings the message in a
// cookie (app/next_page.py), which is read once, so a reload or Back says nothing.
//
// `focus` may name one element by its id: the reload drops the keyboard focus,
// and the control that had it is often gone. It belongs to the reload alone. If
// that was stopped, the next visit to a page shows the toast and moves nothing.
// A control that has the focus by then keeps it. After a press with the mouse an element
// that only holds the place shows no frame: the browser would draw one, because the new
// page knows of no press.
//
// A reply that swaps in new controls without a reload names the one that takes
// the focus as `shelfFocus` (items_common.with_focus), since the pressed control
// went with the swap. It comes in HX-Trigger-After-Settle: before settle the new
// controls are not bound yet, and a press on one would do nothing (G189). It
// never takes the focus from somebody: a person who moved on while the reply was
// out stays where they went.
//
// After a mouse or a finger the control named there is the wrong place: Space, which
// scrolls the page, would press it, and a field would open the keyboard of a phone. The
// focus then goes to what stands around it and is marked `data-focus-spot`: it does
// nothing, and a screen reader that sends a real click still goes on from there.
(function() {
    var byKey = true; // the last press: a key gives a click without a count
    document.addEventListener('click', function(e) { byKey = e.detail === 0; }, true);
    window.shelfPressedByKey = function() { return byKey; };
    window.shelfGiveFocus = function(el, keyed) {
        var spot = (keyed === undefined ? byKey : keyed) ? null : el.closest('[data-focus-spot]');
        if (spot && !spot.hasAttribute('tabindex')) spot.tabIndex = -1;
        (spot || el).focus({preventScroll: !!spot});
    };
})();
(function() {
    var KEY = 'shelf-page-flash';
    function bringIntoView(el) {
        if (document.activeElement !== el) return;
        var bar = document.querySelector('[data-top-bar]');
        var top = bar ? bar.getBoundingClientRect().bottom : 0;
        var box = el.getBoundingClientRect();
        if (box.top < top || box.bottom > window.innerHeight) el.scrollIntoView({block: 'center'});
    }
    // The element that took the focus, or null when it may not or cannot.
    function takeFocus(id) {
        var active = document.activeElement;
        if (active && active !== document.body) return null;
        var el = document.getElementById(id);
        if (el) shelfGiveFocus(el);
        return el;
    }
    document.body.addEventListener('shelfFocus', function(e) {
        var id = (e.detail || {}).id;
        if (typeof id !== 'string' || !id) return;
        var el = takeFocus(id);
        if (el) bringIntoView(el);
    });
    document.body.addEventListener('shelfReloadWithToast', function(e) {
        var d = e.detail || {};
        try {
            sessionStorage.setItem(KEY, JSON.stringify({message: d.message, type: d.type, focus: d.focus,
                                                         keyed: shelfPressedByKey()}));
        } catch (err) {}
        location.reload();
    });
    function giveFocus(id, keyed) {
        if (typeof id !== 'string' || !id) return;
        var nav = performance.getEntriesByType('navigation')[0];
        if (!nav || nav.type !== 'reload') return;
        function give() {
            var el = takeFocus(id);
            if (!el) return;
            if (keyed === false && el.tabIndex < 0) {
                el.style.outline = 'none';
                el.addEventListener('blur', function() { el.style.outline = ''; }, {once: true});
            }
            // A reload puts the old scroll position back after this, which can
            // leave the element outside the window or under the sticky bar.
            window.addEventListener('pageshow', function() {
                requestAnimationFrame(function() {
                    requestAnimationFrame(function() { bringIntoView(el); });
                });
            }, {once: true});
        }
        if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', give);
        else give();
    }
    try {
        var flash = sessionStorage.getItem(KEY);
        if (flash) {
            sessionStorage.removeItem(KEY);
            flash = JSON.parse(flash);
            showToast(flash.message, flash.type);
            giveFocus(flash.focus, flash.keyed);
        }
    } catch (err) {}
    try {
        var said = takeNextPageMessage();
        if (said) {
            said = said.split('&'); // the text, and `&error` after a refusal
            showToast(decodeURIComponent(said[0]), said[1] || 'success');
        }
    } catch (err) {}
})();

// --- The field that adds a tag ---
// Several tags are typed one after the other, faster than the answers come. So Enter
// empties the field at once, the answer leaves the field alone, and the tags are sent
// one at a time, in order. A tag that was not saved goes back into the field with those
// that had to wait behind it, in front of what is typed there by then. Several are
// parted by `;`, and the next Enter sends each of them.
(function() {
    var queues = new WeakMap(); // form -> {waiting: [tags], busy, saved, several}

    function typed(form, text, caret) {
        var field = form.querySelector('input[name="name"]');
        var from = field.selectionStart, to = field.selectionEnd;
        field.value = text;
        if (caret) field.setSelectionRange(from + caret, to + caret);
    }
    function giveBack(form, queue, tags) {
        var field = form.querySelector('input[name="name"]');
        var front = tags.concat(field.value ? [''] : []).join('; ');
        queue.several = tags.length > 1 || !!field.value;
        // The limit is that of one tag, and it would stop somebody in mid-word.
        if (queue.several) field.removeAttribute('maxlength');
        typed(form, front + field.value, front.length);
    }
    function next(form, queue) {
        if (queue.busy || !queue.waiting.length) return;
        var one = queue.waiting.shift();
        queue.busy = true;
        queue.saved = false;
        function done() {
            queue.busy = false;
            if (queue.saved) next(form, queue);
            else giveBack(form, queue, [one].concat(queue.waiting.splice(0)).map(function(o) { return o.tag; }));
        }
        htmx.ajax('POST', form.getAttribute('hx-post'), {
            source: form, event: one.event, values: {name: one.tag}
        }).then(done, done);
    }
    document.body.addEventListener('htmx:afterRequest', function(evt) {
        var queue = queues.get(evt.target);
        if (queue) queue.saved = evt.detail.successful === true;
    });
    // Before htmx, which would read the field once more for each request.
    document.addEventListener('submit', function(evt) {
        var form = evt.target;
        if (!form.matches || !form.matches('form[data-tag-add]') || !window.htmx) return;
        evt.preventDefault();
        evt.stopPropagation();
        var field = form.querySelector('input[name="name"]');
        var queue = queues.get(form);
        if (!queue) queues.set(form, queue = {waiting: [], limit: field.getAttribute('maxlength')});
        // Enter in an empty field adds nothing and says nothing.
        var tags = (queue.several ? field.value.split(';') : [field.value]).filter(function(s) { return s.trim(); });
        tags.forEach(function(tag) { queue.waiting.push({tag: tag, event: evt}); });
        typed(form, '');
        queue.several = false;
        if (queue.limit) field.setAttribute('maxlength', queue.limit);
        next(form, queue);
    }, true);
})();

// --- `autofocus` in an answer ---
// htmx focuses the first [autofocus] in what it swaps in, whatever the person is
// doing by then. The rule: an answer may take the focus only if the person has not
// moved on since its request was sent. If they have, the attribute comes off what
// was swapped in, and nothing else about the answer changes.
// - "Moved on" is another element with the focus, or other text in the same field.
//   <body> has no focus to lose, and an empty field no text. The busy handler below
//   disables the pressed button before htmx:beforeSend, so what is remembered is
//   often <body>.
// - Remembered by XHR, so that each answer is judged by its own request (G252).
// - A scan is sent by scan-queue.js, which emptied the barcode field when the scan
//   was made. A scan that had to wait goes out later, with the next code perhaps
//   half typed already, so any text in that field counts. The same holds when the
//   answer to a scan card is sent, and for Look up again: both put the focus in
//   that field, and both can bring a card that asks for five digits.
// - Decided at the swap, not when htmx settles 20 ms later. By then htmx may have
//   given the focus back to a new element with the old id, and the two cases look
//   alike. Somebody who types in those 20 ms has moved on too: a barcode scanner
//   can start then, and its code would be cut in two. Somebody who only moves the
//   focus in those 20 ms can still lose it.
(function() {
    var sent = new WeakMap(); // XHR -> the element with the focus, and its text
    var late = new WeakMap(); // XHR -> the [autofocus] elements on the page before its swap

    function xhrOf(evt) { return evt.detail && evt.detail.xhr; }
    function textOf(el) { return el && 'value' in el ? el.value : ''; }

    document.body.addEventListener('htmx:beforeSend', function(evt) {
        var xhr = xhrOf(evt);
        if (!xhr) return;
        var form = evt.detail.elt;
        var barcode = document.querySelector('form[data-scan-queue] input[name="isbn"]');
        if ((form && form.matches && form.matches('form[data-scan-queue]')) ||
                (barcode && document.activeElement === barcode &&
                    (isScanRequest(evt.detail) || isLookUpAgain(evt.detail)))) {
            sent.set(xhr, { el: barcode, text: '' });
        } else {
            sent.set(xhr, { el: document.activeElement, text: textOf(document.activeElement) });
        }
    });
    document.body.addEventListener('htmx:beforeSwap', function(evt) {
        var xhr = xhrOf(evt);
        var before = xhr && sent.get(xhr);
        var now = document.activeElement;
        if (!before || !now || now === document.body) return;
        var text = textOf(now);
        if (now === before.el && (!text || text === before.text)) return;
        late.set(xhr, new Set(document.querySelectorAll('[autofocus]')));
    });
    document.body.addEventListener('htmx:afterSwap', function(evt) {
        var xhr = xhrOf(evt);
        var others = xhr && late.get(xhr);
        if (!others) return;
        late.delete(xhr);
        // What they moved to was in the part just replaced, so nobody has the focus.
        if (document.activeElement === document.body) return;
        // The whole document, because an out-of-band part is not under evt.target.
        // Another answer's part that has not settled yet keeps its own.
        document.querySelectorAll('.htmx-added[autofocus], .htmx-added [autofocus]').forEach(function(el) {
            if (!others.has(el)) el.removeAttribute('autofocus');
        });
    });
    document.addEventListener('input', function() {
        // htmx takes .htmx-added off in the step that gives the focus.
        document.querySelectorAll('.htmx-added[autofocus], .htmx-added [autofocus]').forEach(function(el) {
            el.removeAttribute('autofocus');
        });
    });
})();

// Listen for the shelfRefused event that the rate limiter (429), the body limit
// (413) and the auth stage (403, `access`: the person is in no library any more,
// or the proxy's sign-in is refused) attach to an htmx refusal. They send only
// the facts, and the page words them from its own catalog. htmx reads HX-Trigger before its no-swap rule
// for a 4xx (G145), so this fires although nothing is swapped.
// A burst (several cover polls throttled together) would stack identical
// toasts, so a refusal whose toast is still up renews that toast: it is lifted
// over a dialog opened since, its 8 s start again, and it takes the new text,
// because a toast renewed for a long time would go on naming an old wait. The
// toast is the only clock: once it has gone, a repeat raises a new one.
// "The same refusal" is the same deadline within 2 s for `rate` (two polls of
// one burst can straddle a second, so the text is not compared) and the same
// `limit_bytes` for `body`; every `access` refusal is the same one. Every refusal still up is remembered, so a second
// bucket's wait gets its own toast, and A, B, A shows two. Both values are
// numbers, so a plain .replace is safe (G206).
(function() {
    var shown = [];
    document.body.addEventListener('shelfRefused', function(e) {
        var d = e.detail || {};
        var msg, key;
        if (d.kind === 'rate') {
            var wait = Number(d.retry_after) || 1;
            msg = t('Too many requests — try again in {n} s').replace('{n}', String(wait));
            key = Date.now() + wait * 1000;
        } else if (d.kind === 'body') {
            msg = t('That is larger than the {size} MB limit').replace('{size}', String(Math.round(Number(d.limit_bytes) / 1048576)));
            key = Number(d.limit_bytes);
        } else if (d.kind === 'access') {
            msg = t('You no longer have access here. Shelf refused this request.');
            key = 'access';
        } else {
            return;
        }
        shown = shown.filter(function(s) { return s.toast.isUp(); });
        for (var i = 0; i < shown.length; i++) {
            var s = shown[i];
            if (s.kind !== d.kind) continue;
            if (d.kind === 'rate' ? Math.abs(s.key - key) < 2000 : s.key === key) {
                s.key = key;
                s.toast.renew(msg);
                return;
            }
        }
        shown.push({kind: d.kind, key: key, toast: showToast(msg, 'error')});
    });
})();

// Every `fetch` on the page goes through this, for two things:
// - A write to Shelf itself names the person and the owner the page was drawn for, as
//   the hook in csrf.js does for htmx. So no caller can forget it, and the server
//   refuses a write from a page of another person or library. The caller's own
//   options are not changed. A read, and a request to another origin, goes out as it
//   came.
// - htmx reads HX-Trigger itself; a `fetch` caller does not. So a 403 whose HX-Trigger
//   holds shelfRefused raises that event, and the caller gets the same answer, its
//   body unread. Only a 403 is looked at. The callers word a 429 and the 409 for a
//   page of another owner themselves.
(function() {
    var send = window.fetch;
    // The arguments to send with: `input` is an address or a Request.
    function named(input, init) {
        var request = input instanceof Request ? input : null;
        var method = (init && init.method) || (request && request.method) || 'GET';
        if (['POST', 'PUT', 'PATCH', 'DELETE'].indexOf(String(method).toUpperCase()) === -1) return null;
        try {
            if (new URL(request ? request.url : input, document.baseURI).origin !== location.origin) return null;
        } catch (err) {
            return null;  // fetch itself says what is wrong with the address
        }
        // As in fetch: headers in the options take the place of the Request's own.
        var given = (init && init.headers) || (request && request.headers);
        var headers;
        if (given && given[Symbol.iterator]) {  // a Headers object, or a list of pairs
            headers = new Headers(given);
            var ours = window.withReadingAs();
            Object.keys(ours).forEach(function(name) { headers.set(name, ours[name]); });
        } else {
            headers = window.withReadingAs(given);
        }
        return [input, Object.assign({}, init, {headers: headers})];
    }
    function refusal(response) {
        if (response.status !== 403) return null;
        try {
            return JSON.parse(response.headers.get('HX-Trigger')).shelfRefused || null;
        } catch (err) {
            return null;
        }
    }
    window.fetch = function() {
        return send.apply(this, named(arguments[0], arguments[1]) || arguments).then(function(response) {
            var detail = refusal(response);
            if (detail) document.body.dispatchEvent(new CustomEvent('shelfRefused', {detail: detail}));
            return response;
        });
    };
})();

// Why Shelf refused a request of a script, as a sentence, or '' when the answer has its own
// words or none. Asked before the body is read: a refusal is a page or plain text, no JSON.
// `forbidden` is the sentence for a role or an account that no longer allows it. The gate
// (auth.py) answers the bare word; every other 403 words itself.
async function refusalSentence(response, forbidden) {
    // fetch follows an expired session's redirect to the sign-in page, which is a 200.
    if (response.redirected || response.status === 401) return t('You are signed out. Sign in and try again.');
    var wait = response.status === 429 && parseInt(response.headers.get('Retry-After'), 10);
    if (wait) return t('Too many requests — try again in {n} s').replace('{n}', wait);
    if (response.status !== 403 || await response.clone().text() !== 'Forbidden') return '';
    return forbidden || t('Your role in this library no longer allows this. Nothing was changed.');
}

// Whether a person's own act sent this htmx request, judged by the event that
// started it: a click, a submit, or a changed control. On a GET a change counts only
// when the changed control sent the request itself, as every Browse filter does. The
// label count listens to its whole form, so it stays quiet, and so do a poll, a part
// that loads with the page, a search while typing and the bell. The two blocks below
// share it, so that a refused answer and a lost one speak for the same presses.
function sentByAPress(cfg) {
    var by = cfg && cfg.triggeringEvent;
    if (!by) return false;
    return by.type === 'click' || by.type === 'submit' || (by.type === 'change' &&
        (String(cfg.verb).toLowerCase() !== 'get' || by.target === cfg.elt));
}

// A press that Shelf refused or could not finish changes nothing on the page: htmx
// swaps no 4xx or 5xx (G145). So the press gets one toast here, unless somebody has
// answered already:
// - An answer with HX-Trigger or HX-Redirect words itself or leads away. A route
//   whose sentence matters still sends its own header. The 409 with HX-Refresh, for a
//   page of another owner, is worded by refuse() below.
// - The barcode forms (clear-scan-input, below) say "Scan failed" themselves.
// Only what a person pressed counts (sentByAPress). While the same words are still up,
// a repeat renews that toast and adds none, also when other words came in between
// (A, B, A shows two); other words get a toast of their own.
// The words are the server's own if it sent a short sentence with a 4xx. The rest is
// for programs (every 403, a list, a page, the framework's bare "Not Found") and
// gets the general sentence. showToast sets it as text, never as HTML.
// It listens on the request's XHR, for the reason given at lostReply below.
(function() {
    var LONGEST = 200;
    var shown = [];  // {text, toast}: the messages that are still up
    function say(text) {
        shown = shown.filter(function(s) { return s.toast.isUp(); });
        for (var i = 0; i < shown.length; i++) {
            if (shown[i].text === text && shown[i].toast.renew()) return;
        }
        shown.push({text: text, toast: showToast(text, 'error')});
    }
    function sentence(xhr) {
        if (xhr.status >= 500 || xhr.status === 403) return '';
        var text = xhr.responseText;
        if ((xhr.getResponseHeader('Content-Type') || '').indexOf('json') !== -1) {
            // JSON.parse may give null, a list or a number (G296).
            try { text = JSON.parse(text); } catch (err) { return ''; }
            text = (text && (text.message || text.detail)) || '';
        }
        if (typeof text !== 'string') return '';
        text = text.trim();
        return text.length > LONGEST || text.indexOf('<') !== -1 || text === 'Not Found' ? '' : text;
    }
    document.body.addEventListener('htmx:beforeSend', function(evt) {
        var d = evt.detail;
        if (!d || !d.xhr || !sentByAPress(d.requestConfig)) return;
        var elt = d.elt, xhr = d.xhr;
        if (elt && elt.getAttribute && elt.getAttribute('data-after-request') === 'clear-scan-input') return;
        xhr.addEventListener('load', function() {
            if (xhr.status < 400) return;
            if (['HX-Trigger', 'HX-Redirect', 'HX-Refresh'].some(function(h) { return xhr.getResponseHeader(h); })) return;
            say(sentence(xhr) || t('That did not work. Reload the page to see what is saved, then try again.'));
        }, {once: true});
    });
})();

// The answer to a scan card (a pick, the five digits, Restore), and to an item added
// from elsewhere on Scan or Shelf Fill, is a new card and no toast, so it is said here.
// Not for the barcode form, whose card is toasted by clear-scan-input below, and not
// where the server sent a toast with the card.
document.body.addEventListener('htmx:beforeSend', function(evt) {
    var d = evt.detail;
    if (!d || !d.xhr || !(isScanRequest(d) || isAddToResults(d))) return;
    if (d.elt.getAttribute('data-after-request') === 'clear-scan-input') return;
    var xhr = d.xhr;
    xhr.addEventListener('load', function() {
        if (xhr.status < 200 || xhr.status >= 300) return;
        if ((xhr.getResponseHeader('HX-Trigger') || '').indexOf('showToast') !== -1) return;
        var card = scanReplyCard(xhr.responseText);
        if (!card || !window.shelfAnnounce) return;
        var toast = scanCardToast(card);
        shelfAnnounce(toast.spoken, toast.urgent);
    }, {once: true});
});

// A request that got no reply at all (the XHR's `error`: the network dropped
// it; `timeout`: htmx.config.timeout ran out) leaves the page as it was, so the
// user cannot tell whether the server acted. Every background request in Shelf
// is a GET, and a GET changes nothing, so a lost GET speaks only when a person
// pressed for it (sentByAPress): the cover picker or a filter would look dead
// otherwise, while a search and a poll stay quiet. Not every request is a
// change, which is why the sentence says "if you made a change". One message, so
// one toast: while it is up, another lost reply renews it (lifts it over a dialog
// opened since, and starts its time again) and adds none. Once it has gone, the
// next one raises a new toast. The window is the toast's own life, so the two
// cannot drift apart.
// htmx dispatches htmx:sendError and htmx:timeout
// only on the element that sent the request, so a sender another swap has
// removed (Add copy, replaced by Edit) would swallow them. The listeners go on
// the request's own XHR at htmx:beforeSend instead, which no swap can detach.
// A deliberate abort fires neither event, so a filter replaced by the next one
// says nothing.
(function() {
    var toast = null;
    function lostReply() {
        if (toast && toast.renew()) return;
        toast = showToast(t('No reply from Shelf. If you made a change, reload to check whether it was saved.'), 'error');
    }
    document.body.addEventListener('htmx:beforeSend', function(evt) {
        var d = evt.detail;
        var cfg = d && d.requestConfig;
        var xhr = d && d.xhr;
        if (!cfg || !xhr || (String(cfg.verb).toLowerCase() === 'get' && !sentByAPress(cfg))) return;
        xhr.addEventListener('error', lostReply, {once: true});
        xhr.addEventListener('timeout', lostReply, {once: true});
    });
})();

// Refusals that would take the page away, and scans without an answer.
// - A page drawn for another person or library gets a 409 with HX-Refresh. No page
//   follows it, whatever sent the request: after a reload the page belongs to somebody
//   else, and what was typed or scanned is gone with nothing to explain it. The page
//   stays and says why. The header is only the mark that tells this 409 from others.
// - A sender marked data-keep-signed-out (the edit form, the tags of an item or a series, Trash) keeps the page when its session
//   has expired, on any page: the 401 with HX-Redirect would lead to the sign-in page,
//   and what was typed would be lost. The same for the 403 with HX-Redirect of a role
//   that was taken away. "nothing-typed" as the value leaves out the words about what was
//   typed. While the message is up, a repeat renews it.
// The rest is for Scan and Shelf Fill. A scan answered without a scan card is a
// failure, and the page stays: its results and an open choice card would be lost with
// it. The sender is known only at beforeSend (isScanRequest), so the request's XHR is
// remembered from there.
// - An expired session answers 401 with HX-Redirect. htmx follows that header
//   before htmx:beforeSwap, so it is refused at htmx:beforeOnLoad. A 401 without
//   the header is left to clear-scan-input, which words it: one toast, not two.
//   While unsent scans exist only in memory, it is refused for every request on
//   the page, not only for a scan.
// - It is refused for an Add too (isAddToResults), or the text typed in Add by hand
//   would be lost, and the next code would land on the sign-in page. Adds have a set of
//   their own, because a reply to one without a card is no failed scan.
// - A new card's cover check never follows that header either. It is the only
//   request on these pages that a timer sends, so the page would leave in the middle
//   of the next code. It is stopped without a message: ten new cards would raise
//   ten, and the next scan gets a 401 of its own.
// - The 409 and every 401 are refused by a listener on the sender itself, added at
//   beforeSend. A swap can remove the sender while its request is out (a title search
//   takes the place of a result whose Add is out), and then its events do not reach
//   <body>.
// - Any other reply without a card is refused at htmx:beforeSwap.
//   preventDefault() as well as shouldSwap: with shouldSwap alone htmx still
//   marks the request successful (G237).
(function() {
    var scans = new WeakSet(), adds = new WeakSet();
    var kept = {reason: '', toast: null};  // the message of a form that keeps the page
    document.body.addEventListener('htmx:beforeSend', function(evt) {
        var d = evt.detail;
        if (!d || !d.xhr) return;
        var xhr = d.xhr, sender = d.elt;
        if (isScanRequest(d) || isLookUpAgain(d)) scans.add(xhr);
        if (isAddToResults(d)) adds.add(xhr);
        if (!sender) return;
        var scanPage = !!document.querySelector('form[data-scan-queue]');
        function onAnswer(answer) {
            if (answer.detail.xhr === xhr) refuse(answer, xhr, sender, scanPage);
        }
        sender.addEventListener('htmx:beforeOnLoad', onAnswer);
        xhr.addEventListener('loadend', function() {
            sender.removeEventListener('htmx:beforeOnLoad', onAnswer);
        }, {once: true});
    });
    function refuse(evt, xhr, sender, scanPage) {
        if (xhr.status === 409 && xhr.getResponseHeader('HX-Refresh')) {
            evt.preventDefault();
            showToast(announceDrawnForAnother(xhr), 'error');
            return;
        }
        if ((xhr.status !== 401 && xhr.status !== 403) || !xhr.getResponseHeader('HX-Redirect')) return;
        if (sender.hasAttribute('data-keep-signed-out')) {
            evt.preventDefault();
            takeNextPageMessage();  // no page follows, and this one says it below
            var reason = xhr.status === 401 ? t('You are signed out. Sign in and try again.')
                : sender.getAttribute('data-keep-signed-out') === 'nothing-typed'
                ? t('Your role in this library no longer allows this. Nothing was changed.')
                : t('Your role in this library no longer allows this. Nothing was saved, but what you typed is still on this page.');
            if (reason !== kept.reason || !kept.toast.renew()) kept = {reason: reason, toast: showToast(reason, 'error')};
            return;
        }
        if (!scanPage || xhr.status !== 401) return;
        if (!(scans.has(xhr) || adds.has(xhr) || scansOnlyInMemory())) {
            if (sender.hasAttribute('data-cover-pending')) evt.preventDefault();
            return;
        }
        evt.preventDefault();
        announceSignedOut(xhr);
        showToast(t('You are signed out. Sign in and try again.'), 'error');
    }
    document.body.addEventListener('htmx:beforeSwap', function(evt) {
        var d = evt.detail;
        if (!d || !d.xhr || !scans.has(d.xhr) || !d.shouldSwap) return;
        if (scanReplyCard(d.serverResponse)) return;
        d.shouldSwap = false;
        evt.preventDefault();
        showToast(t('Scan failed'), 'error');
    });
})();

// --- Loading bar ---
(function() {
    var bar = document.getElementById('htmx-indicator');
    document.body.addEventListener('htmx:beforeRequest', function(evt) {
        // A request a form listener cancelled gets no afterRequest to hide the bar.
        if (evt.defaultPrevented) return;
        bar.style.opacity = '1';
        bar.style.width = (30 + Math.random() * 30) + '%';
    });
    document.body.addEventListener('htmx:afterRequest', function() {
        bar.style.width = '100%';
        setTimeout(function() { bar.style.opacity = '0'; bar.style.width = '0'; }, 300);
    });
})();

// --- Per-control busy state ---
// The control that issued an htmx request is marked aria-busy (and disabled,
// if it is a button) until htmx:afterRequest, which fires on 2xx, error,
// abort and timeout alike — never release on afterSwap/afterSettle (G6).
// - A cancelled beforeRequest gets no afterRequest, so a defaultPrevented
//   request is never marked.
// - Ownership is keyed on detail.xhr: htmx rewrites detail.elt per dispatch
//   and re-fires afterRequest elsewhere when the issuer was swapped out.
// - Text inputs are marked, never disabled; a control already disabled is
//   never re-enabled. hx-disabled-elt elements are not skipped: htmx restores
//   its own disabled state before afterRequest, and its `this, #x` list form
//   never disables `this` in 2.0.4, so skipping left buttons unguarded.
// - Disabling a button drops its keyboard focus to <body>. After a failed
//   request the page is as it was, so the button gets its focus back, unless
//   the user has moved focus since. After a success the swap or the handler
//   decides where focus goes, so this leaves it alone, with one exception: a
//   204 without HX-Redirect swaps nothing and navigates nowhere (Surprise me
//   with no match), so the button gets its focus back as after a failure.
// - Scan and Shelf Fill are the exception: their submit buttons carry
//   data-busy-keep-enabled, so the next scan can be made while one is out.
//   scan-queue.js puts focus in the barcode field at each submit, and when the
//   answer to a scan card is sent, because a barcode scanner types into whatever
//   has focus. A reply moves it only if no card came back for the five digits of
//   an older book: they have it again, from there and not from here.
(function() {
    var owned = new WeakMap();

    function controlsFor(elt, evt) {
        var tag = elt.tagName;
        var trig = evt.detail.requestConfig && evt.detail.requestConfig.triggeringEvent;
        if (tag === 'FORM') {
            if (trig && trig.submitter) return [trig.submitter];
            return Array.prototype.filter.call(elt.elements, function(c) { return c.type === 'submit'; });
        }
        if (tag === 'BUTTON') return [elt];
        if (tag === 'INPUT' && trig && (trig.type === 'keyup' || trig.type === 'input')) return [elt];
        return [];
    }

    // Status is 0 after a lost reply, a timeout or an abort. detail.successful
    // is not used: htmx leaves it unset when a listener cancels the swap.
    function failed(xhr) {
        return xhr.status < 200 || xhr.status >= 400;
    }

    document.body.addEventListener('htmx:beforeRequest', function(evt) {
        if (evt.defaultPrevented || !evt.detail.xhr) return;
        var elt = evt.detail.elt;
        if (!elt || !elt.tagName) return;
        var recs = [];
        controlsFor(elt, evt).forEach(function(c) {
            var rec = { el: c, busy: false, disabled: false, hadFocus: false };
            if (c.getAttribute('aria-busy') !== 'true') {
                c.setAttribute('aria-busy', 'true');
                rec.busy = true;
            }
            var disableable = c.tagName === 'BUTTON' || (c.tagName === 'INPUT' && c.type === 'submit');
            if (disableable && !c.disabled && !c.hasAttribute('data-busy-keep-enabled')) {
                rec.hadFocus = document.activeElement === c;  // read before disabling drops it
                c.disabled = true;
                c.setAttribute('data-busy-owned', '');
                rec.disabled = true;
            }
            if (rec.busy || rec.disabled) recs.push(rec);
        });
        if (recs.length) owned.set(evt.detail.xhr, recs);
    });

    document.body.addEventListener('htmx:afterRequest', function(evt) {
        var recs = evt.detail.xhr && owned.get(evt.detail.xhr);
        if (!recs) return;
        owned.delete(evt.detail.xhr);
        recs.forEach(function(rec) {
            if (rec.busy) rec.el.removeAttribute('aria-busy');
            if (rec.disabled) {
                rec.el.disabled = false;
                rec.el.removeAttribute('data-busy-owned');
            }
            var xhr = evt.detail.xhr;
            var stays = failed(xhr) || (xhr.status === 204 && !xhr.getResponseHeader('HX-Redirect'));
            if (rec.hadFocus && stays && document.activeElement === document.body &&
                rec.el.isConnected && !rec.el.disabled) {
                rec.el.focus({preventScroll: true});
            }
        });
    });
})();

// --- Busy state for a form that loads a new page ---
// A plain form (no htmx) navigates, and until the next page arrives nothing on
// this one changes: a MusicBrainz search or add can take several seconds, and
// the button looks as if the tap was lost. A form marked `data-busy-submit`
// shows what an htmx request shows: its submit button aria-busy and disabled,
// and the loading bar. The next page replaces both. A page the browser restores
// from its back-forward cache is reset, so the button works again after Back.
// - Marked after the submit event's task: a listener after this one may still
//   cancel the submit (checked then), and a submitter disabled during the event
//   would drop its name and value from the form data.
// - A disabled default button also stops Enter in a field from submitting the
//   form a second time (implicit submission skips a disabled default button).
// - A load the reader stops brings no new page and fires no event here. Escape
//   resets the page at once; the browser's Stop button only after a minute.
(function() {
    var bar = document.getElementById('htmx-indicator');
    var marked = [];
    var timer = null;

    function reset() {
        clearTimeout(timer);
        timer = null;
        marked.forEach(function(btn) {
            btn.removeAttribute('aria-busy');
            btn.disabled = false;
        });
        marked = [];
        if (bar) { bar.style.opacity = '0'; bar.style.width = '0'; }
    }

    function mark(form, submitter) {
        var btn = submitter || form.querySelector('button[type=submit], input[type=submit]');
        if (btn && !btn.disabled) {
            btn.setAttribute('aria-busy', 'true');
            btn.disabled = true;
            marked.push(btn);
        }
        if (bar) {
            bar.style.opacity = '1';
            bar.style.width = (30 + Math.random() * 30) + '%';
        }
        clearTimeout(timer);
        timer = setTimeout(reset, 60000);
    }
    function isOurs(form) {
        return !!(form && form.hasAttribute && form.hasAttribute('data-busy-submit'));
    }

    document.addEventListener('submit', function(evt) {
        if (!isOurs(evt.target)) return;
        setTimeout(function() {
            if (!evt.defaultPrevented) mark(evt.target, evt.submitter);
        }, 0);
    });
    // A POST form is cancelled by csrf.js, which asks a question and then sends the
    // form itself. It says so here, and says when the form stays after all.
    document.addEventListener('shelf:form-held', function(evt) {
        if (isOurs(evt.target)) mark(evt.target, evt.detail.submitter);
    });
    document.addEventListener('shelf:form-kept', function(evt) {
        if (isOurs(evt.target)) reset();
    });
    window.addEventListener('pageshow', function(evt) {
        if (evt.persisted) reset();
    });
    document.addEventListener('keydown', function(evt) {
        if (evt.key === 'Escape' && timer) reset();
    });
})();

// --- Focus trap ---
// Wraps Tab / Shift-Tab inside `container`. Returns true when it handled the
// event (the key was Tab, unmodified, and focus was on the edge control).
window.shelfTrapTab = function(container, event) {
    if (event.key !== 'Tab' || event.ctrlKey || event.metaKey || event.altKey) return false;
    var focusable = Array.from(container.querySelectorAll(
        'button, input, a[href], [tabindex]:not([tabindex="-1"])'
    )).filter(function(el) {
        return !el.disabled && el.getClientRects().length > 0;
    });
    if (!focusable.length) {
        event.preventDefault();
        return true;
    }
    var first = focusable[0];
    var last = focusable[focusable.length - 1];
    var active = document.activeElement;
    if (event.shiftKey && (active === first || !container.contains(active))) {
        event.preventDefault();
        last.focus();
        return true;
    }
    if (!event.shiftKey && (active === last || !container.contains(active))) {
        event.preventDefault();
        first.focus();
        return true;
    }
    return false;
};

// --- Keyboard shortcuts ---
// The shortcut-help controls are bound here by id. Shelf's script-src 'self'
// CSP refuses inline onclick handlers, so they cannot live in the template. The
// trigger's title is translated, so it is not a stable selector. Each surface
// binds independently: a missing element must not skip the other bindings.
(function() {
    var modal = document.getElementById('shortcut-modal');
    var trigger = document.getElementById('shortcut-help-trigger');
    var close = document.getElementById('shortcut-modal-close');
    var menuTrigger = document.getElementById('account-menu-shortcuts');
    var returnFocus = null;

    function closeHelp() {
        modal.classList.add('hidden');
        if (returnFocus && returnFocus.isConnected) returnFocus.focus();
        returnFocus = null;
    }

    function openHelp() {
        if (!returnFocus) returnFocus = document.activeElement;
        modal.classList.remove('hidden');
        if (close) close.focus();
    }

    function toggleHelp() {
        if (!modal) return;
        if (modal.classList.contains('hidden')) openHelp();
        else closeHelp();
    }

    document.addEventListener('keydown', function(e) {
        if (e.key === 'Escape' && modal && !modal.classList.contains('hidden')) {
            closeHelp();
            // Handled: a page's own Escape (browse.js) must not act on this press too.
            e.preventDefault();
            return;
        }

        var tag = document.activeElement.tagName;
        if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return;
        // Leave Ctrl/Cmd/Alt combos to the browser (Ctrl+S, Ctrl+B, Ctrl+/ ...).
        // One deliberate exception lives in page-launcher.js: Ctrl/Cmd+K opens
        // Go to page, the launcher convention, and only outside edit fields.
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        // Behind an open <dialog> the page is inert, and the help would open unseen.
        if (document.querySelector('dialog[open]')) return;
        if (e.key === '/' ) {
            e.preventDefault();
            // Shortcut help is a fixed overlay: keep focus out from under it.
            if (modal && !modal.classList.contains('hidden')) return;
            // Browse renders two [name="q"] inputs and hides one per breakpoint;
            // a closed <details> keeps a rect but refuses focus. Take the first
            // candidate that is rendered and actually takes focus.
            var qs = document.querySelectorAll('[name="q"]');
            for (var i = 0; i < qs.length; i++) {
                if (!qs[i].getClientRects().length) continue;
                qs[i].focus();
                if (document.activeElement === qs[i]) break;
            }
        }
        else if (e.key === 's') { window.location.href = shelfUrl('/scan'); }
        else if (e.key === 'b') { window.location.href = shelfUrl('/browse'); }
        else if (e.key === '?') { toggleHelp(); }
    });

    if (modal && trigger) {
        trigger.addEventListener('click', toggleHelp);
    }

    if (modal && menuTrigger) {
        menuTrigger.addEventListener('click', function() {
            // The menu action closes its dropdown. Return to its visible opener,
            // not to the now-hidden menu item, whichever dismissal is used.
            returnFocus = document.querySelector('[data-testid="account-menu-button"]');
            openHelp();
        });
    }

    if (modal) {
        modal.addEventListener('keydown', function(e) {
            if (!modal.classList.contains('hidden')) window.shelfTrapTab(modal, e);
        });
        modal.addEventListener('click', function(e) {
            if (e.target === modal) closeHelp();
        });
    }

    if (modal && close) {
        close.addEventListener('click', closeHelp);
    }
})();

// --- Search-result form sync ---
// Replaces the inline scripts formerly embedded in the book/dvd/game
// search-result fragments (inline scripts cannot execute under the CSP).
document.body.addEventListener('htmx:afterSwap', function() {
    syncResultPickers();
    syncDefaultTags();
    syncDefaultReadingStatus();
});

// Each title-search result carries its own copy of the shelf and platform
// pickers. They can change after the results are on screen, so they are
// mirrored on change too, None included. A scan card's choice has none of
// these classes: it keeps the shelf it was scanned with.
function syncResultPickers() {
    var loc = document.getElementById('location');
    var plat = document.getElementById('platform');
    if (loc) {
        document.querySelectorAll('.book-loc-sync, .dvd-loc-sync, .game-loc-sync').forEach(function(el) {
            el.value = loc.value;
        });
    }
    if (plat) {
        document.querySelectorAll('.game-platform-sync').forEach(function(el) {
            el.value = plat.value;
        });
    }
}
// The default-tags field can change after the results are on screen, so it is
// mirrored on its own input/change too, not only on swap. A disabled field
// (a mode that takes no tags) mirrors as empty.
function syncDefaultTags() {
    var tags = document.getElementById('default-tags');
    var value = tags && !tags.disabled ? tags.value : '';
    document.querySelectorAll('.tags-sync').forEach(function(el) {
        el.value = value;
    });
}
// The default reading status, mirrored the same way into each result's
// .reading-status-sync. Disabled (another mode, or a type with no status)
// mirrors as empty; the server checks the type again.
function syncDefaultReadingStatus() {
    var sel = document.getElementById('default-reading-status');
    var value = sel && !sel.disabled ? sel.value : '';
    document.querySelectorAll('.reading-status-sync').forEach(function(el) {
        el.value = value;
    });
}
['input', 'change'].forEach(function(type) {
    document.body.addEventListener(type, function(e) {
        if (e.target && e.target.id === 'default-tags') syncDefaultTags();
        if (e.target && e.target.id === 'default-reading-status') syncDefaultReadingStatus();
        if (e.target && (e.target.id === 'location' || e.target.id === 'platform')) syncResultPickers();
    });
});

// CSP: hx-on:: attributes and hx-vals='js:...' need unsafe-eval, which the CSP
// forbids — equivalent behavior via delegated listeners keyed by data attributes.
htmx.config.allowEval = false;

// A newer Browse search cancels the one in flight on purpose (hx-sync), but htmx
// writes a console error for any event whose detail carries `error`. It calls
// this hook first, with that same detail. Nothing is hidden: a lost reply and a
// timeout still log their own event (htmx:sendError, htmx:timeout).
htmx.logger = function(elt, name, detail) {
    if (name === 'htmx:sendAbort' || name === 'htmx:afterRequest') delete detail.error;
};

// Empty the title search on the Scan page and cancel the search in flight, so
// that its answer never lands. The box comes first: htmx sends a search it holds
// in its queue from inside the abort, and reads the box at that moment.
function clearTitleSearch() {
    var box = document.getElementById('title-search-input');
    if (!box) return;
    box.value = '';
    htmx.trigger(box, 'htmx:abort');
    document.getElementById('title-search-results').innerHTML = '';
}

// Add on a title result clears the search. A newer search can replace that
// result while its Add is out, and the events of a form that has left the page
// reach nobody, so this waits on the request itself. htmx sets `successful` on
// this same detail object while it handles the answer.
document.body.addEventListener('htmx:beforeSend', function (evt) {
    var detail = evt.detail;
    var el = detail && detail.elt;
    if (!el || !el.getAttribute || el.getAttribute('data-after-request') !== 'clear-title-search') return;
    detail.xhr.addEventListener('loadend', function () {
        if (detail.successful) clearTitleSearch();
    }, {once: true});
});

document.body.addEventListener('htmx:afterRequest', function (evt) {
    var el = evt.detail.elt;
    if (!el || !el.getAttribute) return;
    var action = el.getAttribute('data-after-request');
    if (!action) return;
    var ok = evt.detail.successful;
    if (action === 'clear-scan-input') {
        // Despite the name, the field is not touched here. scan-queue.js owns it:
        // it empties and focuses the field at submit, and by now the next code
        // may be half typed. The name stays because isScanRequest selects by it.
        //
        // This handler is the SOLE owner of the typed-scan toast: /api/scan
        // sets no HX-Trigger on any branch, so nothing else toasts here.
        // Typed/Enter entry has no camera overlay and the result card lands in
        // #scan-results below the fold, so without this the submit looks like
        // a silent no-op. The card is the only input — see GOTCHAS "When
        // adding a response branch to /api/scan".
        // On Shelf Fill the card appears right under the field, so it is only spoken,
        // and not when the server sent a toast in its place.
        var fill = el.id === 'shelf-fill-form';
        var toasted = fill && (evt.detail.xhr.getResponseHeader('HX-Trigger') || '').indexOf('showToast') !== -1;
        var card = ok && !toasted &&
            document.querySelector((fill ? '#shelf-fill-results' : '#scan-results') + ' > :first-child');
        if (card) {
            var toast = scanCardToast(card);
            if (!fill) showToast(toast.text, toast.type, toast.spoken, toast.urgent);
            else if (window.shelfAnnounce) shelfAnnounce(toast.spoken, toast.urgent);
        }
        // An HTTP error swaps nothing, so say so. Not for a refusal that words
        // its own toast (429, 413 and the auth stage's 403, shelfRefused above), a redirect or a reload. No
        // reply is lostReply's, and a 200 without a card was toasted at
        // htmx:beforeSwap.
        var xhr = evt.detail.xhr;
        if (!ok && xhr && xhr.status >= 400 &&
                !xhr.getResponseHeader('HX-Trigger') && !xhr.getResponseHeader('HX-Redirect') &&
                !xhr.getResponseHeader('HX-Refresh')) {
            showToast(t('Scan failed'), 'error');
        }
    } else if (action === 'reload' && ok) {
        location.reload();
    } else if (action === 'goto-browse' && ok) {
        window.location = shelfUrl('/browse');
    }
});

// --- Stale tab while reading as (managed readers, impl plan finding 4) ---
//
// One shelf_reading_as cookie serves every tab. A tab drawn for yourself and
// left open while another tab switched to a reader (or back) would otherwise
// show, and write for, the wrong person. base.html stamps the person the page
// was drawn for into <meta name="shelf-reading-as"> (the reader's id, or empty
// for yourself); when the tab is shown again and the cookie says otherwise,
// reload it so the server redraws it for whoever the cookie now names.
//
// Once per (tag, cookie) pair (triage R5): the pair is kept in this tab's
// sessionStorage, so a mismatch the reload cannot cure (a cookie the server
// could not clear, say) never loops; it is forgotten once tag and cookie
// agree again. The cookie is read as csrf.js reads csrf_token: the first
// match, which under SHELF_BASE_PATH is the sub-path's own (G163). A page
// with no tag (signed out) is left alone, and so is a page with typed
// text that a reload would lose: the item edit form once something was changed in it,
// and a tag in the field of an item or a series. The page says so, and the text can be
// saved after a switch back.
(function () {
    var KEY = 'shelf-reading-as-reloaded';
    var editing = false;  // the item edit form holds changes that a reload would lose
    var told = '';        // the pair the page has named instead of reloading
    ['input', 'change'].forEach(function (type) {
        document.addEventListener(type, function (evt) {
            if (evt.target.form && evt.target.form.id === 'item-edit-form') editing = true;
        });
    });
    function tagTyped() {
        return Array.from(document.querySelectorAll('form[data-tag-add] input[name=name]'))
            .some(function (field) { return field.value.trim(); });
    }
    function cookieReadingAs() {
        var match = document.cookie.split('; ').find(function (r) { return r.startsWith('shelf_reading_as='); });
        return match ? decodeURIComponent(match.split('=')[1]) : '';
    }
    function checkReadingAs() {
        var meta = document.querySelector('meta[name="shelf-reading-as"]');
        if (!meta) return;
        var tag = meta.getAttribute('content') || '';
        var cookie = cookieReadingAs();
        try {
            if (tag === cookie) {
                told = '';
                sessionStorage.removeItem(KEY);
                return;
            }
            // The server still refuses a wrong write.
            if (scansOnlyInMemory()) return;
            var pair = tag + '|' + cookie;
            if (editing || tagTyped()) {
                if (told !== pair) showToast(t('“Reading as” was changed in another tab. What you typed is still here. Switch back there to save it, or reload this page to go on without it.'), 'info');
                told = pair;
                return;
            }
            if (sessionStorage.getItem(KEY) === pair) return;
            sessionStorage.setItem(KEY, pair);
            // The page that comes back says why it changed (`shelf-page-flash`, above).
            var unsent = document.querySelector('form[data-scan-queue-unanswered]');
            sessionStorage.setItem('shelf-page-flash', JSON.stringify({type: 'info', message: unsent
                ? t('“Reading as” was changed in another tab, so this page was loaded again. The scans that were not sent are kept in this tab. You see them again after you switch back.')
                : t('“Reading as” was changed in another tab, so this page was loaded again.')}));
        } catch (e) {
            // No storage, no once-only guard: leave the tab; the server's
            // reading-as check still refuses a write drawn for the other person.
            return;
        }
        location.reload();
    }
    window.addEventListener('pageshow', checkReadingAs);
    document.addEventListener('visibilitychange', function () {
        if (document.visibilityState === 'visible') checkReadingAs();
    });
})();

// A page that answers a refused form stands at the form's address, and a reload
// would send the form again. Such a page names its own address, always from the
// template and never from the query.
(function () {
    const box = document.querySelector('[data-page-address]');
    if (box) history.replaceState(history.state, '', box.dataset.pageAddress);
})();

// Enter on a tick box submits its form, as in any form. Where that opens another page
// before the choice is made, the form says so. Space ticks, as everywhere.
document.addEventListener('keydown', function(e) {
    if (e.key === 'Enter' && e.target.matches && e.target.matches('[data-enter-not-on-boxes] input[type="checkbox"]')) e.preventDefault();
});
