const assistantDraft = {question: '', hashtag: ''};

function renderAnswerCitations(answer, sources) {
  const ids = new Set(sources.map(source => String(source.source)));
  let output = '';
  let previous = 0;
  for (const match of answer.matchAll(/\[(\d+)\]/g)) {
    output += esc(answer.slice(previous, match.index));
    const id = match[1];
    output += ids.has(id)
      ? `<button type="button" class="link" data-ask-citation="${id}" aria-label="查看来源 ${id}">${esc(match[0])}</button>`
      : esc(match[0]);
    previous = match.index + match[0].length;
  }
  return output + esc(answer.slice(previous));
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
      <div class="answer">${renderAnswerCitations(result.answer, result.sources)}</div>
      <p class="muted">${esc(result.scope)}</p>
      ${result.sources.map(source => `<button type="button" class="source" data-ask-citation="${source.source}">[${source.source}] ${esc(source.name)} · ${esc(source.location)}</button>`).join('')}
    </div>`;
    answerArea.querySelectorAll('[data-ask-citation]').forEach(button => {
      button.onclick = () => {
        const source = result.sources.find(row => String(row.source) === button.dataset.askCitation);
        if (!source) return;
        const originalId = source.original_id || source.id;
        $('#ask-citation-body').innerHTML = `<h2 id="ask-citation-title">[${source.source}] ${esc(source.name)}</h2>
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
        await navigator.clipboard.writeText(result.answer);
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
