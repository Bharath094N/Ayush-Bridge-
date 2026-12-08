// frontend/admin/dashboard.js - AYUSHBridge Central Administration Dashboard Controller

let currentAdminView = 'overview';
let activeOverviewSystem = 'all';
let activeMappingDecision = { id: null, action: null };
let activeDbTab = 'sqlite';
let activeLogsTab = 'activity';

// Chart.js instances
let chartUserRoles = null;
let chartMappingQuality = null;
let chartChatbotTrends = null;
let chartApiLatency = null;

// Search debounce timers
let searchDebounceTimers = {};

document.addEventListener('DOMContentLoaded', async () => {
  await checkAdminAuthentication();
});

// ============================================================================
// 1. ADMIN AUTHENTICATION GUARD & SESSION INITIALIZATION
// ============================================================================
async function checkAdminAuthentication() {
  const user = await verifySessionWithServer('admin');

  const authOverlay = document.getElementById('admin-auth-overlay');
  const portalShell = document.getElementById('admin-portal-shell');
  const adminNameBadge = document.getElementById('admin-user-name');

  if (!user || user.role !== 'admin') {
    if (authOverlay) authOverlay.classList.remove('hidden');
    if (portalShell) portalShell.classList.add('hidden');
    return false;
  }

  if (authOverlay) authOverlay.classList.add('hidden');
  if (portalShell) portalShell.classList.remove('hidden');
  if (adminNameBadge) adminNameBadge.innerText = `${user.full_name || 'Admin'} (SuperAdmin)`;

  // Fetch initial notifications count
  loadAdminNotifications(true);

  switchAdminView('overview');
  return true;
}

async function handleAdminLoginSubmit(e) {
  e.preventDefault();
  const idEl = document.getElementById('admin-login-id');
  const pwdEl = document.getElementById('admin-login-pwd');
  if (!idEl || !pwdEl) return;

  const id = idEl.value.trim();
  const pwd = pwdEl.value;
  const btn = e.target.querySelector('button[type="submit"]');

  if (btn) {
    btn.disabled = true;
    btn.innerText = 'Verifying administrator authorization...';
  }

  try {
    const res = await loginUser(id, pwd);
    if (!res.user || res.user.role !== 'admin') {
      showToast('Access Denied: Account lacks executive administrator role.', 'error');
      clearSession();
      if (btn) {
        btn.disabled = false;
        btn.innerText = 'Sign In to Central Administration';
      }
      return;
    }

    showToast(`Welcome Administrator: ${res.user.full_name}`);
    checkAdminAuthentication();
  } catch (err) {
    showToast(err.message, 'error');
    if (btn) {
      btn.disabled = false;
      btn.innerText = 'Sign In to Central Administration';
    }
  }
}

// ============================================================================
// 2. CENTRAL VIEW SWITCHER (15 Standard Sections)
// ============================================================================
async function switchAdminView(viewId) {
  currentAdminView = viewId;

  const views = [
    'overview', 'users', 'patients', 'mappings', 'ai-monitor',
    'database', 'activity-logs', 'security', 'api-monitoring',
    'analytics', 'notifications', 'settings', 'backup', 'profile'
  ];

  const viewTitles = {
    'overview': '1. Overview Dashboard & Telemetry',
    'users': '2. User Management & Access Control',
    'patients': '3. Patient Management & Longitudinal EHR',
    'mappings': '4. Terminology Mapping & Crosswalk Governance',
    'ai-monitor': '5. AI Clinical Assistant Telemetry & Grounding',
    'database': '6. Database Management (SQLite & MongoDB Atlas)',
    'activity-logs': '7. User Activities & Regulatory Audit Trail',
    'security': '8. Security Posture & RBAC Access Control',
    'api-monitoring': '9. Live API Route Telemetry & Health Monitoring',
    'analytics': '10. Analytics & Compliance Reports',
    'notifications': '11. Administrator Notification Center',
    'settings': '12. System Settings & Global Configuration',
    'backup': '13. Database Backup & Point-in-Time Recovery',
    'profile': '14. Administrator Profile & Security Credentials'
  };

  const titleEl = document.getElementById('top-bar-view-title');
  if (titleEl && viewTitles[viewId]) {
    titleEl.innerText = viewTitles[viewId];
  }

  // Update Section Visibility & Sidebar Highlight
  views.forEach(v => {
    const sec = document.getElementById(`admin-view-${v}`);
    const btn = document.getElementById(`admin-nav-${v}`);
    if (sec) {
      if (v === viewId) {
        sec.classList.remove('hidden');
        sec.classList.add('animate-fade-in');
      } else {
        sec.classList.add('hidden');
      }
    }
    if (btn) {
      if (v === viewId) {
        btn.classList.add('nav-item-active');
        btn.classList.remove('nav-item-inactive');
      } else {
        btn.classList.remove('nav-item-active');
        btn.classList.add('nav-item-inactive');
      }
    }
  });

  // Load View-Specific Data
  try {
    if (viewId === 'overview') {
      await loadAdminDashboard();
    } else if (viewId === 'users') {
      await loadAdminUsers(1);
    } else if (viewId === 'patients') {
      await loadAdminPatients(1);
    } else if (viewId === 'mappings') {
      await loadAllMappings(1);
    } else if (viewId === 'ai-monitor') {
      await initAiMonitoring();
    } else if (viewId === 'database') {
      await initDatabaseExplorer();
    } else if (viewId === 'activity-logs') {
      await loadUserActivityLogs(1);
    } else if (viewId === 'security') {
      await loadSecurityPosture();
    } else if (viewId === 'api-monitoring') {
      await loadApiMonitoring();
    } else if (viewId === 'analytics') {
      await Promise.all([
        loadDatasetsRegistry(),
        typeof loadAdminAnalytics === 'function' ? loadAdminAnalytics() : Promise.resolve()
      ]);
    } else if (viewId === 'notifications') {
      await loadAdminNotifications();
    } else if (viewId === 'settings') {
      await loadSystemSettings();
    } else if (viewId === 'backup') {
      await loadBackupStatus();
    } else if (viewId === 'profile') {
      await loadAdminProfile();
    }
  } catch (err) {
    console.error(`Error loading view '${viewId}':`, err);
  }
}

function toggleAdminSidebar() {
  const sb = document.getElementById('admin-sidebar');
  if (sb) {
    sb.classList.toggle('hidden');
  }
}

// ============================================================================
// 3. VIEW 1: OVERVIEW DASHBOARD & CHART.JS ANALYTICS
// ============================================================================
async function filterOverviewBySystem(sys) {
  activeOverviewSystem = sys;
  const sysBtns = ['all', 'ayurveda', 'siddha', 'unani'];
  sysBtns.forEach(s => {
    const btn = document.getElementById(`overview-filter-${s}`);
    if (btn) {
      if (s === sys) {
        btn.className = "px-3 py-1 rounded-lg text-xs font-bold text-white bg-brand-teal shadow-xs transition-all";
      } else {
        btn.className = "px-3 py-1 rounded-lg text-xs font-medium text-brand-muted hover:text-brand-navy hover:bg-white transition-all";
      }
    }
  });
  await loadAdminDashboard(sys);
}

async function loadAdminDashboard(system = null) {
  if (system) activeOverviewSystem = system;

  let url = '/api/v1/admin/dashboard';
  if (activeOverviewSystem && activeOverviewSystem !== 'all') {
    url += `?system=${encodeURIComponent(activeOverviewSystem)}`;
  }

  try {
    const data = await apiGet(url);
    const m = data.metrics;

    // Stat Cards
    setVal('admin-stat-users', m.total_users);
    setVal('admin-stat-active-users', m.active_users);
    setVal('admin-stat-active-card', m.active_users);
    setVal('admin-stat-inactive-card', m.inactive_users !== undefined ? m.inactive_users : Math.max((m.total_users || 0) - (m.active_users || 0), 0));
    setVal('admin-stat-patients', m.total_patients);
    setVal('admin-stat-mappings', m.total_mappings.toLocaleString());
    setVal('admin-stat-verified', m.verified_mappings);
    setVal('admin-stat-chat-queries', m.total_chat_queries.toLocaleString());
    setVal('admin-stat-system-errors', m.system_errors !== undefined ? m.system_errors : 0);

    // Failed Logins count from security endpoint or audit
    fetchApiTelemetryForOverview();

    // Recent Activities List
    const list = document.getElementById('admin-recent-audit-list');
    if (list) {
      list.innerHTML = '';
      data.recent_activities.forEach(a => {
        const item = document.createElement('div');
        item.className = 'py-2.5 flex items-start justify-between text-xs';
        item.innerHTML = `
          <div>
            <div class="font-bold text-brand-navy">${escapeHtml(a.details)}</div>
            <div class="text-[10px] text-brand-teal font-mono mt-0.5">${escapeHtml(a.user_name)} (${escapeHtml(a.user_role)}) • ${escapeHtml(a.action)}</div>
          </div>
          <span class="text-[10px] text-brand-muted whitespace-nowrap ml-2 font-mono">${formatDateShort(a.timestamp)}</span>
        `;
        list.appendChild(item);
      });
    }

    // Render 4 Interactive Chart.js Visualizations
    renderOverviewCharts(data);
  } catch (err) {
    console.error('Failed to load admin dashboard:', err);
  }
}

