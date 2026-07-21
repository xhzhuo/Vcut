
// ==================== AUTO SLICE PAGE ====================
let expandedSliceLabelIndex = 0;

async function loadAutoSliceBrands() {
  const grid = document.getElementById('auto-slice-brand-grid');
  const empty = document.getElementById('auto-slice-no-brands');
  grid.innerHTML = '';
  try {
    const resp = await fetch('/api/brands');
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '加载失败'); }
    const brands = await resp.json();
    const available = brands.filter(b => (Number(b.video_count) || 0) > 0);
    empty.style.display = available.length ? 'none' : 'block';
    available.forEach(b => {
      const card = document.createElement('div');
      const status = b.has_xlsx ? '有正式方案' : b.has_auto_xlsx ? '待确认' : b.has_slice_profile ? '有切片定义' : '可自动切片';
      card.className = 'brand-card';
      card.innerHTML = `
        <div class="brand-name">${escapeHtml(b.name)}</div>
        <div class="brand-info">${Number(b.video_count) || 0} 个视频<span class="status-pill">${escapeHtml(status)}</span></div>`;
      card.onclick = () => selectAutoSliceBrand(b.name, card);
      grid.appendChild(card);
    });
  } catch (e) {
    grid.innerHTML = `<div style="color:#ffb3b3;">${failMessage('load')}</div>`;
  }
}

async function selectAutoSliceBrand(name, cardEl = null) {
  autoSliceBrand = name;
  updateWorkspaceChrome('auto-slice');
  document.querySelectorAll('#auto-slice-brand-grid .brand-card').forEach(c => c.classList.remove('selected'));
  if (cardEl) cardEl.classList.add('selected');
  document.getElementById('auto-slice-brand-section').style.display = 'none';
  document.getElementById('auto-slice-config-section').classList.add('active');
  document.getElementById('auto-slice-summary').innerHTML = `<strong>品牌：</strong>${escapeHtml(name)}<br><strong>状态：</strong>可生成或复核自动切片方案`;
  document.getElementById('auto-slice-progress-panel').classList.remove('active');
  try {
    const profileUrl = `/api/brands/${encodeURIComponent(name)}/slice-profile`;
    const [profileResp, defaultsResp] = await Promise.all([
      fetch(profileUrl),
      fetch(`${profileUrl}?defaults=true`)
    ]);
    if (!profileResp.ok || !defaultsResp.ok) throw new Error('切片定义读取失败');
    autoSliceProfile = await profileResp.json();
    defaultSliceProfile = await defaultsResp.json();
    expandedSliceLabelIndex = autoSliceProfile.labels?.length ? 0 : null;
    renderSliceProfileForm();
    await loadAutoSliceResult(false);
  } catch (e) {
    autoSliceProfile = { labels: [] };
    defaultSliceProfile = null;
    renderSliceProfileForm();
    showToast('切片定义读取失败，请重试', 'error');
  }
}

function resetAutoSlicePage() {
  autoSliceBrand = null;
  updateWorkspaceChrome('auto-slice');
  autoSliceTaskId = null;
  autoSliceSegments = [];
  if (autoSlicePollTimer) clearTimeout(autoSlicePollTimer);
  document.getElementById('auto-slice-brand-section').style.display = 'block';
  document.getElementById('auto-slice-config-section').classList.remove('active');
  document.getElementById('auto-slice-progress-panel').classList.remove('active');
  document.getElementById('auto-slice-result-panel').classList.remove('active');
  loadAutoSliceBrands();
}

function addDefaultSliceLabels() {
  if (!defaultSliceProfile) {
    showToast('默认切片模板尚未载入，请重新选择品牌', 'error');
    return;
  }
  autoSliceProfile = JSON.parse(JSON.stringify(defaultSliceProfile));
  expandedSliceLabelIndex = autoSliceProfile.labels?.length ? 0 : null;
  renderSliceProfileForm();
}

