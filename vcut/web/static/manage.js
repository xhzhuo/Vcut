
// ==================== MANAGE PAGE ====================
let manageExpandedBrand = null;

function findBrandRow(brand) {
  return [...document.querySelectorAll('.brand-row')].find(el => el.dataset.brand === brand);
}

function findBrandPanel(brand, type) {
  return [...document.querySelectorAll('.file-panel')].find(
    el => el.dataset.brand === brand && el.dataset.panelType === type
  );
}

async function loadManageBrands() {
  try {
    const resp = await fetch('/api/brands');
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '加载失败'); }
    const brands = await resp.json();
    const list = document.getElementById('manage-brand-list');
    list.innerHTML = '';

    brands.forEach(b => {
      const row = document.createElement('div');
      row.className = 'brand-row';
      row.dataset.brand = b.name;
      row.innerHTML = `
        <div class="brand-row-left">
          <span class="brand-row-name">${escapeHtml(b.name)}</span>
          <span class="brand-row-meta">${Number(b.video_count) || 0} 个视频${b.has_xlsx ? ' · 有正式切片方案' : b.has_auto_xlsx ? ' · 待确认自动切片方案' : b.has_slice_profile ? ' · 有切片定义' : ''}</span>
        </div>
        <div class="brand-actions">
          <button class="btn-icon" onclick='event.stopPropagation(); toggleFilePanel(${jsArg(b.name)})'>文件</button>
          <button class="btn-icon" onclick='event.stopPropagation(); togglePromptPanel(${jsArg(b.name)})'>目标预设</button>
          <button class="btn-icon danger" onclick='event.stopPropagation(); deleteBrand(${jsArg(b.name)})'>删除</button>
        </div>
      `;
      row.onclick = () => toggleFilePanel(b.name);
      list.appendChild(row);

      const panel = document.createElement('div');
      panel.className = 'file-panel';
      panel.dataset.panelType = 'files';
      panel.dataset.brand = b.name;
      panel.innerHTML = '<div style="color:#888; font-size:13px;">加载中...</div>';
      list.appendChild(panel);

      const promptPanel = document.createElement('div');
      promptPanel.className = 'file-panel';
      promptPanel.dataset.panelType = 'prompts';
      promptPanel.dataset.brand = b.name;
      promptPanel.innerHTML = '<div style="color:#888; font-size:13px;">加载中...</div>';
      list.appendChild(promptPanel);
    });

    if (brands.length === 0) {
      list.innerHTML = '<div style="color:#666; text-align:center; padding:40px 0;">暂无品牌，请在上方创建</div>';
    }
  } catch (e) {
    console.error('Failed to load brands', e);
  }
}

async function toggleFilePanel(brand) {
  const panel = findBrandPanel(brand, 'files');
  const row = findBrandRow(brand);
  if (!panel || !row) return;

  if (manageExpandedBrand === brand) {
    panel.classList.remove('active');
    row.classList.remove('expanded');
    manageExpandedBrand = null;
    return;
  }

  // Close previous
  if (manageExpandedBrand) {
    const prev = findBrandPanel(manageExpandedBrand, 'files');
    const prevRow = findBrandRow(manageExpandedBrand);
    if (prev) prev.classList.remove('active');
    if (prevRow) prevRow.classList.remove('expanded');
  }

  manageExpandedBrand = brand;
  panel.classList.add('active');
  row.classList.add('expanded');

  // Load files
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/files`);
    const files = await resp.json();
    renderFilePanel(brand, files);
  } catch (e) {
    panel.innerHTML = `<div style="color:#ffb3b3; font-size:13px;">${failMessage('load')}</div>`;
  }
}

function renderFilePanel(brand, files) {
  const panel = findBrandPanel(brand, 'files');
  if (!panel) return;
  let html = '';

  files.forEach(f => {
    const typeClass = (f.type === 'xlsx' || f.type === 'auto_xlsx' || f.type === 'profile') ? 'xlsx' : f.type === 'video' ? 'video' : '';
    const typeLabel = f.type === 'auto_xlsx' ? '自动切片方案' : f.type === 'xlsx' ? '正式切片方案' : f.type === 'profile' ? '切片定义' : f.type;
    html += `
      <div class="file-row">
        <div>
          <span class="file-name">${escapeHtml(f.name)}</span>
          <span class="file-size">${Number(f.size_mb) || 0} MB</span>
          <span class="file-type ${typeClass}">${escapeHtml(typeLabel)}</span>
        </div>
        <button class="btn-delete-file" onclick='deleteFile(${jsArg(brand)}, ${jsArg(f.name)})' title="删除">&times;</button>
      </div>
    `;
  });

  if (files.length === 0) {
    html = '<div style="color:#666; font-size:13px; padding:8px 0;">暂无文件</div>';
  }

  html += `
    <div class="upload-row">
      <label class="upload-btn">
        上传视频、切片方案或切片定义 (.mp4 / .xlsx / .json)
        <input type="file" accept=".mp4,.mov,.avi,.mkv,.xlsx,.json,.MP4,.MOV,.AVI,.MKV,.XLSX,.JSON" onchange='uploadFile(${jsArg(brand)}, this)'>
      </label>
    </div>
  `;

  panel.innerHTML = html;
}

async function uploadFile(brand, input) {
  const file = input.files[0];
  if (!file) return;
  const form = new FormData();
  form.append('file', file);
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/files`, { method: 'POST', body: form });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail); }
    // Refresh
    toggleFilePanel(brand);
    setTimeout(() => toggleFilePanel(brand), 100);
    loadManageBrands();
    showToast('上传成功');
  } catch (e) {
    showToast(failMessage('upload'), 'error');
  }
  input.value = '';
}

