// A review belongs to one scan card, whether inserted by htmx or the camera.
// Only Confirm targets the card. The manual form (including its file) stays put.
(function () {
    'use strict';
    var pending = new WeakMap(); // dialog -> the one request allowed to answer

    function abortPreview(dialog) {
        var request = pending.get(dialog);
        if (!request || request.saving) return;
        pending.delete(dialog); // abort can run htmx's handlers synchronously
        dialog.querySelector('[data-retail-panel]').removeAttribute('aria-busy');
        request.xhr.abort();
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
        if (pending.has(dialog) || card.querySelector('[data-retail-open][aria-disabled]')) {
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
        var request = {xhr: xhr, saving: saving};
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
            if (!card.isConnected) return; // ordinary outerHTML confirmation
            if (saving) {
                panel.inert = cancel.disabled = false;
                if (xhr.status >= 400 && xhr.status < 500) {
                    if (dialog.open) cancel.focus(); // definite refusal, already explained by app.js
                } else {
                    // Without a replacement card the write might have committed.
                    // Retire every way to file it, but leave Cancel available.
                    panel.replaceChildren();
                    card.querySelector('[data-retail-open]').setAttribute('aria-disabled', 'true');
                    card.querySelectorAll('button[hx-post]:not([data-retail-open]), form[hx-post] [type=submit]')
                        .forEach(function (button) { button.disabled = true; });
                    var warning = dialog.querySelector('[data-retail-uncertain]');
                    warning.hidden = false;
                    if (dialog.open) {
                        warning.tabIndex = -1;
                        warning.focus();
                    } else {
                        // A scanner may already be typing the next barcode.
                        dialog.before(warning);
                    }
                }
                panel.dispatchEvent(new Event('shelf:retail-settled'));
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
        var focus = panel.querySelector('[data-retail-focus]') || panel.querySelector('[data-search-status]');
        if (focus && focus.hasAttribute('data-search-status')) focus.tabIndex = -1;
        (focus || dialog.querySelector('[data-retail-cancel]')).focus();
    });
})();
