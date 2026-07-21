
// ==================== OUTPUT PAGE ====================
async function loadOutputBrandSelect() {
  const resp = await fetch('/api/brands');
  if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '加载失败'); }
  const brands = await resp.json();
  const sel = document.getElementById('output-brand-select');
  const current = sel.value;
  sel.innerHTML = '<option value="">选择品牌查看成品</option>';
  brands.forEach(b => {
    const opt = document.createElement('option');
    opt.value = b.name;
    opt.textContent = b.name;
    if (b.name === current) opt.selected = true;
    sel.appendChild(opt);
  });
  updateWorkspaceChrome('output');
  if (sel.value) loadOutputs();
}

function planDuration(plan) {
  if (!Array.isArray(plan)) return null;
  const total = plan.reduce((sum, item) => {
    const dur = item.duration ?? (Number(item.end) - Number(item.start));
    return Number.isFinite(dur) && dur > 0 ? sum + dur : sum;
  }, 0);
  return total > 0 ? total : null;
}

function uniqueText(values, limit = 4) {
  const clean = [...new Set(values.filter(Boolean).map(v => String(v)))];
  if (clean.length === 0) return '暂无';
  const visible = clean.slice(0, limit).map(escapeHtml).join('、');
  return clean.length > limit ? `${visible} 等` : visible;
}

function outputSummary(v) {
  const plan = Array.isArray(v.plan) ? v.plan : [];
  const duration = planDuration(plan);
  const labels = uniqueText(plan.map(item => item.label));
  const sources = uniqueText(plan.map(item => item.video_id), 3);
  const reasons = uniqueText(plan.map(item => item.reason), 2);
  return {
    durationText: duration ? fmtTime(duration) : '未知',
    clipCountText: plan.length ? `${plan.length} 个` : '暂无',
    labels,
    sources,
    reasons,
    feedbackText: v.feedback ? '已评价' : '未评价'
  };
}

async function loadOutputs() {
  const brand = document.getElementById('output-brand-select').value;
  const list = document.getElementById('output-list');
  updateWorkspaceChrome('output');
  if (!brand) { list.innerHTML = ''; return; }

  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/outputs`, {cache: 'no-cache'});
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail || '加载失败'); }
    const outputs = await resp.json();

    if (outputs.length === 0) {
      list.innerHTML = '<div style="color:#666; text-align:center; padding:40px 0;">该品牌暂无成品视频</div>';
      return;
    }

    list.innerHTML = '';
    outputs.forEach((v, idx) => {
      const card = document.createElement('div');
      card.className = 'output-card';

      // Header
      const header = document.createElement('div');
      header.className = 'output-header';
      const summary = outputSummary(v);
      header.innerHTML = `
        <div style="min-width:0; flex:1;">
          <div class="output-name">${escapeHtml(v.name)}</div>
          <div class="output-meta">
            <span class="output-pill">${Number(v.size_mb) || 0} MB</span>
            <span class="output-pill">预计时长 ${escapeHtml(summary.durationText)}</span>
            <span class="output-pill">${escapeHtml(v.created_at || '生成时间未知')}</span>
            <span class="output-pill">${summary.feedbackText}</span>
          </div>
        </div>
        <div class="output-actions">
          <button class="btn-icon" onclick="event.stopPropagation(); window.open('/api/brands/${encodeURIComponent(brand)}/outputs/${encodeURIComponent(v.name)}/download')">下载</button>
          <button class="btn-icon" onclick='event.stopPropagation(); renameOutput(${jsArg(brand)}, ${jsArg(v.name)})'>重命名</button>
          <button class="btn-icon danger" onclick='event.stopPropagation(); deleteOutput(${jsArg(brand)}, ${jsArg(v.name)})'>删除</button>
        </div>
      `;
      header.onclick = () => toggleOutputBody(idx);
      card.appendChild(header);

      // Body
      const body = document.createElement('div');
      body.className = 'output-body';
      body.id = `output-body-${idx}`;

      // Edit plan
      let planHtml = '';
      if (v.plan && Array.isArray(v.plan) && v.plan.length > 0) {
        try {
          const rows = v.plan.map((item, i) => {
            const dur = (item.duration || (item.end - item.start));
            const durStr = (typeof dur === 'number' && !isNaN(dur)) ? dur.toFixed(1) + 's' : '-';
            return '<tr>'
              + '<td>' + (i + 1) + '</td>'
              + '<td>' + escapeHtml(item.video_id || '-') + '</td>'
              + '<td>' + fmtTime(item.start) + ' - ' + fmtTime(item.end) + '</td>'
              + '<td>' + durStr + '</td>'
              + '<td><span class="plan-role">' + escapeHtml(item.label || '-') + '</span></td>'
              + '<td class="plan-reason">' + escapeHtml(item.reason || '-') + '</td>'
              + '</tr>';
          }).join('');
          planHtml = '<div style="margin-bottom:12px;">'
            + '<div style="font-size:13px;font-weight:600;margin-bottom:8px;color:#aaa;">详细剪辑方案</div>'
            + '<div class="table-scroll">'
            + '<table class="plan-table">'
            + '<tr><th>#</th><th>来源视频</th><th>时间</th><th>时长</th><th>标签</th><th>选取理由</th></tr>'
            + rows
            + '</table></div></div>';
        } catch (planErr) {
          planHtml = '<div style="color:#ffb3b3;font-size:13px;">详细方案暂时无法展示。</div>';
        }
      } else {
        planHtml = '<div style="color:#666;font-size:13px;margin-bottom:12px;">暂无详细方案</div>';
      }

      // Feedback form
      const fb = v.feedback || {};
      const fbTags = ['节奏好', '内容准确', '画面流畅', '转场自然', '需要改进', '节奏拖沓', '内容不准', '画面跳跃'];
      const selectedTags = fb.tags || [];

      const summaryHtml = `
        <div class="output-summary">
          <div style="font-size:13px;font-weight:600;color:#ddd;margin-bottom:8px;">成片摘要</div>
          <div class="summary-grid">
            <div><span class="summary-label">预计时长</span>${escapeHtml(summary.durationText)}</div>
            <div><span class="summary-label">使用片段</span>${escapeHtml(summary.clipCountText)}</div>
            <div><span class="summary-label">片段顺序</span>${summary.labels}</div>
            <div><span class="summary-label">主要来源</span>${summary.sources}</div>
            <div><span class="summary-label">评价状态</span>${escapeHtml(summary.feedbackText)}</div>
            <div><span class="summary-label">主要内容</span>${summary.reasons}</div>
          </div>
        </div>`;

      body.innerHTML = summaryHtml + planHtml + `
        <div class="feedback-section">
          <div class="feedback-title">评价反馈</div>
          <div class="rating-stars" id="stars-${idx}">
            ${[1,2,3,4,5].map(n => `<button class="star ${n <= (fb.rating||0) ? 'filled' : ''}" onclick="setRating(${idx},${n})">&#9733;</button>`).join('')}
          </div>
          <div class="feedback-tags" id="fbtags-${idx}">
            ${fbTags.map(t => `<span class="feedback-tag ${selectedTags.includes(t) ? 'selected' : ''}" onclick="toggleFbTag(this)" data-tag="${escapeHtml(t)}">${escapeHtml(t)}</span>`).join('')}
          </div>
          <textarea class="feedback-textarea" id="fbtext-${idx}" placeholder="输入对这个视频的意见和建议...">${escapeHtml(fb.comment || '')}</textarea>
          <div style="display:flex;align-items:center;gap:12px;">
            <button class="btn-feedback" onclick='submitFeedback(${jsArg(brand)}, ${jsArg(v.name)}, ${idx})'>提交反馈</button>
            <span class="feedback-saved" id="fbsaved-${idx}">已保存</span>
          </div>
        </div>
      `;

      card.appendChild(body);
      list.appendChild(card);
    });
  } catch (e) {
    list.innerHTML = `<div style="color:#ffb3b3;">${failMessage('load')}</div>`;
  }
}

function fmtTime(sec) {
  if (sec == null) return '-';
  const m = Math.floor(sec / 60);
  const s = (sec % 60).toFixed(1);
  return m > 0 ? `${m}:${s.padStart(4,'0')}` : `${s}s`;
}

function toggleOutputBody(idx) {
  const body = document.getElementById(`output-body-${idx}`);
  body.classList.toggle('active');
}

function setRating(idx, n) {
  const stars = document.querySelectorAll(`#stars-${idx} .star`);
  stars.forEach((s, i) => s.classList.toggle('filled', i < n));
}

