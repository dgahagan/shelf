/* Home's first eight additions and See more work without this enhancement. */
(function () {
    'use strict';
    const shelf = document.querySelector('[data-recent-shelf]');
    if (!shelf) return;
    const row = shelf.querySelector('#home-recent-row');
    const buffer = shelf.querySelector('template[data-recent-total]');
    const controls = shelf.querySelector('[data-recent-controls]');
    if (!row || !row.scrollTo || !row.dataset.itemPrefix || !buffer || !buffer.content || !controls) return;
    const previous = controls.querySelector('[data-recent-action="previous"]');
    const next = controls.querySelector('[data-recent-action="next"]');
    if (!previous || !next) return;

    // Move the server-rendered cards as one batch, or leave the original row alone.
    const total = Number(buffer.dataset.recentTotal);
    const cards = [...row.children, ...buffer.content.children];
    if (total !== cards.length || total < 1 || total > 24 || row.children.length !== Math.min(8, total)) return;
    const ids = new Set();
    for (const card of cards) {
        const id = card.dataset.recentItem;
        if (card.tagName !== 'LI' || !/^[1-9][0-9]*$/.test(id) || ids.has(id)) return;
        const link = card.querySelector('a');
        if (!link || link.getAttribute('href') !== row.dataset.itemPrefix + id) return;
        ids.add(id);
    }
    row.append(buffer.content);
    buffer.remove();

    function refresh() {
        const extent = row.scrollWidth - row.clientWidth;
        const position = Math.abs(row.scrollLeft);
        controls.hidden = extent <= 1;
        // Keep keyboard focus on the button that took the reader to the edge.
        previous.setAttribute('aria-disabled', String(position <= 1));
        next.setAttribute('aria-disabled', String(position >= extent - 1));
    }
    function move(button, direction) {
        refresh();
        if (button.getAttribute('aria-disabled') === 'true' || cards.length < 2) return;
        // A swipe or resize may have left the row part-way through a card.
        // Round towards the current page, then move by whole card widths.
        const step = Math.abs(cards[1].getBoundingClientRect().left - cards[0].getBoundingClientRect().left);
        if (!step) return;
        const position = Math.abs(row.scrollLeft);
        const start = direction > 0 ? Math.floor((position + 1) / step) : Math.ceil((position - 1) / step);
        const count = Math.max(1, Math.floor(row.clientWidth / step));
        const sign = getComputedStyle(row).direction === 'rtl' ? -1 : 1;
        row.scrollTo({left: sign * (start + direction * count) * step, behavior: 'instant'});
        refresh();
    }
    previous.addEventListener('click', () => move(previous, -1));
    next.addEventListener('click', () => move(next, 1));
    row.addEventListener('scroll', refresh, {passive: true});
    window.addEventListener('resize', refresh);
    window.addEventListener('pageshow', refresh);
    if (typeof ResizeObserver === 'function') new ResizeObserver(refresh).observe(row);
    refresh();
}());