function addSliceLabel(label = null) {
  syncSliceProfileFromForm();
  const next = label || {
    name: '新标签', intent: '', positive_criteria: [], negative_criteria: [],
    boundary_rules: { start: '', end: '' }, duration: { min_seconds: 2, max_seconds: 8 }
  };
  autoSliceProfile.labels = Array.isArray(autoSliceProfile.labels) ? autoSliceProfile.labels : [];
  autoSliceProfile.labels.push(next);
  expandedSliceLabelIndex = autoSliceProfile.labels.length - 1;
  renderSliceProfileForm();
  requestAnimationFrame(() => {
    document.querySelector(`.slice-label-card[data-index="${expandedSliceLabelIndex}"]`)?.scrollIntoView({block: 'nearest'});
  });
}

async function removeSliceLabel(index) {
  syncSliceProfileFromForm();
  const labelName = autoSliceProfile.labels[index]?.name || `标签 ${index + 1}`;
  const confirmed = await openModal({
    title: '删除标签',
    message: `确定删除“${labelName}”吗？`,
    confirmText: '删除',
    danger: true
  });
  if (confirmed !== true) return;
  autoSliceProfile.labels.splice(index, 1);
  if (!autoSliceProfile.labels.length) expandedSliceLabelIndex = null;
  else expandedSliceLabelIndex = Math.min(index, autoSliceProfile.labels.length - 1);
  renderSliceProfileForm();
}

function moveSliceLabel(index, delta) {
  syncSliceProfileFromForm();
  const target = index + delta;
  if (target < 0 || target >= autoSliceProfile.labels.length) return;
  autoSliceProfile.labels.splice(target, 0, autoSliceProfile.labels.splice(index, 1)[0]);
  expandedSliceLabelIndex = target;
  renderSliceProfileForm();
}

function toggleSliceLabel(index) {
  syncSliceProfileFromForm();
  expandedSliceLabelIndex = expandedSliceLabelIndex === index ? null : index;
  renderSliceProfileForm();
}

