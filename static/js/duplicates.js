// The Duplicates page. Plain script, no Alpine component (so the G2/G4 Alpine
// traps do not apply): Shelf's strict script-src 'self' CSP blocks inline
// handlers, so merge, dismiss, restore and the fill highlight are wired here.
// Messages go in by textContent only: merge refusals carry record titles.
(function () {
    function all(root, selector) {
        return Array.prototype.slice.call(root.querySelectorAll(selector));
    }

    function memberId(card) { return parseInt(card.getAttribute('data-dup-member'), 10); }

    // Cards in ascending id order, whatever the DOM order is.
    function cardsOf(group) {
        return all(group, '[data-dup-member]').sort(function (a, b) { return memberId(a) - memberId(b); });
    }

    function keptCard(group) {
        var radio = group.querySelector('input[data-dup-keep]:checked');
        return radio ? radio.closest('[data-dup-member]') : null;
    }

    function fieldOf(card, name) {
        return card.querySelector('dd[data-field="' + name + '"]');
    }

    // The server works out what a merge would copy, by the merge's own rules,
    // for each choice of kept card: {other id: {copy: [fields], add: [fields]}}.
    // Here the marks are only switched on and off.
    var MARKERS = {copy: '[data-fill-marker]', add: '[data-add-marker]'};

    function highlight(group) {
        all(group, '[data-fill-active]').forEach(function (el) { el.removeAttribute('data-fill-active'); });
        all(group, '[data-fill-marker], [data-add-marker]').forEach(function (el) { el.classList.add('hidden'); });
        var kept = keptCard(group);
        if (!kept) return;
        var plan = JSON.parse(kept.getAttribute('data-merge-plan') || '{}');
        cardsOf(group).forEach(function (card) {
            var marks = plan[memberId(card)] || {};
            Object.keys(MARKERS).forEach(function (mode) {
                (marks[mode] || []).forEach(function (name) {
                    var dd = fieldOf(card, name);
                    if (!dd) return;
                    dd.setAttribute('data-fill-active', '');
                    var marker = dd.querySelector(MARKERS[mode]);
                    if (marker) marker.classList.remove('hidden');
                });
            });
        });
    }

    function failure(why) {
        return t('That did not go through ({why}) — reload and try again').replace('{why}', why);
    }

    // Each mutating fetch spells its method out, so `make check-csrf` can see it.
    function postJson(url, payload) {
        return settle(fetch(url, {
            method: 'POST',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()},
            body: JSON.stringify(payload)
        }));
    }

    function deleteJson(url, payload) {
        return settle(fetch(url, {
            method: 'DELETE',
            headers: {'Content-Type': 'application/json', 'X-CSRF-Token': window.csrfToken()},
            body: JSON.stringify(payload)
        }));
    }

    // Resolves to {ok, message}; never rejects.
    function settle(pending) {
        return pending.then(function (resp) {
            return refusalSentence(resp).then(function (refused) {
                return refused ? {message: refused} : resp.json();
            }).then(
                function (data) { return {status: resp.status, data: data}; },
                function () { return {status: resp.status, data: null}; }
            );
        }).then(function (r) {
            if (r.data && r.data.ok === true) return {ok: true, message: ''};
            if (r.data && r.data.message) return {ok: false, message: String(r.data.message)};
            return {ok: false, message: failure('HTTP ' + r.status)};
        }, function () {
            return {ok: false, message: failure(t('network error'))};
        });
    }

    function setBusy(scope, busy) {
        all(scope, '[data-dup-action]').forEach(function (btn) { btn.disabled = busy; });
    }

    function showError(scope, message) {
        var box = scope.querySelector('[data-dup-error]');
        if (box) box.textContent = message;
    }

    // Decision 14: a settled group leaves the page; an emptied list says so.
    function removeGroup(group) {
        var section = group.closest('[data-dup-list]');
        group.remove();
        if (section && !section.querySelector('[data-dup-group]')) {
            var empty = section.querySelector('[data-dup-empty]');
            if (empty) empty.classList.remove('hidden');
        }
    }

    function run(scope, request, onOk) {
        showError(scope, '');
        setBusy(scope, true);
        request.then(function (result) {
            if (result.ok) {
                onOk();
            } else {
                showError(scope, result.message);
                setBusy(scope, false);
            }
        });
    }

    function memberIds(group) {
        return cardsOf(group).map(memberId);
    }

    document.addEventListener('click', function (event) {
        var button = event.target.closest('[data-dup-action]');
        if (!button || button.disabled) return;
        var action = button.getAttribute('data-dup-action');

        if (action === 'restore') {
            var row = button.closest('[data-dup-dismissed]');
            if (!row) return;
            var pair = (button.getAttribute('data-pair') || '').split(',').map(function (s) { return parseInt(s, 10); });
            run(row, deleteJson(shelfUrl('/api/duplicates/dismiss'), {item_ids: pair}), function () {
                window.location.reload();
            });
            return;
        }

        var group = button.closest('[data-dup-group]');
        if (!group) return;
        var ids = memberIds(group);

        if (action === 'dismiss') {
            run(group, postJson(shelfUrl('/api/duplicates/dismiss'), {item_ids: ids}), function () { removeGroup(group); });
        } else if (action === 'merge') {
            var kept = keptCard(group);
            if (!kept) return;
            var keepId = memberId(kept);
            var mergeIds = ids.filter(function (id) { return id !== keepId; });
            var title = kept.getAttribute('data-title') || '';
            if (!window.confirm(t('Merge {count} records into "{title}"? The merged-away records cannot be restored.')
                    .replace('{count}', ids.length).replace('{title}', title))) return;
            var ownEach = group.querySelector('[data-dup-own-each]');
            run(group, postJson(shelfUrl('/api/items/merge'), {
                keep_id: keepId, merge_ids: mergeIds, own_each: !!(ownEach && ownEach.checked)
            }), function () { removeGroup(group); });
        }
    });

    document.addEventListener('change', function (event) {
        var radio = event.target.closest && event.target.closest('input[data-dup-keep]');
        if (!radio) return;
        var group = radio.closest('[data-dup-group]');
        if (group) highlight(group);
    });

    function init() { all(document, '[data-dup-group]').forEach(highlight); }
    if (document.readyState === 'loading') {
        document.addEventListener('DOMContentLoaded', init);
    } else {
        init();
    }
})();
