
const imageExtensions = new Set(['jpg','jpeg','png','bmp','tif','tiff','webp','gif']);
const slideExtensions = new Set(['ppt','pptx','pptm','pps','ppsx','ppsm']);
const previewCache = new Map();
const previewQueue = [];
let activePreviews = 0;

function filePreviewMarkup(file) {
  const extension = (file.path || file.name).split('/').pop().match(/\.([a-z0-9]+)$/i)?.[1].toLowerCase() || '';
  const kind = imageExtensions.has(extension) ? 'image' : slideExtensions.has(extension) ? 'slide'
    : extension === 'pdf' ? 'pdf' : /^(xlsx?|csv|tsv|ods)$/.test(extension) ? 'sheet' : 'document';
  const visual = ['image','pdf','slide'].includes(kind) && file.hash;
  const type = extension ? extension.slice(0,5).toUpperCase() : '文件';
  return '<span class="file-preview file-preview-'+kind+'" aria-hidden="true">'
    + '<span class="file-type-icon">'+type+'</span>'
    + (visual ? '<img hidden draggable="false" alt="" data-preview-id="'+esc(file.id)
      +'" data-preview-version="'+esc(file.hash)+'" data-preview-kind="'+kind+'">' : '') + '</span>';
}

function showFilePreview(node, source) {
  if (!node.isConnected || !source) return;
  node.onload = () => {node.hidden = false;};
  node.src = source;
}

async function loadFilePreview(node) {
  const {previewId:id, previewVersion:hash, previewKind:kind} = node.dataset;
  const query = new URLSearchParams({id,v:hash});
  const endpoint = '/api/files/thumbnail?'+query;
  let source = previewCache.get(endpoint);
  if (source === undefined) {
    const response = await fetch(endpoint, {
      headers:{Authorization:'Bearer '+token},signal:AbortSignal.timeout(9000),
    });
    if (response.ok) {
      const blob = await response.blob();
      source = await new Promise((resolve,reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(reader.result);
        reader.onerror = () => reject(reader.error);
        reader.readAsDataURL(blob);
      });
    } else if (response.status === 404 && kind === 'slide' && window.smartbox?.fileThumbnail) {
      source = await window.smartbox.fileThumbnail(id,hash);
    } else if (response.status === 404) {
      source = '';
    }
    if (source !== undefined) {
      if (previewCache.size >= 250) previewCache.delete(previewCache.keys().next().value);
      previewCache.set(endpoint,source);
    }
  }
  showFilePreview(node,source);
}

function processFilePreviews() {
  while (activePreviews < 4 && previewQueue.length) {
    const node = previewQueue.shift();
    if (!node.isConnected) continue;
    activePreviews++;
    void loadFilePreview(node).catch(() => {}).finally(() => {
      activePreviews--;
      processFilePreviews();
    });
  }
}

const filePreviewObserver = typeof IntersectionObserver === 'function' ? new IntersectionObserver(entries => {
  for (const entry of entries) {
    if (!entry.isIntersecting) continue;
    filePreviewObserver.unobserve(entry.target.parentElement);
    previewQueue.push(entry.target.querySelector('[data-preview-id]'));
  }
  processFilePreviews();
}, {rootMargin:'240px 0px'}) : null;

function observeFilePreviews(list) {
  filePreviewObserver?.disconnect();
  previewQueue.length = 0;
  for (const node of list.querySelectorAll('[data-preview-id]')) {
    if (filePreviewObserver) filePreviewObserver.observe(node.parentElement);
    else previewQueue.push(node);
  }
  processFilePreviews();
}

