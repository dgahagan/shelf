(function () {
    function start() {
        const root = document.querySelector('[data-location-order]');
        if (!root || root.dataset.canEdit !== '1') return;
        const list = root.querySelector('[data-copy-list]');
        if (!list) return;
        const locationId = root.dataset.locationId;
        const status = root.querySelector('[data-order-status]');
        const statusCopy = root.querySelector('[data-order-status-copy]');
        const saves = Array.from(root.querySelectorAll('[data-save-order]'));
        const autoButtons = Array.from(root.querySelectorAll('[data-auto-order]'));
        let dragging = null;
        let busy = false;

        function message(text, error) {
            [status, statusCopy].forEach(function (line) {
                if (!line) return;
                line.textContent = text || '';
                line.classList.toggle('text-shelf-error', !!error);
                line.classList.toggle('text-shelf-muted', !error);
            });
        }

        function ids() {
            return Array.from(list.querySelectorAll('[data-copy-id]')).map(function (row) {
                return Number(row.dataset.copyId);
            });
        }

        function sameOrder(a, b) {
            return a.length === b.length && a.every(function (id, i) { return id === b[i]; });
        }

        // `#N` is the saved position, so it is numbered from the order the
        // server stored, which may no longer be the order on the page.
        function showPositions(saved) {
            list.querySelectorAll('[data-copy-id]').forEach(function (row) {
                const place = saved.indexOf(Number(row.dataset.copyId)) + 1;
                row.querySelector('[data-copy-position]').textContent = place ? '#' + place : '';
            });
        }

        // Save and auto-order share one flag, so two of them never overlap.
        // `aria-disabled`, not `disabled`, which would drop keyboard focus.
        function setBusy(on) {
            busy = on;
            saves.concat(autoButtons).forEach(function (button) {
                if (on) button.setAttribute('aria-disabled', 'true');
                else button.removeAttribute('aria-disabled');
            });
        }

        function changedSince() {
            message(t('An earlier order was saved. The order has changed since then, so save again.'), false);
        }

        // The first copy cannot go up and the last cannot go down. Those buttons
        // are `aria-disabled` for the same reason as the ones above.
        function refreshEnds() {
            const rows = Array.from(list.querySelectorAll('[data-copy-id]'));
            rows.forEach(function (row, i) {
                row.querySelectorAll('[data-move]').forEach(function (button) {
                    const stuck = i === (button.dataset.move === 'up' ? 0 : rows.length - 1);
                    if (stuck) button.setAttribute('aria-disabled', 'true');
                    else button.removeAttribute('aria-disabled');
                });
            });
        }

        function sameCopies(a, b) {
            return a.length === b.length && a.every(function (id) { return b.indexOf(id) !== -1; });
        }

        // A sort the server has stored, drawn here and not by a reload: a reload
        // would lose a move made while it loads.
        function showOrder(saved) {
            const focused = list.contains(document.activeElement) ? document.activeElement : null;
            if (!sameOrder(saved, ids())) {
                saved.forEach(function (id) {
                    list.appendChild(list.querySelector('[data-copy-id="' + id + '"]'));
                });
            }
            showPositions(saved);
            refreshEnds();
            message(t('Shelf order saved.'), false);
            // Moving a row drops the focus inside it.
            if (focused && document.activeElement !== focused) focused.focus();
        }

        // The title is typed text: it goes in last, so a `{place}` in it stays,
        // and through a function, so a `$&` in it stays too (G206).
        function withTitle(text, row) {
            const title = row.querySelector('[data-copy-title]').textContent;
            return text.replace('{title}', function () { return title; });
        }

        // Called after the message, which can grow and push the list down. The
        // button too: a very long title can make the row taller than the window.
        function keepInView(row, button) {
            row.scrollIntoView({block: 'nearest'});
            button.scrollIntoView({block: 'nearest'});
        }

        function move(row, button) {
            const up = button.dataset.move === 'up';
            if (button.getAttribute('aria-disabled') === 'true') {
                message(withTitle(up ? t('{title} is already first.') : t('{title} is already last.'), row), false);
                keepInView(row, button);
                return;
            }
            // Move the neighbour, not this row: moving the row that holds the
            // focused button would drop the focus.
            if (up) list.insertBefore(row.previousElementSibling, row.nextElementSibling);
            else list.insertBefore(row.nextElementSibling, row);
            refreshEnds();
            const order = ids();
            const place = order.indexOf(Number(row.dataset.copyId)) + 1;
            const moved = t('{title}: place {place} of {total}.')
                .replace('{place}', String(place)).replace('{total}', String(order.length));
            message(withTitle(moved, row) + ' ' + t('Order changed — save when ready.'), false);
            keepInView(row, button);
        }

        list.querySelectorAll('[data-copy-id]').forEach(function (row) {
            row.querySelectorAll('[data-move]').forEach(function (button) {
                button.addEventListener('click', function () { move(row, button); });
            });
            row.addEventListener('dragstart', function () {
                dragging = row;
                row.setAttribute('aria-grabbed', 'true');
            });
            row.addEventListener('dragend', function () {
                row.removeAttribute('aria-grabbed');
                dragging = null;
                refreshEnds();
                message(t('Order changed — save when ready.'), false);
            });
        });

        list.addEventListener('dragover', function (event) {
            if (!dragging) return;
            event.preventDefault();
            const target = event.target.closest('[data-copy-id]');
            if (!target || target === dragging) return;
            const box = target.getBoundingClientRect();
            if (event.clientY < box.top + box.height / 2) {
                list.insertBefore(dragging, target);
            } else {
                list.insertBefore(dragging, target.nextSibling);
            }
        });

        async function post(path, body) {
            const noReply = t('No reply from Shelf, so this may not have been saved. Check your connection and try again.');
            let response;
            try {
                response = await fetch(path, {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRF-Token': window.csrfToken()
                    },
                    body: JSON.stringify(body)
                });
            } catch (_) {
                throw new Error(noReply);
            }
            // An expired session follows its redirect to the sign-in page, a 200.
            if (response.redirected || response.status === 401) {
                throw new Error(t('You are signed out, so nothing was saved. Sign in in another tab, then try again here.'));
            }
            const refused = await refusalSentence(response);
            if (refused) throw new Error(refused);
            let data = null;
            try { data = await response.json(); } catch (_) {}
            // Accepted, but the answer was cut off: the order may be stored.
            if (response.ok && !data) throw new Error(noReply);
            if (!response.ok || !data.ok) {
                throw new Error((data && data.message) || t('Could not save shelf order'));
            }
            return data;
        }

        // Called after a message, which can grow and push the page down under the
        // pressed button. Its message too, which stands beside or above the lower
        // button. Not when the person has moved on to something else.
        function keepSaveInView(button) {
            if (document.activeElement !== button) return;
            const line = saves.indexOf(button) > 0 ? statusCopy : status;
            if (line) line.scrollIntoView({block: 'nearest'});
            button.scrollIntoView({block: 'nearest'});
        }

        async function saveOrder(button) {
            if (busy) return;
            const sent = ids();
            setBusy(true);
            message(t('Saving…'), false);
            try {
                await post(shelfUrl('/api/locations/' + locationId + '/order'), {copy_ids: sent});
                showPositions(sent);
                if (sameOrder(sent, ids())) message(t('Shelf order saved.'), false);
                else changedSince();
            } catch (error) {
                message(error.message, true);
            }
            setBusy(false);
            keepSaveInView(button);
        }

        saves.forEach(function (button) {
            button.addEventListener('click', function () { saveOrder(button); });
        });

        autoButtons.forEach(function (button) {
            button.addEventListener('click', async function () {
                if (busy) return;
                const before = ids();
                setBusy(true);
                message(t('Ordering…'), false);
                try {
                    const data = await post(shelfUrl('/api/locations/' + locationId + '/auto-order'), {sort_key: button.dataset.autoOrder});
                    const now = ids();
                    if (!sameOrder(now, before) && !sameOrder(now, data.copy_ids)) {
                        // A copy was moved during the request: keep that order.
                        showPositions(data.copy_ids);
                        changedSince();
                    } else if (sameCopies(now, data.copy_ids)) {
                        showOrder(data.copy_ids);
                    } else {
                        // A copy came or went elsewhere, and only the server can
                        // draw the new list. Not busy: if the reload is stopped,
                        // the buttons must still work.
                        setBusy(false);
                        window.location.reload();
                        return;
                    }
                } catch (error) {
                    message(error.message, true);
                }
                setBusy(false);
            });
        });
    }

    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
})();
