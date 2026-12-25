"""Every camera goes off when the reader closes it, even before it is ready.

The page's `getUserMedia` is held: each call waits until the test lets it go,
and only then is the real call made or refused. So a camera can be cancelled
while the browser is still asking, and the stream arrives after that.
"""

import re
import sqlite3
import time
from dataclasses import dataclass

import pytest
from playwright.sync_api import expect

from tests.e2e.conftest import (
    assert_page_clean,
    attach_page_guard,
    insert_item,
    wait_for_video_ready,
)

pytestmark = pytest.mark.e2e

# `calls` has one record per getUserMedia call. The first `free` calls go
# straight through; the others wait for release() or refuse(). `picture`, when
# a test sets it, stands in for the real call.
CAMERA_SCRIPT = """
(() => {
  if (!navigator.mediaDevices) return;
  const real = navigator.mediaDevices.getUserMedia.bind(navigator.mediaDevices);
  const cam = window.__cam = {calls: [], free: 0};
  navigator.mediaDevices.getUserMedia = (constraints) => new Promise((resolve, reject) => {
    const call = {
      tracks: [], state: 'held',
      release() {
        (cam.picture || real)(constraints).then(stream => {
          call.tracks = stream.getTracks();
          call.state = 'given';
          resolve(stream);
        }, reject);
      },
      refuse() {
        call.state = 'refused';
        reject(Object.assign(new Error('denied'), {name: 'NotAllowedError'}));
      },
    };
    cam.calls.push(call);
    if (cam.calls.length <= cam.free) call.release();
  });
  cam.read = () => cam.calls.map(
    c => c.state === 'given' ? c.tracks.map(t => t.readyState).join() : c.state);
})();
"""

# showToast removes its own element, so the toasts are recorded as they are added.
TOAST_SCRIPT = """
(() => {
  window.__toasts = [];
  new MutationObserver(records => records.forEach(r => {
    if (r.target.id === 'toast-container')
      r.addedNodes.forEach(n => window.__toasts.push(n.textContent));
  })).observe(document, {childList: true, subtree: true});
})();
"""


@dataclass(frozen=True)
class Camera:
    """One camera on one page. `opener` and `closer` are plain CSS, because a
    test also presses them from inside the page."""

    name: str
    decoder: str
    path: str
    opener: str
    closer: str
    view: str
    video: str

    def __str__(self):
        return f"{self.name}-{self.decoder}"


ISBN = "9781700004178"
UPC = "5017000041716"
SHELF = "Cancelled camera shelf"

TOGGLE = r'button[\@click="toggleCamera()"]'


def _edit_camera(field, decoder, view, video):
    root = f'[x-data="{field}Camera"]'
    return Camera(
        f"edit-{field}", decoder, "/item/{item}/edit",
        rf'{root} button[\@click="startCamera()"]', rf'{root} button[\@click="stopCamera()"]',
        view, video,
    )


INTAKE = Camera(
    "intake", "none", "/intake",
    "[data-testid=intake-take-photo]", "[data-testid=intake-capture-cancel]",
    "[data-testid=intake-viewfinder]", "#intake-video",
)
SCAN_ZXING = Camera(
    "scan", "zxing", "/scan", TOGGLE, TOGGLE, "#zxing-video-container", "#zxing-video")
SCAN_HTML5 = Camera(
    "scan", "html5", "/scan", TOGGLE, TOGGLE, "#camera-reader", "#camera-reader video")
FILL_ZXING = Camera(
    "shelf-fill", "zxing", "/shelf-fill", TOGGLE, TOGGLE,
    "#shelf-fill-zxing-container", "#shelf-fill-zxing-video")
FILL_HTML5 = Camera(
    "shelf-fill", "html5", "/shelf-fill", TOGGLE, TOGGLE,
    "#shelf-fill-camera-reader", "#shelf-fill-camera-reader video")
