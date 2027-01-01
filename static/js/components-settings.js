// Registered Alpine components for settings.html (CSP-build compatible).
//
// The Alpine CSP build cannot evaluate arrow functions, template literals,
// or globals (fetch/window/document/JSON/Math/localStorage/...) in template
// attributes — any logic needing those lives here as Alpine.data components,
// and templates reference plain method/property names. Keep new template
// expressions CSP-safe: scripts/check_alpine_csp.py fails the build otherwise.
//
// Jinja-templated initial state is passed via data-* attributes on the
// component root and read in init() from this.$root.dataset.

// The fields of an answer, or why it was refused (`answerFields`, components-item.js).
// Settings asks for a role in the library or for a server admin, so the sentence names
// the account, which is true for both. The import cards read `error`.
async function settingsFields(response) {
    const d = await answerFields(response, t('Your account no longer allows this. Nothing was changed.'));
    return d.ok === false && d.message && !d.error ? { ...d, error: d.message } : d;
}

// Fetch + parse JSON, but never throw: server responses to CSRF/auth
// rejections (and unhandled 500s) are plain text/HTML, not JSON. Always
// resolves to an {ok, message} shape so callers can surface real errors
// instead of silently swallowing an uncaught exception.
async function postJSON(url, opts) {
    let r;
    try {
        r = await fetch(url, opts);
    } catch {
        return { ok: false, message: t('Network error — check your connection') };
    }
    try {
        return await settingsFields(r);
    } catch {
        return { ok: false, message: r.ok ? t('Unexpected response from server') : t('Request failed ({status})').replace('{status}', r.status) };
    }
}

// One word a sync stream reports for a row, in the reader's language. The server
// sends codes, and the row's colour tests the code; a price or a whole message
// is not a code and comes back as it came. Used by server-card.js and
// romm-settings.js too.
window.syncWord = function (code) {
    switch (code) {
    case 'added': return t('added');
    case 'updated': return t('updated');
    case 'skipped': return t('skipped');
    case 'unchanged': return t('unchanged');
    case 'created': return t('created');
    case 'adopted': return t('adopted');
    case 'in_trash': return t('in Trash');
    case 'found': return t('found');
    case 'not found': return t('not found');
    case 'no price': return t('no price');
    case 'loading': return t('loading');
    case 'covers': return t('covers');
    case 'error': return t('error');
    default: return code;
    }
};

// The wording of every "Show details" button; `open` hides them again.
function detailsToggle(open, n) {
    if (open) return t('Hide details');
    return (n === 1 ? t('Show details ({count} item)') : t('Show details ({count} items)')).replace('{count}', n);
}

// The button that was pressed is gone or was disabled for the request, and the focus
// fell to the page: give it to the first of these ids that is there.
function settingsFocus() {
    const ids = Array.prototype.slice.call(arguments);
    window.Alpine.nextTick(function () {
        if (document.activeElement && document.activeElement !== document.body) return;
        const el = ids.map(function (id) { return document.getElementById(id); })
            .find(function (one) { return one && one.offsetParent !== null && !one.disabled; });
        if (el) el.focus({ preventScroll: true });
    });
}

