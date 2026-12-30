import test from 'node:test';
import assert from 'node:assert/strict';
import {ALARM, exportJob, listing, normalizeCover, parsePage} from './core.mjs';
import {createController} from './controller.mjs';
import {
  DETAIL_ALARM, createDetailController, detailUrl,
  exportDetailJob, normalizeQueueInput, parseDetail,
} from './detail.mjs';

const idOf = n => String(n).padStart(24, '0');

function makePage(page, totalPages = 417, {level = '全部小说', hasNext = true, count = 2} = {}) {
  const cards = [];
  for (let i = 1; i <= count; i++) {
    const id = idOf(page * 100 + i);
    cards.push({
      href: `https://n.novelia.cc/wenku/${id}`,
      title: `  示例文库书 ${page}-${i}  `,
      cover: i === 2 ? 'https://n.novelia.cc/assets/no_cover.c90924af53e4.webp' : `https://img.example.test/${id}.jpg`,
    });
  }
  return {
    url: page === 1 ? 'https://n.novelia.cc/wenku' : `https://n.novelia.cc/wenku?page=${page}`,
    is_listing: true,
    page,
    total_pages: totalPages,
    has_next: hasNext,
    level,
    cards,
  };
}

function harness(initialPages) {
  let clock = 1_700_000_000_000;
  let tabUrl = 'https://n.novelia.cc/wenku';
  let pageIndex = 0;
  let pendingAdvance = false;
  let state = {};
  let alarm = null;
  let scheduled = null;
  let clickResult = {ok: true};

  const api = {
    storage: {
      local: {
        async get(key) { return {[key]: state[key] ? structuredClone(state[key]) : undefined}; },
        async set(patch) { state = {...state, ...structuredClone(patch)}; },
      },
    },
    alarms: {
      async clear(name) { if (alarm?.name === name) alarm = null; },
      async create(name, info) { alarm = {name, ...info}; },
    },
    tabs: {
      async get(tabId) { return {id: tabId, status: 'complete', url: tabUrl}; },
    },
    scripting: {
      async executeScript({func, args = []}) {
        if (func.name === 'readListing') {
          if (pendingAdvance && pageIndex + 1 < initialPages.length) {
            pageIndex += 1;
            tabUrl = initialPages[pageIndex].url;
            pendingAdvance = false;
          }
          return [{result: structuredClone(initialPages[pageIndex])}];
        }
        if (func.name === 'clickNextPage') {
          if (clickResult.ok) pendingAdvance = true;
          return [{result: clickResult}];
        }
        if (func.name === 'scheduleTick') {
          scheduled = {delay: args[0], token: args[1]};
          return [{result: undefined}];
        }
        throw new Error('Unexpected script ' + func.name);
      },
    },
  };

  return {
    api,
    now: () => clock,
    advance(ms) { clock += ms; },
    get alarm() { return alarm; },
    get scheduled() { return scheduled; },
  };
}

test('listing accepts only HTTPS n.novelia.cc/wenku and normalizes non-page filters', () => {
  assert.deepEqual(listing('https://n.novelia.cc/wenku?page=3&selected=1'), {
    url: 'https://n.novelia.cc/wenku?page=3&selected=1',
    origin: 'https://n.novelia.cc',
    filter: 'selected=1',
  });
  assert.throws(() => listing('http://n.novelia.cc/wenku'));
  assert.throws(() => listing('https://n.novelia.cc/wenku/65f406dcf6c2dd6e248b1246'));
  assert.throws(() => listing('https://n.novelia.cc/novel'));
});

test('parsePage extracts deduplicated wenku cards and drops no_cover placeholders', () => {
  const raw = makePage(1, 417, {level: '轻小说', count: 2});
  raw.cards.push(raw.cards[0]);
  const parsed = parsePage(raw);
  assert.equal(parsed.items.length, 2);
  assert.equal(parsed.items[1].cover_url, null);
  assert.equal(normalizeCover('javascript:alert(1)', 'https://n.novelia.cc/wenku'), null);
});

