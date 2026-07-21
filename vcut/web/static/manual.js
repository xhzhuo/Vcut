
// ==================== EDIT PAGE ====================
let selectedBrandRowCount = 0;

function updateGenerationSummary() {
  const variants = parseInt(document.getElementById('variants-input')?.value, 10) || 1;
  const goal = document.getElementById('goal-input')?.value.trim() || '';
  const mode = document.querySelector('#mode-selector .mode-option.active')?.dataset.value === 'asr+visual'
    ? 'ASR + 视频理解'
    : 'ASR';
  const count = document.getElementById('goal-char-count');
  if (count) count.textContent = String(goal.length);
  document.getElementById('generation-brand').textContent = selectedBrand || '尚未选择';
  document.getElementById('generation-material-count').textContent = selectedBrandRowCount ? `${selectedBrandRowCount} 行` : '—';
  document.getElementById('generation-labels').textContent = brandLabels.length ? brandLabels.join(' → ') : '—';
  document.getElementById('generation-variants').textContent = `${variants} 个版本`;
  document.getElementById('generation-mode').textContent = mode;
  document.getElementById('generation-goal').textContent = goal || '未填写';
}

function adjustVariants(delta) {
  const input = document.getElementById('variants-input');
  const current = parseInt(input.value, 10) || 1;
  input.value = String(Math.max(1, Math.min(10, current + delta)));
  updateGenerationSummary();
}

function updateProgressSummary(body = {}, taskId = '') {
  const mode = body.use_understanding ? 'ASR + 视频理解' : 'ASR';
  document.getElementById('progress-brand').textContent = selectedBrand || '—';
  document.getElementById('progress-material-count').textContent = selectedBrandRowCount ? `${selectedBrandRowCount} 行` : '—';
  document.getElementById('progress-variants').textContent = `${body.variants || 1} 个版本`;
  document.getElementById('progress-mode').textContent = mode;
  document.getElementById('progress-labels').textContent = brandLabels.length ? brandLabels.join(' → ') : '—';
  document.getElementById('progress-task-id').textContent = taskId || '—';
}

async function loadBrands() {
  try {
    const resp = await fetch('/api/brands');
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '加载失败'); }
    const brands = await resp.json();
    const grid = document.getElementById('brand-grid');
    grid.innerHTML = '';

    if (brands.length === 0) {
      document.getElementById('no-brands').style.display = 'block';
      return;
    }
    document.getElementById('no-brands').style.display = 'none';

    brands.forEach(b => {
      const card = document.createElement('div');
      const hasVideo = (Number(b.video_count) || 0) > 0;
      const status = b.has_xlsx ? '有切片方案' : b.has_auto_xlsx ? '待确认切片方案' : hasVideo ? '可自动切片' : '无视频';
      card.className = 'brand-card' + (b.has_xlsx || hasVideo ? '' : ' no-xlsx');
      card.innerHTML = `
        <div class="brand-name">${escapeHtml(b.name)}</div>
        <div class="brand-info">${Number(b.video_count) || 0} 个视频<span class="status-pill">${escapeHtml(status)}</span></div>
      `;
      if (b.has_xlsx) card.onclick = () => selectBrand(b.name, card);
      else if (hasVideo) card.onclick = () => { switchTab('auto-slice'); setTimeout(() => selectAutoSliceBrand(b.name), 0); };
      grid.appendChild(card);
    });
  } catch (e) {
    console.error('Failed to load brands', e);
  }
}

