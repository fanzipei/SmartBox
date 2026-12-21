const graphExpandedTags = new Set();
const graphCollapsedTags = new Set();
const graphFileLimits = new Map();
const graphPageSize = 20;
let graphScope = '';
let graphResultLimit = graphPageSize;

function graphRows() {
  return currentRows().filter(row => !row.asset_kind)
    .sort((a, b) => (b.rank_score || 0) - (a.rank_score || 0) || a.name.localeCompare(b.name, 'zh'));
}

function graphExportIds() {
  return graphRows().map(row => row.id);
}

function graphSignature() {
  return JSON.stringify([focusTag, query, state.edges,
    graphRows().map(row => [row.id, row.name, row.hashtags, row.pinned, row.access_count])]);
}

function graphBranches(rows, edges, selectedTag, openTags, closedTags, fileLimits) {
  const parents = new Map(), children = new Map();
  for (const [parent, child] of edges) {
    if (!parents.has(child)) parents.set(child, []);
    if (!children.has(parent)) children.set(parent, []);
    parents.get(child).push(parent);
    children.get(parent).push(child);
  }

  const tagCounts = new Map(), directFiles = new Map();
  for (const row of rows) {
    const tags = row.hashtags.length ? row.hashtags : ['__untagged__'];
    const stack = [...tags], seen = new Set();
    for (const tag of tags) {
      if (!directFiles.has(tag)) directFiles.set(tag, []);
      directFiles.get(tag).push(row);
    }
    while (stack.length) {
      const tag = stack.pop();
      if (seen.has(tag)) continue;
      seen.add(tag);
      tagCounts.set(tag, (tagCounts.get(tag) || 0) + 1);
      stack.push(...(parents.get(tag) || []));
    }
  }

  const sortTags = tags => tags.sort((a, b) => a === '__untagged__' ? 1 : b === '__untagged__' ? -1
    : (tagCounts.get(b) || 0) - (tagCounts.get(a) || 0) || a.localeCompare(b, 'zh'));
  const roots = selectedTag ? [selectedTag] : sortTags([...tagCounts.keys()]
    .filter(tag => !(parents.get(tag) || []).some(parent => tagCounts.has(parent))));

  const nodes = new Map(), links = [], leaves = new Map();
  const visit = tag => {
    if (nodes.has(tag)) return;
    const expanded = !closedTags.has(tag) && (tag === selectedTag || openTags.has(tag));
    const branch = sortTags((children.get(tag) || []).filter(child => tagCounts.has(child)));
    const files = directFiles.get(tag) || [];
    nodes.set(tag, {tag, expanded, count: tagCounts.get(tag) || 0, hasContent: branch.length > 0 || files.length > 0});
    if (!expanded) return;
    for (const child of branch) {
      links.push({parent: tag, child});
      visit(child);
    }
    const limit = fileLimits.get(tag) || graphPageSize;
    leaves.set(tag, {files: files.slice(0, limit), remaining: Math.max(0, files.length - limit)});
  };
  for (const root of roots) visit(root);
  return {nodes, links, leaves};
}

function graphText(text, limit) {
  return esc(text.length > limit ? `${text.slice(0, limit - 1)}…` : text);
}

