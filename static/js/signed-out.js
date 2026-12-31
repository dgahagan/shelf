/*
 * Clear this device's copy of the library after a sign-out.
 *
 * Store Mode keeps the library's titles in localStorage, and the service
 * worker keeps a copy of the Store page. Both would outlive the session.
 * The page shown right after a sign-out loads this file; it removes both.
 *
 * Kept on purpose:
 *   - shelf-store-queue: scans not sent yet. They exist nowhere else.
 *   - shelf-store-not-saved: barcodes of old scans that were not saved, the same.
 *   - every display preference. They hold no library data.
 *   - the files the worker holds. It fills them only at install, so without
 *     them offline Store would stay broken until the next release.
 *
 * Never load this on an ordinary visit to /login. An expired session lands
 * there too, and would then wipe the offline list from a phone in a shop.
 *
 * The prefixes must match store.js and sw.js
 * (tests/test_signed_out_script.py checks them).
 */
(function () {
    'use strict';

    var DATA_PREFIXES = ['shelf-store-data', 'shelf-store-elsewhere'];
    var CACHE_PREFIX = 'shelf-store-';

    // Two separate halves: one that fails must not stop the other.
    try {
        // Collect first: removing a key while walking shifts the rest.
        var doomed = [];
        for (var i = 0; i < localStorage.length; i++) {
            var key = localStorage.key(i);
            if (key && DATA_PREFIXES.some(function (p) { return key.indexOf(p) === 0; })) doomed.push(key);
        }
        doomed.forEach(function (k) { localStorage.removeItem(k); });
    } catch (e) { /* storage unavailable */ }

    var cleared = Promise.resolve();
    try {
        // Absent on a plain-HTTP address, where no worker runs either.
        if (window.caches) {
            var storeUrl = shelfUrl('/store');
            cleared = caches.keys().then(function (names) {
                return Promise.all(names.filter(function (n) {
                    return n.indexOf(CACHE_PREFIX) === 0;
                }).map(function (n) {
                    return caches.open(n).then(function (c) { return c.delete(storeUrl); });
                }));
            });
        }
    } catch (e) { /* storage unavailable */ }

    // Whether or not the cleanup worked, take the flag out of the history.
    // Back to this page after the next sign-in must not clear the new list.
    cleared.catch(function () { /* storage unavailable */ }).then(function () {
        // The proxy's notice is at /logout and has no flag to remove.
        if (new URLSearchParams(location.search).get('signed_out') !== '1') return;
        history.replaceState(null, '', shelfUrl('/login'));
    });
})();
