import {createReasonReferenceEditor} from './reason-reference-editor.mjs?v=20261025-keyboard-1';

import {createSearchController} from './catalog-search.mjs?v=20261022-1';
import {installCandidateKeyboard} from './candidate-keyboard.mjs?v=20261025-1';
import {appendEditionBadge} from './edition-badge.mjs?v=20261024-editions-1';

const actionBanner = document.querySelector('[data-course-action-banner]');
if (actionBanner) {
  const url = new URL(window.location.href);
  url.searchParams.delete('done');
  window.history.replaceState(window.history.state, '', url);
  window.setTimeout(() => actionBanner.remove(), 4000);
  window.addEventListener('pagehide', () => actionBanner.remove(), {once: true});
}

const helpList = document.querySelector('.course-help-list');
const helpCards = helpList?.querySelectorAll(':scope > .course-help-card');
if (helpCards?.length && typeof ResizeObserver === 'function') {
  let frame;
  const resize = new ResizeObserver(() => {
    if (frame !== undefined) return;
    frame = requestAnimationFrame(() => {
      frame = undefined;
      const style = getComputedStyle(helpList);
      const multipleColumns = style.gridTemplateColumns.trim().split(/\s+/).length > 1;
      if (multipleColumns) {
        const row = parseFloat(style.getPropertyValue('--course-help-row'));
        const gap = parseFloat(style.columnGap);
        // Read all heights before writing spans. Grid places cards in reading order.
        const spans = Array.from(helpCards, card => Math.ceil((card.getBoundingClientRect().height + gap) / row));
        helpCards.forEach((card, index) => {
          const span = String(spans[index]);
          if (card.style.getPropertyValue('--course-help-span') !== span) card.style.setProperty('--course-help-span', span);
        });
      }
      helpList.toggleAttribute('data-help-masonry', multipleColumns);
    });
  });
  resize.observe(helpList);
  helpCards.forEach(card => resize.observe(card));
}

const examples = document.querySelector('[data-course-examples]');
if (examples) {
  const query = examples.form.elements.query;
  for (const button of examples.querySelectorAll('[data-course-example]')) {
    button.addEventListener('click', () => {
      query.value = button.dataset.courseExample;
      query.dispatchEvent(new Event('input'));
      query.focus();
    });
  }
  examples.hidden = false;
}

const search = document.querySelector('[data-course-search-form]');
if (search) {
  const token = search.dataset.courseSearchForm;
  const clear = search.querySelector('.course-find-clear');
  const query = search.elements.query;
  const conditions = document.querySelector('[data-course-search-conditions]');
  const fields = ['keywords', 'tags', 'exclude'];
  const store = 'booklist:course-search-drafts';
  const ttl = 3600000;
  const reader = document.body.dataset.readerId || '';
  const draftKey = token && `${reader}:${token}`;
  let clearing = false;
  const updateClear = () => { clear.hidden = !token && !query.value; };
  const drafts = () => {
    try { return JSON.parse(sessionStorage.getItem(store)) || {}; }
    catch { return {}; }
  };
  const updateDrafts = draft => {
    if (!draftKey) return;
    try {
      const rows = drafts();
      if (draft) rows[draftKey] = { ...draft, at: Date.now() };
      else delete rows[draftKey];
      sessionStorage.setItem(store, JSON.stringify(Object.fromEntries(
        Object.entries(rows).filter(([, row]) => Date.now() - row.at < ttl)
          .sort(([, a], [, b]) => b.at - a.at).slice(0, 12)
      )));
    } catch { /* Search works even when session storage is unavailable. */ }
  };
  if (conditions) {
    const draft = drafts()[draftKey];
    if (draft && Date.now() - draft.at < ttl) {
      conditions.open = draft.open;
      fields.forEach((name, index) => { conditions.querySelector('form').elements[name].value = draft.values[index]; });
    }
    window.addEventListener('pagehide', () => {
      if (!clearing) {
        const form = conditions.querySelector('form');
        updateDrafts({ open: conditions.open, values: fields.map(name => form.elements[name].value.slice(0, 100)) });
      }
    });
  }
  query.addEventListener('input', updateClear);
  updateClear();
  search.addEventListener('submit', event => {
    if (event.submitter !== clear) return;
    clearing = true;
    query.value = '';
    updateDrafts(null);
  });
  if (token) {
    // A cached browser document may contain a cleared search or a since-hidden work.
    // Reload only its GET. Navigation context restores a valid result viewport.
    window.addEventListener('pageshow', event => {
      if (!event.persisted) return;
      document.documentElement.setAttribute('data-course-search-check', '');
      window.location.reload();
    });
  }
}

