/* Finite DOM/storage/history model adapted from the existing sizing tests.
 * isTrusted here is model input, not native browser evidence. No network. */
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
            type: 'range', 'data-cover-size-input': '', disabled: '', value: '5',
        })]),
        new Element('output', {'data-cover-size-output': ''}),
        new Element('p', {class: 'cover-size-control__note'}),
        new Element('p', {'data-cover-size-status': ''}),
        new Element('button', {type: 'button', 'data-cover-size-retry': '', disabled: ''}),
    ]);
    for (const state of ['saved', 'unavailable', 'checking', 'unverified', 'changed', 'unsaved']) {
        root.attrs['data-cover-size-' + state] = state;
    }
    return root;
}
const listeners = {}, windowListeners = {}, properties = {}, ledger = [], requests = [], timers = new Map();
const entries = new Map(Object.entries(options.entries));
const shellAttrs = {'data-cover-size-account': options.account, 'data-cover-size-mount': options.mount};
let marker = 'synthetic-session-a', timerId = 0;
const browserStorage = {
    getItem(key) {
        ledger.push(['get', key]);
        if (options.readFailure) throw Error('synthetic storage read refusal');
        return entries.has(key) ? entries.get(key) : null;
    },
    setItem(key, value) {
        ledger.push(['set', key, value]);
        if (options.writeFailure) throw Error('synthetic quota refusal');
        entries.set(key, value);
    },
};
doc = {
    roots: [control(), control()], readyState: 'complete',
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
        location: {href: 'https://synthetic.invalid/original?ignored=1#ignored'},
        shelfUrl: path => options.mount + path,
        csrfToken: () => options.markerFailure ? null : marker,
        AbortController,
        addEventListener(name, callback) { (windowListeners[name] ||= []).push(callback); },
        setTimeout(callback, delay) {
            if (delay !== 5000) throw Error('Unexpected confirmation deadline');
            timers.set(++timerId, callback); return timerId;
        },
        clearTimeout: id => timers.delete(id),
        fetch: (url, init) => new Promise((resolve, reject) => requests.push({url, init, resolve, reject})),
    },
};
Object.defineProperty(doc.defaultView, 'localStorage', {get() {
    if (options.getterFailure) throw Error('synthetic getter refusal');
    return browserStorage;
}});
const sandbox = {document: doc, Element, URL, Event: class Event {constructor(type) {this.type = type;}}};
const context = vm.createContext(sandbox);
const run = () => vm.runInContext(source, context);
const input = (root = doc.roots[0]) => root.querySelector('[data-cover-size-input]');
const retry = () => doc.roots[0].querySelector('[data-cover-size-retry]');
const scale = () => properties['--media-cover-scale'];
const values = () => doc.roots.map(root => input(root).value);
const messages = () => doc.roots.map(root => root.querySelector('[data-cover-size-status]').textContent);
const sets = () => ledger.filter(row => row[0] === 'set');
const persistence = () => doc.roots.map(root => root.getAttribute('data-cover-size-persistence'));
function emit(name, target, extra = {}) {
    const event = {target, defaultPrevented: false, isTrusted: true, ...extra};
    for (const callback of listeners[name] || []) callback(event);
}
function nativeChange(value, type = 'input', extra = {}) {
    input().valueAsNumber = value; emit(type, input(), extra);
}
function windowEvent(name, extra) { for (const callback of windowListeners[name] || []) callback(extra); }
function restore() { windowEvent('pagehide', {}); windowEvent('pageshow', {persisted: true}); }
function storageEvent(key, value, area = browserStorage) {
    windowEvent('storage', {key, newValue: value, storageArea: area});
}
function response(data = {account: options.account, mount: options.mount}, extra = {}) {
    return {ok: true, redirected: false, headers: {get: () => 'application/json; charset=utf-8'},
        json: () => Promise.resolve(data), ...extra};
}
const settle = async () => { for (let i = 0; i < 12; i++) await Promise.resolve(); };
run();
// Only repository-authored test scenarios execute here, outside the sandbox.
eval('(async () => {' + scenario + '\n})()').catch(error => {
    console.error(error); process.exitCode = 1;
});
