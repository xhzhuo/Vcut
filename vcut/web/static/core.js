
// ==================== AUTH ====================
function showLogin() {
  document.getElementById('login-page').classList.add('active');
  document.getElementById('app').classList.remove('active');
}
function showApp() {
  document.getElementById('login-page').classList.remove('active');
  document.getElementById('app').classList.add('active');
  document.getElementById('logout-btn').style.display = '';
  updateWorkspaceChrome(document.querySelector('.tab.active')?.dataset.page || 'edit');
}

document.getElementById('login-btn').addEventListener('click', async () => {
  const btn = document.getElementById('login-btn');
  const errEl = document.getElementById('login-error');
  btn.disabled = true; btn.textContent = '登录中...'; errEl.style.display = 'none';
  try {
    const resp = await fetch('/api/auth/login', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({
        username: document.getElementById('login-user').value,
        password: document.getElementById('login-pass').value,
      })
    });
    if (!resp.ok) { const e = await resp.json(); throw new Error(e.detail || '登录失败'); }
    showApp();
    loadReviewCriteria();
    loadBrands();
  } catch (e) {
    errEl.textContent = e.message; errEl.style.display = 'block';
  } finally { btn.disabled = false; btn.textContent = '登录'; }
});

document.getElementById('login-pass').addEventListener('keydown', (e) => {
  if (e.key === 'Enter') document.getElementById('login-btn').click();
});

async function doLogout() {
  await fetch('/api/auth/logout', { method: 'POST' });
  showLogin();
}

// Intercept 401 responses
const _origFetch = window.fetch;
window.fetch = async function(...args) {
  const resp = await _origFetch.apply(this, args);
  if (resp.status === 401 && !args[0].includes('/api/auth/login') && !args[0].includes('/api/auth/status')) {
    showLogin();
    throw new Error('未登录');
  }
  return resp;
};

// Check auth status on load
(async () => {
  try {
    const resp = await _origFetch('/api/auth/status');
    const data = await resp.json();
    if (data.logged_in) { showApp(); loadReviewCriteria(); loadBrands(); }
    else { showLogin(); }
  } catch { showLogin(); }
})();

// ==================== STATE ====================
let selectedBrand = null;
let brandLabels = [];
let currentTaskId = null;
let pollTimer = null;
let expandedBrand = null;
let pollFailureCount = 0;
let autoSliceBrand = null;
let autoSliceProfile = { labels: [] };
let defaultSliceProfile = null;
let autoSliceTaskId = null;
let autoSlicePollTimer = null;
let autoSliceSegments = [];

