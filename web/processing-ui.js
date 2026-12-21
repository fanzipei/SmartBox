(() => {
  const progressStatus = document.querySelector('#processing-status');
  if (!progressStatus) return;

  const trigger = document.querySelector('#processing-open') || document.createElement('button');
  trigger.id = 'processing-open';
  trigger.type = 'button';
  trigger.classList.add('secondary', 'processing-open');
  trigger.textContent = '处理进度';
  trigger.setAttribute('aria-haspopup', 'dialog');
  if (!trigger.isConnected) {
    const bar = document.createElement('div');
    bar.className = 'processing-bar';
    progressStatus.before(bar);
    bar.append(progressStatus, trigger);
  }

  const dialog = document.createElement('dialog');
  dialog.className = 'processing-center';
  dialog.setAttribute('aria-labelledby', 'processing-title');
  dialog.innerHTML = `
    <div class="section-head">
      <h2 id="processing-title">文件处理进度</h2>
      <button type="button" class="secondary" data-processing-close>关闭</button>
    </div>
    <div class="processing-filters">
      <label>筛选状态
        <select data-processing-filter>
          <option value="all">全部文件</option>
          <option value="attention">失败或部分完成</option>
          <option value="working">处理中或等待</option>
          <option value="limited">仅登记或已暂停</option>
        </select>
      </label>
      <label>查找文件<input type="search" data-processing-query placeholder="文件名或路径"></label>
    </div>
    <p class="processing-message muted" aria-live="polite"></p>
    <div class="processing-list"></div>
    <div class="processing-pager" hidden>
      <button type="button" class="secondary" data-processing-previous>上一页</button>
      <span class="processing-page"></span>
      <button type="button" class="secondary" data-processing-next>下一页</button>
    </div>
  `;
  document.body.append(dialog);

  const message = dialog.querySelector('.processing-message');
  const list = dialog.querySelector('.processing-list');
  const filter = dialog.querySelector('[data-processing-filter]');
  const query = dialog.querySelector('[data-processing-query]');
  const pager = dialog.querySelector('.processing-pager');
  const previous = dialog.querySelector('[data-processing-previous]');
  const next = dialog.querySelector('[data-processing-next]');
  const pageSize = 40;
  const stageNames = {
    read: '内容读取', analyze: '文件理解'
  };
  const stateNames = {
    pending: '待处理', running: '处理中', done: '完成', error: '失败', partial: '部分完成',
    limited: '仅登记', paused: '暂停', waiting: '等待上一步', unavailable: '不适用'
  };
  const statePriority = {error: 5, partial: 5, running: 4, pending: 3, paused: 2, limited: 1};
  let report = null;
  let page = 0;
  let timer;
  let request = null;
  let retrying = false;

  function matchesFilter(file) {
    const stages = Object.values(file.stages);
    if (filter.value === 'attention') return file.retryable;
    if (filter.value === 'working') return stages.some(stage => ['pending', 'running', 'waiting'].includes(stage.state));
    if (filter.value === 'limited') return stages.some(stage => ['limited', 'paused'].includes(stage.state));
    return true;
  }

  function priority(file) {
    return Math.max(...Object.values(file.stages).map(stage => statePriority[stage.state] || 0));
  }

  function render() {
    if (!report) return;
    const term = query.value.trim().toLowerCase();
    const files = report.files.filter(file => matchesFilter(file) && (
      !term || `${file.name} ${file.path}`.toLowerCase().includes(term)
    )).sort((a, b) => priority(b) - priority(a) || a.name.localeCompare(b.name, 'zh-CN'));
    const attention = report.files.filter(file => file.retryable).length;
    const currentMaterial = report.active_material ? ` · 正在处理素材：${report.active_material}` : '';
    const reportSummary = `共 ${report.files.length} 份文件 · ${attention} 份可重试${currentMaterial}`;
    message.textContent = report.scan_error ? `扫描失败：${report.scan_error}` :
      report.scanning ? `正在扫描 · ${reportSummary}` : reportSummary;

    const pageCount = Math.max(1, Math.ceil(files.length / pageSize));
    page = Math.min(page, pageCount - 1);
    pager.hidden = pageCount === 1;
    previous.disabled = page === 0;
    next.disabled = page + 1 === pageCount;
    dialog.querySelector('.processing-page').textContent = `${page + 1} / ${pageCount}`;
    const scrollPosition = list.scrollTop;
    const active = document.activeElement?.dataset;
    list.innerHTML = files.slice(page * pageSize, (page + 1) * pageSize).map(file => `
      <article class="processing-file">
        <div class="processing-file-header">
          <div>
            <button type="button" class="link" data-processing-detail="${esc(file.id)}">${esc(file.name)}</button>
            <small>${esc(file.path)}</small>
          </div>
          ${file.retryable ? `<button type="button" class="secondary" data-processing-retry="${esc(file.id)}">重试失败步骤</button>` : ''}
        </div>
        <dl>${Object.entries(file.stages).map(([key, stage]) => `<div>
          <dt>${stageNames[key]}</dt>
          <dd data-stage-state="${esc(stage.state)}">${stateNames[stage.state] || '未知'}</dd>
          ${stage.reason ? `<dd class="processing-reason">${esc(stage.reason)}</dd>` : ''}
        </div>`).join('')}</dl>
      </article>
    `).join('') || '<p class="muted processing-empty">当前筛选没有匹配文件。</p>';
    list.scrollTop = scrollPosition;
    const focusKey = active?.processingDetail ? 'processingDetail' : 'processingRetry';
    if (active?.[focusKey]) {
      const replacement = [...list.querySelectorAll('button')]
        .find(button => button.dataset[focusKey] === active[focusKey]);
      (replacement || filter).focus({preventScroll: true});
    }
  }

  async function load(force = false) {
    if (request) return request;
    if (!dialog.open || (retrying && !force)) return;
    request = (async () => {
      try {
        const incoming = await api('processing'+(workspace?'?workspace='+encodeURIComponent(workspace):''));
        if (force || JSON.stringify(incoming) !== JSON.stringify(report)) {
          report = incoming;
          render();
        }
      } catch (error) {
        message.textContent = error.message;
      }
    })();
    try {
      await request;
    } finally {
      request = null;
    }
  }

  window.openProcessingCenter = function () {
    if (dialog.open) return;
    page = 0;
    dialog.showModal();
    message.textContent = '正在读取处理进度…';
    load(true);
    timer = setInterval(load, 4000);
  };
  trigger.addEventListener('click', window.openProcessingCenter);
  dialog.addEventListener('close', () => clearInterval(timer));
  filter.addEventListener('change', () => { page = 0; render(); });
  query.addEventListener('input', () => { page = 0; render(); });
  previous.addEventListener('click', () => { page--; list.scrollTop = 0; render(); });
  next.addEventListener('click', () => { page++; list.scrollTop = 0; render(); });

  dialog.addEventListener('click', async event => {
    const button = event.target.closest('button');
    if (!button) return;
    event.stopPropagation();
    if (button.hasAttribute('data-processing-close')) {
      dialog.close();
      return;
    }
    if (button.dataset.processingDetail) {
      dialog.close();
      await openDetail(button.dataset.processingDetail);
      return;
    }
    if (!button.dataset.processingRetry || retrying) return;
    retrying = true;
    button.disabled = true;
    try {
      if (request) await request;
      const result = await api('processing/retry', {id: button.dataset.processingRetry});
      await load(true);
      await refresh();
      toast(result.queued.length ? '失败步骤已加入重试队列' : '此文件没有待重试的步骤');
    } catch (error) {
      toast(error.message);
    } finally {
      retrying = false;
      button.disabled = false;
    }
  });
})();
