import assert from 'node:assert/strict';

// Minimal DOM harness for verifying ShelfStar second-click confirmation and reader links.
class ElementStub {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.attributes = new Map();
    this.dataset = {};
    this.listeners = new Map();
    this.className = '';
    this.textContent = '';
    this._innerHTML = '';
    this.open = false;
    this.disabled = false;
    this.focused = false;
    this.parent = null;
  }
  set innerHTML(html) {
    this._innerHTML = html;
    this.children = [];
    if (html.includes('data-favorite-confirm-message')) {
      const p = new ElementStub('p');
      p.setAttribute('data-favorite-confirm-message', '');
      const cancel = new ElementStub('button');
      cancel.setAttribute('data-favorite-confirm-cancel', '');
      const ok = new ElementStub('button');
      ok.setAttribute('data-favorite-confirm-ok', '');
      this.append(p, cancel, ok);
    }
  }
  get innerHTML() { return this._innerHTML; }
  append(...nodes) {
    for (const n of nodes) {
      if (typeof n === 'string') {
        const text = {nodeType: 3, textContent: n};
        this.children.push(text);
        this.textContent += n;
      } else if (n.nodeType === 3) {
        this.children.push(n);
        this.textContent += n.textContent;
      } else {
        n.parent = this;
        this.children.push(n);
      }
    }
  }
  replaceChildren(...nodes) { this.children = []; this.textContent = ''; this.append(...nodes); }
  setAttribute(k, v) { this.attributes.set(k, String(v)); }
  getAttribute(k) { return this.attributes.get(k) ?? null; }
  hasAttribute(k) { return this.attributes.has(k); }
  addEventListener(type, fn) {
    if (!this.listeners.has(type)) this.listeners.set(type, []);
    this.listeners.get(type).push(fn);
  }
  removeEventListener(type, fn) {
    const list = this.listeners.get(type);
    if (!list) return;
    const idx = list.indexOf(fn);
    if (idx >= 0) list.splice(idx, 1);
  }
  dispatch(type, event = {}) {
    for (const fn of [...(this.listeners.get(type) || [])]) fn({stopPropagation() {}, target: this, ...event});
  }
  querySelector(sel) {
    const matchAttr = /^\[([^=\]]+)\]$/.exec(sel) || /^dialog\[([^=\]]+)\]$/.exec(sel);
    const wantedAttr = matchAttr ? matchAttr[1] : null;
    const wantedClass = sel.startsWith('.') ? sel.slice(1) : null;
    for (const child of this.children) {
      if (child.nodeType === 3) continue;
      if (wantedAttr && child.hasAttribute(wantedAttr)) return child;
      if (wantedClass && child.className.split(/\s+/).includes(wantedClass)) return child;
      if (child.tagName.toLowerCase() === sel.toLowerCase()) return child;
      const nested = child.querySelector(sel);
      if (nested) return nested;
    }
    return null;
  }
  querySelectorAll(sel) {
    const found = [];
    const walk = node => {
      for (const child of node.children) {
        if (child.nodeType === 3) continue;
        if (child.tagName.toLowerCase() === sel.toLowerCase()) found.push(child);
        walk(child);
      }
    };
    walk(this);
    return found;
  }
  closest() { return null; }
  showModal() { this.open = true; }
  close() { this.open = false; this.dispatch('close'); }
  focus() { this.focused = true; }
  blur() { this.focused = false; }
  getBoundingClientRect() { return {left: 0, right: 100, top: 0, bottom: 100}; }
}

const doc = {
  documentElement: new ElementStub('html'),
  body: new ElementStub('body'),
  createElement: tag => {
    const el = new ElementStub(tag);
    el.ownerDocument = doc;
    return el;
  },
  createTextNode: text => ({nodeType: 3, textContent: String(text)}),
  querySelector: sel => doc.body.querySelector(sel),
  querySelectorAll: sel => doc.body.querySelectorAll(sel),
  addEventListener() {},
};
doc.body.dataset.readerId = '42';
doc.documentElement.setAttribute('data-account-installed', '');

let definedStar = null;
globalThis.HTMLElement = ElementStub;
globalThis.document = doc;
globalThis.window = {addEventListener() {}, matchMedia: () => ({matches: false}), setTimeout, clearTimeout};
globalThis.location = {origin: 'http://localhost', pathname: '/', search: '', hash: '', assign() {}, reload() {}};
globalThis.customElements = {define(name, cls) { if (name === 'shelf-star') definedStar = cls; }};