document.addEventListener('alpine:init', function () {

    // settings.html — tab bar (persists active tab in localStorage)
    Alpine.data('settingsTabs', function () {
        return {
            tab: 'library',
            init() {
                // A tab a principal cannot see (the Users tab for a library
                // owner) falls back to the first one the page renders.
                // Visibility is not known until the panels apply their
                // x-show, so the fallback reads the rendered tab buttons.
                var saved = null;
                try { saved = localStorage.getItem('shelf_settings_tab'); } catch (e) { saved = null; }
                var buttons = this.$root.querySelectorAll('[data-testid^="tab-"]');
                var names = Array.prototype.map.call(buttons, function (b) {
                    return b.getAttribute('data-testid').slice(4);
                });
                this.tab = (saved && names.indexOf(saved) !== -1) ? saved : (names[0] || 'library');
                this.openFromAddress(names);
                // A second link to this page changes the #id at most, so the page
                // does not load again. The browser then scrolls by itself, which
                // can leave the field under the sticky bar or on a hidden tab.
                // The very same link fires popstate alone; a new #id may fire
                // both, and opening a field twice is harmless.
                this._onAddress = () => this.openFromAddress(names);
                window.addEventListener('hashchange', this._onAddress);
                window.addEventListener('popstate', this._onAddress);
            },
            destroy() {
                window.removeEventListener('hashchange', this._onAddress);
                window.removeEventListener('popstate', this._onAddress);
            },
            // A link may name the tab (?tab=) and one field on it (#id). An
            // unknown tab leaves the open one, and a malformed #id counts as
            // no id.
            openFromAddress(names) {
                var wanted = new URLSearchParams(window.location.search).get('tab');
                if (!wanted || names.indexOf(wanted) === -1) return;
                var id = '';
                try { id = decodeURIComponent(window.location.hash.slice(1)); } catch (e) { id = ''; }
                if (id) { this.goToField(wanted, id); } else { this.setTab(wanted); }
            },
            setTab(name) {
                this.tab = name;
                // A blocked store must not stop a tab from opening.
                try { localStorage.setItem('shelf_settings_tab', name); } catch (e) { /* not remembered */ }
            },
            // Switch tab, then bring one field on it into view and focus it —
            // setTab alone keeps the old tab's scroll offset, which can leave
            // the field far below the fold. The panel's x-show has not applied
            // by $nextTick (measured: visible only a frame later), and a hidden
            // field neither scrolls nor focuses, so wait a few frames for it.
            goToField(name, id) {
                this.setTab(name);
                const reveal = (tries) => {
                    const el = document.getElementById(id);
                    if (!el) return;
                    if (!el.offsetParent && tries > 0) {
                        requestAnimationFrame(() => reveal(tries - 1));
                        return;
                    }
                    el.scrollIntoView({ block: 'center' });
                    el.focus({ preventScroll: true });
                    keep(10);
                };
                // The tab that closes may go a few frames later. The page then moves
                // up by its height and the field is far off screen: scroll again.
                const keep = (frames) => requestAnimationFrame(() => {
                    const el = document.getElementById(id);
                    if (!el || el !== document.activeElement) return;
                    const box = el.getBoundingClientRect();
                    if (box.bottom < 0 || box.top > window.innerHeight) el.scrollIntoView({ block: 'center' });
                    if (frames > 0) keep(frames - 1);
                });
                this.$nextTick(() => reveal(10));
            }
        };
    });

    // settings.html — Lending card (notification test button)
    Alpine.data('lendingPanel', function () {
        return {
            ntTesting: false, ntStatus: false,
            notifySaved: false,
            init() {
                this.notifySaved = this.$root.dataset.notifySaved === '1';
            },
            testNotify() {
                if (!this.notifySaved && !this.$refs.notifyUrl.value) return;
                this.ntTesting = true; this.ntStatus = false;
                fetch(shelfUrl('/api/settings/notify-test'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ url: this.$refs.notifyUrl.value, format: this.$refs.notifyFormat.value })
                }).then(settingsFields)
                  .then(d => { this.ntStatus = d; this.ntTesting = false; })
                  .catch(() => { this.ntStatus = { ok: false, message: t('Request failed') }; this.ntTesting = false; });
            }
        };
    });

    // settings.html — Audiobookshelf sync card
    Alpine.data('absSync', function () {
        return {
            // showAbsHelp, and the show…Help of the five cards below, are for a page drawn
            // before 0.178.0. The help boxes are <dialog>s now.
            syncing: false, result: false, absStatus: false, absTesting: false, showAbsHelp: false,
            absUrl: '', absToken: '', absSaved: false, absUrlPresent: false,
            syncCurrent: 0, syncTotal: 0, syncLastTitle: '', syncLog: [], showSyncLog: false,
            init() {
                this.absUrl = this.$root.dataset.absUrl || '';
                this.absUrlPresent = this.$root.dataset.absUrlPresent === '1';
                this.absSaved = this.$root.dataset.absSaved === '1';
            },
            // The answer to a save says what is stored now. The page load after it
            // may be stopped, and then this card is still the one on screen.
            stored(d) { this.absUrlPresent = d.url; this.absSaved = d.token; },
            get syncPct() { return Math.round(this.syncCurrent / this.syncTotal * 100) + '%'; },
            // Wording a CSP-build expression can't build: it can't call t().
            get syncLogToggle() { return this.logToggle(this.showSyncLog, this.syncLog.length); },
            logToggle: detailsToggle,
            // One source for "Test has something to send". The template's
            // :disabled and testAbs()'s early return both read this getter —
            // when the same decision lived in two places, reverting only the
            // JS copy left the button enabled and silently returning before
            // fetch(), with the render test and the Alpine lint both green
            // (G49; issue #39 diff review).
            get absTestReady() {
                return Boolean((this.absUrl || this.absUrlPresent) && (this.absToken || this.absSaved));
            },
            // Sync streams from the server's stored credentials and never reads
            // the form (sync.py's /stream reads get_setting for both and ignores
            // the request), so this asks whether a credential is *available*, not
            // what is typed. absUrl is deliberately absent: it renders '' for an
            // env-only install (G49; issue #41).
            get absSyncReady() {
                return Boolean(this.absUrlPresent && this.absSaved);
            },
            get syncLabel() {
                if (this.absSyncReady) return t('Sync Now');
                if (this.absUrl || this.absToken) return t('Save your settings to sync');
                return t('Enter URL and token to sync');
            },
            testAbs() {
                if (!this.absTestReady) return;
                this.absTesting = true; this.absStatus = false;
                fetch(shelfUrl('/api/sync/audiobookshelf/test'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ url: this.absUrl, token: this.absToken })
                }).then(settingsFields)
                  .then(d => { this.absStatus = d; this.absTesting = false; })
                  .catch(() => { this.absStatus = { ok: false, message: t('Connection failed') }; this.absTesting = false; });
            },
            startSync() {
                if (!this.absSyncReady) return;
                this.syncing = true; this.result = false; this.syncCurrent = 0; this.syncTotal = 0;
                this.syncLastTitle = ''; this.syncLog = []; this.showSyncLog = false;
                var self = this;
                var es = shelfStream(shelfUrl('/api/sync/audiobookshelf/stream'));
                es.onmessage = function (e) {
                    var d = JSON.parse(e.data);
                    if (d.type === 'progress') {
                        self.syncCurrent = d.current;
                        self.syncTotal = d.total;
                        self.syncLastTitle = d.title;
                        self.syncLog.push({i: d.current, t: d.title, s: d.status, w: syncWord(d.status)});
                    } else if (d.type === 'done') {
                        self.result = d; self.syncing = false; es.close();
                    } else if (d.type === 'error') {
                        self.result = {error: d.message}; self.syncing = false; es.close();
                    }
                };
                es.onerror = function () { self.result = {error: t('Connection lost')}; self.syncing = false; es.close(); };
            }
        };
    });

    // settings.html — Audiobookshelf library selection (nested inside absSync)
    Alpine.data('absLibraries', function () {
        return {
            libs: false, households: [], deletedIds: [], libsReq: 0, libsLoading: false, libsError: '', libsSaving: false, cleaning: false, cleanResult: false,
            excludedIds() { return this.libs.filter(l => !l.included).map(l => l.id); },
            multi() { return this.households.length > 1; },
            // A stale row (its stored target was a deleted library) shows the picker
            // even with one household left, so it can be re-pointed.
            showTarget(lib) { return lib.included && (this.multi() || lib.stale); },
            // Called from @change: the select's value is a string; ignore a blank/NaN pick.
            setHousehold(id, value) {
                var n = parseInt(value, 10);
                if (isNaN(n)) return;
                var lib = this.libs.find(l => l.id === id);
                if (lib) lib.household_id = n;
            },
            // D9: with several households the button also moves remapped copies.
            canClean() { return this.excludedIds().length > 0 || this.multi(); },
            // The `households` map is sent only when there is a choice to make.
            // The server merges it over the stored map, so a library not listed
            // here, or still on a stale "—", keeps its stored entry. An empty
            // map is never sent: the server reads {} as "clear every entry".
            selectionBody() {
                var body = {excluded: this.excludedIds()};
                if (this.multi()) {
                    var map = {};
                    this.libs.forEach(l => { if (l.household_id !== null && l.household_id !== undefined) map[l.id] = l.household_id; });
                    if (Object.keys(map).length) body.households = map;
                } else {
                    var picks = {};
                    this.libs.forEach(l => { if (l.stale && l.household_id !== null && l.household_id !== undefined) picks[l.id] = l.household_id; });
                    if (Object.keys(picks).length) body.households = picks;
                }
                return JSON.stringify(body);
            },
            // A library was added or deleted on the Libraries card. A deleted id
            // leaves the options at once (even while the first load is pending or
            // the refresh fails); rows aimed at it go stale. Then reload only if
            // the picker is already open, carrying the unsaved draft across.
            onLibrariesChanged(event) {
                var gone = event && event.detail ? event.detail.deletedId : null;
                if (gone !== null && gone !== undefined) {
                    this.deletedIds.push(gone);
                    this.households = this.households.filter(h => h.id !== gone);
                    if (this.libs !== false) {
                        this.libs.forEach(l => { if (l.household_id === gone) { l.household_id = null; l.stale = true; } });
                    }
                }
                if (this.libs !== false) this.loadLibs();
            },
            // Called from @change: the CSP build can't evaluate the nested
            // assignment x-model="lib.included" would need.
            toggleLib(id) {
                var lib = this.libs.find(l => l.id === id);
                if (lib) lib.included = !lib.included;
            },
            applyLibs(d) {
                var gone = this.deletedIds;
                var hs = (d.households || []).filter(h => gone.indexOf(h.id) === -1);
                var ids = hs.map(h => h.id);
                var old = this.libs === false ? [] : this.libs;
                this.libs = d.libraries.map(l => {
                    var prev = old.find(o => o.id === l.id);
                    l.stale = l.household_id === null;
                    if (prev) {
                        l.included = prev.included;
                        l.household_id = prev.household_id;
                        l.stale = prev.stale;
                    }
                    if (l.household_id !== null && l.household_id !== undefined && ids.indexOf(l.household_id) === -1) {
                        l.household_id = null; l.stale = true;
                    }
                    return l;
                });
                this.households = hs;
            },
            loadLibs() {
                this.libsLoading = true; this.libsError = '';
                this.libsReq += 1;
                var req = this.libsReq;
                fetch(shelfUrl('/api/sync/audiobookshelf/libraries'))
                    .then(settingsFields)
                    .then(d => {
                        if (req !== this.libsReq) return;
                        if (d.ok) { this.applyLibs(d) } else { this.libsError = d.message }
                        this.libsLoading = false;
                    })
                    .catch(() => { if (req !== this.libsReq) return; this.libsError = t('Failed to load libraries'); this.libsLoading = false });
            },
            saveLibs() {
                this.libsSaving = true;
                fetch(shelfUrl('/api/sync/audiobookshelf/libraries'), {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()}, body: this.selectionBody()})
                    .then(settingsFields)
                    .then(d => { this.libsSaving = false; if (d.ok) showToast(t('Library selection saved')); else showToast(d.message || t('Save failed'), 'error') })
                    .catch(() => { this.libsSaving = false; showToast(t('Save failed'), 'error') });
            },
            cleanup() {
                if (!confirm(t('Move to Trash the Shelf items from unchecked libraries, and the copies of each library held anywhere other than where it now syncs? Audiobookshelf itself is not touched, and you can restore them from each library\'s Trash. A later sync does not re-import an item that is in Trash: restore it first.'))) return;
                this.cleaning = true; this.cleanResult = false;
                // Persist the current selection first so the cleanup matches what's on screen.
                // A refused save stops here: cleanup would act on the old stored selection.
                fetch(shelfUrl('/api/sync/audiobookshelf/libraries'), {method: 'POST', headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()}, body: this.selectionBody()})
                    .then(async r => {
                        const answer = await settingsFields(r).catch(() => ({}));
                        return r.ok ? answer : { ok: false, message: answer.message || t('Cleanup failed') };
                    })
                    .then(saved => {
                        if (!saved.ok) { this.cleaning = false; showToast(saved.message || t('Save failed'), 'error'); return null; }
                        return fetch(shelfUrl('/api/sync/audiobookshelf/libraries/cleanup'), {method: 'POST', headers: {'X-CSRF-Token': window.csrfToken()}}).then(settingsFields);
                    })
                    .then(d => {
                        if (!d) return;
                        this.cleaning = false; this.cleanResult = d;
                        if (d.ok) showToast((d.deleted === 1 ? t('Moved {count} item to Trash') : t('Moved {count} items to Trash')).replace('{count}', d.deleted));
                        else showToast(d.message || t('Cleanup failed'), 'error');
                    })
                    .catch(() => { this.cleaning = false; showToast(t('Cleanup failed'), 'error') });
            }
        };
    });

    // settings.html — Hardcover card (test / import / export)
    Alpine.data('hardcoverPanel', function () {
        return {
            hcStatus: false, hcTesting: false, showHcHelp: false,
            hcToken: '', hcSaved: false, hcPersonal: false,
            // Wording a CSP-build expression can't build: it can't call t().
            get importButtonLabel() { return t('Import from Hardcover'); },
            get importProgressLabel() { return this.importLastTitle || t('Connecting to Hardcover...'); },
            get importLogToggle() { return this.logToggle(this.showImportLog, this.importLog.length); },
            get exportButtonLabel() { return t('Export to Hardcover'); },
            get exportLogToggle() { return this.logToggle(this.showExportLog, this.exportLog.length); },
            logToggle: detailsToggle,
            importing: false, importResult: false,
            importCurrent: 0, importTotal: 0, importLastTitle: '',
            importLog: [], showImportLog: false,
            importOverwrite: false,
            // Flat (not hcStatuses[n]) properties: the Alpine CSP build cannot
            // evaluate the bracketed assignment x-model would need.
            hcFilter1: true, hcFilter2: true, hcFilter3: true, hcFilter4: true, hcFilter5: true,
            // One derived selection drives the button and the start handler.
            get hcSelection() {
                var flags = { 1: this.hcFilter1, 2: this.hcFilter2, 3: this.hcFilter3, 4: this.hcFilter4, 5: this.hcFilter5 };
                return Object.entries(flags).filter(e => e[1]).map(e => e[0]).join(',');
            },
            get hcNoStatus() { return this.hcSelection === ''; },
            exporting: false, exportResult: false,
            exportCurrent: 0, exportTotal: 0, exportLastTitle: '',
            exportLog: [], showExportLog: false,
            exportOwnedOnly: true,
            init() {
                // Two tokens (Households 2b, D14). hcSaved: the instance
                // (metadata) token, which gates Test on the server admin's form.
                // hcPersonal: the caller's own effective token, which gates
                // import and export — they run on the caller's own account.
                this.hcSaved = this.$root.dataset.hcSaved === '1';
                this.hcPersonal = this.$root.dataset.hcPersonal === '1';
                // On /account the token form sits above this panel: a save or
                // Remove there changes the effective token without a reload.
                window.addEventListener('hc-effective-changed', (e) => { this.hcPersonal = !!e.detail; });
            },
            get importPct() { return Math.round(this.importCurrent / this.importTotal * 100) + '%'; },
            get exportPct() { return Math.round(this.exportCurrent / this.exportTotal * 100) + '%'; },
            testHc() {
                if (!this.hcToken && !this.hcSaved) return;
                this.hcTesting = true; this.hcStatus = false;
                fetch(shelfUrl('/api/hardcover/test'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ token: this.hcToken })
                }).then(settingsFields)
                  .then(d => { this.hcStatus = d; this.hcTesting = false; })
                  .catch(() => { this.hcStatus = { ok: false, message: t('Connection failed') }; this.hcTesting = false; });
            },
            startExport() {
                if (!this.hcPersonal) return;
                this.exporting = true; this.exportResult = false;
                this.exportCurrent = 0; this.exportTotal = 0;
                this.exportLastTitle = ''; this.exportLog = []; this.showExportLog = false;
                var url = shelfUrl('/api/hardcover/export/stream?owned=' + (this.exportOwnedOnly ? '1' : ''));
                var self = this;
                var es = shelfStream(url);
                es.onmessage = function (e) {
                    var d = JSON.parse(e.data);
                    if (d.type === 'progress') {
                        self.exportCurrent = d.current;
                        self.exportTotal = d.total;
                        self.exportLastTitle = d.title;
                        self.exportLog.push({i: d.current, t: d.title, s: d.status, w: syncWord(d.status)});
                    } else if (d.type === 'done') {
                        self.exportResult = d; self.exporting = false; es.close();
                    } else if (d.type === 'error') {
                        self.exportResult = {error: d.message}; self.exporting = false; es.close();
                    } else if (d.type === 'session_ended') {
                        es.close(); window.location.href = shelfUrl('/login');
                    }
                };
                es.onerror = function () { self.exportResult = {error: t('Connection lost')}; self.exporting = false; es.close(); };
            },
            startImport() {
                if (!this.hcPersonal) return;
                if (this.hcNoStatus) return;
                this.importing = true; this.importResult = false;
                this.importCurrent = 0; this.importTotal = 0;
                this.importLastTitle = ''; this.importLog = []; this.showImportLog = false;
                var url = shelfUrl('/api/hardcover/import/stream?statuses=' + this.hcSelection + '&overwrite=' + this.importOverwrite);
                var self = this;
                var es = shelfStream(url);
                es.onmessage = function (e) {
                    var d = JSON.parse(e.data);
                    if (d.type === 'progress') {
                        self.importCurrent = d.current;
                        self.importTotal = d.total;
                        self.importLastTitle = d.title;
                        if (d.current > 0) {
                            // Books and covers are counted apart, so `current` repeats; the key may not.
                            self.importLog.push({i: self.importLog.length + 1, t: d.title, s: d.status, w: syncWord(d.status)});
                        }
                    } else if (d.type === 'done') {
                        self.importResult = d; self.importing = false; es.close();
                    } else if (d.type === 'error') {
                        self.importResult = {error: d.message}; self.importing = false; es.close();
                    } else if (d.type === 'session_ended') {
                        es.close(); window.location.href = shelfUrl('/login');
                    }
                };
                es.onerror = function () { self.importResult = {error: t('Connection lost')}; self.importing = false; es.close(); };
            }
        };
    });

    // settings.html — Collection Valuation card (ISBNdb)
    Alpine.data('valuationPanel', function () {
        return {
            valuating: false, valResult: false, keyStatus: false, testing: false, showHelp: false,
            apiKey: '', apiKeySaved: false,
            valCurrent: 0, valTotal: 0, valLastTitle: '', valLog: [], showValLog: false,
            // Wording a CSP-build expression can't build: it can't call t().
            get valuateButtonLabel() { return (this.apiKey || this.apiKeySaved) ? t('Valuate Collection') : t('Enter API key to valuate'); },
            get valLogToggle() { return this.logToggle(this.showValLog, this.valLog.length); },
            logToggle: detailsToggle,
            init() {
                // A library owner without the server-admin flag cannot see the
                // key, so the page cannot tell them whether one is saved. The
                // run stream answers a missing key itself.
                this.apiKeySaved = this.$root.dataset.apiKeySaved === '1' || this.$root.dataset.canManageKey === '0';
            },
            get valPct() { return Math.round(this.valCurrent / this.valTotal * 100) + '%'; },
            testKey() {
                if (!this.apiKey && !this.apiKeySaved) return;
                this.testing = true; this.keyStatus = false;
                fetch(shelfUrl('/api/valuate/test-key'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ key: this.apiKey })
                }).then(settingsFields)
                  .then(d => { this.keyStatus = d; this.testing = false; })
                  .catch(() => { this.keyStatus = { ok: false, message: t('Connection failed') }; this.testing = false; });
            },
            startValuation() {
                this.valuating = true; this.valResult = false; this.valCurrent = 0; this.valTotal = 0;
                this.valLastTitle = ''; this.valLog = []; this.showValLog = false;
                var self = this;
                var es = shelfStream(shelfUrl('/api/valuate/stream'));
                es.onmessage = function (e) {
                    var d = JSON.parse(e.data);
                    if (d.type === 'progress') {
                        self.valCurrent = d.current; self.valTotal = d.total;
                        self.valLastTitle = d.title;
                        self.valLog.push({i: d.current, t: d.title, s: d.status, w: syncWord(d.status), p: !!d.priced});
                    } else if (d.type === 'done') {
                        self.valResult = d; self.valuating = false; es.close();
                    } else if (d.type === 'error') {
                        self.valResult = {message: d.message}; self.valuating = false; es.close();
                    }
                };
                es.onerror = function () { self.valResult = {message: t('Connection lost')}; self.valuating = false; es.close(); };
            }
        };
    });

    // settings.html — Google Books card (optional credential)
    Alpine.data('googleBooksPanel', function () {
        return {
            googleBooksStatus: false, googleBooksTesting: false,
            showGoogleBooksHelp: false,
            googleBooksKey: '', googleBooksSaved: false,
            init() {
                this.googleBooksSaved = this.$root.dataset.googleBooksSaved === '1';
            },
            testGoogleBooks() {
                if (!this.googleBooksKey && !this.googleBooksSaved) return;
                this.googleBooksTesting = true; this.googleBooksStatus = false;
                fetch(shelfUrl('/api/settings/google-books/test'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ api_key: this.googleBooksKey })
                }).then(settingsFields)
                  .then(d => { this.googleBooksStatus = d; this.googleBooksTesting = false; })
                  .catch(() => { this.googleBooksStatus = { ok: false, message: t('Connection failed') }; this.googleBooksTesting = false; });
            }
        };
    });

    // settings.html — TMDb card (test key button)
    Alpine.data('tmdbPanel', function () {
        return {
            tmdbStatus: false, tmdbTesting: false, showTmdbHelp: false,
            tmdbKey: '', tmdbSaved: false,
            init() {
                this.tmdbSaved = this.$root.dataset.tmdbSaved === '1';
            },
            testTmdb() {
                if (!this.tmdbKey && !this.tmdbSaved) return;
                this.tmdbTesting = true; this.tmdbStatus = false;
                fetch(shelfUrl('/api/tmdb/test-key'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ key: this.tmdbKey })
                }).then(settingsFields)
                  .then(d => { this.tmdbStatus = d; this.tmdbTesting = false; })
                  .catch(() => { this.tmdbStatus = { ok: false, message: t('Connection failed') }; this.tmdbTesting = false; });
            }
        };
    });

    // settings.html — IGDB card (test credentials button)
    Alpine.data('igdbPanel', function () {
        return {
            igdbStatus: false, igdbTesting: false, showIgdbHelp: false,
            igdbId: '', igdbSecret: '', igdbSaved: false,
            init() {
                this.igdbSaved = this.$root.dataset.igdbSaved === '1';
            },
            testIgdb() {
                if ((!this.igdbId || !this.igdbSecret) && !this.igdbSaved) return;
                this.igdbTesting = true; this.igdbStatus = false;
                fetch(shelfUrl('/api/igdb/test-key'), {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken() },
                    body: JSON.stringify({ client_id: this.igdbId, client_secret: this.igdbSecret })
                }).then(settingsFields)
                  .then(d => { this.igdbStatus = d; this.igdbTesting = false; })
                  .catch(() => { this.igdbStatus = { ok: false, message: t('Connection failed') }; this.igdbTesting = false; });
            }
        };
    });

    // settings.html — Maintenance card (cover retry + synopsis backfill)
    Alpine.data('maintenancePanel', function () {
        return {
            retrying: false, retryResult: false,
            retryCurrent: 0, retryTotal: 0, retryLastTitle: '', retryLog: [], showRetryLog: false,
            // The log toggles' wording; a CSP-build expression can't call t().
            get retryLogToggle() { return this.logToggle(this.showRetryLog, this.retryLog.length); },
            get synLogToggle() { return this.logToggle(this.showSynLog, this.synLog.length); },
            logToggle: detailsToggle,
            synFetching: false, synResult: false,
            synCurrent: 0, synTotal: 0, synLastTitle: '', synLog: [], showSynLog: false,
            get retryPct() { return Math.round(this.retryCurrent / this.retryTotal * 100) + '%'; },
            get synPct() { return Math.round(this.synCurrent / this.synTotal * 100) + '%'; },
            startRetry() {
                this.retrying = true; this.retryResult = false; this.retryCurrent = 0; this.retryTotal = 0;
                this.retryLastTitle = ''; this.retryLog = []; this.showRetryLog = false;
                var self = this;
                var es = shelfStream(shelfUrl('/api/covers/bulk-retry/stream'));
                es.onmessage = function (e) {
                    var d = JSON.parse(e.data);
                    if (d.type === 'progress') {
                        self.retryCurrent = d.current; self.retryTotal = d.total;
                        self.retryLastTitle = d.title;
                        self.retryLog.push({i: d.current, t: d.title, s: d.status, w: syncWord(d.status)});
                    } else if (d.type === 'done') {
                        self.retryResult = d; self.retrying = false; es.close();
                    } else if (d.type === 'error') {
                        self.retryResult = {error: d.message}; self.retrying = false; es.close();
                    }
                };
                es.onerror = function () { self.retryResult = {error: t('Connection lost')}; self.retrying = false; es.close(); };
            },
            startSynopses() {
                this.synFetching = true; this.synResult = false; this.synCurrent = 0; this.synTotal = 0;
                this.synLastTitle = ''; this.synLog = []; this.showSynLog = false;
                var self = this;
                var es = shelfStream(shelfUrl('/api/synopses/backfill/stream'));
                es.onmessage = function (e) {
                    var d = JSON.parse(e.data);
                    if (d.type === 'progress') {
                        self.synCurrent = d.current; self.synTotal = d.total;
                        self.synLastTitle = d.title;
                        self.synLog.push({i: d.current, t: d.title, s: d.status, w: syncWord(d.status)});
                    } else if (d.type === 'done') {
                        self.synResult = d; self.synFetching = false; es.close();
                    } else if (d.type === 'error') {
                        self.synResult = {error: d.message}; self.synFetching = false; es.close();
                    }
                };
                es.onerror = function () { self.synResult = {error: t('Connection lost')}; self.synFetching = false; es.close(); };
            }
        };
    });

    // settings.html — Maintenance card: series lookup
    Alpine.data('seriesBackfillPanel', function () {
        return {
            running: false, current: 0, total: 0, lastTitle: '', log: [], showLog: false,
            message: '', failed: false, found: 0, source: null,
            get progress() { return this.current + ' / ' + this.total; },
            get logToggle() {
                if (this.showLog) return t('Hide details');
                var n = this.log.length;
                return n === 1 ? t('Show details (1 item)') : t('Show details ({count} items)').replace('{count}', n);
            },
            // The server sends English codes; an unknown one shows as it came.
            word(status) {
                return {'found': t('found'), 'no series': t('no series'),
                        'skipped': t('skipped'), 'error': t('error')}[status] || status;
            },
            finish(message, failed) {
                // Read before Stop is hidden: hiding it drops the focus.
                var hadFocus = document.activeElement === this.$refs.stop;
                this.source.close();
                this.message = message; this.failed = failed; this.running = false;
                if (hadFocus) this.focusStart();
            },
            // After the update: until then the first button is still disabled.
            focusStart() { this.$nextTick(() => this.$refs.start.focus()); },
            stop() {
                this.finish(t('Stopped. Books with a new series: {found}.').replace('{found}', this.found), false);
                this.focusStart();  // some browsers do not focus a clicked button
            },
            start() {
                this.running = true; this.current = 0; this.total = 0; this.lastTitle = ''; this.found = 0;
                this.log = []; this.showLog = false; this.message = ''; this.failed = false;
                var self = this;
                this.source = shelfStream(shelfUrl('/api/hardcover/series-backfill/stream'));
                this.source.onmessage = function (e) {
                    var d = JSON.parse(e.data);
                    if (d.type === 'progress') {
                        self.current = d.current; self.total = d.total; self.lastTitle = d.title;
                        if (d.status === 'found') self.found += 1;
                        self.log.push({i: d.current, t: d.title, s: self.word(d.status), found: d.status === 'found'});
                    } else if (d.type === 'done') {
                        var text = (d.total === 1 ? t('Series added to {found} of 1 book.')
                            : t('Series added to {found} of {total} books.'))
                            .replace('{found}', d.success).replace('{total}', d.total);
                        if (d.failed) text += ' ' + (d.failed === 1 ? t('1 could not be checked.')
                            : t('{count} could not be checked.').replace('{count}', d.failed));
                        self.finish(text, false);
                    } else if (d.type === 'error') {
                        self.finish(d.message, true);
                    }
                };
                this.source.onerror = function () {
                    var text = t('Connection lost');
                    // A run that was cut after it began also says how far it got.
                    if (self.current > 0) text += '. ' + t('Books with a new series: {found}.').replace('{found}', self.found);
                    self.finish(text, true);
                };
            }
        };
    });

    // settings.html — CSV import card
    Alpine.data('csvImportPanel', function () {
        return {
            importResult: false, importing: false,
            doImport(e) {
                this.importing = true; this.importResult = false;
                fetch(shelfUrl('/api/import/csv'), { method: 'POST', body: new FormData(e.target), headers: window.withReadingAs({ 'X-CSRF-Token': window.csrfToken() }) })
                    .then(settingsFields)
                    .then(d => { this.importResult = d; this.importing = false; })
                    .catch(() => { this.importResult = { error: t('Import failed') }; this.importing = false; });
            }
        };
    });

    // settings.html — Portable archive import card.
    //
    // Two steps: preview (POST /api/import/archive/plan, writes nothing) then
    // confirm (POST /api/import/archive/apply). Selection state is flat
    // booleans — the Alpine CSP build silently drops a nested/bracketed
    // x-model — and every count or label the card shows is computed here
    // rather than in a template expression.
    Alpine.data('archivePanel', function () {
        return {
            step: 1,                    // 1 choose · 2 review plan · 3 report
            planning: false,
            importing: false,
            plan: false,
            planMode: 'skip',
            uploadId: '',
            sourceLibrary: '',
            readingAs: '',              // the reader's name while reading as (T10)
            errorMessage: '',
            importResult: false,
            deselectedLines: [],
            selCreates: true,
            selUpdates: true,
            selCovers: true,
            selReplaceCovers: false,
            selReadingLog: true,
            selCheckouts: true,
            selValuation: true,

            resetSelection() {
                this.selCreates = true;
                this.selUpdates = true;
                this.selCovers = true;
                this.selReplaceCovers = false;   // overwriting a cover is always opt-in
                this.selReadingLog = true;
                this.selCheckouts = true;
                this.selValuation = true;
            },

            doPlan(e) {
                var self = this;
                this.planning = true;
                this.errorMessage = '';
                this.importResult = false;
                this.sourceLibrary = '';
                this.readingAs = '';
                fetch(shelfUrl('/api/import/archive/plan'), {
                    method: 'POST',
                    body: new FormData(e.target),
                    headers: window.withReadingAs({ 'X-CSRF-Token': window.csrfToken() })
                })
                    .then(settingsFields)
                    .then(function (d) {
                        self.planning = false;
                        if (d.error) { self.errorMessage = d.error; return; }
                        self.plan = d.plan;
                        self.planMode = d.plan.mode;
                        self.uploadId = d.upload_id;
                        self.sourceLibrary = d.source_library || '';
                        self.readingAs = d.reading_as || '';
                        self.resetSelection();
                        self.step = 2;
                    })
                    .catch(function () {
                        self.planning = false;
                        self.errorMessage = t('Preview failed');
                    });
            },

            doApply() {
                var self = this;
                this.importing = true;
                this.errorMessage = '';
                var body = new FormData();
                body.append('upload_id', this.uploadId);
                body.append('mode', this.planMode);
                body.append('include_creates', this.selCreates ? 'true' : 'false');
                body.append('include_updates', this.selUpdates ? 'true' : 'false');
                body.append('covers', this.selCovers ? 'true' : 'false');
                body.append('replace_covers', this.selReplaceCovers ? 'true' : 'false');
                body.append('reading_log', this.selReadingLog ? 'true' : 'false');
                body.append('checkouts', this.selCheckouts ? 'true' : 'false');
                body.append('valuation_history', this.selValuation ? 'true' : 'false');
                fetch(shelfUrl('/api/import/archive/apply'), {
                    method: 'POST',
                    body: body,
                    headers: window.withReadingAs({ 'X-CSRF-Token': window.csrfToken() })
                })
                    .then(settingsFields)
                    .then(function (d) {
                        self.importing = false;
                        self.importResult = d;
                        self.deselectedLines = self.buildDeselectedLines(d);
                        self.step = 3;
                    })
                    .catch(function () {
                        self.importing = false;
                        self.importResult = { error: t('Import failed') };
                        self.deselectedLines = [];
                        self.step = 3;
                    });
            },

            startOver() {
                // No server call: the staged upload is collected by the TTL
                // sweep the next plan/apply request runs.
                this.step = 1;
                this.plan = false;
                this.uploadId = '';
                this.sourceLibrary = '';
                this.readingAs = '';
                this.importResult = false;
                this.deselectedLines = [];
                this.errorMessage = '';
                this.resetSelection();
            },

            // Both forms come in through t(), so extraction sees them; Italian
            // splits singular from plural where English does.
            plural(n, one, many) {
                return (n === 1 ? one : many).replace('{count}', n);
            },

            importCount() {
                if (!this.plan) { return 0; }
                var n = 0;
                if (this.selCreates) {
                    n += this.plan.summary.create;
                    // A restore is gated by the same "new items" toggle as a
                    // create — || 0 so a response from before `restore`
                    // existed still counts correctly.
                    n += this.plan.summary.restore || 0;
                }
                if (this.selUpdates && this.planMode === 'update') { n += this.plan.summary.update; }
                return n;
            },

            importLabel() {
                return this.plural(this.importCount(), t('Import {count} item'), t('Import {count} items'));
            },

            showCreatesCheckbox() {
                if (!this.plan) { return false; }
                var s = this.plan.summary;
                return s.create > 0 || (s.restore || 0) > 0;
            },

            // "3 new items", "3 new items, 1 restored from Trash", or
            // "1 restored from Trash" — the label for showCreatesCheckbox().
            createsLabel() {
                if (!this.plan) { return ''; }
                var s = this.plan.summary;
                var parts = [];
                if (s.create > 0) { parts.push(this.plural(s.create, t('{count} new item'), t('{count} new items'))); }
                if (s.restore) { parts.push(t('{count} restored from Trash').replace('{count}', s.restore)); }
                return parts.join(', ');
            },

            // Matches the import leaves as they are. An item it could not pair is
            // a skip too, and is not one of them.
            heldCount() {
                if (!this.plan) { return 0; }
                var s = this.plan.summary;
                return s.skip - (s.set_aside_count || 0);
            },

            heldNote() {
                return this.plural(this.heldCount(), t('{count} item already in your library is skipped either way.'),
                                   t('{count} items already in your library are skipped either way.'));
            },

            // The server names the first 20 only; `source` is the preview's summary or the report.
            moreErrors(source) {
                var more = source && source.errors ? (source.error_count || 0) - source.errors.length : 0;
                return more > 0 ? t('and {count} more').replace('{count}', more) : '';
            },

            verdictSentence() {
                if (!this.plan) { return ''; }
                var s = this.plan.summary;
                var newPart = t('{count} new').replace('{count}', s.create);
                if (s.create_in_trash) { newPart += ' (' + t('{count} into Trash').replace('{count}', s.create_in_trash) + ')'; }
                var parts = [newPart];
                if (this.heldCount() > 0) { parts.push(t('{count} already in your library (skipped)').replace('{count}', this.heldCount())); }
                if (s.update) { parts.push(t('{count} to update').replace('{count}', s.update)); }
                if (s.restore) { parts.push(t('{count} to restore from Trash').replace('{count}', s.restore)); }
                if (s.set_aside_count) { parts.push(t('{count} not imported').replace('{count}', s.set_aside_count)); }
                return parts.join(', ');
            },

            basisNote() {
                if (!this.plan) { return ''; }
                var b = this.plan.summary.by_basis || {};
                var parts = [];
                if (b.title_authors) { parts.push(t('{count} matched by title/author').replace('{count}', b.title_authors)); }
                if (b.isbn) { parts.push(t('{count} by ISBN').replace('{count}', b.isbn)); }
                if (b.upc) { parts.push(t('{count} by UPC').replace('{count}', b.upc)); }
                return parts.length ? parts.join(', ') : '';
            },

            payloadNote() {
                if (!this.plan) { return ''; }
                var s = this.plan.summary;
                var wc = s.would_create || {};
                var parts = [];
                if (s.covers_install) { parts.push(this.plural(s.covers_install, t('{count} cover'), t('{count} covers'))); }
                if ((wc.series || []).length) { parts.push(t('{count} new series').replace('{count}', wc.series.length)); }
                if ((wc.locations || []).length) { parts.push(this.plural(wc.locations.length, t('{count} new location'), t('{count} new locations'))); }
                if ((wc.tags || []).length) { parts.push(this.plural(wc.tags.length, t('{count} new tag'), t('{count} new tags'))); }
                if ((wc.borrowers || []).length) { parts.push(this.plural(wc.borrowers.length, t('{count} new borrower'), t('{count} new borrowers'))); }
                if (s.reading_log) { parts.push(this.plural(s.reading_log, t('{count} read'), t('{count} reads'))); }
                if (s.checkouts) { parts.push(this.plural(s.checkouts, t('{count} loan'), t('{count} loans'))); }
                return parts.length ? t('Plus {list}.').replace('{list}', parts.join(', ')) : '';
            },

            // Games skipped for an unknown platform, and platforms the import
            // would register. The created list follows the same toggles as
            // importCount(): `create` needs "new items", `update` needs
            // "update" mode plus its toggle.
            platformsNote() {
                if (!this.plan) { return ''; }
                var s = this.plan.summary;
                var refused = s.platforms_refused || [];
                var pc = s.platforms_create || {};
                var created = [];
                if (this.selCreates) { created = created.concat(pc.create || []); }
                if (this.selUpdates && this.planMode === 'update') { created = created.concat(pc.update || []); }
                created = created.filter(function (slug, i) { return created.indexOf(slug) === i; }).sort();
                var parts = [];
                if (refused.length) {
                    parts.push(t('These games are skipped because this server lacks their platform — a server admin must add it: {list}.').replace('{list}', refused.join(', ')));
                }
                if (created.length) {
                    parts.push(t('New game platforms: {list}.').replace('{list}', created.join(', ')));
                }
                return parts.join(' ');
            },

            replaceCoversNote() {
                if (!this.plan) { return ''; }
                var n = this.plan.summary.covers_replace;
                return n ? this.plural(n, t('Replace {count} existing cover'), t('Replace {count} existing covers')) : t('Replace existing covers');
            },

            valuationNote() {
                if (!this.plan) { return ''; }
                var v = this.plan.summary.valuation_history || {};
                if (!v.rows) { return ''; }
                if (!v.mergeable) {
                    return this.plural(v.rows,
                        t('{count} valuation-history row (not mergeable — this library already has valuation history)'),
                        t('{count} valuation-history rows (not mergeable — this library already has valuation history)'));
                }
                return this.plural(v.rows, t('{count} valuation-history row'), t('{count} valuation-history rows'));
            },

            buildDeselectedLines(report) {
                var d = report && report.deselected;
                if (!d) { return []; }
                var lines = [];
                if (d.creates) { lines.push(this.plural(d.creates, t('{count} new item not imported (deselected)'), t('{count} new items not imported (deselected)'))); }
                if (d.updates) { lines.push(this.plural(d.updates, t('{count} item not updated (deselected)'), t('{count} items not updated (deselected)'))); }
                if (d.covers) { lines.push(this.plural(d.covers, t('{count} cover not installed (deselected)'), t('{count} covers not installed (deselected)'))); }
                if (d.reading_log) { lines.push(this.plural(d.reading_log, t('{count} read not imported (deselected)'), t('{count} reads not imported (deselected)'))); }
                if (d.checkouts) { lines.push(this.plural(d.checkouts, t('Loans: {count} row not imported (deselected)'), t('Loans: {count} rows not imported (deselected)'))); }
                if (d.valuation_history) { lines.push(this.plural(d.valuation_history, t('Valuation history: {count} row not imported (deselected)'), t('Valuation history: {count} rows not imported (deselected)'))); }
                return lines;
            },

            driftedNote() {
                var n = this.importResult && this.importResult.drifted;
                return n ? this.plural(n, t('{count} item changed between the preview and the import, and was left alone.'),
                    t('{count} items changed between the preview and the import, and were left alone.')) : '';
            }
        };
    });

    // settings.html — Sharing card (copy-link buttons)
    Alpine.data('sharePanel', function () {
        return {
            copied: false,
            copyLink(token, id) {
                var self = this;
                self.copied = false;
                window.copyLink(location.origin + shelfUrl('/share/' + token)).then(function (copied) {
                    if (!copied) return;
                    self.copied = id;
                    clearTimeout(self.timer);
                    self.timer = setTimeout(function () { self.copied = false; }, 1500);
                });
            }
        };
    });

    // settings.html — Backup & Restore card
    Alpine.data('backupRestore', function () {
        return {
            // `restored` stays true until the page is loaded again: the session
            // ended with the restore, and a second try would only replace the
            // name of the saved copy with "Restore failed".
            restoreResult: false, restoring: false, restored: false,
            doRestore(e) {
                if (this.restoring || this.restored) return;
                this.restoring = true; this.restoreResult = false;
                fetch(shelfUrl('/api/settings/restore'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: new FormData(e.target) })
                    .then(settingsFields)
                    .then(d => { this.restoreResult = d; this.restored = d.ok === true; this.restoring = false; })
                    .catch(() => { this.restoreResult = { error: t('Restore failed') }; this.restoring = false; });
            }
        };
    });

    // settings.html — Users tab (user management)
    Alpine.data('usersPanel', function () {
        return {
            users: [],
            // Flat (not nested) properties: the Alpine CSP build cannot evaluate
            // the assignment x-model needs for a nested path like "newUser.username".
            newUsername: '',
            newDisplayName: '',
            newPassword: '',
            newRole: 'viewer',
            newHousehold: '',
            libraries: [],
            addResult: false,
            adding: false,
            roleLabel(role) {
                return this.$root.dataset['label' + role.charAt(0).toUpperCase() + role.slice(1)] || role;
            },
            async load() {
                await Promise.all([this.loadUsers(), this.loadLibraries()]);
            },
            async loadLibraries() {
                const active = this.$root.dataset.activeLibrary;
                const d = await postJSON(shelfUrl('/api/libraries'), {});
                if (!Array.isArray(d)) return;
                this.libraries = d;
                const known = d.some(function (l) { return String(l.id) === active; });
                this.newHousehold = known ? active : (d.length ? String(d[0].id) : '');
            },
            async loadUsers() {
                const d = await postJSON(shelfUrl('/api/users'), {});
                if (Array.isArray(d)) this.users = d;
                else console.error('Failed to load users:', d.message);
            },
            async addUser() {
                if (this.adding) return;
                this.adding = true;
                try { await this.sendUser(); } finally { this.adding = false; }
            },
            async sendUser() {
                this.addResult = false;
                const form = new FormData();
                form.append('username', this.newUsername);
                form.append('display_name', this.newDisplayName);
                form.append('password', this.newPassword);
                form.append('role', this.newRole);
                form.append('household_id', this.newHousehold);
                const d = await postJSON(shelfUrl('/api/users'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                this.addResult = d;
                if (d.ok) {
                    this.newUsername = '';
                    this.newDisplayName = '';
                    this.newPassword = '';
                    this.newRole = 'viewer';
                    await this.loadUsers();
                }
            },
            async toggleServerAdmin(id, on) {
                const form = new FormData();
                form.append('server_admin', on ? '1' : '0');
                const d = await postJSON(shelfUrl('/api/users/' + id + '/server-admin'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                // Dropping your own flag: this page was rendered for a server
                // admin. Reload it — the Settings gate shows the owner view, or
                // sends a non-owner to Browse.
                if (d.reload) { window.location.reload(); return; }
                if (!d.ok) alert(d.message);
                await this.loadUsers();
            },
            async resetPassword(id) {
                const pw = prompt(t('Enter new password (min 8 characters):'));
                if (!pw) return;
                const form = new FormData();
                form.append('password', pw);
                const d = await postJSON(shelfUrl('/api/users/' + id + '/password'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                alert(d.message);
            },
            async deleteUser(id, name) {
                if (!confirm(t('Delete user {name}?').replace('{name}', function () { return name; }))) return;
                const d = await postJSON(shelfUrl('/api/users/' + id), { method: 'DELETE', headers: { 'X-CSRF-Token': window.csrfToken() } });
                if (d.reload) { window.location.reload(); return; }
                if (!d.ok) { alert(d.message); return; }
                await this.loadUsers();
                showToast(t('User deleted'), 'success');
                settingsFocus('users-heading');
            }
        };
    });

    // fragments/settings/libraries.html — the server admin's Libraries card.
    // The raw owner-invite token lives only in `token`, from the create
    // response; the link is built here with the base path (G58).
    Alpine.data('librariesPanel', function () {
        return {
            libraries: [],
            newName: '',
            error: '',
            token: '',
            inviteId: null,
            inviteFor: '',
            busy: false,
            copied: false,
            get hasInvite() { return !!this.token; },
            get inviteHeading() {
                const name = this.inviteFor;
                return t('Owner invite link for {name}. Copy it now: it is not shown again.').replace('{name}', function () { return name; });
            },
            get link() { return this.token ? location.origin + shelfUrl('/join/' + this.token) : ''; },
            memberCount(n) { return (n === 1 ? t('{count} member') : t('{count} members')).replace('{count}', n); },
            ownerCount(n) { return (n === 1 ? t('{count} owner') : t('{count} owners')).replace('{count}', n); },
            async load() {
                const d = await postJSON(shelfUrl('/api/libraries'), {});
                if (Array.isArray(d)) this.libraries = d;
                else this.error = d.message || '';
            },
            async create() {
                if (this.busy) return;
                this.error = '';
                this.busy = true;
                try {
                    const form = new FormData();
                    form.append('name', this.newName);
                    const d = await postJSON(shelfUrl('/api/libraries'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                    if (!d.ok) { this.error = d.message || ''; return; }
                    this.token = d.invite.token;
                    this.inviteId = d.library ? d.library.id : null;
                    this.inviteFor = d.library ? d.library.name : this.newName;
                    this.copied = false;
                    this.newName = '';
                    window.shelfAnnounce(this.inviteHeading);
                    await this.load();
                    // usersPanel's Add User library list listens for this
                    // (`@shelf-libraries-changed.window` in users.html).
                    window.dispatchEvent(new CustomEvent('shelf-libraries-changed'));
                } finally {
                    this.busy = false;
                }
            },
            async reissue(id, name) {
                if (this.busy) return;
                this.error = '';
                this.busy = true;
                try {
                    const d = await postJSON(shelfUrl('/api/libraries/' + id + '/owner-invite'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() } });
                    if (!d.ok) { this.error = d.message || t('Library not found'); return; }
                    this.token = d.invite.token;
                    this.inviteId = d.library.id;
                    this.inviteFor = d.library.name;
                    this.copied = false;
                    window.shelfAnnounce(this.inviteHeading);
                } finally {
                    this.busy = false;
                    settingsFocus('library-reissue-' + id, 'libraries-heading');
                }
            },
            async remove(id, name) {
                if (this.busy) return;
                if (!confirm(t('Delete the library {name}? This cannot be undone.').replace('{name}', function () { return name; }))) return;
                this.error = '';
                this.busy = true;
                try {
                    const d = await postJSON(shelfUrl('/api/libraries/' + id + '/delete'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() } });
                    if (!d.ok) { this.error = d.message || t('Library not found'); return; }
                    if (this.inviteId === id) { this.token = ''; this.inviteId = null; this.inviteFor = ''; }
                    await this.load();
                    window.dispatchEvent(new CustomEvent('shelf-libraries-changed', { detail: { deletedId: id } }));
                    showToast(t('Library deleted'), 'success');
                } finally {
                    this.busy = false;
                    settingsFocus('library-delete-' + id, 'libraries-heading');
                }
            },
            copy() {
                const self = this;
                const link = self.link;
                if (!link) return;
                self.copied = false;
                copyLink(link).then(function (copied) {
                    if (!copied || self.link !== link) return;  // another link is shown by now
                    self.copied = true;
                    clearTimeout(self.timer);
                    self.timer = setTimeout(function () { self.copied = false; }, 1500);
                });
            }
        };
    });

    // account.html — the API tokens section. The list loads as the page does.
    // The raw token lives only in `created`, from the create response.
    // api_tokens stamps are SQLite datetime('now'): UTC, no zone marker.
    // Shown in the reader's own time, since "last used" is read by the hour.
    function tokenTime(stamp) {
        if (!stamp) return t('Never');
        const d = new Date(stamp.replace(' ', 'T') + 'Z');
        if (isNaN(d)) return stamp;
        return d.toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' });
    }

    Alpine.data('apiTokensPanel', function () {
        return {
            tokens: [], loaded: false,
            when: tokenTime,
            newName: '', canWrite: false, creating: false,
            created: false, copied: false, result: false,
            get copyLabel() { return this.copied ? t('Copied') : t('Copy'); },
            init() { this.load(); },
            async load() {
                const self = this;
                const d = await postJSON(shelfUrl('/api/tokens'), {});
                if (d.ok) self.tokens = d.tokens;
                else self.result = d;
                self.loaded = true;
            },
            async create() {
                const self = this;
                if (self.creating || !self.newName.trim()) return;
                self.creating = true; self.result = false; self.created = false; self.copied = false;
                const form = new FormData();
                form.append('name', self.newName.trim());
                if (self.canWrite) form.append('can_write', '1');
                const d = await postJSON(shelfUrl('/api/tokens'), { method: 'POST', headers: { 'X-CSRF-Token': window.csrfToken() }, body: form });
                self.creating = false;
                // The press took the focus with it: Create is disabled while it works.
                if (!d.ok) { self.result = d; self.focusNext('newName'); return; }
                self.created = d;
                self.newName = '';
                self.canWrite = false;
                self.focusNext('copyButton');
                await self.load();
            },
            async revoke(id, name) {
                const self = this;
                if (!confirm(t('Revoke token {name}?').replace('{name}', function () { return name; }))) return;
                const d = await postJSON(shelfUrl('/api/tokens/' + id), { method: 'DELETE', headers: { 'X-CSRF-Token': window.csrfToken() } });
                if (!d.ok) { self.result = d; return; }
                if (self.created && self.created.id === id) self.created = false;
                self.result = false;
                await self.load();
                showToast(t('Token revoked'), 'success');
                settingsFocus('api-tokens-heading');
            },
            focusNext(ref) {
                const self = this;
                self.$nextTick(function () { if (self.$refs[ref]) self.$refs[ref].focus(); });
            },
            selectPlaintext() {
                if (this.$refs.plaintext) this.$refs.plaintext.select();
            },
            copy() {
                const self = this;
                const token = self.created.token;
                const input = self.$refs.plaintext;
                self.copied = false;
                copyText(token).then(function (copied) {
                    if (!self.created || self.created.token !== token) return;  // no longer shown
                    if (copied) self.copied = true;
                    // The browser allows no copy at all: select it for a hand copy.
                    else if (input) input.select();
                });
            }
        };
    });

    // fragments/settings/users.html — every user's API tokens (admin only).
    Alpine.data('adminTokensPanel', function () {
        return {
            tokens: [], loaded: false, result: false,
            when: tokenTime,
            async load() {
                const self = this;
                const d = await postJSON(shelfUrl('/api/tokens/all'), {});
                if (d.ok) { self.tokens = d.tokens; self.result = false; }
                else self.result = d;
                self.loaded = true;
            },
            async revoke(id, name) {
                const self = this;
                if (!confirm(t('Revoke token {name}?').replace('{name}', function () { return name; }))) return;
                const d = await postJSON(shelfUrl('/api/tokens/' + id), { method: 'DELETE', headers: { 'X-CSRF-Token': window.csrfToken() } });
                if (!d.ok) { self.result = d; return; }
                self.result = false;
                await self.load();
                showToast(t('Token revoked'), 'success');
                settingsFocus('admin-tokens-heading');
            }
        };
    });

});

// Delete confirmations for the plain <form method="post"> deletes on the
// Settings page. Inline `onclick="return confirm(...)"` is dead under this
// app's CSP (script-src 'self', no unsafe-inline / unsafe-hashes), so those
// forms carry a `data-confirm` attribute and this one delegated listener
// runs the native dialog instead. Native confirm() from an external file is
// CSP-clean — the same pattern deleteUser() above and browse.js already use.
//
// Deliberately NOT an Alpine component: there is no state to register, and
// the message is assembled server-side in Jinja so the copy stays greppable.
document.addEventListener('submit', function (e) {
    const form = e.target;
    if (!form || !form.getAttribute) return;
    const msg = form.getAttribute('data-confirm');
    if (msg && !confirm(msg)) e.preventDefault();
});

// The cards that keep their edits after a refused save: `data-keep-edits` on the
// form, `data-form-message` on each place in it that can hold a refusal.
//
// Each save starts with no message. An old one would stand beside the new one, or
// go on saying "Nothing was saved" after a save that worked: htmx follows
// HX-Redirect without a swap.
document.addEventListener('htmx:beforeRequest', function (e) {
    if (e.defaultPrevented || !e.detail.elt.matches('form[data-keep-edits]')) return;
    e.detail.elt.querySelectorAll('[data-form-message]').forEach(function (box) {
        box.textContent = '';
    });
});

// The message is directly above Save and pushes it down, out of a window it stood
// at the bottom edge of. A second refusal puts Save back where it was, and the
// message can then stand under the sticky bar. So both are measured together,
// against the bar and the window: `nearest` does not know about the bar (G285).
// Enter in a field saves as well, and then the focus is up there: show the
// message, and leave the focus.
document.addEventListener('htmx:afterSettle', function (e) {
    const box = e.target.closest && e.target.closest('[data-form-message]');
    const form = box && box.closest('form[data-keep-edits]');
    const active = document.activeElement;
    if (!form || !form.contains(active)) return;
    const save = form.querySelector('button[type="submit"]');
    if (active !== save) {
        box.scrollIntoView({ block: 'nearest' });
        return;
    }
    const bar = document.querySelector('[data-top-bar]');
    const free = bar ? bar.getBoundingClientRect().bottom : 0;
    const top = box.getBoundingClientRect().top - 8;
    const end = save.getBoundingClientRect().bottom + 8;
    // Too low a window for both: the message wins.
    if (top < free) window.scrollBy(0, top - free);
    else if (end > window.innerHeight) window.scrollBy(0, Math.min(end - window.innerHeight, top - free));
});

// An empty Public address field offers the address this browser is using. Only a
// suggestion: nothing is stored until the admin saves the form.
function suggestPublicAddress() {
    const input = document.querySelector('[data-public-address]');
    if (!input || input.value) return;
    input.value = window.location.origin;
    const hint = document.querySelector('[data-public-address-hint]');
    if (hint) hint.hidden = false;
}

// This file runs in the head without `defer`, before the field exists.
document.addEventListener('DOMContentLoaded', suggestPublicAddress);

// Feature changes keep the user on the current page. Let the server handle
// the same form POST and redirect, then refresh only the Features panel from
// the redirected Settings response so its status and profile controls reflect
// the saved state without a document navigation.
document.addEventListener('submit', async function (e) {
    if (e.defaultPrevented) return;
    const form = e.target;
    if (!form || !form.matches) return;
    // The action attributes carry the base path (#165), so the prefix match is built with it.
    if (!form.matches('form[action^="' + shelfUrl('/api/settings/features/') + '"]:not([action$="/enable"]), form[action="' + shelfUrl('/api/settings/profile') + '"]')) return; // base-path: ok — "/enable" is a suffix compare, true at any prefix

    e.preventDefault();
    const button = form.querySelector('button[type="submit"]');
    const originalLabel = button ? button.textContent : '';
    if (button) {
        button.disabled = true;
        button.textContent = t('Saving…');
    }

    try {
        const body = new URLSearchParams();
        new FormData(form).forEach((value, name) => {
            if (typeof value === 'string') body.append(name, value);
        });
        const response = await fetch(form.action, {
            method: 'POST',
            headers: { 'X-CSRF-Token': window.csrfToken() },
            body
        });
        if (!response.ok) {
            // Shelf's own sentence, if it sent one.
            const refusal = await settingsFields(response).catch(() => null);
            throw new Error(refusal?.message || `Request failed (${response.status})`);
        }
        if (!new URL(response.url).pathname.endsWith('/settings')) { // base-path: ok — a suffix compare, true at any prefix
            throw new Error(`Request failed (${response.status})`);
        }

        const html = await response.text();
        const refreshed = new DOMParser().parseFromString(html, 'text/html');
        const currentPanel = document.querySelector('[data-testid="settings-section-content"] [x-show="tab === \'features\'"]');
        const updatedPanel = refreshed.querySelector('[data-testid="settings-section-content"] [x-show="tab === \'features\'"]');
        if (!currentPanel || !updatedPanel) throw new Error(t('Could not refresh feature settings'));

        // Feature flags also decide which tabs the server renders in the
        // desktop and mobile navigation. Keep those in sync with the saved
        // state while preserving the existing Alpine menu component.
        for (const selector of ['nav .hidden.lg\\:flex', 'nav [data-testid="nav-menu-panel"]']) {
            const currentNav = document.querySelector(selector);
            const updatedNav = refreshed.querySelector(selector);
            if (currentNav && updatedNav) currentNav.innerHTML = updatedNav.innerHTML;
        }
        currentPanel.innerHTML = updatedPanel.innerHTML;
        showToast(t('Saved'));
        // The pressed button went with the panel. A profile's is disabled once it applies.
        const again = button && currentPanel.querySelector(`[data-testid="${button.dataset.testid}"]`);
        if (again && document.activeElement === document.body) shelfGiveFocus(again, again.disabled ? false : undefined);
    } catch (error) {
        if (button) {
            button.disabled = false;
            button.textContent = originalLabel;
        }
        alert(error.message || t('Could not save feature settings'));
    }
});
