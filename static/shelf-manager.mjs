import {accountPost, friendlyRequestError} from './account.mjs?v=20261229-profile-vis-4';
import {appendEditionBadge} from './edition-badge.mjs';
import {
  confirmShelfRemoval, getSavedTargets, markTargetSaved,
  pulseNode, refreshFavorites,
} from './favorites.mjs?v=shelf-reading-7';

const owner = Number(document.body.dataset.readerId);
const root = document.querySelector('[data-shelf-manager]');

if (root && owner) {
  const esc = value => String(value ?? '').replace(/[&<>"']/g, ch => (
    {'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[ch]
  ));
  const currentFilter = new URLSearchParams(location.search).get('status') || 'all';
  const reducedMotion = () => (
    document.documentElement.dataset.motion === 'reduce'
    || window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
  );

  // 1. Toggle public / private visibility with unified top-right button & floating status feedback.
  const visibilityToggle = root.querySelector('[data-shelf-public-toggle]');
  const visibilityLabel = root.querySelector('[data-shelf-visibility-label]');
  const actionStatus = document.querySelector('#action-status');
  const publicLink = root.querySelector('[data-public-profile-link]');
  const closedTip = root.querySelector('[data-shelf-profile-closed-tip]');
  let hintTimer = null;

  const flashHint = (text, isError = false) => {
    if (!actionStatus) return;
    clearTimeout(hintTimer);
    actionStatus.textContent = text;
    if (text) {
      hintTimer = setTimeout(() => { actionStatus.textContent = ''; }, isError ? 4000 : 2000);
    }
  };

  const paintShelfToggle = enabled => {
    if (!visibilityToggle) return;
    visibilityToggle.setAttribute('aria-pressed', String(enabled));
    if (visibilityLabel) visibilityLabel.textContent = enabled ? '公开书架：已开启' : '公开书架：已关闭';
  };

  if (visibilityToggle) {
    visibilityToggle.addEventListener('click', async () => {
      if (visibilityToggle.disabled) return;
      const current = visibilityToggle.getAttribute('aria-pressed') === 'true';
      const wanted = !current;
      visibilityToggle.disabled = true;
      flashHint('');
      try {
        const result = await accountPost('/api/v1/account/favorites/visibility/', {
          account_id: owner, public_shelf: wanted,
        });
        const enabled = Boolean(result.public_shelf);
        paintShelfToggle(enabled);
        pulseNode(visibilityToggle, 'state-updated');
        const canVisit = Boolean(enabled && result.public_profile);
        if (publicLink) {
          publicLink.href = result.reader_url;
          publicLink.hidden = !canVisit;
          if (canVisit) pulseNode(publicLink, 'count-updated');
        }
        if (closedTip) closedTip.hidden = !(enabled && !result.public_profile);
      } catch (error) {
        paintShelfToggle(current);
        flashHint(friendlyRequestError(error), true);
      } finally {
        visibilityToggle.disabled = false;
      }
    });
  }

  // 2. Live count updates with native .count-updated motion.
  const adjustCount = (key, delta) => {
    const node = root.querySelector(`[data-shelf-count="${key}"]`);
    if (!node || !delta) return 0;
    const next = Math.max(0, Number(node.textContent) + delta);
    node.textContent = String(next);
    pulseNode(node, 'count-updated');
    return next;
  };

  const syncSummaryTotal = nextTotal => {
    const summary = root.querySelector('[data-shelf-total]');
    if (!summary) return;
    summary.textContent = `共 ${nextTotal} 本`;
    pulseNode(summary, 'count-updated');
  };

  const showEmptyIfNeeded = () => {
    const list = root.querySelector('[data-shelf-items]');
    if (!list || list.querySelector('[data-shelf-entry]')) return;
    const hasPaging = Boolean(root.querySelector('.page-links a'));
    if (hasPaging) {
      location.reload();
      return;
    }
    const titles = {
      want: '暂无“待读”书籍',
      reading: '暂无“在读”书籍',
      done: '暂无“读完”书籍',
      all: '书架还是空的',
    };
    list.innerHTML = (
      `<div class="empty-state" data-shelf-empty>` +
      `<h2>${titles[currentFilter] || titles.all}</h2>` +
      `<p class="section-note">点任意作品旁的星标，或点右上角「+ 登记书籍」添加。</p>` +
      `</div>`
    );
  };

  const detachCard = card => {
    if (!card) return;
    if (reducedMotion()) {
      card.remove();
      showEmptyIfNeeded();
      return;
    }
    card.classList.add('is-leaving');
    setTimeout(() => {
      card.remove();
      showEmptyIfNeeded();
    }, 180);
  };

  // 3. 3-state segmented toggle & removal with smooth transitions.
  root.addEventListener('click', async event => {
    const choice = event.target.closest('[data-shelf-status-choice]');
    if (choice) {
      const card = choice.closest('[data-shelf-entry]');
      const oldStatus = card?.dataset.status;
      const nextStatus = choice.dataset.shelfStatusChoice;
      if (!card || !nextStatus || oldStatus === nextStatus) return;
      const buttons = [...card.querySelectorAll('[data-shelf-status-choice]')];
      for (const b of buttons) b.disabled = true;
      try {
        const result = await accountPost('/api/v1/account/favorites/status/', {
          account_id: owner, target: choice.dataset.target, status: nextStatus,
        });
        card.dataset.status = result.status;
        for (const b of buttons) {
          const active = b.dataset.shelfStatusChoice === result.status;
          b.setAttribute('aria-pressed', String(active));
          if (active) pulseNode(b, 'state-updated');
        }
        const removeBtn = card.querySelector('[data-shelf-remove]');
        if (removeBtn) removeBtn.dataset.status = result.status;
        const remainingInOld = adjustCount(oldStatus, -1);
        adjustCount(result.status, +1);
        if (currentFilter !== 'all' && result.status !== currentFilter) {
          syncSummaryTotal(remainingInOld);
          detachCard(card);
        }
      } catch (error) {
        flashHint(error.message, true);
      } finally {
        for (const b of buttons) b.disabled = false;
      }
      return;
    }

    const removeButton = event.target.closest('[data-shelf-remove]');
    if (removeButton) {
      const card = removeButton.closest('[data-shelf-entry]');
      const oldStatus = card?.dataset.status || removeButton.dataset.status || 'want';
      const confirmed = await confirmShelfRemoval({
        title: removeButton.dataset.title || '',
        status: oldStatus,
        trigger: removeButton,
      });
      if (!confirmed) return;
      removeButton.disabled = true;
      try {
        await accountPost('/api/v1/account/favorites/remove/', {
          account_id: owner, target: removeButton.dataset.target,
        });
        const newAll = adjustCount('all', -1);
        const newBucket = adjustCount(oldStatus, -1);
        syncSummaryTotal(currentFilter === 'all' ? newAll : newBucket);
        detachCard(card);
      } catch (error) {
        flashHint(error.message, true);
        removeButton.disabled = false;
      }
    }
  });

  // 4. Add-book dialog: shared initial status + search-first progressive custom entry.
  const dialog = document.getElementById('shelf-add-dialog');
  const openBtn = root.querySelector('[data-shelf-add-open]');
  const initialGroup = dialog?.querySelector('[data-shelf-initial-group]');
  const searchPane = dialog?.querySelector('[data-shelf-search-pane]');
  const queryInput = document.getElementById('shelf-catalog-query');
  const searchStatus = document.getElementById('shelf-catalog-status');
  const resultsBox = document.getElementById('shelf-catalog-results');
  const customTrigger = dialog?.querySelector('[data-shelf-custom-trigger]');
  const openCustomBtn = dialog?.querySelector('[data-shelf-open-custom]');
  const customForm = dialog?.querySelector('[data-shelf-custom-form]');
  const customTitleInput = document.getElementById('shelf-custom-title');
  const customStatus = dialog?.querySelector('[data-shelf-custom-status]');
  const customSubmitBtn = dialog?.querySelector('[data-shelf-custom-submit]');
  const customCoverInput = dialog?.querySelector('[data-custom-cover-input]');
  const customCoverPreview = dialog?.querySelector('[data-custom-cover-preview]');
  const customCoverChoose = dialog?.querySelector('[data-custom-cover-choose]');
  const customCoverClear = dialog?.querySelector('[data-custom-cover-clear]');

  const MAX_SOURCE_BYTES = 5 * 1024 * 1024;
  const MAX_UPLOAD_BYTES = 28 * 1024;

  const renderDefaultCover = (container, titleText) => {
    const outer = document.createElement('span');
    outer.className = 'shelf-default-cover';
    const inner = document.createElement('span');
    inner.className = 'shelf-default-title';
    inner.textContent = (titleText || '默认封面').trim() || '默认封面';
    outer.append(inner);
    container.replaceChildren(outer);
  };

  const renderPreviewImage = (container, url) => {
    const img = document.createElement('img');
    img.src = url;
    img.alt = '';
    container.replaceChildren(img);
  };

  const renderPreviewCanvas = (container, sourceCanvas) => {
    const copy = document.createElement('canvas');
    copy.width = sourceCanvas.width;
    copy.height = sourceCanvas.height;
    copy.getContext('2d').drawImage(sourceCanvas, 0, 0);
    container.replaceChildren(copy);
  };

  const detectImageMime = file => {
    const raw = (file.type || '').toLowerCase();
    if (['image/jpeg', 'image/png', 'image/webp'].includes(raw)) return raw;
    const name = (file.name || '').toLowerCase();
    if (/\.jpe?g$/.test(name)) return 'image/jpeg';
    if (/\.png$/.test(name)) return 'image/png';
    if (/\.webp$/.test(name)) return 'image/webp';
    return '';
  };

  const decodeImageFile = async file => {
    if (typeof createImageBitmap === 'function') {
      try {
        const bitmap = await createImageBitmap(file);
        return {source: bitmap, width: bitmap.width, height: bitmap.height, close: () => bitmap.close?.()};
      } catch {
        // Fall through to Image decoding below if bitmap decoding fails on a specific file.
      }
    }
    const objectUrl = URL.createObjectURL(file);
    try {
      const img = await new Promise((resolve, reject) => {
        const el = new Image();
        el.onload = () => resolve(el);
        el.onerror = () => reject(new Error('无法读取这张图片，请换一张重试'));
        el.src = objectUrl;
      });
      return {source: img, width: img.naturalWidth, height: img.naturalHeight, close: () => URL.revokeObjectURL(objectUrl)};
    } catch (error) {
      URL.revokeObjectURL(objectUrl);
      throw error;
    }
  };

  const drawCroppedCover = (source, srcW, srcH, targetW, targetH) => {
    const canvas = document.createElement('canvas');
    canvas.width = targetW;
    canvas.height = targetH;
    const ctx = canvas.getContext('2d');
    ctx.fillStyle = '#f7f6ef';
    ctx.fillRect(0, 0, targetW, targetH);
    const srcRatio = srcW / srcH;
    const dstRatio = targetW / targetH;
    let sx = 0, sy = 0, sw = srcW, sh = srcH;
    if (srcRatio > dstRatio) {
      sw = srcH * dstRatio;
      sx = (srcW - sw) / 2;
    } else {
      sh = srcW / dstRatio;
      sy = (srcH - sh) / 2;
    }
    ctx.drawImage(source, sx, sy, sw, sh, 0, 0, targetW, targetH);
    return canvas;
  };

  const prepareCoverFile = async file => {
    if (!file) return null;
    const mime = detectImageMime(file);
    if (!mime) {
      throw new Error('仅支持 JPG、PNG 或 WebP 格式的图片');
    }
    if (file.size > MAX_SOURCE_BYTES) {
      throw new Error('原图超过 5 MB，请换一张小一点的图片');
    }
    const decoded = await decodeImageFile(file);
    try {
      if (decoded.width < 40 || decoded.height < 40) {
        throw new Error('图片分辨率过小（需至少 40×40 像素）');
      }
      // Keep small, already-bounded JPG/PNG files untouched while rendering a CSP-safe canvas preview.
      if ((mime === 'image/jpeg' || mime === 'image/png')
          && file.size <= MAX_UPLOAD_BYTES
          && decoded.width <= 800 && decoded.height <= 800) {
        const previewCanvas = drawCroppedCover(decoded.source, decoded.width, decoded.height, 200, 286);
        return {blob: file, ext: mime === 'image/png' ? 'png' : 'jpg', previewCanvas};
      }
      // Center-crop to vertical bunko aspect (200x286) and compress under 28 KB.
      const presets = [[200, 286], [160, 228], [130, 186]];
      const qualities = [0.86, 0.78, 0.68, 0.58, 0.48, 0.38];
      for (const [targetW, targetH] of presets) {
        const canvas = drawCroppedCover(decoded.source, decoded.width, decoded.height, targetW, targetH);
        for (const quality of qualities) {
          const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/jpeg', quality));
          if (blob && blob.size <= MAX_UPLOAD_BYTES) {
            return {blob, ext: 'jpg', previewCanvas: canvas};
          }
        }
      }
      throw new Error('图片内容过于复杂，无法压缩到 28 KB 以内，请换一张图片');
    } finally {
      decoded.close?.();
    }
  };

  const uploadCoverRequest = async ({target, prepared = null, clear = false}) => {
    let tokenResponse, response, data;
    try {
      tokenResponse = await fetch('/api/v1/csrf/', {credentials: 'same-origin'});
    } catch (error) {
      throw new Error(friendlyRequestError(error));
    }
    if (!tokenResponse.ok) throw new Error('服务暂时不可用，请稍后重试');
    const {csrf_token} = await tokenResponse.json();
    const formData = new FormData();
    formData.append('account_id', String(owner));
    formData.append('target', target);
    if (clear) {
      formData.append('clear', '1');
    } else if (prepared) {
      formData.append('cover', prepared.blob, `cover.${prepared.ext}`);
    }
    try {
      response = await fetch('/api/v1/account/favorites/cover/', {
        method: 'POST', credentials: 'same-origin',
        headers: {'X-CSRFToken': csrf_token}, body: formData,
      });
    } catch (error) {
      throw new Error(friendlyRequestError(error));
    }
    try { data = await response.json(); }
    catch { throw new Error(response.ok ? '服务返回异常，请稍后重试' : '封面上传失败，请稍后重试'); }
    if (!response.ok) throw new Error(data.error?.message || '封面上传失败');
    return data;
  };

  let pendingCustomCover = null;
  const resetCustomCover = () => {
    pendingCustomCover = null;
    if (customCoverInput) customCoverInput.value = '';
    if (customCoverClear) customCoverClear.hidden = true;
    if (customCoverPreview) renderDefaultCover(customCoverPreview, customTitleInput?.value);
  };

  customTitleInput?.addEventListener('input', () => {
    if (!pendingCustomCover && customCoverPreview) {
      renderDefaultCover(customCoverPreview, customTitleInput.value);
    }
  });
  customCoverChoose?.addEventListener('click', () => customCoverInput?.click());
  customCoverClear?.addEventListener('click', resetCustomCover);
  customCoverInput?.addEventListener('change', async () => {
    const file = customCoverInput.files?.[0];
    if (!file) return;
    if (customStatus) customStatus.textContent = '';
    try {
      const prepared = await prepareCoverFile(file);
      pendingCustomCover = prepared;
      if (customCoverPreview) renderPreviewCanvas(customCoverPreview, prepared.previewCanvas);
      if (customCoverClear) customCoverClear.hidden = false;
    } catch (error) {
      customCoverInput.value = '';
      if (customStatus) customStatus.textContent = error.message;
    }
  });

  let initialStatus = 'want';
  let addedFromCatalog = false;
  let lastResults = [];
  let timer = null;
  let controller = null;

  const showSearchPane = () => {
    if (customForm) customForm.hidden = true;
    if (searchPane) searchPane.hidden = false;
    if (customStatus) customStatus.textContent = '';
    queryInput?.focus();
  };

  const showCustomPane = () => {
    if (searchPane) searchPane.hidden = true;
    if (customForm) customForm.hidden = false;
    if (customStatus) customStatus.textContent = '';
    if (customTitleInput && queryInput?.value.trim()) {
      customTitleInput.value = queryInput.value.trim();
    }
    if (!pendingCustomCover && customCoverPreview) {
      renderDefaultCover(customCoverPreview, customTitleInput?.value);
    }
    customTitleInput?.focus();
  };

  const closeDialog = () => {
    if (dialog?.open) dialog.close();
    if (addedFromCatalog) location.reload();
  };

  if (initialGroup) {
    initialGroup.addEventListener('click', event => {
      const btn = event.target.closest('[data-shelf-initial-choice]');
      if (!btn) return;
      initialStatus = btn.dataset.shelfInitialChoice;
      for (const item of initialGroup.querySelectorAll('[data-shelf-initial-choice]')) {
        const active = item === btn;
        item.setAttribute('aria-pressed', String(active));
        if (active) pulseNode(item, 'state-updated');
      }
    });
  }

  if (dialog && openBtn) {
    openBtn.addEventListener('click', () => {
      addedFromCatalog = false;
      refreshFavorites().catch(() => {});
      showSearchPane();
      dialog.showModal();
      queryInput?.focus();
    });
    for (const btn of dialog.querySelectorAll('[data-shelf-add-close]')) {
      btn.addEventListener('click', closeDialog);
    }
    for (const btn of dialog.querySelectorAll('[data-shelf-back-search]')) {
      btn.addEventListener('click', showSearchPane);
    }
    openCustomBtn?.addEventListener('click', showCustomPane);
    dialog.addEventListener('click', event => {
      if (event.target !== dialog) return;
      const box = dialog.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) {
        closeDialog();
      }
    });
    dialog.addEventListener('close', () => {
      if (addedFromCatalog) location.reload();
    });
  }

  const renderCandidates = items => {
    lastResults = items;
    const saved = getSavedTargets();
    const fragment = document.createDocumentFragment();
    for (const work of items) {
      const target = 'w:' + work.id;
      const already = saved.has(target);
      const row = document.createElement('div');
      row.className = 'shelf-candidate-row';

      const cover = document.createElement('span');
      cover.className = 'book-cover shelf-candidate-cover';
      cover.setAttribute('aria-hidden', 'true');
      const placeholder = () => {
        const rule = document.createElement('span');
        rule.className = 'cover-rule';
        return rule;
      };
      if (work.cover_url) {
        const img = document.createElement('img');
        img.src = work.cover_url;
        img.alt = '';
        img.loading = 'lazy';
        img.decoding = 'async';
        img.referrerPolicy = 'no-referrer';
        img.addEventListener('error', () => img.replaceWith(placeholder()), {once: true});
        cover.append(img);
      } else {
        cover.append(placeholder());
      }

      const info = document.createElement('div');
      info.className = 'shelf-candidate-info';
      const title = document.createElement('strong');
      title.textContent = work.title;
      appendEditionBadge(title, work);
      info.append(title);
      if (work.author) {
        const author = document.createElement('span');
        author.textContent = work.author;
        info.append(author);
      }

      const btn = document.createElement('button');
      btn.type = 'button';
      btn.dataset.shelfPick = target;
      btn.disabled = already;
      btn.textContent = already ? '已在书架' : '加入';

      row.append(cover, info, btn);
      fragment.append(row);
    }
    resultsBox.replaceChildren(fragment);
  };

  if (queryInput && resultsBox && searchStatus) {
    queryInput.addEventListener('input', () => {
      clearTimeout(timer);
      const text = queryInput.value.trim();
      if (!text) {
        if (controller) controller.abort();
        searchStatus.textContent = '';
        resultsBox.innerHTML = '';
        if (customTrigger) customTrigger.hidden = true;
        return;
      }
      timer = setTimeout(async () => {
        if (controller) controller.abort();
        controller = new AbortController();
        searchStatus.textContent = '正在搜索站内书库…';
        try {
          const response = await fetch('/api/v1/catalog/search/?limit=8&q=' + encodeURIComponent(text), {
            signal: controller.signal, credentials: 'same-origin',
          });
          if (!response.ok) throw new Error('搜索暂时不可用');
          const data = await response.json();
          const list = data.results || [];
          if (customTrigger) customTrigger.hidden = false;
          if (!list.length) {
            searchStatus.textContent = '站内书库暂无匹配作品';
            resultsBox.innerHTML = '';
            if (openCustomBtn) openCustomBtn.textContent = `登记《${text.slice(0, 24)}》为私人条目`;
            return;
          }
          searchStatus.textContent = `找到 ${list.length} 部匹配作品`;
          if (openCustomBtn) openCustomBtn.textContent = '没找到这本书？登记为私人条目';
          renderCandidates(list);
        } catch (error) {
          if (error.name === 'AbortError') return;
          searchStatus.textContent = friendlyRequestError(error, '搜索失败，请检查网络后重试');
        }
      }, 220);
    });

    resultsBox.addEventListener('click', async event => {
      const pick = event.target.closest('[data-shelf-pick]');
      if (!pick || pick.disabled) return;
      const target = pick.dataset.shelfPick;
      const chosen = initialStatus;
      pick.disabled = true;
      pick.textContent = '加入中…';
      try {
        await accountPost('/api/v1/account/favorites/save/', {
          account_id: owner, target, saved: true, status: chosen,
        });
        markTargetSaved(target, chosen);
        addedFromCatalog = true;
        pick.textContent = '已加入';
        pulseNode(pick, 'state-updated');
      } catch (error) {
        pick.disabled = false;
        pick.textContent = '加入';
        searchStatus.textContent = error.message;
      }
    });
  }

  if (customForm && customStatus) {
    customForm.addEventListener('submit', async event => {
      event.preventDefault();
      const formData = new FormData(customForm);
      const title = String(formData.get('title') || '').trim();
      const author = String(formData.get('author') || '').trim();
      if (!title) {
        customStatus.textContent = '请填写书名';
        return;
      }
      customSubmitBtn.disabled = true;
      customStatus.textContent = '';
      try {
        const created = await accountPost('/api/v1/account/favorites/custom/', {
          account_id: owner, title, author, status: initialStatus,
        });
        if (pendingCustomCover) {
          await uploadCoverRequest({target: created.target, prepared: pendingCustomCover});
        }
        resetCustomCover();
        addedFromCatalog = false;
        if (dialog?.open) dialog.close();
        location.reload();
      } catch (error) {
        customStatus.textContent = error.message;
        customSubmitBtn.disabled = false;
      }
    });
  }

  // 4.5 Existing custom entry cover edit dialog.
  const coverDialog = document.getElementById('shelf-cover-dialog');
  const coverPreview = coverDialog?.querySelector('[data-cover-dialog-preview]');
  const coverNameEl = coverDialog?.querySelector('[data-cover-dialog-name]');
  const coverInput = coverDialog?.querySelector('[data-cover-dialog-input]');
  const coverChooseBtn = coverDialog?.querySelector('[data-cover-dialog-choose]');
  const coverResetBtn = coverDialog?.querySelector('[data-cover-dialog-reset]');
  const coverStatusEl = coverDialog?.querySelector('[data-cover-dialog-status]');
  const coverSaveBtn = coverDialog?.querySelector('[data-cover-dialog-save]');
  let editingCoverBtn = null;
  let editingPrepared = null;

  const closeCoverDialog = () => {
    editingPrepared = null;
    if (coverInput) coverInput.value = '';
    if (coverDialog?.open) coverDialog.close();
  };

  const applyCardCover = (btn, coverUrl) => {
    btn.dataset.coverUrl = coverUrl || '';
    const badge = document.createElement('span');
    badge.className = 'shelf-cover-badge';
    badge.setAttribute('aria-hidden', 'true');
    badge.textContent = '换封面';
    if (coverUrl) {
      const img = document.createElement('img');
      img.src = coverUrl;
      img.alt = `${btn.dataset.title || ''}封面`;
      img.loading = 'lazy';
      img.decoding = 'async';
      btn.replaceChildren(img, badge);
    } else {
      const outer = document.createElement('span');
      outer.className = 'shelf-default-cover';
      outer.setAttribute('aria-hidden', 'true');
      const inner = document.createElement('span');
      inner.className = 'shelf-default-title';
      inner.textContent = btn.dataset.title || '';
      outer.append(inner);
      btn.replaceChildren(outer, badge);
    }
    pulseNode(btn, 'state-updated');
  };

  if (coverDialog) {
    root.addEventListener('click', event => {
      const btn = event.target.closest('[data-shelf-cover-edit]');
      if (!btn) return;
      editingCoverBtn = btn;
      editingPrepared = null;
      if (coverInput) coverInput.value = '';
      if (coverStatusEl) coverStatusEl.textContent = '';
      if (coverSaveBtn) coverSaveBtn.disabled = true;
      if (coverNameEl) coverNameEl.textContent = btn.dataset.title || '';
      if (btn.dataset.coverUrl) {
        renderPreviewImage(coverPreview, btn.dataset.coverUrl);
        if (coverResetBtn) coverResetBtn.hidden = false;
      } else {
        renderDefaultCover(coverPreview, btn.dataset.title);
        if (coverResetBtn) coverResetBtn.hidden = true;
      }
      coverDialog.showModal();
    });

    for (const closeBtn of coverDialog.querySelectorAll('[data-cover-dialog-close]')) {
      closeBtn.addEventListener('click', closeCoverDialog);
    }
    coverDialog.addEventListener('click', event => {
      if (event.target !== coverDialog) return;
      const box = coverDialog.getBoundingClientRect();
      if (event.clientX < box.left || event.clientX > box.right || event.clientY < box.top || event.clientY > box.bottom) {
        closeCoverDialog();
      }
    });

    coverChooseBtn?.addEventListener('click', () => coverInput?.click());
    coverInput?.addEventListener('change', async () => {
      const file = coverInput.files?.[0];
      if (!file) return;
      if (coverStatusEl) coverStatusEl.textContent = '';
      try {
        const prepared = await prepareCoverFile(file);
        editingPrepared = prepared;
        renderPreviewCanvas(coverPreview, prepared.previewCanvas);
        if (coverSaveBtn) coverSaveBtn.disabled = false;
      } catch (error) {
        coverInput.value = '';
        if (coverStatusEl) coverStatusEl.textContent = error.message;
      }
    });

    coverSaveBtn?.addEventListener('click', async () => {
      if (!editingCoverBtn || !editingPrepared) return;
      coverSaveBtn.disabled = true;
      if (coverStatusEl) coverStatusEl.textContent = '正在上传…';
      try {
        const result = await uploadCoverRequest({
          target: editingCoverBtn.dataset.target, prepared: editingPrepared,
        });
        applyCardCover(editingCoverBtn, result.cover_url);
        closeCoverDialog();
        flashHint('封面已更新');
      } catch (error) {
        if (coverStatusEl) coverStatusEl.textContent = error.message;
        coverSaveBtn.disabled = false;
      }
    });

    coverResetBtn?.addEventListener('click', async () => {
      if (!editingCoverBtn) return;
      coverResetBtn.disabled = true;
      if (coverStatusEl) coverStatusEl.textContent = '';
      try {
        await uploadCoverRequest({target: editingCoverBtn.dataset.target, clear: true});
        applyCardCover(editingCoverBtn, null);
        closeCoverDialog();
        flashHint('已恢复默认封面');
      } catch (error) {
        if (coverStatusEl) coverStatusEl.textContent = error.message;
      } finally {
        coverResetBtn.disabled = false;
      }
    });
  }

  // 5. Smooth Pointer Events + FLIP drag-and-drop & keyboard reordering.
  const listEl = root.querySelector('[data-shelf-items]');
  let savingOrder = false;

  const currentOrder = () => [...(listEl?.querySelectorAll('[data-shelf-entry]') || [])]
    .map(el => el.dataset.shelfEntry);

  const animateFlip = (nodes, mutate) => {
    if (reducedMotion()) {
      mutate();
      return;
    }
    // Capture current visual positions even if a prior FLIP transition is mid-flight.
    const firstTops = new Map();
    for (const node of nodes) firstTops.set(node, node.getBoundingClientRect().top);
    mutate();
    const moved = [];
    for (const node of nodes) {
      node.style.transition = 'none';
      node.style.transform = '';
    }
    void listEl.offsetHeight;
    for (const node of nodes) {
      const nextTop = node.getBoundingClientRect().top;
      const deltaY = firstTops.get(node) - nextTop;
      if (Math.abs(deltaY) >= 0.5) {
        node.style.transform = `translate3d(0, ${deltaY}px, 0)`;
        moved.push(node);
      }
    }
    if (!moved.length) return;
    void listEl.offsetHeight;
    for (const node of moved) {
      node.style.transition = 'transform 220ms cubic-bezier(.22, .8, .25, 1)';
      node.style.transform = '';
      const cleanup = () => {
        node.style.transition = '';
        node.removeEventListener('transitionend', cleanup);
      };
      node.addEventListener('transitionend', cleanup);
      setTimeout(cleanup, 260);
    }
  };

  const restoreOrder = previousTargets => {
    if (!listEl) return;
    const byTarget = new Map(
      [...listEl.querySelectorAll('[data-shelf-entry]')].map(el => [el.dataset.shelfEntry, el])
    );
    const nodes = [...byTarget.values()];
    animateFlip(nodes, () => {
      for (const target of previousTargets) {
        const el = byTarget.get(target);
        if (el) listEl.append(el);
      }
    });
  };

  const persistOrder = async (previousTargets, settledCard = null) => {
    const nextTargets = currentOrder();
    if (nextTargets.length < 2 || nextTargets.every((t, i) => t === previousTargets[i])) return;
    savingOrder = true;
    try {
      await accountPost('/api/v1/account/favorites/reorder/', {
        account_id: owner, targets: nextTargets,
      });
      if (settledCard) pulseNode(settledCard, 'is-settled');
      flashHint('排序已保存');
    } catch (error) {
      restoreOrder(previousTargets);
      flashHint(error.message, true);
    } finally {
      savingOrder = false;
    }
  };

  if (listEl) {
    // Keyboard reordering on drag handle (ArrowUp / ArrowDown).
    listEl.addEventListener('keydown', event => {
      if (savingOrder || (event.key !== 'ArrowUp' && event.key !== 'ArrowDown')) return;
      const handle = event.target.closest('[data-shelf-drag-handle]');
      if (!handle) return;
      const card = handle.closest('[data-shelf-entry]');
      const sibling = event.key === 'ArrowUp' ? card?.previousElementSibling : card?.nextElementSibling;
      if (!card || !sibling?.hasAttribute('data-shelf-entry')) return;
      event.preventDefault();
      const before = currentOrder();
      const nodes = [...listEl.querySelectorAll('[data-shelf-entry]')];
      animateFlip(nodes, () => {
        if (event.key === 'ArrowUp') listEl.insertBefore(card, sibling);
        else listEl.insertBefore(sibling, card);
      });
      handle.focus();
      persistOrder(before, card);
    });

    // Pointer Events drag-and-drop with FLIP sibling glide, edge auto-scroll, and drop settle.
    listEl.addEventListener('pointerdown', event => {
      if (savingOrder || (event.pointerType === 'mouse' && event.button !== 0)) return;
      const handle = event.target.closest('[data-shelf-drag-handle]');
      if (!handle) return;
      const card = handle.closest('[data-shelf-entry]');
      const allCards = [...listEl.querySelectorAll('[data-shelf-entry]')];
      if (!card || allCards.length < 2) return;

      event.preventDefault();
      const pointerId = event.pointerId;
      const startY = event.clientY;
      const beforeTargets = currentOrder();
      let dragging = false;
      let placeholder = null;
      let originRect = null;
      let lastClientY = startY;
      let scrollFrame = null;

      const siblings = () => [...listEl.querySelectorAll('[data-shelf-entry]')].filter(el => el !== card);

      const updatePlaceholderPosition = clientY => {
        if (!placeholder || !originRect) return;
        const dragMidY = originRect.top + (clientY - startY) + originRect.height / 2;
        const others = siblings();
        let insertBefore = null;
        for (const item of others) {
          const box = item.getBoundingClientRect();
          if (dragMidY < box.top + box.height / 2) {
            insertBefore = item;
            break;
          }
        }
        // Skip DOM mutation if placeholder is already in the target slot.
        if (insertBefore) {
          if (placeholder.nextElementSibling === insertBefore) return;
        } else if (listEl.lastElementChild === placeholder) {
          return;
        }
        animateFlip(others, () => {
          listEl.insertBefore(placeholder, insertBefore);
        });
      };

      const stepAutoScroll = () => {
        if (!dragging) {
          scrollFrame = null;
          return;
        }
        const edge = 72;
        let delta = 0;
        if (lastClientY < edge) delta = -Math.ceil(((edge - lastClientY) / edge) * 14);
        else if (lastClientY > window.innerHeight - edge) {
          delta = Math.ceil(((lastClientY - (window.innerHeight - edge)) / edge) * 14);
        }
        if (delta) {
          window.scrollBy(0, delta);
          updatePlaceholderPosition(lastClientY);
        }
        scrollFrame = requestAnimationFrame(stepAutoScroll);
      };

      const beginDrag = clientY => {
        dragging = true;
        originRect = card.getBoundingClientRect();
        placeholder = document.createElement('div');
        placeholder.className = 'shelf-drop-placeholder';
        placeholder.setAttribute('aria-hidden', 'true');
        placeholder.style.height = `${originRect.height}px`;
        listEl.insertBefore(placeholder, card);

        card.classList.add('shelf-entry-dragging');
        card.style.position = 'fixed';
        card.style.left = `${originRect.left}px`;
        card.style.top = `${originRect.top}px`;
        card.style.width = `${originRect.width}px`;
        card.style.height = `${originRect.height}px`;
        card.style.margin = '0';
        card.style.zIndex = '50';
        card.style.transition = reducedMotion() ? 'none' : 'box-shadow 160ms ease';
        const dy = clientY - startY;
        const scale = reducedMotion() ? 1 : 1.015;
        card.style.transform = `translate3d(0, ${dy}px, 0) scale(${scale})`;
        document.body.classList.add('shelf-sorting');
        scrollFrame = requestAnimationFrame(stepAutoScroll);
      };

      const onMove = moveEvent => {
        if (moveEvent.pointerId !== pointerId) return;
        lastClientY = moveEvent.clientY;
        if (!dragging) {
          if (Math.abs(moveEvent.clientY - startY) < 4) return;
          beginDrag(moveEvent.clientY);
        }
        const dy = moveEvent.clientY - startY;
        const scale = reducedMotion() ? 1 : 1.015;
        card.style.transform = `translate3d(0, ${dy}px, 0) scale(${scale})`;
        updatePlaceholderPosition(moveEvent.clientY);
      };

      const finishDrag = cancel => {
        window.removeEventListener('pointermove', onMove);
        window.removeEventListener('pointerup', onUp);
        window.removeEventListener('pointercancel', onCancel);
        if (scrollFrame) cancelAnimationFrame(scrollFrame);
        if (!dragging) return;
        dragging = false;
        document.body.classList.remove('shelf-sorting');

        const finalize = () => {
          card.classList.remove('shelf-entry-dragging');
          card.style.position = '';
          card.style.left = '';
          card.style.top = '';
          card.style.width = '';
          card.style.height = '';
          card.style.margin = '';
          card.style.zIndex = '';
          card.style.boxShadow = '';
          card.style.transition = '';
          card.style.transform = '';
          if (placeholder && placeholder.parentNode) {
            listEl.insertBefore(card, placeholder);
            placeholder.remove();
          }
          if (cancel) restoreOrder(beforeTargets);
          else persistOrder(beforeTargets, card);
        };

        if (reducedMotion() || !placeholder) {
          finalize();
          return;
        }
        const dropRect = placeholder.getBoundingClientRect();
        const tx = dropRect.left - originRect.left;
        const ty = dropRect.top - originRect.top;
        card.style.transition = 'transform 200ms cubic-bezier(.22, .8, .25, 1), box-shadow 200ms ease';
        card.style.transform = `translate3d(${tx}px, ${ty}px, 0) scale(1)`;
        card.style.boxShadow = 'none';
        let done = false;
        const onSettled = () => {
          if (done) return;
          done = true;
          card.removeEventListener('transitionend', onSettled);
          finalize();
        };
        card.addEventListener('transitionend', onSettled);
        setTimeout(onSettled, 230);
      };

      const onUp = upEvent => {
        if (upEvent.pointerId !== pointerId) return;
        finishDrag(false);
      };
      const onCancel = cancelEvent => {
        if (cancelEvent.pointerId !== pointerId) return;
        finishDrag(true);
      };

      window.addEventListener('pointermove', onMove);
      window.addEventListener('pointerup', onUp);
      window.addEventListener('pointercancel', onCancel);
    });
  }
}
