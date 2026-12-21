const materialLayouts = {
  materials: {layout:'grid', source:'', location:'', reason:'', group:'', limit:48},
  filtered: {layout:'grid', source:'', location:'', reason:'', group:'', limit:48},
};
let materialUndo = sessionStorage.getItem('smartbox-material-undo') || '';
let thumbnailObserver;
const thumbnailCache = new Map();
const thumbnailQueue = new Set();
let thumbnailRequests = 0;

function materialLocation(source) {
  if (source.locator?.startsWith('工作表 / ')) return source.locator;
  return source.locator?.split(' / ')[0] || '未记录位置';
}

function materialReason(row) {
  return row.manual_choice === 'exclude' ? '手动排除' : row.quality_reason || '未记录原因';
}

function materialSources(row, controls) {
  return (row.sources || []).filter(source => !controls.source || source.file_id === controls.source);
}

function matchesMaterialControls(row, controls) {
  if (controls.reason && materialReason(row) !== controls.reason) return false;
  if (!controls.source && !controls.location) return true;
  return materialSources(row, controls).some(source => !controls.location || materialLocation(source) === controls.location);
}

function visibleRows() {
  const rows = currentRows();
  const controls = materialLayouts[view];
  return controls ? rows.filter(row => matchesMaterialControls(row, controls)) : rows;
}

function materialSelect(field, label, first, options, value) {
  const entries = [...options].sort((a,b) => a[1].localeCompare(b[1], 'zh', {numeric:true}));
  if (value && !entries.some(([key]) => key === value)) entries.push([value,'当前条件（无匹配）']);
  return `<label>${label}<select data-material-filter="${field}"><option value="">${first}</option>${entries.map(([key,name]) => `<option value="${esc(key)}" ${key === value ? 'selected' : ''}>${esc(name)}</option>`).join('')}</select></label>`;
}

function materialToolbar() {
  const controls = materialLayouts[view];
  if (!controls) return '';
  const rows = (view === 'filtered' ? state.filtered_assets : state.assets) || [];
  const sources = new Map();
  const locations = new Map();
  const reasons = new Map();
  for (const row of rows) {
    for (const source of row.sources || []) {
      sources.set(source.file_id, source.path === source.name ? source.name : `${source.name} · ${source.path}`);
      if (!controls.source || controls.source === source.file_id) {
        const location = materialLocation(source);
        locations.set(location, location);
      }
    }
    if (view === 'filtered') reasons.set(materialReason(row), materialReason(row));
  }
  const grouping = [['source','来源文档'],['location','页码／位置']];
  if (view === 'filtered') grouping.push(['reason','过滤原因']);
  return `<div class="material-toolbar" role="group" aria-label="素材显示和筛选">
    <div class="material-view-switch" role="group" aria-label="显示方式">
      <button class="secondary" data-material-layout="grid" aria-pressed="${controls.layout === 'grid'}">缩略图</button>
      <button class="secondary" data-material-layout="list" aria-pressed="${controls.layout === 'list'}">列表</button>
    </div>
    ${materialSelect('source','来源文档','所有来源',sources,controls.source)}
    ${materialSelect('location','页码／位置','所有位置',locations,controls.location)}
    ${view === 'filtered' ? materialSelect('reason','过滤原因','所有原因',reasons,controls.reason) : ''}
    ${controls.layout === 'grid' ? materialSelect('group','分组','不分组',grouping,controls.group) : ''}
    ${controls.source || controls.location || controls.reason ? '<button class="link" data-material-clear>清除素材筛选</button>' : ''}
    ${materialUndo ? '<button class="secondary" data-action="undo-material-choice">撤销上一次素材操作</button>' : ''}
  </div>`;
}

function materialThumbnail(row) {
  const labels = {image:'图片', video:'视频', table:'表格', audio:'音频'};
  const label = labels[row.asset_kind] || '素材';
  const image = ['image','video'].includes(row.asset_kind)
    ? `<img data-material-thumb="${esc(row.id)}" alt="" hidden>` : '';
  return `<button class="material-thumb" data-detail="${esc(row.id)}" aria-label="预览 ${esc(row.name)}"><span>${label}</span>${image}</button>`;
}

function materialCard(row, controls) {
  const source = materialSources(row, controls).find(item => !controls.location || materialLocation(item) === controls.location);
  const hidden = row.quality_state === 'rejected';
  const excerpt = searchExcerpts.get(row.id);
  const id = esc(row.id);
  return `<article class="material-card">
    ${materialThumbnail(row)}
    <div class="material-card-body">
      <div class="material-card-title"><input type="checkbox" data-select="${id}" aria-label="选择 ${esc(row.name)}" ${selected.has(row.id) ? 'checked' : ''}><button class="file-title" data-detail="${id}" title="${esc(row.name)}">${row.pinned ? '★ ' : ''}${esc(row.name)}</button></div>
      ${source ? `<small title="${esc(source.path+' · '+source.locator)}">${esc(source.name)} · ${esc(source.locator)}</small>` : ''}
      ${excerpt ? `<small class="search-match">${esc(excerpt)}</small>` : ''}
      ${hidden ? `<small title="${esc(materialReason(row))}">${esc(materialReason(row))}</small>` : `<small>${esc(status(row))}</small>`}
      <div class="material-card-actions">
        <button class="link" data-material-choice="${hidden ? 'keep' : 'exclude'}" data-id="${id}">${hidden ? '恢复' : '排除'}</button>
        <button class="link" data-edit="${id}">编辑</button>
        <button class="link" data-pin="${id}">${row.pinned ? '取消置顶' : '置顶'}</button>
        <button class="link" ${window.smartbox ? 'data-open' : 'data-download'}="${id}">${window.smartbox ? '打开' : '下载'}</button>
      </div>
    </div>
  </article>`;
}

