function providerFields(s) {
  const row=(prefix,name,caption,value,type='text',extra='')=>
    `<label>${caption}<input name="${prefix+name}" type="${type}" value="${esc(value||'')}" ${extra}></label>`;
  const key=(prefix,has)=>row(prefix,'api_key','API Key','', 'password',
    `autocomplete="new-password" placeholder="${has?'已设置，留空保留':'本机免密接口可留空'}"`);
  return `<section class="panel provider">
    <h2>大模型 API <small>必填</small></h2>
    <p class="muted">使用兼容 OpenAI 的 Chat Completions 接口。未启用小模型时，全部 AI 请求使用此连接。</p>
    ${row('','base_url','Base URL',s.base_url,'url','required placeholder="https://example.com/v1"')}
    ${row('','model','模型名称',s.model,'text','required')}
    ${key('',s.has_api_key)}
    <label class="switch-label"><input type="checkbox" name="ai_enabled" ${s.ai_enabled?'checked':''}>启用 AI，允许发送选取的文件内容和图片</label>
    <button type="button" class="secondary" data-action="test-ai">测试已保存的大模型</button>
  </section>
  <section class="panel provider">
    <h2>小模型 <small>可选</small></h2>
    <label class="switch-label"><input type="checkbox" name="myllm_enabled" ${s.myllm_enabled?'checked':''}>启用小模型（如 MyLLM）</label>
    <fieldset ${s.myllm_enabled?'':'disabled hidden'}>
      <p class="muted">优先处理短文本和信息抽取。长文本和复杂问答使用大模型。</p>
      ${row('myllm_','base_url','Base URL',s.myllm_base_url,'url','required placeholder="http://127.0.0.1:8080/v1"')}
      ${row('myllm_','model','文本模型',s.myllm_model,'text','required')}
      ${row('myllm_','visual_model','视觉模型（可选）',s.myllm_visual_model,'text','placeholder="留空则由大模型识图"')}
      ${key('myllm_',s.has_myllm_key)}
      <button type="button" class="secondary" data-action="test-small">测试已保存的小模型</button>
    </fieldset>
  </section>
  <div class="actions"><button class="primary">保存设置</button></div>`;
}
document.addEventListener('change',e=>{
  if(e.target.name!=='myllm_enabled')return;
  const fields=e.target.closest('.provider').querySelector('fieldset');
  fields.hidden=fields.disabled=!e.target.checked;
});
function confirmVault(oldPath,newPath) {
  return oldPath===newPath||window.confirm('切换到新目录后会重新扫描。原目录文件不会移动或删除。确认切换？');
}
let setupDialog=null;
function promptSetup(data){
  if(data.setup==='provider'){
    setupDialog?.close();
    if(view!=='settings'||!document.querySelector('#settings-form')){
      view='settings';
      renderSettings();
    }
    return;
  }
  if(setupDialog?.open)return;
  const first=data.setup==='first';
  const dlg=document.createElement('dialog');
  setupDialog=dlg;
  dlg.className='vault-setup';
  dlg.innerHTML=`<form><h2>${first?'选择 SmartBox 文件夹':'SmartBox 文件夹无法访问'}</h2>
    <p>${first?'确认默认位置或选择其他文件夹。保存模型设置后开始扫描。':'已暂停处理并保留原索引。请重新连接磁盘后重试，或选择其他文件夹。'}</p>
    <label>本地路径<div class="field-row"><input name="path" required value="${esc(data.vault)}"><button type="button" class="secondary">浏览…</button></div></label>
    <p role="alert"></p><div class="actions"><button class="primary">${first?'下一步 · 设置模型':'确认并重试'}</button></div></form>`;
  document.body.append(dlg);
  const form=dlg.querySelector('form'),input=form.elements.path;
  const report=e=>dlg.querySelector('[role=alert]').textContent=e.message;
  dlg.addEventListener('close',()=>dlg.remove());
  dlg.addEventListener('cancel',e=>e.preventDefault());
  dlg.querySelector('.secondary').onclick=async()=>{
    try{const p=await window.smartbox?.chooseVault();if(p)input.value=p;}catch(e){report(e);}
  };
  form.onsubmit=async e=>{
    e.preventDefault();
    if(!first&&!confirmVault(data.vault,input.value))return;
    const submit=form.querySelector('.primary');submit.disabled=true;
    try{
      await api('vault',{vault:input.value,confirm_switch:true});
      dlg.close();
      workspace='';await refresh(false,true,true);
    }catch(e){report(e);}finally{submit.disabled=false;}
  };
  dlg.showModal();
}
