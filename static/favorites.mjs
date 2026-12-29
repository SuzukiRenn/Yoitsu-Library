import {accountPost, friendlyRequestError} from './account.mjs?v=20261229-profile-vis-4';

const owner = Number(document.body.dataset.readerId);
const STATUS_LABELS = {want: '待读', reading: '在读', done: '读完'};
let saved = new Set(), statuses = new Map(), ready = false, loading;
const pending = new Set();

function repaint() {
  for (const star of document.querySelectorAll('shelf-star')) star.paint();
}

export function statusLabel(code) {
  return STATUS_LABELS[code] || '待读';
}

export function pulseNode(node, className = 'count-updated') {
  if (!node || !node.classList) return;
  node.classList.remove(className);
  void node.offsetWidth;
  node.classList.add(className);
}

export async function refreshFavorites() {
  if (!owner || loading) return loading;
  loading = (async () => {
    let response;
    try {
      response = await fetch('/api/v1/account/favorites/', {cache: 'no-store', credentials: 'same-origin'});
    } catch (error) {
      throw new Error(friendlyRequestError(error, '网络连接失败，点击重试'));
    }
    if (!response.ok) throw new Error('收藏状态读取失败，点击重试');
    const data = await response.json();
    if (data.account !== owner) throw new Error('账号已切换，请刷新');
    saved = new Set(data.targets);
    statuses = new Map(Object.entries(data.statuses || {}));
    ready = true;
  })();
  try { await loading; }
  finally { loading = null; repaint(); }
}

export function getSavedTargets() {
  return saved;
}

export function markTargetSaved(target, status = 'want') {
  saved.add(target);
  statuses.set(target, status);
  repaint();
}

export function confirmShelfRemoval({title = '', status = 'want', trigger = null} = {}) {
  let dialog = document.querySelector('dialog[data-favorite-confirm]');
  if (!dialog) {
    dialog = document.createElement('dialog');
    dialog.className = 'withdraw-confirm';
    dialog.setAttribute('data-favorite-confirm', '');
    dialog.setAttribute('aria-labelledby', 'favorite-confirm-title');
    dialog.innerHTML = (
      '<h2 id="favorite-confirm-title">移出我的书架</h2>' +
      '<p data-favorite-confirm-message></p>' +
      '<div class="form-actions">' +
      '<button type="button" data-favorite-confirm-cancel>取消</button>' +
      '<button type="button" class="primary" data-favorite-confirm-ok>确认移出</button>' +
      '</div>'
    );
    document.body.append(dialog);
  }
  const label = statusLabel(status);
  const subject = title ? `《${title}》` : '这本书';
  dialog.querySelector('[data-favorite-confirm-message]').textContent =
    `${subject}目前在你的书架中（状态：${label}）。确认将它移出我的书架吗？`;
  return new Promise(resolve => {
    const cancel = dialog.querySelector('[data-favorite-confirm-cancel]');
    const ok = dialog.querySelector('[data-favorite-confirm-ok]');
    let decided = false;
    const finish = result => {
      if (decided) return;
      decided = true;
      cancel.removeEventListener('click', onCancel);
      ok.removeEventListener('click', onOk);
      dialog.removeEventListener('click', onBackdrop);
      dialog.removeEventListener('close', onClose);
      if (dialog.open) dialog.close();
      if (!result && trigger?.focus) trigger.focus();
      resolve(result);
    };
    const onCancel = () => finish(false);
    const onOk = () => finish(true);
    const onClose = () => finish(false);
    const onBackdrop = event => {
      if (event.target !== dialog) return;
      const box = dialog.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) {
        finish(false);
      }
    };
    cancel.addEventListener('click', onCancel);
    ok.addEventListener('click', onOk);
    dialog.addEventListener('click', onBackdrop);
    dialog.addEventListener('close', onClose);
    if (typeof dialog.showModal === 'function') dialog.showModal();
    else dialog.setAttribute('open', '');
    cancel.focus();
  });
}

function inferTitle(star) {
  if (star.dataset.title) return star.dataset.title.trim();
  const host = star.closest('.favorite-host, .dialog-book');
  const heading = host?.querySelector('.book-title, h1, #work-title, h2, h3');
  return heading ? heading.textContent.replace(/\s+/g, ' ').trim() : '';
}

class ShelfStar extends HTMLElement {
  connectedCallback() {
    if (!this.button) {
      this.button = document.createElement('button');
      this.button.type = 'button';
      this.button.className = 'favorite-toggle';
      this.button.innerHTML = '<svg viewBox="0 0 24 24" aria-hidden="true" focusable="false"><path d="m12 3 2.74 5.75 6.31.84-4.61 4.4 1.15 6.27L12 17.18l-5.59 3.08 1.15-6.27-4.61-4.4 6.31-.84Z"/></svg>';
      this.note = document.createElement('span');
      this.note.className = 'favorite-notice';
      this.note.setAttribute('role', 'status');
      this.button.addEventListener('click', event => {
        event.stopPropagation();
        const pointer = Boolean(event.detail && event.detail > 0);
        this.control?.setAttribute('data-tooltip-dismissed', '');
        if (pointer) this.button.blur?.();
        this.activate({pointer}).catch(error => { this.note.textContent = error.message; });
      });
      const control = document.createElement('span');
      control.className = 'recommend-control';
      this.control = control;
      this.tip = document.createElement('span');
      this.tip.className = 'control-tooltip';
      this.tip.setAttribute('role', 'tooltip');
      control.append(this.button, this.tip);
      this.append(control, this.note);
    }
    this.paint();
    if (owner && !ready && !loading) refreshFavorites().catch(error => { this.note.textContent = error.message; });
  }
  paint() {
    if (!this.button) return;
    const target = this.dataset.target;
    const active = saved.has(target);
    this.button.setAttribute('aria-pressed', String(active));
    const text = active ? '移出我的书架' : '加入我的书架';
    this.button.setAttribute('aria-label', text);
    this.tip.textContent = text;
    this.button.disabled = pending.has(target);
  }
  async activate({pointer = false} = {}) {
    if (!owner) {
      location.assign('/account/login/?next=' + encodeURIComponent(location.pathname + location.search + location.hash));
      return;
    }
    this.note.textContent = '';
    if (!ready) await refreshFavorites();
    const target = this.dataset.target;
    if (pending.has(target)) return;
    const currentlySaved = saved.has(target);
    if (currentlySaved) {
      const confirmed = await confirmShelfRemoval({
        title: inferTitle(this),
        status: statuses.get(target) || 'want',
        trigger: pointer ? null : this.button,
      });
      if (pointer) {
        this.control?.setAttribute('data-tooltip-dismissed', '');
        this.button.blur?.();
      }
      if (!confirmed) return;
    }
    pending.add(target);
    repaint();
    try {
      const result = await accountPost('/api/v1/account/favorites/save/', {
        account_id: owner, target, saved: !currentlySaved,
      });
      for (const key of [target, result.target]) {
        if (result.saved) {
          saved.add(key);
          statuses.set(key, result.status || 'want');
        } else {
          saved.delete(key);
          statuses.delete(key);
        }
      }
      pulseNode(this.button, 'star-updated');
      if (!result.saved && this.closest('.private-shelf')) location.reload();
    } finally { pending.delete(target); repaint(); }
  }
}

customElements.define('shelf-star', ShelfStar);
window.addEventListener('pageshow', event => {
  if (event.persisted && owner && document.querySelector('shelf-star')) {
    if (document.querySelector('.private-shelf')) location.reload();
    else refreshFavorites().catch(() => { ready = false; });
  }
});
