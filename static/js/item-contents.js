// The contents of an issue, opened for changes (fragments/item_contents.html).
(function () {
    function within(el, selector) { return el && el.closest ? el.closest(selector) : null; }

    // --- The form that adds an article ---
    // Articles are typed one after the other, faster than the answers come. So Enter
    // empties the form at once and gives the title the focus, and the articles are sent
    // one at a time, in the order they were typed. When one is not saved, nothing behind
    // it is sent, and one line below the form names it and says why. It goes back into
    // the form only when its button is pressed: whoever types there may begin the next
    // article at any moment. Enter then sends it, and the others after it.
    var queues = new WeakMap(); // form -> its queue
    var out = new Set();        // the requests that are out from the section

    function queueOf(form) {
        if (!queues.has(form)) queues.set(form, {
            waiting: [],    // [{values, event, why, seen, unsure, tried}], the next one first
            sending: null,  // the one that is out
            saved: false,   // what its answer said
            stopped: false, // the first one was not saved, and the others wait for it
            shown: null,    // ... and it stands in the form
            presses: [],    // [{id, detail}], buttons pressed while something was out
        });
        return queues.get(form);
    }

    function addForm() { return document.querySelector('#item-contents form[data-contents-add]'); }

    function isBusy(queue) {
        return !!(out.size || queue.sending || queue.waiting.length && !queue.stopped);
    }

    function valuesOf(form) {
        return {
            title: form.elements.title.value,
            authors: form.elements.authors.value,
            pages: form.elements.pages.value,
        };
    }

    function isEmpty(form) {
        return !Object.values(valuesOf(form)).some(function (v) { return v.trim(); });
    }

    function fill(form, values) {
        ['title', 'authors', 'pages'].forEach(function (name) {
            form.elements[name].value = values ? values[name] : '';
        });
    }

    // The one line about what is not saved. When the form was emptied by hand, the
    // article that stood there is given up, and the line offers the next one.
    function tell(form, queue) {
        var place = form.querySelector('[data-contents-held]');
        queue.emptied = !!queue.shown && isEmpty(form);
        var first = queue.shown && !queue.emptied ? null : queue.waiting[0], words = [];
        var behind = queue.waiting.length - (first ? 1 : 0);
        place.replaceChildren();
        if (!queue.stopped || !queue.waiting.length) return;
        if (first) words.push(t('Not added yet: {title}')
            .replace('{title}', function () { return first.values.title || '…'; }) + '. ' + (first.why || ''));
        if (behind) words.push((behind === 1 ? t('{count} more article waits behind this one.')
            : t('{count} more articles wait behind this one.')).replace('{count}', behind));
        var text = document.createElement('p');
        text.className = 'text-sm wrap-anywhere ' + (first ? 'text-shelf-error' : 'text-shelf-muted');
        text.textContent = words.join(' ');
        place.append(text);
        if (!first) return;
        var button = document.createElement('button');
        button.type = 'button';
        button.dataset.contentsShow = '';
        button.className = 'mt-2 px-3 py-2 rounded-lg text-xs font-medium border border-shelf-border bg-shelf-card text-shelf-text hover:bg-shelf-hover transition-colors';
        button.textContent = t('Show it in the form');
        place.append(button);
    }

    function show(form, queue) {
        // What is half typed waits behind the others, until it is shown again.
        if (!isEmpty(form)) queue.waiting.push({values: valuesOf(form), why: t('You had not finished it.'), draft: true});
        queue.shown = queue.waiting.shift();
        fill(form, queue.shown.values);
        tell(form, queue);
        form.elements.title.focus();
    }

    // Why the one that was out is not saved.
    function whyNot(form, xhr) {
        var refusal = form.querySelector('[data-contents-message] [data-contents-refused]');
        if (refusal) {
            refusal.remove(); // the line says it
            return refusal.textContent;
        }
        if (xhr.status === 401) return t('You are signed out. Sign in and try again.');
        if (xhr.status && xhr.status < 500) return t('Shelf did not accept it.');
        return t('No answer came, so it may be saved already. Add it again: Shelf will not store it twice.');
    }

    // Whatever is next, once nothing is out: the articles, then the buttons that were
    // pressed meanwhile. In htmx's own queue both could be lost: an answer replaces the
    // list with its buttons, and what stands behind such a button is never sent.
    function sendNext() {
        var form = addForm();
        if (!form || !window.htmx) return;
        var queue = queueOf(form), one = queue.waiting[0];
        if (out.size || queue.sending) return;
        if (one && !queue.stopped && one.draft) {
            queue.stopped = true;
            tell(form, queue);
        }
        if (one && !queue.stopped) {
            queue.sending = queue.waiting.shift();
            queue.saved = false;
            var values = Object.assign({}, one.values);
            // The newest article on the page, the first time it was sent. If no answer
            // came, the server looks for the same article after that one.
            if (one.seen === undefined) one.seen = Math.max.apply(null, [0].concat(
                Array.from(document.querySelectorAll('#contents-list [data-article]'), function (el) {
                    return Number(el.dataset.article);
                })));
            if (one.unsure) {
                values.seen = one.seen;
                values.tried = JSON.stringify(one.tried);
            }
            htmx.ajax('POST', form.getAttribute('hx-post'), {
                source: form, event: one.event, values: values,
            }).catch(function () {});
            return;
        }
        var press = queue.presses.shift(), button = press && document.getElementById(press.id);
        if (button) {
            htmx.process(button); // a new list is only bound when it settles, a little later
            button.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true, detail: press.detail}));
        }
        if (press && !out.size) sendNext();
    }

    document.addEventListener('contents-added', function (evt) {
        if (queues.has(evt.target)) queues.get(evt.target).saved = true;
    });

    // Before htmx, which would read the fields when the request goes out. The form is
    // `novalidate`, or htmx would refuse to send it once it is empty again.
    document.addEventListener('submit', function (evt) {
        var form = evt.target;
        if (!form.matches || !form.matches('form[data-contents-add]') || !window.htmx) return;
        evt.preventDefault();
        evt.stopPropagation();
        var queue = queueOf(form), title = form.elements.title;
        if (!title.value.trim()) title.value = '';
        if (!form.checkValidity()) {
            // The second press of two finds the form empty, and that is no mistake.
            if (!queue.sending || !isEmpty(form)) form.reportValidity();
            return;
        }
        var one = {values: valuesOf(form), event: evt};
        if (queue.shown) {
            one.seen = queue.shown.seen;
            one.unsure = queue.shown.unsure;
            one.tried = queue.shown.tried;
            queue.waiting.unshift(one);
            queue.shown = null;
            queue.stopped = false;
        } else {
            queue.waiting.push(one);
        }
        fill(form);
        title.focus();
        tell(form, queue);
        sendNext();
    }, true);

    document.addEventListener('input', function (evt) {
        var form = evt.target.form, queue = form && queues.get(form);
        if (!queue || !queue.shown || isEmpty(form) === queue.emptied) return;
        // What is typed into an empty form is another article, and no correction of the
        // one that stood there and may be saved.
        if (isEmpty(form)) queue.shown.tried = [];
        tell(form, queue);
    });

    // Leaving would lose them, and the empty form looks as if all were saved. Shelf asks
    // nowhere else, and not here for text that nobody has entered yet.
    window.addEventListener('beforeunload', function (evt) {
        var form = addForm(), queue = form && queues.get(form);
        if (queue && (queue.sending || queue.waiting.length || queue.shown && !isEmpty(form))) evt.preventDefault();
    });

    // The list answers an added article with itself. Meanwhile the form of one article
    // may be open in it: that stays, and its own answer brings the whole list.
    document.addEventListener('htmx:beforeSwap', function (evt) {
        if (evt.target.id === 'contents-list' && evt.target.querySelector('[data-contents-form]')
            && queues.has(evt.detail.requestConfig.elt)) evt.detail.shouldSwap = false;
    });

    // --- A refusal ---
    // An old one goes when its form is sent again. A new one names the field it is
    // about, which gets the focus, unless the person has moved on.
    var sent = new WeakMap(); // form -> where the focus was, and the text there

    document.addEventListener('htmx:beforeRequest', function (evt) {
        var form = evt.target, at = document.activeElement;
        if (evt.defaultPrevented || !within(form, '#item-contents')) return;
        out.add(evt.detail.xhr);
        var message = form.querySelector('[data-contents-message]');
        if (message) message.replaceChildren();
        sent.set(form, {at: at, value: at && at.value});
    });

    document.addEventListener('htmx:afterRequest', function (evt) {
        if (out.delete(evt.detail.xhr)) setTimeout(sendNext); // htmx lets go of it after this event
        var form = evt.target, was = sent.get(form), at = document.activeElement;
        if (!was || evt.detail.requestConfig.elt !== form) return;
        sent.delete(form);
        var free = at === document.body || at === was.at && at.value === was.value;
        var queue = queues.get(form);
        if (queue) {
            var one = queue.sending;
            queue.sending = null;
            if (!queue.saved) {
                one.why = whyNot(form, evt.detail.xhr);
                one.tried = one.tried || [];
                if (!evt.detail.xhr.status || evt.detail.xhr.status >= 500) {
                    one.unsure = true;
                    one.tried = [one.values].concat(one.tried).slice(0, 20); // the newest first
                }
                queue.waiting.unshift(one);
                queue.stopped = true;
                queue.presses = queue.presses.filter(function (p) { return p.id !== 'contents-done'; });
                tell(form, queue);
            }
            return;
        }
        var place = form.matches('[data-contents-read]') ? document.getElementById('contents-preview') : form;
        var refusal = place && place.querySelector('[data-contents-refused]');
        if (!refusal || !free) return;
        var field = form.elements[refusal.dataset.contentsRefused] || form.querySelector('[type="submit"]');
        if (field) field.focus();
    });

    // --- Nothing typed is thrown away without a question ---
    function corrected(section) {
        return Array.from(section.querySelectorAll('#contents-preview input')).some(function (el) {
            return el.type === 'checkbox' ? el.checked !== el.defaultChecked : el.value !== el.defaultValue;
        });
    }

    function mayClose(section) {
        var form = section.querySelector('form[data-contents-add]');
        var text = section.querySelector('#contents-paste-text');
        var typed = !isEmpty(form) || queueOf(form).waiting.length || text.value.trim() || corrected(section);
        return !typed || confirm(t('What you typed here and did not add will be lost. Close the contents?'));
    }

    document.addEventListener('htmx:confirm', function (evt) {
        var el = evt.detail.elt, section = within(el, '#item-contents');
        if (!section) return;
        var form = addForm(), by = evt.detail.triggeringEvent;
        if (form && el.id && isBusy(queueOf(form))) { // Done, or a button of the list
            evt.preventDefault();
            queueOf(form).presses.push({id: el.id, detail: by ? by.detail : 0});
        } else if (el.matches('[data-contents-done]')) {
            if (!mayClose(section)) evt.preventDefault();
        } else if (el.matches('[data-contents-read]') && corrected(section)
            && !confirm(t('Reading the list again replaces what you corrected below. Read it again?'))) {
            evt.preventDefault();
        }
    });

    // --- Buttons that send nothing ---
    document.addEventListener('click', function (evt) {
        var section = within(evt.target, '#item-contents');
        if (!section) return;
        var form = section.querySelector('form[data-contents-add]');
        if (within(evt.target, '[data-contents-show]')) {
            show(form, queueOf(form));
        } else if (within(evt.target, '[data-contents-to-add]')) {
            form.elements.title.focus({preventScroll: true});
            form.scrollIntoView({block: 'center'});
        } else if (within(evt.target, '[data-contents-no-pages]')) {
            var kept = [];
            section.querySelectorAll('#contents-preview fieldset[data-front]').forEach(function (row) {
                var pages = row.querySelector('[name^="pages-"]');
                if (pages.value !== pages.defaultValue) {
                    kept.push(Number(pages.name.slice('pages-'.length)) + 1);
                    return;
                }
                // The text it stood in front of, which Swap may have moved.
                var text = row.querySelector(row.dataset.swapped ? '[name^="authors-"]' : '[name^="title-"]');
                text.value = pages.value + ' ' + text.value;
                pages.value = '';
            });
            var place = within(evt.target, '[data-contents-front]');
            if (kept.length) {
                var note = document.createElement('p');
                note.className = 'text-sm wrap-anywhere';
                note.textContent = t('You changed the pages of these articles, so their numbers were not put back: {list}')
                    .replace('{list}', kept.join(', '));
                place.replaceChildren(note);
                shelfAnnounce(note.textContent);
            } else {
                place.remove();
            }
            document.getElementById('contents-preview-head').focus();
        } else if (within(evt.target, '[data-contents-swap]')) {
            section.querySelectorAll('#contents-preview fieldset').forEach(function (row) {
                var title = row.querySelector('[name^="title-"]'), author = row.querySelector('[name^="authors-"]');
                if (!author.value.trim()) return; // or the article would have no title
                var text = title.value;
                title.value = author.value;
                author.value = text;
                row.dataset.swapped = row.dataset.swapped ? '' : '1';
            });
        }
    });
})();