async function fetchApiTelemetryForOverview() {
  try {
    const apiData = await apiGet('/api/v1/admin/api-monitoring');
    setVal('admin-stat-api-requests', apiData.summary.total_requests.toLocaleString());

    const secData = await apiGet('/api/v1/admin/security');
    setVal('admin-stat-failed-logins', secData.posture.failed_login_attempts);
  } catch (e) {
    // optional telemetry
  }
}

function renderOverviewCharts(dashboardData) {
  if (typeof Chart === 'undefined') return;

  const m = dashboardData.metrics;
  const charts = dashboardData.charts || {};
  const roleDist = charts.role_distribution || {};
  const chatTrends = charts.chatbot_daily_trends || [];
  const latencyMap = charts.api_latency_ms || {};

  // Chart A: User Roles Doughnut Chart (Real DB counts)
  const ctxRoles = document.getElementById('chart-user-roles');
  if (ctxRoles) {
    if (chartUserRoles) chartUserRoles.destroy();
    chartUserRoles = new Chart(ctxRoles, {
      type: 'doughnut',
      data: {
        labels: ['Doctors', 'AYUSH Practitioners', 'Terminology Experts', 'Researchers', 'Administrators'],
        datasets: [{
          data: [
            roleDist.doctor || 0,
            roleDist.ayush_practitioner || 0,
            roleDist.terminology_expert || 0,
            roleDist.researcher || 0,
            roleDist.admin || 0
          ],
          backgroundColor: ['#16A6A1', '#0ea5e9', '#6366f1', '#f59e0b', '#142B4A'],
          borderWidth: 2,
          borderColor: '#FFFFFF'
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: 'bottom', labels: { boxWidth: 12, font: { size: 10 } } }
        }
      }
    });
  }

  // Chart B: Terminology Mapping Quality Bar Chart
  const ctxMapping = document.getElementById('chart-mapping-quality');
  if (ctxMapping) {
    if (chartMappingQuality) chartMappingQuality.destroy();
    chartMappingQuality = new Chart(ctxMapping, {
      type: 'bar',
      data: {
        labels: ['Approved', 'Pending Review', 'Under Review', 'Rejected'],
        datasets: [{
          label: 'Morbidity Crosswalks',
          data: [m.verified_mappings || 0, m.pending_mappings || 0, m.under_review_mappings || 0, m.rejected_mappings || 0],
          backgroundColor: ['#10b981', '#f59e0b', '#3b82f6', '#ef4444'],
          borderRadius: 6
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false }
        },
        scales: {
          y: { beginAtZero: true, grid: { color: '#F1F5F9' } },
          x: { grid: { display: false } }
        }
      }
    });
  }

  // Chart C: AI Chatbot Activity Trend Line Chart (Real DB daily trends)
  const ctxChat = document.getElementById('chart-chatbot-trends');
  if (ctxChat) {
    if (chartChatbotTrends) chartChatbotTrends.destroy();
    chartChatbotTrends = new Chart(ctxChat, {
      type: 'line',
      data: {
        labels: chatTrends.length ? chatTrends.map(d => d.date) : ['No Data'],
        datasets: [
          {
            label: 'Queries',
            data: chatTrends.length ? chatTrends.map(d => d.queries) : [0],
            borderColor: '#f59e0b',
            backgroundColor: 'rgba(245, 158, 11, 0.1)',
            fill: true,
            tension: 0.35
          },
          {
            label: 'Grounded Matches',
            data: chatTrends.length ? chatTrends.map(d => d.matched) : [0],
            borderColor: '#16A6A1',
            backgroundColor: 'transparent',
            borderDash: [4, 4],
            tension: 0.35
          }
        ]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: 'top', labels: { boxWidth: 12, font: { size: 10 } } }
        },
        scales: {
          y: { beginAtZero: true, grid: { color: '#F1F5F9' } },
          x: { grid: { display: false } }
        }
      }
    });
  }

  // Chart D: API Route Latency Distribution Chart (Real telemetry)
  const ctxLatency = document.getElementById('chart-api-latency');
  if (ctxLatency) {
    if (chartApiLatency) chartApiLatency.destroy();
    const latLabels = Object.keys(latencyMap).length ? Object.keys(latencyMap) : ['Search', 'Dual-Code', 'FHIR R4', 'AI Chat', 'Auth', 'Admin'];
    const latValues = Object.keys(latencyMap).length ? Object.values(latencyMap) : [0, 0, 0, 0, 0, 0];
    chartApiLatency = new Chart(ctxLatency, {
      type: 'bar',
      data: {
        labels: latLabels,
        datasets: [{
          label: 'Latency (ms)',
          data: latValues,
          backgroundColor: '#0ea5e9',
          borderRadius: 6
        }]
      },
      options: {
        indexAxis: 'y',
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { display: false }
        },
        scales: {
          x: { beginAtZero: true, grid: { color: '#F1F5F9' } },
          y: { grid: { display: false } }
        }
      }
    });
  }
}

