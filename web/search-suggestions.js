const recentSearches = new Map();
const suggestionLabels = {recent:'最近搜索', tag:'标签', keyword:'关键词', file:'文件'};
let suggestions = [];
let highlightedSuggestion = -1;

function suggestionKey(text) {
  return text.normalize('NFKC').trim().replace(/^#+\s*/, '').toLocaleLowerCase();
}

function searchHistory() {
  const saved = state.workspace === workspace || (!workspace && !state.workspace) ? state.search_history || [] : [];
  const terms = [...(recentSearches.get(workspace) || []), ...saved];
  const unique = new Map();
  for (const term of terms) {
    const key = suggestionKey(term);
    if (!unique.has(key)) unique.set(key, term);
  }
  return [...unique.values()].slice(0,40);
}

function rememberLibrarySearch(value) {
  const term = value.trim().slice(0, 1000);
  const key = suggestionKey(term);
  if (!key) return;
  recentSearches.set(workspace, [term, ...searchHistory().filter(previous => suggestionKey(previous) !== key)].slice(0,40));
  void api('search/history', {query:term, workspace}).catch(() => {});
}

function fileKeywords(tags) {
  if (Array.isArray(tags)) return tags;
  if (typeof tags === 'string') {
    try {
      const words = JSON.parse(tags);
      return Array.isArray(words) ? words : [];
    } catch {}
  }
  return [];
}

function buildSearchSuggestions(value) {
  const key = suggestionKey(value);
  const history = searchHistory();
  if (!value.trim()) return history.slice(0, 6).map(text => ({text, kind:'recent'}));
  const tagOnly = /^\s*[#＃]/.test(value);
  const weights = {recent:0, tag:1, keyword:2, file:3};
  const candidates = new Map();
  const add = (text, kind) => {
    if (typeof text !== 'string' || !text.trim()) return;
    const normalized = suggestionKey(text);
    const match = normalized.indexOf(key);
    if (!normalized || match < 0) return;
    const rank = (match ? 10 : 0) + weights[kind];
    const previous = candidates.get(normalized);
    if (!previous || previous.rank > rank) candidates.set(normalized, {text, kind, rank});
  };

  if (!tagOnly) history.forEach(text => add(text, 'recent'));
  const labels = new Set();
  const tagScope = fileScopeTags().length > 0;
  for (const file of state.files) {
    if (tagScope && !inFileTagScope(file)) continue;
    file.hashtags.forEach(tag => labels.add(tag));
    if (tagOnly) continue;
    add(file.name, 'file');
    fileKeywords(file.tags).forEach(word => add(word, 'keyword'));
  }
  for (const label of labels) ancestors(label).forEach(tag => add(tag, 'tag'));
  return [...candidates.values()].sort((a,b) => a.rank-b.rank || a.text.length-b.text.length).slice(0, 8);
}

function isLibrarySearchField(field) {
  return field?.form?.id === 'search-form' && field.name === 'query';
}

function hideSearchSuggestions() {
  const list = $('#search-suggestions');
  const input = $('#library-search');
  suggestions = [];
  highlightedSuggestion = -1;
  if (list) {
    list.hidden = true;
    list.textContent = '';
  }
  if (input) {
    input.setAttribute('aria-expanded', 'false');
    input.removeAttribute('aria-activedescendant');
  }
}

function showSearchSuggestions(input) {
  const list = $('#search-suggestions');
  suggestions = buildSearchSuggestions(input.value);
  highlightedSuggestion = -1;
  input.removeAttribute('aria-activedescendant');
  input.setAttribute('aria-expanded', String(suggestions.length > 0));
  list.innerHTML = suggestions.map(({text, kind}, index) =>
    '<li id="search-suggestion-'+index+'" role="option" aria-selected="false" data-suggestion-index="'+index+'">'
    + '<span class="suggestion-icon" aria-hidden="true">'+({recent:'↶', tag:'#', keyword:'⌕', file:'▤'}[kind])+'</span>'
    + '<span class="suggestion-text" title="'+esc(text)+'">'+esc(text)+'</span>'
    + '<span class="suggestion-kind">'+suggestionLabels[kind]+'</span></li>'
  ).join('');
  list.hidden = !suggestions.length;
}

function submitLibrarySearch(value, semantic = false) {
  hideSearchSuggestions();
  rememberLibrarySearch(value);
  return runLibrarySearch(value, semantic);
}

function applySearchSuggestion(index, input) {
  const suggestion = suggestions[index];
  if (!suggestion) return;
  input.value = suggestion.text;
  void submitLibrarySearch(suggestion.text);
}

document.addEventListener('focusin', event => {
  if (isLibrarySearchField(event.target)) showSearchSuggestions(event.target);
});
document.addEventListener('focusout', event => {
  if (isLibrarySearchField(event.target)) hideSearchSuggestions();
});
document.addEventListener('input', event => {
  if (isLibrarySearchField(event.target) && !event.isComposing) showSearchSuggestions(event.target);
});
document.addEventListener('compositionstart', event => {
  if (isLibrarySearchField(event.target)) hideSearchSuggestions();
});
document.addEventListener('compositionend', event => {
  if (isLibrarySearchField(event.target)) showSearchSuggestions(event.target);
});
document.addEventListener('pointerdown', event => {
  if (event.target.closest('[data-suggestion-index]')) event.preventDefault();
});
document.addEventListener('click', event => {
  const option = event.target.closest('[data-suggestion-index]');
  if (option) applySearchSuggestion(Number(option.dataset.suggestionIndex), $('#library-search'));
  else if (isLibrarySearchField(event.target) && $('#search-suggestions').hidden) showSearchSuggestions(event.target);
});
document.addEventListener('keydown', event => {
  const field = event.target;
  if (!isLibrarySearchField(field) || event.isComposing || event.keyCode === 229) return;
  const list = $('#search-suggestions');
  if (event.key === 'Escape' && !list.hidden) {
    event.preventDefault();
    hideSearchSuggestions();
  } else if (event.key === 'Enter' && !list.hidden && highlightedSuggestion >= 0) {
    event.preventDefault();
    applySearchSuggestion(highlightedSuggestion, field);
  } else if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
    if (list.hidden) showSearchSuggestions(field);
    if (!suggestions.length) return;
    event.preventDefault();
    const direction = event.key === 'ArrowDown' ? 1 : -1;
    highlightedSuggestion = highlightedSuggestion < 0
      ? (direction > 0 ? 0 : suggestions.length-1)
      : (highlightedSuggestion+direction+suggestions.length)%suggestions.length;
    const id = 'search-suggestion-'+highlightedSuggestion;
    field.setAttribute('aria-activedescendant', id);
    for (const option of list.children) option.setAttribute('aria-selected', String(option.id === id));
    document.getElementById(id).scrollIntoView({block:'nearest'});
  }
});

