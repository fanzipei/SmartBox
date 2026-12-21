function directoryManager(){
  const host=$('#directory-manager');
  const list=()=>{
    host.innerHTML=`<div class="dir-head"><h2>目录管理</h2><button type="button" class="primary" id="dir-add">＋ 新建目录</button></div>
      <p class="muted">文件放进 SmartBox 根目录后，匹配明确的会自动归档。匹配不明确的留在原处。</p>
      ${state.workspaces.map((w,i)=>`<div class="dir-entry"><div><strong>${esc(w.name)}</strong>
      <p>${esc(w.error||w.description||'尚未填写用途')}</p><small>${w.auto?'自动归档':'仅手动整理'}</small></div>
      <button class="secondary" data-edit-dir="${i}">编辑</button>
      ${window.smartbox?.trashFolder?`<button class="link dir-delete" data-trash-dir="${i}">删除</button>`:''}</div>`).join('')}
      <div class="actions"><button class="secondary" data-close="directory-manager">完成</button></div>`;
    $('#dir-add').onclick=()=>edit();
    host.querySelectorAll('[data-edit-dir]').forEach(b=>b.onclick=()=>edit(state.workspaces[+b.dataset.editDir]));
    host.querySelectorAll('[data-trash-dir]').forEach(b=>b.onclick=async()=>{
      const w=state.workspaces[+b.dataset.trashDir];
      try{
        if(!await window.smartbox.trashFolder(w.name))return;
        await api('scan',{});
        await refresh(false,true,true);
        list();
      }catch(e){alert(e.message);}
    });
  };
  const edit=(w={})=>{
    host.innerHTML=`<form id="dir-form"><h2>${w.name?'编辑目录':'新建目录'}</h2>
      <label>目录名称<input name="name" placeholder="例如，差旅报销" maxlength="80" required ${w.name?'readonly':''} value="${esc(w.name)}"></label>
      <label>用途描述<textarea rows="3" maxlength="200" name="description" placeholder="收集出差期间的机票、住宿发票、行程单和报销凭证">${esc(w.description)}</textarea></label>
      <div class="dir-head"><strong>归档关键词</strong><button type="button" id="dir-suggest" class="link">按描述重新生成</button></div>
      <input aria-label="归档关键词" name="keywords" value="${esc((w.keywords||[]).join('，'))}" placeholder="自动生成，也可手动填写，用逗号分隔">
      <label class="switch-label"><input type="checkbox" name="auto" ${w.auto===false?'':'checked'}> 自动接收匹配的文件</label>
      <p class="muted">描述与关键词也用于全部目录搜索。配置保存在子目录的 README 中，不参与文件扫描。</p>
      <div class="flow-alert" role="alert"></div>
      <div class="actions"><button type="button" class="secondary" id="dir-back">返回</button><button class="primary">${w.name?'保存':'创建目录'}</button></div></form>`;
    const form=$('#dir-form'), fields=form.elements,alertBox=form.querySelector('[role=alert]');
    let manual=!!w.name,seq=0,timer;
    const suggest=async()=>{
      const name=fields.name.value.trim(), description=fields.description.value.trim(),n=++seq;
      if(!name)return;
      const result=await api('workspace',{action:'suggest',name,description});
      if(n===seq&&!manual)fields.keywords.value=result.keywords.join('，');
    };
    fields.keywords.oninput=()=>{manual=true;seq++;};
    fields.description.oninput=fields.name.oninput=()=>{
      if(manual)return;
      clearTimeout(timer);
      timer=setTimeout(()=>suggest().catch(e=>alertBox.textContent=e.message),240);
    };
    $('#dir-suggest').onclick=()=>{manual=false;suggest().catch(e=>alertBox.textContent=e.message);};
    $('#dir-back').onclick=list;
    form.onsubmit=async e=>{
      e.preventDefault();
      const submit=form.querySelector('.primary');
      submit.disabled=true;
      try{
        clearTimeout(timer);
        if(!manual)await suggest();
        const result=await api('workspace',{action:w.name?'edit':'create',name:fields.name.value.trim(),description:fields.description.value.trim(),keywords:fields.keywords.value.split(/[，,;；\n]+/).map(t=>t.trim()).filter(Boolean),auto:fields.auto.checked});
        await refresh(false,false,true);
        host.close();
        if(!w.name)switchWorkspace(result.name);
        else render();
        toast('目录已保存');
      }catch(err){alertBox.textContent=err.message;}
      finally{submit.disabled=false;}
    };
    (w.name?fields.description:fields.name).focus();
  };
  if(state.workspaces.length)list();else edit();
  host.showModal();
}
document.addEventListener('click',event=>{
  if(event.target.closest('[data-directories]'))directoryManager();
});