test('list controller walks SPA pages with bounded interval and exports schema', async () => {
  const env = harness([makePage(1), makePage(2), makePage(3)]);
  const ctrl = createController(env.api, env.now);
  let job = await ctrl.start(7, 2, 5);
  assert.equal(job.status, 'running');
  assert.equal(env.alarm.name, ALARM);
  env.advance(5000);
  job = await ctrl.tick(7, env.scheduled.token);
  assert.equal(job.phase, 'advancing');
  env.advance(800);
  job = await ctrl.tick(7, env.scheduled.token);
  assert.equal(job.status, 'completed');
  assert.equal(exportJob(job).items.length, 4);
});

test('detailUrl, normalizeQueueInput, and parseDetail validate and clean bibliographic metadata', () => {
  const id = '6450c42184972153850fa7f5';
  assert.equal(detailUrl(`https://n.novelia.cc/wenku/${id}`).id, id);
  assert.throws(() => detailUrl('https://n.novelia.cc/wenku'));
  const queue = normalizeQueueInput({
    items: [
      {id, title: '龙王的工作！', cover_url: 'https://images-cn.ssl-images-amazon.cn/images/I/51s4Hly5i5L.jpg', level: '轻小说'},
      {id, title: '重复'},
    ],
  });
  assert.equal(queue.length, 1);

  const parsed = parseDetail({
    url: `https://n.novelia.cc/wenku/${id}`,
    ready: true,
    not_found: false,
    title: '龙王的工作！',
    original_title: 'りゅうおうのおしごと!',
    authors: ['白鳥士郎', '白鳥士郎'],
    illustrators: ['しらび'],
    publishers: ['SBクリエイティブ', 'GA文庫'],
    latest_published_at: '2026-07-15',
    description: '玄关门一打开\n测试简介',
    tags: ['日常', '竞技', '日常'],
    cover: 'https://images-cn.ssl-images-amazon.cn/images/I/51s4Hly5i5L.jpg',
  }, queue[0]);
  assert.equal(parsed.original_title, 'りゅうおうのおしごと!');
  assert.deepEqual(parsed.authors, ['白鳥士郎']);
  assert.deepEqual(parsed.publishers, ['SBクリエイティブ', 'GA文庫']);
  assert.deepEqual(parsed.tags, ['日常', '竞技']);
  assert.equal(parsed.latest_published_at, '2026-07-15');
});

test('detail controller fetches batched details with resume across batches and skips 404 entries', async () => {
  const id1 = idOf(1), id2 = idOf(2), id3 = idOf(3);
  let clock = 1_700_000_000_000;
  let tabUrl = 'https://n.novelia.cc/wenku';
  let state = {};
  let alarm = null;
  let scheduled = null;
  const pages = {
    [id1]: {url: `https://n.novelia.cc/wenku/${id1}`, ready: true, not_found: false, title: '书一', original_title: '本1', authors: ['作者A'], illustrators: [], publishers: ['GA文庫'], latest_published_at: '2026-01-01', description: '简介1', tags: ['校园'], cover: 'https://img.example.test/1.jpg'},
    [id2]: {url: `https://n.novelia.cc/wenku/${id2}`, ready: false, not_found: true, title: ''},
    [id3]: {url: `https://n.novelia.cc/wenku/${id3}`, ready: true, not_found: false, title: '书三', original_title: '本3', authors: ['作者C'], illustrators: [], publishers: ['电击文库'], latest_published_at: '2026-02-02', description: '简介3', tags: ['日常'], cover: 'https://img.example.test/3.jpg'},
  };
  const api = {
    storage: {
      local: {
        async get(k) { return {[k]: state[k] ? structuredClone(state[k]) : undefined}; },
        async set(p) { state = {...state, ...structuredClone(p)}; },
      },
    },
    alarms: {
      async clear(n) { if (alarm?.name === n) alarm = null; },
      async create(n, info) { alarm = {name: n, ...info}; },
    },
    tabs: {
      async get(id) { return {id, status: 'complete', url: tabUrl}; },
      async update(id, {url}) { tabUrl = url; },
    },
    scripting: {
      async executeScript({func, args = []}) {
        if (func.name === 'readDetail') {
          const curId = detailUrl(tabUrl).id;
          return [{result: structuredClone(pages[curId])}];
        }
        if (func.name === 'scheduleDetailTick') {
          scheduled = {delay: args[0], token: args[1]};
          return [{result: undefined}];
        }
        throw new Error('Unexpected ' + func.name);
      },
    },
  };

  const ctrl = createDetailController(api, () => clock);
  await ctrl.loadQueue({items: [{id: id1, title: '书一'}, {id: id2, title: '已删'}, {id: id3, title: '书三'}]});
  let job = await ctrl.startBatch(5, 2, 5);
  assert.equal(job.status, 'running');
  assert.equal(alarm.name, DETAIL_ALARM);

  // Page 1 loads and finishes.
  job = await ctrl.loaded(5);
  assert.equal(job.results.length, 1);
  assert.equal(job.cursor, 1);
  assert.equal(scheduled.delay, 5000);

  // Wait 5s -> navigates to id2 (404 skipped) -> completes batch of 2.
  clock += 5000;
  job = await ctrl.tick(5, scheduled.token);
  job = await ctrl.loaded(5);
  assert.equal(job.status, 'completed');
  assert.equal(job.cursor, 2);
  assert.equal(job.skipped.length, 1);

  // Continue next batch -> fetches id3 -> completes entire queue.
  job = await ctrl.startBatch(5, 2, 5);
  job = await ctrl.loaded(5);
  assert.equal(job.status, 'completed');
  assert.equal(job.cursor, 3);
  const exported = exportDetailJob(job);
  assert.equal(exported.items.length, 2);
  assert.equal(exported.skipped.length, 1);
  assert.equal(exported.items[1].original_title, '本3');
});

