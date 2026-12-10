// frontend/js/api.js - Cookie-Authenticated API Client & Toast Notification System

const _legacyMetaApi = (typeof document !== 'undefined')
  ? (document.querySelector('meta[name="ayush-api-base"]')?.getAttribute('content') || '')
  : '';
const API_BASE = (typeof window !== 'undefined' && (window.AYUSH_API_BASE || window.API_BASE))
  ? String(window.AYUSH_API_BASE || window.API_BASE).replace(/\/+$/, '')
  : (_legacyMetaApi ? _legacyMetaApi.replace(/\/+$/, '') : '');
window.API_BASE = API_BASE;

function _escapeToastHtml(str) {
  return String(str || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

function getCsrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)ayush_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : '';
}

function showToast(message, type = 'success') {
  const container = document.getElementById('toast-container');
  if (!container) return;

  const toast = document.createElement('div');
  let bg = 'bg-brand-700 text-white';
  let icon = '✓';
  if (type === 'error') { bg = 'bg-rose-600 text-white'; icon = '✕'; }
  if (type === 'warning') { bg = 'bg-amber-600 text-white'; icon = '⚠️'; }

  toast.className = `px-4 py-3 rounded-2xl shadow-xl flex items-center gap-2.5 text-xs font-semibold ${bg} pointer-events-auto transition-all`;
  toast.innerHTML = `<span>${icon}</span><span>${_escapeToastHtml(message)}</span>`;
  container.appendChild(toast);

  setTimeout(() => {
    toast.style.opacity = '0';
    setTimeout(() => toast.remove(), 400);
  }, 3500);
}

async function apiClient(endpoint, options = {}) {
  const headers = options.headers || {};
  const method = (options.method || 'GET').toUpperCase();

  if (['POST', 'PUT', 'PATCH', 'DELETE'].includes(method)) {
    const csrf = getCsrfToken();
    if (csrf && !headers['X-CSRF-Token']) {
      headers['X-CSRF-Token'] = csrf;
    }
  }

  if (options.body && typeof options.body === 'object' && !(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
    options.body = JSON.stringify(options.body);
  }

  options.headers = headers;
  options.credentials = options.credentials || 'same-origin';

  try {
    const response = await fetch(`${API_BASE}${endpoint}`, options);
    if (response.status === 401) {
      sessionStorage.removeItem('ayush_user');
      window.location.replace(`${API_BASE}/login`);
    }
    return response;
  } catch (err) {
    console.error(`API Client Error on ${endpoint}:`, err);
    throw err;
  }
}

async function apiGet(endpoint) {
  const res = await apiClient(endpoint, { method: 'GET' });
  return await res.json();
}

async function apiPost(endpoint, body) {
  const res = await apiClient(endpoint, { method: 'POST', body });
  return await res.json();
}

async function apiDelete(endpoint) {
  const res = await apiClient(endpoint, { method: 'DELETE' });
  return await res.json();
}
