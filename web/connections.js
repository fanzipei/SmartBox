function settingsIcon(name) {
  const paths = {
    folder:'M3 7V5a2 2 0 0 1 2-2h5l3 3h6a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V7Zm0 2h18',
    models:'m12 3 9 5-9 5-9-5 9-5ZM3 12l9 5 9-5M3 16l9 5 9-5',
    keys:'M4 5h16a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H4a2 2 0 0 1-2-2V7a2 2 0 0 1 2-2ZM6 9h.1M10 9h.1M14 9h.1M18 9h.1M6 12h.1M10 12h.1M14 12h.1M18 12h.1M8 15h8',
    index:'M4 6a8 3 0 1 0 16 0 8 3 0 1 0-16 0Zm0 0v12a8 3 0 0 0 16 0V6M4 12a8 3 0 0 0 16 0',
    test:'M2 12h5l3-8 4 16 3-8h5'
  };
  return `<svg width="19" height="19" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="${paths[name]}"/></svg>`;
}

function settingToggle(name,checked,caption){
  return `<label class="setting-toggle"><input type="checkbox" role="switch" name="${name}" ${checked?'checked':''}><span>${caption}</span></label>`;
}

function providerFields(s) {
  const row=(name,caption,value,type='text',extra='')=>
    `<label>${caption}<input name="${name}" type="${type}" value="${esc(value||'')}" spellcheck="false" ${extra}></label>`;
  const key=(prefix,has)=>row(prefix+'api_key','API Key','', 'password',
    `autocomplete="new-password" data-saved="${!!has}" placeholder="${has?'已设置，留空保留':'本机免密接口可留空'}"`)+`
    <label class="key-choice" hidden>接口地址已更改
      <select name="${prefix}key_action" disabled required>
        <option value="">请选择密钥用法，或在上方输入新密钥</option>
        <option value="reuse">确认将已保存的密钥发送到此新地址</option>
        <option value="clear">本机免密，保存时移除旧密钥</option>
      </select>
    </label>
    <p class="test-result" role="status" hidden></p>`;
  const test=(action,caption)=>`<div class="model-actions"><button type="button" class="model-list" data-action="list-models">获取模型</button><button type="button" class="model-test" data-action="${action}" title="测试当前填写的${caption}连接" aria-label="测试当前填写的${caption}连接">${settingsIcon('test')}测试连接</button></div>`;
  return `<section class="panel connections-panel">
    <div class="settings-heading">
      <h2>${settingsIcon('models')}模型连接</h2>
      ${settingToggle('ai_enabled',s.ai_enabled,'启用 AI')}
    </div>
    <p class="settings-tip">启用后，选取的文本和图片会发送到已配置的模型。填写地址和密钥后，点击「获取模型」选择型号。测试仅验证文本连接，不会自动保存。</p>
    <div class="providers">
      <div class="provider main-provider">
        <div class="settings-heading"><h3>大模型 API <small>必填</small></h3></div>
        <div class="model-note"><p class="muted">${s.myllm_enabled?'处理长文本、复杂问答和未分配的识图任务。':'处理全部 AI 请求，包括文本分析、问答和识图。'}</p>${test('test-ai','大模型')}</div>
        <div class="model-fields">
          ${row('base_url','Base URL',s.base_url,'url','required placeholder="https://example.com/v1"')}
          ${row('model','模型名称',s.model,'text','required')}
          ${key('',s.has_api_key)}
        </div>
      </div>
      <div class="provider small-provider">
        <div class="settings-heading"><h3>小模型 <small>可选</small></h3>${settingToggle('myllm_enabled',s.myllm_enabled,'启用小模型')}</div>
        <fieldset ${s.myllm_enabled?'':'disabled hidden'}>
          <div class="model-note"><p class="muted">优先处理短文本和信息抽取。</p>${test('test-small','小模型')}</div>
          <div class="model-fields">
            ${row('myllm_base_url','Base URL',s.myllm_base_url,'url','required placeholder="http://127.0.0.1:8080/v1"')}
            <div class="model-names">
              ${row('myllm_model','文本模型',s.myllm_model,'text','required')}
              ${row('myllm_visual_model','视觉模型（可选）',s.myllm_visual_model,'text','placeholder="留空使用大模型"')}
            </div>
            ${key('myllm_',s.has_myllm_key)}
          </div>
        </fieldset>
      </div>
    </div>
  </section>`;
}