const calls = [];
globalThis.fetch = async (url, opts = {}) => {
  calls.push({url, method: opts.method || 'GET', body: opts.body ? JSON.parse(opts.body) : null});
  if (url === '/api/v1/account/favorites/') {
    return {ok: true, json: async () => ({account: 42, targets: ['w:10'], statuses: {'w:10': 'done'}})};
  }
  if (url === '/api/v1/csrf/') {
    return {ok: true, json: async () => ({csrf_token: 'tok'})};
  }
  if (url === '/api/v1/account/favorites/save/') {
    const body = JSON.parse(opts.body);
    return {ok: true, json: async () => ({target: body.target, saved: body.saved, status: body.saved ? 'want' : null})};
  }
  throw new Error('Unexpected fetch ' + url);
};

const {refreshFavorites} = await import('../static/favorites.mjs');
const {friendlyRequestError, renderRecommenders} = await import('../static/account.mjs');

await refreshFavorites();

// 1. First click on unsaved star saves directly without confirmation dialog.
const newStar = new definedStar('shelf-star');
newStar.dataset.target = 'w:99';
newStar.dataset.title = '初见的作品';
doc.body.append(newStar);
newStar.connectedCallback();
await newStar.activate();
assert.equal(calls.filter(c => c.url === '/api/v1/account/favorites/save/').length, 1);
assert.equal(calls.at(-1).body.saved, true);
assert.equal(doc.querySelector('dialog[data-favorite-confirm]'), null);

// 2. Second click on saved star opens confirmation with title and status; cancel keeps it saved.
const savedStar = new definedStar('shelf-star');
savedStar.dataset.target = 'w:10';
savedStar.dataset.title = '已看完的书';
doc.body.append(savedStar);
savedStar.connectedCallback();
const cancelFlow = savedStar.activate();
const dialog = doc.querySelector('dialog[data-favorite-confirm]');
assert.ok(dialog && dialog.open);
const msg = dialog.querySelector('[data-favorite-confirm-message]').textContent;
assert.ok(msg.includes('《已看完的书》') && msg.includes('读完'));
dialog.querySelector('[data-favorite-confirm-cancel]').dispatch('click');
await cancelFlow;
assert.equal(calls.filter(c => c.url === '/api/v1/account/favorites/save/').length, 1);
assert.equal(savedStar.button.focused, true);

// 2b. Pointer click cancel blurs the star button and dismisses tooltip so it never sticks.
const pointerCancel = savedStar.activate({pointer: true});
assert.equal(dialog.open, true);
dialog.querySelector('[data-favorite-confirm-cancel]').dispatch('click');
await pointerCancel;
assert.equal(savedStar.button.focused, false);
assert.equal(savedStar.control.hasAttribute('data-tooltip-dismissed'), true);

// 3. Confirming removal sends saved=false.
const removeFlow = savedStar.activate();
assert.equal(dialog.open, true);
dialog.querySelector('[data-favorite-confirm-ok]').dispatch('click');
await removeFlow;
assert.equal(calls.filter(c => c.url === '/api/v1/account/favorites/save/').length, 2);
assert.equal(calls.at(-1).body.saved, false);

// 4. renderRecommenders links active readers to /readers/<id>/ and keeps legacy text plain.
const container = doc.createElement('div');
const slot = doc.createElement('div');
slot.setAttribute('data-recommenders', '');
container.append(slot);
renderRecommenders(container, {
  recommenders: [{display_name: '青岚', reader_id: 42}, {display_name: '历史匿名推荐者'}],
  first_recommender: {display_name: '青岚', reader_id: 42, withdrawn: false},
  co_recommenders: [{display_name: '历史匿名推荐者'}],
});
const link = slot.querySelector('a');
assert.ok(link && link.href === '/readers/42/' && link.textContent === '青岚');
const li = slot.querySelector('li');
assert.ok(li && li.querySelector('a') === null && li.textContent === '历史匿名推荐者');

// 5. Network TypeError messages are translated to concise Chinese.
assert.equal(friendlyRequestError(new TypeError('Failed to fetch')), '网络连接失败，请稍后重试');
assert.equal(friendlyRequestError(new Error('Load failed')), '网络连接失败，请稍后重试');
assert.equal(friendlyRequestError(new Error('服务器返回的中文提示')), '服务器返回的中文提示');

console.log('Shelf confirmation dialog and reader profile links passed.');
