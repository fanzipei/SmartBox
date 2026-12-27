// Form-only regression check. Run with node tools/test-connections.cjs.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const listeners = {};
const sent = [];
const context = vm.createContext({
  document: {addEventListener: (type,handler) => listeners[type] = handler},
  api: async (path,body) => {
    sent.push([path,JSON.parse(JSON.stringify(body))]);
    return body.draft;
  },
});
vm.runInContext(fs.readFileSync(path.join(__dirname,'../web/connections.js'),'utf8'),context);

const field = (value, saved = value) => ({value,defaultValue:saved,reportValidity:()=>true});
const status = {dataset:{}};
const provider = {classList:{contains:()=>button.dataset.action==='test-small'},querySelector: sel => sel==='.test-result' ? status : button};
const elements = {
  base_url:field('https://large.invalid/v1'),model:field('large'),api_key:field('large-test'),
  key_action:{disabled:true},myllm_enabled:{defaultChecked:false},
  myllm_base_url:field('http://localhost:8100/v1','http://localhost:8000/v1'),
  myllm_model:field('mini'),myllm_api_key:field(''),myllm_key_action:{disabled:true},
};
const button = {form:{elements},dataset:{action:'test-small'},closest:()=>provider};

(async()=>{
  await context.testProviderConnection(button);
  assert.deepEqual(sent.shift(),['test-ai',{small:true,draft:{
    base_url:'http://localhost:8100/v1',model:'mini',
  }}]);
  assert.match(status.textContent,/8100.*尚未保存/);
  elements.myllm_api_key.value='small-test';
  elements.myllm_model.value='mini2';
  const pending = context.testProviderConnection(button);
  listeners.input({target:{type:'text',closest:()=>provider}});
  await pending;
  assert.equal(status.textContent,'');
  assert.equal(status.hidden,true);
  assert.deepEqual(sent.shift()[1].draft,{base_url:'http://localhost:8100/v1',model:'mini2',api_key:'small-test'});
  button.dataset.action='test-ai';
  await context.testProviderConnection(button);
  assert.deepEqual(sent.shift()[1],{small:false,draft:{
    base_url:'https://large.invalid/v1',model:'large',api_key:'large-test',
  }});
  // Listing cannot depend on a model being configured already.
  elements.model.value='';
  elements.model.reportValidity=()=>false;
  const listing=context.listProviderModels(button);
  listeners.input({target:{type:'text',closest:()=>provider}});
  await listing;
  assert.equal(status.hidden,true);
  assert.deepEqual(sent.shift(),['list-models',{small:false,draft:{
    base_url:'https://large.invalid/v1',api_key:'large-test',
  }}]);
  console.log('PASS draft form values, provider isolation and stale responses');
})().catch(error=>{console.error(error);process.exitCode=1});