function materialGroups(rows, controls) {
  const groups = new Map();
  for (const row of rows) {
    const source = materialSources(row, controls).find(item => !controls.location || materialLocation(item) === controls.location);
    let key = '', name = '';
    if (controls.group === 'source') {
      key = source?.file_id || 'unknown';
      name = source?.name || '未记录来源';
    } else if (controls.group === 'location') {
      key = name = source ? materialLocation(source) : '未记录位置';
    } else if (controls.group === 'reason') {
      key = name = materialReason(row);
    }
    if (!groups.has(key)) groups.set(key,{name, rows:[]});
    groups.get(key).rows.push(row);
  }
  return [...groups.values()];
}

function displayRows() {
  const rows = visibleRows();
  const controls = materialLayouts[view];
  if (!controls) return table(rows);
  if (!rows.length) return empty(view === 'filtered' ? '没有匹配的过滤素材' : '没有匹配的素材','可以清除素材筛选或更换查找条件。');
  if (controls.layout === 'list') return table(rows);
  const allSelected = rows.every(row => selected.has(row.id));
  let remaining = controls.limit;
  const sections = [];
  for (const group of materialGroups(rows, controls)) {
    if (remaining <= 0) break;
    const shown = group.rows.slice(0, remaining);
    remaining -= shown.length;
    sections.push(`<section class="material-group">${group.name ? `<h2>${esc(group.name)} <small>${group.rows.length} 项</small></h2>` : ''}<div class="material-grid">${shown.map(row => materialCard(row, controls)).join('')}</div></section>`);
  }
  return `<div class="material-grid-summary"><label><input id="select-visible" type="checkbox" ${allSelected ? 'checked' : ''}> 选择当前范围的 ${rows.length} 项</label></div>
    ${sections.join('')}
    ${rows.length > controls.limit ? `<div class="material-more"><button class="secondary" data-material-more>显示更多素材</button><span>已显示 ${controls.limit} / ${rows.length} 项</span></div>` : ''}`;
}

function cacheThumbnail(key, request) {
  thumbnailCache.set(key, request);
  if (thumbnailCache.size <= 160) return;
  const oldest = thumbnailCache.keys().next().value;
  const evicted = thumbnailCache.get(oldest);
  thumbnailCache.delete(oldest);
  evicted.then(url => {if (url) URL.revokeObjectURL(url);});
}

function runThumbnailQueue() {
  while (thumbnailRequests < 6 && thumbnailQueue.size) {
    const image = thumbnailQueue.values().next().value;
    thumbnailQueue.delete(image);
    if (!image.isConnected) continue;
    const id = image.dataset.materialThumb;
    let request = thumbnailCache.get(id);
    if (!request) {
      request = fetch('/api/material/thumbnail?id='+encodeURIComponent(id), {headers:{Authorization:'Bearer '+token}})
        .then(response => response.ok ? response.blob() : null)
        .then(blob => blob ? URL.createObjectURL(blob) : null)
        .catch(() => null);
      cacheThumbnail(id, request);
    }
    thumbnailRequests += 1;
    request.then(url => {
      if (!url || !image.isConnected) return;
      image.src = url;
      image.hidden = false;
    }).finally(() => {
      thumbnailRequests -= 1;
      runThumbnailQueue();
    });
  }
}

function loadMaterialThumbnails() {
  thumbnailObserver?.disconnect();
  thumbnailQueue.clear();
  const images = [...document.querySelectorAll('[data-material-thumb]:not([src])')];
  if (!images.length) return;
  if (!('IntersectionObserver' in window)) {
    images.forEach(image => thumbnailQueue.add(image));
    runThumbnailQueue();
    return;
  }
  thumbnailObserver = new IntersectionObserver((entries, observer) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      observer.unobserve(entry.target);
      const image = entry.target.querySelector('[data-material-thumb]');
      if (image && !image.hasAttribute('src')) thumbnailQueue.add(image);
    }
    runThumbnailQueue();
  }, {rootMargin:'180px'});
  images.forEach(image => thumbnailObserver.observe(image.parentElement));
}

async function applyMaterialChoice(ids, choice) {
  const result = await api('material/choice', {ids, choice});
  if (result.undo) {
    materialUndo = result.undo;
    sessionStorage.setItem('smartbox-material-undo', materialUndo);
  }
  return result;
}

async function undoMaterialChoice() {
  if (!materialUndo) return;
  await api('material/undo', {undo:materialUndo});
  materialUndo = '';
  sessionStorage.removeItem('smartbox-material-undo');
  await refresh();
  render();
  toast('已撤销上一次素材操作');
}

document.addEventListener('change', event => {
  const control = event.target.dataset.materialFilter;
  const settings = materialLayouts[view];
  if (!control || !settings) return;
  settings[control] = event.target.value;
  if (control === 'source') settings.location = '';
  if (control !== 'group') selected.clear();
  settings.limit = 48;
  renderFiles();
});

document.addEventListener('click', event => {
  const button = event.target.closest('button[data-material-layout],button[data-material-clear],button[data-material-more]');
  const settings = materialLayouts[view];
  if (!button || !settings) return;
  if (button.hasAttribute('data-material-clear')) {
    Object.assign(settings, {source:'',location:'',reason:'',limit:48});
    selected.clear();
  } else if (button.hasAttribute('data-material-more')) {
    settings.limit += 48;
    const list = $('#file-list');
    const previous = list.querySelectorAll('.material-card').length;
    list.innerHTML = displayRows();
    loadMaterialThumbnails();
    list.querySelectorAll('.material-card .material-thumb')[previous]?.focus({preventScroll:true});
    return;
  } else {
    settings.layout = button.dataset.materialLayout;
  }
  renderFiles();
});
