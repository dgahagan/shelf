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
    const links = new Map();
    for (const card of cards) {
        const id = card.dataset.recentItem;
        if (card.tagName !== 'LI' || !/^[1-9][0-9]*$/.test(id) || ids.has(id)) return;
        const link = card.querySelector('a');
        if (!link || link.getAttribute('href') !== row.dataset.itemPrefix + id) return;
        ids.add(id);
        links.set(card, link);
    }
    row.append(buffer.content);
    buffer.remove();

    function updateTabStops() {
        // Measure against the row, in either direction. Focusing a clipped
        // leading card can otherwise scroll the reader back a page.
        const left = row.getBoundingClientRect().left + row.clientLeft;
        const right = left + row.clientWidth;
        const visible = new Set();
        let mostVisible;
        let widest = 0;
        for (const [card, link] of links) {
            const box = card.getBoundingClientRect();
            const width = Math.min(box.right, right) - Math.max(box.left, left);
            if (width <= 0) continue;
            if (box.left >= left && box.right <= right) visible.add(link);
            if (width > widest) {
                widest = width;
                mostVisible = link;
            }
        }
        // A swipe or a card wider than the row can leave no whole card.
        if (!visible.size && mostVisible) visible.add(mostVisible);
        for (const link of links.values()) {
            if (visible.has(link) || link === document.activeElement) link.removeAttribute('tabindex');
            else if (link.tabIndex !== -1) link.setAttribute('tabindex', '-1');
        }
    }
    function refresh() {
        const extent = row.scrollWidth - row.clientWidth;
        const position = Math.abs(row.scrollLeft);
        updateTabStops();
        // When both buttons disappear, keep the reader in this shelf. Leave
        // focus on a book or elsewhere on Home alone.
        if (extent <= 1 && !controls.hidden && controls.contains(document.activeElement)) {
            const more = controls.previousElementSibling;
            if (more && more.matches('a[href]')) more.focus({preventScroll: true});
        }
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
        // The last card in sight needs no gap after it. One pixel for rounding.
        const gap = step - cards[0].getBoundingClientRect().width;
        const count = Math.max(1, Math.floor((row.clientWidth + gap + 1) / step));
        const sign = getComputedStyle(row).direction === 'rtl' ? -1 : 1;
        row.scrollTo({left: sign * (start + direction * count) * step, behavior: 'instant'});
        refresh();
    }
    previous.addEventListener('click', () => move(previous, -1));
    next.addEventListener('click', () => move(next, 1));
    row.addEventListener('scroll', refresh, {passive: true});
    // Keep a focused book reachable until the reader leaves it, even on a swipe.
    row.addEventListener('focusin', updateTabStops);
    row.addEventListener('focusout', updateTabStops);
    window.addEventListener('resize', refresh);
    window.addEventListener('pageshow', refresh);
    document.addEventListener('visibilitychange', refresh);
    if (typeof ResizeObserver === 'function') new ResizeObserver(refresh).observe(row);
    refresh();
}());
