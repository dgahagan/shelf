// Read the csrf_token cookie. Used by HTMX hook below and by raw fetch() callers.
window.csrfToken = function() {
    const match = document.cookie.split('; ').find(r => r.startsWith('csrf_token='));
    return match ? decodeURIComponent(match.split('=')[1]) : '';
};
// The person this page was drawn for (managed readers, triage codex-R3):
// `self`, or the managed reader's id while reading as one. base.html renders
// it into <meta name="shelf-reading-as"> (empty content = yourself). A write
// carries it as X-Shelf-Reading-As, and the server refuses one whose word is
// not the person the request resolves to, so a tab left open across a switch
// writes nothing. Null when the page has no tag: then no word is sent, which
// the server treats as before.
window.shelfReadingAs = function() {
    const meta = document.querySelector('meta[name="shelf-reading-as"]');
    if (!meta) return null;
    return meta.getAttribute('content') || 'self';
};
// The library, the person and the reader that Scan or Shelf Fill was drawn for,
// from its barcode form. Every write from those two pages carries it as
// X-Shelf-Page-Owner: somebody else may have signed in in another tab, and two
// people who act for themselves both send the word `self`. Empty on other pages.
window.shelfPageOwner = function() {
    const form = document.querySelector('form[data-scan-owner]');
    return form ? form.getAttribute('data-scan-owner') : '';
};
// `headers` with X-Shelf-Reading-As added when the page knows its person, and
// X-Shelf-Page-Owner when it knows its owner.
// Raw fetch() callers that write personal state wrap their headers in it.
window.withReadingAs = function(headers) {
    const out = Object.assign({}, headers || {});
    const word = window.shelfReadingAs();
    if (word) out['X-Shelf-Reading-As'] = word;
    const owner = window.shelfPageOwner();
    if (owner) out['X-Shelf-Page-Owner'] = owner;
    return out;
};
// Attach CSRF token to every HTMX state-mutating request (double-submit cookie),
// and the reading-as word and the page's owner beside it.
document.addEventListener('htmx:configRequest', function(evt) {
    if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(evt.detail.verb.toUpperCase())) {
        const match = document.cookie.split('; ').find(r => r.startsWith('csrf_token='));
        if (match) {
            evt.detail.headers['X-CSRF-Token'] = match.split('=')[1];
        }
        const word = window.shelfReadingAs();
        if (word) {
            evt.detail.headers['X-Shelf-Reading-As'] = word;
        }
        const owner = window.shelfPageOwner();
        if (owner) {
            evt.detail.headers['X-Shelf-Page-Owner'] = owner;
        }
    }
});
// Inject _csrf hidden field into plain HTML POST forms (non-HTMX). Runs on
// DOMContentLoaded and again on every htmx:load, because a fragment swapped in
// later (e.g. the lazy-loaded Discogs panel) carries forms the first pass
// never saw — and a plain form without the field is a 403.
function injectCsrfFields(root) {
    const csrfValue = window.csrfToken();
    if (!csrfValue || !root || !root.querySelectorAll) return;
    const selector = 'form[method="post"], form[method="POST"]';
    const forms = Array.from(root.querySelectorAll(selector));
    if (root.matches && root.matches(selector)) forms.push(root);
    forms.forEach(function(form) {
        if (!form.querySelector('input[name="_csrf"]')) {
            var input = document.createElement('input');
            input.type = 'hidden'; input.name = '_csrf'; input.value = csrfValue;
            form.appendChild(input);
        }
    });
}
document.addEventListener('DOMContentLoaded', function() { injectCsrfFields(document); });
document.addEventListener('htmx:load', function(evt) { injectCsrfFields(evt.detail.elt); });
