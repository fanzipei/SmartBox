(()=>{
 if(location.origin!==__ORIGIN__ || window!==window.top)return;
 const secret=__SECRET__;
 sessionStorage.setItem('smartbox-token',secret);
 const old=window.fetch.bind(window);
 window.fetch=(url,opts)=>old(url,url==='/api/bootstrap'?{...opts,headers:{Authorization:'Bearer '+secret}}:opts);
 const pending=new Map();let id=0;
 const dirty=new Set();
 document.addEventListener('input',e=>{
   if(e.target.matches('input,textarea,select')&&e.target.type!=='search')dirty.add(e.target)
 },true);
 window.__retire=()=>{
   const editing=[...dirty].some(el=>el.isConnected && !el.closest('dialog:not([open])') &&
     (el.closest('form,dialog')||el.tagName==='TEXTAREA') &&
     (el.type==='checkbox'?el.checked!==el.defaultChecked:el.value!==el.defaultValue));
   if(!editing && !pending.size)window.ipc.postMessage(JSON.stringify({method:'release'}));
 };
 window.__receive=(n,value,error)=>{
   const entry=pending.get(n);if(!entry)return;
   pending.delete(n);if(error)entry.reject(new Error(error));else entry.resolve(value);
 };
 const call=(method,arg)=>new Promise((resolve,reject)=>{
   pending.set(++id,{resolve,reject});window.ipc.postMessage(JSON.stringify({id,method,arg}));
 });
 window.smartbox=Object.freeze(Object.fromEntries(['getShortcut','setShortcut','openSource','openVault','trashFolder','exportZip','chooseVault','recoverService'].map(k=>[k,arg=>call(k,arg)])));
})();
