export const ALARM = 'novelia-directory-step';
export const MAX_PAGES = 20;
export const POLL_MS = 800;
const OBJECT_ID = /^[a-f0-9]{24}$/;
const LEVELS = new Set(['全部小说', '轻小说', '轻文学', '文学', '非小说']);

export function listing(raw) {
  const u = new URL(raw);
  if (u.protocol !== 'https:' || u.hostname !== 'n.novelia.cc' ||
      u.port || u.username || u.password || u.hash ||
      (u.pathname !== '/wenku' && u.pathname !== '/wenku/')) {
    throw new Error('请打开 https://n.novelia.cc/wenku 文库小说列表页');
  }
  const params = new URLSearchParams(u.searchParams);
  params.delete('page');
  params.sort();
  return {url: u.href, origin: u.origin, filter: params.toString()};
}

// Chrome serializes this function into the selected tab. Keep it self-contained.
// Only read public catalog cards and pagination markers; never read cookies,
// forms, account menus, or novel body text.
export function readListing() {
  const region = document.querySelector('[role="region"][aria-label="文库小说列表"]');
  const nav = region?.querySelector('nav[aria-label="分页"]') || document.querySelector('nav[aria-label="分页"]');
  const pageButtons = nav ? Array.from(nav.querySelectorAll('button[data-slot="item"][data-type="page"]')) : [];
  const activeBtn = pageButtons.find(btn => btn.getAttribute('aria-current') === 'page' || btn.dataset.selected === 'true');
  const readNum = el => {
    const raw = (el?.getAttribute('value') || el?.textContent || '').trim();
    return /^[1-9][0-9]{0,4}$/.test(raw) ? Number(raw) : 0;
  };
  const page = readNum(activeBtn);
  const total_pages = pageButtons.reduce((max, btn) => Math.max(max, readNum(btn)), page);
  const nextBtn = nav?.querySelector('button[aria-label="下一页"]');
  const has_next = Boolean(nextBtn && !nextBtn.disabled && nextBtn.getAttribute('aria-disabled') !== 'true');

  let level = '';
  const levelOptions = new Set(['全部小说', '轻小说', '轻文学', '文学', '非小说']);
  if (region) {
    for (const span of region.querySelectorAll('span.text-primary')) {
      const text = (span.textContent || '').trim();
      if (levelOptions.has(text)) { level = text; break; }
    }
  }

  const cards = [];
  if (region) {
    for (const anchor of region.querySelectorAll('a[href]')) {
      const href = anchor.getAttribute('href');
      if (typeof href !== 'string' || !href.includes('/wenku/')) continue;
      const titleNode = anchor.querySelector('div.line-clamp-2') || anchor;
      const title = (titleNode.textContent || '').replace(/\s+/g, ' ').trim();
      const cover = anchor.querySelector('img')?.getAttribute('src') || '';
      cards.push({href, title, cover});
      if (cards.length >= 120) break;
    }
  }
  return {url: location.href, is_listing: Boolean(region), page, total_pages, has_next, level, cards};
}

// Click the rendered SPA next-page button inside the authorized tab.
export function clickNextPage(expectedCurrentPage) {
  const region = document.querySelector('[role="region"][aria-label="文库小说列表"]');
  if (!region) return {ok: false, reason: '已离开文库小说列表页，已暂停'};
  const nav = region.querySelector('nav[aria-label="分页"]') || document.querySelector('nav[aria-label="分页"]');
  const activeBtn = nav?.querySelector('button[data-slot="item"][data-type="page"][aria-current="page"], button[data-slot="item"][data-type="page"][data-selected="true"]');
  const rawPage = (activeBtn?.getAttribute('value') || activeBtn?.textContent || '').trim();
  const page = /^[1-9][0-9]{0,4}$/.test(rawPage) ? Number(rawPage) : 0;
  if (expectedCurrentPage && page !== expectedCurrentPage) {
    return {ok: false, reason: '当前页码已发生变化，已暂停'};
  }
  const nextBtn = nav?.querySelector('button[aria-label="下一页"]');
  if (!nextBtn || nextBtn.disabled || nextBtn.getAttribute('aria-disabled') === 'true') {
    return {ok: false, reason: '找不到可用的下一页按钮，已暂停'};
  }
  nextBtn.click();
  return {ok: true};
}

