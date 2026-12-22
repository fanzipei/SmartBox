const assistantDraft = {question: '', hashtag: ''};

function createAnswerRenderer() {
  // Only text tokens can create citation buttons. No links, remote images or raw HTML.
  const md = window.markdownit({html: false, breaks: true, linkify: false})
    .disable(['link', 'image', 'autolink', 'reference']);
  md.renderer.rules.text = (tokens, index, options, env) =>
    tokens[index].content.split(/<br\s*\/?>/i).map(part =>
      esc(part).replace(/\[(\d+)\]/g, (label, id) => {
        const source = env.lookup.get(id);
        if (!source) return label;
        return `<button type="button" class="answer-ref" data-ask-citation="${id}" aria-label="查看来源 ${id}" title="${esc(source.name)}">${label}</button>`;
      })
    ).join('<br>');
  // WebView2 disallows inline styles. Map Markdown's column alignment to CSS.
  for (const rule of ['th_open', 'td_open']) {
    md.renderer.rules[rule] = (tokens, index) => {
      const token = tokens[index];
      const align = /^text-align:(left|center|right)$/.exec(token.attrGet('style'))?.[1] || 'left';
      return `<${token.tag} class="align-${align}"${rule === 'th_open' ? ' scope="col"' : ''}>`;
    };
  }
  md.renderer.rules.table_open = () => '<div class="answer-grid" role="region" aria-label="回答表格" tabindex="0"><table>';
  md.renderer.rules.table_close = () => '</table></div>';
  return md;
}

let answerRenderer;
function renderAnswerCitations(answer, sources) {
  const lookup = new Map(sources.map(source => [String(source.source), source]));
  if (!window.markdownit) return `<div class="answer">${esc(answer)}</div>`;
  answerRenderer ??= createAnswerRenderer();
  return answerRenderer.render(answer, {lookup});
}

async function copyAnswer(area, markdown) {
  if (window.ClipboardItem && navigator.clipboard.write) {
    const copy = area.cloneNode(true);
    copy.querySelectorAll('button').forEach(btn => btn.replaceWith(btn.textContent));
    copy.querySelectorAll('table').forEach(table => table.setAttribute('border', '1'));
    try {
      await navigator.clipboard.write([new ClipboardItem({
        'text/plain': new Blob([markdown], {type:'text/plain'}),
        'text/html': new Blob([copy.innerHTML], {type:'text/html'})
      })]);
      return;
    } catch {
      // Older WebView2 runtimes may allow only plain text.
    }
  }
  await navigator.clipboard.writeText(markdown);
}

