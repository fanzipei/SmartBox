const flowTemplates = [
  {name:'专利列表',tag:'专利',fields:['专利名称','专利号','发明人','专利类型','申请日','授权日']},
  {name:'获奖证书',tag:'获奖证书',fields:['奖项名称','获奖人','等级','颁发单位','日期','证书编号']},
  {name:'自定义',tag:'',fields:[]}
];
let flowItems=[], flowId='', flowRequest=0, flowSnapshot='';
const flowApi=(action,data={})=>api('workflows',{action,workspace,...data});
const flowButton=(key,label,style='secondary')=>`<button type="button" class="${style}" data-flow="${key}">${esc(label)}</button>`;
const flowTemplatesBar=()=>flowTemplates.map((t,i)=>flowButton('new'+i,t.name,i?'secondary':'primary')).join('');
const currentFlow=()=>flowItems.find(f=>f.id===flowId);

async function renderWorkflows(quiet=false){
  const request=++flowRequest, scope=workspace;
  try {
    const {items}=await flowApi('list');
    if(request!==flowRequest||view!=='workflows'||scope!==workspace)return;
    const snapshot=JSON.stringify(items);
    if(quiet&&snapshot===flowSnapshot&&$('#workflow-page'))return;
    flowSnapshot=snapshot;
    flowItems=items;
    if(!currentFlow())flowId=items[0]?.id||'';
    const f=currentFlow();
    const top=$('.flow-table')?.scrollTop||0;
    const searching=document.activeElement?.id==='flow-search';
    const left=$('.flow-table')?.scrollLeft||0;
    content.innerHTML=title('工作流','',flowButton('draft','用一句话创建')+(f?flowButton('new','＋ 新建工作流','primary'):''))+
      `<section id="workflow-page">${f?flowTable(f):`<div class="panel flow-start">
        <h2>新文件入库时，自动整理信息</h2>
        <p class="muted">选择模板或自定义字段，生成可核对、可导出的信息表。</p>
        <div class="flow-bar">${flowTemplatesBar()}</div></div>`}</section>`;
    if($('.flow-table')){
      filterResults();
      $('.flow-table').scrollLeft=left;
      $('.flow-table').scrollTop=top;
      if(searching)$('#flow-search').focus();
    }
  } catch(e){if(view==='workflows'&&!quiet)toast(e.message);}
}

const needsReview=r=>!r.pending&&(r.error||Object.values(r.checks||{}).some(c=>['建议核对','推断待核对','存在冲突','未提取','自动纠错'].includes(c))||Object.values(r.values).some(v=>!v));
const isEdited=r=>Object.keys(r.manual||{}).length>0;
const isLearned=r=>Object.values(r.checks||{}).includes('自动纠错');
const fChecked=r=>!r.pending&&Object.keys(r.checks||{}).length>0&&Object.values(r.checks).every(v=>v==='已确认');
const resultFilters=[['全部',()=>true],['待核对',needsReview],['已确认',r=>fChecked(r)],['手动修改',isEdited],['自动纠错',isLearned]];
let resultFilter=0, resultText='', resultScope='';

function filterResults(){
  const f=currentFlow();
  if(!f||!$('#flow-results'))return;
  const query=resultText.trim().toLowerCase();
  let count=0;
  document.querySelectorAll('#flow-results tr').forEach((tr,i)=>{
    const r=f.rows[i];
    const matches=[r.name,...Object.values(r.values),...(r.sources||[]).map(s=>s.path)]
      .some(v=>v.toLowerCase().includes(query));
    tr.hidden=!matches||!resultFilters[resultFilter][1](r);
    if(!tr.hidden)count++;
  });
  $('#flow-no-match').hidden=!!count;
  document.querySelectorAll('[data-flow-filter]').forEach((b,i)=>b.setAttribute('aria-pressed',String(i===resultFilter)));
}

function rowStatus(r){
  if(r.pending)return '待处理';
  if(fChecked(r))return '已确认';
  if(needsReview(r))return '待核对';
  if(isEdited(r))return '已修改';
  if(isLearned(r))return '已纠错';
  return '已提取';
}

