import {
  ALARM, MAX_PAGES, POLL_MS,
  clickNextPage, exportJob, listing, parsePage, readListing, scheduleTick, triggerAutoDownload,
} from './core.mjs';

export function createController(api, now = () => Date.now()) {
  const get = async () => (await api.storage.local.get('job')).job || null;
  const save = job => api.storage.local.set({job});

  async function halt(job, reason, status = 'paused') {
    await api.alarms.clear(ALARM);
    if (job) {
      const wasRunning = job.status === 'running';
      job.status = status;
      job.reason = reason;
      const count = job.items?.length || 0;
      if (wasRunning && job.autoExport && count > (job.lastAutoExportCount || 0)) {
        try {
          const filename = `novelia-wenku-directory-${status}-${count}books-${now()}.json`;
          const ok = await triggerAutoDownload(api, filename, exportJob(job));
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
    await api.alarms.create(ALARM, {when: Math.max(now() + 30000, now() + delay)});
    await api.scripting.executeScript({
      target: {tabId: job.tabId},
      func: scheduleTick,
      args: [delay, job.timerToken],
    });
  }

  async function readTab(job) {
    const tab = await api.tabs.get(job.tabId);
    if (tab.status !== 'complete') throw new Error('目录尚未加载完成，请加载完成后再继续');
    listing(tab.url);
    const results = await api.scripting.executeScript({target: {tabId: job.tabId}, func: readListing});
    return results[0]?.result;
  }

  async function collectCurrent(job, expectedPage = null) {
    const raw = await readTab(job);
    const parsed = parsePage(raw, {
      expectedPage,
      expectedLevel: job.level || '',
      expectedFilter: job.filter ?? null,
    });
    if (job.pages.some(row => row.page === parsed.page)) {
      throw new Error('遇到重复分页，已暂停');
    }
    if (!job.level && parsed.level) job.level = parsed.level;
    if (job.filter === null || job.filter === undefined) job.filter = parsed.filter;
    job.totalPages = parsed.total_pages;

    const existing = new Map((job.items || []).map(item => [item.id, item]));
    for (const item of parsed.items) {
      if (!existing.has(item.id)) existing.set(item.id, item);
    }
    job.items = [...existing.values()];
    const ids = parsed.items.map(item => item.id);
    job.pages.push({
      page: parsed.page,
      url: parsed.url,
      ids,
      captured_at: new Date(now()).toISOString(),
    });
    job.currentPage = parsed.page;
    job.currentUrl = parsed.url;
    job.lastPageIds = ids;
    job.hasNext = parsed.has_next;
    job.phase = 'waiting';
    job.dueAt = now() + job.interval * 1000;
    job.expectedPage = null;

    if (!job.hasNext) return halt(job, '本目录已到末页；不代表全站目录完整', 'completed');
    if (job.maxPages !== null && job.pages.length >= job.maxPages) return halt(job, '已达到本轮页数上限', 'completed');
    await arm(job);
    return job;
  }

  async function protect(job, action) {
    try { return await action(); }
    catch (error) {
      const reason = error instanceof Error &&
        /^(请打开|目录|无法识别|分页|当前页码|找不到可用|已离开|遇到重复|下一页)/.test(error.message)
        ? error.message
        : '无法读取目录或页面权限已失效，请回到原目录后继续';
      return halt(job, reason);
    }
  }

  return {
    get,
    async start(tabId, maxPages, interval, replace = false, continuous = false, autoExport = true) {
      const limit = continuous ? null : maxPages;
      if ((!continuous && (!Number.isInteger(limit) || limit < 1 || limit > MAX_PAGES)) ||
          !Number.isInteger(interval) || interval < 5 || interval > 300) {
        throw new Error('页数应为 1–20，间隔应为 5–300 秒');
      }
      const old = await get();
      if (old?.status === 'running') throw new Error('请先暂停正在运行的任务');
      if (old?.pages?.length && !replace) throw new Error('请先导出记录，再确认开始新一轮');
      const tab = await api.tabs.get(tabId);
      const current = listing(tab.url);
      const job = {
        tabId, maxPages: limit, continuous: Boolean(continuous), autoExport: Boolean(autoExport), interval,
        status: 'running', phase: 'loading', reason: '',
        filter: current.filter, level: '', totalPages: 0,
        currentPage: 0, currentUrl: current.url, expectedPage: null,
        hasNext: false, lastPageIds: [], pages: [], items: [], lastAutoExportCount: 0,
        dueAt: 0, loadDeadline: 0,
      };
      await api.alarms.clear(ALARM);
      await save(job);
      return protect(job, () => collectCurrent(job, null));
    },

    async pause() {
      return halt(await get(), '已手动暂停');
    },

    async resume(tabId, autoExport = null) {
      const job = await get();
      if (!job || job.status !== 'paused' || job.tabId !== tabId) {
        throw new Error('请在原任务标签页继续');
      }
      const tab = await api.tabs.get(tabId);
      listing(tab.url);
      if (autoExport !== null) job.autoExport = Boolean(autoExport);
      job.status = 'running';
      job.reason = '';
      return protect(job, async () => {
        if (job.phase === 'advancing' && job.expectedPage) {
          job.loadDeadline = now() + 30000;
          await arm(job, POLL_MS);
          return job;
        }
        if (job.phase === 'loading') {
          return collectCurrent(job, job.expectedPage);
        }
        job.dueAt = now() + job.interval * 1000;
        await arm(job);
        return job;
      });
    },

    async tick(tabId = null, token = null) {
      const job = await get();
      if (!job || job.status !== 'running') return job;
      if (tabId !== null && (tabId !== job.tabId || token !== job.timerToken)) return job;

      return protect(job, async () => {
        if (job.phase === 'advancing') {
          const raw = await readTab(job);
          if (!raw?.is_listing) throw new Error('目录页面标识异常，已停止；请检查登录或验证提示');
          const nextIds = (raw.cards || [])
            .map(c => /^\/wenku\/([a-f0-9]{24})$/.exec(new URL(c.href, raw.url).pathname)?.[1])
            .filter(Boolean);
          const sameAsPrev = nextIds.length > 0 &&
            nextIds.length === (job.lastPageIds || []).length &&
            nextIds.every((id, idx) => id === job.lastPageIds[idx]);
          if (Number(raw.page) === job.expectedPage && nextIds.length > 0 && !sameAsPrev) {
            return collectCurrent(job, job.expectedPage);
          }
          if (now() >= (job.loadDeadline || 0)) {
            return halt(job, '下一页加载超时，已暂停；确认页面正常后可继续');
          }
          await arm(job, POLL_MS);
          return job;
        }

        if (job.phase === 'loading') {
          if (job.loadDeadline && now() < job.loadDeadline) {
            await arm(job, POLL_MS);
            return job;
          }
          return halt(job, '页面加载未完成，已暂停；可加载完成后继续');
        }

        if (now() < job.dueAt) {
          await arm(job);
          return job;
        }

        const tab = await api.tabs.get(job.tabId);
        if (listing(tab.url).filter !== job.filter) {
          throw new Error('目录筛选条件已改变，已暂停');
        }
        const clicked = await api.scripting.executeScript({
          target: {tabId: job.tabId},
          func: clickNextPage,
          args: [job.currentPage],
        });
        const outcome = clicked[0]?.result;
        if (!outcome?.ok) {
          throw new Error(outcome?.reason || '找不到可用的下一页按钮，已暂停');
        }
        job.phase = 'advancing';
        job.expectedPage = job.currentPage + 1;
        job.loadDeadline = now() + 30000;
        await arm(job, POLL_MS);
        return job;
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
