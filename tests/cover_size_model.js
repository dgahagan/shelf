/* Finite DOM/storage model. isTrusted is model input, not browser evidence.
 * Network/cookie access fails the model even if the implementation catches it. */
const vm = require('node:vm');
const {options, source, scenario} = JSON.parse(require('node:fs').readFileSync(0, 'utf8'));
let doc;
class Element {
    constructor(tag, attrs = {}, children = []) {
        this.tagName = tag.toUpperCase(); this.attrs = {...attrs};
        this.children = children; this.parentElement = null;
        children.forEach(child => child.parentElement = this);
        this.disabled = 'disabled' in attrs; this.value = attrs.value || '';
        this.valueAsNumber = Number(this.value); this.htmlFor = '';
    }
    get id() { return this.attrs.id || ''; }
    set id(value) { this.attrs.id = value; }
    get ownerDocument() { return doc; }
    get isConnected() { return doc.roots.some(root => root.contains(this)); }
    getAttribute(name) { return this.attrs[name] ?? null; }
    setAttribute(name, value) { this.attrs[name] = value; }
    contains(node) { return this === node || this.children.some(child => child.contains(node)); }
    matches(selector) {
        if (selector.startsWith('.')) return (this.attrs.class || '').split(' ').includes(selector.slice(1));
        const tag = selector.match(/^[a-z]+/);
        if (tag && tag[0].toUpperCase() !== this.tagName) return false;
        return [...selector.matchAll(/\[([^=\]]+)(?:="([^"]+)")?\]/g)].every(
            ([, key, value]) => key in this.attrs && (value === undefined || this.attrs[key] === value));
    }
    closest(selector) { return this.matches(selector) ? this : this.parentElement?.closest(selector) || null; }
    querySelectorAll(selector) {
        return this.children.flatMap(child => [
            ...(child.matches(selector) ? [child] : []), ...child.querySelectorAll(selector),
        ]);
    }
    querySelector(selector) { return this.querySelectorAll(selector)[0] || null; }
}
function control() {
    const root = new Element('div', {'data-cover-size-control': ''}, [
        new Element('label', {}, [new Element('input', {
            type: 'range', min: '0', max: '10', step: '1', 'data-cover-size-input': '', disabled: '', value: '5',
        })]),
        new Element('output', {'data-cover-size-output': ''}),
        new Element('p', {class: 'cover-size-control__note'}),
    ]);
    return root;
}
const listeners = {}, windowListeners = {}, properties = {}, ledger = [], forbidden = [];
const entries = new Map(Object.entries(options.entries));
const shellAttrs = {'data-cover-size-account': options.account, 'data-cover-size-mount': options.mount};
function denied(name) { forbidden.push(name); throw Error('Unexpected access: ' + name); }
const browserStorage = {
    getItem(key) {
        ledger.push(['get', key]);
        if (options.readFailure) throw new DOMException('Synthetic read refusal', 'SecurityError');
        return entries.has(key) ? entries.get(key) : null;
    },
    setItem(key, value) {
        ledger.push(['set', key, value]);
        if (options.writeFailure) throw new DOMException('Synthetic write refusal', 'SecurityError');
        entries.set(key, value);
    },
    removeItem() { denied('removeItem'); },
    clear() { denied('clear'); },
};
doc = {
    roots: [control(), control()], readyState: options.loading ? 'loading' : 'complete',
    documentElement: {
        style: {setProperty(key, value) { properties[key] = value; }},
        getAttribute: name => shellAttrs[name] ?? null,
        setAttribute: (name, value) => { shellAttrs[name] = value; },
    },
    addEventListener(name, callback) { (listeners[name] ||= []).push(callback); },
    dispatchEvent(event) { for (const callback of listeners[event.type] || []) callback(event); },
    querySelectorAll(selector) {
        return this.roots.flatMap(root => [...(root.matches(selector) ? [root] : []), ...root.querySelectorAll(selector)]);
    },
    getElementById(id) {
        return this.roots.flatMap(root => [root, ...root.querySelectorAll('[id]')]).find(node => node.id === id);
    },
    defaultView: {
        addEventListener(name, callback) { (windowListeners[name] ||= []).push(callback); },
        csrfToken: () => denied('csrfToken'),
        fetch: () => denied('fetch'),
    },
};
Object.defineProperty(doc, 'cookie', {get() { return denied('cookie'); }});
Object.defineProperty(doc.defaultView, 'localStorage', {get() {
    if (options.getterFailure) throw new DOMException('Synthetic getter refusal', 'SecurityError');
    return browserStorage;
}});
const sandbox = {document: doc, Element, URL, Event: class Event {constructor(type) {this.type = type;}}};
const context = vm.createContext(sandbox);
const run = () => vm.runInContext(source, context);
const input = (root = doc.roots[0]) => root.querySelector('[data-cover-size-input]');
const scale = () => properties['--media-cover-scale'];
const values = () => doc.roots.map(root => input(root).value);
const sets = () => ledger.filter(row => row[0] === 'set');
function emit(name, target, extra = {}) {
    const event = {target, defaultPrevented: false, isTrusted: true, ...extra};
    for (const callback of listeners[name] || []) callback(event);
}
function nativeChange(value, type = 'input', extra = {}) {
    input().valueAsNumber = value; emit(type, input(), extra);
}
function windowEvent(name, extra) { for (const callback of windowListeners[name] || []) callback(extra); }
run();
// Only repository-authored test scenarios execute here, outside the sandbox.
eval('(async () => {' + scenario + '\n})()').then(() => {
    if (forbidden.length) throw Error('Forbidden accesses: ' + forbidden.join(', '));
}).catch(error => {
    console.error(error); process.exitCode = 1;
});