function flowTable(f){
  if(resultScope!==workspace+':'+f.id){
    resultScope=workspace+':'+f.id;
    resultFilter=0;
    resultText='';
  }
  const rule=[f.scope||'全部目录',f.tag&&'#'+f.tag,f.keyword&&'文件名含“'+f.keyword+'”',f.pin&&'自动置顶'].filter(Boolean).join(' · ');
  return `<div class="flow-bar flow-tabs">${flowItems.map(t=>`<button data-flow="tab" data-id="${t.id}" class="${t.id===f.id?'primary':'secondary'}">${esc(t.name)} · ${t.rows.length}</button>`).join('')}</div>
    <div class="panel">
      <div class="flow-bar"><div class="flow-summary"><strong>${f.enabled?'运行中':'已暂停'}</strong> ${esc(rule)}</div>
        ${flowButton('coverage','执行概览')}
        ${f.fields.length&&f.rows.length?flowButton('reuse','申报复用'):''}
        ${flowButton('toggle',f.enabled?'暂停':'继续','link')+flowButton('edit','编辑规则')}
        ${f.fields.length?flowButton('rules','纠错规则 · '+(f.rules||[]).length):''}
        ${f.rows.length?flowButton('export','导出全部 Excel','primary'):''}
      </div>
      ${f.rows.length?`<div class="flow-bar result-tools">
        ${resultFilters.map(([title,test],i)=>`<button data-flow-filter="${i}">${title} ${f.rows.filter(test).length}</button>`).join('')}
        <input type="search" id="flow-search" aria-label="查找结果" placeholder="搜索字段或来源文件" value="${esc(resultText)}">
      </div>
      <div class="flow-table"><table><thead><tr>${f.fields.map(k=>`<th>${esc(k)}</th>`).join('')}<th>来源文件</th><th>核对与反馈</th></tr></thead>
        <tbody id="flow-results">${f.rows.map(r=>`<tr data-hash="${esc(r.hash)}">
          ${f.fields.map((k,i)=>`<td><button class="flow-cell" data-flow="correct" data-index="${i}" title="${esc(r.values[k]||'点击补充')}" ${r.pending?'disabled':''}>${esc(r.values[k])||'<span class="muted">—</span>'}</button></td>`).join('')}
          <td><button class="source" ${window.smartbox?'data-open':'data-download'}="${esc(r.id)}">${esc(r.name)}</button>
          ${r.sources?`<details><summary>全部来源 · ${r.sources.length}</summary>${r.sources.map(s=>`<button class="source" ${window.smartbox?'data-open':'data-download'}="${esc(s.id)}">${esc(s.path)} · ${esc(s.page)}</button>`).join('')}</details>`:''}</td>
          <td><span class="${needsReview(r)?'flow-alert':'muted'}">${rowStatus(r)}</span>
          ${!r.pending&&f.fields.length?flowButton('correct','编辑','link'):''}</td></tr>`).join('')}</tbody></table>
          <p class="flow-empty" id="flow-no-match" hidden>没有符合条件的记录</p></div>`:
        '<p class="flow-empty">暂无记录。新文件满足条件后会自动出现在这里。</p>'}
    </div>`;
}

document.addEventListener('input',e=>{
  if(e.target.id==='flow-search'){resultText=e.target.value;filterResults();}
});
document.addEventListener('click',e=>{
  const b=e.target.closest('[data-flow-filter]');
  if(b){resultFilter=Number(b.dataset.flowFilter);filterResults();}
});

