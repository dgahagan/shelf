// A sound for the result of a scan, on the Scan and Shelf Fill pages.
//
// Plain script, no Alpine: the audio context belongs to the page, not to a
// component (G91). app.js loads after this file, so its functions
// (scanCardOutcome, scanReplyCard, isScanRequest) may be called from a handler
// here, never while this file loads.

// The three sounds differ in number of notes and in length, so they can be told
// apart where a small speaker loses the pitch. `done` is the shortest: it is
// heard most. Notes are [Hz, ms]; `gap` is the silence between them, in ms.
var SCAN_SOUNDS = {
    done: { gap: 0, notes: [[988, 100]] },
    look: { gap: 70, notes: [[740, 120], [740, 120]] },
    failed: { gap: 70, notes: [[494, 160], [440, 160], [392, 160]] }
};

// The sound for a scanCardOutcome. It reads only the flags, so a status added
// later sounds the way its card is coloured. No outcome is a failure.
function scanSoundFor(outcome) {
    if (outcome && outcome.ok) return 'done';
    if (outcome && (outcome.warn || outcome.info)) return 'look';
    return 'failed';
}

var playScanSound = (function () {
    var KEY = 'shelf_scan_sounds';  // 'off' or absent; per device
    var VOLUME = 0.3;
    var RAMP = 0.01;   // seconds; a note that starts or ends at once clicks
    var REST = 0.15;   // seconds after a sound, so two in a row stay two
    var ctx = null;
    var freeAt = 0;    // context time at which the last sound and its rest end
    var unsaved = null;  // the choice, when storage refused it; wins on this page

    function soundsOn() {
        if (unsaved !== null) return unsaved;
        try { return localStorage.getItem(KEY) !== 'off'; } catch (e) { return true; }
    }

    function setSoundsOn(on) {
        try {
            if (on) localStorage.removeItem(KEY);
            else localStorage.setItem(KEY, 'off');
            unsaved = null;
        } catch (e) {
            unsaved = on;
        }
    }

    // A browser starts audio only from the reader's own gesture, and suspends it
    // again when a phone opens the camera or locks. So every gesture calls this.
    // The promise settles when the context has answered, and never rejects.
    function unlock() {
        try {
            if (!soundsOn()) return Promise.resolve();
            if (!ctx || ctx.state === 'closed') {
                var Context = window.AudioContext || window.webkitAudioContext;
                if (!Context) return Promise.resolve();
                ctx = new Context();
                freeAt = 0;
            }
            if (ctx.state === 'running') return Promise.resolve();
            return Promise.resolve(ctx.resume()).catch(function () {});
        } catch (e) {
            return Promise.resolve();
        }
    }

    // A sound already scheduled would still play after the switch goes off.
    // Closing the context drops it; unlock() makes a new one when it is needed.
    function silence() {
        var old = ctx;
        ctx = null;
        try {
            if (old) Promise.resolve(old.close()).catch(function () {});
        } catch (e) {}
    }

    ['click', 'touchend', 'keydown'].forEach(function (type) {
        document.addEventListener(type, unlock, true);
    });

    // Never throws: a sound must not break the scan it reports. A sound due while
    // the context is not running is dropped, not queued: later it would seem to
    // answer another scan.
    function play(kind) {
        try {
            if (!soundsOn() || !ctx || ctx.state !== 'running') return;
            var sound = SCAN_SOUNDS[kind];
            var at = Math.max(ctx.currentTime, freeAt);
            sound.notes.forEach(function (note, i) {
                if (i) at += sound.gap / 1000;
                var end = at + note[1] / 1000;
                var osc = ctx.createOscillator();
                var gain = ctx.createGain();
                osc.connect(gain);
                gain.connect(ctx.destination);
                osc.frequency.value = note[0];
                gain.gain.setValueAtTime(0, at);
                gain.gain.linearRampToValueAtTime(VOLUME, at + RAMP);
                gain.gain.setValueAtTime(VOLUME, end - RAMP);
                gain.gain.linearRampToValueAtTime(0, end);
                osc.start(at);
                osc.stop(end);
                at = end;
            });
            freeAt = at + REST;
        } catch (e) {}
    }

    // --- The switch (fragments/scan_sounds_toggle.html) ---
    var box = document.getElementById('scan-sounds');
    if (box) {
        // Another tab may have turned the sounds off.
        var showChoice = function () {
            box.checked = soundsOn();
            if (!box.checked) silence();
        };
        showChoice();
        window.addEventListener('pageshow', showChoice);
        window.addEventListener('storage', showChoice);
        box.addEventListener('change', function () {
            setSoundsOn(box.checked);
            // A sample. The click's own unlock() ran while the switch was still
            // off, and a new context is not running until resume() settles.
            if (box.checked) unlock().then(function () { play('done'); });
            else silence();
        });
    }

    return play;
})();

// Typed and hardware-scanner scans, and the follow-ups of a scan card. The camera
// paths call playScanSound themselves, at the end of onScan. Each sound is read
// from its own request's reply, not from the first card in the list, so a reply
// swapped in a moment later cannot change it. A deliberate abort plays nothing.
document.body.addEventListener('htmx:beforeSend', function (evt) {
    var d = evt.detail;
    if (!d || !d.xhr || !isScanRequest(d)) return;
    var xhr = d.xhr, target = d.target;
    // Read now: the swap replaces the target. A card that replaces one on Shelf
    // Fill still owes the item its place (scanCardOutcome), but Restore asks only
    // for the item back.
    var needsPlacement = !!(target && target.classList.contains('scan-result') &&
        target.closest('#shelf-fill-results')) &&
        d.requestConfig.path.indexOf(shelfUrl('/api/trash/')) === -1;
    function failed() { playScanSound('failed'); }
    xhr.addEventListener('load', function () {
        var card = xhr.status >= 200 && xhr.status < 300 ? scanReplyCard(xhr.responseText) : null;
        playScanSound(scanSoundFor(card ? scanCardOutcome(card, needsPlacement) : null));
    }, { once: true });
    xhr.addEventListener('error', failed, { once: true });
    xhr.addEventListener('timeout', failed, { once: true });
});
