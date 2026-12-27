const $=s=>document.querySelector(s), esc=v=>String(v??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));

let token=new URLSearchParams(location.hash.slice(1)).get('token')||sessionStorage.getItem('smartbox-token')||'';
if(location.hash)history.replaceState(null,'',location.pathname);
let state={files:[],hashtags:[],edges:[],events:[],feedback:[],stats:{}},view='files',focusTag='',query='',searchRows=null,sort='auto',selected=new Set(),poller,refreshing=false,toastTimer;
let workspace='', workspaceGeneration=0, workspaceImport='';
const content=$('#content'),date=n=>n?new Date(n*1000).toLocaleString('zh-CN',{month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit'}):'尚未使用';
const size=n=>n<1024?n+' B':n<1048576?(n/1024).toFixed(1)+' KB':(n/1048576).toFixed(1)+' MB';
const parseTags=s=>s.replace(/\s+#/g,',').split(/[,，;；\n]+/).map(t=>t.trim().replace(/^[#＃]+/,'')).filter(Boolean);
const find=id=>state.files.find(d=>d.id===id)
  ||state.files.find(d=>d.copies?.some(copy=>copy.id===id));
function toast(s){$('#toast').textContent=s;$('#toast').style.display='block';clearTimeout(toastTimer);toastTimer=setTimeout(()=>$('#toast').style.display='none',6000);}
async function api(path,data){const c=new AbortController(),timer=setTimeout(()=>c.abort(),/^(ask|search|test-ai|list-models)$/.test(path)?140000:path==='workflows'&&data?.action==='draft'?130000:10000);try{const r=await fetch('/api/'+path,{method:data===undefined?'GET':'POST',signal:c.signal,headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:data===undefined?undefined:JSON.stringify(data)}),v=await r.json();if(!r.ok)throw Error(v.error||'请求失败');return v;}catch(e){if(e.name==='AbortError')throw Error('响应超时，请稍后重试');throw e;}finally{clearTimeout(timer);}}
function ancestors(t){const out=new Set(),stack=[t];while(stack.length){const n=stack.pop();if(out.has(n))continue;out.add(n);state.edges.filter(e=>e[1]===n).forEach(e=>stack.push(e[0]));}return out;}
function hasTag(d,t){return !t||(t==='__untagged__'?!d.hashtags.length:d.hashtags.some(x=>[...ancestors(x)].some(a=>a.toLowerCase()===t.toLowerCase())));}
const tagTitle=t=>t==='__untagged__'?'未标注':t?'#'+t:'全部';
function localMatch(d,q){return !q||[d.name,d.summary,...d.hashtags,...(d.copies||[]).map(c=>c.path),...(d.sources||[]).map(s=>s.name+' '+s.locator)].join(' ').toLowerCase().includes(q.toLowerCase());}
function visibleRows(){
  const byId = new Map(state.files.map(file => [file.id, file]));
  const candidates = searchRows ? searchRows.map(id => byId.get(id)).filter(Boolean) : state.files;
  const rows = candidates.filter(file => inFileTagScope(file) && (searchRows || localMatch(file, query)));
  if (sort === 'name') rows.sort((a,b) => a.name.localeCompare(b.name,'zh'));
  if (sort === 'recent') rows.sort((a,b) => b.updated - a.updated);
  if (sort === 'rank') rows.sort((a,b) => (b.rank_score||0) - (a.rank_score||0) || b.updated - a.updated);
  if (sort === 'auto' && !query && !searchRows) {
    rows.sort((a,b) => (b.last_access||0) - (a.last_access||0) || b.updated - a.updated);
  }
  return rows;
}
function status(d){if(d.manual_choice)return d.manual_choice==='keep'?'手动保留':'手动排除';if(d.quality_state==='rejected')return'自动过滤';if(d.asset_kind)return d.ai_state==='local'?'本地筛选':d.ai_state==='ready'?'已理解':d.ai_state==='error'?'理解失败':'待理解';if(d.parse_state==='pending')return'等待读取';if(d.parse_state==='reading')return'读取中';if(d.parse_state==='error')return'读取失败';if(d.parse_state==='metadata')return'仅元数据';return d.state==='ready'?'已理解':d.state==='error'?'理解失败':'待理解';}
const title=(n,d,a='')=>`<div class="page-title"><div><h1>${esc(n)}</h1>${d?`<p class="muted">${esc(d)}</p>`:''}</div><div class="title-actions">${a}</div></div>`;
const chips=tags=>tags.length?tags.map(t=>`<button class="tag tag-chip" data-tag="${esc(t)}">#${esc(t)}</button>`).join(' '):'<button class="tag tag-chip" data-tag="__untagged__">未标注</button>';
const empty=(n='没有匹配项',d='')=>`<div class="empty"><div class="empty-icon">◈</div><h3>${esc(n)}</h3><p>${esc(d)}</p></div>`;
const importActions=()=>`${window.smartbox?'<button class="secondary" data-action="open-folder">打开文件夹</button>':''}<button class="primary" data-action="import">导入</button>`;
const expandedTagGroups = new Set();
function renderWorkspaceSwitcher(){
  const workspaces=state.workspaces||[];
  const tabs=$('#workspace-tabs');
  const names=workspaces.map(folder=>folder.name);
  const markup=['',...names].map(name=>`<button type="button" data-workspace="${esc(name)}" aria-pressed="false">${esc(name||'全部目录')}</button>`).join('');
  if(tabs._smartboxMarkup!==markup){tabs.innerHTML=markup;tabs._smartboxMarkup=markup;}
  document.querySelectorAll('#workspace-tabs [data-workspace]').forEach(button=>{
    button.setAttribute('aria-pressed',String(button.dataset.workspace===workspace));
  });
  const current=workspaces.find(folder=>folder.name===workspace);
  $('#workspace-bar').hidden=false;
  if($('#manage-dirs'))$('#manage-dirs').textContent=workspaces.length?'管理目录':'＋ 新建目录';
  $('#workspace-help').hidden=!window.smartbox||!current||(!current.configured&&!current.error);
  $('#workspace-warning').textContent=current?.error?'配置需检查':'';
}

function sidebar(){
  renderWorkspaceSwitcher();
  const scope=state.files;
  const counts=name=>scope.filter(row=>hasTag(row,name)).length;
  const active=name=>view==='files'?fileScopeTags().includes(name):focusTag===name;
  const groups=new Map();
  for(const tag of state.hashtags){
    const count=counts(tag.name);
    if(count)groups.set(tag.name,{count,children:[],parents:[]});
  }
  for(const [parent,child] of state.edges){
    if(!groups.has(parent)||!groups.has(child))continue;
    groups.get(parent).children.push(child);
    groups.get(child).parents.push(parent);
  }
  const tagButton=(name,count)=>`<button data-tag="${esc(name)}" draggable="${name!=='__untagged__'}" class="${active(name)?'chosen':''}"><span>${esc(name==='__untagged__'?'未标注':name)}</span><small>${count}</small></button>`;
  const draw=(name,trail)=>{
    if(trail.includes(name))return '';
    const group=groups.get(name);
    if(!group.children.length)return tagButton(name,group.count);
    const next=[...trail,name], key=JSON.stringify(next);
    return `<details class="tag-group" data-tag-group="${esc(key)}" ${expandedTagGroups.has(key)?'open':''}>
      <summary>${esc(name)} <small>${group.count}</small></summary>
      <div class="tag-children"><button data-tag="${esc(name)}" draggable="${name!=='__untagged__'}" class="${active(name)?'chosen':''}">全部${esc(name)}</button>${group.children.map(child=>draw(child,next)).join('')}</div></details>`;
  };
  const nav=$('#project-nav');
  const markup=[...groups].filter(([,group])=>!group.parents.length).map(([name])=>draw(name,[])).join('')
    +(counts('__untagged__')?tagButton('__untagged__',counts('__untagged__')):'');
  if(nav._smartboxMarkup!==markup){nav.innerHTML=markup;nav._smartboxMarkup=markup;}
  $('#nav-count').textContent=state.files.length;
  document.querySelectorAll('.sidebar [data-view]').forEach(button=>{const active=button.dataset.view===view;button.classList.toggle('active',active);if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');});
  $('#tag-options').innerHTML=state.hashtags.map(tag=>`<option value="${esc(tag.name)}"></option>`).join('');
}
document.addEventListener('toggle', event=>{
  const key=event.target.dataset?.tagGroup;
  if(key)event.target.open?expandedTagGroups.add(key):expandedTagGroups.delete(key);
},true);

function progress(){
  const p=state.processing||{};
  const pending=(p.read_pending||0)+(p.ai_pending||0)+(p.asset_pending||0)+(p.quality_pending||0);
  const line=$('#processing-status');
  line.textContent=pending?'正在处理 · '+pending+' 项':'';
  line.hidden=!pending;
  if(!disconnected)$('#watch-status').textContent=state.scan_error||'';
}

function fileRow(row) {
  const folder = row.path?.split('/').slice(0,-1).join(' / ');
  const excerpt = searchExcerpts.get(row.id);
  const id = esc(row.id);
  const open = window.smartbox ? '打开' : '下载';
  return `<tr data-file-row="${id}">
    <td class="file-select"><input type="checkbox" data-select="${id}" aria-label="选择 ${esc(row.name)}" ${selected.has(row.id)?'checked':''}></td>
    <td class="file-main">
      <div class="file-row-content">
        ${filePreviewMarkup(row)}
        <div class="file-row-text">
          <button class="file-title" title="${esc(row.name)}" data-detail="${id}" draggable="true" data-file-drag="${id}">
            ${row.pinned ? '<span class="pinned-mark" title="已置顶" aria-label="已置顶">★</span> ' : ''}${esc(row.name)}
          </button>
          ${row.short_summary ? `<p class="file-short-summary">${esc(row.short_summary)}</p>` : ''}
          ${excerpt ? `<small class="search-match">${esc(excerpt)}</small>` : ''}
          ${folder ? `<small class="file-location" title="${esc(row.path)}">${esc(folder)}</small>` : ''}
          ${row.copy_count > 1 ? `<details class="copies"><summary>${row.copy_count} 个相同副本</summary>${row.copies.map(copy=>`<small>${esc(copy.path)}</small>`).join('')}</details>` : ''}
        </div>
      </div>
    </td>
    <td class="tag-cell"><div class="row-tags">${chips(row.hashtags)}</div></td>
    <td class="file-actions">
      <div class="row-actions">
        <button class="row-open" ${window.smartbox?'data-open':'data-download'}="${id}">${open}</button>
        <button type="button" class="icon-button row-menu" data-file-menu="${id}" title="更多操作" aria-label="更多操作" aria-expanded="false">⋯</button>
      </div>
    </td>
  </tr>`;
}

function table(rows) {
  if (!rows.length) return empty(query || fileScopeTags().length ? '没有匹配文件' : '暂无文件');
  return `<div class="table-wrap file-table-wrap"><table class="file-table">
    <colgroup><col class="select-col"><col><col class="tags-col"><col class="actions-col"></colgroup>
    <thead><tr>
      <th scope="col"><input type="checkbox" id="select-visible" aria-label="全选当前列表" ${rows.every(row=>selected.has(row.id))?'checked':''}></th>
      <th scope="col">文件</th><th scope="col">标签</th><th scope="col">操作</th>
    </tr></thead>
    <tbody>${rows.map(fileRow).join('')}</tbody>
  </table></div>`;
}

const selectionBar=()=>selected.size?`<div class="selection-bar">
  <span>已选 <b>${selected.size}</b> 项</span>
  <div class="selection-actions"><button class="secondary" data-action="batch-tags">批量设置标签</button>
  <button class="primary" data-action="export-selected">打包所选</button>
  <button class="link" data-action="clear-selection">清除选择</button></div>
</div>`:'';

function renderFiles(){
  content.innerHTML=title('文件','',importActions())+`
    <div class="file-controls">
      <form id="search-form" class="searchbar">
        <div class="search-field">
          <span class="search-icon" aria-hidden="true"></span>
          <input id="library-search" name="query" role="combobox" autocomplete="off" aria-autocomplete="list" aria-controls="search-suggestions" aria-expanded="false" aria-label="搜索文件名称、标签或内容" value="${esc(query)}" maxlength="1000" placeholder="搜索文件名称、标签或内容">
          <button type="button" class="icon-button clear-search" aria-label="清空搜索" title="清空搜索" data-action="clear-search" ${query?'':'hidden'}>×</button>
          <ul id="search-suggestions" class="search-suggestions" role="listbox" aria-label="搜索建议" hidden></ul>
        </div>
        <div class="search-actions">
          <button class="primary">本地查找</button>
          <button type="button" class="secondary" data-action="semantic-search">智能搜索</button>
        </div>
      </form>
      <div id="file-tag-controls"></div>
    </div>
    <section class="file-results" aria-label="文件列表">
      <div class="file-toolbar">
        <div class="results-status"><strong id="file-result-count"></strong><span id="search-mode" class="muted" role="status"></span></div>
        <div class="result-actions">
          <select id="sort-files" aria-label="排序"><option value="auto">最近打开优先</option><option value="relevance">相关性优先</option><option value="rank">常用优先</option><option value="recent">最近更新</option><option value="name">名称排序</option></select>
          <button class="secondary" data-action="export-view">打包当前范围</button>
        </div>
      </div>
      <div id="selection-bar"></div><div id="file-list"></div>
    </section>`;
  $('#sort-files').value=sort;
  listMarkup='';
  refreshLibraryList();
  updateSearchStatus();
}

function renderTags(){content.innerHTML=title('标签管理',workspace?'当前工作区 · '+workspace+'。标签名称和层级在全库共享。':'')+`<div class="panel"><form id="create-tag-form" class="inline-form"><input name="name" placeholder="新标签，例如 RoboCup" required maxlength="40"><input name="parents" placeholder="上级标签，多个用逗号分隔" list="tag-options"><button class="primary">创建</button></form></div><div class="table-wrap"><table><thead><tr><th>Hashtag</th><th>上级</th><th>内容（含下级）</th><th>管理</th></tr></thead><tbody>${state.hashtags.map(t=>`<tr><td><button class="link" data-tag="${esc(t.name)}">#${esc(t.name)}</button></td><td>${t.parents.map(p=>'#'+esc(p)).join('、')||'顶层'}</td><td>${t.count}</td><td><button class="link" data-tag-recommend="${esc(t.name)}">推荐文件</button><button class="link" data-tag-parents="${esc(t.name)}">设置上级</button><button class="link" data-tag-rename="${esc(t.name)}">重命名 / 合并</button><button class="link danger-text" data-tag-delete="${esc(t.name)}">删除</button></td></tr>`).join('')}</tbody></table></div>`;}
function renderAssistant(){renderSmartBoxAssistant();}
function shortcutSettings(){
  return window.smartbox?.getShortcut ? `<form id="shortcut-form" class="panel settings-width">
    <h2>${settingsIcon("keys")}全局快捷键</h2>
    <label for="window-shortcut">唤出主界面</label>
    <div class="field-row">
      <input id="window-shortcut" name="shortcut" required maxlength="64" spellcheck="false" placeholder="Ctrl+Shift+Alt+B">
      <button class="secondary">保存快捷键</button>
    </div>
    <p class="muted" id="shortcut-status" role="status">用 + 连接按键，例如 Ctrl+Shift+Alt+B。</p>
  </form>` : '';
}

function showShortcut(form, result){
  if(result.systemShortcut){
    form.querySelector('.muted').textContent='请在系统的「键盘」设置中为命令 smartbox 添加自定义快捷键。';
    form.querySelector('label').hidden=true;
    form.elements.shortcut.parentElement.hidden=true;
    return;
  }
  form.elements.shortcut.value=result.shortcut;
  form.querySelector('#shortcut-status').textContent=result.active
    ? '已启用，后台运行时可用。'
    : '快捷键当前不可用，请输入其他组合。';
}

async function loadShortcut(){
  const form=$('#shortcut-form');
  if(!form)return;
  try{
    const result=await window.smartbox.getShortcut();
    if(form.isConnected)showShortcut(form,result);
  }catch{
    if(form.isConnected)form.querySelector('#shortcut-status').textContent='无法读取快捷键。';
  }
}

document.addEventListener('submit',async event=>{
  const form=event.target;
  if(form.id!=='shortcut-form')return;
  event.preventDefault();
  const button=form.querySelector('button');
  const status=form.querySelector('#shortcut-status');
  button.disabled=true;
  try{
    showShortcut(form,await window.smartbox.setShortcut(form.elements.shortcut.value));
    toast('快捷键已保存');
  }catch(error){
    status.textContent=error.message.replace(/^Error invoking remote method '[^']+': Error: /,'');
  }finally{
    button.disabled=false;
  }
});

async function renderSettings() {
  content.innerHTML=title('设置与连接','')+'<div class="panel">正在读取设置…</div>';
  try {
    const s=await api('settings');
    if(view!=='settings')return;
    content.innerHTML=`<div class="settings-layout">
      <form id="settings-form">
        ${title('设置与连接','','<span class="muted" id="settings-dirty" role="status"></span><button class="primary">保存设置</button>')}
        <section class="panel vault-panel">
          <div class="settings-heading">
            <h2>${settingsIcon('folder')}资料文件夹</h2>
            <button type="button" class="link" data-directories>管理目录</button>
          </div>
          <div class="vault-options">
            <div class="field-row">
              <input aria-label="本地路径" name="vault" value="${esc(s.vault)}" title="${esc(s.vault)}" required>
              <button type="button" class="secondary" data-action="choose-folder">选择文件夹</button>
            </div>
            <div class="intake-option">
              ${settingToggle('documents_intake',s.documents_intake,'自动整理「文档」顶层文件')}
              <p class="muted">用途明确的文件会移入对应的 SmartBox 目录。</p>
            </div>
          </div>
        </section>
        ${providerFields(s)}
      </form>
      <div class="settings-tools">
        ${shortcutSettings()}
        <section class="panel index-tools">
          <div class="settings-heading"><h2>${settingsIcon('index')}索引维护</h2><span class="muted">${esc(workspace||'全部目录')}</span></div>
          <form id="reprocess-form">
            <div class="manual-options">
              <label class="switch-label"><input type="radio" name="manual" value="preserve" checked>保留手动标签</label>
              <label class="switch-label"><input type="radio" name="manual" value="ignore">覆盖手动标签</label>
            </div>
            <div class="field-row">
              <button class="primary">重新理解文件</button>
              <button type="button" class="secondary" data-action="scan">立即扫描</button>
            </div>
          </form>
        </section>
      </div>
    </div>`;
    $('#settings-form').addEventListener('input',()=>{
      $('#settings-dirty').textContent='有未保存的更改';
    });
    void loadShortcut();
  }catch(e){
    if(view==='settings')content.innerHTML='<div class="notice">'+esc(e.message)+' <button data-view="settings">重新读取</button></div>';
  }
}
function renderActivity(){content.innerHTML=title('动态与偏好',workspace?'当前工作区 · '+workspace:'')+`<div class="panel"><h2>最近动态</h2>${state.events.map(e=>`<div class="event"><time>${date(e.at)}</time><div><span class="tag">${esc(e.kind)}</span>${esc(e.path)}<small>${esc(e.detail)}</small></div></div>`).join('')||empty('还没有动态')}</div><div class="panel"><h2>人工偏好</h2>${state.feedback.map(f=>`<div class="event"><time>${date(f.at)}</time><div>${esc(f.note||'调整虚拟信息')}<small>${esc(f.project)}</small></div></div>`).join('')||'<p class="muted">编辑文件时可补充偏好。</p>'}</div>`;}
function render(){sidebar();progress();if((view==='files'))renderFiles();if(view==='workflows')renderWorkflows();if(view==='tags')renderTags();if(view==='assistant')renderAssistant();if(view==='settings')renderSettings();if(view==='activity')renderActivity();}
let disconnected=false;
async function refresh(first=false, redraw=false, force=false){
  const generation=workspaceGeneration, folder=workspace;
  if(refreshing?.generation===generation&&!force)return;
  const request={generation};
  refreshing=request;
  try{
    if(!token||disconnected){
      const auth=await fetch('/api/bootstrap',{cache:'no-store',signal:AbortSignal.timeout(5000)});
      if(!auth.ok)throw Error('本地服务尚未就绪');
      token=(await auth.json()).token;
      sessionStorage.setItem('smartbox-token',token);
    }
    const data=await api('state'+(folder?'?workspace='+encodeURIComponent(folder):''));
    if(refreshing!==request||generation!==workspaceGeneration)return;
    if(data.setup){disconnected=false;promptSetup(data);return;}
    if(typeof setupDialog!=='undefined'&&setupDialog?.open)setupDialog.close();
    if(folder&&!data.workspace){
      workspace='';
      selected.clear();
      resetLibrarySearch();
      redraw=true;
    }
    if(disconnected&&(!state.files.length||$('#connection-error')))redraw=true;
    disconnected=false;
    state=data;
    selected=new Set([...selected].filter(id=>find(id)));
    sidebar();progress();
    if(first||redraw||view==='activity'||((view==='files')&&!$('#file-list')))render();
    else if(view==='workflows')renderWorkflows(true);
    else if((view==='files')){refreshLibraryList();updateSearchStatus();}
  }catch(e){
    if(refreshing!==request||generation!==workspaceGeneration)return;
    disconnected=true;
    $('#watch-status').innerHTML='正在恢复本机连接… <button class="link" id="reconnect">立即重连</button>';
    if(first||redraw)connectionError(e.message);
  }finally{if(refreshing===request)refreshing=false;}
}

function switchWorkspace(folder){
  if(folder===workspace)return;
  workspace=folder;
  workspaceGeneration++;
  selected.clear();
  focusTag='';
  fileTags=[];
  fileTagMatch='all';
  assistantDraft.hashtag='';
  resetLibrarySearch();
  renderWorkspaceSwitcher();
  content.innerHTML='<div class="panel" role="status">正在读取工作区…</div>';
  refresh(false,true);
}

$('#workspace-tabs').addEventListener('click',event=>{
  const button=event.target.closest('[data-workspace]');
  if(button)switchWorkspace(button.dataset.workspace);
});
$('#workspace-help').addEventListener('click',async()=>{
  const folder=workspace;
  if(!folder)return;
  try{
    const info=await api('workspace?workspace='+encodeURIComponent(folder));
    if(folder!==workspace)return;
    $('#workspace-title').textContent=info.name;
    $('#workspace-config-status').textContent=info.error||info.description||'配置位于此工作区的 README 目录';
    $('#workspace-readme').textContent=info.readme||'暂无目录说明';
    $('#workspace-dialog').showModal();
  }catch(e){toast(e.message);}
});

let tagRecommendation=null;
async function showTagRecommendations(name, folder=workspace){
  const dialog=$('#tag-recommend-dialog'), box=$('#tag-recommend-files');
  const status=$('#tag-recommend-status');
  const apply=$('#tag-recommend-apply');
  const request={name,folder};
  tagRecommendation=request;
  $('#tag-recommend-title').textContent='推荐加入 #'+name;
  $('#tag-recommend-widen').hidden=!folder;
  apply.disabled=true;
  box.innerHTML='';
  status.textContent='正在本地查找 · '+(folder||'全部目录');
  if(!dialog.open)dialog.showModal();
  try{
    const result=await api('hashtags/recommend',{name,workspace:folder});
    if(tagRecommendation!==request||!dialog.open)return;
    request.name=result.tag;
    status.textContent=result.files.length?(folder||'全部目录')+' · '+result.files.length+' 个候选':'当前范围没有找到其他相关文件';
    box.innerHTML=result.files.map(row=>`<label class="tag-recommend-row"><input type="checkbox" value="${esc(row.id)}"><span><strong>${esc(row.name)}</strong><small>${esc(row.path)}</small><small>${esc(row.evidence)}</small></span></label>`).join('');
  }catch(e){if(tagRecommendation===request)status.textContent=e.message;}
}

$('#tag-recommend-files').addEventListener('change',()=>{
  $('#tag-recommend-apply').disabled=!$('#tag-recommend-files').querySelector('input:checked');
});
$('#tag-recommend-widen').addEventListener('click',()=>{
  if(tagRecommendation)showTagRecommendations(tagRecommendation.name,'');
});
$('#tag-recommend-apply').addEventListener('click',async()=>{
  const ids=[...$('#tag-recommend-files').querySelectorAll('input:checked')].map(input=>input.value);
  if(!tagRecommendation||!ids.length)return;
  const button=$('#tag-recommend-apply');
  button.disabled=true;
  try{
    await api('metadata',{ids,hashtags:[tagRecommendation.name],mode:'add'});
    $('#tag-recommend-dialog').close();
    await refresh(false,true,true);
    toast('已为 '+ids.length+' 份文件添加标签');
  }catch(e){toast(e.message);button.disabled=false;}
});
function openEditor(id){const d=find(id);if(!d)return;const f=$('#metadata-form');f.elements.id.value=id;f.elements.display_name.value=d.display_name||'';f.elements.display_name.placeholder=d.name;f.elements.hashtags.value=d.hashtags.join(', ');f.elements.pinned.checked=!!d.pinned;f.elements.importance.value=d.importance||0;f.elements.note.value='';$('#metadata-original').textContent=d.asset_kind?'素材显示名称用于导出；来源与缓存保持关联':'原文件：'+d.path+' · '+d.copy_count+' 个相同内容位置';$('#metadata-dialog').showModal();}
function bundleHTML(d){
  if(!d.understanding?.members)return '';
  return '<h3>压缩包成员</h3>'+d.understanding.members.map(m=>{
    const ref=state.files.find(f=>f.hash===m.hash);
    return `<details class="bundle-entry"><summary>${esc(m.name)} · ${esc(m.kind)} · ${esc(m.status)}</summary>
      <p>${esc(m.summary)}</p>${ref?`<button class="source" data-detail="${esc(ref.id)}">查看同内容文件 · ${esc(ref.name)}</button>`:''}</details>`;
  }).join('');
}
async function openDetail(id){const d=find(id);if(!d)return;let preview='';if(d.asset_kind==='image')preview=`<img class="asset-preview" data-asset-image="${d.id}" alt="${esc(d.name)}">`;if(d.asset_kind==='table')preview=`<pre class="table-preview" id="table-preview">正在读取表格…</pre>`;$('#detail-body').innerHTML=`<h2>${esc(d.name)}</h2><p>${chips(d.hashtags)}</p><p class="muted">${status(d)} · ${size(d.size)} · 使用 ${d.access_count||0} 次</p>${preview}<p class="muted">${esc(d.quality_reason||'')}</p><div class="detail-summary">${esc(d.summary||d.error||'尚无内容摘要。')}</div>${bundleHTML(d)}${d.understanding?.type&&!d.understanding.members?`<h3>${esc(d.understanding.type)}</h3><dl>${Object.entries(d.understanding.fields||{}).map(([field,item])=>`<dt>${esc(field)}</dt><dd title="${esc(item.quote)}">${esc(item.value)}${item.review ? ` <small>${esc([item.location,item.review].filter(Boolean).join(" · "))}</small>` : ""}</dd>`).join('')}</dl>`:''}${d.understanding?.visual?`<h3>图表与页面 · ${esc(d.understanding.visual.location)}</h3><div class="detail-summary">${esc(d.understanding.visual.description)}</div>`:''}${d.presentation_source?`<p><button class="source" data-detail="${esc(d.presentation_source.id)}">对应课件 · ${esc(d.presentation_source.name)}</button></p>`:''}<h3>${d.asset_kind?'来源与位置':'原始位置（均保留）'}</h3>${d.asset_kind?(d.sources||[]).map(s=>`<button class="source" data-detail="${s.file_id}">${esc(s.name)} · ${esc(s.locator)}</button>`).join(''):(d.copies||[]).map(c=>`<p class="source-path">${esc(c.path)}</p>`).join('')}<div class="actions">${d.asset_kind?`<button class="secondary" data-material-choice="${d.quality_state==='rejected'?'keep':'exclude'}" data-id="${d.id}">${d.quality_state==='rejected'?'恢复并记住':'排除并记住'}</button>`:''}<button class="secondary" data-edit="${d.id}">编辑名称 / 标签</button><button class="primary" ${window.smartbox?'data-open':'data-download'}="${d.id}">${window.smartbox?'打开':'下载'}</button></div>`;if(!$('#detail-dialog').open)$('#detail-dialog').showModal();try{await api('access',{id});if(d.asset_kind==='table'){const info=await api('material/info?id='+encodeURIComponent(id));if($('#table-preview'))$('#table-preview').textContent=info.text;}if(preview&&d.asset_kind==='image'){const previewRoute=/\.(jp2|jpx|tiff?)$/i.test(d.name)?'thumbnail':'file';const r=await fetch('/api/material/'+previewRoute+'?id='+encodeURIComponent(id),{headers:{Authorization:'Bearer '+token}});if(r.ok){const url=URL.createObjectURL(await r.blob());const image=$('[data-asset-image]');if(image){image.src=url;image.onload=()=>URL.revokeObjectURL(url);}}}}catch(e){toast(e.message);}}
function openTagDialog(action,name){const f=$('#tag-form'),t=state.hashtags.find(t=>t.name===name);f.elements.action.value=action;f.elements.name.value=name;f.elements.target.value='';f.elements.parents.value=t?.parents.join(', ')||'';$('#tag-dialog-title').textContent=action==='delete'?'删除 #'+name:action==='parents'?'设置 #'+name+' 的上级':'重命名 / 合并 #'+name;$('#tag-target-field').hidden=action!=='rename';$('#tag-parents-field').hidden=action!=='parents';$('#tag-delete-note').hidden=action!=='delete';$('#tag-dialog').showModal();}
async function exportZip(ids){
  if(!ids.length)throw Error('请选择需要打包的内容');
  const label=view==='files'?fileScopeLabel():focusTag?tagTitle(focusTag):'所选材料';
  const options={label:workspace?workspace+' '+label:label};
  const files=ids.filter(id=>!id.startsWith('asset:'));
  const assets=ids.filter(id=>id.startsWith('asset:'));
  if(files.length)options.ids=files;
  if(assets.length)options.asset_ids=assets;
  const visible=visibleRows().map(row=>row.id);
  const confirmed=await previewZipExport(options,visible);
  if(!confirmed)return;
  if(window.smartbox){
    const result=await window.smartbox.exportZip(confirmed);
    if(!result.canceled)toast(`已打包 ${result.count} 项：${result.path}`);
    return;
  }
  const response=await fetch('/api/export',{method:'POST',
    headers:{Authorization:'Bearer '+token,'Content-Type':'application/json'},body:JSON.stringify(confirmed)});
  if(!response.ok)throw Error((await response.json()).error);
  const url=URL.createObjectURL(await response.blob()),link=document.createElement('a');
  link.href=url;
  link.download='SmartBox.zip';
  link.click();
  setTimeout(()=>URL.revokeObjectURL(url),60000);
}

async function download(id){
  const {data,file}=await api('files/download?id='+encodeURIComponent(id));
  const url=URL.createObjectURL(new Blob([Uint8Array.from(atob(data),c=>c.charCodeAt(0))]));
  const anchor=document.createElement('a');
  anchor.href=url;
  anchor.download=file.display_name||file.path.split('/').pop();
  anchor.click();
  setTimeout(()=>URL.revokeObjectURL(url),10000);
  await api('access',{id});
}
function importFiles(){let input=$('#file-input');if(!input){input=document.createElement('input');input.id='file-input';input.type='file';input.multiple=true;document.body.append(input);input.onchange=async()=>{const folder=workspaceImport;for(const file of input.files){try{if(file.size>40*1024*1024)throw Error('单个导入文件上限 40 MB');const bytes=new Uint8Array(await file.arrayBuffer());let binary='';for(let i=0;i<bytes.length;i+=32768)binary+=String.fromCharCode(...bytes.subarray(i,i+32768));await api('files/import',{path:folder?folder+'/'+file.name:file.name,data:btoa(binary)});}catch(e){toast(file.name+'：'+e.message);}}input.value='';await refresh();render();};}workspaceImport=workspace;input.click();}
document.addEventListener('click',async e=>{const b=e.target.closest('button,[data-detail]');if(!b)return;if(b.dataset.view){view=b.dataset.view;selected.clear();focusTag='';if(view==='files'){fileTags=[];fileTagMatch='all';}resetLibrarySearch();render();window.scrollTo(0,0);return;}const t=b.dataset.tag;if(t!==undefined){
  $('#detail-dialog').close();
  if(view==='files'){toggleFileTag(t);return;}
  selected.clear();
  resetLibrarySearch();
  view='files';focusTag='';fileTags=[t];fileTagMatch='all';
  render();
  return;
}if(b.dataset.detail){await openDetail(b.dataset.detail);return;}if(b.dataset.edit){$('#detail-dialog').close();openEditor(b.dataset.edit);return;}if(b.dataset.close){$('#'+b.dataset.close).close();return;}if(b.dataset.tagRecommend){await showTagRecommendations(b.dataset.tagRecommend);return;}if(b.dataset.tagDelete){openTagDialog('delete',b.dataset.tagDelete);return;}if(b.dataset.tagRename){openTagDialog('rename',b.dataset.tagRename);return;}if(b.dataset.tagParents){openTagDialog('parents',b.dataset.tagParents);return;}if(!b.dataset.action&&!b.dataset.pin&&!b.dataset.open&&!b.dataset.download)return;b.disabled=true;try{if(b.dataset.pin){const d=find(b.dataset.pin);await api('metadata',{ids:[d.id],pinned:!d.pinned});await refresh();render();}if(b.dataset.open){const result=await window.smartbox.openSource(b.dataset.open);if(result)throw Error(result);}if(b.dataset.download)await download(b.dataset.download);switch(b.dataset.action){case'open-folder':{const r=await window.smartbox.openVault(workspace);if(r)throw Error(r);break;}case'import':importFiles();break;case'clear-search':{resetLibrarySearch();renderFiles();const field=$('#library-search');field.focus();showSearchSuggestions(field);break;}case'semantic-search':await submitLibrarySearch($('#search-form').elements.query.value,true);break;case'clear-selection':selected.clear();render();break;case'batch-tags':$('#batch-count').textContent='对 '+selected.size+' 项设置标签';$('#batch-dialog').showModal();break;case'export-selected':await exportZip([...selected]);break;case'export-view':await exportZip(visibleRows().map(d=>d.id));break;case'choose-folder':{if(!window.smartbox)throw Error('请在电脑端选择文件夹，或输入路径');const p=await window.smartbox.chooseVault();if(p){const field=$('[name=vault]');field.value=p;field.title=p;field.dispatchEvent(new Event('input',{bubbles:true}));}break;}case'list-models':await listProviderModels(b);break;case'test-small':case'test-ai':await testProviderConnection(b);break;case'retry':await api('retry',{});toast('已加入重试队列');break;case'scan':await api('scan',{});await refresh();toast(state.scan_error||'扫描完成');break;case'copy-answer':await navigator.clipboard.writeText(lastAnswer);toast('已复制');break;case'reset-name':$('#metadata-form').elements.display_name.value='';break;}}catch(e){toast(e.message);}finally{b.disabled=false;}});
document.addEventListener('change',e=>{const el=e.target;if(el.dataset.select){el.checked?selected.add(el.dataset.select):selected.delete(el.dataset.select);$('#selection-bar').innerHTML=selectionBar();}if(el.id==='select-visible'){visibleRows().forEach(d=>el.checked?selected.add(d.id):selected.delete(d.id));refreshLibraryList();}if(el.id==='sort-files'){sort=el.value;refreshLibraryList();}});
document.addEventListener('submit',async e=>{const f=e.target,formId=f.getAttribute('id');if(!['search-form','metadata-form','batch-form','tag-form','create-tag-form','settings-form'].includes(formId))return;e.preventDefault();const button=f.querySelector('.primary');if(button)button.disabled=true;try{const d=Object.fromEntries(new FormData(f));if(formId==='search-form'){await submitLibrarySearch(d.query);return;}if(formId==='metadata-form'){const labels=parseTags(d.hashtags),previous=find(d.id)?.hashtags||[];const added=labels.find(label=>!previous.some(tag=>tag.toLowerCase()===label.toLowerCase()));await api('metadata',{ids:[d.id],display_name:d.display_name,hashtags:labels,pinned:f.elements.pinned.checked,importance:Number(d.importance),note:d.note});$('#metadata-dialog').close();await refresh(false,true,true);toast('虚拟信息已保存');if(added)await showTagRecommendations(added);}if(formId==='batch-form'){const labels=parseTags(d.hashtags);await api('metadata',{ids:[...selected],hashtags:labels,mode:d.mode,note:d.note});$('#batch-dialog').close();await refresh(false,true,true);if(d.mode!=='remove'&&labels.length)await showTagRecommendations(labels[0]);}if(formId==='tag-form'){await api('hashtags',{action:d.action,name:d.name,workspace,...(d.action==='rename'?{target:d.target}:{}),...(d.action==='parents'?{parents:parseTags(d.parents)}:{})});$('#tag-dialog').close();await refresh();render();}if(formId==='create-tag-form'){await api('hashtags',{action:'create',name:d.name,workspace,parents:parseTags(d.parents)});await refresh(false,true,true);await showTagRecommendations(d.name);}if(formId==='settings-form'){d.ai_enabled=f.elements.ai_enabled.checked;d.myllm_enabled=f.elements.myllm_enabled.checked;d.documents_intake=f.elements.documents_intake.checked;if(!d.api_key?.trim())delete d.api_key;if(!d.myllm_api_key?.trim())delete d.myllm_api_key;
if(!confirmVault(f.elements.vault.defaultValue,d.vault))return;
d.confirm_switch=true;
const onboarding=!f.elements.base_url.defaultValue;
await api('settings',d);toast('设置已保存');workspace='';selected.clear();resetLibrarySearch();if(onboarding)view='files';await refresh(false,true,true);if(!onboarding)await renderSettings();}}catch(e){toast(e.message);}finally{if(button)button.disabled=false;}});
document.addEventListener('submit',async event=>{
  const form=event.target;
  if(form.id!=='reprocess-form')return;
  event.preventDefault();
  const preserve_manual=form.elements.manual.value==='preserve';
  if(!preserve_manual&&!window.confirm('将清除该范围内文件的手动标签并重新归类。确定继续吗？'))return;
  const button=form.querySelector('.primary');
  button.disabled=true;
  try{
    const {queued}=await api('files/reprocess',{workspace,preserve_manual});
    await refresh(false,false,true);
    toast('已加入重新理解队列 · '+queued+' 个文件');
  }catch(error){
    toast(error.message);
  }finally{
    button.disabled=false;
  }
});
function connectionError(message){content.innerHTML='<div class="notice" id="connection-error">'+esc(message)+'</div>';}
function beginPolling(){if(!poller)poller=setInterval(()=>refresh(),5000);}
async function reconnect(){
  if(disconnected)await window.smartbox?.recoverService?.().catch(()=>{});
  return refresh(false,false,true);
}
document.addEventListener('click',e=>{if(e.target.id==='reconnect')reconnect();});
document.addEventListener('visibilitychange',()=>{if(!document.hidden)reconnect();});
if(window.addEventListener)window.addEventListener('focus',()=>{if(disconnected)reconnect();});
async function start(){beginPolling();await refresh(true);}
start();