async function selectBrand(name, cardEl) {
  document.querySelectorAll('.brand-card').forEach(c => c.classList.remove('selected'));
  cardEl.classList.add('selected');
  selectedBrand = name;
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(name)}/xlsx`);
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '读取失败'); }
    const data = await resp.json();
    brandLabels = data.labels;
    selectedBrandRowCount = Number(data.row_count) || 0;
    document.getElementById('config-summary').innerHTML =
      `<span><strong>品牌</strong>${escapeHtml(name)}</span><span><strong>素材行数</strong>${selectedBrandRowCount}</span><span><strong>可用标签</strong>${brandLabels.length}</span>`;
    renderLabelTags();
    updateWorkspaceChrome('edit');
    updateGenerationSummary();
    loadPrompts(name);
    showSection('config');
  } catch (e) {
    showToast('读取切片方案失败，请确认文件已上传。', 'error');
  }
}

function renderLabelTags() {
  const container = document.getElementById('label-tags');
  container.innerHTML = '';
  brandLabels.forEach((label, idx) => {
    const tag = document.createElement('span');
    tag.className = 'label-tag';
    tag.innerHTML = `<span class="label-index">${idx + 1}</span><span>${escapeHtml(label)}</span>`;
    tag.draggable = true;
    tag.dataset.index = idx;
    tag.addEventListener('dragstart', e => { e.dataTransfer.setData('text/plain', idx); tag.classList.add('dragging'); });
    tag.addEventListener('dragend', () => tag.classList.remove('dragging'));
    tag.addEventListener('dragover', e => { e.preventDefault(); tag.classList.add('drag-over'); });
    tag.addEventListener('dragleave', () => tag.classList.remove('drag-over'));
    tag.addEventListener('drop', e => {
      e.preventDefault(); tag.classList.remove('drag-over');
      const fromIdx = parseInt(e.dataTransfer.getData('text/plain'));
      const toIdx = parseInt(tag.dataset.index);
      if (fromIdx !== toIdx) { brandLabels.splice(toIdx, 0, brandLabels.splice(fromIdx, 1)[0]); renderLabelTags(); }
    });
    container.appendChild(tag);
  });
  updateGenerationSummary();
}

document.getElementById('back-btn').addEventListener('click', () => showSection('brand'));

function selectMode(el) {
  el.parentElement.querySelectorAll('.mode-option').forEach(o => o.classList.remove('active'));
  el.classList.add('active');
  updateGenerationSummary();
}

document.getElementById('start-btn').addEventListener('click', async () => {
  if (!selectedBrand || brandLabels.length === 0) return;
  const btn = document.getElementById('start-btn');
  btn.disabled = true; btn.textContent = '正在提交...';
  const variants = parseInt(document.getElementById('variants-input').value, 10) || 1;
  if (variants < 1 || variants > 10) {
    showError('生成版本数量必须在 1 到 10 之间');
    btn.disabled = false; btn.textContent = '开始生成成片';
    return;
  }
  const body = { brand: selectedBrand, labels: brandLabels, variants };
  const goal = document.getElementById('goal-input').value.trim();
  if (goal) body.goal = goal;
  const reviewCriteria = document.getElementById('review-criteria-input').value.trim();
  if (reviewCriteria) body.review_criteria = reviewCriteria;
  body.unique_src_video = document.getElementById('unique-src-toggle').checked;
  body.use_understanding = document.querySelector('#mode-selector .mode-option.active')?.dataset.value === 'asr+visual';
  try {
    const resp = await fetch('/api/tasks', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body) });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '请求失败'); }
    const data = await resp.json();
    currentTaskId = data.id;
    pollFailureCount = 0;
    document.getElementById('progress-title').textContent = `正在剪辑 - ${selectedBrand}`;
    // Reset progress bar before showing progress section
    document.getElementById('progress-bar').style.width = '0%';
    document.querySelector('#progress-section [role="progressbar"]').setAttribute('aria-valuenow', '0');
    document.getElementById('progress-percent').textContent = '0%';
    document.getElementById('progress-stage-heading').textContent = '准备生成任务';
    document.getElementById('stage-text').textContent = '正在准备生成任务...';
    document.querySelectorAll('#progress-section .stage-tag').forEach(el => {
      el.classList.remove('done', 'active');
      // Hide visual stage tag when not using understanding mode
      if (el.dataset.stage === 'visual') {
        el.style.display = body.use_understanding ? '' : 'none';
      }
    });
    updateProgressSummary(body, data.id);
    showSection('progress'); pollStatus();
  } catch (e) { showError(e.message); }
  finally { btn.disabled = false; btn.innerHTML = '<span aria-hidden="true">▶</span>开始生成成片'; }
});

async function pollStatus() {
  if (!currentTaskId) return;
  try {
    const resp = await fetch(`/api/tasks/${currentTaskId}`);
    if (!resp.ok) {
      // Task not found (e.g. server restarted) — stop polling
      if (resp.status === 404) {
        showError('当前任务已中断，请重新提交。');
        return;
      }
      throw new Error(`HTTP ${resp.status}`);
    }
    const data = await resp.json();
    pollFailureCount = 0;
    updateProgress(data.stage || 'starting', data.progress || 0);
    if (data.status === 'done') { showDone(data); return; }
    if (data.status === 'failed') { showError(data.error || '生成没有完成'); return; }
    if (data.status === 'aborting') { showAborting(); pollTimer = setTimeout(pollStatus, 500); return; }
    if (data.status === 'aborted') { showAborted(); return; }
    if (data.status === 'abort_failed') { showAbortFailed(data.error); return; }
    pollTimer = setTimeout(pollStatus, 1500);
  } catch (e) {
    pollFailureCount += 1;
    if (pollFailureCount >= 2) {
      document.getElementById('stage-text').textContent = '暂时没有收到进度更新，正在继续等待...';
    }
    pollTimer = setTimeout(pollStatus, 3000);
  }
}

function showSection(name) {
  document.getElementById('brand-section').style.display = name === 'brand' ? 'block' : 'none';
  document.getElementById('config-section').classList.toggle('active', name === 'config');
  document.getElementById('progress-section').classList.toggle('active', name === 'progress');
  document.getElementById('done-section').classList.toggle('active', name === 'done');
  document.getElementById('error-section').classList.toggle('active', name === 'error');
}

function updateProgress(stage, pct) {
  const safePct = Math.max(0, Math.min(100, Number(pct) || 0));
  document.getElementById('progress-bar').style.width = safePct + '%';
  document.querySelector('#progress-section [role="progressbar"]').setAttribute('aria-valuenow', String(safePct));
  document.getElementById('progress-percent').textContent = `${safePct}%`;
  const displayStage = stage === 'complete' || (stage === 'render' && pct >= 95) ? 'quality' : stage;
  const labels = {
    starting:'正在准备生成任务',
    segments:'正在整理素材',
    transcripts:'正在识别视频内容',
    visual:'正在理解画面内容',
    strategy:'正在挑选合适片段',
    render:'正在生成最终视频',
    quality:'正在检查成片技术质量',
    complete:'成片已生成',
    aborting:'正在停止后台处理',
    aborted:'剪辑已中止',
    abort_failed:'中止未完成'
  };
  const stageLabel = labels[displayStage] || displayStage;
  document.getElementById('progress-stage-heading').textContent = stageLabel;
  document.getElementById('stage-text').textContent = `${stageLabel}，总体进度 ${safePct}%`;
  const controlStage = ['aborting', 'aborted', 'abort_failed'].includes(displayStage);
  document.querySelectorAll('#progress-section .stage-tag').forEach(el => {
    if (controlStage) return;
    const s = el.dataset.stage, order = ['starting','segments','transcripts','visual','strategy','render','quality'];
    const stageIndex = order.indexOf(displayStage);
    el.classList.toggle('done', stageIndex >= 0 && order.indexOf(s) < stageIndex);
    el.classList.toggle('active', s === displayStage);
  });
}

function setAbortVisualState(state, message) {
  const section = document.getElementById('progress-section');
  section.classList.remove('is-aborting', 'is-aborted', 'is-abort-failed');
  if (state) section.classList.add(`is-${state}`);
  const title = document.getElementById('progress-note-title');
  const text = document.getElementById('progress-note-text');
  const btn = document.getElementById('abort-btn');
  if (state === 'aborting') {
    updateProgress('aborting', document.querySelector('#progress-section [role="progressbar"]').getAttribute('aria-valuenow'));
    title.textContent = '正在确认后台进程停止';
    text.textContent = 'VCut 正在停止剪辑进程及其 FFmpeg 子进程，请稍候。';
    btn.disabled = true;
    btn.dataset.action = 'abort';
    btn.textContent = '正在中止…';
  } else if (state === 'aborted') {
    updateProgress('aborted', document.querySelector('#progress-section [role="progressbar"]').getAttribute('aria-valuenow'));
    title.textContent = '后台处理已停止';
    text.textContent = '未完成成片已清理，已上传素材和切片方案保持不变。';
    btn.disabled = false;
    btn.dataset.action = 'reset';
    btn.textContent = '返回剪辑';
  } else if (state === 'abort-failed') {
    updateProgress('abort_failed', document.querySelector('#progress-section [role="progressbar"]').getAttribute('aria-valuenow'));
    title.textContent = '无法确认后台进程已停止';
    text.textContent = message || '请再次尝试中止；任务不会被标记为已中止。';
    btn.disabled = false;
    btn.dataset.action = 'abort';
    btn.textContent = '再次中止';
  }
}

function showAborting() { setAbortVisualState('aborting'); }
function showAborted() { setAbortVisualState('aborted'); }
function showAbortFailed(message) { setAbortVisualState('abort-failed', message); }

function showDone(data) {
  showSection('done');
  const outputs = Array.isArray(data.outputs) ? data.outputs : [];
  document.getElementById('done-info').textContent =
    `品牌: ${data.brand} | 标签: ${(data.labels || []).join('、')} | 生成 ${outputs.length || 1} 个成品`;
  const recordPaths = outputs.map(item => {
    const stem = String(item.name || '').replace(/\.mp4$/i, '');
    return `artifacts/${data.brand}/runs/${stem}/review.json、render_quality.json`;
  });
  document.getElementById('quality-records').textContent = recordPaths.length
    ? `详细记录：${recordPaths.join('；')}`
    : '详细记录保存在对应输出目录的 review.json 和 render_quality.json。';
  const list = document.getElementById('download-list');
  if (outputs.length > 1) {
    list.innerHTML = outputs.map(item =>
      `<a class="btn-download" href="${escapeHtml(item.url)}" style="margin:6px;">下载版本 ${Number(item.index) || ''}</a>`
    ).join('');
  } else {
    const url = outputs[0]?.url || `/api/tasks/${currentTaskId}/download`;
    list.innerHTML = `<a class="btn-download" href="${escapeHtml(url)}">下载视频</a>`;
  }
}

function showError(msg) {
  showSection('error');
  document.getElementById('error-text').textContent = friendlyError(msg);
}

async function abortTask() {
  if (!currentTaskId) return;
  const btn = document.getElementById('abort-btn');
  if (btn.dataset.action === 'reset') { resetUI(); return; }
  showAborting();
  try {
    const resp = await fetch(`/api/tasks/${currentTaskId}/abort`, { method: 'POST' });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '中止失败'); }
    const data = await resp.json();
    if (data.status === 'aborted') { showAborted(); return; }
    if (pollTimer) clearTimeout(pollTimer);
    pollStatus();
  } catch (e) { showAbortFailed(e.message); }
}

function resetUI() {
  currentTaskId = null; selectedBrand = null; brandLabels = [];
  selectedBrandRowCount = 0;
  document.getElementById('variants-input').value = '1';
  document.getElementById('goal-input').value = '';
  document.getElementById('prompt-select').innerHTML = '<option value="">选择预设目标（可选）</option>';
  loadReviewCriteria();
  document.querySelectorAll('#mode-selector .mode-option').forEach(o => o.classList.remove('active'));
  document.querySelector('#mode-selector .mode-option[data-value="asr"]').classList.add('active');
  // Reset progress bar and stage tags
  document.getElementById('progress-bar').style.width = '0%';
  document.querySelector('#progress-section [role="progressbar"]').setAttribute('aria-valuenow', '0');
  document.getElementById('progress-percent').textContent = '0%';
  document.getElementById('progress-stage-heading').textContent = '准备生成任务';
  document.getElementById('stage-text').textContent = '正在准备生成任务...';
  document.getElementById('download-list').innerHTML = '';
  document.getElementById('quality-records').textContent = '';
  document.getElementById('progress-note-title').textContent = '本地处理进行中';
  document.getElementById('progress-note-text').textContent = '可以切换到其他工作区查看素材，但请不要关闭 VCut 服务。';
  document.getElementById('abort-btn').disabled = false;
  document.getElementById('abort-btn').dataset.action = 'abort';
  document.getElementById('abort-btn').textContent = '中止剪辑';
  document.getElementById('progress-section').classList.remove('is-aborting', 'is-aborted', 'is-abort-failed');
  pollFailureCount = 0;
  document.querySelectorAll('#progress-section .stage-tag').forEach(el => {
    el.classList.remove('done', 'active');
  });
  updateProgressSummary();
  showSection('brand'); loadBrands();
  updateWorkspaceChrome('edit');
  updateGenerationSummary();
  if (pollTimer) clearTimeout(pollTimer);
}

document.getElementById('variants-input').addEventListener('input', updateGenerationSummary);
document.getElementById('goal-input').addEventListener('input', updateGenerationSummary);
document.getElementById('unique-src-toggle').addEventListener('change', updateGenerationSummary);
updateGenerationSummary();
