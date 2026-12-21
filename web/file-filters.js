let fileTags = [];
let fileTagMatch = 'all';

function fileScopeTags() {
  return fileTags.length ? fileTags : focusTag ? [focusTag] : [];
}

function inFileTagScope(file) {
  const tags = fileScopeTags();
  if (!tags.length) return true;
  const matches = tag => hasTag(file, tag);
  return fileTagMatch === 'all' ? tags.every(matches) : tags.some(matches);
}

function fileScopeLabel() {
  const tags = fileScopeTags();
  return tags.length ? tags.map(tagTitle).join(fileTagMatch === 'all' ? ' + ' : ' 或 ') : '全部';
}


function fileTagControls() {
  const tags = fileScopeTags();
  const available = [
    ...(state.files.some(file => !file.hashtags.length) ? ['__untagged__'] : []),
    ...state.hashtags.filter(tag => workspace || tag.count > 0).map(tag => tag.name),
  ];
  const options = [...new Set([...tags, ...available])];
  if (!options.length) return '';
  return `<div class="file-tag-options">
    <strong>标签筛选</strong>
    ${tags.length > 1 ? `<div class="tag-match" aria-label="标签匹配方式">
      <button type="button" data-tag-match="all" aria-pressed="${fileTagMatch==='all'}">同时满足</button>
      <button type="button" data-tag-match="any" aria-pressed="${fileTagMatch==='any'}">满足任一</button>
    </div>` : ''}
    ${tags.length ? '<button type="button" class="link" data-clear-file-tags>清除标签</button>' : ''}
  </div>
  <div class="file-tag-chips" role="group" aria-label="筛选标签">${options.map(tag =>
    `<button type="button" class="tag tag-chip" data-filter-tag="${esc(tag)}"
      draggable="${tag!=='__untagged__'}" aria-pressed="${tags.includes(tag)}">${esc(tagTitle(tag))}</button>`).join('')}</div>`;
}


function refreshFileTagControls() {
  const slot = $('#file-tag-controls');
  if (!slot || slot.contains(document.activeElement)) return;
  const markup = fileTagControls();
  if (markup === slot.dataset.markup) return;
  slot.innerHTML = markup;
  slot.dataset.markup = markup;
}

function setFileTagScope(tags, match = fileTagMatch) {
  if (tags.length > 20) return toast('最多同时选择 20 个标签');
  const term = $('#search-form')?.elements.query.value.trim() || '';
  fileTags = [...new Set(tags)];
  fileTagMatch = match;
  focusTag = '';
  selected.clear();
  resetLibrarySearch();
  query = term;
  renderFiles();
  sidebar();
  if (term) void runLibrarySearch(term);
}

function toggleFileTag(tag) {
  const tags = fileScopeTags();
  setFileTagScope(tags.includes(tag) ? tags.filter(item => item !== tag) : [...tags, tag]);
}


document.addEventListener('click', event => {
  if (view !== 'files') return;
  const button = event.target.closest('[data-filter-tag],[data-tag-match],[data-clear-file-tags]');
  if (!button) return;
  const {filterTag, tagMatch} = button.dataset;
  if (filterTag !== undefined) {
    toggleFileTag(filterTag);
    [...document.querySelectorAll('[data-filter-tag]')].find(item => item.dataset.filterTag === filterTag)?.focus();
  } else if (tagMatch) {
    setFileTagScope(fileScopeTags(), tagMatch);
    document.querySelector('[data-tag-match="' + tagMatch + '"]')?.focus();
  } else {
    setFileTagScope([]);
    document.querySelector('[data-filter-tag]')?.focus();
  }
});

