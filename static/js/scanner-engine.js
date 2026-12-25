// Shared barcode-scanner engine, consumed by the scan page and the store PWA.
//
// Framework-free on purpose: the store shell must run offline and loads no
// client-side framework at all. This module owns engine selection,
// construction and teardown only — decode dedupe, toasts and page state stay with the caller.
//
// Contract:
//   window.createBarcodeScanner({ html5ElId, videoEl, html5Config, onDecode })
//     -> { engine: 'zxing'|'html5-qrcode', start(), stop(), pause(), resume() }
//
//   start() returns a Promise. It resolves true when the camera is live and
//   false when stop() cancelled it first. It rejects only when a start that is
//   still wanted fails, after ending any track it got; the page handles the
//   error UX. A start() while one is in flight returns the SAME promise.
//   stop() covers a start in flight: a stream that arrives later is ended and
//   never shown, and stop() does not wait for it.
//   Each start owns only its own stream. A cancelled one never touches the
//   stream or the picture of a newer one.
//   onDecode is never called after stop(), nor while paused.
//   resume() on a live ZXing scanner is a start: stop() cancels it too, and it
//   rejects if the camera cannot be opened again.
//   Leaving the page (pagehide) is a stop, also for a scanner that was made
//   but not yet started.
//   stop() and pause() never reject, and all three are safe no-ops when the
//   engine is idle. Strategies never touch page state and never raise toasts.
//
//   html5-qrcode opens the camera itself, so a cancelled start may light it for
//   the moment until the library hands it over.
(function () {
    'use strict';

    // @zxing/browser UMD exports as ZXingBrowser (not ZXing).
    // DecodeHintType isn't re-exported — use the numeric enum values
    // from @zxing/library: POSSIBLE_FORMATS=2, TRY_HARDER=3.
    var HINT_POSSIBLE_FORMATS = 2;
    var HINT_TRY_HARDER = 3;

    function isIosDevice() {
        var ua = navigator.userAgent;
        return /iPad|iPhone|iPod/.test(ua) || (ua.includes('Macintosh') && 'ontouchend' in document);
    }

    function resolveEl(ref) {
        return typeof ref === 'string' ? document.getElementById(ref) : ref;
    }

    function endTracks(stream) {
        if (!stream) return;
        stream.getTracks().forEach(function (track) {
            try { track.stop(); } catch (e) {}
        });
    }

    // Calls fn now. Neither a throw nor a rejection gets out.
    function quietly(fn) {
        try {
            return Promise.resolve(fn()).catch(function () {});
        } catch (e) {
            return Promise.resolve();
        }
    }

    // Every run that is starting or live, for the one pagehide listener.
    var runs = new Set();
    var departures = 0;
    window.addEventListener('pagehide', function () {
        departures += 1;
        runs.forEach(function (run) { run.stop(); });
    });

    // The part of the contract both engines share. `open(run)` asks for the
    // camera and resolves when it is live; it must end what it got if
    // run.cancelled was set meanwhile. `release(run)` ends what a run holds.
    function createLifecycle(opts, open, release) {
        var current = false;
        var paused = false;
        var started = false;
        var madeAt = departures;

        function drop(run) {
            runs.delete(run);
            if (current === run) current = false;
            return release(run);
        }

        function stop() {
            if (!current) return Promise.resolve();
            current.cancelled = true;
            return drop(current);
        }

        function start() {
            if (current && !current.live) return current.promise;
            // The page was left between making this scanner and starting it.
            var left = !started && madeAt !== departures;
            started = true;
            if (left) return Promise.resolve(false);

            stop();
            paused = false;
            var run = {
                cancelled: false,
                live: false,
                stop: stop,
                report: function (text) {
                    if (current === run && !paused) opts.onDecode(text);
                }
            };
            current = run;
            runs.add(run);
            run.promise = Promise.resolve().then(function () {
                if (!run.cancelled) return open(run);
            }).then(function () {
                run.live = !run.cancelled;
                return run.live;
            }).catch(function (err) {
                if (run.cancelled) return false;
                drop(run);
                throw err;
            });
            return run.promise;
        }

        return {
            start: start,
            stop: stop,
            current: function () { return current; },
            setPaused: function (value) { paused = value; }
        };
    }

    // Resolves once the run's box is on screen, or after about a second. The
    // library measures its box when it starts, and Alpine shows an element a
    // moment after the state that opens it. Measured too early, the picture is
    // 0 px wide and nothing is read.
    function onScreen(run) {
        return new Promise(function (resolve) {
            var frames = 60;
            (function look() {
                if (run.cancelled || run.box.offsetWidth || !frames) return resolve();
                frames -= 1;
                requestAnimationFrame(look);
            })();
        });
    }

    var boxCount = 0;

    function createHtml5Engine(opts) {
        // The library's start() resolves before the picture plays, and its
        // stop() fails until then. So a run that ends earlier has its tracks
        // ended at once, and the library is stopped when the video plays.
        function finish(run) {
            return quietly(function () { return run.handle.stop(); })
                .then(function () { run.box.remove(); });
        }

        function release(run) {
            if (!run.box) return Promise.resolve();
            if (!run.video) {
                run.box.remove();
                return Promise.resolve();
            }
            endTracks(run.video.srcObject);
            if (run.playing) return finish(run);
            // Taking a video out of the page while its play() is pending raises
            // an uncaught error, so it is only hidden here.
            run.box.style.display = 'none';
            return Promise.resolve();
        }

        function open(run) {
            // A child for each run, so two runs never share an element.
            run.box = document.createElement('div');
            boxCount += 1;
            run.box.id = opts.html5ElId + '-run-' + boxCount;
            document.getElementById(opts.html5ElId).appendChild(run.box);
            // The library writes the width it can use into qrbox, and that is 0 for
            // a box that is not shown. A copy keeps it out of the next run.
            var config = Object.assign({}, opts.html5Config);
            if (typeof config.qrbox === 'object') config.qrbox = Object.assign({}, config.qrbox);
            // Given an aspect ratio, the library applies it to a stream it has not
            // handed over yet, and leaves that camera on if this fails. So it goes
            // into the camera request. These constraints replace start()'s own.
            if (config.aspectRatio) {
                config.videoConstraints = { facingMode: 'environment', aspectRatio: config.aspectRatio };
                delete config.aspectRatio;
            }
            return onScreen(run).then(function () {
                if (run.cancelled) return;
                run.handle = new Html5Qrcode(run.box.id);
                return run.handle.start(
                    { facingMode: 'environment' },
                    config,
                    run.report,
                    function () { /* per-frame decode misses are normal */ }
                );
            }).then(function () {
                if (!run.handle) return;
                run.video = run.box.querySelector('video');
                run.video.addEventListener('playing', function () {
                    run.playing = true;
                    if (run.cancelled) finish(run);
                }, { once: true });
                if (run.cancelled) release(run);
            });
        }

        var life = createLifecycle(opts, open, release);
        return {
            engine: 'html5-qrcode',
            start: life.start,
            stop: life.stop,

            pause: function () {
                life.setPaused(true);
                return quietly(function () { return life.current().handle.pause(true); });
            },

            resume: function () {
                life.setPaused(false);
                return quietly(function () { return life.current().handle.resume(); });
            }
        };
    }

    function createZxingEngine(opts) {
        function release(run) {
            endTracks(run.stream);
            if (run.controls) {
                // On a camera with a torch this returns a promise that can reject.
                quietly(function () { return run.controls.stop(); });
                run.controls = false;
            }
            var video = run.video;
            if (!video) return Promise.resolve();
            // The library clears the video whatever it shows, and may have done so
            // before this. If a newer run shows its picture there, put it back.
            var newer = Array.from(runs).find(function (other) {
                return other !== run && other.stream && other.video === video;
            });
            if (!newer) {
                video.srcObject = null;
            } else if (video.srcObject !== newer.stream) {
                video.srcObject = newer.stream;
                quietly(function () { return video.play(); });
            }
            return Promise.resolve();
        }

        function open(run) {
            var formats = ZXingBrowser.BarcodeFormat;
            var hints = new Map();
            hints.set(HINT_POSSIBLE_FORMATS, [
                formats.EAN_13,
                formats.UPC_A,
                formats.EAN_8,
                formats.UPC_E,
                formats.CODE_128
            ]);
            hints.set(HINT_TRY_HARDER, true);

            var reader = new ZXingBrowser.BrowserMultiFormatReader(hints, {
                delayBetweenScanAttempts: 100,
                delayBetweenScanSuccess: 250
            });

            var constraints = {
                audio: false,
                video: {
                    width: { ideal: 1920 },
                    height: { ideal: 1080 },
                    facingMode: { ideal: 'environment' }
                }
            };

            return navigator.mediaDevices.getUserMedia(constraints).then(function (stream) {
                run.stream = stream;
                if (run.cancelled) {
                    release(run);
                    return;
                }
                run.video = resolveEl(opts.videoEl);
                return reader.decodeFromStream(stream, run.video, function (result) {
                    if (result) run.report(result.getText());
                }).then(function (controls) {
                    // BrowserMultiFormatReader in @zxing/browser 0.1.5 has no
                    // reset(); teardown is this IScannerControls handle.
                    run.controls = controls;
                    if (run.cancelled) release(run);
                });
            });
        }

        var life = createLifecycle(opts, open, release);
        return {
            engine: 'zxing',
            start: life.start,
            stop: life.stop,

            // ZXing has no native pause: gate the decode callback instead.
            pause: function () {
                life.setPaused(true);
                return Promise.resolve();
            },

            resume: function () {
                if (life.current().live) return life.start();
                life.setPaused(false);
                return Promise.resolve();
            }
        };
    }

    // A desktop webcam: the primary pointer is a mouse or touchpad. html5-qrcode
    // opens it at the browser's default (often 640x480) and decodes only the
    // small qrbox, which a fixed-focus webcam rarely resolves an EAN-13 in.
    // ZXing asks for 1080p and decodes the whole frame with TRY_HARDER.
    // Only the primary pointer counts: a laptop with a touch screen, or a
    // Windows PC whose drivers report touch points, is still a webcam desk.
    function isDesktop() {
        if (!window.matchMedia) return false;
        return window.matchMedia('(pointer: fine)').matches && window.matchMedia('(hover: hover)').matches;
    }

    window.createBarcodeScanner = function (opts) {
        var zxing = isIosDevice() || isDesktop();
        // One line in the console says which engine a device got, for support.
        if (window.console && console.info) console.info('[scanner] engine: ' + (zxing ? 'zxing' : 'html5-qrcode'));
        return zxing ? createZxingEngine(opts) : createHtml5Engine(opts);
    };
})();
