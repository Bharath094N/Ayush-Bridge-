// frontend/admin/ai-monitor.js - AI Assistant Telemetry & Log Inspector Controller

let aiLogsPage = 1;
let aiLogsSearchTimer = null;

async function initAiMonitoring() {
  await loadAiTelemetry();
  await loadAiChatLogs(1);
}

// 1. Load Aggregate Telemetry
async function loadAiTelemetry() {
  try {
    const data = await apiGet('/api/v1/admin/ai-monitoring');
    const t = data.telemetry;

    // Metric cards
    const qEl = document.getElementById('ai-metric-total-queries');
    if (qEl) qEl.innerText = t.total_queries.toLocaleString();

    const srEl = document.getElementById('ai-metric-success-rate');
    if (srEl) srEl.innerText = `${t.success_rate_percent}%`;

    const rtEl = document.getElementById('ai-metric-avg-time');
    if (rtEl) rtEl.innerText = `${t.average_response_time_ms} ms`;

    const nmEl = document.getElementById('ai-metric-no-match');
    if (nmEl) nmEl.innerText = t.no_match_count.toLocaleString();

    // Daily Usage Table
    const dailyTbody = document.getElementById('ai-daily-usage-tbody');
    if (dailyTbody) {
      dailyTbody.innerHTML = '';
      if (!data.daily_usage || data.daily_usage.length === 0) {
        dailyTbody.innerHTML = `<tr><td colspan="3" class="p-3 text-center text-slate-400">No telemetry recorded yet.</td></tr>`;
      } else {
        data.daily_usage.forEach(d => {
          const tr = document.createElement('tr');
          tr.className = 'border-b border-slate-100 dark:border-slate-800 text-xs';
          tr.innerHTML = `
            <td class="p-2 font-mono font-semibold">${d.date}</td>
            <td class="p-2 text-right font-bold text-sky-700">${d.queries}</td>
            <td class="p-2 text-right font-mono text-slate-500">${d.avg_response_time_ms} ms</td>
          `;
          dailyTbody.appendChild(tr);
        });
      }
    }

    // Top Questions
    const topQList = document.getElementById('ai-top-questions-list');
    if (topQList) {
      topQList.innerHTML = '';
      data.top_questions.forEach((q, idx) => {
        const item = document.createElement('div');
        item.className = 'p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800 text-xs flex items-center justify-between';
        item.innerHTML = `
          <div class="truncate pr-2">
            <span class="font-bold text-sky-700 mr-1.5">#${idx + 1}</span>
            <span class="font-medium text-slate-800 dark:text-slate-200">${escapeHtml(q.question)}</span>
          </div>
          <span class="px-2 py-0.5 rounded-full bg-sky-100 dark:bg-sky-950 text-sky-700 text-[10px] font-bold font-mono">${q.count}</span>
        `;
        topQList.appendChild(item);
      });
    }

    // Top Concepts & Codes
    const topCList = document.getElementById('ai-top-concepts-list');
    if (topCList) {
      topCList.innerHTML = '';
      data.top_retrieved_concepts.forEach(c => {
        const chip = document.createElement('div');
        chip.className = 'p-2 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-100 dark:border-slate-800 text-xs flex items-center justify-between';
        chip.innerHTML = `
          <span class="font-semibold text-slate-800 dark:text-slate-200 truncate">${escapeHtml(c.concept)}</span>
          <span class="text-[10px] font-bold text-teal-700 font-mono ml-2">${c.count}x</span>
        `;
        topCList.appendChild(chip);
      });
    }
  } catch (err) {
    console.error('Failed to load AI telemetry:', err);
  }
}

