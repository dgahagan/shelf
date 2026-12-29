// A review belongs to one scan card, whether inserted by htmx or the camera.
// Only Confirm targets the card. The manual form (including its file) stays put.
(function () {
    'use strict';
    var pending = new WeakMap(); // dialog -> the one request allowed to answer

    function discardCopy(dialog) {
        var request = pending.get(dialog);
        if (request) request.edit = request.copy = null;
        var copy = dialog.querySelector('[data-retail-copy]');
        if (!copy) return;
        viewers.delete(dialog.querySelector('[data-retail-panel]'));
        var focused = copy.contains(document.activeElement);
        copy.remove();
        if (focused && dialog.open) dialog.querySelector('[data-retail-cancel]').focus();
    }
    // A card may be detached when a refusal arrives. Track open reviews only
    // until close or removal, including native removals outside htmx.
    var openReviews = new Set();
    var removals = new MutationObserver(function (records) {
        openReviews.forEach(function (dialog) {
            if (dialog.isConnected && !records.some(function (record) {
                return Array.from(record.removedNodes).some(function (node) { return node.contains(dialog); });
            })) return;
            forget(dialog);
            discardCopy(dialog);
            abortPreview(dialog);
            var panel = dialog.querySelector('[data-retail-panel]');
            if (panel) panel.replaceChildren();
            if (dialog.open) dialog.close();
        });
    });
    function track(dialog) {
        if (!openReviews.size) removals.observe(document.body, {subtree: true, childList: true});
        openReviews.add(dialog);
    }
    function forget(dialog) {
        openReviews.delete(dialog);
        if (!openReviews.size) removals.disconnect();
        viewers.delete(dialog.querySelector('[data-retail-panel]'));
    }
    function retire(dialog, panel, explain) {
        // Do not abort an XHR from its own load handler or release a filing.
        viewers.delete(panel);
        panel.replaceChildren();
        dialog.close();
        var card = dialog.closest('.scan-result');
        var opener = card && card.querySelector('[data-retail-open]');
        if (opener) opener.focus({preventScroll: true});
        // A separate refusal already explained itself. In particular do not
        // send a second event that would reset the queue's signed-out state.
        var request = pending.get(dialog);
        if (explain && !(request && request.saving)) showToast(drawnForAnotherText(), 'error');
    }
    function discardCopies(event) {
        var signedOut = event.type === 'shelf:signed-out';
        openReviews.forEach(function (dialog) {
            var panel = dialog.querySelector('[data-retail-panel]');
            var request = pending.get(dialog);
            if (request) request.refused = true;
            discardCopy(dialog);
            // Keep an original edit on 401. A pending check may still return
            // the generic expiry warning; it can no longer offer a copy.
            if (!panel || !dialog.open || staleStep(panel.firstElementChild)) return;
            if (request && request.saving) retire(dialog, panel, false);
            else if (!signedOut && !request) dismiss(dialog);
            else if (!signedOut) request.dismissOnEnd = true;
        });
    }
    document.addEventListener('shelf:signed-out', discardCopies);
    document.addEventListener('shelf:drawn-for-another', discardCopies);
    document.addEventListener('shelfRefused', function (event) {
        if (event.detail && event.detail.kind === 'access') discardCopies(event);
    }, true); // fetch dispatches on body without bubbling
    function leavePage() {
        openReviews.forEach(function (dialog) {
            // If an edit is still on its way, keep the original form. A late
            // refusal must not swap it away while this tab cannot copy it.
            var request = pending.get(dialog);
            if (request && request.edit && !request.saving) abortPreview(dialog);
            discardCopy(dialog);
        });
    }
    document.addEventListener('visibilitychange', function () {
        if (document.hidden) leavePage();
    });
    window.addEventListener('blur', leavePage);
    window.addEventListener('pagehide', leavePage);

    function currentViewer(headers) {
        try {
            // Take the first (most specific) cookie at a mounted path, just as
            // csrf.js does. A page's meta tags don't follow another tab.
            var cookie = document.cookie.split('; ').find(function (s) { return s.startsWith('shelf_reading_as='); });
            var reader = cookie ? decodeURIComponent(cookie.slice('shelf_reading_as='.length)) : 'self';
            return headers && reader && reader === window.shelfReadingAs() &&
                headers['X-Shelf-Reading-As'] === reader && window.shelfPageOwner() &&
                headers['X-Shelf-Page-Owner'] === window.shelfPageOwner() &&
                headers['X-CSRF-Token'] && headers['X-CSRF-Token'] === window.csrfToken();
        } catch (_) { return false; }
    }

    // Retain only the three words to check, not a form, ticket or request.
    var viewers = new WeakMap();
    function rememberViewer(panel, headers) {
        viewers.set(panel, {
            'X-Shelf-Reading-As': headers['X-Shelf-Reading-As'],
            'X-Shelf-Page-Owner': headers['X-Shelf-Page-Owner'],
            'X-CSRF-Token': headers['X-CSRF-Token']
        });
    }
    function checkViewers() {
        document.querySelectorAll('[data-retail-dialog][open]').forEach(function (dialog) {
            var panel = dialog.querySelector('[data-retail-panel]');
            var headers = viewers.get(panel);
            if (!headers || currentViewer(headers)) return;
            viewers.delete(panel);
            var request = pending.get(dialog);
            if (panel.querySelector('[data-retail-copy]')) {
                discardCopy(dialog); // keep the generic refusal
            } else if (request && request.saving) {
                // Remove the details, never cancel or unlock a pending filing.
                request.refused = true;
                retire(dialog, panel, true);
            } else {
                dismiss(dialog);
            }
        });
    }
    window.addEventListener('focus', checkViewers);
    // The next interaction is a fallback on browsers without either API.
    ['pointerdown', 'keydown', 'copy'].forEach(function (name) {
        document.addEventListener(name, function (event) {
            if (!openReviews.size) return;
            checkViewers();
            if (!event.target.isConnected) {
                event.preventDefault();
                event.stopPropagation(); // don't turn a removed editor's key into a page shortcut
            }
        }, true);
    });
    document.addEventListener('visibilitychange', function () {
        if (!document.hidden) checkViewers();
    });
    try {
        if (window.cookieStore) window.cookieStore.addEventListener('change', checkViewers);
    } catch (_) { /* Cookie Store isn't always accessible in an embedded page. */ }
    // Another window can finish switching readers after this tab has regained
    // focus. The notification carries no reader details and grants no access.
    var channel;
    window.addEventListener('pageshow', function () {
        checkViewers();
        try {
            if (!window.BroadcastChannel || channel) return;
            channel = new BroadcastChannel('shelf-page-ready');
            channel.onmessage = checkViewers;
        } catch (_) { /* Cross-tab signalling may be unavailable. */ }
    });
    window.addEventListener('pagehide', function () {
        if (channel) channel.close();
        channel = null;
    });

    function sameCard(edit, panel, cfg) {
        if (!edit || document.hidden || !panel.isConnected || panel !== edit.panel || panel.closest('form') ||
                panel.closest('.scan-result') !== edit.card || edit.card.querySelector('[data-retail-open]') !== edit.opener ||
                edit.card.querySelector('[data-retail-uncertain]:not([hidden])')) return false;
        var root = panel.closest('[x-data="shelfFillPage"]');
        return currentViewer(cfg && cfg.headers) &&
            edit.form.dataset.retailEditor === ((root && root.dataset.fillSession) || '');
    }
    function staleStep(step) {
        return step && step.matches('div[data-retail-step="stale"]') && step.childElementCount === 1 &&
            step.firstElementChild.matches('p[data-retail-focus]') && !step.firstElementChild.childElementCount;
    }
    function expiredCopy(edit, panel, d) {
        var xhr = d.xhr, cfg = d.requestConfig;
        if (!edit || d.isError || xhr.status !== 200 || xhr.getResponseHeader('X-Shelf-Retail-Expired') !== '1' ||
                xhr.responseText !== d.serverResponse || !sameCard(edit, panel, cfg)) return null;
        var form = edit.form, params = cfg.parameters;
        var submit = cfg.triggeringEvent;
        if (cfg.elt !== form || !submit || submit.type !== 'submit' || submit.target !== form) return null;
        if (cfg.verb !== 'post' || cfg.path !== shelfUrl('/api/books/retail/review') ||
                xhr.responseURL !== new URL(cfg.path, document.baseURI).href || cfg.target !== panel ||
                !params || params.step !== 'check' || !params.ticket || !edit.opener ||
                form.parentElement !== panel.firstElementChild || !form.matches('[data-retail-step="edit"] > form[data-retail-editor]') ||
                !form.querySelector('input[type="hidden"][name="step"][value="check"]')) return null;
        var ticket = form.querySelector('input[type="hidden"][name="ticket"]');
        if (!ticket || ticket.value !== params.ticket || JSON.parse(edit.opener.getAttribute('hx-vals')).ticket !== params.ticket) return null;

        // Only labelled controls in this editor. The label's full textContent
        // would also include the textarea's original, possibly deleted, text.
        var copy = document.createElement('div');
        var sections = [];
        copy.setAttribute('data-retail-copy', '');
        copy.setAttribute('data-retail-expired', '');
        copy.setAttribute('hx-history', 'false');
        copy.className = 'space-y-2';
        form.querySelectorAll(':scope > label[data-retail-text]').forEach(function (label) {
            var field = label.control, caption = label.firstChild;
            if (!field || field.parentElement !== label || field.form !== form ||
                    !field.matches('input[type="text"], textarea') || field.disabled || field.readOnly ||
                    !field.getClientRects().length || !field.value || !caption || caption.nodeType !== Node.TEXT_NODE ||
                    !caption.data.trim()) return;
            var row = document.createElement('label');
            row.className = 'block';
            row.textContent = caption.data.trim();
            var text = document.createElement('textarea');
            text.className = 'block w-full rounded-lg px-3 py-2 bg-shelf-bg border border-shelf-border';
            text.readOnly = true;
            text.autocomplete = 'off';
            text.tabIndex = 0; // include it in shelfTrapTab
            text.rows = field.matches('textarea') ? 4 : 1;
            text.value = field.value;
            row.append(text);
            sections.push(row.firstChild.data + ':\n' + field.value);
            copy.append(row);
        });
        if (sections.length) {
            // Leave one selectable block too. A reader can take all the
            // fields in one go before switching applications clears them.
            var details = document.createElement('details');
            var summary = document.createElement('summary');
            summary.textContent = form.dataset.expiryLabel;
            summary.tabIndex = 0;
            var combined = document.createElement('pre');
            combined.className = 'whitespace-pre-wrap wrap-anywhere';
            combined.tabIndex = 0;
            combined.textContent = sections.join('\n\n');
            // Select the text itself. If it ends in a newline, give the
            // final empty line a box outside the selected range.
            var content = combined.firstChild;
            if (content.data.endsWith('\n')) combined.append(document.createElement('br'));
            function selectFields() {
                var selection = window.getSelection();
                if (selection) selection.setBaseAndExtent(content, 0, content, content.length);
            }
            combined.addEventListener('focus', selectFields);
            combined.addEventListener('click', selectFields);
            details.append(summary, combined);
            copy.prepend(details);
        }
        return copy;
    }

    function abortPreview(dialog) {
        var request = pending.get(dialog);
        if (!request || request.saving) return;
        pending.delete(dialog); // abort can run htmx's handlers synchronously
        dialog.querySelector('[data-retail-panel]').removeAttribute('aria-busy');
        request.xhr.abort();
        if (request.dismissOnEnd && dialog.open) retire(dialog, dialog.querySelector('[data-retail-panel]'), false);
    }

    function dismiss(dialog) {
        var request = pending.get(dialog);
        if (request && request.saving) return; // a write cannot be cancelled
        abortPreview(dialog);
        var opener = dialog.closest('.scan-result').querySelector('[data-retail-open]');
        var warning = dialog.querySelector('[data-retail-uncertain]');
        dialog.querySelector('[data-retail-panel]').replaceChildren();
        dialog.close();
        if (warning && !warning.hidden) opener.after(warning); // still visible after leaving
        opener.focus();
    }

    document.addEventListener('click', function (event) {
        var cancel = event.target.closest('[data-retail-cancel]');
        if (cancel) dismiss(cancel.closest('[data-retail-dialog]'));
    });
    document.addEventListener('cancel', function (event) {
        if (!event.target.matches('[data-retail-dialog]')) return;
        event.preventDefault();
        dismiss(event.target);
    }, true);
    document.addEventListener('close', function (event) {
        var dialog = event.target;
        if (!dialog.matches('[data-retail-dialog]') || dialog.open) return;
        abortPreview(dialog);
        discardCopy(dialog);
        var panel = dialog.querySelector('[data-retail-panel]');
        forget(dialog);
        panel.replaceChildren();
        var warning = dialog.querySelector('[data-retail-uncertain]');
        if (warning && !warning.hidden) dialog.before(warning);
    }, true);
    document.body.addEventListener('keydown', function (event) {
        var dialog = event.target.closest('[data-retail-dialog]');
        if (!dialog) return;
        event.stopPropagation(); // no page shortcuts while reading a step
        if (event.key === 'Tab') window.shelfTrapTab(dialog, event);
        if (event.key === 'Escape' && !event.isComposing) {
            event.preventDefault(); // also in a nonempty search input
            dismiss(dialog);
        }
    });
    document.addEventListener('input', function (event) {
        var dialog = event.target.closest('[data-retail-dialog]');
        if (dialog) abortPreview(dialog); // never replace edits made since submit
    });

    // Before htmx can queue a second press, or Shelf Fill can allocate a key.
    document.addEventListener('htmx:confirm', function (event) {
        var sender = event.detail && event.detail.elt;
        if (!(sender instanceof Element)) return;
        var card = sender.closest('.scan-result');
        var dialog = card && card.querySelector('[data-retail-dialog]');
        if (!dialog) return;
        // A native close can expose Save anyway, the manual form and Decide
        // later while a confirmation is in flight. The whole card shares it.
        if (pending.has(dialog) || sender.hasAttribute('data-retail-ended') ||
                card.querySelector('[data-retail-open][aria-disabled]:not([data-retail-ended])')) {
            event.preventDefault();
            return;
        }
        var panel = dialog.querySelector('[data-retail-panel]');
        if (sender.hasAttribute('data-retail-open')) {
            if (!dialog.showModal || dialog.open ||
                    card.querySelector('.htmx-request') || event.detail.target !== panel) event.preventDefault();
        } else if (panel && panel.contains(sender)) {
            var target = sender.hasAttribute('data-retail-confirm') ? card : panel;
            if (!dialog.open || event.detail.target !== target) event.preventDefault();
        } else if (dialog.open && event.detail.target === card) event.preventDefault();
    });

    // An acknowledgement owns only its button, never the dialog or a filing.
    var acknowledgements = new WeakMap(), focusedAcks = new WeakSet(), idleAcks = new WeakSet();
    function isAcknowledgement(d) {
        return d && d.elt instanceof Element && d.elt.matches('button[data-retail-ack]') &&
            d.xhr instanceof XMLHttpRequest;
    }
    document.addEventListener('htmx:beforeRequest', function (event) {
        var d = event.detail;
        // Capture before app.js disables the button and focus falls to <body>.
        if (!isAcknowledgement(d)) return;
        if (document.activeElement === d.elt) focusedAcks.add(d.xhr);
        if (!d.elt.disabled && !d.elt.hasAttribute('data-busy-owned') &&
                d.elt.getAttribute('aria-busy') !== 'true') idleAcks.add(d.xhr);
    }, true);

    document.addEventListener('htmx:beforeSend', function (event) {
        var d = event.detail;
        if (!isAcknowledgement(d)) return;
        var button = d.elt, xhr = d.xhr;
        var card = button.closest('.scan-result'), slot = button.parentElement;
        if (!card || !slot) return;
        acknowledgements.set(button, xhr);

        function current() {
            return acknowledgements.get(button) === xhr && button.isConnected &&
                button.parentElement === slot && button.closest('.scan-result') === card;
        }
        // Listen on the sender even if the card leaves the page. app.js gets
        // first refusal (owner change or scans held only in memory).
        function onAnswer(answer) {
            if (!answer.detail || answer.detail.xhr !== xhr || answer.defaultPrevented) return;
            if (xhr.status === 401 && xhr.getResponseHeader('HX-Redirect')) {
                answer.preventDefault();
                announceSignedOut(xhr);
                showToast(t('You are signed out. Sign in and try again.'), 'error');
            } else if (!current() || answer.detail.target !== button) answer.preventDefault();
        }
        function expected(control) {
            if (!control || control.childNodes.length !== 1 || control.firstChild.nodeType !== Node.TEXT_NODE ||
                    !control.textContent.trim()) return false;
            // In particular, don't let a response trigger a request on load
            // or replace the card out of band. Only the reader can open it.
            var stale = control.matches('p[data-retail-unavailable][role=alert][tabindex="-1"]');
            var allowed = stale ? ['class', 'data-retail-unavailable', 'role', 'tabindex'] :
                ['class', 'type', 'data-retail-open', 'aria-haspopup', 'hx-post', 'hx-target', 'hx-vals'];
            if (!control.getAttributeNames().every(function (key) { return allowed.includes(key); })) return false;
            // The partial has two exact class lists. In particular, neither
            // htmx-request nor htmx-indicator belongs on the next control.
            var classes = stale ? 'mb-3 text-shelf-warning' :
                'min-h-11 mb-3 px-4 py-2 bg-shelf-accent text-white rounded-lg text-sm font-medium';
            if (control.className !== classes) return false;
            if (stale) return true;
            if (!control.matches('button[type=button][data-retail-open][aria-haspopup=dialog]') ||
                    control.getAttribute('hx-post') !== shelfUrl('/api/books/retail/review') ||
                    control.getAttribute('hx-target') !== 'next [data-retail-panel]') return false;
            try {
                var values = JSON.parse(control.getAttribute('hx-vals'));
                return values && Object.keys(values).length === 2 && values.step === 'start' &&
                    typeof values.ticket === 'string' && values.ticket.trim().length > 0;
            } catch (_) { return false; }
        }
        var malformed = false;
        function onSwap(event) {
            var swap = event.detail;
            if (!swap || swap.xhr !== xhr || event.defaultPrevented) return;
            if (!current() || swap.target !== button) {
                event.preventDefault();
                return;
            }
            if (xhr.status >= 400) return; // normal htmx refusal
            var reply = document.createElement('template');
            reply.innerHTML = (swap.serverResponse || '').trim();
            var control = reply.content.firstElementChild;
            if (xhr.status === 200 && swap.shouldSwap && reply.content.childNodes.length === 1 && control &&
                    expected(control)) {
                swap.swapOverride = 'outerHTML settle:0';
                return;
            }
            malformed = true;
            swap.shouldSwap = false;
            event.preventDefault(); // shouldSwap alone still reports success
            showToast(t('Scan failed'), 'error');
        }
        function movedOn() { focusedAcks.delete(xhr); }
        function onSettle(event) {
            var opener = event.target;
            if (!event.detail || event.detail.xhr !== xhr || acknowledgements.get(button) !== xhr ||
                    !focusedAcks.has(xhr) || document.activeElement !== document.body) return;
            if (opener instanceof Element && opener.matches('[data-retail-open], [data-retail-unavailable]') && opener.isConnected &&
                    opener.parentElement === slot && card.contains(opener)) opener.focus({preventScroll: true});
        }
        if (focusedAcks.has(xhr)) document.addEventListener('focusin', movedOn, {once: true});
        button.addEventListener('htmx:beforeOnLoad', onAnswer);
        button.addEventListener('htmx:beforeSwap', onSwap);
        slot.addEventListener('htmx:afterSettle', onSettle);
        xhr.addEventListener('loadend', function () {
            button.removeEventListener('htmx:beforeOnLoad', onAnswer);
            button.removeEventListener('htmx:beforeSwap', onSwap);
            slot.removeEventListener('htmx:afterSettle', onSettle);
            document.removeEventListener('focusin', movedOn);
            // A detached sender cannot bubble afterRequest to app.js. Release
            // only the state this request acquired on its own button.
            if (acknowledgements.get(button) === xhr && !button.isConnected &&
                    idleAcks.has(xhr) && button.hasAttribute('data-busy-owned')) {
                button.disabled = false;
                button.removeAttribute('data-busy-owned');
                button.removeAttribute('aria-busy');
            }
            // app.js has now re-enabled the retained button. An invalid 200
            // isn't a transport failure so the normal fallback won't focus it.
            if (malformed && current() && focusedAcks.has(xhr) && document.activeElement === document.body) {
                button.focus({preventScroll: true});
            }
            if (acknowledgements.get(button) === xhr) acknowledgements.delete(button);
        }, {once: true});
    });

    document.addEventListener('htmx:beforeSend', function (event) {
        // Synthetic events can lack a request or a sender (G252).
        var d = event.detail;
        if (!d || !(d.elt instanceof Element) || !(d.xhr instanceof XMLHttpRequest)) return;
        var sender = d.elt, xhr = d.xhr;
        var opening = sender.hasAttribute('data-retail-open');
        if (!opening && !sender.closest('[data-retail-panel]')) return;
        var card = sender.closest('.scan-result');
        var dialog = card && card.querySelector('[data-retail-dialog]');
        if (!dialog) return;
        var panel = dialog.querySelector('[data-retail-panel]');
        var cancel = dialog.querySelector('[data-retail-cancel]');
        var saving = sender.hasAttribute('data-retail-confirm');
        if (!panel || !cancel || d.target !== (saving ? card : panel)) return;
        if (opening) {
            // A native close event may still be queued when another search opens.
            viewers.delete(panel);
            discardCopy(dialog);
            panel.replaceChildren();
            track(dialog);
        }
        var request = {xhr: xhr, saving: saving};
        if (!saving && dialog.open && sender.matches('[data-retail-step="edit"] > form[data-retail-editor]') &&
                sender.parentElement === panel.firstElementChild) {
            request.edit = {form: sender, card: card, panel: panel, opener: card.querySelector('[data-retail-open]')};
        }
        pending.set(dialog, request);
        panel.setAttribute('aria-busy', 'true');
        if (opening) dialog.showModal();
        if (saving) {
            // Don't leave an unanswerable modal if the connection stalls.
            if (!xhr.timeout) xhr.timeout = 30000;
            panel.inert = cancel.disabled = true;
            dialog.focus({preventScroll: true});
        } else if (opening || !dialog.contains(document.activeElement)) {
            cancel.focus({preventScroll: true});
        }

        // On the sender, after app.js's refusal listener. It handles every
        // owner mismatch and the card's 401, but a preview isn't a scan.
        function onAnswer(answer) {
            if (!answer.detail || answer.detail.xhr !== xhr || answer.defaultPrevented) return;
            if (pending.get(dialog) !== request || !dialog.isConnected || !dialog.open) {
                answer.preventDefault();
            } else if (saving && xhr.status < 400 &&
                    (request.refused || !currentViewer(d.requestConfig && d.requestConfig.headers))) {
                // A reply may beat the cross-tab notification. Treat a filing
                // we cannot display like any other lost confirmation reply.
                answer.preventDefault();
                retire(dialog, panel, !request.refused);
            } else if (xhr.status === 401 && xhr.getResponseHeader('HX-Redirect')) {
                answer.preventDefault();
                announceSignedOut(xhr);
                showToast(t('You are signed out. Sign in and try again.'), 'error');
            }
        }
        sender.addEventListener('htmx:beforeOnLoad', onAnswer);
        xhr.addEventListener('loadend', function () {
            sender.removeEventListener('htmx:beforeOnLoad', onAnswer);
            if (pending.get(dialog) !== request) return;
            pending.delete(dialog);
            panel.removeAttribute('aria-busy');
            // Retire the old controls even if the card left the document.
            // The usual outerHTML reply has its own, separate controls.
            if (!saving && !card.isConnected) return;
            if (saving) {
                panel.inert = cancel.disabled = false;
                if (xhr.status >= 400 && xhr.status < 500) {
                    if (dialog.open) cancel.focus(); // definite refusal, already explained by app.js
                    else panel.replaceChildren();
                } else {
                    // Without a replacement card the write might have committed.
                    // Retire every way to file it, but leave Cancel available.
                    panel.replaceChildren();
                    card.querySelector('[data-retail-open]').setAttribute('aria-disabled', 'true');
                    card.querySelectorAll('button[hx-post]:not([data-retail-open]), form[hx-post] [type=submit]')
                        .forEach(function (button) { button.disabled = true; });
                    var warning = dialog.querySelector('[data-retail-uncertain]');
                    warning.hidden = false;
                    if (dialog.open && card.isConnected) {
                        warning.tabIndex = -1;
                        warning.focus();
                    } else {
                        // A scanner may already be typing the next barcode.
                        dialog.before(warning);
                    }
                }
                panel.dispatchEvent(new Event('shelf:retail-settled'));
            } else if (request.dismissOnEnd && dialog.open && !staleStep(panel.firstElementChild)) {
                dismiss(dialog);
            } else if (opening && dialog.open && !panel.firstElementChild) {
                // A native close can precede its queued close event. Don't
                // return focus to the opener twice, mid-way through a scan.
                dismiss(dialog);
            }
        }, {once: true});
    });

    document.addEventListener('htmx:beforeSwap', function (event) {
        var d = event.detail, panel = d && d.target;
        if (!(panel instanceof Element) || !panel.matches('[data-retail-panel]') || !d.shouldSwap) return;
        var dialog = panel.closest('[data-retail-dialog]');
        var request = pending.get(dialog);
        if (request && dialog.open && request.xhr === d.xhr && !request.saving) {
            var reply = document.createElement('template');
            reply.innerHTML = d.serverResponse;
            if (reply.content.childElementCount === 1 && reply.content.firstElementChild.matches('[data-retail-step]')) {
                // A generic stale notice may be shown to anyone. A late
                // ordinary preview may contain another reader's edits.
                viewers.delete(panel);
                if (!staleStep(reply.content.firstElementChild)) {
                    if (request.refused || !currentViewer(d.requestConfig && d.requestConfig.headers)) {
                        d.shouldSwap = false;
                        event.preventDefault();
                        retire(dialog, panel, !request.refused);
                        return;
                    }
                    rememberViewer(panel, d.requestConfig.headers);
                }
                // Plain DOM only, across this synchronous swap. Never feed an
                // edit back into response HTML, htmx parameters or a later step.
                if (!event.defaultPrevented && request.edit && staleStep(reply.content.firstElementChild)) {
                    try { request.copy = expiredCopy(request.edit, panel, d); }
                    catch (_) { request.copy = null; } // uncertain context: just the stale message
                }
                d.swapOverride = 'innerHTML settle:0'; // wire forms before focus or the next press
                return;
            }
            showToast(t('Scan failed'), 'error');
        }
        d.shouldSwap = false;
        event.preventDefault();
    });
    document.addEventListener('htmx:afterSettle', function (event) {
        var panel = event.target;
        if (!(panel instanceof Element) || !panel.matches('[data-retail-panel]')) return;
        var dialog = panel.closest('[data-retail-dialog]');
        var request = pending.get(dialog);
        if (!request || !dialog.open || !event.detail || request.xhr !== event.detail.xhr) return;
        if (viewers.has(panel) && (request.refused || !currentViewer(viewers.get(panel)))) {
            retire(dialog, panel, !request.refused);
            return;
        }
        if (request.copy && panel.childElementCount === 1 && staleStep(panel.firstElementChild)) {
            try {
                if (sameCard(request.edit, panel, event.detail.requestConfig)) {
                    // Retire this search only. Save anyway and the original
                    // manual form still belong to the underlying scan card.
                    var opener = request.edit.opener;
                    opener.removeAttribute('hx-vals');
                    opener.removeAttribute('aria-haspopup');
                    opener.setAttribute('data-retail-ended', '');
                    opener.setAttribute('aria-disabled', 'true');
                    opener.textContent = panel.firstElementChild.firstElementChild.textContent;
                    if (request.copy.childElementCount) {
                        rememberViewer(panel, event.detail.requestConfig.headers);
                        panel.firstElementChild.append(request.copy);
                    }
                }
            } catch (_) { /* keep the refusal and its focus */ }
            request.copy = request.edit = null;
        }
        var focus = panel.querySelector('[data-retail-focus]') || panel.querySelector('[data-search-status]');
        if (focus && focus.hasAttribute('data-search-status')) focus.tabIndex = -1;
        (focus || dialog.querySelector('[data-retail-cancel]')).focus();
    });
})();