async function deleteFile(brand, filename) {
  if (!await confirmAction(`确定删除「${filename}」吗？删除后无法在页面中恢复。`)) return;
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/files/${encodeURIComponent(filename)}`, { method: 'DELETE' });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail); }
    toggleFilePanel(brand);
    setTimeout(() => toggleFilePanel(brand), 100);
    loadManageBrands();
    showToast('删除成功');
  } catch (e) {
    showToast(failMessage('delete'), 'error');
  }
}

// ==================== PROMPT MANAGEMENT ====================
let manageExpandedPrompt = null;

async function togglePromptPanel(brand) {
  const panel = findBrandPanel(brand, 'prompts');
  const row = findBrandRow(brand);
  if (!panel || !row) return;

  if (manageExpandedPrompt === brand) {
    panel.classList.remove('active');
    row.classList.remove('expanded');
    manageExpandedPrompt = null;
    return;
  }

  if (manageExpandedPrompt) {
    const prev = findBrandPanel(manageExpandedPrompt, 'prompts');
    const prevRow = findBrandRow(manageExpandedPrompt);
    if (prev) prev.classList.remove('active');
    if (prevRow) prevRow.classList.remove('expanded');
  }

  // Close file panel too
  if (manageExpandedBrand) {
    const fp = findBrandPanel(manageExpandedBrand, 'files');
    const fr = findBrandRow(manageExpandedBrand);
    if (fp) fp.classList.remove('active');
    if (fr) fr.classList.remove('expanded');
    manageExpandedBrand = null;
  }

  manageExpandedPrompt = brand;
  panel.classList.add('active');
  row.classList.add('expanded');

  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/prompts`);
    const prompts = await resp.json();
    renderPromptPanel(brand, prompts);
  } catch (e) {
    panel.innerHTML = `<div style="color:#ffb3b3; font-size:13px;">${failMessage('load')}</div>`;
  }
}

function renderPromptPanel(brand, prompts) {
  const panel = findBrandPanel(brand, 'prompts');
  if (!panel) return;
  let html = '';

  prompts.forEach(p => {
    html += `
      <div class="file-row" id="prompt-row-${p.id}" style="align-items:flex-start;">
        <div style="flex:1; min-width:0;">
          <div style="font-weight:500; margin-bottom:4px;">${escapeHtml(p.name)}</div>
          <div style="font-size:12px; color:#888; white-space:pre-wrap; word-break:break-all;">${escapeHtml(p.content)}</div>
        </div>
        <div style="display:flex; gap:6px; flex-shrink:0; margin-left:8px;">
          <button class="btn-icon" onclick='editPrompt(${jsArg(brand)}, ${jsArg(p.id)}, ${jsArg(p.name)}, ${jsArg(p.content)})'>编辑</button>
          <button class="btn-icon danger" onclick='deletePrompt(${jsArg(brand)}, ${jsArg(p.id)})'>删除</button>
        </div>
      </div>`;
  });

  if (prompts.length === 0) {
    html = '<div style="color:#888; font-size:13px; padding:8px 0;">暂无目标预设</div>';
  }

  html += `
    <div style="margin-top:10px; border-top:1px solid rgba(255,255,255,0.06); padding-top:10px;">
      <div style="font-size:13px; color:#aaa; margin-bottom:8px;">添加目标预设</div>
      <input class="form-input" data-role="new-prompt-name" placeholder="名称，例如：卖点突出型广告" style="margin-bottom:6px;">
      <textarea class="form-input" data-role="new-prompt-content" rows="3" placeholder="目标内容" style="margin-bottom:6px;"></textarea>
      <button class="btn-sm btn-primary" style="background:#4a9eff;color:#fff;" onclick='addPrompt(${jsArg(brand)})'>添加</button>
    </div>`;

  panel.innerHTML = html;
}

