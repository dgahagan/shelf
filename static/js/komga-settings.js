serverCard({
    name: 'komga',
    words: {
        saving: t('Saving…'),
        testing: t('Testing connection…'),
        noKey: t('Komga API key'),
        starting: t('Starting Komga sync…'),
    },
    addControl: function (row, wrapper) {
        const select = document.createElement('select');
        select.className = 'bg-shelf-card border border-shelf-border rounded-lg px-2 py-1 text-xs text-shelf-text';
        select.dataset.role = 'kind';
        select.setAttribute('aria-label', t('Kind') + ': ' + row.name);
        ['comic', 'manga'].forEach(function (kind) {
            const option = document.createElement('option');
            option.value = kind;
            option.textContent = kind === 'manga' ? t('Manga') : t('Comics');
            option.selected = row.kind === kind;
            select.appendChild(option);
        });
        wrapper.append(select);
    },
    rowBody: function (node) {
        return {
            id: node.dataset.libraryId,
            included: node.querySelector('[data-role="included"]').checked,
            kind: node.querySelector('[data-role="kind"]').value
        };
    },
    resultText: function (data) {
        return t('Created: {created}, adopted: {adopted}, updated: {updated}, skipped: {skipped}').replace('{created}', data.created).replace('{adopted}', data.adopted).replace('{updated}', data.updated).replace('{skipped}', data.skipped) + (data.unchanged ? t(', unchanged: {count}').replace('{count}', data.unchanged) : '') + (data.in_trash ? t(', in Trash: {count}').replace('{count}', data.in_trash) : '') + t(', errors: {count}').replace('{count}', data.errors);
    },
});