function renderSmartBoxAssistant() {
  const folder = workspace;
  assistantDraft.hashtag = focusTag || assistantDraft.hashtag;
  const tags = state.hashtags.map(({name}) =>
    `<option value="${esc(name)}" ${name === assistantDraft.hashtag ? 'selected' : ''}>#${esc(name)}</option>`
  ).join('');
  content.innerHTML = title('知识助手', '先在本地预览资料，再把勾选的片段发送给已配置的 AI 服务。') + `
    <div class="panel">
      <div class="quick-prompts">
        <button type="button" data-assistant-prompt="根据材料汇总负责人、起止时间、预算等填报字段，以表格列出来源和待补充项。">汇总填报材料</button>
        <button type="button" data-assistant-prompt="根据这些材料分析进展、风险、缺少的资料和下一步建议。">分析材料与进展</button>
      </div>
      <form id="ask-preview-form">
        <label>资料范围<select name="hashtag"><option value="">${folder?'整个 '+esc(folder):'全部知识库'}</option>${tags}</select></label>
        <label>问题<textarea name="question" required rows="5" maxlength="4000" placeholder="粘贴填报字段，或描述需要的汇总">${esc(assistantDraft.question)}</textarea></label>
        <div class="actions"><button class="primary">预览可用资料</button></div>
      </form>
      <p class="muted" id="ask-status" role="status"></p>
    </div>
    <div id="ask-preview"></div>
    <div id="answer"></div>
    <dialog id="ask-citation-dialog" class="detail-dialog" aria-labelledby="ask-citation-title">
      <div id="ask-citation-body"></div>
      <form method="dialog" class="actions"><button class="secondary">关闭</button></form>
    </dialog>`;

  const form = $('#ask-preview-form');
  const previewArea = $('#ask-preview');
  const answerArea = $('#answer');
  const status = $('#ask-status');
  const citationDialog = $('#ask-citation-dialog');
  const previewButton = form.querySelector('button[type="submit"], .primary');
  let preview = null;
  let busy = false;
  let generation = 0;

  function updateDraft() {
    assistantDraft.question = form.elements.question.value;
    assistantDraft.hashtag = form.elements.hashtag.value;
    generation += 1;
    preview = null;
    previewArea.innerHTML = '';
    answerArea.innerHTML = '';
    status.textContent = '';
  }

  function showAnswer(result) {
    answerArea.innerHTML = `<div class="panel">
      <div class="section-head"><h2>基于资料的回答</h2><button class="secondary" data-assistant-copy>复制</button></div>
      <article class="answer-markdown">${renderAnswerCitations(result.answer, result.sources)}</article>
      <footer class="answer-sources"><p class="muted">${esc(result.scope)}</p>
      ${result.sources.map(source => `<button type="button" class="source" data-ask-citation="${esc(source.source)}">[${esc(source.source)}] ${esc(source.name)} · ${esc(source.location)}</button>`).join('')}
      </footer>
    </div>`;
    answerArea.querySelectorAll('[data-ask-citation]').forEach(button => {
      button.onclick = () => {
        const source = result.sources.find(row => String(row.source) === button.dataset.askCitation);
        if (!source) return;
        const originalId = source.original_id || source.id;
        $('#ask-citation-body').innerHTML = `<h2 id="ask-citation-title">[${esc(source.source)}] ${esc(source.name)}</h2>
          <p class="source-path">${esc(source.path)}</p>
          <p><strong>${esc(source.location)}</strong></p>
          <p class="muted">本次回答收到的原文片段</p>
          <blockquote class="answer"><mark>${esc(source.excerpt)}</mark></blockquote>
          <button type="button" class="secondary" ${window.smartbox ? 'data-open' : 'data-download'}="${esc(originalId)}">${window.smartbox ? '打开原文件' : '下载原文件'}</button>`;
        citationDialog.showModal();
      };
    });
    answerArea.querySelector('[data-assistant-copy]').onclick = async () => {
      try {
        await copyAnswer(answerArea.querySelector('.answer-markdown'), result.answer);
        toast('已复制');
      } catch {
        toast('复制失败，可选中回答手动复制');
      }
    };
  }

  function showPreview(details) {
    previewArea.innerHTML = `<div class="panel">
      <div class="section-head"><h2>选择要发送的资料</h2></div>
      <p class="muted">${esc(details.scope)} · 展开可预览本次发送的片段。</p>
      ${details.sources.map(source => `<div>
        <label class="switch-label"><input type="checkbox" data-assistant-source value="${esc(source.id)}" checked>${esc(source.name)}</label>
        <details><summary class="muted">${esc(source.location)} · ${esc(source.path)}</summary><div class="answer">${esc(source.excerpt)}</div></details>
      </div>`).join('')}
      <p class="muted" data-assistant-count aria-live="polite"></p>
      <div class="actions"><button type="button" class="primary" data-assistant-send>发送所选资料并生成回答</button></div>
    </div>`;
    const send = previewArea.querySelector('[data-assistant-send]');
    const checked = () => [...previewArea.querySelectorAll('[data-assistant-source]:checked')];
    function updateSelection() {
      send.disabled = busy || !checked().length;
      previewArea.querySelector('[data-assistant-count]').textContent = `已选 ${checked().length} / ${details.sources.length} 份资料`;
    }
    previewArea.querySelectorAll('[data-assistant-source]').forEach(input => input.onchange = updateSelection);
    updateSelection();
    send.onclick = async () => {
      if (busy || preview !== details) return;
      const revision = generation;
      const sourceIds = checked().map(input => input.value);
      if (!sourceIds.length) return;
      busy = true;
      previewButton.disabled = true;
      updateSelection();
      answerArea.innerHTML = '';
      status.textContent = '正在使用所选资料生成回答…';
      try {
        const result = await api('ask', {
          ...assistantDraft,
          workspace: folder,
          source_ids: sourceIds,
          selection_token: details.selection_token,
        });
        if (form.isConnected && generation === revision) {
          status.textContent = '已生成回答';
          showAnswer(result);
        }
      } catch (error) {
        if (form.isConnected && generation === revision) status.textContent = error.message;
      } finally {
        busy = false;
        previewButton.disabled = false;
        if (preview === details) updateSelection();
      }
    };
  }

  form.addEventListener('input', updateDraft);
  content.querySelectorAll('[data-assistant-prompt]').forEach(button => {
    button.onclick = () => {
      form.elements.question.value = button.dataset.assistantPrompt;
      updateDraft();
      form.elements.question.focus();
    };
  });
  form.onsubmit = async event => {
    event.preventDefault();
    if (busy) return;
    updateDraft();
    const revision = generation;
    busy = true;
    previewButton.disabled = true;
    status.textContent = '正在本地查找资料…';
    try {
      const result = await api('ask/preview', {...assistantDraft, workspace:folder});
      if (!form.isConnected || generation !== revision) return;
      preview = result;
      status.textContent = '';
      busy = false;
      showPreview(result);
    } catch (error) {
      if (form.isConnected && generation === revision) status.textContent = error.message;
    } finally {
      busy = false;
      previewButton.disabled = false;
    }
  };
}