function editResult(f,r,index){
  const sources=r.sources||[{id:r.id,path:r.path||r.name,page:''}];
  flowDialog('编辑与反馈',`<div class="flow-bar"><strong>${esc(f.name)}</strong>
    <span class="muted">${rowStatus(r)}</span></div>
    <details class="result-sources"><summary>查看原件 · ${sources.length} 个来源</summary>
    ${sources.map(s=>`<button type="button" class="source" ${window.smartbox?'data-open':'data-download'}="${esc(s.id)}">${esc(s.path)} ${esc(s.page)}</button>`).join('')}</details>
    ${r.error?`<p class="flow-alert">${esc(r.error)}</p>`:''}
    ${f.fields.map((k,i)=>{
      const locked=r.sources&&k==='专利号';
      return `<div class="flow-field">
        <div class="flow-bar"><label for="fv${i}">${esc(k)}</label>
        ${locked?'<small>去重依据 · 只读</small>':Object.hasOwn(r.manual,k)?`<small>手动修改</small><button class="link" type="button" data-reset="${i}">恢复自动值</button>`:''}</div>
        <input name="v${i}" id="fv${i}" maxlength="1000" value="${esc(r.values[k])}" ${locked?'readonly':''}>
        <div class="check-line"><span>${esc(r.checks[k])}</span><button type="button" class="link" data-proof="${i}">查看原文</button>
        <label><input type="checkbox" name="ok${i}" ${r.checks[k]==='已确认'?'checked':''}> 已核对</label></div>
        <div class="flow-origin" hidden>原始抽取　${esc(r.raw[k]||'空白')}</div>
        <label class="flow-learn" hidden><input type="checkbox" name="learn${i}"> 记住此纠错</label>
      </div>`;
    }).join('')}
    <p class="muted">默认只修改这条记录。勾选后，本工作流现有和新增记录中，同一字段的相同原值会自动更正，手动修改优先。</p>
    ${f.enabled?flowButton('retry','重新抽取未手动修改的字段','link'):''}`,async data=>{
      const values={},learn={},entities={},reset=[],confirm=[];
      f.fields.forEach((k,i)=>{
        const v=data.get('v'+i).trim();
        if(form.elements['v'+i].dataset.reset)reset.push(k);
        else if(v!==r.values[k])values[k]=v;
        if(data.has('ok'+i)&&v)confirm.push(k);
        if(data.has('learn'+i)){
          const pair=entityPair(k,r.raw[k],v);
          if(pair)entities[k]=pair;else learn[k]=r.raw[k];
        }
      });
      await flowApi('correct',{id:f.id,hash:r.hash,values,learn,entities,confirm,reset,expected:r.values});
      toast(Object.keys(learn).length||Object.keys(entities).length?'已保存修改和纠错规则':'已保存记录');
    });
  const dialog=$('#flow-dialog'),form=dialog.querySelector('form');
  dialog.classList.add('flow-review');
  dialog.dataset.hash=r.hash;
  form.querySelectorAll('.flow-field').forEach((box,i)=>{
    const k=f.fields[i],input=form.elements['v'+i],learn=form.elements['learn'+i];
    function update(){
      const v=input.value.trim();
      box.querySelector('.flow-origin').hidden=v===r.raw[k]||r.checks[k]==='计算值';
      const canLearn=k!=='专利号'&&!!r.raw[k]&&!!v&&v!==r.raw[k]&&v!==r.automatic[k]&&!input.dataset.reset;
      learn.parentElement.hidden=!canLearn;
      if(!canLearn)learn.checked=false;
      if(canLearn){
        const pair=entityPair(k,r.raw[k],v);
        if(pair){
          learn.nextSibling.textContent=' 记住姓名或单位纠错 · '+pair.join(' → ')+'（逐项匹配）';
          return;
        }
        const matches=f.rows.filter(other=>other.hash!==r.hash&&!other.pending&&!Object.hasOwn(other.manual,k)&&other.raw[k]===r.raw[k]).length;
        learn.nextSibling.textContent=' 记住此纠错 · 当前范围另有 '+matches+' 条匹配';
      }
    }
    box.querySelector('[data-proof]').onclick=()=>showProof(f,r,i);
    input.oninput=()=>{form.elements['ok'+i].checked=false;delete input.dataset.reset;update();};
    const reset=box.querySelector('[data-reset]');
    if(reset)reset.onclick=()=>{form.elements['ok'+i].checked=false;input.value=r.automatic[k];input.dataset.reset='true';update();input.focus();};
    update();
  });
  if(index!==undefined)form.elements['v'+index].focus();
}

