import {normalizeCover, triggerAutoDownload} from './core.mjs';

export const DETAIL_ALARM = 'novelia-detail-step';
export const MAX_DETAIL_BATCH = 50;
export const DETAIL_POLL_MS = 800;
const OBJECT_ID = /^[a-f0-9]{24}$/;

export function detailUrl(raw) {
  const u = new URL(raw);
  if (u.protocol !== 'https:' || u.hostname !== 'n.novelia.cc' ||
      u.port || u.username || u.password || u.hash || u.search) {
    throw new Error('详情页地址无效');
  }
  const match = /^\/wenku\/([a-f0-9]{24})\/?$/.exec(u.pathname);
  if (!match) throw new Error('详情页地址不是文库作品页');
  return {id: match[1], url: `https://n.novelia.cc/wenku/${match[1]}`};
}

export function normalizeQueueInput(doc) {
  const rawItems = Array.isArray(doc?.items) ? doc.items : Array.isArray(doc) ? doc : null;
  if (!rawItems || !rawItems.length) {
    throw new Error('导入的 JSON 中没有找到作品清单（需要 items 数组）');
  }
  const seen = new Set();
  const queue = [];
  for (const row of rawItems) {
    if (!row || typeof row !== 'object') continue;
    let id = typeof row.id === 'string' ? row.id.trim() : '';
    if (!id && typeof row.url === 'string') {
      try { id = detailUrl(row.url).id; } catch { continue; }
    }
    if (!OBJECT_ID.test(id) || seen.has(id)) continue;
    seen.add(id);
    queue.push({
      id,
      url: `https://n.novelia.cc/wenku/${id}`,
      list_title: String(row.title || row.list_title || '').replace(/\s+/g, ' ').trim().slice(0, 300),
      list_cover_url: normalizeCover(row.cover_url || row.list_cover_url || '', 'https://n.novelia.cc/wenku'),
      level: typeof row.level === 'string' && row.level.trim() ? row.level.trim() : null,
    });
  }
  if (!queue.length) throw new Error('清单中没有有效的文库作品编号');
  return queue;
}

// Chrome serializes this function into the selected tab. Keep it self-contained.
// Only reads public bibliographic metadata on /wenku/<id>; never reads novel
// volumes, chapter text, cookies, forms, or account information.
export function readDetail() {
  const main = document.querySelector('main');
  const titleNode = main?.querySelector('h2.heading-bar');
  const title = (titleNode?.textContent || '').replace(/\s+/g, ' ').trim();
  const coverEl = main?.querySelector('img[alt="cover"]');
  const cover = coverEl?.getAttribute('src') || '';

  const readLabeled = label => {
    const box = main?.querySelector(`div[label="${label}"]`);
    if (!box) return [];
    const values = [];
    for (const anchor of box.querySelectorAll('a')) {
      const text = (anchor.textContent || '').replace(/\s+/g, ' ').trim();
      if (text && !values.includes(text)) values.push(text);
    }
    if (!values.length) {
      const attr = (box.getAttribute('tags') || '').trim();
      if (attr) {
        for (const part of attr.split(',')) {
          const text = part.trim();
          if (text && !values.includes(text)) values.push(text);
        }
      }
    }
    return values;
  };

  const authors = readLabeled('作者');
  const illustrators = readLabeled('画师');
  const publishers = readLabeled('出版');

  let original_title = '';
  let latest_published_at = '';
  const descCandidates = [];
  if (main) {
    for (const p of main.querySelectorAll('p')) {
      if (p.closest('header, nav, footer, aside, button')) continue;
      const rawText = (p.textContent || '').trim();
      if (!rawText) continue;
      if (!original_title && /^原名[：:]/.test(rawText)) {
        original_title = rawText.replace(/^原名[：:]\s*/, '').trim();
        continue;
      }
      if (!latest_published_at && rawText.includes('最新出版于')) {
        const timeEl = p.querySelector('time');
        const dt = (timeEl?.getAttribute('datetime') || timeEl?.textContent || '').trim();
        const dateMatch = /^(\d{4}-\d{2}-\d{2})/.exec(dt);
        latest_published_at = dateMatch ? dateMatch[1] : (timeEl?.textContent || '').trim();
        continue;
      }
      // Preserve <br> line breaks inside the synopsis paragraph.
      const clone = p.cloneNode(true);
      for (const br of clone.querySelectorAll('br')) br.replaceWith('\n');
      const lines = (clone.textContent || '')
        .split('\n')
        .map(line => line.replace(/[ \t]+/g, ' ').trim())
        .filter(Boolean);
      const joined = lines.join('\n').trim();
      if (joined && !/^(原名[：:]|最新出版于|本页面需要)/.test(joined)) {
        descCandidates.push(joined);
      }
    }
  }

  const tags = [];
  if (main) {
    for (const anchor of main.querySelectorAll('a[href*="/wenku?query="]')) {
      if (anchor.closest('div[label]')) continue;
      const href = anchor.getAttribute('href') || '';
      if (!/(?:\$|%24)$/.test(href)) continue;
      const text = (anchor.textContent || '').replace(/\s+/g, ' ').trim();
      if (text && !tags.includes(text)) tags.push(text);
    }
  }

  const mainText = (main?.textContent || '').slice(0, 800);
  const not_found = !title && /(404|不存在|未找到|找不到)/.test(mainText);
  const ready = Boolean(title && (original_title || authors.length || publishers.length || latest_published_at || descCandidates.length || tags.length));
  return {
    url: location.href,
    ready,
    not_found,
    title,
    original_title,
    authors,
    illustrators,
    publishers,
    latest_published_at,
    description: descCandidates[0] || '',
    tags,
    cover,
  };
}

