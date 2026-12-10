// frontend/shared/api.js - Authenticated API Client & Toast Dispatcher

const _metaApiBase = (typeof document !== 'undefined')
  ? (document.querySelector('meta[name="ayush-api-base"]')?.getAttribute('content') || '')
  : '';
const API_BASE = (typeof window !== 'undefined' && window.AYUSH_API_BASE)
  ? String(window.AYUSH_API_BASE).replace(/\/+$/, '')
  : (_metaApiBase ? _metaApiBase.replace(/\/+$/, '') : '');
window.API_BASE = API_BASE;

if (typeof window !== 'undefined' && 'serviceWorker' in navigator && (window.location.protocol === 'https:' || window.location.protocol === 'http:')) {
  window.addEventListener('load', () => {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  });
}

// Toast Notification Dispatcher
function showToast(message, type = 'success') {
  let container = document.getElementById('toast-container');
  if (!container) {
    container = document.createElement('div');
    container.id = 'toast-container';
    container.className = 'fixed bottom-5 right-5 z-50 flex flex-col gap-2 pointer-events-none max-w-sm';
    document.body.appendChild(container);
  }

  const toast = document.createElement('div');
  let bg = 'bg-sky-700 text-white border-sky-600';
  let icon = '✓';
  if (type === 'error') {
    bg = 'bg-rose-600 text-white border-rose-700';
    icon = '✕';
  } else if (type === 'warning') {
    bg = 'bg-amber-600 text-white border-amber-700';
    icon = '⚠️';
  } else if (type === 'info') {
    bg = 'bg-slate-800 text-white border-slate-700';
    icon = 'ℹ️';
  }

  toast.className = `px-4 py-3 rounded-2xl shadow-xl flex items-center gap-2.5 text-xs font-semibold border ${bg} pointer-events-auto transition-all animate-fade-in`;
  toast.innerHTML = `<span class="flex-shrink-0 font-bold">${icon}</span><span class="leading-snug">${escapeHtml(message)}</span>`;
  container.appendChild(toast);

  setTimeout(() => {
    toast.style.opacity = '0';
    toast.style.transform = 'translateY(10px)';
    setTimeout(() => toast.remove(), 300);
  }, 3500);
}

function getCsrfToken() {
  const match = document.cookie.match(/(?:^|;\s*)ayush_csrf=([^;]+)/);
  return match ? decodeURIComponent(match[1]) : '';
}
window.getCsrfToken = getCsrfToken;

// Authenticated fetch wrapper (HttpOnly session cookie + X-CSRF-Token)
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
      console.warn('Session expired or unauthorized. Redirecting to login.');
      sessionStorage.removeItem('ayush_user');
      if (window.location.pathname !== '/login') {
        const currentPath = window.location.pathname || '/user';
        window.location.replace(`${API_BASE}/login?next=${encodeURIComponent(currentPath)}`);
        return response;
      }
      showToast('Session expired or invalid. Please sign in.', 'warning');
      if (typeof onAuthExpired === 'function') {
        onAuthExpired();
      }
    }

    return response;
  } catch (err) {
    console.error(`API Client Error on ${endpoint}:`, err);
    throw err;
  }
}

async function apiGet(endpoint) {
  const res = await apiClient(endpoint, { method: 'GET' });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `GET ${endpoint} failed with ${res.status}`);
  }
  return await res.json();
}

async function apiPost(endpoint, body) {
  const res = await apiClient(endpoint, { method: 'POST', body });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `POST ${endpoint} failed with ${res.status}`);
  }
  return await res.json();
}

async function apiPut(endpoint, body) {
  const res = await apiClient(endpoint, { method: 'PUT', body });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `PUT ${endpoint} failed with ${res.status}`);
  }
  return await res.json();
}

async function apiDelete(endpoint) {
  const res = await apiClient(endpoint, { method: 'DELETE' });
  if (!res.ok) {
    const errorData = await res.json().catch(() => ({}));
    throw new Error(errorData.detail || `DELETE ${endpoint} failed with ${res.status}`);
  }
  return await res.json();
}

function escapeHtml(unsafe) {
  if (!unsafe) return '';
  return String(unsafe)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}