function escapeHtml(value) {
  return String(value ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function jsArg(value) {
  return JSON.stringify(String(value ?? ''))
    .replace(/</g, '\\u003c')
    .replace(/>/g, '\\u003e')
    .replace(/&/g, '\\u0026')
    .replace(/'/g, '\\u0027');
}

function buttonHtml(label, attrs = '', className = 'btn-icon') {
  return `<button class="${className}" ${attrs}>${escapeHtml(label)}</button>`;
}

let modalResolve = null;

function showToast(message, type = 'success') {
  const stack = document.getElementById('toast-stack');
  if (!stack) return;
  const toast = document.createElement('div');
  toast.className = `toast ${type}`;
  toast.textContent = message;
  stack.appendChild(toast);
  setTimeout(() => toast.remove(), 3200);
}

function friendlyError(message) {
  const raw = String(message || '').trim();
  if (!raw) return '操作没有完成，请稍后重试。';
  if (/版本数量/.test(raw)) return raw;
  if (/任务丢失|404|server|HTTP|connection|fetch/i.test(raw)) {
    return '当前任务已中断，请重新提交。';
  }
  if (/api|json|traceback|exception|config|配置|key|token|stack|timeout|timed out|500|502|503/i.test(raw)) {
    return '生成没有完成。请确认素材文件可以正常打开、切片方案文件已上传，然后稍后重试。';
  }
  return raw.length > 120 ? '操作没有完成，请稍后重试。' : raw;
}

function failMessage(action) {
  const messages = {
    load: '加载失败，请稍后重试。',
    upload: '上传失败，请确认文件格式正确后重试。',
    delete: '删除失败，请稍后重试。',
    save: '保存失败，请稍后重试。',
    create: '创建失败，请换个名称后重试。',
    rename: '重命名失败，请换个名称后重试。',
    feedback: '反馈保存失败，请稍后重试。'
  };
  return messages[action] || '操作没有完成，请稍后重试。';
}

function openModal({ title, message, confirmText = '确认', cancelText = '取消', input = false, placeholder = '', defaultValue = '' }) {
  const modal = document.getElementById('confirm-modal');
  const inputEl = document.getElementById('confirm-input');
  document.getElementById('confirm-title').textContent = title;
  document.getElementById('confirm-message').textContent = message;
  document.getElementById('confirm-ok').textContent = confirmText;
  document.getElementById('confirm-cancel').textContent = cancelText;
  inputEl.style.display = input ? 'block' : 'none';
  inputEl.placeholder = placeholder;
  inputEl.value = defaultValue;
  modal.classList.add('active');
  modal.setAttribute('aria-hidden', 'false');
  if (input) setTimeout(() => inputEl.focus(), 0);
  return new Promise(resolve => {
    modalResolve = resolve;
  });
}

function closeModal(result) {
  const modal = document.getElementById('confirm-modal');
  modal.classList.remove('active');
  modal.setAttribute('aria-hidden', 'true');
  if (modalResolve) modalResolve(result);
  modalResolve = null;
}

async function confirmAction(message, title = '请确认') {
  const result = await openModal({ title, message, confirmText: '确认删除' });
  return result === true;
}

async function askText(title, message, placeholder) {
  const result = await openModal({ title, message, confirmText: '保存', input: true, placeholder });
  return typeof result === 'string' ? result.trim() : '';
}

document.getElementById('confirm-cancel').addEventListener('click', () => closeModal(false));
document.getElementById('confirm-ok').addEventListener('click', () => {
  const inputEl = document.getElementById('confirm-input');
  closeModal(inputEl.style.display === 'block' ? inputEl.value : true);
});
document.getElementById('confirm-input').addEventListener('keydown', e => {
  if (e.key === 'Enter') closeModal(e.currentTarget.value);
});
document.getElementById('confirm-modal').addEventListener('click', e => {
  if (e.target.id === 'confirm-modal') closeModal(false);
});

function toggleAdvancedSettings() {
  document.getElementById('advanced-toggle').classList.toggle('active');
  document.getElementById('advanced-panel').classList.toggle('active');
}

// ==================== TAB SWITCH ====================
const workspaceCopy = {
  edit: ['生成成片', '从已确认的切片方案生成广告混剪初稿'],
  'auto-slice': ['自动切片', '从原始视频生成可人工复核的候选切片方案'],
  manage: ['素材管理', '管理品牌、原始视频、切片方案和目标预设'],
  output: ['成品管理', '查看、下载和评价已经生成的成片']
};

function updateWorkspaceChrome(page) {
  const copy = workspaceCopy[page] || workspaceCopy.edit;
  document.getElementById('workspace-title').textContent = copy[0];
  document.getElementById('workspace-subtitle').textContent = copy[1];
  let brand = '尚未选择';
  if (page === 'edit') brand = selectedBrand || '尚未选择';
  else if (page === 'auto-slice') brand = autoSliceBrand || '尚未选择';
  else if (page === 'manage') brand = '全部品牌';
  else if (page === 'output') brand = document.getElementById('output-brand-select')?.value || '尚未选择';
  document.getElementById('workspace-brand-name').textContent = brand;
  document.getElementById('workspace-brand-btn').classList.toggle('has-selection', brand !== '尚未选择');
}

function openWorkspaceBrandChooser() {
  const page = document.querySelector('.tab.active')?.dataset.page || 'edit';
  if (page === 'edit') {
    showSection('brand');
    document.getElementById('brand-section')?.scrollIntoView({ block: 'start' });
  } else if (page === 'auto-slice') {
    resetAutoSlicePage();
  } else if (page === 'output') {
    document.getElementById('output-brand-select')?.focus();
  } else {
    document.getElementById('new-brand-input')?.focus();
  }
}

function switchTab(page) {
  document.querySelectorAll('.tab').forEach(t => t.classList.toggle('active', t.dataset.page === page));
  document.querySelectorAll('.page').forEach(p => p.classList.toggle('active', p.id === 'page-' + page));
  document.querySelector('.workspace-scroll')?.scrollTo({ top: 0 });
  updateWorkspaceChrome(page);
  if (page === 'manage') { loadStorage(); loadManageBrands(); }
  else if (page === 'output') { loadStorage(); loadOutputBrandSelect(); }
  else if (page === 'auto-slice') { loadAutoSliceBrands(); }
  else { loadReviewCriteria(); loadBrands(); if (selectedBrand) loadPrompts(selectedBrand); }
}
