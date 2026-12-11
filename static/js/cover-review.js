// The cover review queue's only script.
//
// RateLimitMiddleware (app/main.py) answers a throttled /api/ request with a
// 429 *before* the route runs, so this state cannot be rendered server-side.
// HTMX does not swap a non-2xx response. The 429's shelfRefused event raises
// a toast (app.js), but a toast is gone in 3 s, and a reviewer working through
// a queue needs the state to stay on screen until it clears. So this handler
// also unhides a notice that is already in the page.
//
// It listens for shelfRefused, not htmx:responseError: the event's fixed
// `"target": "body"` dispatches it on document.body, so it still arrives when
// a Skip swap has removed the control whose 429 came back late.
// A success does not hide the notice. Skip draws on its own bucket, so its
// 200 says nothing about Dismiss's. The notice stays until the latest wait
// any refusal named has run out; it can outlast a bucket that frees first.
//
// No fetch() is added (check-csrf has nothing to see) and no Alpine directive
// (check-alpine likewise). The notice lives outside #cover-review, so it
// survives every card swap.
(function () {
    'use strict';
    var notice = document.getElementById('cover-review-throttled');
    if (!notice) { return; }

    var until = 0;
    var timer = null;

    function expire() {
        var left = until - Date.now();
        if (left > 0) {
            timer = setTimeout(expire, left);
            return;
        }
        timer = null;
        notice.hidden = true;
    }

    document.body.addEventListener('shelfRefused', function (evt) {
        var d = evt.detail || {};
        if (d.kind !== 'rate') { return; }
        var wait = Math.max(1, Number(d.retry_after) || 1);
        until = Math.max(until, Date.now() + wait * 1000);
        notice.hidden = false;
        if (timer === null) { timer = setTimeout(expire, until - Date.now()); }
    });
})();
