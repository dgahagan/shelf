// The form for an issue typed by hand (fragments/periodical_issue_form.html).
//
// After a save the publication, the location and the rest stay, and the fields of
// the issue are emptied for the next one. The server says so with `issue-saved`:
// an issue that was here already changed nothing, so its fields stay too.
(function () {
    var sent = new WeakMap();  // form -> what its newest request took along

    function formOf(evt) {
        var el = evt.target;
        return el && el.matches && el.matches('form[data-issue-form]') ? el : null;
    }

    // The pressed button is disabled during the request, which drops its focus to
    // <body>. Not on Scan: scan-queue.js decides there, and with the camera in use
    // the focus must stay out of this form.
    function lostFocus(form) {
        return document.activeElement === document.body && form.dataset.issueForm !== 'panel';
    }

    document.addEventListener('htmx:beforeRequest', function (evt) {
        var form = formOf(evt);
        if (!form || evt.defaultPrevented) return;
        form.querySelector('[data-issue-message]').replaceChildren();
        var at = document.activeElement;
        sent.set(form, {
            fields: Array.from(form.querySelectorAll('[data-per-issue]')).map(function (el) {
                return { el: el, value: el.value };
            }),
            // Enter leaves the focus in the field it was pressed in.
            at: form.contains(at) ? at : null,
            value: at && at.value,
        });
    });

    document.addEventListener('issue-saved', function (evt) {
        var form = formOf(evt), was = form && sent.get(form);
        if (!was) return;
        var stayed = form.dataset.issueForm !== 'panel' && was.at === document.activeElement
            && was.at.value === was.value;
        // What was typed while the answer was out belongs to the next issue.
        was.fields.forEach(function (f) { if (f.el.value === f.value) f.el.value = ''; });
        if (stayed || lostFocus(form)) was.fields[0].el.focus();
        // From here on the publication is the one the form fills in.
        var title = form.querySelector('[name="publication_title"]');
        title.defaultValue = title.value;
        ofPublication(form).forEach(function (el) { el.dataset.filled = el.dataset.first = el.value; });
    });

    document.addEventListener('htmx:afterRequest', function (evt) {
        var form = formOf(evt);
        if (!form) return;
        if (evt.detail.requestConfig.elt !== form) {  // Look up title: its button was replaced
            var button = form.querySelector('#issn-look-up');
            if (document.activeElement !== document.body || !button) return;
            if (!lostFocus(form)) button.focus();
            else form.querySelector(form.querySelector('[data-lookup-found]')
                ? '[name="volume"]' : '[name="publication_issn"]').focus();
            return;
        }
        // After any other answer the button gets the focus back, for another try.
        if (lostFocus(form)) form.querySelector('[type="submit"]').focus();
    });

    // --- Another publication ---
    // The ISSN, publisher and language that the form filled in belong to the title it
    // filled in. With another title they go, or the issue would be filed under the
    // first one; with the first title they come back. A title chosen from the list
    // brings its own ISSN. What the person typed there stays, and the server refuses
    // two that disagree. Not in the edit form: there another title is a correction.
    function ofPublication(form) {
        return Array.from(form.querySelectorAll('[name="publication_issn"], [name="publisher"], [name="language"]'));
    }

    function plain(title) { return title.trim().replace(/\s+/g, ' ').toLowerCase(); }

    document.addEventListener('input', function (evt) {
        var title = evt.target, form = title.form;
        if (title.name !== 'publication_title' || !form || !form.matches('[data-issue-form]')
            || form.dataset.issueForm === 'edit') return;
        var wanted = plain(title.value), first = plain(title.defaultValue);
        var known = Array.from(title.list ? title.list.options : []).filter(function (o) {
            return plain(o.value) === wanted;
        });
        ofPublication(form).forEach(function (el) {
            if (el.dataset.filled === undefined) el.dataset.filled = el.dataset.first = el.defaultValue;
            if (el.value !== el.dataset.filled) return;
            var value = '';
            if (wanted === first) value = el.dataset.first;
            else if (el.name === 'publication_issn' && known.length === 1) value = known[0].text.replace(/^ISSN /, '');
            el.value = el.dataset.filled = value;
        });
    });
})();
