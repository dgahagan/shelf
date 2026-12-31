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
// The library, the person and the reader this page was drawn for, from
// base.html's <meta name="shelf-page-owner">. Every write sends it as
// X-Shelf-Page-Owner, htmx's through the hook below and fetch()'s through the
// wrapper in app.js, and every stream names it in its address (shelfStream):
// somebody else may have signed in in another tab, and two people who act for
// themselves both send the word `self`. Read from the head only: a fragment
// loaded later under another session must not hand its owner to this page.
// Empty when the page has none.
window.shelfPageOwner = function() {
    const meta = document.head.querySelector('meta[name="shelf-page-owner"]');
    return (meta && meta.getAttribute('content')) || '';
};
// `headers` with X-Shelf-Reading-As added when the page knows its person, and
// X-Shelf-Page-Owner when it knows its owner.
// The fetch() wrapper in app.js puts every write's headers through it. Some callers
// that write personal state also do so themselves, which gives the same values.
window.withReadingAs = function(headers) {
    const out = Object.assign({}, headers || {});
    const word = window.shelfReadingAs();
    if (word) out['X-Shelf-Reading-As'] = word;
    const owner = window.shelfPageOwner();
    if (owner) out['X-Shelf-Page-Owner'] = owner;
    return out;
};
// Open a server-sent event stream. `url` comes from shelfUrl(). A stream sends
// no header of ours, so the page's owner goes in the address.
window.shelfStream = function(url) {
    const owner = window.shelfPageOwner();
    if (owner) url += (url.includes('?') ? '&' : '?') + 'page_owner=' + encodeURIComponent(owner);
    return new EventSource(url);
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
// Put `value` into the form's _csrf hidden field, which is added if it is missing.
function setCsrfField(form, value) {
    let input = form.querySelector('input[name="_csrf"]');
    if (!input) {
        input = document.createElement('input');
        input.type = 'hidden';
        input.name = '_csrf';
        form.appendChild(input);
    }
    input.value = value;
}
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
        if (!form.querySelector('input[name="_csrf"]')) setCsrfField(form, csrfValue);
    });
}
document.addEventListener('DOMContentLoaded', function() { injectCsrfFields(document); });
document.addEventListener('htmx:load', function(evt) { injectCsrfFields(evt.detail.elt); });
// A plain form asks before it leaves the page. The browser shows the answer to a
// plain form as a new page, so a refusal would take what was typed with it. The form
// is held back for one question, POST /api/page-check, which the server answers as it
// would answer the form itself:
// - 409, the page was drawn for another person or library, and signed out: the page
//   stays, and a message says why.
// - Anything else, no reply, or none within PAGE_CHECK_MS: the form goes out. The
//   question can only keep text on the page. It never stops a save by a fault of its own.
// The form names the page's owner in its address, so the server also refuses a change
// that comes between the question and the form.
// Not asked: a form that another listener handles (htmx, Alpine, a Cancel in a delete
// question), a form to another origin, and one marked `data-any-owner`. Those are the
// ways out of such a page: switch library, reading as, sign out. They get the token of
// now like every other form, because a new sign-in brings a new token.
(function() {
    const PAGE_CHECK_MS = 4000;
    const asking = new WeakSet();  // the forms whose question is out
    let said = { reason: '', toast: null };  // why the last form stayed, and its message
    // Attributes, never form.action: a control with that name would hide the property.
    function addressOf(form) {
        try {
            return new URL(form.getAttribute('action') || location.href, document.baseURI);
        } catch (err) {
            return null;
        }
    }
    function useTokenOfNow(form) {
        const token = window.csrfToken();
        if (token) setCsrfField(form, token);
    }
    // Resolves to the sentence that keeps the page, or '' to send the form.
    async function reasonToStay() {
        const limit = new AbortController();
        const timer = setTimeout(function() { limit.abort(); }, PAGE_CHECK_MS);
        try {
            const answer = await fetch(shelfUrl('/api/page-check'), {
                method: 'POST',
                headers: window.withReadingAs({'X-CSRF-Token': window.csrfToken()}),
                signal: limit.signal
            });
            // First, because fetch follows the redirect to the sign-in page, which is a 200.
            if (answer.redirected || answer.status === 401) return t('You are signed out. Sign in and try again.');
            return answer.status === 409 ? announceDrawnForAnother() : '';
        } catch (err) {
            return '';
        } finally {
            clearTimeout(timer);
        }
    }
    function tell(form, name, submitter) {
        form.dispatchEvent(new CustomEvent(name, { bubbles: true, detail: { submitter: submitter || null } }));
    }
    // The same reason again renews the message that is up.
    function say(reason) {
        if (reason === said.reason && said.toast.renew()) return;
        said = { reason: reason, toast: showToast(reason, 'error') };
    }
    function send(form) {
        const address = addressOf(form);
        if (!address || !form.isConnected) return;
        useTokenOfNow(form);
        address.searchParams.set('page_owner', window.shelfPageOwner());
        const action = form.getAttribute('action');
        form.setAttribute('action', address.href);
        // submit() and not requestSubmit(): it raises no second submit event, so nothing
        // is asked twice, and there is none for Firefox to drop. It leaves out the pressed
        // button's own name and formaction; no plain form has either (tests/test_page_owner.py).
        HTMLFormElement.prototype.submit.call(form);
        // The browser has read the address. Scripts find some forms by it.
        if (action === null) form.removeAttribute('action');
        else form.setAttribute('action', action);
    }
    // On window, in the bubble phase: after every other listener.
    window.addEventListener('submit', async function(evt) {
        const form = evt.target;
        if (evt.defaultPrevented || (form.getAttribute('method') || '').toLowerCase() !== 'post') return;
        const address = addressOf(form);
        if (!address || address.origin !== location.origin) return;
        useTokenOfNow(form);
        if (form.hasAttribute('data-any-owner') || !window.shelfPageOwner()) return;
        evt.preventDefault();
        if (asking.has(form)) return;
        asking.add(form);
        // For the busy state in app.js, which reads a cancelled submit as "not sent".
        tell(form, 'shelf:form-held', evt.submitter);
        const reason = await reasonToStay();
        // Before the form goes out: Download Backup leaves this page open for the next press.
        asking.delete(form);
        if (reason) {
            tell(form, 'shelf:form-kept');
            say(reason);
        } else send(form);
    });
})();
