import {accountPost} from './account.mjs?v=20261127-help-replies-1';

const owner = Number(document.body.dataset.readerId);
let saved = new Set(), ready = false, loading;
const pending = new Set();

function repaint() {
  for (const star of document.querySelectorAll('shelf-star')) star.paint();
}

async function refresh() {
  if (!owner || loading) return loading;
  loading = (async () => {
    const response = await fetch('/api/v1/account/favorites/', {cache:'no-store', credentials:'same-origin'});
    if (!response.ok) throw new Error('收藏状态读取失败，点击重试');
    const data = await response.json();
    if (data.account !== owner) throw new Error('账号已切换，请刷新');
    saved = new Set(data.targets);
    ready = true;
  })();
  try { await loading; }
  finally { loading = null; repaint(); }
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
        this.activate().catch(error => { this.note.textContent = error.message; });
      });
      const control = document.createElement('span');
      control.className = 'recommend-control';
      this.tip = document.createElement('span');
      this.tip.className = 'control-tooltip';
      this.tip.setAttribute('role', 'tooltip');
      control.append(this.button, this.tip);
      this.append(control, this.note);
    }
    this.paint();
    if (owner && !ready && !loading) refresh().catch(error => { this.note.textContent = error.message; });
  }
  paint() {
    if (!this.button) return;
    const active = saved.has(this.dataset.target);
    this.button.setAttribute('aria-pressed', String(active));
    const text = active ? '取消收藏' : '收藏到我的书架';
    this.button.setAttribute('aria-label', text);
    this.tip.textContent = text;
    this.button.disabled = pending.has(this.dataset.target);
  }
  async activate() {
    if (!owner) {
      location.assign('/account/login/?next=' + encodeURIComponent(location.pathname + location.search + location.hash));
      return;
    }
    this.note.textContent = '';
    if (!ready) await refresh();
    const target = this.dataset.target;
    if (pending.has(target)) return;
    pending.add(target);
    repaint();
    try {
      const result = await accountPost('/api/v1/account/favorites/save/', {
        account_id: owner, target, saved: !saved.has(target)
      });
      for (const key of [target, result.target]) {
        if (result.saved) saved.add(key);
        else saved.delete(key);
      }
      if (!result.saved && this.closest('.private-shelf')) location.reload();
    } finally { pending.delete(target); repaint(); }
  }
}

customElements.define('shelf-star', ShelfStar);
window.addEventListener('pageshow', event => {
  if (event.persisted && owner && document.querySelector('shelf-star')) {
    if (document.querySelector('.private-shelf')) location.reload();
    else refresh().catch(() => { ready = false; });
  }
});
