// Framework-free webcam capture module, consumed by the intake page's
// viewfinder (desktop browsers where the HTML `capture` attribute is
// unsupported). Mirrors scanner-engine.js: this module owns getUserMedia
// acquisition/teardown and frame grabbing only — UI, toasts and page state
// stay with the caller.
//
// Contract:
//   window.createPhotoCapture({ videoEl })
//     -> { start(), stop(), grab(), active() }
//
//   start() returns a Promise. It resolves true when the picture is live and
//   false when stop() cancelled it first. It rejects only when a start that is
//   still wanted fails, after ending any track it got; the caller handles the
//   error UX. A start() while one is in flight returns the SAME promise.
//   stop() covers a start in flight: a stream that arrives later is ended and
//   never shown. It never rejects, does not wait for the browser, and is a safe
//   no-op when idle.
//   Each start owns only its own stream. A cancelled one never touches the
//   stream or the picture of a newer one.
//   Leaving the page (pagehide) is a stop.
//   grab() rejects if there is no live stream. Never touches page state, never
//   raises toasts.
(function () {
    'use strict';

    function resolveEl(ref) {
        return typeof ref === 'string' ? document.getElementById(ref) : ref;
    }

    function stopStream(s) {
        if (!s) return;
        s.getTracks().forEach(function (track) {
            try { track.stop(); } catch (e) {}
        });
    }

    // Every run that is starting or live, for the one pagehide listener.
    var runs = new Set();
    window.addEventListener('pagehide', function () {
        runs.forEach(function (run) { run.stop(); });
    });

    window.createPhotoCapture = function (opts) {
        var video = resolveEl(opts.videoEl);
        // The run that is starting or live: { cancelled, live, stream, promise, stop }.
        var current = false;

        function release(run) {
            runs.delete(run);
            if (current === run) current = false;
            stopStream(run.stream);
            if (run.stream && video.srcObject === run.stream) video.srcObject = null;
        }

        function stop() {
            if (current) {
                current.cancelled = true;
                release(current);
            }
            return Promise.resolve();
        }

        function start() {
            if (current && !current.live) return current.promise;
            stop();

            var run = { cancelled: false, live: false, stream: false, stop: stop };
            current = run;
            runs.add(run);
            run.promise = Promise.resolve().then(function () {
                if (run.cancelled) return false;
                return navigator.mediaDevices.getUserMedia({
                    audio: false,
                    video: {
                        facingMode: { ideal: 'environment' },
                        width: { ideal: 4096 },
                        height: { ideal: 2160 }
                    }
                }).then(function (stream) {
                    if (run.cancelled) {
                        stopStream(stream);
                        return false;
                    }
                    run.stream = stream;
                    video.srcObject = stream;
                    return video.play();
                }).then(function () {
                    run.live = !run.cancelled;
                    return run.live;
                });
            }).catch(function (err) {
                // stop() clears the video, which makes a pending play() fail.
                if (run.cancelled) return false;
                release(run);
                throw err;
            });
            return run.promise;
        }

        function grab() {
            if (!current || !current.stream || video.videoWidth === 0) {
                return Promise.reject(new Error(t('No live camera stream to grab a frame from.')));
            }
            var canvas = document.createElement('canvas');
            canvas.width = video.videoWidth;
            canvas.height = video.videoHeight;
            var ctx = canvas.getContext('2d');
            ctx.drawImage(video, 0, 0, canvas.width, canvas.height);
            return new Promise(function (resolve, reject) {
                canvas.toBlob(function (blob) {
                    if (blob) resolve(blob);
                    else reject(new Error(t('Failed to encode captured frame as JPEG.')));
                }, 'image/jpeg', 0.92);
            });
        }

        function active() {
            return !!(current && current.stream);
        }

        return {
            start: start,
            stop: stop,
            grab: grab,
            active: active
        };
    };
})();