// ============================================================================
// 4. VIEW 2: USER MANAGEMENT & ACTIONS
// ============================================================================
async function loadAdminUsers(page = 1) {
  window.adminUserPage = page;
  const tbody = document.getElementById('admin-users-table-body');
  const countEl = document.getElementById('admin-users-total-count');
  if (!tbody) return;

  tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-brand-muted">Loading registered user directory...</td></tr>`;

  const search = document.getElementById('admin-user-search') ? document.getElementById('admin-user-search').value : '';
  const role = document.getElementById('admin-user-role-filter') ? document.getElementById('admin-user-role-filter').value : '';
  const statusFilter = document.getElementById('admin-user-status-filter') ? document.getElementById('admin-user-status-filter').value : '';

  let url = `/api/v1/admin/users?page=${page}&page_size=15`;
  if (search) url += `&search=${encodeURIComponent(search)}`;
  if (role && role !== 'all') url += `&role=${encodeURIComponent(role)}`;
  if (statusFilter && statusFilter !== 'all') url += `&is_active=${statusFilter === 'active'}`;

  try {
    const data = await apiGet(url);
    tbody.innerHTML = '';

    if (countEl) countEl.innerText = `${data.total} registered users found`;

    if (!data.users || data.users.length === 0) {
      tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-brand-muted">No users found matching search criteria.</td></tr>`;
      renderPaginationControls('admin-users-pagination', 1, 1, () => {});
      return;
    }

    data.users.forEach(u => {
      const tr = document.createElement('tr');
      tr.className = 'hover:bg-brand-bg transition-colors text-xs';

      const statusBadge = u.is_active
        ? `<span class="px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">Active</span>`
        : `<span class="px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-rose-50 text-rose-700 border border-rose-200">Suspended</span>`;

      tr.innerHTML = `
        <td class="p-3.5">
          <div class="font-bold text-brand-navy">${escapeHtml(u.full_name)}</div>
          <div class="text-[11px] text-brand-muted font-mono">${escapeHtml(u.email)} • @${escapeHtml(u.username)}</div>
        </td>
        <td class="p-3.5">
          <select data-action="role" class="px-2.5 py-1 rounded-lg border border-brand-border bg-white text-xs font-semibold cursor-pointer">
            <option value="admin" ${u.role === 'admin' ? 'selected' : ''}>Administrator</option>
            <option value="doctor" ${u.role === 'doctor' ? 'selected' : ''}>Doctor</option>
            <option value="ayush_practitioner" ${u.role === 'ayush_practitioner' ? 'selected' : ''}>AYUSH Practitioner</option>
            <option value="terminology_expert" ${u.role === 'terminology_expert' ? 'selected' : ''}>Terminology Expert</option>
            <option value="researcher" ${u.role === 'researcher' ? 'selected' : ''}>Researcher</option>
          </select>
        </td>
        <td class="p-3.5">
          <div class="text-brand-navy truncate max-w-xs">${escapeHtml(u.hospital_name || 'All India Institute of Ayurveda')}</div>
          <div class="text-[10px] text-brand-muted font-mono">${escapeHtml(u.tenant_name || 'Community Free')}</div>
        </td>
        <td class="p-3.5 font-mono text-[11px]">
          <div>Queries: <span class="font-bold text-sky-600">${u.chat_count}</span></div>
          <div>Visits: <span class="font-bold text-brand-teal">${u.consultation_count}</span></div>
        </td>
        <td class="p-3.5">${statusBadge}</td>
        <td class="p-3.5 text-[11px] text-brand-muted font-mono whitespace-nowrap">${formatDateShort(u.created_at)}</td>
        <td class="p-3.5 text-right whitespace-nowrap space-x-1">
          <button type="button" data-action="toggle-active" class="px-2.5 py-1 rounded-lg text-xs font-semibold border ${
            u.is_active
              ? 'border-rose-200 text-rose-600 hover:bg-rose-50'
              : 'border-emerald-200 text-emerald-600 hover:bg-emerald-50'
          } transition-colors">
            ${u.is_active ? 'Suspend' : 'Activate'}
          </button>
          <button type="button" data-action="delete-user" class="px-2 py-1 rounded-lg text-xs font-semibold text-slate-400 hover:text-rose-600 hover:bg-rose-50 transition-colors" title="Delete User">
            🗑️
          </button>
        </td>
      `;
      tr.querySelector('[data-action="role"]').addEventListener('change', (e) => changeUserRole(u.id, e.target.value));
      tr.querySelector('[data-action="toggle-active"]').addEventListener('click', () => toggleUserActivation(u.id, !u.is_active));
      tr.querySelector('[data-action="delete-user"]').addEventListener('click', () => confirmDeleteUserAccount(u.id, u.full_name));
      tbody.appendChild(tr);
    });

    renderPaginationControls('admin-users-pagination', data.page, Math.ceil(data.total / data.page_size), (p) => loadAdminUsers(p));
  } catch (err) {
    console.error('Failed to load users:', err);
    tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-rose-600">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function confirmDeleteUserAccount(userId, name) {
  if (!confirm(`CAUTION: Are you sure you want to permanently delete user account '${name}'? This action is recorded in regulatory audit logs.`)) return;

  try {
    const res = await apiDelete(`/api/v1/admin/users/${userId}?confirm=true`);
    showToast(res.message);
    await loadAdminUsers(1);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function onAdminUserSearchInput() {
  clearTimeout(searchDebounceTimers['users']);
  searchDebounceTimers['users'] = setTimeout(() => loadAdminUsers(1), 300);
}

// ============================================================================
// 5. VIEW 3: PATIENT MANAGEMENT & CLINICAL EHR INSPECTOR
// ============================================================================
async function loadAdminPatients(page = 1) {
  const tbody = document.getElementById('admin-patients-table-body');
  const countEl = document.getElementById('admin-patients-total-count');
  if (!tbody) return;

  tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-brand-muted">Loading patient registry...</td></tr>`;

  const search = document.getElementById('admin-patient-search') ? document.getElementById('admin-patient-search').value : '';
  let url = `/api/v1/admin/patients?page=${page}&page_size=15`;
  if (search) url += `&search=${encodeURIComponent(search)}`;

  try {
    const data = await apiGet(url);
    tbody.innerHTML = '';

    if (countEl) countEl.innerText = `${data.total} registered patients (ABDM Compliant)`;

    if (!data.patients || data.patients.length === 0) {
      tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-brand-muted">No patient records found.</td></tr>`;
      renderPaginationControls('admin-patients-pagination', 1, 1, () => {});
      return;
    }

    data.patients.forEach(p => {
      const tr = document.createElement('tr');
      tr.className = 'hover:bg-brand-bg transition-colors text-xs';
      tr.innerHTML = `
        <td class="p-3.5">
          <div class="font-bold text-brand-navy">${escapeHtml(p.name)}</div>
          <div class="text-[10px] text-brand-muted font-mono">${escapeHtml(p.id)}</div>
        </td>
        <td class="p-3.5 font-mono text-[11px] font-bold text-brand-teal">
          ${escapeHtml(p.abha_id_masked)}
        </td>
        <td class="p-3.5">
          <span>${p.age} Yrs</span> • <span class="capitalize">${escapeHtml(p.gender)}</span>
        </td>
        <td class="p-3.5 font-mono text-brand-navy">${escapeHtml(p.blood_group)}</td>
        <td class="p-3.5 font-mono">
          <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-brand-tealLight text-brand-teal">
            ${p.consultation_count} EHR Visits
          </span>
        </td>
        <td class="p-3.5 text-[11px] text-brand-muted font-mono whitespace-nowrap">${formatDateShort(p.created_at)}</td>
        <td class="p-3.5 text-right whitespace-nowrap space-x-1">
          <button type="button" data-action="inspect-patient" class="px-2.5 py-1 rounded-lg text-xs font-bold text-white bg-brand-teal hover:bg-brand-tealDark transition-colors shadow-xs">
            Inspect EHR
          </button>
          <button type="button" data-action="edit-patient" class="px-2 py-1 rounded-lg text-xs font-semibold text-brand-muted hover:bg-brand-bg transition-colors" title="Edit Demographics">
            ✏️
          </button>
        </td>
      `;
      tr.querySelector('[data-action="inspect-patient"]').addEventListener('click', () => inspectPatientClinicalEhr(p.id));
      tr.querySelector('[data-action="edit-patient"]').addEventListener('click', () => openEditPatientModal(p.id, p.name, p.age, p.gender, p.blood_group));
      tbody.appendChild(tr);
    });

    renderPaginationControls('admin-patients-pagination', data.page, Math.ceil(data.total / data.page_size), (p) => loadAdminPatients(p));
  } catch (err) {
    console.error('Failed to load patients:', err);
    tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-rose-600">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function inspectPatientClinicalEhr(patientId) {
  const modal = document.getElementById('modal-patient-details');
  const content = document.getElementById('modal-patient-content');
  if (!modal || !content) return;

  modal.classList.remove('hidden');
  content.innerHTML = `<div class="p-8 text-center text-xs text-brand-muted">Retrieving patient longitudinal EHR record...</div>`;

  try {
    const data = await apiGet(`/api/v1/admin/patients/${patientId}`);
    const p = data.patient;
    const consultations = data.consultations;

    let consultHtml = '';
    if (!consultations || consultations.length === 0) {
      consultHtml = `<div class="p-4 rounded-xl bg-brand-bg text-center text-xs text-brand-muted">No diagnostic consultations on file.</div>`;
    } else {
      consultHtml = consultations.map(c => `
        <div class="p-3.5 rounded-xl bg-brand-bg border border-brand-border space-y-2">
          <div class="flex items-center justify-between text-xs">
            <span class="font-bold text-brand-navy">${escapeHtml(c.diagnosis_text)}</span>
            <span class="text-[10px] text-brand-muted font-mono">${formatDateShort(c.visit_date)} • ${escapeHtml(c.practitioner_name)}</span>
          </div>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px]">
            <div class="p-2 rounded-lg bg-white border border-brand-border">
              <span class="text-[10px] text-brand-muted font-bold block uppercase">Source NAMASTE Concept</span>
              <strong class="text-brand-navy">${escapeHtml(c.namaste_display)}</strong>
              <code class="text-brand-teal font-mono block">${escapeHtml(c.namaste_code)}</code>
            </div>
            <div class="p-2 rounded-lg bg-white border border-brand-border">
              <span class="text-[10px] text-brand-muted font-bold block uppercase">Target ICD-11 TM2</span>
              <strong class="text-teal-700">${escapeHtml(c.icd11_tm2_display)}</strong>
              <code class="text-teal-600 font-mono block">TM2: ${escapeHtml(c.icd11_tm2_code)}</code>
            </div>
          </div>
          <div class="flex items-center justify-between text-[10px] text-brand-muted font-mono pt-1">
            <span>FHIR Condition: ${escapeHtml(c.fhir_condition_id)}</span>
            <span class="px-2 py-0.2 rounded bg-emerald-50 text-emerald-700 border border-emerald-200 uppercase font-bold">${escapeHtml(c.clinical_status)}</span>
          </div>
        </div>
      `).join('');
    }

    content.innerHTML = `
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-3 p-4 rounded-2xl bg-brand-bg border border-brand-border">
        <div><span class="text-brand-muted text-[10px] block uppercase font-bold">Patient Name</span><strong class="text-brand-navy text-sm">${escapeHtml(p.name)}</strong></div>
        <div><span class="text-brand-muted text-[10px] block uppercase font-bold">ABHA Identifier</span><strong class="text-brand-teal font-mono">${escapeHtml(p.abha_id_masked)}</strong></div>
        <div><span class="text-brand-muted text-[10px] block uppercase font-bold">Age & Gender</span><strong>${p.age} Yrs (${escapeHtml(p.gender)})</strong></div>
        <div><span class="text-brand-muted text-[10px] block uppercase font-bold">Blood Group</span><strong>${escapeHtml(p.blood_group)}</strong></div>
      </div>

      <div class="space-y-2 pt-2">
        <h4 class="font-bold text-brand-navy text-xs uppercase tracking-wider">Associated Terminology Mappings & Consultations</h4>
        <div class="space-y-2">${consultHtml}</div>
      </div>
    `;
  } catch (err) {
    content.innerHTML = `<div class="p-6 text-center text-xs text-rose-600">${escapeHtml(err.message)}</div>`;
  }
}

function openEditPatientModal(id, name, age, gender, blood) {
  document.getElementById('edit-patient-id').value = id;
  document.getElementById('edit-patient-name').value = name || '';
  document.getElementById('edit-patient-age').value = age || '';
  document.getElementById('edit-patient-gender').value = gender || 'Male';
  document.getElementById('edit-patient-blood').value = blood && blood !== 'Not Specified' ? blood : '';
  const contactEl = document.getElementById('edit-patient-contact');
  if (contactEl) {
    contactEl.value = '';
    contactEl.placeholder = 'Leave blank to keep existing phone';
  }
  document.getElementById('modal-edit-patient').classList.remove('hidden');
}

async function submitEditPatientForm(e) {
  e.preventDefault();
  const id = document.getElementById('edit-patient-id').value;
  const ageVal = parseInt(document.getElementById('edit-patient-age').value, 10);
  const contactVal = (document.getElementById('edit-patient-contact').value || '').trim();
  const bloodVal = (document.getElementById('edit-patient-blood').value || '').trim();
  const payload = {
    name: document.getElementById('edit-patient-name').value.trim(),
    age: Number.isNaN(ageVal) ? undefined : ageVal,
    gender: document.getElementById('edit-patient-gender').value,
    blood_group: bloodVal || null,
  };
  if (contactVal) {
    payload.contact = contactVal;
  }

  try {
    const res = await apiPut(`/api/v1/admin/patients/${id}`, payload);
    showToast(res.message);
    document.getElementById('modal-edit-patient').classList.add('hidden');
    await loadAdminPatients(1);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function onAdminPatientSearchInput() {
  clearTimeout(searchDebounceTimers['patients']);
  searchDebounceTimers['patients'] = setTimeout(() => loadAdminPatients(1), 300);
}

function onAdminMappingSearchInput() {
  clearTimeout(searchDebounceTimers['mappings']);
  searchDebounceTimers['mappings'] = setTimeout(() => loadAllMappings(1), 300);
}

function onAdminActivitySearchInput() {
  clearTimeout(searchDebounceTimers['activity']);
  searchDebounceTimers['activity'] = setTimeout(() => loadUserActivityLogs(1), 300);
}

function onAdminAuditSearchInput() {
  clearTimeout(searchDebounceTimers['audit']);
  searchDebounceTimers['audit'] = setTimeout(() => loadAuditLogs(1), 300);
}

// ============================================================================
// 6. VIEW 4: TERMINOLOGY MAPPING DIRECTORY & DECISIONS
// ============================================================================
async function loadAllMappings(page = 1) {
  const tbody = document.getElementById('admin-mappings-table-body');
  const countEl = document.getElementById('admin-mappings-total-count');
  if (!tbody) return;

  tbody.innerHTML = `<tr><td colspan="8" class="p-6 text-center text-xs text-brand-muted">Loading terminology mappings directory...</td></tr>`;

  const search = document.getElementById('admin-mapping-search') ? document.getElementById('admin-mapping-search').value : '';
  const system = document.getElementById('admin-mapping-system-filter') ? document.getElementById('admin-mapping-system-filter').value : '';
  const status = document.getElementById('admin-mapping-status-filter') ? document.getElementById('admin-mapping-status-filter').value : '';

  let url = `/api/v1/admin/mappings?page=${page}&page_size=20`;
  if (search) url += `&search=${encodeURIComponent(search)}`;
  if (system && system !== 'all') url += `&system=${encodeURIComponent(system)}`;
  if (status && status !== 'all') url += `&status=${encodeURIComponent(status)}`;

  try {
    const data = await apiGet(url);
    tbody.innerHTML = '';

    if (countEl) countEl.innerText = `${data.total} harmonized crosswalk records`;

    if (!data.mappings || data.mappings.length === 0) {
      tbody.innerHTML = `<tr><td colspan="8" class="p-6 text-center text-xs text-brand-muted">No mappings found matching query.</td></tr>`;
      renderPaginationControls('admin-mappings-pagination', 1, 1, () => {});
      return;
    }

    data.mappings.forEach(m => {
      const tr = document.createElement('tr');
      tr.className = 'hover:bg-brand-bg transition-colors text-xs';

      let statusBadge = `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-50 text-amber-700 border border-amber-200">Pending</span>`;
      if (m.status === 'approved') {
        statusBadge = `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">Approved</span>`;
      } else if (m.status === 'rejected') {
        statusBadge = `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-50 text-rose-700 border border-rose-200">Rejected</span>`;
      } else if (m.status === 'under_review') {
        statusBadge = `<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-sky-50 text-sky-700 border border-sky-200">Under Review</span>`;
      }

      tr.innerHTML = `
        <td class="p-3.5 font-mono font-bold text-brand-muted">#${m.id}</td>
        <td class="p-3.5">
          <span class="px-2 py-0.5 rounded text-[10px] font-bold uppercase bg-brand-tealLight text-brand-teal border border-brand-teal/20">${escapeHtml(m.system_type)}</span>
        </td>
        <td class="p-3.5">
          <div class="font-bold text-brand-navy">${escapeHtml(m.source_display)}</div>
          <div class="text-[10px] text-brand-teal font-mono font-bold">${escapeHtml(m.source_code)} ${m.native_script ? `(${escapeHtml(m.native_script)})` : ''}</div>
        </td>
        <td class="p-3.5">
          <div class="font-bold text-teal-800">${escapeHtml(m.target_display)}</div>
          <div class="text-[10px] text-teal-700 font-mono font-bold">TM2: ${escapeHtml(m.target_code)}</div>
        </td>
        <td class="p-3.5">
          <div class="text-brand-navy">${escapeHtml(m.biomedical_display || 'Not Bound')}</div>
          <div class="text-[10px] text-brand-muted font-mono">${escapeHtml(m.biomedical_code || 'MMS N/A')}</div>
        </td>
        <td class="p-3.5 font-mono">
          <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">
            ${(m.ai_confidence * 100).toFixed(0)}% (${escapeHtml(m.match_strategy)})
          </span>
        </td>
        <td class="p-3.5">${statusBadge}</td>
        <td class="p-3.5 text-right whitespace-nowrap">
          <button type="button" data-action="edit-mapping" class="px-2 py-1 rounded-lg text-xs font-bold text-brand-navy bg-brand-bg hover:bg-brand-accent border border-brand-border transition-colors mr-1">
            Edit ✎
          </button>
          <button type="button" data-action="approve-mapping" class="px-2 py-1 rounded-lg text-xs font-bold text-white bg-emerald-600 hover:bg-emerald-500 transition-colors mr-1">
            Approve
          </button>
          <button type="button" data-action="reject-mapping" class="px-2 py-1 rounded-lg text-xs font-bold text-white bg-rose-600 hover:bg-rose-500 transition-colors">
            Reject
          </button>
        </td>
      `;
      tr.querySelector('[data-action="edit-mapping"]').addEventListener('click', () => openMappingEditModal(m));
      tr.querySelector('[data-action="approve-mapping"]').addEventListener('click', () => openMappingDecisionModal(m.id, 'approve', m.source_display, m.source_code, m.target_display, m.target_code));
      tr.querySelector('[data-action="reject-mapping"]').addEventListener('click', () => openMappingDecisionModal(m.id, 'reject', m.source_display, m.source_code, m.target_display, m.target_code));
      tbody.appendChild(tr);
    });

    renderPaginationControls('admin-mappings-pagination', data.page, Math.ceil(data.total / data.page_size), (p) => loadAllMappings(p));
  } catch (err) {
    console.error('Failed to load mappings:', err);
    tbody.innerHTML = `<tr><td colspan="8" class="p-6 text-center text-xs text-rose-600">${escapeHtml(err.message)}</td></tr>`;
  }
}

function openMappingDecisionModal(mappingId, action, sourceDisplay, sourceCode, targetDisplay, targetCode) {
  activeMappingDecision = { mappingId, action };
  const modal = document.getElementById('modal-mapping-decision');
  const title = document.getElementById('mapping-decision-title');
  const details = document.getElementById('mapping-decision-details');
  const submitBtn = document.getElementById('mapping-decision-submit-btn');
  const notes = document.getElementById('mapping-decision-notes');

  if (title) {
    title.innerText = action === 'approve' 
      ? 'Approve Terminology Mapping Crosswalk' 
      : 'Reject Terminology Mapping Crosswalk';
  }

  if (details) {
    details.innerHTML = `
      <div class="p-3.5 rounded-2xl bg-brand-bg border border-brand-border space-y-2 text-xs">
        <div class="flex items-center justify-between">
          <span class="text-[10px] font-bold text-brand-muted uppercase">Mapping ID #${mappingId}</span>
          <span class="px-2 py-0.5 rounded text-[10px] font-bold uppercase ${action === 'approve' ? 'bg-emerald-100 text-emerald-800' : 'bg-rose-100 text-rose-800'}">
            Action: ${action}
          </span>
        </div>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 text-[11px]">
          <div class="p-2 rounded-xl bg-white border border-brand-border">
            <span class="text-[10px] text-brand-muted font-bold block uppercase">Source Concept</span>
            <div class="font-bold text-brand-navy">${escapeHtml(sourceDisplay)}</div>
            <div class="text-[10px] text-brand-teal font-mono font-bold">${escapeHtml(sourceCode)}</div>
          </div>
          <div class="p-2 rounded-xl bg-white border border-brand-border">
            <span class="text-[10px] text-brand-muted font-bold block uppercase">Target Concept (ICD-11 TM2)</span>
            <div class="font-bold text-teal-800">${escapeHtml(targetDisplay)}</div>
            <div class="text-[10px] text-teal-700 font-mono font-bold">${escapeHtml(targetCode)}</div>
          </div>
        </div>
      </div>
    `;
  }

  if (submitBtn) {
    if (action === 'approve') {
      submitBtn.className = "px-4 py-2 rounded-xl text-xs font-bold text-white bg-emerald-600 hover:bg-emerald-500 transition-colors shadow-xs";
      submitBtn.innerText = "Confirm Approval";
    } else {
      submitBtn.className = "px-4 py-2 rounded-xl text-xs font-bold text-white bg-rose-600 hover:bg-rose-500 transition-colors shadow-xs";
      submitBtn.innerText = "Confirm Rejection";
    }
  }

  if (notes) {
    notes.value = action === 'approve' 
      ? 'Clinically validated in WHO ICD-11 Chapter 26 traditional medicine crosswalk.' 
      : 'Insufficient clinical evidence for direct dual-coding.';
  }

  if (modal) modal.classList.remove('hidden');
}

function closeMappingDecisionModal() {
  const modal = document.getElementById('modal-mapping-decision');
  if (modal) modal.classList.add('hidden');
  activeMappingDecision = null;
}

function setDecisionRationaleChip(text) {
  const notes = document.getElementById('mapping-decision-notes');
  if (notes) notes.value = text;
}

async function submitMappingDecisionAction() {
  if (!activeMappingDecision) return;
  const { mappingId, action } = activeMappingDecision;
  const notes = document.getElementById('mapping-decision-notes') 
    ? document.getElementById('mapping-decision-notes').value 
    : '';

  try {
    const res = await apiPost(`/api/v1/admin/mappings/${mappingId}/${action}`, { comments: notes });
    showToast(res.message || `Mapping #${mappingId} successfully ${action}d.`);
    closeMappingDecisionModal();
    await loadAllMappings(1);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

let activeEditMappingItem = null;

function openMappingEditModal(m) {
  activeEditMappingItem = m;
  const modal = document.getElementById('modal-edit-mapping');
  const sub = document.getElementById('edit-mapping-subtitle');
  if (sub) sub.innerText = `#${m.id} • ${m.source_code} (${m.source_display})`;
  document.getElementById('edit-map-tm2-code').value = m.target_code || '';
  document.getElementById('edit-map-tm2-display').value = m.target_display || '';
  document.getElementById('edit-map-bio-code').value = m.biomedical_code || '';
  document.getElementById('edit-map-bio-display').value = m.biomedical_display || '';
  document.getElementById('edit-map-equiv').value = 'equivalent';
  document.getElementById('edit-map-notes').value = m.comments || 'Validated and refined by terminology reviewer.';
  if (modal) modal.classList.remove('hidden');
}

function closeMappingEditModal() {
  const modal = document.getElementById('modal-edit-mapping');
  if (modal) modal.classList.add('hidden');
  activeEditMappingItem = null;
}

document.addEventListener('DOMContentLoaded', () => {
  const editForm = document.getElementById('form-edit-mapping');
  if (editForm) {
    editForm.addEventListener('submit', async (e) => {
      e.preventDefault();
      if (!activeEditMappingItem) return;
      try {
        await apiPut(`/api/v1/verifications/${activeEditMappingItem.id}/edit`, {
          target_code: document.getElementById('edit-map-tm2-code').value.trim(),
          target_display: document.getElementById('edit-map-tm2-display').value.trim(),
          biomedical_code: document.getElementById('edit-map-bio-code').value.trim() || null,
          biomedical_display: document.getElementById('edit-map-bio-display').value.trim() || null,
          equivalence: document.getElementById('edit-map-equiv').value,
          comments: document.getElementById('edit-map-notes').value.trim(),
          status: 'approved',
        });
        showToast('Mapping updated, approved, and synced with Terminology Engine.');
        closeMappingEditModal();
        await loadAllMappings(1);
      } catch (err) {
        showToast(err.message || 'Could not update mapping.', 'error');
      }
    });
  }
});

async function loadMappingQualityPanel() {
  const panel = document.getElementById('admin-mapping-governance-panel');
  if (!panel) return;
  panel.classList.remove('hidden');
  panel.innerHTML = '<div class="text-xs text-brand-muted">Computing registry-wide NAMASTE coverage &amp; confidence tiers...</div>';
  try {
    const data = await apiGet('/api/v1/admin/mappings/quality');
    const o = data.overall || {};
    const t = data.confidence_tiers || {};
    const sysCards = (data.systems || []).map(s => `
      <div class="p-3 rounded-xl bg-brand-bg border border-brand-border">
        <div class="font-bold text-brand-navy text-xs">${escapeHtml(s.system)}</div>
        <div class="text-lg font-black text-brand-teal">${s.coverage_pct}%</div>
        <div class="text-[10px] text-brand-muted">${s.mapped_codes} mapped / ${s.total_codes} total</div>
      </div>
    `).join('');
    panel.innerHTML = `
      <div class="flex items-center justify-between">
        <h3 class="text-xs font-bold uppercase tracking-wider text-brand-navy">Registry Coverage &amp; Quality Governance</h3>
        <button type="button" onclick="document.getElementById('admin-mapping-governance-panel').classList.add('hidden')" class="text-xs text-brand-muted hover:text-brand-navy">Close ✕</button>
      </div>
      <div class="grid grid-cols-2 sm:grid-cols-4 gap-3">
        <div class="p-3 rounded-xl bg-emerald-50 border border-emerald-200">
          <div class="text-[10px] uppercase font-bold text-emerald-700">Overall Crosswalk Coverage</div>
          <div class="text-lg font-black text-emerald-800">${o.overall_coverage_pct || 0}%</div>
          <div class="text-[10px] text-emerald-700">${o.unique_mapped_codes || 0} / ${o.total_namaste_codes || 0} NAMASTE codes</div>
        </div>
        ${sysCards}
      </div>
      <div class="text-[11px] text-brand-muted">Confidence Tiers: <strong class="text-emerald-700">High (&ge;85%): ${t.high || 0}</strong> • <strong class="text-amber-700">Medium: ${t.medium || 0}</strong> • <strong class="text-rose-700">Low: ${t.low || 0}</strong> • Avg Confidence: <strong>${((o.avg_confidence || 0) * 100).toFixed(1)}%</strong></div>
    `;
  } catch (err) {
    panel.innerHTML = `<div class="text-xs text-rose-600">${escapeHtml(err.message)}</div>`;
  }
}

async function loadDuplicateMappingsPanel() {
  const panel = document.getElementById('admin-mapping-governance-panel');
  if (!panel) return;
  panel.classList.remove('hidden');
  panel.innerHTML = '<div class="text-xs text-brand-muted">Scanning NAMASTE &amp; ICD-11 crosswalks for duplicates and collisions...</div>';
  try {
    const data = await apiGet('/api/v1/admin/mappings/duplicates?limit=15');
    const s = data.summary || {};
    const srcRows = (data.duplicate_sources || []).slice(0, 8).map(d =>
      `<li class="text-[11px] font-mono text-brand-navy">${escapeHtml(d.source_code)} (${d.count}x) &rarr; ${escapeHtml(d.targets)}</li>`
    ).join('') || '<li class="text-[11px] text-emerald-700">Zero duplicate source code mappings detected.</li>';
    const tgtRows = (data.shared_targets || []).slice(0, 8).map(d =>
      `<li class="text-[11px] font-mono text-brand-navy">TM2 ${escapeHtml(d.target_code)} (${escapeHtml(d.target_display)}) &larr; ${d.count} NAMASTE concepts</li>`
    ).join('') || '<li class="text-[11px] text-brand-muted">No many-to-one TM2 collisions detected.</li>';
    panel.innerHTML = `
      <div class="flex items-center justify-between">
        <h3 class="text-xs font-bold uppercase tracking-wider text-brand-navy">Duplicate &amp; Many-to-One Collision Inspector</h3>
        <button type="button" onclick="document.getElementById('admin-mapping-governance-panel').classList.add('hidden')" class="text-xs text-brand-muted hover:text-brand-navy">Close ✕</button>
      </div>
      <div class="grid grid-cols-1 md:grid-cols-2 gap-3">
        <div class="p-3 rounded-xl bg-brand-bg border border-brand-border space-y-1">
          <div class="text-[10px] font-bold uppercase text-brand-muted">Duplicate Source Codes (${s.duplicate_source_codes || 0})</div>
          <ul class="space-y-1">${srcRows}</ul>
        </div>
        <div class="p-3 rounded-xl bg-brand-bg border border-brand-border space-y-1">
          <div class="text-[10px] font-bold uppercase text-brand-muted">Shared TM2 Targets (${s.shared_tm2_targets || 0})</div>
          <ul class="space-y-1">${tgtRows}</ul>
        </div>
      </div>
    `;
  } catch (err) {
    panel.innerHTML = `<div class="text-xs text-rose-600">${escapeHtml(err.message)}</div>`;
  }
}

// ============================================================================
// 7. VIEW 6: DATABASE MANAGEMENT (SQLite, MongoDB & SQL Studio)
// ============================================================================
function switchDatabaseTab(tab) {
  activeDbTab = tab;
  const tabs = ['sqlite', 'mongodb', 'sqlstudio'];
  tabs.forEach(t => {
    const pane = document.getElementById(`db-pane-${t}`);
    const btn = document.getElementById(`db-tab-${t}-btn`);
    if (pane) pane.classList.toggle('hidden', t !== tab);
    if (btn) {
      if (t === tab) {
        btn.className = "px-4 py-2 rounded-xl text-xs font-bold text-white bg-brand-teal shadow-xs transition-all";
      } else {
        btn.className = "px-4 py-2 rounded-xl text-xs font-bold text-brand-navy bg-brand-bg hover:bg-brand-accent transition-all";
      }
    }
  });

  if (tab === 'mongodb') {
    loadMongoDbCollectionData();
  }
}

// ============================================================================
// 8. VIEW 7: ACTIVITY LOGS & AUDIT TRAIL
// ============================================================================
function switchLogsTab(tab) {
  activeLogsTab = tab;
  const paneAct = document.getElementById('logs-pane-activity');
  const paneAud = document.getElementById('logs-pane-audit');
  const btnAct = document.getElementById('log-tab-activity-btn');
  const btnAud = document.getElementById('log-tab-audit-btn');

  if (tab === 'activity') {
    if (paneAct) paneAct.classList.remove('hidden');
    if (paneAud) paneAud.classList.add('hidden');
    if (btnAct) btnAct.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold text-white bg-brand-teal shadow-xs";
    if (btnAud) btnAud.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold text-brand-navy bg-brand-bg hover:bg-brand-accent";
    loadUserActivityLogs(1);
  } else {
    if (paneAct) paneAct.classList.add('hidden');
    if (paneAud) paneAud.classList.remove('hidden');
    if (btnAud) btnAud.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold text-white bg-brand-teal shadow-xs";
    if (btnAct) btnAct.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold text-brand-navy bg-brand-bg hover:bg-brand-accent";
    loadAuditLogs(1);
  }
}

async function loadUserActivityLogs(page = 1) {
  const tbody = document.getElementById('admin-activity-tbody');
  const countEl = document.getElementById('admin-activity-count');
  if (!tbody) return;

  tbody.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-xs text-brand-muted">Loading activities...</td></tr>`;

  const search = document.getElementById('admin-activity-search') ? document.getElementById('admin-activity-search').value : '';
  let url = `/api/v1/admin/activity-logs?page=${page}&page_size=20`;
  if (search) url += `&search=${encodeURIComponent(search)}`;

  try {
    const data = await apiGet(url);
    tbody.innerHTML = '';

    if (countEl) countEl.innerText = `${data.total.toLocaleString()} activities recorded`;

    if (!data.logs || data.logs.length === 0) {
      tbody.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-xs text-brand-muted">No activity logs found.</td></tr>`;
      renderPaginationControls('admin-activity-pagination', 1, 1, () => {});
      return;
    }

    data.logs.forEach(l => {
      const tr = document.createElement('tr');
      tr.className = 'hover:bg-brand-bg transition-colors text-xs';
      tr.innerHTML = `
        <td class="p-3 font-mono font-bold text-brand-muted">#${l.id}</td>
        <td class="p-3 font-bold text-brand-navy">${escapeHtml(l.user_name)}</td>
        <td class="p-3"><span class="px-2 py-0.5 rounded text-[10px] font-bold bg-brand-bg text-brand-muted font-mono">${escapeHtml(l.user_role)}</span></td>
        <td class="p-3 font-mono text-brand-teal font-bold">${escapeHtml(l.activity_type)}</td>
        <td class="p-3 text-brand-navy">${escapeHtml(l.details)}</td>
        <td class="p-3 font-mono text-[10px] text-brand-muted whitespace-nowrap">${formatDateShort(l.timestamp)}</td>
      `;
      tbody.appendChild(tr);
    });

    renderPaginationControls('admin-activity-pagination', data.page, Math.ceil(data.total / data.page_size), (p) => loadUserActivityLogs(p));
  } catch (err) {
    console.error('Failed to load activity logs:', err);
    tbody.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-xs text-rose-600">${escapeHtml(err.message)}</td></tr>`;
  }
}

async function exportActivityLogsCsv() {
  await downloadAdminCsv('/api/v1/admin/activity-logs/export', 'ayushbridge_activity_logs.csv');
}

async function loadAuditLogs(page = 1) {
  const tbody = document.getElementById('admin-audit-tbody');
  const countEl = document.getElementById('admin-audit-count');
  if (!tbody) return;

  tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-brand-muted">Loading regulatory audit trail...</td></tr>`;

  const search = document.getElementById('admin-audit-search') ? document.getElementById('admin-audit-search').value : '';
  let url = `/api/v1/admin/audit-logs?page=${page}&page_size=20`;
  if (search) url += `&search=${encodeURIComponent(search)}`;

  try {
    const data = await apiGet(url);
    tbody.innerHTML = '';

    if (countEl) countEl.innerText = `${data.total.toLocaleString()} immutable audit records`;

    if (!data.logs || data.logs.length === 0) {
      tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-brand-muted">No audit logs found.</td></tr>`;
      renderPaginationControls('admin-audit-pagination', 1, 1, () => {});
      return;
    }

    data.logs.forEach(l => {
      const tr = document.createElement('tr');
      tr.className = 'hover:bg-brand-bg transition-colors text-xs';

      let actionBadge = 'bg-brand-bg text-brand-navy border border-brand-border';
      if (l.action.includes('LOGIN') || l.action.includes('AUTH')) actionBadge = 'bg-blue-50 text-blue-700 border border-blue-200';
      else if (l.action.includes('APPROVE') || l.action.includes('CREATE')) actionBadge = 'bg-emerald-50 text-emerald-700 border border-emerald-200';
      else if (l.action.includes('REJECT') || l.action.includes('DELETE') || l.action.includes('REVOKE')) actionBadge = 'bg-rose-50 text-rose-700 border border-rose-200';
      else if (l.action.includes('UPDATE') || l.action.includes('EXPORT')) actionBadge = 'bg-amber-50 text-amber-700 border border-amber-200';

      tr.innerHTML = `
        <td class="p-3 font-mono font-bold text-brand-muted">#${l.id}</td>
        <td class="p-3 font-mono text-[10px] text-brand-muted whitespace-nowrap">${formatDateShort(l.timestamp)}</td>
        <td class="p-3 font-bold text-brand-navy">${escapeHtml(l.user_name || 'System')}</td>
        <td class="p-3"><span class="px-2 py-0.5 rounded text-[10px] font-bold bg-brand-bg text-brand-muted font-mono">${escapeHtml(l.user_role || 'SYSTEM')}</span></td>
        <td class="p-3"><span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase font-mono ${actionBadge}">${escapeHtml(l.action)}</span></td>
        <td class="p-3 text-brand-navy">${escapeHtml(l.details)}</td>
        <td class="p-3 font-mono text-[11px] text-brand-muted">${escapeHtml(l.entity_type || 'N/A')} ${l.entity_id ? `(#${l.entity_id})` : ''}</td>
      `;
      tbody.appendChild(tr);
    });

    renderPaginationControls('admin-audit-pagination', data.page, Math.ceil(data.total / data.page_size), (p) => loadAuditLogs(p));
  } catch (err) {
    console.error('Failed to load audit logs:', err);
    tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-xs text-rose-600">${escapeHtml(err.message)}</td></tr>`;
  }
}

// ============================================================================
// 9. VIEW 8: SECURITY & ACCESS CONTROL
// ============================================================================
async function loadSecurityPosture() {
  try {
    const data = await apiGet('/api/v1/admin/security');
    const p = data.posture;

    setVal('sec-stat-admins', p.admin_accounts);
    setVal('sec-stat-doctors', p.clinical_accounts);
    setVal('sec-stat-failed-logins', p.failed_login_attempts);
    setVal('sec-stat-sessions', p.active_sessions_estimated);

    const chainBadge = document.getElementById('sec-audit-chain-badge');
    if (chainBadge && p.audit_chain) {
      if (p.audit_chain.valid) {
        chainBadge.innerText = `✓ Audit Hash Chain Verified (${p.audit_chain.chained_entries} chained)`;
        chainBadge.className = 'text-[10px] text-emerald-700 font-mono font-bold';
      } else {
        chainBadge.innerText = `⚠️ Integrity Mismatch (${(p.audit_chain.broken_ids || []).length} entries)`;
        chainBadge.className = 'text-[10px] text-rose-600 font-mono font-bold';
      }
    }

    const tbody = document.getElementById('sec-events-tbody');
    if (tbody) {
      tbody.innerHTML = '';
      if (!data.recent_security_events || data.recent_security_events.length === 0) {
        tbody.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-xs text-brand-muted">No security events recorded.</td></tr>`;
        return;
      }
      data.recent_security_events.forEach(e => {
        const tr = document.createElement('tr');
        tr.className = 'hover:bg-brand-bg text-xs';
        tr.innerHTML = `
          <td class="p-3 font-mono font-bold text-brand-muted">#${e.id}</td>
          <td class="p-3 font-mono text-[10px] text-brand-muted whitespace-nowrap">${formatDateShort(e.timestamp)}</td>
          <td class="p-3 font-bold text-brand-navy">${escapeHtml(e.actor)}</td>
          <td class="p-3 text-brand-muted font-mono text-[10px]">${escapeHtml(e.role)}</td>
          <td class="p-3 font-mono text-rose-600 font-bold">${escapeHtml(e.event)}</td>
          <td class="p-3 text-brand-navy">${escapeHtml(e.details)}</td>
        `;
        tbody.appendChild(tr);
      });
    }
  } catch (err) {
    console.error('Failed to load security posture:', err);
  }
}

// ============================================================================
// 10. VIEW 9: API MONITORING
// ============================================================================
async function loadApiMonitoring() {
  try {
    const data = await apiGet('/api/v1/admin/api-monitoring');
    const s = data.summary;

    setVal('api-metric-total', s.total_requests.toLocaleString());
    setVal('api-metric-active-endpoints', s.active_endpoints);
    setVal('api-metric-avg-latency', `${s.avg_latency_ms} ms`);
    setVal('api-metric-error-rate', `${s.global_error_rate_pct}%`);

    if (data.performance && data.performance.timings) {
      const t = data.performance.timings;
      setVal('perf-sqlite-avg', `${(t.sqlite_query && t.sqlite_query.avg_ms) || 0} ms`);
      setVal('perf-search-avg', `${(t.terminology_search && t.terminology_search.avg_ms) || 0} ms`);
      setVal('perf-ai-avg', `${(t.ai_assistant && t.ai_assistant.avg_ms) || 0} ms`);
      const searchCache = (data.performance.caches || []).find(c => c.name === 'search');
      setVal('perf-cache-hit', `${searchCache ? searchCache.hit_rate_pct : 0}%`);
    }

    const tbody = document.getElementById('api-endpoints-tbody');
    if (tbody) {
      tbody.innerHTML = '';
      data.endpoints.forEach(e => {
        const tr = document.createElement('tr');
        tr.className = 'hover:bg-brand-bg text-xs';
        tr.innerHTML = `
          <td class="p-3 font-mono font-bold text-brand-navy">${escapeHtml(e.route)}</td>
          <td class="p-3"><span class="px-2 py-0.5 rounded font-mono text-[10px] font-bold ${e.method === 'GET' ? 'bg-sky-50 text-sky-700' : 'bg-teal-50 text-teal-700'}">${e.method}</span></td>
          <td class="p-3 text-brand-muted">${escapeHtml(e.category)}</td>
          <td class="p-3 font-mono font-bold text-brand-navy">${e.calls.toLocaleString()}</td>
          <td class="p-3 font-mono text-emerald-700 font-bold">${e.status_code} OK</td>
          <td class="p-3 font-mono text-brand-teal font-bold">${e.avg_latency_ms} ms</td>
          <td class="p-3"><span class="px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">Healthy</span></td>
        `;
        tbody.appendChild(tr);
      });
    }
  } catch (err) {
    console.error('Failed to load API monitoring:', err);
  }
}

// ============================================================================
// 11. VIEW 11: NOTIFICATION CENTER
// ============================================================================
async function loadAdminNotifications(silentBadgeOnly = false) {
  try {
    const severity = document.getElementById('notif-severity-filter') ? document.getElementById('notif-severity-filter').value : 'all';
    let url = '/api/v1/admin/notifications';
    if (severity && severity !== 'all') url += `?severity=${encodeURIComponent(severity)}`;

    const data = await apiGet(url);

    // Update badges
    const navBadge = document.getElementById('nav-notification-badge');
    const sideBadge = document.getElementById('sidebar-notification-count');
    if (navBadge) navBadge.innerText = data.unread_count;
    if (sideBadge) sideBadge.innerText = data.unread_count;

    if (silentBadgeOnly) return;

    const container = document.getElementById('notifications-list-container');
    if (!container) return;

    container.innerHTML = '';
    if (!data.notifications || data.notifications.length === 0) {
      container.innerHTML = `<div class="p-8 text-center text-xs text-brand-muted">No notifications matching criteria.</div>`;
      return;
    }

    data.notifications.forEach(n => {
      const card = document.createElement('div');
      card.className = `p-4 rounded-2xl bg-white border ${n.is_read ? 'border-brand-border' : 'border-brand-teal bg-brand-tealLight/10'} shadow-xs flex items-start justify-between gap-3 text-xs transition-all`;

      let icon = 'ℹ️';
      let sevClass = 'bg-brand-bg text-brand-navy border-brand-border';
      if (n.severity === 'critical') { icon = '🚨'; sevClass = 'bg-rose-50 text-rose-700 border-rose-200'; }
      else if (n.severity === 'warning') { icon = '⚠️'; sevClass = 'bg-amber-50 text-amber-700 border-amber-200'; }
      else if (n.severity === 'success') { icon = '✓'; sevClass = 'bg-emerald-50 text-emerald-700 border-emerald-200'; }

      card.innerHTML = `
        <div class="flex items-start gap-3">
          <div class="w-8 h-8 rounded-xl flex items-center justify-center font-bold text-sm ${sevClass}">
            ${icon}
          </div>
          <div>
            <div class="flex items-center gap-2">
              <strong class="text-brand-navy text-xs">${escapeHtml(n.title)}</strong>
              <span class="px-2 py-0.2 rounded-full text-[9px] font-bold uppercase ${sevClass}">${escapeHtml(n.severity)}</span>
              ${!n.is_read ? '<span class="w-2 h-2 rounded-full bg-brand-teal"></span>' : ''}
            </div>
            <p class="text-[11px] text-brand-muted mt-0.5 leading-relaxed">${escapeHtml(n.message)}</p>
            <div class="text-[10px] text-brand-muted font-mono mt-1">${formatDateShort(n.created_at)}</div>
          </div>
        </div>
        ${!n.is_read ? `<button onclick="markNotificationReadAction(${n.id})" class="px-2.5 py-1 rounded-lg text-[10px] font-semibold text-brand-teal hover:bg-brand-tealLight transition-colors">Mark read</button>` : ''}
      `;
      container.appendChild(card);
    });
  } catch (err) {
    console.error('Failed to load notifications:', err);
  }
}

async function markNotificationReadAction(id) {
  try {
    await apiPut(`/api/v1/admin/notifications/${id}/read`, {});
    await loadAdminNotifications();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

async function markAllNotificationsReadAction() {
  try {
    await apiPost('/api/v1/admin/notifications/mark-all-read', {});
    showToast('All notifications marked as read.');
    await loadAdminNotifications();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// ============================================================================
// 12. VIEW 12: SYSTEM SETTINGS
// ============================================================================
async function loadSystemSettings() {
  try {
    const data = await apiGet('/api/v1/admin/settings');
    const s = data.settings;

    if (document.getElementById('setting-app-name')) document.getElementById('setting-app-name').value = s.app_name || '';
    if (document.getElementById('setting-app-desc')) document.getElementById('setting-app-desc').value = s.app_description || '';
    if (document.getElementById('setting-default-role')) document.getElementById('setting-default-role').value = s.default_user_role || 'doctor';
    if (document.getElementById('setting-session-timeout')) document.getElementById('setting-session-timeout').value = s.session_timeout_minutes || '60';

    if (document.getElementById('setting-allow-registration')) document.getElementById('setting-allow-registration').checked = s.allow_registration === 'true';
    if (document.getElementById('setting-maintenance-mode')) document.getElementById('setting-maintenance-mode').checked = s.maintenance_mode === 'true';
    if (document.getElementById('setting-fhir-strict')) document.getElementById('setting-fhir-strict').checked = s.fhir_validation_strict === 'true';
  } catch (err) {
    console.error('Failed to load settings:', err);
  }
}

async function handleSaveSystemSettings(e) {
  e.preventDefault();
  const payload = {
    settings: {
      app_name: document.getElementById('setting-app-name').value,
      app_description: document.getElementById('setting-app-desc').value,
      default_user_role: document.getElementById('setting-default-role').value,
      session_timeout_minutes: document.getElementById('setting-session-timeout').value,
      allow_registration: document.getElementById('setting-allow-registration').checked ? 'true' : 'false',
      maintenance_mode: document.getElementById('setting-maintenance-mode').checked ? 'true' : 'false',
      fhir_validation_strict: document.getElementById('setting-fhir-strict').checked ? 'true' : 'false'
    }
  };

  try {
    const res = await apiPost('/api/v1/admin/settings', payload);
    showToast(res.message);
  } catch (err) {
    showToast(err.message, 'error');
  }
}

// ============================================================================
// 13. VIEW 13: BACKUP & RECOVERY
// ============================================================================
async function loadBackupStatus() {
  try {
    const data = await apiGet('/api/v1/admin/backup');
    setVal('backup-db-size', data.database_info.size_mb);
    setVal('backup-db-mtime', formatDateShort(data.database_info.last_modified));

    const list = document.getElementById('backup-history-list');
    if (list) {
      list.innerHTML = '';
      if (!data.backups || data.backups.length === 0) {
        list.innerHTML = `<div class="p-6 text-center text-xs text-brand-muted">No point-in-time snapshots created yet. Click "+ Create Backup Snapshot Now" to create one.</div>`;
        return;
      }
      data.backups.forEach(b => {
        const item = document.createElement('div');
        item.className = 'py-3 flex flex-wrap items-center justify-between gap-2 text-xs';
        const restoreBtn = b.filename && b.filename.endsWith('.db')
          ? `<button type="button" onclick="restoreDatabaseBackupAction('${escapeHtml(b.filename)}')" class="px-2.5 py-1 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 font-semibold hover:bg-amber-100 transition-colors">Restore</button>`
          : '';
        item.innerHTML = `
          <div>
            <div class="font-bold font-mono text-brand-navy">${escapeHtml(b.filename)}</div>
            <div class="text-[11px] text-brand-muted">${escapeHtml(b.type)} • ${formatDateShort(b.created_at)}</div>
          </div>
          <div class="flex items-center gap-2">
            <span class="px-2.5 py-0.5 rounded-full bg-brand-bg border border-brand-border font-mono text-[11px] font-bold text-brand-teal">
              ${b.size_mb} MB
            </span>
            ${restoreBtn}
          </div>
        `;
        list.appendChild(item);
      });
    }
  } catch (err) {
    console.error('Failed to load backup status:', err);
  }
}

async function restoreDatabaseBackupAction(filename) {
  if (!confirm(`Restore database from "${filename}"? A pre-restore safety snapshot will be created automatically.`)) return;
  try {
    showToast(`Restoring snapshot ${filename}...`, 'info');
    const res = await apiPost('/api/v1/admin/backup/restore', { filename, confirm: true });
    showToast(`Restored from ${res.restored_from} (safety backup: ${res.safety_backup}).`);
    await loadBackupStatus();
  } catch (err) {
    showToast(err.message || 'Database restore failed.', 'error');
  }
}

async function createDatabaseBackupAction() {
  try {
    showToast('Initiating point-in-time database snapshot...', 'info');
    const res = await apiPost('/api/v1/admin/backup/create', {});
    showToast(res.message);
    await loadBackupStatus();
  } catch (err) {
    showToast(err.message, 'error');
  }
}

// ============================================================================
// 14. VIEW 14: ADMIN PROFILE & PASSWORD MANAGEMENT
// ============================================================================
async function loadAdminProfile() {
  try {
    const data = await apiGet('/api/v1/admin/profile');
    const p = data.profile;

    setVal('profile-name', p.full_name);
    setVal('profile-email', p.email);
    setVal('profile-id', p.id);
    setVal('profile-hospital', p.hospital_name || 'All India Institute of Ayurveda');
    setVal('profile-created', formatDateShort(p.created_at));
    setVal('profile-audits-count', p.total_audit_actions);
  } catch (err) {
    console.error('Failed to load admin profile:', err);
  }
}

async function handleChangeAdminPassword(e) {
  e.preventDefault();
  const cur = document.getElementById('profile-current-pwd').value;
  const nw = document.getElementById('profile-new-pwd').value;
  const cf = document.getElementById('profile-confirm-pwd').value;

  if (nw !== cf) {
    showToast('New passwords do not match.', 'error');
    return;
  }

  try {
    const res = await apiPost('/api/v1/admin/profile/change-password', {
      current_password: cur,
      new_password: nw
    });
    showToast(res.message);
    document.getElementById('profile-current-pwd').value = '';
    document.getElementById('profile-new-pwd').value = '';
    document.getElementById('profile-confirm-pwd').value = '';
  } catch (err) {
    showToast(err.message, 'error');
  }
}

function handleAdminLogoutAction() {
  if (confirm('Are you sure you want to sign out of the Central Administration Dashboard?')) {
    logoutUser();
  }
}

// ============================================================================
// 15. GLOBAL SEARCH & REPORT CSV EXPORTS
// ============================================================================
function handleGlobalAdminSearch(term) {
  clearTimeout(searchDebounceTimers['global']);
  searchDebounceTimers['global'] = setTimeout(() => {
    const clean = (term || '').trim();
    if (currentAdminView === 'users') {
      document.getElementById('admin-user-search').value = clean;
      loadAdminUsers(1);
    } else if (currentAdminView === 'patients') {
      document.getElementById('admin-patient-search').value = clean;
      loadAdminPatients(1);
    } else if (currentAdminView === 'mappings') {
      document.getElementById('admin-mapping-search').value = clean;
      loadAllMappings(1);
    } else if (currentAdminView === 'ai-monitor' && typeof loadAiChatLogs === 'function') {
      const inp = document.getElementById('ai-logs-search');
      if (inp) inp.value = clean;
      loadAiChatLogs(1);
    } else if (currentAdminView === 'database' && typeof loadTableRecords === 'function') {
      const inp = document.getElementById('admin-db-search-input');
      if (inp) inp.value = clean;
      loadTableRecords(typeof currentDbTable !== 'undefined' ? currentDbTable : 'ayush_codes', 1);
    } else if (currentAdminView === 'activity-logs') {
      const inp = document.getElementById(activeLogsTab === 'audit' ? 'admin-audit-search' : 'admin-activity-search');
      if (inp) inp.value = clean;
      if (activeLogsTab === 'audit') loadAuditLogs(1);
      else loadUserActivityLogs(1);
    } else if (clean) {
      switchAdminView('mappings').then(() => {
        const inp = document.getElementById('admin-mapping-search');
        if (inp) inp.value = clean;
        loadAllMappings(1);
      });
    }
  }, 300);
}

async function downloadAdminCsv(endpoint, defaultFilename) {
  try {
    const token = typeof getStoredToken === 'function' ? getStoredToken() : null;
    const headers = token ? { 'Authorization': `Bearer ${token}` } : {};
    const res = await fetch(`${window.API_BASE || ''}${endpoint}`, {
      method: 'GET',
      credentials: 'same-origin',
      headers,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `Download failed (${res.status}).`);
    }
    const blob = await res.blob();
    const blobUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = defaultFilename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(blobUrl);
    showToast(`Exported ${defaultFilename} successfully.`);
  } catch (err) {
    showToast(err.message || 'CSV export failed.', 'error');
  }
}

function exportReportCsv(reportType) {
  downloadAdminCsv(`/api/v1/admin/reports/${reportType}/export`, `ayushbridge_${reportType}_report.csv`);
}

// ============================================================================
// 16. DATASET VERSION INVENTORY & REGISTRY
// ============================================================================
async function loadDatasetsRegistry() {
  const container = document.getElementById('admin-datasets-container');
  if (!container) return;

  container.innerHTML = `<div class="col-span-2 p-6 text-center text-xs text-brand-muted">Loading clinical dataset inventory...</div>`;

  try {
    const data = await apiGet('/api/v1/admin/datasets');
    container.innerHTML = '';

    if (!data.datasets || data.datasets.length === 0) {
      container.innerHTML = `<div class="col-span-2 p-6 text-center text-xs text-brand-muted">No clinical datasets registered.</div>`;
      return;
    }

    data.datasets.forEach(d => {
      const card = document.createElement('div');
      card.className = 'p-4 rounded-2xl bg-brand-bg border border-brand-border space-y-2.5 text-xs';

      let statusBadge = 'bg-emerald-50 text-emerald-700 border-emerald-200';
      if (d.status !== 'imported' && d.status !== 'active') statusBadge = 'bg-amber-50 text-amber-700 border-amber-200';

      card.innerHTML = `
        <div class="flex items-center justify-between">
          <div>
            <div class="font-bold text-brand-navy">${escapeHtml(d.dataset_name)}</div>
            <div class="text-[10px] text-brand-muted font-mono">Category: ${escapeHtml(d.category || 'Clinical Crosswalk')}</div>
          </div>
          <span class="px-2 py-0.5 rounded-full text-[10px] font-bold border ${statusBadge} uppercase font-mono">
            ${escapeHtml(d.status || 'Active')}
          </span>
        </div>
        <div class="grid grid-cols-3 gap-2 py-1 text-center font-mono">
          <div class="p-1.5 rounded-lg bg-white border border-brand-border">
            <span class="text-[9px] text-brand-muted block uppercase">Version</span>
            <strong class="text-brand-navy text-[11px]">${escapeHtml(d.version || '1.0')}</strong>
          </div>
          <div class="p-1.5 rounded-lg bg-white border border-brand-border">
            <span class="text-[9px] text-brand-muted block uppercase">Records</span>
            <strong class="text-brand-teal text-[11px]">${(d.record_count || 0).toLocaleString()}</strong>
          </div>
          <div class="p-1.5 rounded-lg bg-white border border-brand-border">
            <span class="text-[9px] text-brand-muted block uppercase">Quality</span>
            <strong class="text-emerald-700 text-[11px]">${d.quality_score ? `${(d.quality_score * 100).toFixed(0)}%` : '100%'}</strong>
          </div>
        </div>
        <div class="text-[11px] text-brand-muted truncate">
          <strong>Source:</strong> ${escapeHtml(d.source_file || 'Official Repository')}
        </div>
        <div class="text-[10px] text-brand-muted font-mono truncate">
          <strong>Checksum:</strong> ${escapeHtml(d.checksum || 'SHA256:VERIFIED')}
        </div>
      `;
      container.appendChild(card);
    });
  } catch (err) {
    console.error('Failed to load dataset registry:', err);
    container.innerHTML = `<div class="col-span-2 p-6 text-center text-xs text-rose-600">${escapeHtml(err.message)}</div>`;
  }
}

// Helper: set element innerText safely
function setVal(id, val) {
  const el = document.getElementById(id);
  if (el) el.innerText = val !== undefined ? val : '-';
}

function renderPaginationControls(containerId, currentPage, totalPages, onPageClick) {
  const container = document.getElementById(containerId);
  if (!container || totalPages <= 1) {
    if (container) container.innerHTML = '';
    return;
  }

  container.innerHTML = '';
  const wrap = document.createElement('div');
  wrap.className = 'flex items-center gap-1';

  const prevBtn = document.createElement('button');
  prevBtn.type = 'button';
  prevBtn.disabled = currentPage <= 1;
  prevBtn.className = 'px-3 py-1 rounded-lg text-xs font-semibold border border-brand-border bg-white text-brand-navy disabled:opacity-40 hover:bg-brand-bg transition-colors';
  prevBtn.innerText = 'Prev';
  prevBtn.addEventListener('click', () => {
    if (currentPage > 1 && typeof onPageClick === 'function') onPageClick(currentPage - 1);
  });

  const infoSpan = document.createElement('span');
  infoSpan.className = 'text-xs text-brand-muted px-2 font-mono';
  infoSpan.innerText = `Page ${currentPage} of ${totalPages}`;

  const nextBtn = document.createElement('button');
  nextBtn.type = 'button';
  nextBtn.disabled = currentPage >= totalPages;
  nextBtn.className = 'px-3 py-1 rounded-lg text-xs font-semibold border border-brand-border bg-white text-brand-navy disabled:opacity-40 hover:bg-brand-bg transition-colors';
  nextBtn.innerText = 'Next';
  nextBtn.addEventListener('click', () => {
    if (currentPage < totalPages && typeof onPageClick === 'function') onPageClick(currentPage + 1);
  });

  wrap.appendChild(prevBtn);
  wrap.appendChild(infoSpan);
  wrap.appendChild(nextBtn);
  container.appendChild(wrap);
}

function formatDateShort(iso) {
  if (!iso) return '';
  const d = new Date(iso);
  return d.toLocaleDateString([], { month: 'short', day: 'numeric', year: 'numeric' });
}
