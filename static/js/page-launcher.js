// Finite, local navigation only. The rendered nav remains the authority;
// this allowlist validates destinations, never creates missing entries.
(function () {
    'use strict';
    var trigger = document.getElementById('page-launcher-trigger');
    var dialog = document.getElementById('page-launcher');
    if (!trigger || !dialog || typeof dialog.showModal !== 'function') return;
    var input = document.getElementById('page-launcher-query');
    var results = document.getElementById('page-launcher-results');
    var empty = document.getElementById('page-launcher-empty');
    var close = document.getElementById('page-launcher-close');
    var returnFocus = null;
    var entries = [];
    var allowed = {
        browse: shelfUrl('/browse'), scan: shelfUrl('/scan'),
        series: shelfUrl('/series'), music: shelfUrl('/music'),
        periodicals: shelfUrl('/periodicals'), stats: shelfUrl('/stats'),
        intake: shelfUrl('/intake'), 'shelf-fill': shelfUrl('/shelf-fill'),
        store: shelfUrl('/store'), gifts: shelfUrl('/gifts'),
        discover: shelfUrl('/discover'),
        trash: shelfUrl('/trash'), labels: shelfUrl('/labels'),
        audits: shelfUrl('/audits'), 'borrow_requests': shelfUrl('/borrow-requests'),
        duplicates: shelfUrl('/duplicates'),
        settings: shelfUrl('/settings'), logs: shelfUrl('/logs')
    };

    function inventory() {
        var seen = new Set();
        var pages = [];
        document.querySelectorAll('nav a[data-nav-tab], nav a[data-nav-menu-tab]').forEach(function (a) {
            var key = a.dataset.navTab || a.dataset.navMenuTab;
            if (!Object.prototype.hasOwnProperty.call(allowed, key) || seen.has(key)) return;
            if (a.closest('[hidden], [inert], form') || a.getAttribute('aria-disabled') === 'true' ||
                a.hasAttribute('disabled') || a.hasAttribute('download') ||
                a.hasAttribute('hx-post') || a.hasAttribute('hx-delete') ||
                a.hasAttribute('hx-put') || a.hasAttribute('hx-patch') ||
                (a.target && a.target !== '_self')) return;
            var url;
            try { url = new URL(a.href, window.location.href); } catch (_) { return; }
            var expected = new URL(allowed[key], window.location.origin);
            if (url.origin !== window.location.origin || url.username || url.password ||
                url.href !== expected.href) return;
            var label = a.textContent.replace(/\s+/g, ' ').trim();
            if (!label) return;
            seen.add(key);
            pages.push({href: url.href, label: label});
        });
        return pages;
    }

    function render() {
        var query = input.value.trim().toLocaleLowerCase();
        results.replaceChildren();
        entries.filter(function (page) {
            return page.label.toLocaleLowerCase().includes(query);
        }).forEach(function (page) {
            var li = document.createElement('li');
            var link = document.createElement('a');
            link.href = page.href;
            link.textContent = page.label;
            link.className = 'block rounded-lg px-3 py-2 hover:bg-shelf-hover focus:bg-shelf-hover';
            li.appendChild(link);
            results.appendChild(li);
        });
        empty.hidden = results.children.length !== 0;
    }

    function open() {
        if (dialog.open) return;
        returnFocus = document.activeElement;
        entries = inventory();
        input.value = '';
        render();
        dialog.showModal();
        input.focus();
    }

    trigger.hidden = false;
    trigger.addEventListener('click', open);
    close.addEventListener('click', function () { dialog.close(); });
    input.addEventListener('input', render);
    dialog.addEventListener('close', function () {
        if (returnFocus && returnFocus.isConnected) returnFocus.focus();
        else trigger.focus();
    });
    dialog.addEventListener('click', function (event) {
        var box = dialog.getBoundingClientRect();
        if (event.target === dialog && (event.clientX < box.left || event.clientX > box.right ||
            event.clientY < box.top || event.clientY > box.bottom)) dialog.close();
    });
    dialog.addEventListener('keydown', function (event) {
        // Keep global single-letter/search/help shortcuts out of this modal,
        // including when a result link rather than the input has focus.
        event.stopPropagation();
        if (event.key === 'Tab' && !event.ctrlKey && !event.metaKey && !event.altKey) {
            var focusable = Array.from(dialog.querySelectorAll('button, input, a[href]'));
            var first = focusable[0];
            var last = focusable[focusable.length - 1];
            if (event.shiftKey && document.activeElement === first) {
                event.preventDefault();
                last.focus();
            } else if (!event.shiftKey && document.activeElement === last) {
                event.preventDefault();
                first.focus();
            }
            return;
        }
        if (event.defaultPrevented || event.isComposing || event.keyCode === 229 ||
            event.ctrlKey || event.metaKey || event.altKey || event.shiftKey) return;
        var links = Array.from(results.querySelectorAll('a'));
        var index = links.indexOf(document.activeElement);
        if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault();
            if (!links.length) return;
            var next = event.key === 'ArrowDown' ? index + 1 : (index < 0 ? links.length - 1 : index - 1);
            if (next < 0 || next >= links.length) input.focus();
            else links[next].focus();
        } else if (event.key === 'Enter' && event.target === input) {
            event.preventDefault();
            if (links.length) links[0].click();
        }
    });
    document.addEventListener('keydown', function (event) {
        if (event.defaultPrevented || event.repeat || event.isComposing || event.keyCode === 229 ||
            event.altKey || event.shiftKey || (event.ctrlKey === event.metaKey) ||
            event.key.toLowerCase() !== 'k') return;
        var target = document.activeElement;
        if (target && (target.isContentEditable || target.closest('input, textarea, select, [role="textbox"], [role="combobox"]'))) return;
        if (document.querySelector('dialog[open]') ||
            !document.getElementById('shortcut-modal').classList.contains('hidden')) return;
        event.preventDefault();
        open();
    });
    window.addEventListener('pageshow', function (event) {
        if (event.persisted && dialog.open) dialog.close();
    });
})();