function manageRules(f){
  const rules=f.rules||[];
  flowDialog('纠错规则',`<p class="muted">${esc(f.name)} · 姓名和单位可逐项匹配，其他规则匹配完整字段。移除规则后，自动纠错的记录会恢复，手动修改仍保留。</p>
    ${rules.map(rule=>`<div class="flow-field"><strong>${esc(rule.field)} ${rule.entity?'· 逐项匹配':''}</strong>
      <p>${esc(rule.before)} → ${esc(rule.after)}</p>
      <button type="button" class="link" data-flow="forget" data-rule="${rule.id}">移除规则</button></div>`).join('')||'<p>暂无规则。编辑记录时勾选「记住此纠错」即可添加。</p>'}`,async()=>{});
  $('#flow-dialog .actions').innerHTML=flowButton('cancel','关闭');
}

function flowDialog(heading,body,save){
  document.querySelectorAll('#flow-dialog:not([open])').forEach(old=>old.remove());
  const dialog=document.createElement('dialog');
  dialog.id='flow-dialog';
  dialog.innerHTML=`<form><h2>${esc(heading)}</h2>${body}<div class="flow-alert" role="alert"></div>
    <div class="actions">${flowButton('cancel','取消')}<button class="primary">保存</button></div></form>`;
  document.body.append(dialog);
  dialog.onclose=()=>dialog.remove();
  dialog.querySelector('form').onsubmit=async e=>{
    e.preventDefault();
    const submit=e.currentTarget.querySelector('.actions .primary');
    submit.disabled=true;
    try{await save(new FormData(e.currentTarget));dialog.close();await renderWorkflows();}
    catch(err){dialog.querySelector('[role=alert]').textContent=err.message;}
    finally{submit.disabled=false;}
  };
  dialog.showModal();
}

function editFlow(f){
  const editing=!!f.id;
  const scope=f.scope??workspace;
  flowDialog(editing?'编辑工作流':'新建工作流',`
    ${editing?'':`<div class="flow-bar">${flowTemplatesBar()}</div>`}
    ${f.request?`<p class="muted">草稿 · ${esc(f.request)}。请核对以下条件再保存。</p>`:''}
    <label>名称<input required name="name" maxlength="60" value="${esc(f.name==='自定义'?'':f.name)}" placeholder="例如，项目申报清单"></label>
    <fieldset><legend>新文件满足以下条件时</legend>
      <label>所在目录<select name="scope">${['',...state.workspaces.map(w=>w.name)].map(w=>`<option value="${esc(w)}" ${scope===w?'selected':''}>${esc(w||'全部目录')}</option>`).join('')}</select></label>
      <div class="flow-pair"><label>标签<input name="tag" list="tag-options" value="${esc(f.tag)}" placeholder="不限"></label>
      <label>文件名包含<input name="keyword" value="${esc(f.keyword)}" placeholder="不限"></label></div>
    </fieldset>
    <label>提取到表格的字段（逗号分隔）<textarea rows="2" name="fields" placeholder="项目名称，负责人，预算">${esc(f.fields.map(k=>f.formats?.[k]?k+'：'+f.formats[k]:k).join('，'))}</textarea></label>
    <details><summary>字段格式示例</summary><p class="muted">经费：数字，日期：日期，作者：多值，阶段：枚举(在研|结题)，研究方向：推断。通用工作流可由 模型 推断标记字段，推断值需核对。</p></details>
    <details ${f.fields.includes('本人排名')?'open':''}><summary>本人姓名与提取偏好</summary>
    <label>本人姓名（中英文以分号分隔）<input name="person" maxlength="250" value="${esc(f.person)}"></label>
    <p class="muted">字段可添加「本人排名」「年度」「国家/地区」。排名按发明人、作者或获奖人名单计算。</p>
    <label>引用已核对字段（相同文件或专利号，仅填空缺）<select name="reference"><option value="">不引用</option>${flowItems.filter(t=>t.id!==f.id).map(t=>`<option value="${esc(t.id)}" ${f.reference===t.id?'selected':''}>${esc(t.name)}</option>`).join('')}</select></label>
    <label>通用工作流 模型 补充抽取指引<textarea name="guidance" maxlength="250" placeholder="例如，日期取落款日期，忽略打印日期">${esc(f.guidance)}</textarea></label><p class="muted">填写指引后，通用工作流补充抽取时会附上最多两条已核对示例。专利按证书页在本地解析。</p></details>
    <label><input type="checkbox" name="pin" ${f.pin?'checked':''}> 同时置顶匹配文件</label>
    ${editing?flowButton('delete','删除工作流','link'):'<label><input type="checkbox" name="backfill" checked> 同时处理已有的匹配文件</label>'}
    <p class="muted">优先使用本地索引，缺失字段由已启用的 模型 补充。请在填报前核对原件。</p>`,
    async data=>{
      if(data.has('backfill')&&!data.get('tag').trim()&&!data.get('keyword').trim()&&
         !confirm('将处理所选目录内的全部已有文件，可能需要较长时间。继续吗？'))throw Error('可先设置标签、文件名条件或取消补录。');
      const response=await flowApi('save',{...Object.fromEntries(data),id:f.id,fields:parseTags(data.get('fields')),pin:data.has('pin'),backfill:data.has('backfill')});
      flowId=response.id;
      if(workspace&&data.get('scope')&&workspace!==data.get('scope'))switchWorkspace(data.get('scope'));
    });
}

