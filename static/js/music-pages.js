(function () {
    'use strict';

    const pager = '#music-catalogue nav a[hx-get]';

    // htmx 2.0.4 spares Ctrl/Cmd-click only on boosted links. Keep modified
    // clicks away from its link listener without cancelling the browser's action.
    document.addEventListener('click', function (event) {
        if (event.button === 0 && !event.ctrlKey && !event.metaKey && !event.shiftKey && !event.altKey) return;
        if (event.target instanceof Element && event.target.closest(pager)) event.stopPropagation();
    }, true);

    // outerHTML fires afterSwap on the new section. The old one is detail.target;
    // the link it contained may have asked for a page that no longer exists.
    document.addEventListener('htmx:afterSwap', function (event) {
        const section = event.target;
        const detail = event.detail;
        if (section.id !== 'music-catalogue' || !detail?.successful || section === detail.target) return;
        const link = detail.requestConfig?.elt;
        if (!link?.matches(pager) || link.closest('#music-catalogue') !== detail.target) return;
        if (section !== document.getElementById('music-catalogue')) return;

        const address = section.dataset.musicAddress;
        if (address) history.replaceState(history.state, '', address);
    });
})();