document.addEventListener('change',e=>{
  if(e.target.name!=='myllm_enabled')return;
  const fields=e.target.closest('.provider').querySelector('fieldset');
  fields.hidden=fields.disabled=!e.target.checked;
  document.querySelector('.main-provider .muted').textContent=e.target.checked?
    '处理长文本、复杂问答和未分配的识图任务。':'处理全部 AI 请求，包括文本分析、问答和识图。';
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

function updateKeyChoice(provider) {
  const url = provider.querySelector('input[type=url]');
  const key = provider.querySelector('input[type=password]');
  const choice = provider.querySelector('.key-choice');
  const changed = url.value.trim().replace(/\/+$/, '') !== url.defaultValue.trim().replace(/\/+$/, '');
  const show = changed && key.dataset.saved === 'true' && !key.value.trim();
  choice.hidden = choice.querySelector('select').disabled = !show;
  const select = choice.querySelector('select');
  select.value = '';
  let local = false;
  try { local = ['localhost','127.0.0.1','[::1]'].includes(new URL(url.value).hostname); } catch {}
  const clear = select.querySelector('[value=clear]');
  clear.hidden = clear.disabled = !local;
  key.placeholder = show ? '输入新密钥，或在下方选择' : key.dataset.saved === 'true' ? '已设置，留空保留' : '本机免密接口可留空';
}

document.addEventListener('input', event => {
  const provider = event.target.closest('.provider');
  if (!provider) return;
  if (['url','password'].includes(event.target.type)) updateKeyChoice(provider);
  if (['url','password'].includes(event.target.type) || event.target.name?.endsWith('key_action')) {
    provider.querySelectorAll('input[type=hidden]').forEach(resetModelPicker);
    provider.querySelector('.model-list').disabled = false;
  }
  const status = provider.querySelector('.test-result');
  status.textContent = '';
  status.hidden = true;
  // A response to an older edit must never mark the current values as tested.
  provider.testRequest = null;
  provider.querySelector('.model-test').disabled = false;
});

function providerDraft(button, listing) {
  const provider = button.closest('.provider');
  const small = provider.classList.contains('small-provider');
  const prefix = small ? 'myllm_' : '';
  const fields = button.form.elements;
  const draft = {};
  const names = listing ? ['base_url','api_key','key_action'] : ['base_url','api_key','key_action','model'];
  for (const name of names) {
    const input = fields[prefix + name];
    if (input.disabled) continue;
    if (name === 'model' && input.type === 'hidden' && !input.parentElement.querySelector('select').reportValidity()) return;
    if (!input.reportValidity()) return;
    if (name !== 'api_key' || input.value.trim()) draft[name] = input.value.trim();
  }
  return {provider,small,prefix,fields,draft};
}

function resetModelPicker(input) {
  input.parentElement.querySelector('select')?.remove();
  const value = input.value;
  input.type = 'text';
  if (input.dataset.savedModel !== undefined) input.defaultValue = input.dataset.savedModel;
  input.value = value;
}

function showModelPicker(input, models) {
  resetModelPicker(input);
  const select = document.createElement('select');
  select.className = 'model-options';
  select.required = input.required;
  select.add(new Option(input.required ? '选择模型…' : '使用大模型识图', ''));
  const current = input.value.trim();
  if (current && !models.includes(current)) select.add(new Option(current+'（未列出）',current));
  for (const id of models) select.add(new Option(id,id));
  const manual = new Option('手动输入…','');
  select.add(manual);
  select.value = current;
  select.onchange = () => {
    if (select.selectedOptions[0] === manual) {
      resetModelPicker(input);
      input.focus();
      input.select();
    } else {
      input.value = select.value;
      input.dispatchEvent(new Event('input',{bubbles:true}));
    }
  };
  input.dataset.savedModel = input.defaultValue;
  input.type = 'hidden';
  input.after(select);
}

async function listProviderModels(button) {
  const values = providerDraft(button,true);
  if (!values) return;
  const {provider,small,prefix,fields,draft} = values;
  const status = provider.querySelector('.test-result');
  const request = provider.testRequest = {};
  status.hidden = false;
  status.dataset.state = 'busy';
  status.textContent = '正在获取可用模型…';
  try {
    const {models} = await api('list-models',{small,draft});
    if (provider.testRequest !== request) return;
    showModelPicker(fields[prefix+'model'],models);
    if (small) showModelPicker(fields.myllm_visual_model,models);
    status.dataset.state = 'success';
    status.textContent = '已获取 '+models.length+' 个模型。'+(small?'请选择文本模型，视觉模型请选支持图片的型号。':'请选择模型后测试连接。');
  } catch(e) {
    if (provider.testRequest !== request) return;
    status.dataset.state = 'error';
    status.textContent = '获取失败 · '+e.message;
  }
}

async function testProviderConnection(button) {
  const values = providerDraft(button,false);
  if (!values) return;
  const {provider,small,prefix,fields,draft} = values;
  const status = provider.querySelector('.test-result');
  const request = provider.testRequest = {};
  status.hidden = false;
  status.dataset.state = 'busy';
  status.textContent = '正在测试当前填写的连接…';
  try {
    const result = await api('test-ai', {small, draft});
    if (provider.testRequest !== request) return;
    const dirty = ['model','base_url','api_key','key_action'].some(name=>{
      const input = fields[prefix+name];
      return !input.disabled && input.value !== (input.dataset?.savedModel ?? input.defaultValue ?? '');
    }) || (small && !fields.myllm_enabled.defaultChecked);
    status.dataset.state = 'success';
    status.textContent = '文本连接成功 · ' + result.model + ' · ' + result.base_url + (dirty ? '（尚未保存）' : '');
  } catch (e) {
    if (provider.testRequest !== request) return;
    status.dataset.state = 'error';
    status.textContent = '测试失败 · ' + e.message;
  }
}
