// Placeholder plan so Alpine expressions never dereference null while the
// tiling card mounts/unmounts (the CSP build logs errors on null access).
function emptyPlan() {
    return { factor: 1, tiles: [], preview: { w: 0, h: 0 }, cost_as_is_usd: null, cost_tiled_usd: null };
}

// The server's reply as an object, or null when it is anything else, such as
// the page a proxy or a sign-in sends with any status. Losing the connection
// while the body arrives also fails here; that is thrown on, so the caller
// still shows the browser's own words.
async function readReply(resp) {
    var value;
    try {
        value = await resp.json();
    } catch (e) {
        if (e instanceof SyntaxError) return null;
        throw e;
    }
    return value && typeof value === 'object' && !Array.isArray(value) ? value : null;
}

function intakePage() {
    return {
        file: false,
        preview: false,
        analyzing: false,
        confirming: false,
        error: '',
        books: [],
        result: false,
        locationId: '',
        owned: true,
        // High-res tiling: filled from POST /api/intake/plan when the photo
        // would be significantly downscaled by the provider.
        plan: emptyPlan(),
        needsChoice: false,
        planning: false,
        imageEl: null,
        // Camera capture. `supportsCapture` is HTML Media Capture (phones open
        // the camera app and return a full-res still); where it is absent we
        // offer a getUserMedia viewfinder instead (desktop webcam). Both paths
        // end in setPhoto(), so nothing downstream forks.
        cameraAvailable: false,
        supportsCapture: false,
        viewfinder: false,
        capture: false,
        source: 'file',
        // Low-resolution advisory, decided server-side by /api/intake/plan.
        lowRes: false,
        photoW: 0,
        photoH: 0,
        // Monotonic token for the async plan. Every continuation in setPhoto(),
        // planPhoto() and analyze() must prove it still owns the current photo
        // before writing shared state — otherwise a slow plan for photo A lands
        // on photo B and analyze() crops and sends A's pixels under B's name,
        // or A's rows land under B's preview.
        photoGeneration: 0,

        // media_type -> creator-noun map ("Artist", "Developer", …), read once
        // from the root's dataset below. Falls back to {} so creatorLabelFor()
        // still has a default to fall back to.
        creatorLabels: {},

        init() {
            // Found by id, like the video element below — this file avoids
            // the Alpine root/element magics entirely (G2; enforced by
            // test_intake_js_has_no_el_or_root_magics), and intakePage has
            // exactly one root per page (intake.html), so the lookup needs
            // no host gate. The parse still tolerates the attribute being
            // absent.
            var pageEl = document.getElementById('intake-page');
            try {
                this.creatorLabels = JSON.parse((pageEl && pageEl.dataset.creatorLabels) || '{}');
            } catch (e) {
                this.creatorLabels = {};
            }
            // Capability, not user-agent: an Android tablet in desktop mode and
            // a touchscreen Chromebook both get the right path this way.
            this.supportsCapture = 'capture' in document.createElement('input');
            this.cameraAvailable = this.supportsCapture ||
                !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia);
            var saved = localStorage.getItem('shelf.intake.locationId');
            if (saved) {
                // Only restore if the location still exists — the select's
                // options are the source of truth for valid ids.
                this.$nextTick(() => {
                    var sel = this.$refs.locationSelect;
                    if (sel && Array.from(sel.options).some(o => o.value === saved)) {
                        this.locationId = saved;
                    }
                });
            }
            this.$watch('locationId', v => localStorage.setItem('shelf.intake.locationId', v || ''));
        },

        onFileChosen(e) {
            // Which input fired decides what Retake re-opens later.
            this.source = (e.target === this.$refs.captureInput) ? 'camera' : 'file';
            this.setPhoto(e.target.files[0] || false);
        },

        // The one funnel every photo enters by, whether it came from the
        // library input, the camera-app input, or a viewfinder grab.
        async setPhoto(file) {
            this.file = file;
            this.error = '';
            this.books = [];
            this.result = false;
            this.plan = emptyPlan();
            this.needsChoice = false;
            this.imageEl = null;
            this.lowRes = false;
            this.analyzing = false;
            this.photoW = 0;
            this.photoH = 0;
            if (this.preview) URL.revokeObjectURL(this.preview);
            this.preview = this.file ? URL.createObjectURL(this.file) : false;
            // Clear both inputs so re-choosing the same file re-fires `change`.
            this.clearInputs();
            var gen = ++this.photoGeneration;
            // Never leave a stream running once a photo has been chosen.
            await this.closeViewfinder();
            // A's capture.stop() can resolve after B's whole plan round-trip:
            // planPhoto(oldGen) would then set `planning` and return stale
            // without clearing it, leaving Read Photo disabled forever.
            if (gen !== this.photoGeneration) return;
            if (this.file) this.planPhoto(gen);
        },

        clearInputs() {
            if (this.$refs.photoInput) this.$refs.photoInput.value = '';
            if (this.$refs.captureInput) this.$refs.captureInput.value = '';
        },

        async planPhoto(gen) {
            this.planning = true;
            try {
                var img = await this.loadImage(this.preview);
                // A late continuation from a previous photo must not write to
                // shared state, and must not clear `planning` out from under
                // the photo that is actually current.
                if (gen !== this.photoGeneration) return;
                this.imageEl = img;
                this.photoW = img.naturalWidth;
                this.photoH = img.naturalHeight;
                var resp = await fetch(shelfUrl('/api/intake/plan'), {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRF-Token': window.csrfToken(),
                    },
                    body: JSON.stringify({ width: img.naturalWidth, height: img.naturalHeight }),
                });
                var data = await resp.json();
                if (gen !== this.photoGeneration) return;
                if (data.ok) {
                    this.plan = data;
                    this.needsChoice = data.needs_choice;
                    this.lowRes = !!data.low_res;
                    if (this.needsChoice) this.$nextTick(() => this.drawModelPreview());
                }
                // Plan failures are non-fatal: fall back to the plain flow.
            } catch (e) {
                if (gen !== this.photoGeneration) return;
                this.plan = emptyPlan();
                this.needsChoice = false;
                this.lowRes = false;
            }
            this.planning = false;
        },

        // Routed at click time, not at load: the capture input on phones,
        // the in-page viewfinder on a desktop with a webcam.
        takePhoto() {
            if (this.supportsCapture) {
                this.$refs.captureInput.click();
                return;
            }
            this.openViewfinder();
        },

        async openViewfinder() {
            // Single entry: `viewfinder` is set synchronously below, so it also
            // covers the window while getUserMedia is still in flight. Two
            // rapid clicks must never acquire two streams.
            if (this.viewfinder) return;
            this.viewfinder = true;
            this.error = '';
            // Framing a new photo shouldn't leave the old photo's advisory up.
            this.lowRes = false;
            if (!this.capture) {
                this.capture = window.createPhotoCapture({
                    videoEl: document.getElementById('intake-video'),
                });
            }
            try {
                await this.capture.start();
            } catch (err) {
                this.viewfinder = false;
                showToast(err && err.name === 'NotFoundError'
                    ? t('No camera found. Use Choose photo instead.')
                    : t('Camera access denied. Check browser permissions for this site.'),
                    'error');
            }
        },

        async grabFrame() {
            var blob;
            try {
                blob = await this.capture.grab();
            } catch (e) {
                showToast(t('Could not capture a frame \u2014 try again.'), 'error');
                return;
            }
            await this.closeViewfinder();
            this.source = 'camera';
            await this.setPhoto(new File([blob], 'capture.jpg', { type: 'image/jpeg' }));
        },

        // The single teardown funnel. Capture, Cancel, choosing another file,
        // analyzing and reset all route through it, so no exit from the
        // viewfinder leaves a track live and the camera LED on.
        async closeViewfinder() {
            if (this.capture) await this.capture.stop();
            this.viewfinder = false;
        },

        cancelViewfinder() {
            return this.closeViewfinder();
        },

        loadImage(url) {
            return new Promise((resolve, reject) => {
                var img = new Image();
                img.onload = () => resolve(img);
                img.onerror = reject;
                img.src = url;
            });
        },

        drawModelPreview() {
            var canvas = this.$refs.modelPreview;
            if (!canvas || !this.imageEl || !this.plan) return;
            // Same resampler the as-is upload is encoded from, at the same
            // dimensions — this canvas is what the user reads to decide whether
            // to pay for tiles, so it must not judge the model more harshly
            // than the provider's own resizer would.
            var src = this.resampleImage(this.plan.preview.w, this.plan.preview.h);
            canvas.width = src.width;
            canvas.height = src.height;
            canvas.getContext('2d').drawImage(src, 0, 0);
        },

        fmtCost(usd) {
            if (usd === null || usd === undefined) return t('free · local');
            return '~$' + usd.toFixed(2);
        },

        tileCount() {
            return this.plan ? this.plan.tiles.length : 0;
        },

        // Downscale imageEl to exactly w x h by repeated halving. A single-step
        // drawImage from 8160 -> 2576 aliases, and spine text is exactly the
        // fine detail that damages — each step stays within 2x so the browser's
        // bilinear filter has something to average. Not
        // createImageBitmap(file, {resizeWidth, ...}): Safari ignores the resize
        // options, and its imageOrientation defaults have moved between Chrome
        // versions, whereas <img> + drawImage applies EXIF orientation the same
        // way makeTileBlobs() already relies on. Known ceiling, recorded not
        // handled: older iOS Safari refuses canvases above ~16 MP of area, so a
        // source above ~67 MP (108 MP phone modes) makes the first ceil(cur/2)
        // step exceed it and draws nothing — see the design plan's Out of scope
        // (revisit trigger: a blank-photo report from an iPhone).
        resampleImage(w, h) {
            var srcW = this.imageEl.naturalWidth;
            var srcH = this.imageEl.naturalHeight;
            var src = this.imageEl;
            while (srcW > 2 * w || srcH > 2 * h) {
                var stepW = Math.max(w, Math.ceil(srcW / 2));
                var stepH = Math.max(h, Math.ceil(srcH / 2));
                var step = document.createElement('canvas');
                step.width = stepW;
                step.height = stepH;
                var stepCtx = step.getContext('2d');
                stepCtx.imageSmoothingEnabled = true;
                stepCtx.imageSmoothingQuality = 'high';
                stepCtx.drawImage(src, 0, 0, stepW, stepH);
                // Release the previous intermediate; peak extra memory stays at
                // one half-size canvas.
                if (src !== this.imageEl) src.width = 0;
                src = step;
                srcW = stepW;
                srcH = stepH;
            }
            var out = document.createElement('canvas');
            out.width = w;
            out.height = h;
            var ctx = out.getContext('2d');
            ctx.imageSmoothingEnabled = true;
            ctx.imageSmoothingQuality = 'high';
            ctx.drawImage(src, 0, 0, w, h);
            if (src !== this.imageEl) src.width = 0;
            return out;
        },

        async makeTileBlobs() {
            var blobs = [];
            for (var t of this.plan.tiles) {
                var canvas = document.createElement('canvas');
                canvas.width = t.w;
                canvas.height = t.h;
                canvas.getContext('2d').drawImage(
                    this.imageEl, t.x, t.y, t.w, t.h, 0, 0, t.w, t.h);
                blobs.push(await new Promise(resolve =>
                    canvas.toBlob(resolve, 'image/jpeg', 0.92)));
            }
            return blobs;
        },

        async analyze(tiled) {
            // Single-flight per photo: the busy flag is set before the first
            // suspension point, so Send as-is and Send high-res clicked in one
            // tick produce one request rather than two.
            if (!this.file || this.analyzing) return;
            // The photo this run belongs to. Every continuation below proves it
            // still owns the page before writing shared state, and a loser
            // returns without clearing `analyzing` — the replacer clears it.
            var gen = this.photoGeneration;
            this.analyzing = true;
            this.error = '';
            this.books = [];
            this.result = false;
            // Analysis can run for a minute; the camera must not stay lit.
            await this.closeViewfinder();
            if (gen !== this.photoGeneration) return;
            try {
                var form = new FormData();
                if (tiled && this.plan.tiles.length && this.imageEl) {
                    var blobs = await this.makeTileBlobs();
                    if (gen !== this.photoGeneration) return;
                    blobs.forEach((b, i) => form.append('photos', b, 'tile-' + i + '.jpg'));
                } else {
                    // Never upload more pixels than the provider will ingest:
                    // /plan's preview dims are exactly what it resizes to.
                    // factor is rounded (a 2586px photo reports 1.0), preview
                    // is exact — and emptyPlan()'s {w:0,h:0} falls through to
                    // the original bytes, so a failed plan stays non-fatal.
                    var p = this.plan.preview;
                    var shrink = p.w > 0 && (p.w < this.photoW || p.h < this.photoH) && this.imageEl;
                    if (shrink) {
                        var src = this.resampleImage(p.w, p.h);
                        var blob = await new Promise(resolve =>
                            src.toBlob(resolve, 'image/jpeg', 0.92));
                        if (gen !== this.photoGeneration) return;
                        if (blob) form.append('photos', blob, 'photo.jpg');
                        else form.append('photos', this.file);
                    } else {
                        form.append('photos', this.file);
                    }
                }
                var resp = await fetch(shelfUrl('/api/intake/analyze'), {
                    method: 'POST',
                    headers: { 'X-CSRF-Token': window.csrfToken() },
                    body: form,
                });
                if (gen !== this.photoGeneration) return;
                var refused = await refusalSentence(resp);
                if (gen !== this.photoGeneration) return;
                var data = refused ? null : await readReply(resp);
                if (gen !== this.photoGeneration) return;
                if (!data) {
                    this.error = refused || t('Analysis failed: the server did not answer as expected. Try again.');
                } else if (data.ok) {
                    this.needsChoice = false;
                    this.books = data.books.map(b => ({
                        title: b.title, authors: b.authors || '', isbn: b.isbn || '',
                        source: b.source || 'read', media_type: 'book', include: true,
                        // Set when an add sends the row back: the wish that
                        // holds its ISBN, or the item in Trash.
                        wishId: null, wishTitle: '', trashTitle: '',
                    }));
                } else {
                    this.error = data.message || t('Analysis failed');
                }
            } catch (e) {
                if (gen !== this.photoGeneration) return;
                this.error = t('Analysis failed') + ': ' + e.message;
            }
            this.analyzing = false;
        },

        selectedCount() {
            return this.books.filter(b => b.include).length;
        },

        // Called from @change/@input in the review list: the Alpine CSP build
        // cannot evaluate the nested assignment x-model="book.title" would need.
        includeName(book) { return t('Include') + ': ' + (book.title || ''); },
        toggleInclude(i) {
            this.books[i].include = !this.books[i].include;
        },

        setBookTitle(i, value) {
            this.books[i].title = value;
        },

        setBookAuthors(i, value) {
            this.books[i].authors = value;
        },

        setBookIsbn(i, value) {
            this.books[i].isbn = value;
        },

        setBookMediaType(i, value) {
            this.books[i].media_type = value;
        },

        // Mirrors components-item.js's manualAddForm.creatorLabel getter, but
        // as a method since this needs a per-row argument.
        creatorLabelFor(mediaType) {
            return this.creatorLabels[mediaType] || t('Author(s)');
        },

        selectAll() {
            this.books.forEach(b => b.include = true);
        },

        deselectAll() {
            this.books.forEach(b => b.include = false);
        },

        // The rows an add sent back, ready to correct. `row` is a place in
        // the list that was sent: two rows can have one title.
        rowsToCheck(sent, entries) {
            return entries.map(entry => Object.assign({}, sent[entry.row], {
                isbn: '', include: true,
                wishId: entry.wish ? entry.wish.id : null,
                wishTitle: entry.wish ? entry.wish.title : '',
                trashTitle: entry.trashed ? entry.trashed.title : '',
            }));
        },

        // What every add of this photo did, so that the next one takes no title
        // off the page. Reading a photo starts anew.
        withEarlier(data) {
            if (!this.result) return data;
            return Object.assign({}, data, {
                added: this.result.added.concat(data.added),
                skipped: this.result.skipped.concat(data.skipped),
            });
        },

        // Adds that only sent rows back have nothing to call done.
        showsResult() {
            if (!this.result) return false;
            return !this.books.length || this.result.added.length + this.result.skipped.length > 0;
        },

        addNotice(data) {
            var parts = [];
            var back = data.to_check.length;
            if (!back || data.added.length || data.skipped.length) {
                const one = data.added.length === 1;
                parts.push(data.skipped.length
                    ? (one ? t('Added {added} item, skipped {skipped}') : t('Added {added} items, skipped {skipped}'))
                        .replace('{added}', data.added.length).replace('{skipped}', data.skipped.length)
                    : (one ? t('Added {count} item') : t('Added {count} items')).replace('{count}', data.added.length));
            }
            if (back) {
                const titles = data.to_check.slice(0, 3).map(entry => entry.title).join('; ');
                // The titles go in last and through a function: they are free
                // text, and may hold "{count}" or "$&".
                parts.push((back > 3
                    ? t('Not added, needs a check: {titles} and {count} more').replace('{count}', back - 3)
                    : t('Not added, needs a check: {titles}')).replace('{titles}', () => titles));
            }
            return parts.join(' · ');
        },

        async confirm() {
            if (this.confirming) return;
            // The photo these rows came from. The page disables every control
            // that replaces it, but a file picker that was already open can
            // still deliver another one while the add runs.
            var gen = this.photoGeneration;
            this.confirming = true;
            this.error = '';
            // Kept for the reply, which names a row by its place in this list.
            var sent = this.books.filter(b => b.include);
            // Read synchronously, before the await, so a re-render mid-request
            // cannot leave this stale (G2).
            var tags = ((document.getElementById('default-tags') || {}).value || '').split(';');
            try {
                var resp = await fetch(shelfUrl('/api/intake/confirm'), {
                    method: 'POST',
                    headers: {
                        'Content-Type': 'application/json',
                        'X-CSRF-Token': window.csrfToken(),
                    },
                    body: JSON.stringify({
                        // `source` is deliberately not sent: it drives the
                        // review-row hint only, and the server has no use for it.
                        books: sent.map(b => ({
                            title: b.title, authors: b.authors || null,
                            isbn: b.isbn || null, media_type: b.media_type,
                        })),
                        location_id: this.locationId ? parseInt(this.locationId) : null,
                        owned: this.owned,
                        tags: tags,
                    }),
                });
                var refused = await refusalSentence(resp);
                var data = refused ? null : await readReply(resp);
                // A stale add writes nothing to the new photo's page, but its
                // outcome is still told: silence would invite a second add.
                var current = gen === this.photoGeneration;
                if (!data) {
                    // Each row is saved on its own, so some may be in already.
                    var unanswered = refused || t('Add failed: the server did not answer as expected. Some books may have been added, so check your library before you try again.');
                    if (current) this.error = unanswered;
                    else showToast(unanswered, 'error');
                } else if (data.ok) {
                    if (current) {
                        this.result = this.withEarlier(data);
                        this.books = this.rowsToCheck(sent, data.to_check);
                    }
                    showToast(this.addNotice(data), data.to_check.length ? 'warning' : undefined);
                } else if (current) {
                    this.error = data.message || t('Add failed');
                } else {
                    showToast(t('Add failed') + (data.message ? ': ' + data.message : ''), 'error');
                }
            } catch (e) {
                var failure = t('Add failed') + ': ' + e.message;
                if (gen === this.photoGeneration) this.error = failure;
                else showToast(failure, 'error');
            }
            // Cleared even when stale, unlike `analyzing`: a new photo leaves
            // this flag alone, so only the add that set it can clear it.
            this.confirming = false;
        },

        async reset() {
            this.file = false;
            if (this.preview) URL.revokeObjectURL(this.preview);
            this.preview = false;
            this.books = [];
            this.result = false;
            this.error = '';
            // emptyPlan(), not null: the CSP evaluator throws on a null
            // dereference in a template guard, and the tiling card's
            // x-text="plan.factor" would hit exactly that.
            this.plan = emptyPlan();
            this.needsChoice = false;
            this.imageEl = null;
            this.lowRes = false;
            this.analyzing = false;
            this.source = 'file';
            this.photoW = 0;
            this.photoH = 0;
            // A plan still in flight must not write back into a reset page.
            this.photoGeneration++;
            this.clearInputs();
            await this.closeViewfinder();
        },
    };
}

// CSP build has no global fallback — register so x-data="intakePage" resolves.
document.addEventListener('alpine:init', function () {
    Alpine.data('intakePage', intakePage);
});
