// What Shelf says to a screen reader: toasts, refusals, results.
//
// Two live regions, polite and assertive, hidden from the eye. Every message goes
// through shelfAnnounce, so there is one place that knows how to be heard:
// - A message is a new element, taken out again after a while. A region whose text
//   stays the same is silent, so the same sentence twice needs two elements.
// - A modal dialog makes the rest of the page inert, and a region there is silent. So
//   the regions live in the open modal dialog, and in <body> when there is none.
// - A region that arrives together with its text is often missed, so the text always
//   comes a moment later.
//
// showToast (app.js) calls it for every toast. A message on the page that a script
// fills or shows is marked data-announce="error" or "status", and the observer below
// speaks it. A message the server renders has role="alert" and no mark: the browser
// speaks an alert that is put into the page itself, and a mark would say it twice.
//
// Plain script with no dependencies, because Store Mode, setup and join load no app.js.
(function () {
    var SETTLE = 100;     // ms between a region's arrival, or a message, and the text
    var KEEP = 7000;      // ms a spoken text stays in its region
    var AFTER_LOAD = 500; // ms in which the reader is busy with the page itself

    var box = null, regions = {};
    var waiting = [];     // {text, urgent}, oldest first
    var timer = null, awake = false;

    function build() {
        box = document.createElement('div');
        box.className = 'sr-only';
        box.setAttribute('data-live-regions', '');
        ['polite', 'assertive'].forEach(function (tone) {
            var region = document.createElement('div');
            region.setAttribute('aria-live', tone);
            region.setAttribute('aria-relevant', 'additions');
            region.setAttribute('data-live', tone);
            box.appendChild(regions[tone] = region);
        });
    }

    // Put the regions where they are heard. True when they moved. A swap can have
    // taken away the dialog they were in, and they come back from that too.
    function place() {
        var open = Array.from(document.querySelectorAll('dialog[open]')).filter(function (d) {
            return d.matches(':modal');
        });
        var home = open.length ? open[open.length - 1] : document.body;
        if (box.parentNode === home) return false;
        // Old text must not arrive with the region, or it may be read again.
        regions.polite.replaceChildren();
        regions.assertive.replaceChildren();
        home.appendChild(box);
        return true;
    }

    function schedule() {
        if (awake && timer === null && waiting.length) timer = setTimeout(flush, SETTLE);
    }

    function flush() {
        timer = null;
        if (place()) { schedule(); return; }
        var now = waiting.splice(0);
        speak('assertive', now.filter(function (m) { return m.urgent; }));
        speak('polite', now.filter(function (m) { return !m.urgent; }));
    }

    // Messages of one moment arrive as one element, so none cuts off another.
    function speak(tone, messages) {
        if (!messages.length) return;
        var said = document.createElement('div');
        messages.forEach(function (m) {
            var line = document.createElement('p');
            line.textContent = m.text;
            said.appendChild(line);
        });
        regions[tone].appendChild(said);
        setTimeout(function () { said.remove(); }, KEEP);
    }

    function tidy(text) { return String(text || '').replace(/\s+/g, ' ').trim(); }

    // `urgent` interrupts what is being read: for errors only.
    window.shelfAnnounce = function (text, urgent) {
        text = tidy(text);
        if (!text) return;
        waiting.push({ text: text, urgent: !!urgent });
        schedule();
    };

    // --- Marked messages ---
    // Spoken when the element appears, is shown, or has its text written, also when the
    // words are the same: a second refused press gives the same refusal. Only its own
    // display counts, not that of what it stands in: going back to a settings tab
    // shows an old message again, and that is not news.
    var known = new WeakMap(); // element -> its text when last looked at, '' if hidden

    // `records` is what just changed on the page; without it nothing is spoken.
    function look(records) {
        var written = new Set();
        (records || []).forEach(function (r) {
            var from = r.type === 'childList' && r.target.closest('[data-announce]');
            if (from) written.add(from);
        });
        document.querySelectorAll('[data-announce]').forEach(function (el) {
            var text = getComputedStyle(el).display === 'none' ? '' : tidy(el.innerText);
            var before = known.get(el) || '';
            if (text === before && !written.has(el)) return;
            known.set(el, text);
            if (records) window.shelfAnnounce(text, el.getAttribute('data-announce') === 'error');
        });
    }

    function start() {
        build();
        place();
        // What the page came with is no news.
        look();
        // At once and not after a pause: a message cleared and set again to the same
        // words, a moment apart, is two changes, and both have to be seen.
        new MutationObserver(function (records) {
            place();
            look(records);
        }).observe(document.body, {
            subtree: true, childList: true, characterData: true,
            attributes: true, attributeFilter: ['open', 'hidden', 'style', 'class']
        });
        setTimeout(function () { awake = true; schedule(); }, AFTER_LOAD);
    }

    // After Alpine's first pass, which is deferred and so runs before this event.
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
})();
