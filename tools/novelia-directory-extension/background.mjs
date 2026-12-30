import {ALARM} from './core.mjs';
import {createController} from './controller.mjs';
import {DETAIL_ALARM, createDetailController} from './detail.mjs';

const listController = createController(chrome);
const detailController = createDetailController(chrome);

let queue = Promise.resolve();
const serial = action => {
  const result = queue.then(action);
  queue = result.catch(() => {});
  return result;
};

chrome.runtime.onMessage.addListener((message, sender, respond) => {
  if (sender.id !== chrome.runtime.id) return false;
  if (sender.tab) {
    if (sender.frameId !== 0 || typeof message.token !== 'string') return false;
    if (message.type === 'directory-timer') {
      serial(() => listController.tick(sender.tab.id, message.token))
        .then(() => respond({ok: true}), () => respond({ok: false}));
      return true;
    }
    if (message.type === 'detail-timer') {
      serial(() => detailController.tick(sender.tab.id, message.token))
        .then(() => respond({ok: true}), () => respond({ok: false}));
      return true;
    }
    return false;
  }

  serial(async () => {
    switch (message.type) {
      case 'status': return {job: await listController.get(), detailJob: await detailController.get()};
      case 'start': return {job: await listController.start(message.tabId, message.maxPages, message.interval, message.replace === true, message.continuous === true, message.autoExport !== false)};
      case 'pause': return {job: await listController.pause()};
      case 'resume': return {job: await listController.resume(message.tabId, typeof message.autoExport === 'boolean' ? message.autoExport : null)};
      case 'detail-load': return {detailJob: await detailController.loadQueue(message.doc)};
      case 'detail-start': return {detailJob: await detailController.startBatch(message.tabId, message.batchSize, message.interval, message.continuous === true, message.autoExport !== false)};
      case 'detail-pause': return {detailJob: await detailController.pause()};
      case 'detail-resume': return {detailJob: await detailController.resume(message.tabId, typeof message.autoExport === 'boolean' ? message.autoExport : null)};
      default: throw new Error('未知操作');
    }
  }).then(payload => respond({ok: true, ...payload}), error => respond({ok: false, error: error.message}));
  return true;
});

chrome.alarms.onAlarm.addListener(alarm => {
  if (alarm.name === ALARM) void serial(() => listController.tick()).catch(() => {});
  if (alarm.name === DETAIL_ALARM) void serial(() => detailController.tick()).catch(() => {});
});
chrome.tabs.onUpdated.addListener((id, info) => {
  if (info.status === 'complete') void serial(() => detailController.loaded(id)).catch(() => {});
});
chrome.tabs.onRemoved.addListener(id => {
  void serial(async () => {
    await listController.removed(id);
    await detailController.removed(id);
  }).catch(() => {});
});
const onRestart = () => {
  void serial(async () => {
    await listController.startup();
    await detailController.startup();
  }).catch(() => {});
};
chrome.runtime.onStartup.addListener(onRestart);
chrome.runtime.onInstalled.addListener(onRestart);
