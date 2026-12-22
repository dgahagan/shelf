// The queue of typed and hardware-scanner scans, on the Scan and Shelf Fill pages.
//
// A scanner types a code and sends Enter, often before the last scan has been
// answered. So a submit never goes straight to htmx: the scan is copied here
// with the settings it was made with, the field is freed for the next code, and
// the scans go out one at a time, in order. In order matters on Shelf Fill,
// where each scan takes the next position on the shelf. The request is still the
// form's own htmx request, so the swap, the toast, the sound and Shelf Fill's
// request key work as they do for any other. The camera does not use this: it
// stops after each code.
//
// The scans not yet answered are also kept in sessionStorage, so that a reload or
// a new sign-in in the same tab does not lose them. After a load they are listed
// as not sent; they are never sent on their own, because the person may have
// changed library or walked away.
//
// Plain script, no Alpine: one queue per form[data-scan-queue], not per component
// (G91). app.js loads after this file, so its functions (t, showToast,
// scanReplyCard) may be called from a handler here, never while this file loads.
(function () {
    // [name, value] pairs as an object. A repeated name gets an array, so no
    // value is lost (G8).
    function valuesOf(fields) {
        var values = {};
        fields.forEach(function (field) {
            var name = field[0], value = field[1];
            if (!Object.prototype.hasOwnProperty.call(values, name)) values[name] = value;
            else values[name] = [].concat(values[name], value);
        });
        return values;
    }

    // A stored scan is a list of [name, value] pairs with a barcode among them.
    function isScan(fields) {
        return Array.isArray(fields) && fields.every(function (field) {
            return Array.isArray(field) && field.length === 2
                && typeof field[0] === 'string' && typeof field[1] === 'string';
        }) && fields.some(function (field) { return field[0] === 'isbn' && field[1] !== ''; });
    }

    // The stored text is not trusted: whatever is not a scan is dropped. Refused
    // or missing storage means the list lives in memory only.
    function load(key) {
        try {
            var stored = JSON.parse(window.sessionStorage.getItem(key));
            if (!Array.isArray(stored)) return [];
            return stored.filter(isScan).map(function (fields) {
                return { fields: fields, started: false };
            });
        } catch (e) {
            return [];
        }
    }

    function startQueue(form) {
        var field = form.querySelector('input[name="isbn"]');
        var status = form.querySelector('[data-scan-queue-status]');
        var failedBox = form.querySelector('[data-scan-queue-failed]');
        var codeList = form.querySelector('[data-scan-queue-codes]');
        // One entry for each library, person, reader and page: a scan names a
        // location, which means nothing elsewhere, and someone else on this
        // device must not see it. The form's URL carries the base path.
        var key = 'shelf-scan-queue:' + form.getAttribute('data-scan-owner') + ':' + form.getAttribute('hx-post');
        var waiting = [];     // scans not sent yet, oldest first: {fields, headers, started}
        var failed = load(key); // scans that got no answer, listed until sent again or discarded
        var current = null;   // the scan whose request is out
        var kept = true;      // false once storage has refused the latest write
        var sending = false;  // true while the queue itself submits the form
        var stopped = false;  // the page is going away: send nothing more into it

        // Headers the page wants on this scan each time it is sent. Shelf Fill puts
        // its request key here, so Send again repeats the scan's own key. They are
        // kept in memory only: a scan read back from storage asks again.
        function headersFor(fields) {
            var headers = {};
            form.dispatchEvent(new CustomEvent('shelf:scan-queued', {
                detail: { values: valuesOf(fields), headers: headers }
            }));
            return headers;
        }

        // --- A scan joins the queue ---
        // Capture on document, so htmx's own listener on the form never sees the
        // user's submit. Codes are never compared: two scans of one barcode are
        // two scans.
        document.addEventListener('submit', function (evt) {
            if (evt.target !== form || sending) return;
            evt.preventDefault();
            evt.stopPropagation();
            field.value = field.value.trim();
            // Many scanners send CR and LF, so a second Enter finds this field empty.
            if (!field.value) return;
            // FormData takes the controls tied to the form by form="…" too, and
            // leaves out disabled ones (G90).
            var fields = Array.from(new FormData(form).entries());
            var submitter = evt.submitter;
            if (submitter && submitter.name) fields.push([submitter.name, submitter.value]);
            // The page may refuse the scan (no borrower, no shelf). The code then
            // stays in the field.
            var allowed = form.dispatchEvent(new CustomEvent('shelf:scan-submit', {
                cancelable: true, detail: { values: valuesOf(fields) }
            }));
            if (!allowed) return;
            field.value = '';
            field.focus();
            waiting.push({ fields: fields, headers: headersFor(fields), started: false });
            pump();
            draw();
        }, true);

        // --- One scan goes out ---
        function pump() {
            if (current || stopped || !waiting.length) return;
            var scan = current = waiting.shift();
            // A scan can come before htmx has wired the page; a second process()
            // is a no-op.
            htmx.process(form);
            sending = true;
            htmx.trigger(form, 'submit');
            sending = false;
            // htmx sends at once or not at all. Without this a scan that some
            // listener cancelled would hold up every later one.
            if (!scan.started) {
                showToast(t('Scan failed'), 'error');
                settle(scan, false);
            }
        }

        // On the form, so it runs before the listeners on document, which read
        // the values and headers put in place here.
        form.addEventListener('htmx:configRequest', function (evt) {
            if (evt.detail.elt !== form || !current) return;
            var params = evt.detail.parameters;
            Object.keys(params).forEach(function (name) { delete params[name]; });
            var values = valuesOf(current.fields);
            Object.keys(values).forEach(function (name) { params[name] = values[name]; });
            Object.assign(evt.detail.headers, current.headers);
        });

        // The scan ends at the XHR's loadend, which comes after a reply, a lost
        // connection and an abort alike. htmx:afterRequest is too early: htmx
        // still holds the form's request there, so the next submit would wait in
        // htmx's own queue.
        form.addEventListener('htmx:beforeSend', function (evt) {
            if (evt.detail.elt !== form || !current) return;
            var scan = current, xhr = evt.detail.xhr;
            scan.started = true;
            xhr.addEventListener('loadend', function () {
                // htmx is reloading the page (it was drawn for another person).
                if (xhr.getResponseHeader('HX-Refresh') === 'true') stopped = true;
                settle(scan, xhr.status >= 200 && xhr.status < 300 && !!scanReplyCard(xhr.responseText));
            }, { once: true });
        });

        // Answered means a reply with a scan card, whatever the card says.
        function settle(scan, answered) {
            current = null;
            if (!answered) notSent(scan);
            pump();
            draw();
        }

        // A scan that got no answer, or that must no longer be sent, is listed
        // under the barcode field with the settings it was made with. No toast
        // here: a failed one has raised its own already.
        function notSent(scan) { failed.push(scan); }

        // Every scan not answered yet, oldest first. The one that is out counts:
        // its answer may never be seen.
        function save() {
            var scans = failed.concat(current ? [current] : [], waiting)
                .map(function (scan) { return scan.fields; });
            try {
                if (scans.length) window.sessionStorage.setItem(key, JSON.stringify(scans));
                else window.sessionStorage.removeItem(key);
                kept = true;
            } catch (e) { kept = false; /* refused or missing: memory only */ }
        }

        // --- The list of scans not sent ---
        // The scan that is out is not counted, so an ordinary scan shows nothing
        // and the page does not move.
        // Every change to the queue ends here, so this is also where it is stored.
        function draw() {
            save();
            var parts = [], n = waiting.length, m = failed.length;
            if (n) parts.push(n === 1 ? t('1 scan waiting') : t('{count} scans waiting').replace('{count}', n));
            if (m) parts.push(m === 1 ? t('1 scan not sent') : t('{count} scans not sent').replace('{count}', m));
            var text = parts.join(' \u00b7 ');
            // Written only when it changes, so a screen reader hears it once.
            if (status.textContent !== text) status.textContent = text;
            codeList.replaceChildren.apply(codeList, failed.map(function (scan) {
                var row = document.createElement('li');
                row.textContent = valuesOf(scan.fields).isbn;
                return row;
            }));
            failedBox.hidden = !m;
        }

        // Both buttons disappear with the list, and a scanner types into whatever
        // has the focus, so it goes back to the field.
        // The page's own checks are not repeated: they passed when it was scanned.
        form.querySelector('[data-scan-queue-resend]').addEventListener('click', function () {
            failed.splice(0).forEach(function (scan) {
                scan.started = false;
                if (!scan.headers) scan.headers = headersFor(scan.fields);
                waiting.push(scan);
            });
            pump();
            draw();
            field.focus();
        });
        form.querySelector('[data-scan-queue-discard]').addEventListener('click', function () {
            failed = [];
            draw();
            field.focus();
        });

        // The list from before the load, drawn once app.js, which has t(), is in.
        if (failed.length) document.addEventListener('DOMContentLoaded', draw);

        // --- The page goes away ---
        // Waiting scans stay in the queue, unsent. If the browser brings this page
        // back from its cache, the library or the person may have changed since,
        // so they are listed as not sent, and only new scans go out.
        window.addEventListener('pagehide', function () { stopped = true; });
        window.addEventListener('pageshow', function (evt) {
            if (!evt.persisted) return;
            waiting.splice(0).forEach(notSent);
            // A newer copy of this page in the same tab may have changed the
            // stored list meanwhile. This one's memory must not overwrite it.
            if (kept && !current) failed = load(key);
            stopped = false;
            draw();
        });
    }

    document.querySelectorAll('form[data-scan-queue]').forEach(startQueue);
})();