for (const picker of document.querySelectorAll('[data-course-picker]')) {
  const query = picker.querySelector('[data-course-query]');
  const form = query.form;
  const live = picker.hasAttribute('data-course-live');
  const status = picker.querySelector('[data-course-status]');
  const results = picker.querySelector('[data-course-results]');
  const selected = picker.querySelector('[data-course-work]');
  const selection = picker.querySelector('[data-course-selection]');
  const summary = selection.querySelector('[data-course-selected-title]');
  const searchFields = picker.querySelector('[data-course-picker-search]');
  const more = picker.querySelector('[data-course-more]');
  const submit = form.querySelector('button[name="action"]');
  const draftWorks = new Set((picker.dataset.courseDraftWorks || '').split(/\s+/));
  let timer, composing = false;
  const content = work => {
    if (!live) return [work.author ? work.title + ' · ' + work.author : work.title];
    const cover = document.createElement('span');
    cover.className = 'book-cover'; cover.setAttribute('aria-hidden', 'true');
    const fallback = document.createElement('span');
    fallback.className = 'cover-rule';
    if (work.cover_url) {
      const image = document.createElement('img');
      image.alt = ''; image.loading = 'lazy'; image.referrerPolicy = 'no-referrer';
      image.addEventListener('error', () => image.replaceWith(fallback), {once:true});
      image.src = work.cover_url;
      cover.append(image);
    } else cover.append(fallback);
    const meta = document.createElement('span');
    meta.className = 'course-choice-meta';
    const title = document.createElement('strong');
    title.textContent = work.title;
    appendEditionBadge(title, work);
    meta.append(title);
    if (work.author) {
      const author = document.createElement('small');
      author.textContent = work.author; meta.append(author);
    }
    return [cover, meta];
  };
  const search = createSearchController({
    fetcher: (url, options) => fetch(url + '&limit=8', {...options, cache:'no-store'}),
    onStatus(text, pending) {
      status.textContent = !pending && text.startsWith('已展示') ?
        (results.childElementCount ? '' : '未找到匹配作品。') : text;
      if (more) more.disabled = pending;
    },
    onResult(payload, {append}) {
      if (!append) results.replaceChildren();
      for (const work of payload.results) {
        const item = document.createElement('li');
        const button = document.createElement('button');
        button.type = 'button'; button.append(...content(work));
        if (draftWorks.has(String(work.id))) {
          button.disabled = true; button.append('（已在草稿）');
        } else button.addEventListener('click', () => {
          resetResults();
          selected.value = String(work.id);
          summary.replaceChildren(...content(work));
          searchFields.hidden = true; selection.hidden = false; submit.disabled = false;
          form.elements.reason.focus();
        });
        item.append(button); results.append(item);
      }
      if (more) more.hidden = payload.next_offset == null;
    }
  });
  function resetResults() {
    clearTimeout(timer); search.cancel();
    results.replaceChildren(); status.textContent = '';
    if (more) more.hidden = true;
  }
  function run() {
    clearTimeout(timer);
    if (query.value.trim() && !composing) search.run(query.value);
  }
  function changed() {
    resetResults();
    if (live && !composing && query.value.trim()) timer = setTimeout(run, 300);
  }
  query.addEventListener('input', changed);
  if (live && query.value.trim() && !selected.value) changed();
  query.addEventListener('compositionstart', () => { composing = true; resetResults(); });
  query.addEventListener('compositionend', () => { composing = false; changed(); });
  installCandidateKeyboard({input:query, list:results, selector:'button', isComposing:()=>composing, onEnter:run});
  picker.querySelector('[data-course-search]')?.addEventListener('click', run);
  more?.addEventListener('click', () => search.loadMore());
  selection.querySelector('[data-course-change-work]').addEventListener('click', () => {
    selected.value = ''; submit.disabled = true;
    selection.hidden = true; searchFields.hidden = false;
    query.focus(); query.select(); if (live) run();
  });
  form.addEventListener('submit', event => {
    if (selected.value) return;
    event.preventDefault(); status.textContent = '请先选择一部作品。'; query.focus();
  });
}

const form = document.querySelector('[data-course-route-editor]');
if (form) {
  const textarea = form.elements.reason;
  const editor = createReasonReferenceEditor(textarea, {exclude: () => Number(form.dataset.exclude)});
  const editable = form.querySelector('.reason-reference-editor');
  editable.setAttribute('aria-label', '阅读建议');
  const count = () => document.getElementById('reason-length').textContent = Array.from(textarea.value).length + ' / 200 字';
  textarea.addEventListener('input', count);
  count();
  form.addEventListener('submit', event => {
    if (event.submitter?.value === 'withdraw') return;
    try {
      const value = editor.value();
      textarea.value = value.text;
      form.elements.references.value = JSON.stringify(value.references);
    } catch {
      event.preventDefault();
      document.getElementById('reason-length').textContent = '阅读建议超出 200 字，请缩短后保存。';
      editor.focus();
    }
  });
}