function renderSliceProfileForm() {
  const list = document.getElementById('slice-label-list');
  const editor = document.getElementById('slice-label-editor');
  const empty = document.getElementById('slice-editor-empty');
  const labels = Array.isArray(autoSliceProfile.labels) ? autoSliceProfile.labels : [];
  document.getElementById('slice-label-count').textContent = `${labels.length} 个`;
  list.innerHTML = labels.map((label, idx) => {
    const duration = label.duration || {};
    const isExpanded = expandedSliceLabelIndex === idx;
    const labelName = label.name || `未命名标签 ${idx + 1}`;
    const intentSummary = label.intent || '尚未填写要找的片段';
    const minSeconds = Number(duration.min_seconds || 2);
    const maxSeconds = Number(duration.max_seconds || 8);
    return `
      <div class="slice-label-card${isExpanded ? ' is-expanded' : ''}" data-index="${idx}">
        <div class="slice-label-head">
          <button class="slice-label-toggle" type="button" aria-expanded="${isExpanded}" onclick="toggleSliceLabel(${idx})">
            <span class="slice-label-order">${String(idx + 1).padStart(2, '0')}</span>
            <span class="slice-label-identity">
              <span class="slice-label-title">${escapeHtml(labelName)}</span>
              <span class="slice-label-summary">${escapeHtml(intentSummary)}</span>
            </span>
            <span class="slice-duration-chip">${minSeconds}–${maxSeconds} 秒</span>
          </button>
          <div class="slice-label-actions">
            <button class="btn-icon slice-order-btn" type="button" aria-label="上移 ${escapeHtml(labelName)}" title="上移" onclick="moveSliceLabel(${idx}, -1)" ${idx === 0 ? 'disabled' : ''}>↑</button>
            <button class="btn-icon slice-order-btn" type="button" aria-label="下移 ${escapeHtml(labelName)}" title="下移" onclick="moveSliceLabel(${idx}, 1)" ${idx === labels.length - 1 ? 'disabled' : ''}>↓</button>
          </div>
        </div>
      </div>`;
  }).join('') || '<div class="slice-list-empty">暂无标签，请新增标签或使用默认模板。</div>';

  const activeIndex = Number.isInteger(expandedSliceLabelIndex) ? expandedSliceLabelIndex : null;
  const activeLabel = activeIndex === null ? null : labels[activeIndex];
  empty.style.display = activeLabel ? 'none' : 'grid';
  if (!activeLabel) {
    editor.innerHTML = '';
    return;
  }
  const rules = activeLabel.boundary_rules || {};
  const duration = activeLabel.duration || {};
  const minSeconds = Number(duration.min_seconds || 2);
  const maxSeconds = Number(duration.max_seconds || 8);
  editor.innerHTML = `
        <div class="slice-label-body" data-index="${activeIndex}">
          <div class="slice-editor-titlebar">
            <div><span>标签 ${String(activeIndex + 1).padStart(2, '0')}</span><strong>${escapeHtml(activeLabel.name || `未命名标签 ${activeIndex + 1}`)}</strong></div>
            <button class="btn-icon danger" type="button" onclick="removeSliceLabel(${activeIndex})">删除标签</button>
          </div>
          <div class="slice-editor-section">
            <div class="slice-editor-heading"><strong>匹配要求</strong><span>说明这个标签应该选择什么内容</span></div>
            <div class="slice-grid">
              <div class="form-group"><label>标签名</label><input class="form-input slice-name" value="${escapeHtml(activeLabel.name || '')}"></div>
              <div class="form-group"><label>要找的片段</label><textarea class="form-input slice-intent" rows="2">${escapeHtml(activeLabel.intent || '')}</textarea></div>
              <div class="form-group"><label>必须满足</label><textarea class="form-input slice-positive" rows="3">${escapeHtml((activeLabel.positive_criteria || []).join('\n'))}</textarea></div>
              <div class="form-group"><label>不要选</label><textarea class="form-input slice-negative" rows="3">${escapeHtml((activeLabel.negative_criteria || []).join('\n'))}</textarea></div>
            </div>
          </div>
          <details class="slice-advanced">
            <summary><span><strong>边界与时长</strong><small>精确控制片段从哪里开始、在哪里结束</small></span><span class="slice-advanced-action">展开设置</span></summary>
            <div class="slice-advanced-body">
              <div class="slice-grid">
                <div class="form-group"><label>开始边界</label><input class="form-input slice-start-rule" value="${escapeHtml(rules.start || '')}"></div>
                <div class="form-group"><label>结束边界</label><input class="form-input slice-end-rule" value="${escapeHtml(rules.end || '')}"></div>
              </div>
              <div class="slice-range-row">
                <div class="form-group"><label>最短时长（秒）</label><input class="form-input slice-min" type="number" min="0.1" step="0.1" value="${minSeconds}"></div>
                <div class="form-group"><label>最长时长（秒）</label><input class="form-input slice-max" type="number" min="0.1" step="0.1" value="${maxSeconds}"></div>
              </div>
            </div>
          </details>
        </div>
      `;
  editor.querySelectorAll('input, textarea').forEach(control => {
    control.addEventListener('input', () => {
      syncSliceProfileFromForm();
      updateActiveSliceNav();
    });
  });
}

function linesFromText(value) {
  return String(value || '').split('\n').map(s => s.trim()).filter(Boolean);
}

function collectSliceProfileFromForm() {
  syncSliceProfileFromForm();
  return JSON.parse(JSON.stringify(autoSliceProfile));
}

function syncSliceProfileFromForm() {
  const editor = document.querySelector('.slice-label-body[data-index]');
  if (!editor) return;
  const index = Number(editor.dataset.index);
  if (!Number.isInteger(index) || !autoSliceProfile.labels?.[index]) return;
  autoSliceProfile.labels[index] = {
    name: editor.querySelector('.slice-name').value.trim(),
    intent: editor.querySelector('.slice-intent').value.trim(),
    positive_criteria: linesFromText(editor.querySelector('.slice-positive').value),
    negative_criteria: linesFromText(editor.querySelector('.slice-negative').value),
    boundary_rules: {
      start: editor.querySelector('.slice-start-rule').value.trim(),
      end: editor.querySelector('.slice-end-rule').value.trim()
    },
    duration: {
      min_seconds: Number(editor.querySelector('.slice-min').value),
      max_seconds: Number(editor.querySelector('.slice-max').value)
    }
  };
}