async function addPrompt(brand) {
  const panel = findBrandPanel(brand, 'prompts');
  const name = panel?.querySelector('[data-role="new-prompt-name"]')?.value.trim() || '';
  const content = panel?.querySelector('[data-role="new-prompt-content"]')?.value.trim() || '';
  if (!name || !content) { showToast('名称和内容不能为空。', 'error'); return; }
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/prompts`, {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ name, content })
    });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail); }
    togglePromptPanel(brand);
    setTimeout(() => togglePromptPanel(brand), 100);
    showToast('添加成功');
  } catch (e) { showToast(failMessage('save'), 'error'); }
}

function editPrompt(brand, pid, name, content) {
  const row = document.getElementById(`prompt-row-${pid}`);
  if (!row) return;
  row.innerHTML = `
    <div style="flex:1; min-width:0;">
      <input class="form-input" id="edit-prompt-name-${pid}" value="${escapeHtml(name)}" style="margin-bottom:6px; font-size:13px;">
      <textarea class="form-input" id="edit-prompt-content-${pid}" rows="4" style="font-size:13px;">${escapeHtml(content)}</textarea>
    </div>
    <div style="display:flex; gap:6px; flex-shrink:0; margin-left:8px; align-self:flex-end;">
      <button class="btn-sm btn-primary" style="background:#4a9eff;color:#fff;" onclick='savePrompt(${jsArg(brand)}, ${jsArg(pid)})'>保存</button>
      <button class="btn-sm" style="background:#333;color:#ccc;" onclick='togglePromptPanel(${jsArg(brand)}); setTimeout(() => togglePromptPanel(${jsArg(brand)}), 100);'>取消</button>
    </div>`;
  document.getElementById(`edit-prompt-content-${pid}`).focus();
}

async function savePrompt(brand, pid) {
  const nameEl = document.getElementById(`edit-prompt-name-${pid}`);
  const contentEl = document.getElementById(`edit-prompt-content-${pid}`);
  if (!nameEl || !contentEl) return;
  const newName = nameEl.value.trim();
  const newContent = contentEl.value.trim();
  if (!newName || !newContent) { showToast('名称和内容不能为空。', 'error'); return; }
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/prompts/${pid}`, {
      method: 'PUT', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ name: newName, content: newContent })
    });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail); }
    togglePromptPanel(brand);
    setTimeout(() => togglePromptPanel(brand), 100);
    showToast('保存成功');
  } catch (e) { showToast(failMessage('save'), 'error'); }
}

async function deletePrompt(brand, pid) {
  if (!await confirmAction('确定删除这个目标预设吗？')) return;
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/prompts/${pid}`, { method: 'DELETE' });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '删除失败'); }
    togglePromptPanel(brand);
    setTimeout(() => togglePromptPanel(brand), 100);
    showToast('删除成功');
  } catch (e) { showToast(failMessage('delete'), 'error'); }
}

async function createBrand() {
  const input = document.getElementById('new-brand-input');
  const name = input.value.trim();
  if (!name) return;
  try {
    const resp = await fetch('/api/brands', { method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({ name }) });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail); }
    input.value = '';
    loadManageBrands();
    showToast('品牌已创建');
  } catch (e) {
    showToast(failMessage('create'), 'error');
  }
}

async function deleteBrand(brand) {
  if (!await confirmAction(`确定删除品牌「${brand}」及其所有文件吗？此操作无法在页面中恢复。`)) return;
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}`, { method: 'DELETE' });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail); }
    manageExpandedBrand = null;
    loadManageBrands();
    showToast('品牌已删除');
  } catch (e) {
    showToast(failMessage('delete'), 'error');
  }
}

// ==================== STORAGE ====================
function _renderStorageBar(containerId, usedMb, limitMb, label) {
  const el = document.getElementById(containerId);
  if (!el) return;
  const pct = limitMb > 0 ? Math.min(100, (usedMb / limitMb) * 100) : 0;
  const cls = pct >= 90 ? 'full' : pct >= 70 ? 'warn' : 'ok';
  const usedStr = usedMb >= 1024 ? (usedMb / 1024).toFixed(1) + ' GB' : Math.round(usedMb) + ' MB';
  const limitStr = limitMb >= 1024 ? (limitMb / 1024).toFixed(0) + ' GB' : Math.round(limitMb) + ' MB';
  el.innerHTML = `
    <div style="display:flex;justify-content:space-between;margin-bottom:2px;">
      <span>${label} 存储</span><span class="bar-value">${usedStr} / ${limitStr}</span>
    </div>
    <div class="bar-row">
      <div class="bar-track"><div class="bar-fill ${cls}" style="width:${pct}%"></div></div>
    </div>`;
}