EDIT = [
    _edit_camera("isbn", "zxing", "#edit-isbn-zxing-video", "#edit-isbn-zxing-video"),
    _edit_camera("isbn", "html5", "#edit-isbn-camera-reader", "#edit-isbn-camera-reader video"),
    _edit_camera("upc", "zxing", "#edit-upc-zxing-video", "#edit-upc-zxing-video"),
    _edit_camera("upc", "html5", "#edit-upc-camera-reader", "#edit-upc-camera-reader video"),
]
STORE_TOGGLE = "[data-testid=camera-toggle]"
STORE = [
    Camera("store", "zxing", "/store", STORE_TOGGLE, STORE_TOGGLE,
           "#store-zxing-container", "#store-zxing-video"),
    Camera("store", "html5", "/store", STORE_TOGGLE, STORE_TOGGLE, "#reader", "#reader video"),
]
CAMERAS = [INTAKE, SCAN_ZXING, SCAN_HTML5, FILL_ZXING, FILL_HTML5, *EDIT, *STORE]
# One camera for each way a stream is owned.
ONE_PER_MODULE = [INTAKE, SCAN_ZXING, SCAN_HTML5]


def _each(cameras):
    return pytest.mark.parametrize("cam", cameras, ids=str)


def _set_vision_provider(live_server, pg, value):
    resp = pg.request.post(
        f"{live_server['url']}/api/settings/vision",
        form={"vision_provider": value},
        headers={"X-CSRF-Token": pg.evaluate("() => window.csrfToken()")},
    )
    assert resp.status in (200, 303)


@pytest.fixture(scope="module")
def contexts(live_server, browser, setup_admin):
    """A signed-in context for each decoder: a desktop gets ZXing, a touch
    device gets html5-qrcode."""
    made = {}
    for decoder, options in (("zxing", {}), ("html5", {"has_touch": True})):
        ctx = made[decoder] = browser.new_context(**options)
        ctx.add_init_script(CAMERA_SCRIPT)
        ctx.add_init_script(TOAST_SCRIPT)
        pg = attach_page_guard(ctx.new_page())
        pg.goto(f"{live_server['url']}/login")
        pg.fill("input[name=username]", setup_admin["username"])
        pg.fill("input[name=password]", setup_admin["password"])
        pg.click("button[type=submit]")
        pg.wait_for_url(f"{live_server['url']}/", timeout=10_000)
        assert_page_clean(pg)
        pg.close()

    # Photo Intake offers a camera only once a vision provider is chosen. The
    # server is shared with other files, so the setting goes back afterwards.
    settings = attach_page_guard(made["zxing"].new_page())
    settings.goto(f"{live_server['url']}/")
    _set_vision_provider(live_server, settings, "ollama")
    assert_page_clean(settings)
    try:
        yield made
    finally:
        _set_vision_provider(live_server, settings, "")
        for ctx in made.values():
            ctx.close()


@pytest.fixture(scope="module")
def seeded(live_server, contexts):
    """One comic with both identifiers, so its edit page shows both cameras and
    Store Mode has a library, and one shelf for Shelf Fill."""
    conn = sqlite3.connect(str(live_server["data_dir"] / "shelf.db"))
    try:
        row = conn.execute("SELECT id FROM items WHERE isbn = ?", (ISBN,)).fetchone()
        conn.execute("INSERT OR IGNORE INTO locations (name) VALUES (?)", (SHELF,))
        conn.commit()
    finally:
        conn.close()
    item = row[0] if row else insert_item(
        live_server["data_dir"], title="Cancelled Camera Comic", media_type="comic",
        isbn=ISBN, upc=UPC)
    return {"item": item}


@pytest.fixture
def load(live_server, contexts, seeded):
    """load(cam) -> a fresh page showing that camera's page, camera closed."""
    pages = []

    def _load(cam):
        pg = attach_page_guard(contexts["html5" if cam.decoder == "html5" else "zxing"].new_page())
        pages.append(pg)
        pg.goto(live_server["url"] + cam.path.format(**seeded))
        pg.wait_for_load_state("networkidle")
        if cam.name == "shelf-fill":
            pg.locator("#shelf-fill-location").select_option(label=SHELF)
        if cam.name == "store":
            expect(pg.get_by_test_id("status-line")).to_contain_text(re.compile(r"titles? cached"), timeout=10_000)
        return pg

    yield _load
    for pg in pages:
        pg.close()


def _poll(pg, read, want, what, timeout=6.0):
    deadline = time.monotonic() + timeout
    while True:
        got = read()
        if want(got):
            return got
        assert time.monotonic() < deadline, f"{what}: still {got!r}"
        pg.wait_for_timeout(50)


