// Measures the text of the page that is open: tests/e2e/test_theme_contrast.py
// runs it with page.evaluate(). Returns the texts it measured, those of them on a
// solid gradient, and those under WCAG AA: 4.5:1, or 3:1 for large text. A text on
// a solid gradient is measured on each of its colours. Left out: disabled
// controls, text over an image or a layer that lets one through, and text that is
// not on screen.
() => {
    const canvas = document.createElement('canvas');
    canvas.width = canvas.height = 1;
    const pen = canvas.getContext('2d', { willReadFrequently: true });
    const known = {};
    // Any CSS colour, oklab() included, as [r, g, b, alpha].
    const rgba = colour => {
        if (!known[colour]) {
            pen.clearRect(0, 0, 1, 1);
            pen.fillStyle = colour;
            pen.fillRect(0, 0, 1, 1);
            const d = pen.getImageData(0, 0, 1, 1).data;
            known[colour] = [d[0], d[1], d[2], d[3] / 255];
        }
        return known[colour];
    };
    const over = (top, below, alpha) => [0, 1, 2].map(i => top[i] * alpha + below[i] * (1 - alpha));
    const luminance = c => {
        const f = c.map(v => { v /= 255; return v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; });
        return 0.2126 * f[0] + 0.7152 * f[1] + 0.0722 * f[2];
    };
    const ratio = (a, b) => {
        const [high, low] = [luminance(a), luminance(b)].sort((x, y) => y - x);
        return (high + 0.05) / (low + 0.05);
    };
    const hex = c => '#' + c.slice(0, 3).map(v => Math.round(v).toString(16).padStart(2, '0')).join('');
    // The colours of a gradient that lets nothing through; else null.
    const stops = image => {
        const found = image.startsWith('linear-gradient(') && image.match(/(?:rgba?|color|okl(?:ab|ch))\([^)]*\)/g);
        const colours = (found || []).map(rgba);
        return colours.length && colours.every(c => c[3] === 1) ? colours : null;
    };
    // What is painted behind the element: every surface down to the first solid one.
    const behind = element => {
        const layers = [];
        let picture = false, opacity = 1, solid = false, grounds = [[255, 255, 255]], gradient = false;
        for (let n = element; n; n = n.parentElement) {
            const s = getComputedStyle(n);
            opacity *= +s.opacity;
            if (solid) continue;
            if (s.backgroundImage !== 'none' && !n.matches('input, select')) {
                const colours = stops(s.backgroundImage);
                if (colours) {
                    grounds = colours;
                    solid = gradient = true;
                    continue;
                }
                picture = true;
            }
            const b = rgba(s.backgroundColor);
            if (b[3] > 0) layers.push(b);
            solid = b[3] === 1;
        }
        layers.reverse();
        return { colours: grounds.map(g => layers.reduce((c, b) => over(b, c, b[3]), g)), picture, opacity, gradient };
    };

    const texts = [], onGradient = [];
    const failures = {};
    const measure = (element, colour, text) => {
        const s = getComputedStyle(element), ground = behind(element);
        if (ground.picture || ground.opacity === 0 || !text.trim()) return;
        texts.push(text.trim());
        if (ground.gradient) onGradient.push(text.trim());
        const ink = rgba(colour), size = parseFloat(s.fontSize);
        const need = size >= 24 || (size >= 18.66 && +s.fontWeight >= 700) ? 3 : 4.5;
        for (const colour of ground.colours) {
            const shown = over(ink, colour, ink[3] * ground.opacity);
            const found = ratio(shown, colour);
            if (found < need) {
                const row = `${found.toFixed(2)} ${hex(shown)} on ${hex(colour)}`;
                const name = element.getAttribute('class') || element.tagName.toLowerCase();
                failures[`${row} | ${text.trim().slice(0, 40)} | ${name}`] = true;
            }
        }
    };
    for (const e of document.querySelectorAll('body *')) {
        if (e.matches('script, style, option') || e.closest(':disabled, [aria-disabled="true"]')) continue;
        if (!e.checkVisibility({ checkVisibilityCSS: true }) || !e.getClientRects().length) continue;
        const own = [...e.childNodes].filter(n => n.nodeType === 3).map(n => n.data).join(' ');
        const style = getComputedStyle(e);
        measure(e, e instanceof SVGElement ? style.fill : style.color, own);
        if (e.matches('input:not([type=checkbox], [type=radio], [type=range], [type=file], [type=color]), select, textarea')) {
            // What a select shows is its option's text; its value can be blank.
            const shown = e.matches('select') ? e.selectedOptions[0]?.text : e.value;
            if (shown) measure(e, style.color, shown);
            else if (e.placeholder) measure(e, getComputedStyle(e, '::placeholder').color, e.placeholder);
        }
    }
    return { texts, onGradient, failures: Object.keys(failures) };
}