async function loadStorage() {
  try {
    const resp = await fetch('/api/storage');
    const d = await resp.json();
    _renderStorageBar('storage-inputs', d.inputs.used_mb, d.inputs.limit_mb, '素材');
    _renderStorageBar('storage-output', d.output.used_mb, d.output.limit_mb, '成品');
  } catch (e) { console.error('loadStorage failed', e); }
}

// ==================== PROMPTS ====================
let brandPrompts = [];
let brandReviewCriteria = [];
let defaultReviewCriteria = '';

async function loadPrompts(brand) {
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/prompts`);
    brandPrompts = await resp.json();
    const sel = document.getElementById('prompt-select');
    sel.innerHTML = '<option value="">选择预设目标（可选）</option>';
    brandPrompts.forEach(p => {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = p.name;
      sel.appendChild(opt);
    });
  } catch (e) { console.error('loadPrompts failed', e); }
}

function applyPrompt() {
  const pid = document.getElementById('prompt-select').value;
  if (!pid) return;
  const p = brandPrompts.find(x => x.id === pid);
  if (p) document.getElementById('goal-input').value = p.content;
}

async function loadReviewCriteria() {
  const status = document.getElementById('review-criteria-status');
  if (status) status.textContent = '正在加载默认内容审核标准...';
  try {
    const resp = await fetch('/api/review/criteria');
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '加载失败'); }
    brandReviewCriteria = await resp.json();
    const sel = document.getElementById('review-criteria-select');
    sel.innerHTML = '';
    brandReviewCriteria.forEach(item => {
      const opt = document.createElement('option');
      opt.value = item.id;
      opt.textContent = item.name;
      sel.appendChild(opt);
    });
    const defaultItem = brandReviewCriteria.find(item => item.id === '__default__') || brandReviewCriteria[0];
    defaultReviewCriteria = defaultItem ? defaultItem.content : '';
    if (defaultItem) {
      sel.value = defaultItem.id;
      document.getElementById('review-criteria-input').value = defaultItem.content;
    }
    if (status) status.textContent = `已加载 ${brandReviewCriteria.length} 个内容审核标准`;
  } catch (e) {
    console.error('loadReviewCriteria failed', e);
    if (status) status.textContent = '内容审核标准加载失败，请稍后重试。';
  }
}

function applyReviewCriteria() {
  const pid = document.getElementById('review-criteria-select').value;
  const item = brandReviewCriteria.find(x => x.id === pid);
  if (item) document.getElementById('review-criteria-input').value = item.content;
}

function resetReviewCriteria() {
  const sel = document.getElementById('review-criteria-select');
  sel.value = '__default__';
  document.getElementById('review-criteria-input').value = defaultReviewCriteria;
}

async function saveCurrentReviewCriteria() {
  const content = document.getElementById('review-criteria-input').value.trim();
  if (!content) { showToast('内容审核标准不能为空。', 'error'); return; }
  const name = await askText('保存内容审核标准', '给这套内容审核标准起一个名称，后续可以直接复用。', '例如：高连贯性广告审核');
  if (!name || !name.trim()) return;
  try {
    const resp = await fetch('/api/review/criteria', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ name: name.trim(), content }),
    });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '保存失败'); }
    const saved = await resp.json();
    await loadReviewCriteria();
    document.getElementById('review-criteria-select').value = saved.id;
    applyReviewCriteria();
    showToast('内容审核标准已保存');
  } catch (e) { showToast(failMessage('save'), 'error'); }
}

async function updateCurrentReviewCriteria() {
  const pid = document.getElementById('review-criteria-select').value;
  const item = brandReviewCriteria.find(x => x.id === pid);
  if (!item || item.readonly || pid === '__default__') {
    showToast('默认内容审核标准不能更新，请先保存为新的预设。', 'error');
    return;
  }
  const content = document.getElementById('review-criteria-input').value.trim();
  if (!content) { showToast('内容审核标准不能为空。', 'error'); return; }
  try {
    const resp = await fetch(`/api/review/criteria/${pid}`, {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ name: item.name, content }),
    });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '更新失败'); }
    await loadReviewCriteria();
    document.getElementById('review-criteria-select').value = pid;
    applyReviewCriteria();
    showToast('内容审核标准已更新');
  } catch (e) { showToast(failMessage('save'), 'error'); }
}

async function deleteCurrentReviewCriteria() {
  const pid = document.getElementById('review-criteria-select').value;
  const item = brandReviewCriteria.find(x => x.id === pid);
  if (!item || item.readonly || pid === '__default__') {
    showToast('默认内容审核标准不能删除。', 'error');
    return;
  }
  if (!await confirmAction(`确定删除内容审核标准「${item.name}」吗？`)) return;
  try {
    const resp = await fetch(`/api/review/criteria/${pid}`, { method: 'DELETE' });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '删除失败'); }
    await loadReviewCriteria();
    showToast('内容审核标准已删除');
  } catch (e) { showToast(failMessage('delete'), 'error'); }
}
