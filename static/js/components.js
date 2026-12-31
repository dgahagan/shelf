// Registered Alpine components (CSP-build compatible).
//
// The Alpine CSP build cannot evaluate arrow functions, template literals,
// or globals (fetch/window/document/JSON/Math/localStorage/...) in template
// attributes — any logic needing those lives here as Alpine.data components,
// and templates reference plain method/property names. Keep new template
// expressions CSP-safe: scripts/check_alpine_csp.py fails the build otherwise.
//
// Jinja-templated initial state is passed via data-* attributes on the
// component root and read in init() from this.$el.dataset.

// Escape in a menu closes it, and the focus goes back to the button that opened it: the
// control that had it is hidden now. Not when the focus is somewhere else on the page.
function backToMenuButton(menu) {
    if (menu.open && menu.$root.contains(document.activeElement)) menu.$root.querySelector('button').focus();
}

document.addEventListener('alpine:init', function () {

    // setup.html — first-run admin account form (password confirmation)
    Alpine.data('setupForm', function () {
        return {
            password: '', confirm: '',
            get mismatch() { return this.confirm && this.password !== this.confirm },
            get tooShort() { return this.password && this.password.length < 8 }
        };
    });

    // base.html — responsive nav disclosure. Below lg the tab row is hidden
    // and this drives the hamburger dropdown; open state is per-page-load
    // (every tab is a full navigation), so there is nothing to persist.
    Alpine.data('navMenu', function () {
        return {
            open: false,
            toggle() { this.open = !this.open },
            // With the event when Escape was pressed.
            close(e) {
                if (e) backToMenuButton(this);
                this.open = false;
            }
        };
    });

    // base.html — one tab-row group disclosure (app.nav.nav_row decides which
    // tabs fold into one). Several roots live on one page, one per group; the
    // only page-level listener is the template's @keydown.escape.window, and
    // Escape closing every open group at once is intended (G91), so no host
    // marker is needed. Every member is a full navigation: nothing to persist.
    Alpine.data('navGroup', function () {
        return {
            open: false,
            toggle() { this.open = !this.open },
            // With the event when Escape was pressed.
            close(e) {
                if (e) backToMenuButton(this);
                this.open = false;
            },
            // Keyboard focus leaving the group closes it. Only a real element
            // outside the root counts: a null relatedTarget (a click on
            // something unfocusable, or Safari not focusing a clicked link)
            // is left to @click.outside, so it can't close the panel under
            // a click that is about to land on a member link.
            leave(e) {
                if (e.relatedTarget && !this.$root.contains(e.relatedTarget)) this.open = false;
            }
        };
    });

    // fragments/bell.html — the notice bell. The words are server-rendered
    // data attributes. `fresh` is the dot, `message` the status line.
    Alpine.data('noticeBell', function () {
        return {
            open: false,
            fresh: false,
            message: '',
            words: {},
            init() {
                this.words = Object.assign({}, this.$el.dataset);
                this.fresh = !!this.words.fresh;
            },
            get name() { return this.fresh ? this.words.nameNew : this.words.name },
            toggle() {
                this.open = !this.open;
                if (!this.open) return;
                this.$refs.list.replaceChildren();
                this.message = this.words.loading;
                // While an earlier answer is still on its way, hx-sync drops
                // this request, and that answer fills the list: it is the one
                // that says what is new.
                htmx.trigger(this.$refs.list, 'bell-open');
            },
            close() { this.open = false },
            // The version page closed the last notice that was new.
            quiet() { this.fresh = false },
            // Runs before every other Escape handler. While the bell is open,
            // the press belongs to it alone: Browse would leave Select mode.
            escape(e) {
                if (!this.open || e.defaultPrevented) return;
                e.preventDefault();
                var inside = this.$root.contains(document.activeElement);
                this.open = false;
                if (inside) this.$refs.button.focus();
            },
            // As accountMenu.leave.
            leave(e) {
                if (e.relatedTarget && !this.$root.contains(e.relatedTarget)) this.open = false;
            },
            // The status, not detail.successful, which htmx can leave unset
            // (G237). The dot goes only when the server wrote what was seen.
            answered(e) {
                var list = this.$refs.list;
                var answer = e.detail.xhr.status === 200 && list.querySelector('[data-bell-answer]');
                if (!answer) {
                    list.replaceChildren();
                    this.message = this.words.failed;
                    return;
                }
                if (answer.hasAttribute('data-bell-seen')) this.fresh = false;
                this.message = answer.dataset.bellMessage;
            }
        };
    });

    // base.html — user menu. Settings belongs with the signed-in user rather
    // than consuming one of the library's primary navigation tabs. Account is
    // a link to the /account page.
    Alpine.data('accountMenu', function () {
        return {
            open: false,
            toggle() { this.open = !this.open },
            close() { this.open = false },
            // Escape.
            closeAll() {
                backToMenuButton(this);
                this.open = false;
            },
            // As navGroup.leave: Tab past the last item closes the menu.
            leave(e) {
                if (e.relatedTarget && !this.$root.contains(e.relatedTarget)) this.open = false;
            }
        };
    });

    // account.html — "Share what you have finished", one box per library.
    // Only a clear answer decides the box: JSON with a true or false `ok`.
    // After anything else the server may have saved either state, so the box is
    // ticked: a wrong tick costs a reload, a wrong empty box hides that the
    // person's name is showing.
    // A 403 is clear without JSON: it is sent before the route runs, so nothing
    // was written and the box goes back. One with an HX-Trigger has been worded by
    // then (the `fetch` wrapper in app.js), so only a bare one gets a message.
    Alpine.data('shareFinished', function () {
        return {
            saving: false,
            async save(event) {
                const box = event.target;
                const wanted = box.checked;
                // Disabling the box drops its focus, so ask before (G237).
                const hadFocus = document.activeElement === box;
                this.saving = true;
                const form = new FormData();
                form.append('on', wanted ? '1' : '');
                let result = null, refused = false, worded = false;
                try {
                    const r = await fetch(shelfUrl('/api/account/share-finished/' + box.value), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                    refused = r.status === 403;
                    worded = r.headers.has('HX-Trigger');
                    result = await r.json();
                } catch (e) {
                    // No reply, or not JSON: handled below.
                }
                if (result && result.ok === true) {
                    box.checked = wanted;
                    showToast(result.message, 'success');
                } else if (result && result.ok === false) {
                    box.checked = !wanted;
                    showToast(result.message || t('Could not save. Try again.'), 'error');
                } else if (refused) {
                    box.checked = !wanted;
                    if (!worded) showToast(t('Could not save. Try again.'), 'error');
                } else {
                    box.checked = true;
                    showToast(t('Shelf could not confirm this change. The box is ticked to be safe. Reload the page to see what is saved.'), 'error');
                }
                this.saving = false;
                this.$nextTick(() => {
                    if (hadFocus && document.activeElement === document.body) box.focus();
                });
            },
        };
    });

    // account.html — the page's profile and password sections
    Alpine.data('accountModal', function () {
        return {
            displayName: '',
            language: '',
            savedLanguage: '',
            theme: '', savedTheme: '', themeSaving: false, themeReloading: false,
            startPage: '', savedStartPage: '', startSaving: false,
            nameResult: false, nameSaving: false,
            current: '', newPw: '', confirm: '',
            pwResult: false, pwSaving: false,
            init() {
                this.displayName = this.$el.dataset.displayName || '';
                this.language = this.savedLanguage = this.$el.dataset.language || '';
                this.theme = this.savedTheme = this.$el.dataset.theme || '';
                this.startPage = this.savedStartPage = this.$el.dataset.startPage || '';
            },
            get mismatch() { return this.confirm && this.newPw !== this.confirm },
            get tooShort() { return this.newPw && this.newPw.length < 8 },
            async saveName() {
                this.nameSaving = true; this.nameResult = false;
                const form = new FormData();
                form.append('display_name', this.displayName);
                // Offline, or signed out (the sign-in page answers): no JSON.
                const result = await fetch(shelfUrl('/api/account/display-name'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form })
                    .then((r) => r.json()).catch(() => ({ ok: false, message: t('Could not save. Try again.') }));
                this.nameSaving = false;
                if (!result.ok) { this.nameResult = result; return; }
                // Said after the reload, which would cut it off here (G267).
                document.body.dispatchEvent(new CustomEvent('shelfReloadWithToast',
                    { detail: { message: result.message, type: 'success' } }));
            },
            async saveLanguage() {
                const form = new FormData();
                form.append('language', this.language);
                // A refusal can be plain text (a CSRF 403), not our JSON.
                const r = await fetch(shelfUrl('/api/account/language'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                const result = await r.json().catch(() => ({ ok: false }));
                if (result.ok) { location.reload(); return; }
                this.language = this.savedLanguage;
                showToast(result.message || t('Could not change the language'), 'error');
            },
            // The select is off while a save runs, so two picks cannot race (G39).
            // It works again before the reload, which may be stopped (G287). A pick
            // made while that reload is under way stops it: the page it brings was
            // rendered before this pick was saved.
            async saveTheme() {
                if (this.themeSaving) return;
                this.themeSaving = true;
                if (this.themeReloading) {
                    this.themeReloading = false;
                    window.stop();
                }
                const picked = this.theme;
                const form = new FormData();
                form.append('theme', picked);
                let saved = false, refusal = null;
                try {
                    const r = await fetch(shelfUrl('/api/account/theme'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                    const result = await r.json();
                    saved = r.ok && result?.ok === true;
                    if (result?.ok === false) refusal = result.message || t('Could not change the theme');
                } catch (e) { /* no answer, or not JSON: the server may have saved it */ }
                if (saved) this.savedTheme = picked;
                if (!saved && !refusal) {
                    // Only the server knows. Load the page again if it can be reached.
                    const page = await fetch(shelfUrl('/account'), { cache: 'no-store' }).catch(() => null);
                    if (!page?.ok) refusal = t('Shelf could not confirm the change of theme. Load the page again to see it.');
                }
                this.themeSaving = false;
                if (refusal) {
                    this.theme = this.savedTheme;
                    showToast(refusal, 'error');
                    return;
                }
                this.themeReloading = true;
                location.reload();
            },
            // One request at a time; the running save loops until the select
            // and the saved value agree, so the last pick wins (G39). A lost
            // reply leaves the stored value unknown, so a pick made meanwhile
            // is sent even when it equals the last saved one.
            async saveStartPage() {
                if (this.startSaving) return;
                this.startSaving = true;
                let resend = false;
                try {
                    while (resend || this.startPage !== this.savedStartPage) {
                        resend = false;
                        const sent = this.startPage;
                        const form = new FormData();
                        form.append('start_page', sent);
                        let result;
                        try {
                            const r = await fetch(shelfUrl('/api/account/start-page'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                            result = await r.json();
                        } catch (e) {
                            result = { ok: false, lost: true };
                        }
                        if (result.ok) {
                            this.savedStartPage = sent;
                            showToast(result.message, 'success');
                        } else {
                            if (this.startPage === sent) this.startPage = this.savedStartPage;
                            else resend = !!result.lost;
                            showToast(result.message || t('Could not save the start page'), 'error');
                        }
                    }
                } finally {
                    this.startSaving = false;
                }
            },
            async savePw() {
                this.pwSaving = true; this.pwResult = false;
                const form = new FormData();
                form.append('current_password', this.current);
                form.append('new_password', this.newPw);
                const r = await fetch(shelfUrl('/api/account/password'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                this.pwResult = await answerFields(r).catch(err => ({ ok: false, message: failureSentence(err) }));
                this.pwSaving = false;
                if (this.pwResult.ok) { this.current = ''; this.newPw = ''; this.confirm = ''; }
            }
        };
    });

    // account.html — the reader's own Hardcover token (Households 2b, T11).
    // Write-only: the page learns whether one is saved, never its value.
    Alpine.data('hardcoverAccount', function () {
        return {
            token: '', saved: false, effective: false, gen: 0,
            saving: false, testing: false, result: false, testResult: false,
            placeholderSaved: '', placeholderEmpty: '',
            init() {
                var d = this.$el.dataset;
                this.saved = d.hcSaved === '1';
                this.effective = d.hcEffective === '1';
                this.placeholderSaved = d.placeholderSaved || '';
                this.placeholderEmpty = d.placeholderEmpty || '';
                // An edit makes any test in flight stale (G39): drop its reply
                // and free the Test button the dropped reply would have freed.
                this.$watch('token', () => { this.gen++; this.testResult = false; this.testing = false; });
            },
            get placeholder() { return this.saved ? this.placeholderSaved : this.placeholderEmpty; },
            // Blank tests the token in effect for this reader.
            get canTest() { return !!this.token.trim() || this.effective; },
            async submit(form, sent) {
                // A Test in flight is stale the moment Save or Remove starts (G39);
                // `gen` then marks the field as sent, and an edit bumps it again.
                this.gen++; this.testing = false;
                var gen = this.gen;
                this.saving = true; this.result = false; this.testResult = false;
                // A refusal can be plain text (a CSRF 403), not our JSON.
                // A dropped request rejects the fetch itself: still reset `saving`,
                // or Save and Remove stay disabled until a reload (diff review B4).
                const r = await fetch(shelfUrl('/api/account/hardcover'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form })
                    .catch(() => null);
                const data = r ? await r.json().catch(() => null) : null;
                this.saving = false;
                // An error is about the value that was sent: drop it beside a newer one.
                if ((data && data.ok) || gen === this.gen) {
                    this.result = data || { ok: false, message: t('Request failed') };
                }
                if (data && data.ok) {
                    // Clear the field only if the reader has not edited it since.
                    if (this.token === sent) this.token = '';
                    this.saved = !!data.saved; this.effective = !!data.effective;
                    // The import/export panel on this page follows the effective token.
                    window.dispatchEvent(new CustomEvent('hc-effective-changed', { detail: this.effective }));
                }
            },
            save() {
                if (!this.token.trim()) return;
                const form = new FormData();
                form.append('hardcover_token', this.token);
                return this.submit(form, this.token);
            },
            remove() {
                const form = new FormData();
                form.append('clear', 'on');
                return this.submit(form, '');
            },
            async test() {
                if (!this.canTest) return;
                var gen = ++this.gen;
                this.testing = true; this.testResult = false;
                const r = await fetch(shelfUrl('/api/account/hardcover-test'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ token: this.token })
                }).catch(() => null);
                if (gen !== this.gen) return;
                const data = r ? await r.json().catch(() => null) : null;
                if (gen !== this.gen) return;
                this.testResult = data || { ok: false, message: t('Connection failed') };
                this.testing = false;
            }
        };
    });

    // account.html — the reader's own Audiobookshelf key. Write-only: the page
    // learns whether one is saved and whether it may be used, never its value.
    Alpine.data('absAccount', function () {
        return {
            token: '', saved: false, usable: false, gen: 0,
            saving: false, testing: false, result: false, testResult: false,
            importing: false, placeholderSaved: '', placeholderEmpty: '',
            init() {
                var d = this.$el.dataset;
                this.saved = d.absSaved === '1';
                this.usable = d.absUsable === '1';
                this.placeholderSaved = d.placeholderSaved || '';
                this.placeholderEmpty = d.placeholderEmpty || '';
                // An edit makes a test in flight stale (G39), as on the Hardcover card.
                this.$watch('token', () => { this.gen++; this.testResult = false; this.testing = false; });
            },
            // Saved for another server address: kept, but not to be sent to this one.
            get moved() { return this.saved && !this.usable; },
            get placeholder() { return this.usable ? this.placeholderSaved : this.placeholderEmpty; },
            // Blank tests the saved key, so a saved key that may not be used is
            // not enough. The button and test() both read this getter (G49).
            get canTest() { return !!this.token.trim() || this.usable; },
            async submit(form, sent) {
                // A Test in flight is stale the moment Save or Remove starts (G39);
                // `gen` then marks the field as sent, and an edit bumps it again.
                this.gen++; this.testing = false;
                var gen = this.gen;
                this.saving = true; this.result = false; this.testResult = false;
                // A refusal can be plain text (a CSRF 403), not our JSON.
                const r = await fetch(shelfUrl('/api/account/audiobookshelf'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form })
                    .catch(() => null);
                const data = r ? await r.json().catch(() => null) : null;
                this.saving = false;
                // An error is about the value that was sent: drop it beside a newer one.
                if ((data && data.ok) || gen === this.gen) {
                    this.result = data || { ok: false, message: t('Request failed') };
                }
                if (data && data.ok) {
                    // Clear the field only if the reader has not edited it since.
                    if (this.token === sent) this.token = '';
                    this.saved = !!data.saved; this.usable = !!data.usable;
                    // A check still running reads the old account: drop its reply.
                    this.dropCheck();
                    // Finishes listed for the old account must not stay on the page.
                    var finished = document.getElementById('abs-finished-result');
                    if (finished) finished.replaceChildren();
                }
            },
            // Only the check's own button, so an import is never cut off.
            dropCheck() {
                var check = document.getElementById('abs-finished-check');
                if (check) htmx.trigger(check, 'htmx:abort');
            },
            // htmx:before-send inside the result region, where the import form is
            // the only sender. A check still running would replace the import's
            // result, so drop it and let none start until the import ends. Its
            // end is read from the XHR: Save and Remove take the form off the
            // page, and an event htmx sends to it then never gets here.
            importSent(ev) {
                this.importing = true;
                ev.detail.xhr.addEventListener('loadend', () => { this.importing = false; }, { once: true });
                this.dropCheck();
            },
            save() {
                if (!this.token.trim()) return;
                // The input has no name, so the field is added here.
                const form = new FormData();
                form.append('abs_token', this.token);
                return this.submit(form, this.token);
            },
            remove() {
                const form = new FormData();
                form.append('clear', 'on');
                return this.submit(form, '');
            },
            async test() {
                if (!this.canTest) return;
                var gen = ++this.gen;
                this.testing = true; this.testResult = false;
                const r = await fetch(shelfUrl('/api/account/audiobookshelf-test'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ token: this.token })
                }).catch(() => null);
                if (gen !== this.gen) return;
                const data = r ? await r.json().catch(() => null) : null;
                if (gen !== this.gen) return;
                this.testResult = data || { ok: false, message: t('Connection failed') };
                this.testing = false;
            }
        };
    });

    // account.html — the member's own notify URL (Households 2b, T12).
    // Write-only: the page learns whether one is saved, never its value.
    Alpine.data('notifyAccount', function () {
        return {
            url: '', format: 'ntfy', saved: false, gen: 0,
            saving: false, testing: false, result: false, testResult: false,
            placeholderSaved: '', placeholderEmpty: '',
            init() {
                var d = this.$el.dataset;
                this.saved = d.notifySaved === '1';
                this.format = d.notifyFormat || 'ntfy';
                this.placeholderSaved = d.placeholderSaved || '';
                this.placeholderEmpty = d.placeholderEmpty || '';
                // An edit of either input makes a test in flight stale (G39).
                this.$watch('url', () => { this.gen++; this.testResult = false; this.testing = false; });
                this.$watch('format', () => { this.gen++; this.testResult = false; this.testing = false; });
            },
            get placeholder() { return this.saved ? this.placeholderSaved : this.placeholderEmpty; },
            // Blank tests the saved URL. The template's :disabled and test()'s
            // early return read this one getter, so the two guards move together (G49).
            get canTest() { return !!this.url.trim() || this.saved; },
            async submit(form) {
                // A Test in flight is stale the moment Save or Remove starts (G39).
                // Capture `gen` after the bump: an edit during the request bumps it again.
                this.gen++; this.testing = false;
                var gen = this.gen;
                this.saving = true; this.result = false; this.testResult = false;
                // A refusal can be plain text (a CSRF 403), not our JSON.
                const r = await fetch(shelfUrl('/api/account/notify'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form })
                    .catch(() => null);
                const data = r ? await r.json().catch(() => null) : null;
                this.saving = false;
                // An error is about the inputs that were sent: drop it beside newer ones.
                if ((data && data.ok) || gen === this.gen) {
                    this.result = data || { ok: false, message: t('Request failed') };
                }
                if (data && data.ok) {
                    this.saved = !!data.saved;
                    // The server's format and the cleared field belong to the
                    // inputs that were sent, not to what the reader typed since.
                    if (gen === this.gen) { this.url = ''; this.format = data.format || this.format; }
                }
            },
            save() {
                const form = new FormData();
                form.append('notify_url', this.url);
                form.append('notify_format', this.format);
                return this.submit(form);
            },
            remove() {
                const form = new FormData();
                form.append('clear', 'on');
                return this.submit(form);
            },
            async test() {
                if (!this.canTest) return;
                var gen = ++this.gen;
                this.testing = true; this.testResult = false;
                const r = await fetch(shelfUrl('/api/account/notify-test'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ url: this.url, format: this.format })
                }).catch(() => null);
                if (gen !== this.gen) return;
                const data = r ? await r.json().catch(() => null) : null;
                if (gen !== this.gen) return;
                this.testResult = data || { ok: false, message: t('Request failed') };
                this.testing = false;
            }
        };
    });

    // home.html — the In-progress strip's one "Update progress" dialog
    // (reading journal, plan R9). Each card's Update button carries its item
    // on data-* attributes; open() copies them into flat state the form binds
    // to. The form is a plain htmx post (CSRF from csrf.js); the server answers
    // a refusal into the error slot, and a save with the card's progress line
    // out of band plus a `journal-saved` event naming the item, on which the
    // strip calls saved(). One dialog serves every card, so a reply can land
    // after the reader cancelled and opened it again, for another card or the
    // same one. Each opening has a number and each request records the one that
    // sent it; a reply whose numbers differ is stale and leaves the draft on
    // screen alone. One sender is enough: Save is disabled while a request is
    // out, which also blocks Enter, so there are never two.
    Alpine.data('journalUpdate', function () {
        return {
            itemId: '', title: '', progress: '', unit: 'percent', body: '',
            noPage: true, noMinute: true,
            opening: 0, sender: 0,
            // A unit with no progress is refused, so the unit is not sent
            // until a number is typed (a disabled control is not submitted).
            get noProgress() { return String(this.progress).trim() === '' },
            open(ev) {
                var d = ev.currentTarget.dataset;
                var units = (d.units || '').split(',');
                this.opening++;
                this.itemId = d.itemId || '';
                this.title = d.title || '';
                this.noPage = units.indexOf('page') < 0;
                this.noMinute = units.indexOf('minute') < 0;
                this.unit = units[0] || 'percent';
                this.progress = '';
                this.body = '';
                if (this.$refs.error) this.$refs.error.textContent = '';
                this.$refs.dialog.showModal();
            },
            close() {
                if (this.$refs.dialog.open) this.$refs.dialog.close();
            },
            // htmx:before-request: the form's request belongs to this opening.
            // Any other htmx control in the strip is not the dialog's.
            sending(ev) {
                if (this.$refs.dialog.contains(ev.detail.elt)) this.sender = this.opening;
            },
            // htmx:before-swap: keep a stale refusal out of the error slot. A
            // stale save still swaps, since the card's progress line comes out
            // of band in it. Set shouldSwap only: preventDefault() would make
            // htmx leave its response handler early.
            replied(ev) {
                if (ev.detail.target !== this.$refs.error || this.sender === this.opening) return;
                var trigger = ev.detail.xhr.getResponseHeader('HX-Trigger') || '';
                if (trigger.indexOf('journal-saved') < 0) ev.detail.shouldSwap = false;
            },
            // A refusal answers 200 (G145), so the busy handler in app.js counts
            // it as a success and leaves focus on <body>, where disabling Save
            // dropped it. Put it on the progress field when nothing was typed,
            // else back on Save. Focus the reader has moved stays where it is.
            // Keep the listener as `htmx:after-request` on window: htmx sends
            // that name only after `htmx:afterRequest` has finished its journey,
            // and the busy handler enables Save on that first event. Any earlier
            // and Save is still disabled, so focus() does nothing.
            refused(ev) {
                var elt = ev.detail && ev.detail.elt;
                var dialog = this.$refs.dialog;
                if (!dialog.open || !elt || !dialog.contains(elt)) return;
                // A stale reply moves no focus. Save was disabled until this
                // event, so only the busy handler, which answers a failed
                // request, can have put focus there: give it back.
                if (this.sender !== this.opening) {
                    if (document.activeElement === this.$refs.save) this.$refs.save.blur();
                    return;
                }
                if (!this.$refs.error.textContent.trim()) return;
                if (document.activeElement !== document.body) return;
                // The server refuses a note of spaces as empty, so it counts as none.
                var nothingTyped = this.noProgress && !this.body.trim();
                (nothingTyped ? this.$refs.progress : this.$refs.save).focus();
            },
            // Runs before htmx:before-swap, so it checks the opening itself.
            saved(ev) {
                var detail = ev && ev.detail ? ev.detail : {};
                if (this.sender !== this.opening) return;
                if (String(detail.itemId) === String(this.itemId)) this.close();
            }
        };
    });
});