// 2. Load Chat Logs for Inspection
async function loadAiChatLogs(page = 1) {
  aiLogsPage = page;
  const tbody = document.getElementById('ai-chat-logs-tbody');
  const countEl = document.getElementById('ai-chat-logs-total-count');
  if (!tbody) return;

  tbody.innerHTML = `<tr><td colspan="8" class="p-6 text-center text-xs text-slate-400">Loading audit chat logs...</td></tr>`;

  const search = document.getElementById('ai-logs-search') ? document.getElementById('ai-logs-search').value : '';
  const status = document.getElementById('ai-logs-status-filter') ? document.getElementById('ai-logs-status-filter').value : '';

  let url = `/api/v1/admin/ai-chat-logs?page=${page}&page_size=15`;
  if (search) url += `&search=${encodeURIComponent(search)}`;
  if (status && status !== 'all') url += `&status=${encodeURIComponent(status)}`;

  try {
    const data = await apiGet(url);
    tbody.innerHTML = '';

    if (countEl) countEl.innerText = `${data.total.toLocaleString()} log entries`;

    if (!data.logs || data.logs.length === 0) {
      tbody.innerHTML = `<tr><td colspan="8" class="p-6 text-center text-xs text-slate-400">No chat logs found matching filter.</td></tr>`;
      renderPaginationControls('ai-chat-logs-pagination', 1, 1, () => {});
      return;
    }

    window.currentAdminChatLogs = data.logs;

    data.logs.forEach(log => {
      const tr = document.createElement('tr');
      tr.className = 'border-b border-slate-100 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40 text-xs';
      
      let statusBadge = '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">Grounded Match</span>';
      if (log.response_status === 'no_match') {
        statusBadge = '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-amber-50 text-amber-700 border border-amber-200">No Concept</span>';
      } else if (log.response_status === 'error') {
        statusBadge = '<span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-rose-50 text-rose-700 border border-rose-200">Failed</span>';
      }

      const conceptsStr = (log.retrieved_concepts || []).slice(0, 2).join(', ') || 'None';

      tr.innerHTML = `
        <td class="p-3 font-mono font-bold text-slate-400">#${log.id}</td>
        <td class="p-3">
          <div class="font-bold text-slate-800 dark:text-slate-100">${escapeHtml(log.user_name || 'Healthcare User')}</div>
          <div class="text-[10px] text-slate-400 font-mono">${escapeHtml(log.user_id || 'N/A')} • ${escapeHtml(log.user_role || '')}</div>
        </td>
        <td class="p-3 max-w-xs truncate font-medium text-slate-900 dark:text-white" title="${escapeHtml(log.question)}">
          ${escapeHtml(log.question)}
        </td>
        <td class="p-3 max-w-xs truncate text-slate-600 dark:text-slate-400 font-mono text-[11px]">
          ${escapeHtml(conceptsStr)}
        </td>
        <td class="p-3">${statusBadge}</td>
        <td class="p-3 font-mono text-[10px] text-slate-500 whitespace-nowrap">${escapeHtml((log.created_at || '').slice(0, 19).replace('T', ' '))}</td>
        <td class="p-3 font-mono text-[11px] text-slate-500">${log.response_time_ms} ms</td>
        <td class="p-3 text-right">
          <button type="button" data-inspect-log-id="${log.id}" class="px-3 py-1 rounded-lg text-xs font-semibold bg-sky-50 text-sky-700 hover:bg-sky-100 transition-colors">
            Inspect ↗
          </button>
        </td>
      `;
      const inspectBtn = tr.querySelector('[data-inspect-log-id]');
      if (inspectBtn) {
        inspectBtn.addEventListener('click', () => inspectChatLogModal(log.id));
      }
      tbody.appendChild(tr);
    });

    renderPaginationControls('ai-chat-logs-pagination', data.page, Math.ceil(data.total / data.page_size), (p) => loadAiChatLogs(p));
  } catch (err) {
    console.error('Failed to load chat logs:', err);
    tbody.innerHTML = `<tr><td colspan="8" class="p-6 text-center text-xs text-rose-500">${escapeHtml(err.message)}</td></tr>`;
  }
}

function onAiLogsSearchInput() {
  clearTimeout(aiLogsSearchTimer);
  aiLogsSearchTimer = setTimeout(() => {
    loadAiChatLogs(1);
  }, 350);
}

function inspectChatLogModal(logId) {
  const log = (window.currentAdminChatLogs || []).find(l => l.id === logId);
  if (!log) return;

  const modal = document.getElementById('modal-inspect-ai-log');
  const content = document.getElementById('inspect-ai-log-content');
  if (!modal || !content) return;

  modal.classList.remove('hidden');

  content.innerHTML = `
    <div class="space-y-4 text-xs">
      <div class="p-3 rounded-2xl bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 grid grid-cols-2 sm:grid-cols-4 gap-2">
        <div>
          <span class="text-[10px] text-slate-400 uppercase font-bold block">Log ID</span>
          <span class="font-mono font-bold text-sky-700">#${log.id}</span>
        </div>
        <div>
          <span class="text-[10px] text-slate-400 uppercase font-bold block">User</span>
          <span class="font-semibold text-slate-800">${escapeHtml(log.user_name)}</span>
        </div>
        <div>
          <span class="text-[10px] text-slate-400 uppercase font-bold block">Response Time</span>
          <span class="font-mono font-bold text-teal-700">${log.response_time_ms} ms</span>
        </div>
        <div>
          <span class="text-[10px] text-slate-400 uppercase font-bold block">Timestamp</span>
          <span class="text-[10px] text-slate-500">${log.created_at}</span>
        </div>
      </div>

      <div class="space-y-1">
        <label class="font-bold text-slate-700 dark:text-slate-300">Clinician Prompt / Question:</label>
        <div class="p-3 rounded-xl bg-sky-50 dark:bg-slate-800 text-sky-900 dark:text-sky-200 font-medium whitespace-pre-wrap">${escapeHtml(log.question)}</div>
      </div>

      <div class="space-y-1">
        <label class="font-bold text-slate-700 dark:text-slate-300">Generated / Retrieved Clinical Guidance:</label>
        <div class="p-4 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 text-slate-800 dark:text-slate-200 whitespace-pre-wrap leading-relaxed max-h-60 overflow-y-auto custom-scrollbar">${escapeHtml(log.response)}</div>
      </div>

      <div class="grid grid-cols-2 gap-3">
        <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700">
          <span class="text-[10px] font-bold text-slate-400 uppercase block mb-1">Retrieved Concepts:</span>
          <div class="font-mono text-[11px] text-slate-700 dark:text-slate-300">${(log.retrieved_concepts || []).join(', ') || 'None'}</div>
        </div>
        <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700">
          <span class="text-[10px] font-bold text-slate-400 uppercase block mb-1">Retrieved Morbidity Codes:</span>
          <div class="font-mono text-[11px] text-sky-700 dark:text-sky-300 font-bold">${(log.retrieved_codes || []).join(', ') || 'None'}</div>
        </div>
      </div>
    </div>
  `;
}