document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-flow]');
  if(!b)return;
  const action=b.dataset.flow, f=currentFlow(), dialog=$('#flow-dialog');
  try{
    if(action==='draft')return showDraft();
    if(action==='coverage')return await showCoverage(f);
    if(action==='reuse')return useResults(f);
    if(action==='cancel')return dialog.close();
    if(action.startsWith('new')){
      dialog?.remove();
      return editFlow(flowTemplates[Number(action.slice(3)||2)]);
    }
    if(action==='edit')return editFlow(f);
    if(action==='tab')flowId=b.dataset.id;
    if(action==='delete'){
      if(!confirm('删除工作流和信息表？原文件和置顶状态将保留。'))return;
      await flowApi('delete',{id:f.id});
      dialog.close();
    }
    if(action==='toggle')await flowApi('toggle',{id:f.id});
    if(action==='correct')return editResult(f,f.rows.find(r=>r.hash===b.closest('tr').dataset.hash),b.dataset.index);
    if(action==='rules')return manageRules(f);
    if(action==='forget'){
      if(!confirm('移除此纠错规则？手动修改将保留。'))return;
      await flowApi('forget',{id:f.id,rule:b.dataset.rule});
      dialog.close();
    }
    if(action==='retry'){
      if(!confirm('将放弃本次未保存的修改，重新抽取原件。继续吗？'))return;
      const hash=dialog.dataset.hash;
      await flowApi('retry',{id:f.id,hash});
      dialog.close();
    }
    if(action==='export'){
      if(f.rows.some(r=>r.pending)&&!confirm('还有文件待处理，仍然导出当前结果？'))return;
      await downloadFlow(f);
      return;
    }
    await renderWorkflows();
  }catch(err){toast(err.message);}
});

function resultDialog(title,html){
  flowDialog(title,html,async()=>{});
  const d=$('#flow-dialog');
  d.classList.add('flow-review');
  d.querySelector('.actions').innerHTML=flowButton('cancel','关闭');
  return d;
}

