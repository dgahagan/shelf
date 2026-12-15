/* Browse layout only. Capture the native document's account and mount once. */
(function () {
    'use strict';
    const initialized = Symbol.for('shelf.coverSizeControl');
    if (document[initialized]) return;
    document[initialized] = true;

    const CONTROL = '[data-cover-size-control]';
    const INPUT = 'input[type="range"][data-cover-size-input]';
    const percentages = [50, 60, 70, 80, 90, 100, 120, 140, 160, 180, 200];
    const shell = document.documentElement, view = document.defaultView;
    const account = shell.getAttribute('data-cover-size-account');
    const mount = shell.getAttribute('data-cover-size-mount');
    let key = null, position = 5, nextId = 0;
    function storedPosition(raw) {
        const index = percentages.findIndex(value => String(value) === raw);
        return index < 0 ? 5 : index;
    }
    try {
        // Keep IDs as strings, including native IDs above Number.MAX_SAFE_INTEGER.
        if (typeof account === 'string' && /^[1-9][0-9]{0,18}$/.test(account)
            && (account.length < 19 || account <= '9223372036854775807')
            && typeof mount === 'string' && mount.length <= 1024
            && (mount === '' || mount.startsWith('/')) && !/[\u0000-\u001f\u007f?#\\]/.test(mount)) {
            key = 'shelf.coverSize.v2:' + encodeURIComponent(mount) + ':u:' + account;
            position = storedPosition(view.localStorage.getItem(key));
        }
    } catch (_) { /* Storage is optional; the live slider still works. */ }

    function sync() {
        const percentage = percentages[position];
        shell.style.setProperty('--media-cover-scale', String(percentage / 100));
        for (const root of document.querySelectorAll(CONTROL)) {
            const input = root.querySelector(INPUT);
            if (!input) continue;
            if (!input.id) {
                let id;
                do { id = 'cover-size-input-' + (++nextId); }
                while (document.getElementById(id) || document.getElementById(id + '-note'));
                input.id = id;
                input.closest('label').htmlFor = id;
                const note = root.querySelector('.cover-size-control__note');
                note.id = id + '-note';
                input.setAttribute('aria-describedby', note.id);
            }
            input.value = String(position);
            input.setAttribute('aria-valuetext', percentage + '%');
            input.disabled = false;
            const output = root.querySelector('[data-cover-size-output]');
            output.htmlFor = input.id;
            output.value = percentage + '%';
        }
    }
    function changed(event) {
        const input = event.target;
        if (event.defaultPrevented || event.isTrusted !== true || !(input instanceof Element)
            || !input.isConnected || input.ownerDocument !== document || !input.matches(INPUT)
            || !input.closest(CONTROL) || input.closest(CONTROL).querySelector(INPUT) !== input || input.disabled) return;
        const next = Number.isFinite(input.valueAsNumber)
            ? Math.max(0, Math.min(10, Math.round(input.valueAsNumber))) : 5;
        if (next === position) { sync(); return; }
        position = next;
        sync();
        try {
            if (key !== null) view.localStorage.setItem(key, String(percentages[position]));
        } catch (_) { /* Keep this page's choice when storage is refused. */ }
    }
    document.addEventListener('input', changed);
    document.addEventListener('change', changed);
    document.addEventListener('htmx:afterSwap', sync);
    document.addEventListener('htmx:oobAfterSwap', sync);
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', sync, {once: true});
    else sync();
}());
