function previewZipExport(options, visibleIds) {
  const visible = new Set(visibleIds);
  let selected = new Set([...(options.ids || []), ...(options.asset_ids || [])]);
  let plan = null;
  let busy = false;
  let result = null;

  function selectionOptions() {
    const files = (options.ids || []).filter(id => selected.has(id));
    const materials = (options.asset_ids || []).filter(id => selected.has(id));
    return {
      label: options.label,
      ...(options.hashtag ? {hashtag: options.hashtag} : {}),
      ...(files.length ? {ids: files} : {}),
      ...(materials.length ? {asset_ids: materials} : {}),
    };
  }

  const dialog = document.createElement('dialog');
  dialog.className = 'zip-preview';
  dialog.setAttribute('aria-labelledby', 'zip-preview-title');
  dialog.innerHTML = `
    <h2 id="zip-preview-title">确认 ZIP 清单</h2>
    <p class="zip-preview-status muted" aria-live="polite"></p>
    <div class="zip-preview-hidden" hidden>
      <span></span>
      <button type="button" class="secondary" data-zip-action="remove-hidden">移除未显示的选项</button>
    </div>
    <div class="zip-preview-list">
      <table>
        <thead><tr><th>包内文件名</th><th>原始来源</th><th>大小</th><th>操作</th></tr></thead>
        <tbody></tbody>
      </table>
    </div>
    <div class="actions">
      <button type="button" class="secondary" data-zip-action="cancel">取消</button>
      <button type="button" class="secondary" data-zip-action="reload" hidden>重新获取清单</button>
      <button type="button" class="primary" data-zip-action="confirm" disabled>保存 ZIP</button>
    </div>
  `;

  const status = dialog.querySelector('.zip-preview-status');
  const hiddenBanner = dialog.querySelector('.zip-preview-hidden');
  const rows = dialog.querySelector('tbody');
  const confirm = dialog.querySelector('[data-zip-action="confirm"]');
  const reload = dialog.querySelector('[data-zip-action="reload"]');
  const hiddenSelection = () => [...selected].filter(id => !visible.has(id));

  function render() {
    const hidden = hiddenSelection();
    hiddenBanner.hidden = hidden.length === 0;
    hiddenBanner.querySelector('span').textContent = `有 ${hidden.length} 个已选项未显示在当前列表中。`;
    hiddenBanner.querySelector('button').disabled = busy;
    confirm.disabled = !plan;
    rows.innerHTML = (plan?.entries || []).map((entry, index) => {
      const hiddenCount = entry.ids.filter(id => !visible.has(id)).length;
      const additionalSources = entry.original_paths.filter(path => path !== entry.source_path);
      return `<tr>
        <td><strong>${esc(entry.name)}</strong>
          ${hiddenCount ? `<small class="zip-preview-offscreen">${hiddenCount} 个选项未显示</small>` : ''}
        </td>
        <td>${esc(entry.source_path)}
          ${additionalSources.length ? `<details><summary>其他相同内容来源（${additionalSources.length}）</summary>
            <ul>${additionalSources.map(path => `<li>${esc(path)}</li>`).join('')}</ul>
          </details>` : ''}
        </td>
        <td class="zip-preview-size">${size(entry.size)}</td>
        <td><button type="button" class="link" data-zip-entry="${index}" aria-label="从 ZIP 移除 ${esc(entry.name)}">移除</button></td>
      </tr>`;
    }).join('');
  }

  async function load() {
    busy = true;
    plan = null;
    reload.hidden = true;
    render();
    if (!selected.size) {
      busy = false;
      status.textContent = '清单为空。请返回列表重新选择文件。';
      return;
    }
    status.textContent = '正在核对文件和来源…';
    try {
      const next = await api('export/preview', selectionOptions());
      if (!dialog.open) return;
      plan = next;
      const count = plan.entries.length;
      const total = plan.entries.reduce((value, entry) => value + entry.size, 0);
      const duplicates = plan.entries.reduce((value, entry) => value + entry.ids.length - 1, 0);
      status.textContent = `ZIP 内 ${count} 项 · 原始大小 ${size(total)}` +
        (duplicates ? ` · 已合并 ${duplicates} 个相同内容的选项` : '');
    } catch (error) {
      status.textContent = error.message;
      reload.hidden = false;
    } finally {
      busy = false;
      if (dialog.open) render();
    }
  }

  dialog.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    const action = button.dataset.zipAction;
    if (action === 'cancel') {
      dialog.close();
      return;
    }
    if (busy) return;
    if (action === 'confirm' && plan) {
      result = {...selectionOptions(), plan_token: plan.plan_token};
      dialog.close();
    } else if (action === 'remove-hidden') {
      for (const id of hiddenSelection()) selected.delete(id);
      load();
    } else if (button.hasAttribute('data-zip-entry') && plan) {
      for (const id of plan.entries[Number(button.dataset.zipEntry)].ids) selected.delete(id);
      load();
    } else if (action === 'reload') {
      load();
    }
  });

  return new Promise(resolve => {
    dialog.addEventListener('close', () => {
      dialog.remove();
      resolve(result);
    }, {once: true});
    document.body.append(dialog);
    dialog.showModal();
    load();
  });
}
