import {exportJob} from './core.mjs';
import {exportDetailJob} from './detail.mjs';

const $ = id => document.getElementById(id);
let job = null;
let detailJob = null;

function selectTab(mode) {
  const isDetail = mode === 'detail';
  $('tab-list').setAttribute('aria-selected', String(!isDetail));
  $('tab-detail').setAttribute('aria-selected', String(isDetail));
  $('pane-list').hidden = isDetail;
  $('pane-detail').hidden = !isDetail;
  $('error').textContent = '';
}
$('tab-list').addEventListener('click', () => selectTab('list'));
$('tab-detail').addEventListener('click', () => selectTab('detail'));

async function call(type, extra = {}) {
  const result = await chrome.runtime.sendMessage({type, ...extra});
  if (!result?.ok) throw new Error(result?.error || '扩展暂时无法响应');
  if ('job' in result) job = result.job;
  if ('detailJob' in result) detailJob = result.detailJob;
  render();
}

function downloadJson(data, filename) {
  const url = URL.createObjectURL(new Blob([JSON.stringify(data, null, 2) + '\n'], {type: 'application/json'}));
  const anchor = document.createElement('a');
  anchor.href = url;
  anchor.download = filename;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 10000);
}

const syncContinuousInputs = () => {
  $('pages').disabled = $('list-continuous').checked;
  $('detail-batch').disabled = $('detail-continuous').checked;
};
$('list-continuous').addEventListener('change', syncContinuousInputs);
$('detail-continuous').addEventListener('change', syncContinuousInputs);
syncContinuousInputs();

function render() {
  // List mode
  $('status').textContent = {running: '正在采集目录', paused: '已暂停', completed: '本轮完成'}[job?.status] || '等待开始';
  $('counts').textContent = `${job?.pages?.length || 0} 页 · ${job?.items?.length || 0} 部作品`;
  const parts = [];
  if (job?.level) parts.push(`分级：${job.level}`);
  if (job?.currentPage) parts.push(job.totalPages ? `当前第 ${job.currentPage}/${job.totalPages} 页` : `当前第 ${job.currentPage} 页`);
  $('meta').textContent = parts.join(' · ');
  $('reason').textContent = job?.reason || (job?.status === 'running' ? '请保留任务标签页，避免手动翻页或切换筛选。' : '');
  $('start').disabled = job?.status === 'running';
  $('pause').disabled = job?.status !== 'running';
  $('resume').disabled = job?.status !== 'paused';
  $('export').disabled = !job?.items?.length;

  // Detail mode
  const total = detailJob?.queue?.length || 0;
  const cursor = detailJob?.cursor || 0;
  const fetched = detailJob?.results?.length || 0;
  const skipped = detailJob?.skipped?.length || 0;
  $('detail-queue-info').textContent = total ? `清单共 ${total} 本` : '未导入清单';
  $('detail-status').textContent = {
    idle: '已导入清单，等待开始',
    running: '正在抓取详情元数据',
    paused: '已暂停',
    completed: cursor >= total && total > 0 ? '全部抓取完成' : '本批完成',
  }[detailJob?.status] || '等待导入清单';
  $('detail-counts').textContent = `进度 ${cursor} / ${total} · 已抓 ${fetched} 本` + (skipped ? ` · 跳过 ${skipped} 本` : '');
  $('detail-reason').textContent = detailJob?.reason || (detailJob?.status === 'running' ? '请保留任务标签页，正在自动读取书目元数据…' : '');
  const hasRemaining = total > 0 && cursor < total;
  $('detail-import').disabled = detailJob?.status === 'running';
  $('detail-start').textContent = cursor > 0 && hasRemaining ? '继续下一批' : '开始抓本批';
  $('detail-start').disabled = !hasRemaining || detailJob?.status === 'running';
  $('detail-pause').disabled = detailJob?.status !== 'running';
  $('detail-resume').disabled = detailJob?.status !== 'paused';
  $('detail-export').disabled = !fetched;
}

for (const action of ['start', 'pause', 'resume', 'export']) {
  $(action).addEventListener('click', async () => {
    $('error').textContent = '';
    try {
      if (action === 'export') {
        await call('status');
        downloadJson(exportJob(job), `novelia-wenku-directory-${Date.now()}.json`);
        return;
      }
      const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
      if (!tab?.id) throw new Error('请先打开 Novelia 文库列表标签页');
      if (action === 'start' && job?.pages?.length && !confirm('开始新一轮会替换现有目录记录。请先导出 JSON。确定继续？')) return;
      await call(action, {
        tabId: tab.id,
        maxPages: Number($('pages').value),
        interval: Number($('interval').value),
        replace: action === 'start',
        continuous: $('list-continuous').checked,
        autoExport: $('list-auto-export').checked,
      });
    } catch (error) { $('error').textContent = error.message; }
  });
}

$('detail-import').addEventListener('click', () => $('detail-file').click());
$('detail-file').addEventListener('change', async () => {
  const file = $('detail-file').files?.[0];
  $('detail-file').value = '';
  if (!file) return;
  $('error').textContent = '';
  try {
    if (detailJob?.results?.length && !confirm('导入新清单会清空插件中暂存的旧详情记录。请确认已导出 JSON。继续？')) return;
    const text = await file.text();
    const doc = JSON.parse(text);
    await call('detail-load', {doc});
  } catch (error) {
    $('error').textContent = error.message || '清单 JSON 解析失败';
  }
});

for (const [id, action] of [['detail-start', 'detail-start'], ['detail-pause', 'detail-pause'], ['detail-resume', 'detail-resume'], ['detail-export', 'detail-export']]) {
  $(id).addEventListener('click', async () => {
    $('error').textContent = '';
    try {
      if (action === 'detail-export') {
        await call('status');
        downloadJson(exportDetailJob(detailJob), `novelia-wenku-details-${Date.now()}.json`);
        return;
      }
      const [tab] = await chrome.tabs.query({active: true, currentWindow: true});
      if (!tab?.id) throw new Error('请先打开 https://n.novelia.cc/ 标签页');
      await call(action, {
        tabId: tab.id,
        batchSize: Number($('detail-batch').value),
        interval: Number($('detail-interval').value),
        continuous: $('detail-continuous').checked,
        autoExport: $('detail-auto-export').checked,
      });
    } catch (error) { $('error').textContent = error.message; }
  });
}

chrome.storage.onChanged.addListener((changes, area) => {
  if (area !== 'local') return;
  if (changes.job) job = changes.job.newValue;
  if (changes.detailJob) detailJob = changes.detailJob.newValue;
  render();
});

call('status').then(() => {
  if (detailJob?.status === 'running' || (detailJob?.queue?.length && !job?.status)) {
    selectTab('detail');
  }
}).catch(() => { $('error').textContent = '读取状态失败，请重新打开扩展'; });