def _calls(pg):
    """One word per getUserMedia call: held, refused, live or ended."""
    return pg.evaluate("() => window.__cam.read()")


def _toasts(pg):
    return pg.evaluate("() => window.__toasts")


def _frames(pg):
    pg.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")


def _asked(pg, n):
    _poll(pg, lambda: _calls(pg), lambda c: len(c) == n, f"expected {n} camera requests")


def _answer(pg, call, how):
    pg.evaluate("([i, how]) => window.__cam.calls[i][how]()", [call, how])


def _settled(pg, n):
    """n calls were answered, and the page has painted since."""
    _poll(pg, lambda: _calls(pg),
          lambda c: len(c) == n and "held" not in c and "" not in c, f"{n} answered requests")
    _frames(pg)


def _expect_calls(pg, *want):
    _poll(pg, lambda: _calls(pg), lambda c: c == list(want), f"expected {want}")


def _open(pg, cam):
    pg.locator(cam.opener).click()
    expect(pg.locator(cam.view)).to_be_visible()


def _close(pg, cam):
    pg.locator(cam.closer).click()
    expect(pg.locator(cam.view)).to_be_hidden()


def _open_and_wait(pg, cam, n):
    _open(pg, cam)
    _asked(pg, n)


def _press_in_one_task(pg, *selectors):
    pg.evaluate("sels => sels.forEach(s => document.querySelector(s).click())", list(selectors))


def _leave_page(pg):
    pg.evaluate("() => window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}))")


def _expect_no_complaint(pg):
    _frames(pg)
    assert _toasts(pg) == []
    # Store Mode writes a note where the other pages raise a toast.
    assert "Camera unavailable" not in pg.locator("body").inner_text()


def _expect_closed_quietly(pg, cam):
    _expect_no_complaint(pg)
    expect(pg.locator(cam.view)).to_be_hidden()
    assert_page_clean(pg)


@_each(CAMERAS)
def test_cancel_before_the_stream_arrives(load, cam):
    pg = load(cam)
    _open_and_wait(pg, cam, 1)
    _close(pg, cam)

    _answer(pg, 0, "release")
    _settled(pg, 1)
    _expect_calls(pg, "ended")
    _expect_closed_quietly(pg, cam)


@pytest.mark.parametrize("order", [(0, 1), (1, 0)], ids=["older-first", "newer-first"])
@_each(CAMERAS)
def test_start_again_after_a_cancel(load, cam, order):
    pg = load(cam)
    _open_and_wait(pg, cam, 1)
    _close(pg, cam)
    _open_and_wait(pg, cam, 2)

    _answer(pg, order[0], "release")
    _poll(pg, lambda: _calls(pg)[order[0]], lambda c: c not in ("held", ""), "first answer")
    # Long enough for the first answer to be acted on before the second.
    pg.wait_for_timeout(300)
    _answer(pg, order[1], "release")
    _settled(pg, 2)

    _expect_calls(pg, "ended", "live")
    wait_for_video_ready(pg, cam.video)
    expect(pg.locator(cam.video)).to_have_count(1)
    expect(pg.locator(cam.view)).to_be_visible()

    _close(pg, cam)
    _expect_calls(pg, "ended", "ended")
    _expect_closed_quietly(pg, cam)


@_each(CAMERAS)
def test_a_late_refusal_leaves_the_newer_camera_alone(load, cam):
    pg = load(cam)
    _open_and_wait(pg, cam, 1)
    _close(pg, cam)
    _open_and_wait(pg, cam, 2)
    _answer(pg, 1, "release")
    wait_for_video_ready(pg, cam.video)

    _answer(pg, 0, "refuse")
    _settled(pg, 2)
    _expect_calls(pg, "refused", "live")
    expect(pg.locator(cam.view)).to_be_visible()
    wait_for_video_ready(pg, cam.video)
    _expect_no_complaint(pg)

    _close(pg, cam)
    _expect_calls(pg, "refused", "ended")
    _expect_closed_quietly(pg, cam)


