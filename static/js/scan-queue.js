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

    // This much text in a card's five-digit field is a barcode, not the five digits.
    // By length and never by speed: a slow Bluetooth scanner looks like a fast typist.
    var WHOLE_CODE = 8;

    // The input types that take no letters or digits. Any other type counts as text.
    var NO_TEXT = ['button', 'submit', 'reset', 'image', 'checkbox', 'radio', 'file', 'range', 'color'];

    // Letters and digits typed while `el` has the focus are its own.
    function takesText(el) {
        if (!el) return false;
        if (el.matches('input')) return NO_TEXT.indexOf(el.type) < 0;
        return el.matches('textarea, select') || el.isContentEditable;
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
        var signedOutLine = form.querySelector('[data-scan-queue-signed-out]');
        var elsewhereLine = form.querySelector('[data-scan-queue-elsewhere]');
        // One entry for each library, person, reader and page: a scan names a
        // location, which means nothing elsewhere, and someone else on this
        // device must not see it. The form's URL carries the base path.
        var key = 'shelf-scan-queue:' + form.getAttribute('data-scan-owner') + ':' + form.getAttribute('hx-post');
        // Scans not sent yet, oldest first: {fields, headers, started, fromCard}. The last
        // says that the code was scanned into a card's five-digit field.
        var waiting = [];
        var failed = load(key); // scans that got no answer, listed until sent again or discarded
        var current = null;   // the scan whose request is out
        var currentXhr = null; // and that request
        var kept = true;      // false once storage has refused the latest write
        var sending = false;  // true while the queue itself submits the form
        var stopped = false;  // the page is going away: send nothing more into it
        // The two refusals, never both true. Each shows its own block above the list.
        // The latest answer to a scan was the signed-out 401. With the list in
        // memory only, any such answer on the page sets it: the page stays, and
        // the line has the one sign-in link that keeps it.
        var signedOut = false;
        // The latest answer was the 409 for a page drawn for another person or
        // library. Only the server knows who is signed in when a scan arrives, so
        // Send again just sends, and this is what it may be told.
        var elsewhere = false;
        // What a screen reader has been told of the list: how many, and which advice.
        var toldFailed = 0, toldAdvice = null;
        // The last scan on the page came from the camera. The next one probably will
        // too, so the barcode field is left alone: focusing it opens a phone's keyboard.
        // A scanner needs no exception: its first key moves the focus there (below).
        var byCamera = false;
        // The camera is open and no typed scan has been made since. Its first scan is
        // still to come, so it counts as used.
        var cameraOpen = false;
        // How often something has claimed the barcode field: a scan taken into the
        // queue, the answer to a card, an item added from elsewhere on the page.
        var taken = 0;
        // How many refusals the page has had. A scan that went out before the
        // last of them cannot say that the session is good again.
        var refusals = 0;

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
            if (evt.target !== form) { digitsSubmitted(evt); return; }
            if (sending) return;
            evt.preventDefault();
            evt.stopPropagation();
            take(field, evt.submitter);
        }, true);

        // The five digits of a scan card. A barcode scanned into that field is the
        // next scan, and the older book goes on waiting. Five digits, with or without
        // spaces round them, are left to htmx. The browser's own check ran before
        // this, on the text with its spaces, so what is left is checked again.
        function digitsSubmitted(evt) {
            var digits = evt.target.matches('.scan-result form')
                && evt.target.querySelector('input[name="legacy_supplement"]');
            if (!digits) return;
            digits.value = digits.value.trim();
            if (digits.value.length < WHOLE_CODE && digits.checkValidity()) return;
            evt.preventDefault();
            evt.stopPropagation();
            if (digits.value.length < WHOLE_CODE) digits.reportValidity();
            else if (take(digits)) showToast(t('Taken as a new scan. The older book is still waiting for its five digits.'), 'info');
        }

        // Put the code in `from` into the queue, with the settings the page has now.
        // False when there is none or the page refuses it.
        function take(from, submitter) {
            from.value = from.value.trim();
            // Many scanners send CR and LF, so a second Enter finds this field empty.
            if (!from.value) return false;
            // FormData takes the controls tied to the form by form="…" too, and
            // leaves out disabled ones (G90).
            var data = new FormData(form);
            data.set('isbn', from.value);
            var fields = Array.from(data.entries());
            if (submitter && submitter.name) fields.push([submitter.name, submitter.value]);
            // The page may refuse the scan (no borrower, no shelf). The code then
            // stays in its field, selected, so that the next scan takes its place and is
            // not added behind it.
            var allowed = form.dispatchEvent(new CustomEvent('shelf:scan-submit', {
                cancelable: true, detail: { values: valuesOf(fields) }
            }));
            if (!allowed) { from.select(); return false; }
            from.value = '';
            field.focus({ preventScroll: from !== field });
            byCamera = cameraOpen = false;
            taken++;
            waiting.push({ fields: fields, headers: headersFor(fields), started: false, fromCard: from !== field });
            save();
            // Not at once: this runs inside the user's own submit event, and Firefox
            // drops a submit that is triggered on the form before that one has ended.
            setTimeout(function () { pump(); draw(); }, 0);
            return true;
        }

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
            var scan = current, xhr = evt.detail.xhr, before = refusals;
            scan.started = true;
            currentXhr = xhr;
            xhr.addEventListener('loadend', function () {
                // Before settle(), which draws the blocks. A lost connection says
                // nothing about the session, and neither does a good answer to a
                // scan that is older than the last refusal.
                var out = xhr.status === 401 && !!xhr.getResponseHeader('HX-Redirect');
                var other = xhr.status === 409 && !!xhr.getResponseHeader('HX-Refresh');
                if (out || other) {
                    signedOut = out;
                    elsewhere = other;
                } else if (xhr.status && refusals === before) {
                    signedOut = elsewhere = false;
                }
                settle(scan, xhr.status >= 200 && xhr.status < 300 && !!scanReplyCard(xhr.responseText), out || other);
            }, { once: true });
        });

        // Answered means a reply with a scan card, whatever the card says.
        // After a refusal the scans behind this one would be refused too, each with
        // its own message, so they join the list unsent, in order. If one of them came
        // from a card, the person may be far below the list, so it comes into view.
        function settle(scan, answered, refused) {
            current = null;
            currentXhr = null;
            if (!answered) notSent(scan);
            var below = false;
            if (refused) {
                below = [scan].concat(waiting).some(function (s) { return s.fromCard; });
                waiting.splice(0).forEach(notSent);
            }
            pump();
            draw();
            // Once drawn: a hidden block has no height. Not if the person has gone on in
            // another field meanwhile, which would leave the window while they type.
            var at = document.activeElement;
            if (below && (!at || at === field || at === document.body)) show(signedOut ? signedOutLine : elsewhereLine);
        }

        // A scan that got no answer, or that must no longer be sent, is listed
        // under the barcode field with the settings it was made with. No toast
        // here: a failed one has raised its own already.
        function notSent(scan) { failed.push(scan); }

        // Leaving or reloading the page now would lose a scan.
        function memoryOnly() {
            return !kept && !!(failed.length || current || waiting.length);
        }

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
            if (status.textContent !== text) status.textContent = text;
            codeList.replaceChildren.apply(codeList, failed.map(function (scan) {
                var row = document.createElement('li');
                row.textContent = valuesOf(scan.fields).isbn;
                return row;
            }));
            failedBox.hidden = !m;
            signedOutLine.hidden = !signedOut;
            elsewhereLine.hidden = !elsewhere;
            form.querySelectorAll('[data-scan-queue-kept]').forEach(function (text) { text.hidden = !kept; });
            form.querySelectorAll('[data-scan-queue-not-kept]').forEach(function (text) { text.hidden = kept; });
            // app.js does not leave a page with this mark for the sign-in page.
            form.toggleAttribute('data-scan-queue-memory-only', memoryOnly());
            // app.js says that these are kept when it loads the page again. The scan that is out counts.
            form.toggleAttribute('data-scan-queue-unanswered', !!(m || n || current));
            // app.js says less about each card while others wait.
            form.toggleAttribute('data-scan-queue-waiting', n > 0);
            tell(m);
        }

        // The list, for a screen reader: how many were not sent, each time there are
        // more, and the advice above it when that appears. The number still waiting
        // is only shown: it changes with every scan and would talk over the results.
        function tell(m) {
            if (!window.shelfAnnounce) return;
            if (m > toldFailed) shelfAnnounce(m === 1 ? t('1 scan not sent') : t('{count} scans not sent').replace('{count}', m));
            toldFailed = m;
            var block = !m ? null : signedOut ? signedOutLine : elsewhere ? elsewhereLine : null;
            if (block && block !== toldAdvice) {
                block.querySelectorAll('p').forEach(function (p) { if (!p.hidden) shelfAnnounce(p.textContent); });
            }
            toldAdvice = block;
        }

        // The camera, a pick, Look up again and an Add do not go through the queue. Nor
        // do the page's other requests. app.js follows a signed-out answer to one of
        // those others unless the list is in memory only, and never follows a 409.
        document.addEventListener('shelf:signed-out', function (evt) {
            refusals++;
            elsewhere = false;
            signedOut = signedOut || memoryOnly();
            draw();
            bringIntoView(signedOutLine, evt.detail.xhr);
        });
        document.addEventListener('shelf:drawn-for-another', function (evt) {
            refusals++;
            signedOut = false;
            elsewhere = evt.detail.unsent = !!(failed.length || current || waiting.length);
            draw();
            bringIntoView(elsewhereLine, evt.detail.xhr);
        });

        // The refused control can be far below the list. The block is brought to the
        // middle of the window if it is outside it or under the top bar, and the
        // focus stays. Not for a scan of the queue's own, which settle() looks after,
        // nor for a camera scan, which has no htmx request: its overlay says it all.
        function bringIntoView(block, xhr) {
            if (xhr && xhr !== currentXhr) show(block);
        }
        function show(block) {
            var box = block.getBoundingClientRect();
            if (!box.height) return; // not shown
            var bar = document.querySelector('[data-top-bar]');
            var top = bar ? bar.getBoundingClientRect().bottom : 0;
            if (box.top < top || box.bottom > window.innerHeight) block.scrollIntoView({ block: 'center' });
        }

        // --- The answer to a scan card (a pick, the five digits, Restore, Add copy),
        // and an item added from elsewhere on the page ---
        // The focus goes to the barcode field when the request is sent, as at a scan,
        // so a code scanned while the reply is out, or after it, joins the queue. The
        // page does not scroll, and the reply moves nothing.
        // "From elsewhere" is any other form whose reply goes into this page's list
        // (isAddToResults in app.js). Not the barcode form itself: a scan that had to
        // wait goes out later, when the person may be in another field.
        // Such an Add also selects a half-typed code, so that a scan replaces it. Not if
        // the field had the focus already, and never for a card: somebody may be typing
        // there, and their code would be cut in two.
        // With the camera open, or used last, that field does not get the focus. An Add then
        // only takes it from its own form: a phone's keyboard closes, and a scanner's
        // next code is not typed behind the title, where its Enter would add again.
        // In the capture phase, so the focus has left the pressed button before
        // app.js disables it (G237).
        document.addEventListener('shelf:camera-scan', function () { byCamera = true; });
        // Cancel on a check card sends nothing, but the card and its button are gone,
        // and the focus with them (scan.js).
        document.addEventListener('shelf:scan-cancelled', function () {
            if (byCamera || cameraOpen) return;
            taken++;
            field.focus({ preventScroll: true });
        });
        document.addEventListener('shelf:camera-open', function (evt) { cameraOpen = evt.detail; });
        document.addEventListener('htmx:beforeRequest', function (evt) {
            var d = evt.detail;
            if (!d || !d.xhr || !d.requestConfig || !d.target || !d.target.classList) return;
            if (String(d.requestConfig.verb).toLowerCase() === 'get') return;
            var added = isAddToResults(d);
            if (!added && !d.target.classList.contains('scan-result')) return;
            var at = document.activeElement;
            if (byCamera || cameraOpen) {
                if (added && at && d.elt.contains(at)) at.blur();
                return;
            }
            var card = d.target, xhr = d.xhr, before = ++taken;
            field.focus({ preventScroll: true });
            // The target is the whole list here, so the five digits found in it below
            // would be another book's.
            if (added) {
                if (at !== field) field.select();
                return;
            }
            // No card came back, so the old one is still there to be answered. Only
            // the five digits get the focus again, selected: they can be typed anew,
            // and a barcode scanned there replaces them and is sent whole. On a button
            // the next scan would be lost and its Enter would press the button; in the
            // manual form it would become the title. For those the focus stays here,
            // and for the digits too once another scan, answer or Add was made.
            xhr.addEventListener('loadend', function () {
                if (xhr.status >= 200 && xhr.status < 300 && scanReplyCard(xhr.responseText)) return;
                if (taken !== before || document.activeElement !== field || field.value) return; // they moved on
                var digits = card.isConnected && card.querySelector('input[name="legacy_supplement"]');
                if (!digits) return;
                digits.focus({ preventScroll: true });
                digits.select();
            }, { once: true });
            // A magazine's card that comes back with an open question gets the focus
            // there, and into view, or it is many Tabs away. A scan made meanwhile wins.
            asked = { xhr: xhr, before: before };
        }, true);

        var QUESTION = 'select[name="join"]';
        var asked = null;
        document.addEventListener('htmx:afterSwap', function (evt) {
            if (!asked || !evt.detail || evt.detail.xhr !== asked.xhr) return;
            var before = asked.before;
            var question = evt.target.querySelector && evt.target.querySelector(QUESTION);
            if (!question) return;
            asked = null;
            if (question.value || !evt.target.querySelector('[data-scan-error]')) return;
            if (taken !== before || document.activeElement !== field || field.value) return; // they moved on
            question.focus();
        });
        // A scanner's code would jump through the answers there. Its first character
        // goes on to the barcode field, as from a button. Arrows, Space and Enter stay.
        document.addEventListener('keydown', function (evt) {
            if (evt.defaultPrevented || evt.isComposing || evt.ctrlKey || evt.metaKey || evt.altKey) return;
            if (!/^[0-9A-Za-z]$/.test(evt.key) || !evt.target.matches || !evt.target.matches(QUESTION)) return;
            field.focus({ preventScroll: true });
            field.select();
        });

        // --- A scan made after any other button ---
        // A scanner types into whatever has the focus. Where that takes no text, the
        // first letter or digit moves the focus to the barcode field, and the browser
        // then puts that same character into it. A half-typed code there is replaced.
        // Not a focus call after each button: that would throw a keyboard user out of
        // the stars (G188) and open a phone's keyboard.
        document.addEventListener('keydown', function (evt) {
            if (evt.defaultPrevented || evt.isComposing || evt.ctrlKey || evt.metaKey || evt.altKey) return;
            if (!/^[0-9A-Za-z]$/.test(evt.key)) return;
            // The shortcuts for Scan and Browse in app.js. A copy label's SHF-… comes in capitals.
            if (evt.key === 's' || evt.key === 'b') return;
            if (takesText(document.activeElement)) return;
            var help = document.getElementById('shortcut-modal'); // no <dialog>
            if (document.querySelector('dialog[open]') || (help && !help.classList.contains('hidden'))) return;
            field.focus({ preventScroll: true });
            field.select();
        });

        // A list box uses letters and digits itself, to jump to an option, so it is left
        // alone above. After a choice made with the pointer it gives up the focus, and
        // the next scan is caught. With the keyboard each arrow is a change, and the
        // person is still choosing. On document: Shelf Fill's pickers are outside the
        // form and tied to it by form="…".
        var byPointer = false;
        document.addEventListener('pointerdown', function () { byPointer = true; }, true);
        document.addEventListener('keydown', function () { byPointer = false; }, true);
        document.addEventListener('change', function (evt) {
            if (byPointer && evt.target.matches('select') && evt.target.form === form) evt.target.blur();
        });

        // Every sign-in link on the page, the camera overlay's too.
        document.addEventListener('click', function (evt) {
            var link = evt.target.closest('[data-scan-sign-in]');
            if (!link) return;
            if (memoryOnly()) {
                link.target = '_blank';
                link.rel = 'noopener';
            } else {
                link.removeAttribute('target');
            }
        }, true);

        // Both buttons disappear with the list, and a scanner types into whatever
        // has the focus, so it goes back to the field.
        // The page's own checks are not repeated: they passed when it was scanned.
        // Nor is who is signed in asked first: the server refuses a scan from a page
        // drawn for somebody else, with no gap between the question and the sending.
        form.querySelector('[data-scan-queue-resend]').addEventListener('click', function () {
            field.focus();
            failed.splice(0).forEach(function (scan) {
                scan.started = scan.fromCard = false; // the person is at the list now
                if (!scan.headers) scan.headers = headersFor(scan.fields);
                waiting.push(scan);
            });
            pump();
            draw();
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
            // The person may have signed in meanwhile; the next scan will tell.
            signedOut = elsewhere = false;
            draw();
        });
    }

    document.querySelectorAll('form[data-scan-queue]').forEach(startQueue);
})();