// Runs in Chrome's isolated content-script world; wakes controller without
// keeping the service worker alive. Controller rechecks job, tab, and clock.
export function scheduleTick(delay, token) {
  clearTimeout(globalThis.__sharedBooklistNoveliaTimer);
  globalThis.__sharedBooklistNoveliaTimer = setTimeout(() => {
    chrome.runtime.sendMessage({type: 'directory-timer', token}).catch(() => {});
  }, Math.max(0, delay));
}

export function normalizeCover(rawCover, baseUrl) {
  if (typeof rawCover !== 'string') return null;
  const trimmed = rawCover.trim();
  if (!trimmed || trimmed.length > 2048 || trimmed.includes('no_cover')) return null;
  let u;
  try { u = new URL(trimmed, baseUrl); } catch { return null; }
  if (u.protocol !== 'https:' || u.username || u.password) return null;
  return u.href;
}

export function parsePage(raw, {expectedPage = null, expectedLevel = '', expectedFilter = null} = {}) {
  if (!raw?.is_listing || !Array.isArray(raw.cards)) {
    throw new Error('目录页面标识异常，已停止；请检查登录或验证提示');
  }
  const current = listing(raw.url);
  if (expectedFilter !== null && current.filter !== expectedFilter) {
    throw new Error('目录筛选条件已改变，已暂停');
  }
  const page = Number(raw.page);
  if (!Number.isInteger(page) || page < 1 || page > 99999) {
    throw new Error('无法识别当前页码，已暂停');
  }
  if (expectedPage !== null && page !== expectedPage) {
    throw new Error('分页页码未按预期切换，已暂停');
  }
  const level = LEVELS.has(raw.level) ? raw.level : '';
  if (expectedLevel && level && level !== expectedLevel) {
    throw new Error('目录分级筛选已改变，已暂停');
  }

  const seen = new Set();
  const items = [];
  for (const card of raw.cards) {
    if (!card || typeof card.href !== 'string') continue;
    let u;
    try { u = new URL(card.href, current.url); } catch { continue; }
    if (u.protocol !== 'https:' || u.hostname !== 'n.novelia.cc' || u.port || u.username || u.password || u.hash || u.search) {
      continue;
    }
    const match = /^\/wenku\/([a-f0-9]{24})$/.exec(u.pathname);
    if (!match) continue;
    const id = match[1];
    if (!OBJECT_ID.test(id) || seen.has(id)) continue;
    const title = String(card.title || '').replace(/\s+/g, ' ').trim();
    if (!title || title.length > 300) continue;
    seen.add(id);
    items.push({
      id,
      url: `https://n.novelia.cc/wenku/${id}`,
      title,
      cover_url: normalizeCover(card.cover, current.url),
      level: level || null,
    });
  }
  if (!items.length || items.length > 100) {
    throw new Error('目录内容异常或没有作品卡片，已停止');
  }
  const totalPages = Number.isInteger(raw.total_pages) && raw.total_pages >= page ? raw.total_pages : page;
  return {
    url: current.url,
    filter: current.filter,
    page,
    total_pages: totalPages,
    level,
    items,
    has_next: Boolean(raw.has_next),
  };
}

export function exportJob(job) {
  if (!job || !Array.isArray(job.items) || !job.items.length) {
    throw new Error('还没有目录记录');
  }
  return {
    schema_version: 1,
    source: 'novelia-wenku-browser-directory',
    exported_at: new Date().toISOString(),
    status: job.status,
    reason: job.reason,
    level: job.level || null,
    total_pages_seen: job.totalPages || null,
    pages: job.pages,
    items: job.items,
    complete_catalog: false,
    scope: 'User-opened wenku catalog cards only (id, url, title, cover_url); no novel body text, no detail crawl, no direct database write',
  };
}

export async function triggerAutoDownload(api, filename, payload) {
  if (!api?.downloads?.download) return false;
  const text = JSON.stringify(payload, null, 2) + '\n';
  const bytes = new TextEncoder().encode(text);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode(...bytes.subarray(i, i + chunk));
  }
  const url = 'data:application/json;base64,' + btoa(binary);
  await api.downloads.download({url, filename, saveAs: false, conflictAction: 'uniquify'});
  return true;
}