function updateActiveSliceNav() {
  if (!Number.isInteger(expandedSliceLabelIndex)) return;
  const label = autoSliceProfile.labels?.[expandedSliceLabelIndex];
  const card = document.querySelector(`.slice-label-card[data-index="${expandedSliceLabelIndex}"]`);
  if (!label || !card) return;
  card.querySelector('.slice-label-title').textContent = label.name || `未命名标签 ${expandedSliceLabelIndex + 1}`;
  card.querySelector('.slice-label-summary').textContent = label.intent || '尚未填写要找的片段';
  card.querySelector('.slice-duration-chip').textContent = `${Number(label.duration?.min_seconds || 2)}–${Number(label.duration?.max_seconds || 8)} 秒`;
  const editorTitle = document.querySelector('.slice-editor-titlebar strong');
  if (editorTitle) editorTitle.textContent = label.name || `未命名标签 ${expandedSliceLabelIndex + 1}`;
}

async function saveSliceProfile(showSaved = true) {
  if (!autoSliceBrand) return false;
  const profile = collectSliceProfileFromForm();
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(autoSliceBrand)}/slice-profile`, {
      method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(profile)
    });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '保存失败'); }
    autoSliceProfile = await resp.json();
    renderSliceProfileForm();
    if (showSaved) showToast('切片定义已保存');
    return true;
  } catch (e) {
    showToast(friendlyError(e.message), 'error');
    return false;
  }
}

async function startAutoSlice() {
  if (!autoSliceBrand) return;
  const saved = await saveSliceProfile(false);
  if (!saved) return;
  const btn = document.getElementById('auto-slice-start-btn');
  btn.disabled = true; btn.textContent = '正在提交...';
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(autoSliceBrand)}/auto-slice-tasks`, { method: 'POST' });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '提交失败'); }
    const data = await resp.json();
    autoSliceTaskId = data.id;
    document.getElementById('auto-slice-result-panel').classList.remove('active');
    document.getElementById('auto-slice-progress-panel').classList.add('active');
    updateAutoSliceProgress('starting', 0);
    pollAutoSliceStatus();
  } catch (e) { showToast(friendlyError(e.message), 'error'); }
  finally { btn.disabled = false; btn.textContent = '生成切片方案'; }
}

async function pollAutoSliceStatus() {
  if (!autoSliceTaskId) return;
  try {
    const resp = await fetch(`/api/auto-slice-tasks/${autoSliceTaskId}`);
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '任务丢失'); }
    const data = await resp.json();
    updateAutoSliceProgress(data.stage || 'starting', data.progress || 0);
    if (data.status === 'done') { await loadAutoSliceResult(true); return; }
    if (data.status === 'failed') {
      const msg = friendlyError(data.error || '自动切片失败');
      document.getElementById('auto-slice-stage-text').textContent = `自动切片失败：${msg}`;
      showToast(msg, 'error');
      return;
    }
    autoSlicePollTimer = setTimeout(pollAutoSliceStatus, 1500);
  } catch (e) {
    autoSlicePollTimer = setTimeout(pollAutoSliceStatus, 3000);
  }
}

function updateAutoSliceProgress(stage, pct) {
  document.getElementById('auto-slice-progress-bar').style.width = pct + '%';
  const labels = { starting:'正在准备任务', transcripts:'正在识别视频内容', shot_detect:'正在识别镜头边界', visual_queries:'正在准备视觉查询', visual_scan:'正在扫描画面线索', candidates:'正在生成文本候选', visual_candidates:'正在生成视觉候选', label_match:'正在匹配标签', refine:'正在精修边界', xlsx:'正在输出切片方案', complete:'切片方案已生成' };
  document.getElementById('auto-slice-stage-text').textContent = (labels[stage] || stage) + ` (${pct}%)`;
  const order = ['starting','transcripts','shot_detect','visual_queries','visual_scan','candidates','visual_candidates','label_match','refine','xlsx'];
  document.querySelectorAll('[data-auto-stage]').forEach(el => {
    const s = el.dataset.autoStage;
    el.classList.toggle('done', order.indexOf(s) < order.indexOf(stage));
    el.classList.toggle('active', s === stage);
  });
}

