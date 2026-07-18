
// ==================== EDIT PAGE ====================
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
    document.getElementById('config-summary').innerHTML =
      `<strong>品牌：</strong>${escapeHtml(name)}<br><strong>标签：</strong>${brandLabels.map(escapeHtml).join('、')}<br><strong>素材行数：</strong>${Number(data.row_count) || 0}`;
    renderLabelTags();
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
    tag.textContent = label;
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
}

document.getElementById('back-btn').addEventListener('click', () => showSection('brand'));

function selectMode(el) {
  el.parentElement.querySelectorAll('.mode-option').forEach(o => o.classList.remove('active'));
  el.classList.add('active');
}

document.getElementById('start-btn').addEventListener('click', async () => {
  if (!selectedBrand || brandLabels.length === 0) return;
  const btn = document.getElementById('start-btn');
  btn.disabled = true; btn.textContent = '正在提交...';
  const variants = parseInt(document.getElementById('variants-input').value, 10) || 1;
  if (variants < 1 || variants > 10) {
    showError('生成变体数量必须在 1 到 10 之间');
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
  body.selection_optimizer = document.querySelector('#selection-mode-selector .mode-option.active')?.dataset.value === 'optimized';
  try {
    const resp = await fetch('/api/tasks', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body) });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '请求失败'); }
    const data = await resp.json();
    currentTaskId = data.id;
    pollFailureCount = 0;
    document.getElementById('progress-title').textContent = `正在剪辑 - ${selectedBrand}`;
    // Reset progress bar before showing progress section
    document.getElementById('progress-bar').style.width = '0%';
    document.getElementById('stage-text').textContent = '正在准备生成任务...';
    document.querySelectorAll('.stage-tag').forEach(el => {
      el.classList.remove('done', 'active');
      // Hide visual stage tag when not using understanding mode
      if (el.dataset.stage === 'visual') {
        el.style.display = body.use_understanding ? '' : 'none';
      }
    });
    showSection('progress'); pollStatus();
  } catch (e) { showError(e.message); }
  finally { btn.disabled = false; btn.textContent = '开始生成成片'; }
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
    if (data.status === 'aborted') { showError('剪辑已中止'); return; }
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
  document.getElementById('progress-bar').style.width = pct + '%';
  const labels = {
    starting:'正在准备生成任务',
    segments:'正在整理素材',
    transcripts:'正在识别视频内容',
    visual:'正在理解画面内容',
    strategy:'正在挑选合适片段',
    render:'正在生成最终视频',
    complete:'成片已生成'
  };
  document.getElementById('stage-text').textContent = (labels[stage] || stage) + ` (${pct}%)`;
  document.querySelectorAll('.stage-tag').forEach(el => {
    const s = el.dataset.stage, order = ['starting','segments','transcripts','visual','strategy','render'];
    el.classList.toggle('done', order.indexOf(s) < order.indexOf(stage));
    el.classList.toggle('active', s === stage);
  });
}

function showDone(data) {
  showSection('done');
  const outputs = Array.isArray(data.outputs) ? data.outputs : [];
  document.getElementById('done-info').textContent =
    `品牌: ${data.brand} | 标签: ${(data.labels || []).join('、')} | 生成 ${outputs.length || 1} 个成品`;
  const list = document.getElementById('download-list');
  if (outputs.length > 1) {
    list.innerHTML = outputs.map(item =>
      `<a class="btn-download" href="${escapeHtml(item.url)}" style="margin:6px;">下载变体 ${Number(item.index) || ''}</a>`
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
  btn.disabled = true; btn.textContent = '中止中...';
  try {
    const resp = await fetch(`/api/tasks/${currentTaskId}/abort`, { method: 'POST' });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '中止失败'); }
    showError('剪辑已中止');
  } catch (e) { showError(e.message); }
  finally { btn.disabled = false; btn.textContent = '中止剪辑'; }
}

function resetUI() {
  currentTaskId = null; selectedBrand = null; brandLabels = [];
  document.getElementById('variants-input').value = '1';
  document.getElementById('goal-input').value = '';
  document.getElementById('prompt-select').innerHTML = '<option value="">选择预设目标（可选）</option>';
  loadReviewCriteria();
  document.querySelectorAll('#mode-selector .mode-option').forEach(o => o.classList.remove('active'));
  document.querySelector('#mode-selector .mode-option[data-value="asr"]').classList.add('active');
  document.querySelectorAll('#selection-mode-selector .mode-option').forEach(o => o.classList.remove('active'));
  document.querySelector('#selection-mode-selector .mode-option[data-value="standard"]').classList.add('active');
  // Reset progress bar and stage tags
  document.getElementById('progress-bar').style.width = '0%';
  document.getElementById('stage-text').textContent = '正在准备生成任务...';
  document.getElementById('download-list').innerHTML = '';
  pollFailureCount = 0;
  document.querySelectorAll('.stage-tag').forEach(el => {
    el.classList.remove('done', 'active');
  });
  showSection('brand'); loadBrands();
  if (pollTimer) clearTimeout(pollTimer);
}
