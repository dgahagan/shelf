// One card of Settings → Integrations for a server that syncs whole libraries:
// address, key, connection test, library list and sync. komga-settings.js and
// kavita-settings.js call it with what differs:
//
//   name         the start of every element id and of /api/<name>/…
//   words        saving, testing, noKey, starting: what the card says meanwhile
//   showStatus   (data) => void, optional: more fields of /status
//   showLibraries(data) => void, optional: what stands beside the library list
//   addControl   (row, wrapper) => void, optional: one more control in a row
//   rowBody      (node) => object: what a row sends when the list is saved
//   listBody     () => object, optional: more fields of that request
//   resultText   (data) => string: the counts after a sync
//   linkingText  (data) => string, optional: the progress line of status "linking"
//   afterSync    () => void, optional: a sync ended, well or not
window.serverCard = (function () {
    function csrfHeaders(extra) {
        return Object.assign({'X-CSRF-Token': window.csrfToken()}, extra || {});
    }

    async function readJSON(url, options) {
        try {
            const response = await fetch(url, options);
            return await settingsFields(response);
        } catch (_) {
            return {ok: false, message: t('Request failed')};
        }
    }

    function setUp(card) {
        const at = function (id) { return document.getElementById(card.name + '-' + id); };
        const api = function (path) { return shelfUrl('/api/' + card.name + '/' + path); };
        const panel = at('panel');
        if (!panel) return;

        const url = at('url');
        const publicUrl = at('public-url');
        const apiKey = at('api-key');
        const clearKey = at('clear-key');
        const status = at('status');
        const libraries = at('libraries');
        const saveLibraries = at('save-libraries');
        const progress = at('progress');
        const progressBar = at('progress-bar');
        const result = at('result');

        // What the library list answers stands below it, on a card that has a line there.
        const listStatus = at('libraries-status') || status;

        function setStatus(message, ok, line) {
            line = line || status;
            line.textContent = message || '';
            line.dataset.announce = ok === false ? 'error' : 'status';
            line.className = 'text-xs min-h-5 ' + (ok === true ? 'text-shelf-success' : ok === false ? 'text-shelf-error' : 'text-shelf-muted');
        }

        async function loadStatus() {
            const data = await readJSON(api('status'));
            if (!data.ok) return;
            url.value = data.url || '';
            publicUrl.value = data.public_url || '';
            apiKey.placeholder = data.api_key_saved ? t('Saved — leave blank to keep') : card.words.noKey;
            if (card.showStatus) card.showStatus(data);
        }

        at('save').addEventListener('click', async function () {
            setStatus(card.words.saving);
            const data = await readJSON(api('settings'), {
                method: 'POST',
                headers: csrfHeaders({'Content-Type': 'application/json'}),
                body: JSON.stringify({
                    url: url.value,
                    public_url: publicUrl.value,
                    api_key: apiKey.value,
                    clear_api_key: clearKey.checked
                })
            });
            setStatus(data.message || (data.ok ? t('Saved') : t('Save failed')), Boolean(data.ok));
            if (data.ok) {
                apiKey.value = '';
                clearKey.checked = false;
                await loadStatus();
            }
        });

        at('test').addEventListener('click', async function () {
            setStatus(card.words.testing);
            const data = await readJSON(api('test'), {
                method: 'POST',
                headers: csrfHeaders({'Content-Type': 'application/json'}),
                body: JSON.stringify({url: url.value, api_key: apiKey.value})
            });
            setStatus(data.message || (data.ok ? t('Connected') : t('Connection failed')), Boolean(data.ok));
        });

        function renderLibraries(rows) {
            libraries.replaceChildren();
            rows.forEach(function (row) {
                const wrapper = document.createElement(card.addControl ? 'div' : 'label');
                wrapper.className = 'flex flex-wrap items-center gap-3 bg-shelf-bg rounded-lg px-3 py-2';
                wrapper.dataset.libraryId = row.id;

                const checkbox = document.createElement('input');
                checkbox.type = 'checkbox';
                checkbox.checked = row.included !== false;
                checkbox.className = 'rounded-sm border-shelf-border';
                checkbox.dataset.role = 'included';
                checkbox.setAttribute('aria-label', row.name);

                const name = document.createElement('span');
                name.className = 'flex-1 min-w-0 wrap-anywhere text-sm text-shelf-text';
                name.textContent = row.name;

                wrapper.append(checkbox, name);
                if (card.addControl) card.addControl(row, wrapper);
                libraries.appendChild(wrapper);
            });
            saveLibraries.hidden = rows.length === 0;
        }

        at('load-libraries').addEventListener('click', async function () {
            libraries.textContent = t('Loading libraries…');
            const data = await readJSON(api('libraries'));
            if (!data.ok) {
                libraries.textContent = data.message || t('Could not load libraries');
                saveLibraries.hidden = true;
                return;
            }
            renderLibraries(data.libraries || []);
            if (card.showLibraries) card.showLibraries(data);
        });

        saveLibraries.addEventListener('click', async function () {
            const rows = Array.from(libraries.querySelectorAll('[data-library-id]')).map(card.rowBody);
            const data = await readJSON(api('libraries'), {
                method: 'POST',
                headers: csrfHeaders({'Content-Type': 'application/json'}),
                body: JSON.stringify(Object.assign({libraries: rows}, card.listBody ? card.listBody() : {}))
            });
            setStatus(data.message || (data.ok ? t('Library selection saved') : t('Save failed')), Boolean(data.ok), listStatus);
        });

        // The Sync Now button is gone while the feature is off, so bind only
        // when it rendered.
        const syncButton = at('sync');
        if (syncButton) {
            const resultClass = result.className;
            let running = false;
            // aria-disabled, because a disabled button loses the keyboard focus.
            const setRunning = function (on) {
                running = on;
                syncButton.setAttribute('aria-disabled', String(on));
                syncButton.classList.toggle('opacity-50', on);
                if (!on && card.afterSync) card.afterSync();
            };
            syncButton.addEventListener('click', function () {
                // The progress of the first press stands right below.
                if (running) return;
                setRunning(true);
                result.dataset.announce = 'status';
                result.className = resultClass;
                result.textContent = '';
                progress.textContent = card.words.starting;
                progressBar.style.width = '0%';
                const stream = shelfStream(api('sync/stream'));
                stream.onmessage = function (event) {
                    const data = JSON.parse(event.data);
                    if (data.type === 'progress') {
                        const pct = data.total ? Math.round(data.current / data.total * 100) : 0;
                        if (data.status === 'linking') {
                            progress.textContent = card.linkingText(data);
                            return;
                        }
                        progress.textContent = data.current + ' / ' + data.total + ' — ' + data.title + ' (' + syncWord(data.status) + ')';
                        progressBar.style.width = pct + '%';
                    } else if (data.type === 'done') {
                        progressBar.style.width = '100%';
                        progress.textContent = t('Sync complete');
                        result.textContent = card.resultText(data);
                        stream.close();
                        setRunning(false);
                    } else if (data.type === 'error') {
                        progress.textContent = '';
                        result.textContent = data.message || t('Sync failed');
                        result.className = 'mt-2 text-xs text-shelf-error'; result.dataset.announce = 'error';
                        stream.close();
                        setRunning(false);
                    }
                };
                stream.onerror = function () {
                    result.textContent = t('Connection to sync stream was lost');
                    result.className = 'mt-2 text-xs text-shelf-error'; result.dataset.announce = 'error';
                    stream.close();
                    setRunning(false);
                };
            });
        }

        loadStatus();
    }

    return function (card) {
        if (document.readyState === 'loading') {
            document.addEventListener('DOMContentLoaded', function () { setUp(card); });
        } else {
            setUp(card);
        }
    };
})();