@_each(CAMERAS)
def test_a_refusal_after_a_cancel_says_nothing(load, cam):
    pg = load(cam)
    _open_and_wait(pg, cam, 1)
    _close(pg, cam)

    _answer(pg, 0, "refuse")
    _settled(pg, 1)
    _expect_closed_quietly(pg, cam)


@_each(CAMERAS)
def test_open_and_close_in_one_task(load, cam):
    pg = load(cam)
    pg.evaluate("() => { window.__cam.free = 9; }")
    _press_in_one_task(pg, cam.opener, cam.closer)

    # No request at all is fine, and so is one whose track was ended.
    pg.wait_for_timeout(500)
    _settled(pg, len(_calls(pg)))
    _poll(pg, lambda: _calls(pg), lambda c: set(c) <= {"ended"}, "a closed camera is on")
    _expect_closed_quietly(pg, cam)


@pytest.mark.parametrize("live", [False, True], ids=["starting", "live"])
@_each(ONE_PER_MODULE)
def test_leaving_the_page_is_a_stop(load, cam, live):
    pg = load(cam)
    _open_and_wait(pg, cam, 1)
    if live:
        _answer(pg, 0, "release")
        wait_for_video_ready(pg, cam.video)
        _expect_calls(pg, "live")
    _leave_page(pg)
    if not live:
        _answer(pg, 0, "release")
    _settled(pg, 1)
    _expect_calls(pg, "ended")

    # A page that comes back from memory: Close still closes, and the camera
    # opens again.
    _close(pg, cam)
    _open_and_wait(pg, cam, 2)
    _answer(pg, 1, "release")
    wait_for_video_ready(pg, cam.video)
    _expect_calls(pg, "ended", "live")
    _close(pg, cam)
    _expect_calls(pg, "ended", "ended")
    _expect_closed_quietly(pg, cam)


# How each module is made on its own, with the elements its page gives it.
MAKE = {
    "intake-none": "window.createPhotoCapture({videoEl: 'intake-video'})",
    **dict.fromkeys(
        ("scan-zxing", "scan-html5"),
        "window.createBarcodeScanner({html5ElId: 'camera-reader', videoEl: 'zxing-video',"
        " html5Config: {fps: 10, qrbox: {width: 280, height: 100}}, onDecode: () => {}})"),
}


@_each(ONE_PER_MODULE)
def test_a_second_start_shares_the_one_in_flight(load, cam):
    """No stop between two starts: one request, and one answer for both. The
    pages guard this too, so it is asked of the module itself."""
    pg = load(cam)
    pg.evaluate(f"() => {{ window.__mod = {MAKE[str(cam)]}; window.__first = __mod.start(); }}")
    _asked(pg, 1)
    assert pg.evaluate("() => __mod.start() === window.__first")
    pg.wait_for_timeout(200)
    _answer(pg, 0, "release")
    _settled(pg, 1)
    assert pg.evaluate("() => window.__first") is True
    pg.evaluate("() => window.__mod.stop()")
    _expect_calls(pg, "ended")
    assert_page_clean(pg)


@_each([SCAN_ZXING, SCAN_HTML5])
def test_leaving_the_page_before_the_scanner_starts(load, cam):
    """The page opens its viewfinder a moment before it starts the scanner."""
    pg = load(cam)
    pg.evaluate("""() => {
        const page = Alpine.$data(document.querySelector('[x-data="scanPage"]'));
        page.startCamera().then(() => { window.__opened = true; });
        window.dispatchEvent(new PageTransitionEvent('pagehide', {persisted: true}));
    }""")
    _poll(pg, lambda: pg.evaluate("() => !!window.__opened"), bool, "the start to be answered")
    assert _calls(pg) == []

    expect(pg.locator(cam.view)).to_be_visible()
    _close(pg, cam)
    _open_and_wait(pg, cam, 1)
    _answer(pg, 0, "release")
    wait_for_video_ready(pg, cam.video)
    _expect_calls(pg, "live")
    _close(pg, cam)
    _expect_calls(pg, "ended")
    _expect_closed_quietly(pg, cam)