async function loadAutoSliceResult(showToastOnDone = false) {
  if (!autoSliceBrand) return;
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(autoSliceBrand)}/auto-slice/result`, {cache:'no-cache'});
    if (!resp.ok) return;
    const data = await resp.json();
    autoSliceSegments = Array.isArray(data.segments) ? data.segments : [];
    renderAutoSliceResult(data);
    document.getElementById('auto-slice-result-panel').classList.add('active');
    if (showToastOnDone) showToast('自动切片方案已生成');
  } catch (e) { console.error('loadAutoSliceResult failed', e); }
}

function renderAutoSliceResult(data = {}) {
  const body = document.getElementById('auto-slice-result-body');
  document.getElementById('auto-slice-result-status').textContent = `${autoSliceSegments.length} 个片段 · ${escapeHtml(data.xlsx_name || '切片方案.auto.xlsx')}`;
  body.innerHTML = autoSliceSegments.map((seg, idx) => {
    const dur = Number(seg.end) - Number(seg.start);
    return `<tr data-index="${idx}">
      <td>${idx + 1}</td>
      <td>${escapeHtml(seg.video_file || seg.video || '')}</td>
      <td>${escapeHtml(seg.label || '')}</td>
      <td><input class="slice-row-start" type="number" step="0.001" min="0" value="${Number(seg.start || 0)}"></td>
      <td><input class="slice-row-end" type="number" step="0.001" min="0" value="${Number(seg.end || 0)}"></td>
      <td>${Number.isFinite(dur) ? dur.toFixed(1) + 's' : '-'}</td>
      <td>${Number(seg.confidence || 0).toFixed(2)}</td>
      <td>${escapeHtml(seg.boundary_method || '')}</td>
      <td class="reason-cell">${escapeHtml(seg.reason || '')}</td>
      <td><button class="btn-delete-file" onclick="deleteAutoSliceRow(${idx})">&times;</button></td>
    </tr>`;
  }).join('') || '<tr><td colspan="10" style="color:#888;">暂无自动切片结果</td></tr>';
}

function collectAutoSliceResultRows() {
  return [...document.querySelectorAll('#auto-slice-result-body tr[data-index]')].map(row => {
    const idx = Number(row.dataset.index);
    const source = autoSliceSegments[idx] || {};
    return { ...source, start: Number(row.querySelector('.slice-row-start').value), end: Number(row.querySelector('.slice-row-end').value) };
  });
}

function deleteAutoSliceRow(index) {
  autoSliceSegments.splice(index, 1);
  renderAutoSliceResult({xlsx_name:'切片方案.auto.xlsx'});
}

async function saveAutoSliceResult() {
  if (!autoSliceBrand) return;
  const segments = collectAutoSliceResultRows();
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(autoSliceBrand)}/auto-slice/result`, {
      method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({segments})
    });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '保存失败'); }
    const data = await resp.json();
    autoSliceSegments = data.segments || [];
    renderAutoSliceResult(data);
    showToast('自动切片方案已保存');
  } catch (e) { showToast(friendlyError(e.message), 'error'); }
}

async function confirmAutoSlice(overwrite) {
  if (!autoSliceBrand) return;
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(autoSliceBrand)}/auto-slice/confirm`, {
      method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({overwrite: !!overwrite})
    });
    if (resp.status === 409 && !overwrite) {
      if (await openModal({ title:'覆盖正式切片方案', message:'正式切片方案已存在，是否用自动切片方案覆盖？', confirmText:'覆盖' }) === true) {
        return confirmAutoSlice(true);
      }
      return;
    }
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '确认失败'); }
    showToast('已设为正式切片方案');
    loadBrands();
    loadManageBrands();
  } catch (e) { showToast(friendlyError(e.message), 'error'); }
}