export function scheduleDetailTick(delay, token) {
  clearTimeout(globalThis.__sharedBooklistNoveliaDetailTimer);
  globalThis.__sharedBooklistNoveliaDetailTimer = setTimeout(() => {
    chrome.runtime.sendMessage({type: 'detail-timer', token}).catch(() => {});
  }, Math.max(0, delay));
}

export function parseDetail(raw, expectedItem) {
  const current = detailUrl(raw?.url || '');
  if (expectedItem && current.id !== expectedItem.id) {
    throw new Error('详情页地址与当前任务不一致，已暂停；请检查登录或验证提示');
  }
  if (!raw?.ready) {
    throw new Error('详情页元数据尚未渲染完成');
  }
  const cleanList = arr => Array.isArray(arr)
    ? [...new Set(arr.map(v => String(v || '').replace(/\s+/g, ' ').trim()).filter(v => v && v.length <= 120))].slice(0, 40)
    : [];
  const title = String(raw.title || expectedItem?.list_title || '').replace(/\s+/g, ' ').trim().slice(0, 300);
  if (!title) throw new Error('详情页缺少书名，已暂停');
  const originalTitle = String(raw.original_title || '').replace(/\s+/g, ' ').trim().slice(0, 300) || null;
  const description = String(raw.description || '').trim().slice(0, 5000);
  const coverUrl = normalizeCover(raw.cover || '', current.url) || expectedItem?.list_cover_url || null;
  const latestPublished = /^\d{4}-\d{2}-\d{2}$/.test(String(raw.latest_published_at || '').trim())
    ? String(raw.latest_published_at).trim() : null;

  return {
    id: current.id,
    url: current.url,
    title,
    original_title: originalTitle,
    authors: cleanList(raw.authors),
    illustrators: cleanList(raw.illustrators),
    publishers: cleanList(raw.publishers),
    tags: cleanList(raw.tags),
    description,
    latest_published_at: latestPublished,
    cover_url: coverUrl,
    level: expectedItem?.level || null,
    captured_at: new Date().toISOString(),
  };
}

export function exportDetailJob(job) {
  if (!job || !Array.isArray(job.results) || !job.results.length) {
    throw new Error('还没有提取到详情记录');
  }
  return {
    schema_version: 1,
    source: 'novelia-wenku-browser-details',
    exported_at: new Date().toISOString(),
    status: job.status,
    reason: job.reason,
    queue_total: job.queue.length,
    processed_count: job.cursor,
    items: job.results,
    skipped: job.skipped || [],
    scope: 'User-opened wenku detail metadata only (title, original_title, authors, publishers, tags, description, cover_url); no novel body text',
  };
}