test('continuous mode runs past batch/page cap until end in both list and detail controllers', async () => {
  // List continuous mode: runs through all 3 pages until has_next=false even though maxPages is ignored.
  const listEnv = harness([makePage(1, 3), makePage(2, 3), makePage(3, 3, {hasNext: false})]);
  const listCtrl = createController(listEnv.api, listEnv.now);
  let ljob = await listCtrl.start(1, 1, 5, true, true);
  assert.equal(ljob.continuous, true);
  assert.equal(ljob.maxPages, null);
  for (let i = 0; i < 2; i++) {
    listEnv.advance(5000);
    await listCtrl.tick(1, listEnv.scheduled.token);
    listEnv.advance(800);
    ljob = await listCtrl.tick(1, listEnv.scheduled.token);
  }
  assert.equal(ljob.status, 'completed');
  assert.equal(ljob.pages.length, 3);
  assert.match(ljob.reason, /末页/);

  // Detail continuous mode: runs through all 3 items until queue ends.
  const id1 = idOf(11), id2 = idOf(12), id3 = idOf(13);
  let clock = 1_700_000_000_000;
  let tabUrl = 'https://n.novelia.cc/wenku';
  let state = {};
  let scheduled = null;
  const makeD = id => ({url: `https://n.novelia.cc/wenku/${id}`, ready: true, not_found: false, title: `书${id.slice(-2)}`, original_title: `原${id.slice(-2)}`, authors: ['作者'], illustrators: [], publishers: ['文库'], latest_published_at: '2026-01-01', description: '简介', tags: [], cover: ''});
  const api = {
    storage: {local: {async get(k) { return {[k]: state[k] ? structuredClone(state[k]) : undefined}; }, async set(p) { state = {...state, ...structuredClone(p)}; }}},
    alarms: {async clear() {}, async create() {}},
    tabs: {async get(id) { return {id, status: 'complete', url: tabUrl}; }, async update(id, {url}) { tabUrl = url; }},
    scripting: {async executeScript({func, args = []}) {
      if (func.name === 'readDetail') return [{result: makeD(detailUrl(tabUrl).id)}];
      if (func.name === 'scheduleDetailTick') { scheduled = {delay: args[0], token: args[1]}; return [{result: undefined}]; }
      throw new Error('Unexpected ' + func.name);
    }},
  };
  const dCtrl = createDetailController(api, () => clock);
  await dCtrl.loadQueue({items: [{id: id1}, {id: id2}, {id: id3}]});
  let djob = await dCtrl.startBatch(2, 1, 5, true);
  assert.equal(djob.continuous, true);
  assert.equal(djob.batchSize, null);
  djob = await dCtrl.loaded(2);
  clock += 5000; await dCtrl.tick(2, scheduled.token); djob = await dCtrl.loaded(2);
  clock += 5000; await dCtrl.tick(2, scheduled.token); djob = await dCtrl.loaded(2);
  assert.equal(djob.status, 'completed');
  assert.equal(djob.results.length, 3);
  assert.match(djob.reason, /全部作品/);
});