function graphSvg(rows) {
  const {nodes, links, leaves} = graphBranches(rows, state.edges, focusTag,
    graphExpandedTags, graphCollapsedTags, graphFileLimits);
  const visibleParents = new Map();
  for (const {parent, child} of links) {
    if (!visibleParents.has(child)) visibleParents.set(child, []);
    visibleParents.get(child).push(parent);
  }
  const levels = new Map();
  function depth(tag, path = new Set()) {
    if (levels.has(tag)) return levels.get(tag);
    if (path.has(tag)) return 0;
    const parents = visibleParents.get(tag);
    const level = parents?.length ? Math.max(...parents.map(parent => depth(parent, new Set([...path, tag])))) + 1 : 0;
    levels.set(tag, level);
    return level;
  }

  const graphNodes = new Map(), yByDepth = new Map();
  let width = 385, height = 180;
  function position(id, level, nodeWidth) {
    const x = 20 + level * 232, y = yByDepth.get(level) || 24;
    yByDepth.set(level, y + 48);
    graphNodes.set(id, {x, y, nodeWidth});
    width = Math.max(width, x + nodeWidth + 20);
    height = Math.max(height, y + 64);
    return {x, y};
  }

  const pieces = [], visibleFiles = new Map();
  for (const {tag, expanded, count, hasContent} of nodes.values()) {
    const {x, y} = position(`tag:${tag}`, depth(tag), 200);
    const label = tag === '__untagged__' ? '未标注' : `#${tag}`;
    const indicator = !hasContent ? '·' : expanded ? '−' : '+';
    pieces.push(`<g class="graph-node graph-tag ${tag === focusTag ? 'focused' : ''}" data-graph-branch="${esc(tag)}"
      tabindex="0" role="button" aria-expanded="${expanded}" aria-label="${esc(label)}，${count} 份文件"
      transform="translate(${x},${y})"><title>${esc(label)} · ${count} 份文件</title><rect width="200" height="36" rx="9"/>
      <text x="10" y="23">${indicator} ${graphText(label, 11)}</text><text class="graph-count" x="189" y="23" text-anchor="end">${count}</text></g>`);
  }

  // Share a file node across expanded parents. Display a single, stable target.
  let fileLevel = 0;
  for (const [tag, {files, remaining}] of leaves) {
    if (!files.length && !remaining) continue;
    fileLevel = Math.max(fileLevel, depth(tag) + 1);
    for (const file of files) visibleFiles.set(file.id, file);
  }
  for (const file of visibleFiles.values()) {
    const {x, y} = position(`file:${file.id}`, fileLevel, 250);
    pieces.push(`<g class="graph-node graph-file" data-detail="${esc(file.id)}" tabindex="0" role="button"
      aria-label="${esc(file.name)}" transform="translate(${x},${y})"><title>${esc(file.name)}</title>
      <rect width="250" height="36" rx="8"/><text x="10" y="23">${file.pinned ? '★' : '▤'} ${graphText(file.name, 19)}</text></g>`);
  }
  for (const [tag, {remaining}] of leaves) {
    if (!remaining) continue;
    const {x, y} = position(`more:${tag}`, fileLevel, 200);
    pieces.push(`<g class="graph-node graph-file" data-graph-more="${esc(tag)}" tabindex="0" role="button"
      aria-label="${esc(tagTitle(tag))}，还有 ${remaining} 份文件" transform="translate(${x},${y})">
      <rect width="200" height="36" rx="8"/><text x="10" y="23">继续展开（剩 ${remaining} 份）</text></g>`);
  }

  const paths = [];
  function drawLink(from, to, kind) {
    const a = graphNodes.get(from), b = graphNodes.get(to);
    const start = a.x + a.nodeWidth, end = b.x, middle = (start + end) / 2;
    paths.push(`<path class="edge ${kind}" d="M ${start} ${a.y + 18} C ${middle} ${a.y + 18}, ${middle} ${b.y + 18}, ${end} ${b.y + 18}"/>`);
  }
  for (const {parent, child} of links) drawLink(`tag:${parent}`, `tag:${child}`, 'hierarchy');
  for (const [tag, {files, remaining}] of leaves) {
    for (const file of files) drawLink(`tag:${tag}`, `file:${file.id}`, 'tagged');
    if (remaining) drawLink(`tag:${tag}`, `more:${tag}`, 'tagged');
  }
  return `<svg id="knowledge-svg" xmlns="http://www.w3.org/2000/svg" data-width="${width}" data-height="${height}"
    width="${width * graphZoom}" height="${height * graphZoom}" viewBox="0 0 ${width} ${height}">${paths.join('')}${pieces.join('')}</svg>`;
}

function rerenderGraph(control) {
  const previous = $('#graph-canvas');
  if (!previous) return;
  const left = previous.scrollLeft, top = previous.scrollTop;
  const branch = control?.dataset.graphBranch;
  const more = control?.dataset.graphMore;
  renderGraph();
  const pane = $('#graph-canvas');
  pane.scrollLeft = left;
  pane.scrollTop = top;
  if (branch !== undefined || more !== undefined) {
    const focus = [...pane.querySelectorAll('[data-graph-branch],[data-graph-more]')].find(node =>
      branch !== undefined ? node.dataset.graphBranch === branch : node.dataset.graphMore === more)
      || [...pane.querySelectorAll('[data-graph-branch]')].find(node => node.dataset.graphBranch === more);
    focus?.focus({preventScroll: true});
  }
}