export function createDetailController(api, now = () => Date.now()) {
  const get = async () => (await api.storage.local.get('detailJob')).detailJob || null;
  const save = job => api.storage.local.set({detailJob: job});

  async function halt(job, reason, status = 'paused') {
    await api.alarms.clear(DETAIL_ALARM);
    if (job) {
      const wasRunning = job.status === 'running';
      job.status = status;
      job.reason = reason;
      const count = job.results?.length || 0;
      if (wasRunning && job.autoExport && count > (job.lastAutoExportCount || 0)) {
        try {
          const filename = `novelia-wenku-details-${status}-${count}books-${now()}.json`;
          const ok = await triggerAutoDownload(api, filename, exportDetailJob(job));
          if (ok) {
            job.lastAutoExportCount = count;
            job.reason = `${reason}（已自动导出 JSON）`;
          }
        } catch {
          job.reason = `${reason}（自动导出失败，请手动点导出 JSON）`;
        }
      }
      await save(job);
    }
    return job;
  }

  async function arm(job, delayMs = null) {
    job.timerToken = crypto.randomUUID();
    await save(job);
    const delay = delayMs !== null ? delayMs : Math.max(0, (job.dueAt || 0) - now());
    await api.alarms.create(DETAIL_ALARM, {when: Math.max(now() + 30000, now() + delay)});
    try {
      await api.scripting.executeScript({
        target: {tabId: job.tabId},
        func: scheduleDetailTick,
        args: [delay, job.timerToken],
      });
    } catch {
      // Tab may still be navigating; chrome.alarms or tabs.onUpdated will wake us.
    }
  }

  async function navigateNext(job) {
    if (job.cursor >= job.queue.length) {
      return halt(job, '清单中的全部作品均已处理完毕', 'completed');
    }
    if (job.batchSize !== null && job.batchDone >= job.batchSize) {
      return halt(job, `本批已完成 ${job.batchDone} 本；可导出 JSON 或直接点击「继续下一批」`, 'completed');
    }
    const target = job.queue[job.cursor];
    job.phase = 'loading';
    job.expectedId = target.id;
    job.loadDeadline = now() + 30000;
    await save(job);
    await api.alarms.create(DETAIL_ALARM, {when: now() + 30000});
    await api.tabs.update(job.tabId, {url: target.url});
    return job;
  }

  async function probeDetail(job) {
    const tab = await api.tabs.get(job.tabId);
    if (tab.status !== 'complete') {
      if (now() >= (job.loadDeadline || 0)) {
        return halt(job, '详情页加载超时，已暂停；确认页面正常后可继续');
      }
      await arm(job, DETAIL_POLL_MS);
      return job;
    }
    let current;
    try { current = detailUrl(tab.url); }
    catch {
      return halt(job, '页面已跳转到非详情页，已暂停；请检查是否需要登录或验证');
    }
    if (current.id !== job.expectedId) {
      return halt(job, '当前标签页地址与任务不一致，已暂停');
    }
    const res = await api.scripting.executeScript({target: {tabId: job.tabId}, func: readDetail});
    const raw = res[0]?.result;
    const target = job.queue[job.cursor];
    if (raw?.not_found) {
      job.skipped.push({id: target.id, url: target.url, title: target.list_title, reason: '源站未找到该作品'});
      job.cursor += 1;
      job.batchDone += 1;
      job.phase = 'waiting';
      job.dueAt = now() + job.interval * 1000;
      if (job.cursor >= job.queue.length) return halt(job, '清单中的全部作品均已处理完毕', 'completed');
      if (job.batchSize !== null && job.batchDone >= job.batchSize) return halt(job, `本批已完成 ${job.batchDone} 本；可导出 JSON 或直接点击「继续下一批」`, 'completed');
      await arm(job);
      return job;
    }
    if (!raw?.ready) {
      if (now() >= (job.loadDeadline || 0)) {
        return halt(job, '详情页元数据渲染超时，已暂停；确认页面正常后可继续');
      }
      await arm(job, DETAIL_POLL_MS);
      return job;
    }
    const parsed = parseDetail(raw, target);
    const byId = new Map(job.results.map(item => [item.id, item]));
    byId.set(parsed.id, parsed);
    job.results = [...byId.values()];
    job.cursor += 1;
    job.batchDone += 1;
    job.phase = 'waiting';
    job.dueAt = now() + job.interval * 1000;
    if (job.cursor >= job.queue.length) {
      return halt(job, '清单中的全部作品均已处理完毕', 'completed');
    }
    if (job.batchSize !== null && job.batchDone >= job.batchSize) {
      return halt(job, `本批已完成 ${job.batchDone} 本；可导出 JSON 或直接点击「继续下一批」`, 'completed');
    }
    await arm(job);
    return job;
  }

  async function protect(job, action) {
    try { return await action(); }
    catch (error) {
      const reason = error instanceof Error &&
        /^(请打开|导入|清单|每批|详情页|页面已跳转|当前标签页|无法)/.test(error.message)
        ? error.message
        : '无法读取详情页或页面权限已失效，请回到 n.novelia.cc 标签页后继续';
      return halt(job, reason);
    }
  }

  return {
    get,
    async loadQueue(doc) {
      const old = await get();
      if (old?.status === 'running') throw new Error('请先暂停正在运行的详情抓取任务');
      const queue = normalizeQueueInput(doc);
      const job = {
        tabId: null,
        batchSize: 20,
        interval: 5,
        status: 'idle',
        phase: 'idle',
        reason: `已导入 ${queue.length} 部待抓作品`,
        queue,
        cursor: 0,
        batchDone: 0,
        expectedId: null,
        results: [],
        skipped: [],
        lastAutoExportCount: 0,
        autoExport: true,
        dueAt: 0,
        loadDeadline: 0,
      };
      await api.alarms.clear(DETAIL_ALARM);
      await save(job);
      return job;
    },

    async startBatch(tabId, batchSize, interval, continuous = false, autoExport = true) {
      const limit = continuous ? null : batchSize;
      if ((!continuous && (!Number.isInteger(limit) || limit < 1 || limit > MAX_DETAIL_BATCH)) ||
          !Number.isInteger(interval) || interval < 5 || interval > 300) {
        throw new Error('每批数量应为 1–50，间隔应为 5–300 秒');
      }
      const job = await get();
      if (!job || !job.queue?.length) throw new Error('请先导入待抓清单 JSON');
      if (job.status === 'running') throw new Error('详情抓取正在运行中');
      if (job.cursor >= job.queue.length) throw new Error('当前清单已全部抓取完毕，请导入新清单');
      const tab = await api.tabs.get(tabId);
      let u;
      try { u = new URL(tab.url || ''); } catch { throw new Error('请先打开 https://n.novelia.cc/ 标签页'); }
      if (u.protocol !== 'https:' || u.hostname !== 'n.novelia.cc') {
        throw new Error('请先在 https://n.novelia.cc/ 的标签页启动');
      }
      job.tabId = tabId;
      job.batchSize = limit;
      job.continuous = Boolean(continuous);
      job.autoExport = Boolean(autoExport);
      job.interval = interval;
      job.batchDone = 0;
      job.status = 'running';
      job.reason = '';
      await api.alarms.clear(DETAIL_ALARM);
      await save(job);
      return protect(job, () => navigateNext(job));
    },

    async pause() {
      return halt(await get(), '已手动暂停');
    },

    async resume(tabId, autoExport = null) {
      const job = await get();
      if (!job || job.status !== 'paused') throw new Error('当前没有可继续的详情任务');
      const tab = await api.tabs.get(tabId);
      let u;
      try { u = new URL(tab.url || ''); } catch { throw new Error('请回到 https://n.novelia.cc/ 标签页继续'); }
      if (u.protocol !== 'https:' || u.hostname !== 'n.novelia.cc') {
        throw new Error('请回到 https://n.novelia.cc/ 标签页继续');
      }
      job.tabId = tabId;
      if (autoExport !== null) job.autoExport = Boolean(autoExport);
      job.status = 'running';
      job.reason = '';
      return protect(job, async () => {
        if (job.phase === 'loading' && job.expectedId) {
          job.loadDeadline = now() + 30000;
          return probeDetail(job);
        }
        job.dueAt = now() + job.interval * 1000;
        await arm(job);
        return job;
      });
    },

    async loaded(tabId) {
      const job = await get();
      if (!job || job.status !== 'running' || job.tabId !== tabId || job.phase !== 'loading') return job;
      return protect(job, () => probeDetail(job));
    },

    async tick(tabId = null, token = null) {
      const job = await get();
      if (!job || job.status !== 'running') return job;
      if (tabId !== null && (tabId !== job.tabId || token !== job.timerToken)) return job;
      return protect(job, async () => {
        if (job.phase === 'loading') return probeDetail(job);
        if (now() < job.dueAt) { await arm(job); return job; }
        return navigateNext(job);
      });
    },

    async removed(tabId) {
      const job = await get();
      if (job?.tabId === tabId && job.status === 'running') {
        return halt(job, '任务标签页已关闭');
      }
    },

    async startup() {
      const job = await get();
      if (job?.status === 'running') {
        return halt(job, '浏览器重启或扩展更新后已暂停，请检查页面');
      }
    },
  };
}