def _press_scan_next(pg, cam):
    """Open the camera, and press Scan Next as after a scan: it asks again."""
    pg.evaluate("() => { window.__cam.free = 1; }")
    _open_and_wait(pg, cam, 1)
    wait_for_video_ready(pg, cam.video)
    root = "scanPage" if cam.name == "scan" else "shelfFillPage"
    pg.evaluate("root => { Alpine.$data(document.querySelector(`[x-data=\"${root}\"]`))"
                ".scanPaused = true; }", root)
    pg.get_by_role("button", name="Scan Next").click()
    _asked(pg, 2)


@pytest.mark.parametrize("how, end", [("release", "ended"), ("refuse", "refused")])
@_each([SCAN_ZXING, FILL_ZXING])
def test_stop_while_scan_next_reopens_the_camera(load, cam, how, end):
    pg = load(cam)
    _press_scan_next(pg, cam)
    _close(pg, cam)

    _answer(pg, 1, how)
    _settled(pg, 2)
    _expect_calls(pg, "ended", end)
    _expect_closed_quietly(pg, cam)


@_each([SCAN_ZXING, FILL_ZXING])
def test_a_refused_scan_next_closes_the_viewfinder(load, cam):
    pg = load(cam)
    _press_scan_next(pg, cam)

    _answer(pg, 1, "refuse")
    _poll(pg, lambda: _toasts(pg), lambda t: len(t) == 1 and "Camera access" in t[0], "a toast")
    expect(pg.locator(cam.view)).to_be_hidden()
    expect(pg.get_by_role("button", name="Scan Next")).to_be_hidden()
    _open_and_wait(pg, cam, 3)
    _answer(pg, 2, "release")
    wait_for_video_ready(pg, cam.video)
    _close(pg, cam)
    _expect_calls(pg, "ended", "refused", "ended")
    assert_page_clean(pg)


@pytest.mark.parametrize("cancel", [True, False], ids=["cancelled", "wanted"])
def test_a_camera_that_refuses_the_aspect_ratio_still_goes_off(load, cancel):
    cam = SCAN_HTML5
    pg = load(cam)
    pg.evaluate("""() => {
        MediaStreamTrack.prototype.applyConstraints = () => Promise.reject(new Error('refused'));
    }""")
    _open_and_wait(pg, cam, 1)
    if cancel:
        _close(pg, cam)
    _answer(pg, 0, "release")
    _settled(pg, 1)
    if not cancel:
        wait_for_video_ready(pg, cam.video)
        _expect_calls(pg, "live")
        _close(pg, cam)
    _expect_calls(pg, "ended")
    _expect_closed_quietly(pg, cam)


@pytest.mark.parametrize("early", [False, True], ids=["after", "before"])
def test_a_late_picture_gives_the_newer_one_its_place_back(load, early):
    """Both pictures share one video element. The decoder of the cancelled one
    clears that element when it ends, after the newer picture is ready or, when
    `early`, just before."""
    cam = SCAN_ZXING
    pg = load(cam)
    pg.evaluate("""early => {
        const proto = HTMLMediaElement.prototype, real = proto.play;
        proto.play = function () {
            proto.play = function () {
                proto.play = real;
                const playing = real.call(this);
                if (early) window.__letPlay();
                return playing;
            };
            return real.call(this).then(() => new Promise(r => { window.__letPlay = r; }));
        };
    }""", early)
    _open_and_wait(pg, cam, 1)
    _answer(pg, 0, "release")
    _poll(pg, lambda: pg.evaluate("() => !!window.__letPlay"), bool, "the first picture to be shown")
    _close(pg, cam)
    _expect_calls(pg, "ended")
    _open_and_wait(pg, cam, 2)
    _answer(pg, 1, "release")
    wait_for_video_ready(pg, cam.video)

    pg.evaluate("() => window.__letPlay()")
    pg.wait_for_timeout(500)
    wait_for_video_ready(pg, cam.video)
    clock = "() => document.getElementById('zxing-video').currentTime"
    before = pg.evaluate(clock)
    _poll(pg, lambda: pg.evaluate(clock), lambda now: now > before, "the newer picture to play")
    _expect_calls(pg, "ended", "live")
    _close(pg, cam)
    _expect_calls(pg, "ended", "ended")
    _expect_closed_quietly(pg, cam)


BARCODE = "9780306406157"


