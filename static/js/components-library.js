// Registered Alpine components (CSP-build compatible) — library pages.
//
// See components.js for the pattern: the Alpine CSP build cannot evaluate
// arrow functions, template literals, or globals in template attributes,
// so any logic needing those lives here as Alpine.data components.

document.addEventListener('alpine:init', function () {

    // sharing.html — the one-time invite link. The token arrives as a data
    // attribute of the create response; the link is built here, with the
    // base path, never as a string in Python (G58). Empty binds to null (G59).
    Alpine.data('inviteLink', function () {
        return {
            link: null,
            copied: false,
            init() {
                var token = this.$el.dataset.token;
                this.link = token ? location.origin + shelfUrl('/join/' + token) : null;
            },
            copy() {
                var self = this;
                if (!self.link) { return; }
                self.copied = false;
                copyLink(self.link).then(function (copied) {
                    if (!copied) return;
                    self.copied = true;
                    clearTimeout(self.timer);
                    self.timer = setTimeout(function () { self.copied = false; }, 1500);
                });
            }
        };
    });

    // fragments/trash_list.html — bulk-restore selection. The checkboxes are
    // plain DOM inputs (no x-model); the count is derived from the DOM, so a
    // swapped-in fragment, which re-inits this component, starts at 0.
    Alpine.data('trashSelection', function () {
        return {
            count: 0,
            // A reload or Back can restore ticked boxes; start from them.
            init() {
                this.recount();
            },
            boxes() {
                return this.$root.querySelectorAll('input[name="item_id"]');
            },
            recount() {
                var n = 0;
                this.boxes().forEach(function (b) { if (b.checked) { n += 1; } });
                this.count = n;
            },
            selectAll() {
                this.boxes().forEach(function (b) { b.checked = true; });
                this.recount();
            },
            clear() {
                this.boxes().forEach(function (b) { b.checked = false; });
                this.recount();
            }
        };
    });

    // logs.html — auto-refresh. Every 10s the page fetches its own address and
    // swaps the inside of #log-panel, so the box, the scroll position and a
    // half-typed search stay as they are.
    Alpine.data('logsPage', function () {
        return {
            auto: false,
            interval: null,
            run: 0,        // goes up when the box is ticked or unticked
            busy: false,   // a request is out
            failed: false, // the last refresh failed, and a toast said so
            init() {
                this.$watch('auto', (on) => {
                    this.run += 1;
                    this.failed = false;
                    clearInterval(this.interval);
                    if (on) this.interval = setInterval(() => this.refresh(), 10000);
                });
            },
            refresh() {
                if (this.busy) return;
                var self = this;
                var run = this.run;
                this.busy = true;
                fetch(location.href, {cache: 'no-store'})
                    .then(function (r) {
                        if (!r.ok) throw new Error('HTTP ' + r.status);
                        // An expired session follows its redirect to the sign-in page, a 200.
                        if (r.redirected) throw new Error('signed out');
                        return r.text();
                    })
                    .then(function (html) {
                        if (run !== self.run) return;
                        var fresh = new DOMParser().parseFromString(html, 'text/html').getElementById('log-panel');
                        if (!fresh) throw new Error('no log panel');
                        self.show(fresh);
                        self.failed = false;
                    })
                    .catch(function () {
                        if (run !== self.run || self.failed) return;
                        self.failed = true;
                        showToast(t('Could not refresh the log'), 'error');
                    })
                    .finally(function () { self.busy = false; });
            },
            show(fresh) {
                var panel = document.getElementById('log-panel');
                // The table is absent while no entry matches.
                var table = panel.querySelector('[data-log-scroll]');
                var left = table ? table.scrollLeft : 0;
                var focused = panel.contains(document.activeElement) ? document.activeElement.id : '';
                panel.replaceChildren.apply(panel, Array.from(fresh.childNodes));
                table = panel.querySelector('[data-log-scroll]');
                if (table) table.scrollLeft = left;
                var link = focused && document.getElementById(focused);
                if (link) link.focus({preventScroll: true});
            }
        };
    });

});