function showDraft(){
  flowDialog('描述工作流',`<label>希望新文件入库后做什么？
    <textarea rows="4" required maxlength="800" name="request" placeholder="整理我的国内外专利，记录专利号、发明人、授权日和本人排名"></textarea></label>
    <label><input type="checkbox" name="model"> 用已启用的 模型 理解需求</label>
    <p class="muted">默认本地生成草稿。下一步可调整目录、标签和字段，保存后才会运行。</p>`,async data=>{
      const draft=await flowApi('draft',{text:data.get('request'),model:data.has('model')});
      draft.request=data.get('request');
      setTimeout(()=>editFlow(draft),0);
    });
  $('#flow-dialog .actions .primary').textContent='生成草稿';
}

async function showCoverage(f){
  const {entries,omitted}=await flowApi('coverage',{id:f.id});
  const list=rows=>rows.map(r=>`<div class="audit-item"><button type="button" class="source" ${window.smartbox?'data-open':'data-download'}="${esc(r.id)}">${esc(r.path)}</button>
    <small>${r.at?date(r.at)+' · ':''}${esc(r.why)}</small></div>`).join('');
  resultDialog('执行概览',`<p>范围内 ${entries.length+omitted.length} 个文件 · 匹配 ${entries.length} 个 · 当前 ${f.rows.length} 条记录</p>
    <details><summary>未匹配 · ${omitted.length}</summary>${list(omitted)}</details>
    <h3>匹配文件与最近处理时间</h3>${list(entries)||'暂无匹配文件'}`);
}

function entityPair(k,before,after){
  if(!['发明人','作者','获奖人','负责人','参与人','主要完成人','完成人','申请人','单位','专利权人','合作单位','颁发单位'].includes(k))return null;
  const split=s=>s.split(/[;；、\n]/).map(x=>x.trim()).filter(Boolean);
  const a=split(before),b=split(after);
  const diff=a.map((x,i)=>[x,b[i]]).filter(([x,y])=>x!==y);
  return a.length===b.length&&diff.length===1?diff[0]:null;
}

async function showProof(f,r,index,source=0){
  const refs=r.sources||[{id:r.id,path:r.path||r.name,page:''}];

  const key=f.fields[index];
  const proof=document.createElement('dialog');
  proof.className='proof-dialog';
  proof.innerHTML=`<div class="flow-bar"><strong>${esc(key)} · ${esc(r.values[key])}</strong><button class="secondary" type="button">返回核对</button></div>
    <select aria-label="切换原件">${refs.map((s,i)=>`<option value="${i}">${esc(s.path)} ${esc(s.page)}</option>`).join('')}</select>
    <div class="proof-content"></div>`;
  document.body.append(proof);
  proof.onclose=()=>proof.remove();
  proof.querySelector('button').onclick=()=>proof.close();
  proof.showModal();
  const box=proof.querySelector('.proof-content');
  let sequence=0;
  async function load(i){
    const n=++sequence;
    box.textContent='正在读取原件…';
    try{
      const data=await flowApi('proof',{file:refs[i].id,page:refs[i].page||r.picture?.[key]?.location,field:key,value:r.raw[key]});
      if(n!==sequence)return;
      const v=r.raw[key],txt=data.text||'暂无可读原文';
      box.innerHTML=`<p>${esc(data.location)}</p>${r.picture?.[key]?.quote?`<p>原图识别 · ${esc(r.picture[key].quote)}</p>`:""}<pre>${v?txt.split(v).map(esc).join('<mark>'+esc(v)+'</mark>'):esc(txt)}</pre>
        ${data.image?`<img alt="原件对应页面" src="data:image/jpeg;base64,${data.image}">`:''}`;
    }catch(e){box.textContent=e.message;}
  }
  proof.querySelector('select').onchange=e=>load(Number(e.target.value));
  await load(source);
}

