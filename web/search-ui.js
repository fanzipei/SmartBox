let searchVersion = 0;
let searchTimer;
let searchMode = '';
let searchExcerpts = new Map();
let listMarkup = '';

function resetLibrarySearch() {
  clearTimeout(searchTimer);
  searchVersion++;
  query = '';
  searchRows = null;
  searchMode = '';
  searchExcerpts.clear();
  sort = 'auto';
}

function refreshLibraryList() {
  const list = $('#file-list');
  if (!list) return;
  refreshFileTagControls();
  const markup = table(visibleRows());
  if (markup !== listMarkup) {
    list.innerHTML = markup;
    listMarkup = markup;
    observeFilePreviews(list);
  }
  const bar = $('#selection-bar');
  const controls = selectionBar();
  if (bar.dataset.markup !== controls) {
    bar.innerHTML = controls;
    bar.dataset.markup = controls;
  }
}

function updateSearchStatus() {
  $('#file-result-count').textContent = visibleRows().length + (query ? ' 项结果' : ' 个文件');
  $('#search-mode').textContent = query ? searchMode || '正在查找…' : '';
  $('[data-action="clear-search"]').hidden = !query;
}

async function runLibrarySearch(value, semantic = false) {
  clearTimeout(searchTimer);
  const input = value.trim().slice(0, 1000);
  if (!input) {
    resetLibrarySearch();
    renderFiles();
    return;
  }
  const version = ++searchVersion;
  const page = view;
  const hashtag = focusTag;
  const folder = workspace;
  const isCurrent = () => version === searchVersion && view === page && focusTag === hashtag && workspace === folder;
  if (input !== query || searchRows === null) {
    query = input;
    searchRows = null;
    searchExcerpts.clear();
    sort = 'relevance';
    $('#sort-files').value = sort;
  }
  const applyResult = result => {
    searchRows = result.files.map(row => row.id);
    searchExcerpts = new Map(result.files.map(row => [row.id, row.search_excerpt || '']));
    searchMode = result.mode;
    refreshLibraryList();
    updateSearchStatus();
  };
  const scope = {hashtags: [...fileScopeTags()], tag_match: fileTagMatch};
  const search = useAI => api('search', {query: input, kind: 'file', ...scope, workspace:folder, semantic: useAI});
  try {
    if (!semantic || searchRows === null) {
      searchMode = '正在本地查找…';
      updateSearchStatus();
      const local = await search(false);
      if (!isCurrent()) return;
      applyResult(local);
    }
    if (!semantic) return;
    searchMode = '正在语义查找 · 当前显示本地结果';
    updateSearchStatus();
    const result = await search(true);
    if (isCurrent()) applyResult(result);
  } catch (error) {
    if (!isCurrent()) return;
    searchMode = searchRows ? '查找未完成 · 保留已有结果' : '查找失败 · 请重试';
    updateSearchStatus();
    toast(error.message);
  }
}

function handleLibrarySearchInput(event) {
  const field = event.target;
  if (field.form?.id !== 'search-form' || field.name !== 'query' || event.isComposing) return;
  resetLibrarySearch();
  query = field.value.trim();
  sort = query ? 'relevance' : 'auto';
  $('#sort-files').value = sort;
  refreshLibraryList();
  updateSearchStatus();
  if (query) searchTimer = setTimeout(() => runLibrarySearch(field.value), 230);
}

document.addEventListener('input', handleLibrarySearchInput);
document.addEventListener('compositionend', handleLibrarySearchInput);