def _ean13_bars(code):
    """The 95 modules of an EAN-13, 1 for a dark one."""
    left = ["0001101", "0011001", "0010011", "0111101", "0100011",
            "0110001", "0101111", "0111011", "0110111", "0001011"]
    parity = ["LLLLLL", "LLGLGG", "LLGGLG", "LLGGGL", "LGLLGG",
              "LGGLLG", "LGGGLL", "LGLGLG", "LGLGGL", "LGGLGL"][int(code[0])]
    right = [bits.translate(str.maketrans("01", "10")) for bits in left]
    first = "".join(left[int(d)] if p == "L" else right[int(d)][::-1]
                    for d, p in zip(code[1:7], parity))
    return f"101{first}01010{''.join(right[int(d)] for d in code[7:])}101"


SHOW_BARCODE = """bars => {
  window.__cam.picture = () => {
    const canvas = document.createElement('canvas');
    canvas.width = 640; canvas.height = 480;
    const ctx = canvas.getContext('2d');
    const draw = () => {
      ctx.fillStyle = '#fff'; ctx.fillRect(0, 0, 640, 480);
      ctx.fillStyle = '#000';
      [...bars].forEach((bar, i) => { if (bar === '1') ctx.fillRect(130 + i * 4, 60, 4, 360); });
    };
    draw();
    setInterval(draw, 100);
    return Promise.resolve(canvas.captureStream(10));
  };
}"""


def test_a_closed_camera_scans_nothing(load):
    cam = SCAN_ZXING

    def _barcode_page():
        pg, posts = load(cam), []

        def _scan(route):
            posts.append(route.request.post_data)
            route.fulfill(
                content_type="text/html",
                body='<div class="scan-result" data-scan-status="added">'
                     '<a href="/item/42" data-scan-title>Barcode book</a></div>',
            )

        pg.route("**/api/scan", _scan)
        pg.evaluate(SHOW_BARCODE, _ean13_bars(BARCODE))
        _open_and_wait(pg, cam, 1)
        return pg, posts

    # With the viewfinder open the barcode is read, once.
    pg, posts = _barcode_page()
    asked = time.monotonic()
    _answer(pg, 0, "release")
    _poll(pg, lambda: len(posts), bool, "the barcode to be read", timeout=15)
    took = time.monotonic() - asked
    pg.wait_for_timeout(500)
    assert len(posts) == 1 and BARCODE in posts[0]
    assert_page_clean(pg)

    # A camera closed before it was ready reads nothing.
    pg, posts = _barcode_page()
    _close(pg, cam)
    _answer(pg, 0, "release")
    pg.wait_for_timeout(max(2000, took * 2000))
    _settled(pg, 1)
    assert posts == []
    _expect_calls(pg, "ended")
    _expect_closed_quietly(pg, cam)


@_each([SCAN_ZXING, SCAN_HTML5])
def test_a_late_decode_is_not_reported(load, cam):
    """The library's decode callback, called by the test after a stop and while
    paused. A real late decode needs the right frame at the right moment."""
    pg = load(cam)
    pg.evaluate("""decoder => {
        window.__cam.free = 9;
        window.__read = [];
        if (decoder === 'zxing') {
            const proto = ZXingBrowser.BrowserMultiFormatReader.prototype, real = proto.decodeFromStream;
            proto.decodeFromStream = function (stream, video, found) {
                window.__decode = () => found({getText: () => 'x'});
                return real.apply(this, arguments);
            };
        } else {
            const proto = Html5Qrcode.prototype, real = proto.start;
            proto.start = function (camera, config, found) {
                window.__decode = () => found('x');
                return real.apply(this, arguments);
            };
        }
        window.__mod = window.createBarcodeScanner({
            html5ElId: 'camera-reader', videoEl: 'zxing-video',
            html5Config: {fps: 10, qrbox: {width: 280, height: 100}},
            onDecode: text => window.__read.push(text)});
    }""", cam.decoder)

    def _reads(step):
        return pg.evaluate("async step => { await window.__mod[step](); window.__decode();"
                           " return window.__read.length; }", step)

    assert _reads("start") == 1
    assert _reads("stop") == 1
    assert _reads("start") == 2
    assert _reads("pause") == 2
    pg.evaluate("() => window.__mod.stop()")
    _expect_calls(pg, "ended", "ended")
    assert_page_clean(pg)