function toggleFbTag(el) {
  el.classList.toggle('selected');
}

async function submitFeedback(brand, filename, idx) {
  const rating = document.querySelectorAll(`#stars-${idx} .star.filled`).length;
  const comment = document.getElementById(`fbtext-${idx}`).value;
  const tags = [...document.querySelectorAll(`#fbtags-${idx} .feedback-tag.selected`)].map(el => el.dataset.tag);

  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/outputs/${encodeURIComponent(filename)}/feedback`, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ rating, comment, tags }),
    });
    if (!resp.ok) throw new Error('保存失败');
    const saved = document.getElementById(`fbsaved-${idx}`);
    saved.style.display = 'inline';
    setTimeout(() => saved.style.display = 'none', 2000);
    showToast('反馈已保存');
  } catch (e) {
    showToast(failMessage('feedback'), 'error');
  }
}

function renameOutput(brand, oldName) {
  // Find the output card containing this button
  const cards = document.querySelectorAll('.output-card');
  for (const card of cards) {
    const nameSpan = card.querySelector('.output-name');
    if (nameSpan && nameSpan.textContent === oldName) {
      const actions = card.querySelector('.output-actions');
      if (!actions) return;
      actions.innerHTML = `
        <input class="form-input" id="rename-output-input" value="${escapeHtml(oldName)}" style="width:200px; padding:6px 10px; font-size:13px;">
        <button class="btn-sm btn-primary" style="background:#4a9eff;color:#fff;" onclick='saveRename(${jsArg(brand)}, ${jsArg(oldName)})'>保存</button>
        <button class="btn-sm" style="background:#333;color:#ccc;" onclick="loadOutputs()">取消</button>`;
      document.getElementById('rename-output-input').focus();
      document.getElementById('rename-output-input').select();
      break;
    }
  }
}

async function saveRename(brand, oldName) {
  const input = document.getElementById('rename-output-input');
  if (!input) return;
  const newName = input.value.trim();
  if (!newName || newName === oldName) { loadOutputs(); return; }
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/outputs/${encodeURIComponent(oldName)}`, {
      method: 'PUT',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({ name: newName }),
    });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail); }
    loadOutputs();
    showToast('重命名成功');
  } catch (e) {
    showToast(failMessage('rename'), 'error');
    loadOutputs();
  }
}

async function deleteOutput(brand, filename) {
  if (!await confirmAction(`确定删除成品「${filename}」吗？删除后无法在页面中恢复。`)) return;
  try {
    const resp = await fetch(`/api/brands/${encodeURIComponent(brand)}/outputs/${encodeURIComponent(filename)}`, { method: 'DELETE' });
    if (!resp.ok) { const err = await resp.json(); throw new Error(err.detail); }
    loadOutputs();
    showToast('成品已删除');
  } catch (e) {
    showToast(failMessage('delete'), 'error');
  }
}

// Init handled by auth check above