function useResults(f){
  const visible=new Set([...document.querySelectorAll('#flow-results tr:not([hidden])')].map(tr=>tr.dataset.hash));
  const rows=f.rows.filter(r=>visible.has(r.hash)&&!r.pending);
  if(!rows.length)return toast('当前筛选没有已完成的记录');
  const person=f.person||'';
  const dialog=resultDialog('申报复用',`
    <div class="flow-pair">
    <label>年度<select id="use-year"><option value="">全部年度</option><option value="recent">近五个自然年</option>
    ${[...new Set(rows.map(r=>r.year).filter(Boolean))].sort().reverse().map(y=>`<option>${esc(y)}</option>`).join('')}</select></label>
    <label>类型<select id="use-type"><option value="">全部类型</option>${[...new Set(rows.map(r=>r.values['专利类型']||r.values['等级']).filter(Boolean))].map(t=>`<option>${esc(t)}</option>`).join('')}</select></label></div>
    <label><input id="use-first" type="checkbox" ${person?'':'disabled'}> 仅本人排名第一 ${person?esc(person):'（在编辑规则中填写本人姓名）'}</label>
    <label><input id="use-confirmed" type="checkbox"> 仅全部字段已确认</label>
    <div id="use-stats"></div>
    <label>复制格式<select id="use-format"><option>申报条目</option><option>表格（粘贴到 Excel）</option><option>成果简介</option></select></label>
    <textarea id="use-output" rows="7" aria-label="申报内容"></textarea>
    <p class="muted">打包每条记录的首个来源，合并 PDF 会包含其他页面。发送前请检查清单。</p>
    <div class="flow-bar"><button type="button" class="primary" id="use-copy">复制</button>
    <button type="button" class="secondary" id="use-export">导出筛选结果</button>
    <button type="button" class="secondary" id="use-pack">打包原件</button></div>`);
  let subset=[];
  function update(){
    const y=$('#use-year').value,t=$('#use-type').value,now=new Date().getFullYear();
    subset=rows.filter(r=>(!y||(y==='recent'?+r.year>=now-4&&+r.year<=now:r.year===y))&&
      (!t||(r.values['专利类型']||r.values['等级'])===t)&&(!$('#use-first').checked||r.rank==='1')&&
      (!$('#use-confirmed').checked||Object.values(r.checks).every(v=>v==='已确认')));
    const tally=key=>Object.entries(subset.reduce((a,r)=>{const k=key(r)||'未注明';a[k]=(a[k]||0)+1;return a;},Object.create(null))).map(([k,n])=>k+' '+n+' 项').join('、');
    const stats=`共 ${subset.length} 项。${tally(r=>r.year)}。${tally(r=>r.region||r.values['等级']||r.values['专利类型'])}。`;
    $('#use-stats').textContent=stats;
    const fmt=$('#use-format').selectedIndex;
    const text=subset.map((r,i)=>(i+1)+'. '+f.fields.map(k=>r.values[k]||'待补充').join('，')).join('\n');
    $('#use-output').value=fmt===0?text:fmt===1?[f.fields,...subset.map(r=>f.fields.map(k=>r.values[k]))].map(row=>row.map(v=>/^[=+@-]/.test(v)?"'"+v:v).join('\t')).join('\n'):
       f.name+'，'+stats+'包括'+subset.slice(0,4).map(r=>r.values['专利名称']||r.values[f.fields[0]]).join('、')+(subset.length>4?'等':'')+'。';
    dialog.querySelectorAll('[id^=use-]:is(button)').forEach(b=>b.disabled=!subset.length);
  }
  dialog.onchange=e=>{if(e.target.tagName!=='TEXTAREA')update();};
  $('#use-copy').onclick=async()=>{try{await navigator.clipboard.writeText($('#use-output').value);$('#use-copy').textContent='已复制';}catch{$('#use-output').select();}};
  $('#use-export').onclick=()=>downloadFlow(f,subset.map(r=>r.hash)).catch(e=>toast(e.message));
  $('#use-pack').onclick=()=>{dialog.close();exportZip([...new Set(subset.map(r=>r.id))]).catch(e=>toast(e.message));};
  update();
}

async function downloadFlow(f,keys){
  const {data}=await flowApi('export',{id:f.id,keys});
  const a=document.createElement('a');
  a.href=URL.createObjectURL(new Blob([Uint8Array.from(atob(data),c=>c.charCodeAt(0))],{type:'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'}));
  a.download=f.name+'.xlsx';
  a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),30000);
}