def test_a_stop_before_the_picture_plays(load):
    """html5-qrcode says it has started before its picture plays, and cannot be
    stopped until then."""
    pg = load(SCAN_HTML5)
    pg.evaluate(f"""() => {{
        window.__cam.free = 9;
        window.__mod = {MAKE["scan-html5"]};
        window.__mod.start().then(live => {{ window.__live = live; window.__mod.stop(); }});
    }}""")
    _poll(pg, lambda: pg.evaluate("() => window.__live"), bool, "the camera to start")
    _expect_calls(pg, "ended")
    _poll(pg, lambda: pg.locator("#camera-reader > div").count(), lambda n: n == 0,
          "the picture to be taken away")
    assert_page_clean(pg)


@_each(EDIT)
def test_open_close_open_in_one_task(load, cam):
    pg = load(cam)
    pg.evaluate("() => { window.__cam.free = 9; }")
    _press_in_one_task(pg, cam.opener, cam.closer, cam.opener)
    wait_for_video_ready(pg, cam.video)
    pg.wait_for_timeout(300)
    _expect_calls(pg, "live")

    _close(pg, cam)
    _expect_calls(pg, "ended")
    _expect_closed_quietly(pg, cam)


@_each([cam for cam in CAMERAS if cam.decoder == "html5"])
def test_every_opening_shows_a_picture(load, cam):
    """html5-qrcode measures its box when it starts. Started before the
    viewfinder was on screen, it laid the video out 0 px wide."""
    pg = load(cam)
    pg.evaluate("() => { window.__cam.free = 9; }")
    for n in range(1, 6):
        _open_and_wait(pg, cam, n)
        wait_for_video_ready(pg, cam.video)
        assert pg.locator(cam.video).bounding_box()["width"] > 100, f"opening {n}"
        _close(pg, cam)
        _expect_calls(pg, *["ended"] * n)
    assert_page_clean(pg)


def test_a_cancelled_start_leaves_the_status_text_alone(load):
    cam = EDIT[0]
    pg = load(cam)
    status = pg.locator('[x-data="isbnCamera"] [x-text="status"]')
    _open_and_wait(pg, cam, 1)
    _close(pg, cam)
    _open_and_wait(pg, cam, 2)
    expect(status).to_have_text("Starting camera…")

    _answer(pg, 0, "release")
    _expect_calls(pg, "ended", "held")
    _frames(pg)
    expect(status).to_have_text("Starting camera…")

    _answer(pg, 1, "release")
    expect(status).to_have_text("Point the camera at a 978 or 979 ISBN barcode.")
    _close(pg, cam)
    _expect_closed_quietly(pg, cam)


@_each([SCAN_ZXING, SCAN_HTML5])
def test_a_cancelled_start_leaves_the_newer_one_loading(load, cam):
    pg = load(cam)

    def _loading():
        return pg.evaluate(
            "() => Alpine.$data(document.querySelector('[x-data=\"scanPage\"]')).scanLoading")

    _open_and_wait(pg, cam, 1)
    _close(pg, cam)
    _open_and_wait(pg, cam, 2)
    # Only ZXing has a loading state.
    assert _loading() is (cam.decoder == "zxing")

    _answer(pg, 0, "release")
    _expect_calls(pg, "ended", "held")
    _frames(pg)
    assert _loading() is (cam.decoder == "zxing")
    expect(pg.locator(cam.view)).to_be_visible()

    _answer(pg, 1, "release")
    wait_for_video_ready(pg, cam.video)
    _poll(pg, _loading, lambda loading: loading is False, "still loading")
    _close(pg, cam)
    _expect_closed_quietly(pg, cam)


@_each([SCAN_ZXING, FILL_ZXING, EDIT[0], EDIT[2]])
def test_a_scanner_that_cannot_be_made_closes_the_viewfinder(load, cam):
    pg = load(cam)
    pg.evaluate("() => { window.createBarcodeScanner = () => { throw new Error('broken'); }; }")
    pg.locator(cam.opener).click()
    _poll(pg, lambda: _toasts(pg), lambda t: len(t) == 1 and "Camera access" in t[0], "a toast")
    _frames(pg)
    expect(pg.locator(cam.view)).to_be_hidden()
    assert _calls(pg) == []
    assert_page_clean(pg)