function renderGraph() {
  const scope = JSON.stringify([focusTag, query]);
  if (scope !== graphScope) {
    graphScope = scope;
    graphExpandedTags.clear();
    graphCollapsedTags.clear();
    graphFileLimits.clear();
    graphResultLimit = graphPageSize;
  }
  const rows = graphRows();
  graphFingerprint = graphSignature();
  const label = focusTag ? tagTitle(focusTag) : '全部标签';
  const counts = `${rows.length} 份文件`;
  const hasResults = Boolean(query || focusTag);
  const directRows = hasResults ? rows.slice(0, graphResultLimit) : rows.slice(0, 8);
  const tags = state.hashtags.filter(tag => tag.count > 0);
  const tagOptions = tags.map(tag => `<option value="${esc(tag.name)}">#${esc(tag.name)} (${tag.count})</option>`).join('');
  const untagged = state.files.filter(file => !file.hashtags.length).length;
  content.innerHTML = title('知识图谱', '点击标签，逐级展开相关标签和文件。', `
    <button class="secondary" data-view="tags">管理标签</button>
    <button class="primary" data-action="export-view" ${rows.length ? '' : 'disabled'}>打包范围 · ${counts}</button>`)+`
    <div class="graph-toolbar">
      <select id="graph-tag" aria-label="图谱标签"><option value="">全部标签</option>
        ${untagged ? `<option value="__untagged__">未标注 (${untagged})</option>` : ''}${tagOptions}</select>
      <input id="graph-query" value="${esc(query)}" placeholder="在图谱中查找文件">
      <button class="secondary" data-action="graph-search">查找</button>
      ${query ? '<button class="secondary" id="graph-clear-query">清空</button>' : ''}
      <button class="secondary" id="graph-reset">${focusTag ? '返回全部标签' : '折叠分支'}</button>
      <button class="secondary" id="graph-fit">适应画布</button>
      <button class="secondary" data-action="zoom-out" aria-label="缩小图谱">−</button>
      <button class="secondary" data-action="zoom-in" aria-label="放大图谱">＋</button>
    </div>
    <div class="graph-description"><span>${esc(label)}${query ? ` · ${esc(query)}` : ''} · ${counts}</span>
      <span>每个标签的数量包含其下级文件</span></div>
    <div class="graph-shell"><div id="graph-canvas" class="graph-canvas">${rows.length ? graphSvg(rows) :
      empty('没有匹配文件', query ? '试试其他关键词，或清空查找条件。' : '选择其他标签，或到全部文件查看资料。')}</div>
      <div class="graph-recommendations"><h3>${query ? '匹配文件' : focusTag ? '标签内文件' : '常用与重要文件'}</h3>
      ${directRows.map(file => `<button class="recommendation" data-detail="${esc(file.id)}"><strong>${file.pinned ? '★ ' : ''}${esc(file.name)}</strong>
        <small>${esc(file.hashtags.map(tag => `#${tag}`).join(' ') || '未标注')}</small></button>`).join('')}
      ${hasResults && rows.length > graphResultLimit ? `<button class="secondary" id="graph-more-results">显示更多（剩 ${rows.length - graphResultLimit} 份）</button>` : ''}
      </div></div>`;
  $('#graph-tag').value = focusTag;

  if (query) $('#graph-clear-query').onclick = () => {
    query = '';
    searchRows = null;
    renderGraph();
    $('#graph-query').focus();
  };
  $('#graph-reset').onclick = () => {
    focusTag = '';
    graphExpandedTags.clear();
    graphCollapsedTags.clear();
    graphFileLimits.clear();
    render();
  };
  $('#graph-fit').onclick = fitGraph;
  const more = $('#graph-more-results');
  if (more) more.onclick = () => {
    graphResultLimit += graphPageSize;
    const list = $('.graph-recommendations'), top = list.scrollTop;
    rerenderGraph();
    $('.graph-recommendations').scrollTop = top;
    $('#graph-more-results')?.focus({preventScroll: true});
  };

  const pane = $('#graph-canvas');
  const branchControl = '[data-graph-branch],[data-graph-more]';
  function activate(control) {
    const tag = control.dataset.graphBranch;
    if (tag !== undefined) {
      if (control.getAttribute('aria-expanded') === 'true') {
        graphExpandedTags.delete(tag);
        graphCollapsedTags.add(tag);
      } else {
        graphCollapsedTags.delete(tag);
        graphExpandedTags.add(tag);
      }
    } else {
      const branch = control.dataset.graphMore;
      graphFileLimits.set(branch, (graphFileLimits.get(branch) || graphPageSize) + graphPageSize);
    }
    rerenderGraph(control);
  }
  pane.onclick = event => {
    const control = event.target.closest(branchControl);
    if (control) activate(control);
  };
  pane.onkeydown = event => {
    const control = event.target.closest(branchControl);
    if (!control || !['Enter', ' '].includes(event.key)) return;
    event.preventDefault();
    activate(control);
  };
  let drag;
  pane.onpointerdown = event => {
    if (event.button !== 0 || event.target.closest(`[data-detail],${branchControl}`)) return;
    graphDragging = true;
    drag = {x: event.clientX, y: event.clientY, left: pane.scrollLeft, top: pane.scrollTop};
    pane.setPointerCapture(event.pointerId);
  };
  pane.onpointermove = event => {
    if (!drag) return;
    pane.scrollLeft = drag.left - event.clientX + drag.x;
    pane.scrollTop = drag.top - event.clientY + drag.y;
  };
  pane.onpointerup = pane.onpointercancel = pane.onlostpointercapture = () => {
    drag = null;
    graphDragging = false;
  };
}

function updateGraphZoom(value) {
  const svg = $('#knowledge-svg');
  if (!svg) return;
  graphZoom = Math.max(.1, Math.min(1.8, value));
  svg.setAttribute('width', Number(svg.dataset.width) * graphZoom);
  svg.setAttribute('height', Number(svg.dataset.height) * graphZoom);
}

function zoom(delta) {
  updateGraphZoom(graphZoom + delta);
}

function fitGraph() {
  const pane = $('#graph-canvas'), svg = $('#knowledge-svg');
  if (!pane || !svg) return;
  updateGraphZoom(Math.min(1, pane.clientWidth / Number(svg.dataset.width), pane.clientHeight / Number(svg.dataset.height)));
  pane.scrollLeft = 0;
  pane.scrollTop = 0;
}
