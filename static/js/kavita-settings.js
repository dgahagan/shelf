(function () {
    const at = function (id) { return document.getElementById('kavita-' + id); };

    function fillHouseholds(data) {
        const select = at('household');
        select.replaceChildren();
        const none = new Option('—', '');
        none.disabled = true;
        select.append(none);
        data.households.forEach(function (one) { select.append(new Option(one.name, one.id)); });
        select.value = data.household === null ? '' : String(data.household);
        // One library in Shelf: there is nothing to choose.
        at('household-row').hidden = data.households.length < 2;
    }

    function showLastRun(run) {
        const line = at('last-run');
        const when = function (stamp) {
            return new Date(stamp * 1000).toLocaleString(undefined, {dateStyle: 'medium', timeStyle: 'short'});
        };
        line.classList.toggle('text-shelf-error', Boolean(run && run.error));
        line.classList.toggle('text-shelf-muted', !(run && run.error));
        if (!run) line.textContent = t('Not synced yet');
        else if (run.cut) line.textContent = t('The last sync was cut off ({when}). The next one does the rest.').replace('{when}', when(run.at));
        else if (!run.error) line.textContent = t('Last sync: {when}').replace('{when}', when(run.at));
        else {
            line.textContent = t('The last sync failed ({when}): {reason}').replace('{when}', when(run.at)).replace('{reason}', function () { return run.error; })
                + (run.good ? '\n' + t('Last good sync: {when}').replace('{when}', when(run.good)) : '');
        }
    }

    serverCard({
        name: 'kavita',
        words: {
            saving: t('Saving…'),
            testing: t('Testing connection…'),
            noKey: t('Kavita auth key'),
            starting: t('Reading Kavita… This can take some minutes.'),
        },
        showStatus: function (data) {
            at('interval').value = data.interval;
            showLastRun(data.last_run);
        },
        // Only this line: the fields may hold something that is not saved yet.
        afterSync: async function () {
            const data = await postJSON(shelfUrl('/api/kavita/status'));
            if (data.ok) showLastRun(data.last_run);
        },
        linkingText: function (data) {
            return t('Linking the new ebooks to your other books: {current} / {total}').replace('{current}', data.current).replace('{total}', data.total);
        },
        showLibraries: function (data) {
            at('left-out').textContent = !data.left_out ? ''
                : (data.left_out === 1 ? t('{count} other library is left out.') : t('{count} other libraries are left out.')).replace('{count}', data.left_out)
                    + ' ' + t('Shelf takes only the Book and Light Novel libraries.');
            if (!data.libraries.length) {
                at('libraries').textContent = t('The Kavita user sees no Book or Light Novel library.');
            }
            fillHouseholds(data);
        },
        rowBody: function (node) {
            return {
                id: Number(node.dataset.libraryId),
                included: node.querySelector('[data-role="included"]').checked
            };
        },
        listBody: function () {
            const chosen = at('household').value;
            return chosen ? {household: Number(chosen)} : {};
        },
        resultText: function (data) {
            const count = function (text, n) { return n ? text.replace('{count}', n) : ''; };
            return [
                t('Created: {created}, adopted: {adopted}, updated: {updated}, unchanged: {unchanged}, skipped: {skipped}').replace('{created}', data.created).replace('{adopted}', data.adopted).replace('{updated}', data.updated).replace('{unchanged}', data.unchanged).replace('{skipped}', data.skipped)
                    + count(t(', in Trash: {count}'), data.in_trash)
                    + count(t(', not found in Kavita any more: {count}'), data.missing)
                    + t(', errors: {count}').replace('{count}', data.errors),
            ].concat(data.notes).join('\n');
        },
    });

    async function saveInterval() {
        const line = at('schedule-status');
        const data = await postJSON(shelfUrl('/api/kavita/schedule'), {
            method: 'POST',
            headers: {'X-CSRF-Token': window.csrfToken(), 'Content-Type': 'application/json'},
            body: JSON.stringify({interval: at('interval').value})
        });
        line.dataset.announce = data.ok ? 'status' : 'error';
        line.className = 'mt-1 text-xs min-h-5 ' + (data.ok ? 'text-shelf-success' : 'text-shelf-error');
        line.textContent = data.message;
    }

    document.addEventListener('DOMContentLoaded', function () {
        at('save-interval').addEventListener('click', saveInterval);
    });
})();
