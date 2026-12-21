const groupingTag = '[data-filter-tag],#project-nav [data-tag]';
let fileDrag = null;
let fileDropTarget;
let fileMenu;

function tagFrom(element) {
  const node = element.closest(groupingTag);
  const name = node?.dataset.filterTag ?? node?.dataset.tag;
  return name === '__untagged__' ? '' : name;
}

async function addTagToFiles(tag, ids) {
  if (!tag || !ids.length) return;
  const folder = workspace;
  try {
    await api('metadata', {ids, hashtags: [tag], mode: 'add'});
    await refresh(false, false, true);
    if (folder === workspace && view === 'files' && query) await runLibrarySearch(query);
    toast('已添加 #' + tag);
  } catch (error) {
    toast(error.message);
  }
}

function highlightFileDrop(target) {
  if (fileDropTarget === target) return;
  fileDropTarget?.classList.remove('file-drop-target');
  fileDropTarget = target;
  target?.classList.add('file-drop-target');
}

function fileDropFor(element) {
  if (!fileDrag) return null;
  if (fileDrag.tag) return element.closest('[data-file-row]');
  return tagFrom(element) ? element.closest(groupingTag) : null;
}

document.addEventListener('dragstart', event => {
  if (view !== 'files') return;
  const file = event.target.closest('[data-file-drag]')?.dataset.fileDrag;
  const tag = tagFrom(event.target);
  if (!tag && !file) return;
  dismissFileMenu();
  fileDrag = tag ? {tag} : {ids: selected.has(file) ? [...selected] : [file]};
  event.dataTransfer.setData('application/x-smartbox-grouping', '');
  event.dataTransfer.effectAllowed = 'copy';
});

document.addEventListener('dragover', event => {
  if (!fileDrag) return;
  const target = fileDropFor(event.target);
  highlightFileDrop(target);
  if (!target) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = 'copy';
});

document.addEventListener('drop', event => {
  const target = fileDropFor(event.target);
  if (!target) return;
  event.preventDefault();
  const {tag, ids} = fileDrag;
  fileDrag = null;
  highlightFileDrop(null);
  void addTagToFiles(tag || tagFrom(target), ids || [target.dataset.fileRow]);
});

document.addEventListener('dragend', () => {
  fileDrag = null;
  highlightFileDrop(null);
});

function dismissFileMenu(restoreFocus = false) {
  if (!fileMenu) return;
  if (restoreFocus) fileMenu.returnFocus?.focus();
  fileMenu.trigger?.setAttribute('aria-expanded', 'false');
  fileMenu.remove();
  fileMenu = null;
}

function openFileActions(event, trigger = null) {
  if (view !== 'files') return;
  const file = event.target.closest('[data-file-row]');
  const tag = tagFrom(event.target);
  if (!file && !tag) return;
  event.preventDefault();
  dismissFileMenu();
  const menu = document.createElement('div');
  menu.className = 'file-context-menu';
  menu.setAttribute('role', 'group');
  menu.setAttribute('aria-label', file ? '文件操作' : '标签操作');
  const add = (label, action, disabled = false) => {
    const button = document.createElement('button');
    button.type = 'button';
    button.textContent = label;
    button.disabled = disabled;
    button.onclick = () => {dismissFileMenu(); action();};
    menu.append(button);
  };
  if (file) {
    const id = file.dataset.fileRow;
    add(window.smartbox ? '打开文件' : '下载文件', () => file.querySelector('[data-open],[data-download]').click());
    add('编辑名称 / 标签', () => openEditor(id));
    add(find(id)?.pinned ? '取消置顶' : '置顶', async () => {
      try {
        await api('metadata', {ids:[id], pinned:!find(id)?.pinned});
        await refresh(false,false,true);
      } catch (error) {toast(error.message);}
    });
  } else {
    add('切换标签筛选', () => toggleFileTag(tag));
    add('把标签添加到所选文件', () => void addTagToFiles(tag, [...selected]), !selected.size);
  }
  menu.returnFocus = event.target.closest('button') || file?.querySelector('[data-file-drag]');
  document.body.append(menu);
  fileMenu = menu;
  if (trigger) {
    menu.trigger = trigger;
    trigger.setAttribute('aria-expanded', 'true');
  }
  const origin = menu.returnFocus?.getBoundingClientRect();
  menu.style.left = Math.max(4, Math.min((trigger ? origin?.right - menu.offsetWidth : event.clientX) || origin?.left || 4, innerWidth - menu.offsetWidth - 4)) + 'px';
  menu.style.top = Math.max(4, Math.min((trigger ? origin?.bottom + 4 : event.clientY) || origin?.bottom || 4, innerHeight - menu.offsetHeight - 4)) + 'px';
  menu.querySelector('button')?.focus({preventScroll:true});
}
document.addEventListener('contextmenu', event => openFileActions(event));
document.addEventListener('click', event => {
  const button = event.target.closest('[data-file-menu]');
  if (button) openFileActions(event,button);
});

document.addEventListener('pointerdown', event => {
  if (fileMenu && !fileMenu.contains(event.target)) dismissFileMenu();
});
document.addEventListener('keydown', event => {
  if (event.key === 'Escape' && fileMenu) dismissFileMenu(true);
});
window.addEventListener('blur', () => dismissFileMenu());
document.addEventListener('scroll', () => dismissFileMenu(), true);