test('auto-export downloads valid JSON once on completion or pause when enabled and skips duplicates', async () => {
  const downloads = [];
  const listEnv = harness([makePage(1, 2), makePage(2, 2, {hasNext: false})]);
  listEnv.api.downloads = {async download(opts) { downloads.push(opts); return downloads.length; }};
  const listCtrl = createController(listEnv.api, listEnv.now);

  await listCtrl.start(1, 1, 5, true, true, true);
  let ljob = await listCtrl.pause();
  assert.equal(downloads.length, 1);
  assert.match(downloads[0].filename, /^novelia-wenku-directory-paused-2books-\d+\.json$/);
  const decoded = JSON.parse(Buffer.from(downloads[0].url.split(',')[1], 'base64').toString('utf8'));
  assert.equal(decoded.items.length, 2);
  assert.match(ljob.reason, /已自动导出 JSON/);

  // Pausing again without new data does not trigger a duplicate download.
  await listCtrl.pause();
  assert.equal(downloads.length, 1);

  // Resume and run to completion -> exports updated 4-book JSON once.
  await listCtrl.resume(1, true);
  listEnv.advance(5000);
  await listCtrl.tick(1, listEnv.scheduled.token);
  listEnv.advance(800);
  ljob = await listCtrl.tick(1, listEnv.scheduled.token);
  assert.equal(ljob.status, 'completed');
  assert.equal(downloads.length, 2);
  assert.match(downloads[1].filename, /^novelia-wenku-directory-completed-4books-\d+\.json$/);

  // Detail auto-export when enabled vs disabled.
  const id1 = idOf(21);
  let state = {};
  let tabUrl = 'https://n.novelia.cc/wenku';
  const detailDownloads = [];
  const dApi = {
    storage: {local: {async get(k) { return {[k]: state[k] ? structuredClone(state[k]) : undefined}; }, async set(p) { state = {...state, ...structuredClone(p)}; }}},
    alarms: {async clear() {}, async create() {}},
    downloads: {async download(opts) { detailDownloads.push(opts); return detailDownloads.length; }},
    tabs: {async get(id) { return {id, status: 'complete', url: tabUrl}; }, async update(id, {url}) { tabUrl = url; }},
    scripting: {async executeScript({func}) {
      if (func.name === 'readDetail') return [{result: {url: `https://n.novelia.cc/wenku/${id1}`, ready: true, not_found: false, title: '自动导出测试', original_title: 'テスト', authors: ['作者'], illustrators: [], publishers: ['文库'], latest_published_at: '2026-01-01', description: '简介', tags: [], cover: ''}}];
      return [{result: undefined}];
    }},
  };
  const dCtrl = createDetailController(dApi, () => 1_700_000_000_000);
  await dCtrl.loadQueue({items: [{id: id1}]});
  await dCtrl.startBatch(3, 1, 5, false, true);
  const djob = await dCtrl.loaded(3);
  assert.equal(djob.status, 'completed');
  assert.equal(detailDownloads.length, 1);
  assert.match(detailDownloads[0].filename, /^novelia-wenku-details-completed-1books-\d+\.json$/);
  const dDecoded = JSON.parse(Buffer.from(detailDownloads[0].url.split(',')[1], 'base64').toString('utf8'));
  assert.equal(dDecoded.items[0].title, '自动导出测试');

  // Disabled auto-export downloads nothing.
  await dCtrl.loadQueue({items: [{id: id1}]});
  await dCtrl.startBatch(3, 1, 5, false, false);
  await dCtrl.loaded(3);
  assert.equal(detailDownloads.length, 1);
});
