// frontend/admin/interactive-lab.js - Interactive Administration Studio & Diagnostic Lab

document.addEventListener('DOMContentLoaded', () => {
  // Setup event listeners if present
  const confSlider = document.getElementById('ai-lab-conf-slider');
  const confVal = document.getElementById('ai-lab-conf-val');
  if (confSlider && confVal) {
    confSlider.addEventListener('input', (e) => {
      confVal.innerText = `${Math.round(e.target.value * 100)}%`;
    });
  }
});

// 1. Initialize Interactive Studio
async function initInteractiveLab() {
  await loadDiagnosticsHub();
  await switchMongoTab('access_emails');
  // If SQL input is empty, load a default query
  const sqlInput = document.getElementById('admin-sql-input');
  if (sqlInput && !sqlInput.value.trim()) {
    setQuickSqlQuery('morbidities_by_system');
  }
}

// ============================================================================
// PART A: SAFE SQL QUERY STUDIO
// ============================================================================

const SQL_PRESETS = {
  morbidities_by_system: `SELECT system, category, COUNT(*) as code_count 
FROM ayush_codes 
GROUP BY system, category 
ORDER BY code_count DESC 
LIMIT 12;`,

  top_user_activities: `SELECT u.id, u.username, u.role, u.is_active, COUNT(a.id) as logged_actions
FROM users u 
LEFT JOIN user_activity_logs a ON u.id = a.user_id 
GROUP BY u.id 
ORDER BY logged_actions DESC;`,

  recent_ai_telemetry: `SELECT id, question, response_status, response_time_ms, created_at 
FROM ai_chat_logs 
ORDER BY id DESC 
LIMIT 12;`,

  unverified_mappings: `SELECT id, system_type, source_code, source_display, target_code, target_display, ai_confidence, status 
FROM mapping_verifications 
WHERE LOWER(status) = 'pending' 
LIMIT 12;`,

  abha_patients: `SELECT id, abha_id, name, gender, age, city, state, created_at 
FROM patients 
ORDER BY id DESC 
LIMIT 12;`
};

function setQuickSqlQuery(presetKey) {
  const sqlInput = document.getElementById('admin-sql-input');
  if (sqlInput && SQL_PRESETS[presetKey]) {
    sqlInput.value = SQL_PRESETS[presetKey];
    runSqlQuery();
  }
}

async function runSqlQuery() {
  const sqlInput = document.getElementById('admin-sql-input');
  const outputContainer = document.getElementById('admin-sql-output-container');
  const metaBadge = document.getElementById('admin-sql-meta-badge');
  const errorBox = document.getElementById('admin-sql-error');

  if (!sqlInput) return;
  const query = sqlInput.value.trim();
  if (!query) {
    showToast('Please enter an SQL query to execute.', 'warning');
    return;
  }

  if (errorBox) errorBox.classList.add('hidden');
  if (outputContainer) {
    outputContainer.innerHTML = `
      <div class="p-8 text-center text-xs text-slate-400 flex flex-col items-center justify-center gap-2">
        <svg class="animate-spin w-5 h-5 text-amber-500" viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="10" stroke-width="3" stroke-dasharray="32" stroke-linecap="round"/></svg>
        <span>Executing query in SQLite engine...</span>
      </div>
    `;
  }

  try {
    const res = await apiPost('/api/v1/admin/sql-console', { query, limit: 50 });
    
    if (metaBadge) {
      metaBadge.innerHTML = `
        <span class="px-2 py-0.5 rounded-full bg-emerald-950 text-emerald-400 border border-emerald-800 text-[10px] font-mono font-bold">
          ⚡ ${res.duration_ms} ms
        </span>
        <span class="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 border border-slate-700 text-[10px] font-mono">
          ${res.count} rows returned
        </span>
      `;
    }

    if (!res.columns || res.columns.length === 0 || res.rows.length === 0) {
      outputContainer.innerHTML = `
        <div class="p-8 text-center text-xs text-slate-400">
          Query executed successfully in ${res.duration_ms} ms. Zero rows returned.
        </div>
      `;
      return;
    }

    // Render interactive data table
    let tableHtml = `
      <div class="overflow-x-auto custom-scrollbar">
        <table class="w-full text-left border-collapse text-xs">
          <thead>
            <tr class="border-b border-slate-800 bg-slate-900/80 text-[10px] font-bold text-slate-400 uppercase font-mono">
    `;

    res.columns.forEach(col => {
      tableHtml += `<th class="p-2.5 whitespace-nowrap">${escapeHtml(col)}</th>`;
    });

    tableHtml += `
            </tr>
          </thead>
          <tbody class="divide-y divide-slate-800/60 font-mono text-[11px]">
    `;

    res.rows.forEach((row, idx) => {
      const rowBg = idx % 2 === 0 ? 'bg-slate-950/40' : 'bg-slate-900/40';
      tableHtml += `<tr class="${rowBg} hover:bg-slate-800/50 transition-colors">`;
      row.forEach(val => {
        const isNull = val === 'NULL';
        const cellClass = isNull ? 'text-slate-500 italic' : 'text-slate-200';
        tableHtml += `<td class="p-2.5 whitespace-nowrap ${cellClass}">${escapeHtml(val)}</td>`;
      });
      tableHtml += `</tr>`;
    });

    tableHtml += `
          </tbody>
        </table>
      </div>
    `;

    outputContainer.innerHTML = tableHtml;

  } catch (err) {
    if (metaBadge) metaBadge.innerHTML = '';
    if (outputContainer) outputContainer.innerHTML = '';
    if (errorBox) {
      errorBox.classList.remove('hidden');
      errorBox.innerText = `Error: ${err.message}`;
    }
  }
}

// ============================================================================
// PART B: INTERACTIVE AI MATCHING & CLINICAL LAB
// ============================================================================

function setAiLabPrompt(term) {
  const input = document.getElementById('ai-lab-query-input');
  if (input) {
    input.value = term;
    runAiLabSimulation();
  }
}

async function runAiLabSimulation() {
  const queryInput = document.getElementById('ai-lab-query-input');
  const algoSelect = document.getElementById('ai-lab-algo-select');
  const systemSelect = document.getElementById('ai-lab-system-select');
  const confSlider = document.getElementById('ai-lab-conf-slider');
  const resultsContainer = document.getElementById('ai-lab-results-container');
  const metaBadge = document.getElementById('ai-lab-meta-badge');

  if (!queryInput) return;
  const query = queryInput.value.trim();
  if (!query) {
    showToast('Enter a clinical concept or symptom prompt.', 'warning');
    return;
  }

  const algorithm = algoSelect ? algoSelect.value : 'hybrid';
  const system = systemSelect ? systemSelect.value : 'all';
  const minConfidence = confSlider ? parseFloat(confSlider.value) : 0.3;

  if (resultsContainer) {
    resultsContainer.innerHTML = `
      <div class="p-12 text-center text-xs text-slate-400 flex flex-col items-center justify-center gap-2">
        <svg class="animate-spin w-6 h-6 text-teal-400" viewBox="0 0 24 24" fill="none" stroke="currentColor"><circle cx="12" cy="12" r="10" stroke-width="3" stroke-dasharray="32" stroke-linecap="round"/></svg>
        <span>Running FTS5 BM25 + Trigram Grounded Simulation...</span>
      </div>
    `;
  }

  try {
    const res = await apiPost('/api/v1/admin/ai-lab/simulate', {
      query,
      algorithm,
      system,
      min_confidence: minConfidence,
      limit: 6
    });

    if (metaBadge) {
      metaBadge.innerHTML = `
        <span class="px-2 py-0.5 rounded-full bg-teal-950 text-teal-300 border border-teal-800 text-[10px] font-mono font-bold">
          ⚡ Latency: ${res.execution_time_ms} ms
        </span>
        <span class="px-2 py-0.5 rounded-full bg-slate-800 text-slate-300 border border-slate-700 text-[10px] font-mono">
          ${res.total_results} candidates retrieved
        </span>
      `;
    }

    if (!res.results || res.results.length === 0) {
      resultsContainer.innerHTML = `
        <div class="p-8 text-center text-xs text-amber-400 bg-amber-950/20 border border-amber-900/40 rounded-2xl space-y-1">
          <div class="font-bold">No Matching Grounded Concepts Found</div>
          <p class="text-[11px] text-slate-400">Zero concepts met the ${Math.round(minConfidence * 100)}% confidence threshold under ${algorithm} search. Try lowering threshold or widening system filter.</p>
        </div>
      `;
      return;
    }

    let cardsHtml = `<div class="space-y-3">`;

    res.results.forEach(m => {
      let sysColor = 'bg-sky-500/20 text-sky-400 border-sky-500/30';
      if (m.system_type.toLowerCase() === 'ayurveda') sysColor = 'bg-emerald-500/20 text-emerald-400 border-emerald-500/30';
      else if (m.system_type.toLowerCase() === 'unani') sysColor = 'bg-amber-500/20 text-amber-400 border-amber-500/30';

      const confPct = Math.round(m.confidence_pct);
      let meterColor = 'bg-emerald-500';
      if (confPct < 60) meterColor = 'bg-amber-500';
      if (confPct < 40) meterColor = 'bg-rose-500';

      cardsHtml += `
        <div class="p-4 rounded-2xl bg-slate-900 border border-slate-800 hover:border-slate-700 transition-all space-y-3">
          
          <div class="flex items-start justify-between gap-3">
            <div>
              <div class="flex items-center gap-2">
                <span class="px-2 py-0.5 rounded-md text-[10px] font-extrabold uppercase border font-mono ${sysColor}">
                  ${escapeHtml(m.system_type)}
                </span>
                <span class="text-[10px] font-mono text-slate-400 bg-slate-800 px-2 py-0.5 rounded-md">
                  Rank #${m.rank}
                </span>
                <span class="text-[10px] font-mono text-sky-400 bg-sky-950/40 border border-sky-800/40 px-2 py-0.5 rounded-md">
                  ${escapeHtml(m.match_strategy)}
                </span>
              </div>

              <div class="mt-1.5 flex items-baseline gap-2">
                <h4 class="font-bold text-sm text-white">${escapeHtml(m.namaste_display)}</h4>
                ${m.native_script ? `<span class="text-xs text-amber-300 font-serif font-medium">(${escapeHtml(m.native_script)})</span>` : ''}
                <span class="text-xs font-mono font-bold text-sky-400">${escapeHtml(m.namaste_code)}</span>
              </div>
            </div>

            <!-- Confidence Meter -->
            <div class="text-right flex-shrink-0">
              <span class="text-xs font-black font-mono text-white">${confPct}%</span>
              <div class="w-16 h-1.5 bg-slate-800 rounded-full overflow-hidden mt-1">
                <div class="${meterColor} h-full rounded-full" style="width: ${confPct}%"></div>
              </div>
            </div>
          </div>

          <!-- Crosswalked Codes Mapping Pill Box -->
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2 p-2.5 rounded-xl bg-slate-950/60 border border-slate-800 text-xs">
            <div>
              <span class="text-[9px] uppercase font-bold text-slate-500 block">WHO ICD-11 TM2 Code</span>
              <span class="font-bold text-teal-400 font-mono">${escapeHtml(m.icd11_tm2_code || 'N/A')}</span>
              <span class="text-[11px] text-slate-300 block truncate">${escapeHtml(m.icd11_tm2_display || '')}</span>
            </div>
            <div>
              <span class="text-[9px] uppercase font-bold text-slate-500 block">Biomedical MMS Code</span>
              <span class="font-bold text-indigo-400 font-mono">${escapeHtml(m.biomedical_code || 'Crosswalk in progress')}</span>
              <span class="text-[11px] text-slate-300 block truncate">${escapeHtml(m.biomedical_display || '')}</span>
            </div>
          </div>

          <!-- Explanation Details -->
          <div class="text-[11px] text-slate-400 flex items-center justify-between">
            <span>Rationale: <strong class="text-slate-300">${escapeHtml(m.explanation || 'Grounded in database')}</strong></span>
            <span class="text-[10px] font-mono text-slate-500 uppercase">Equivalence: ${escapeHtml(m.equivalence || 'Equivalent')}</span>
          </div>

        </div>
      `;
    });

    cardsHtml += `</div>`;
    resultsContainer.innerHTML = cardsHtml;

  } catch (err) {
    if (resultsContainer) {
      resultsContainer.innerHTML = `<div class="p-6 text-center text-xs text-rose-500">Simulation Error: ${escapeHtml(err.message)}</div>`;
    }
  }
}

// ============================================================================
// PART C: MULTI-DATABASE DIAGNOSTICS & MONGODB PING
// ============================================================================

async function loadDiagnosticsHub() {
  const sqliteBox = document.getElementById('diag-sqlite-info');
  const mongoBox = document.getElementById('diag-mongo-info');

  try {
    const data = await apiGet('/api/v1/admin/diagnostics');

    if (sqliteBox) {
      const s = data.sqlite;
      sqliteBox.innerHTML = `
        <div class="space-y-2 text-xs">
          <div class="flex items-center justify-between">
            <span class="text-slate-400">Database Engine:</span>
            <span class="font-bold text-white font-mono">SQLite 3 (FTS5 Enabled)</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-slate-400">File Size:</span>
            <span class="font-bold text-emerald-400 font-mono">${s.size_mb} MB</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-slate-400">Integrity Check:</span>
            <span class="px-2 py-0.5 rounded text-[10px] font-bold font-mono bg-emerald-950 text-emerald-400 border border-emerald-800 uppercase">
              ${s.integrity_check}
            </span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-slate-400">Total System Tables:</span>
            <span class="font-bold text-white font-mono">${s.total_tables}</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-slate-400">AYUSH Morbidities:</span>
            <span class="font-bold text-emerald-400 font-mono">${s.total_ayush_codes.toLocaleString()}</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-slate-400">Harmonized Crosswalks:</span>
            <span class="font-bold text-sky-400 font-mono">${s.total_concept_mappings.toLocaleString()}</span>
          </div>
        </div>
      `;
    }

    if (mongoBox) {
      const m = data.mongodb;
      const statusBadge = m.connected 
        ? `<span class="px-2 py-0.5 rounded text-[10px] font-bold font-mono bg-emerald-950 text-emerald-400 border border-emerald-800">CONNECTED (Port ${m.port})</span>`
        : `<span class="px-2 py-0.5 rounded text-[10px] font-bold font-mono bg-amber-950 text-amber-400 border border-amber-800">NOT LISTENING (Port ${m.port})</span>`;

      mongoBox.innerHTML = `
        <div class="space-y-2 text-xs">
          <div class="flex items-center justify-between">
            <span class="text-slate-400">Configured Host:</span>
            <span class="font-bold text-white font-mono">${escapeHtml(m.host)}</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-slate-400">Standard Port:</span>
            <span class="font-bold text-amber-400 font-mono">${m.port}</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-slate-400">Database Name:</span>
            <span class="font-bold text-white font-mono">${escapeHtml(m.database)}</span>
          </div>
          <div class="flex items-center justify-between">
            <span class="text-slate-400">Socket Reachability:</span>
            ${statusBadge}
          </div>
          <div class="pt-2 border-t border-slate-800 text-[10px] text-slate-400 font-mono truncate">
            URL: ${escapeHtml(m.configured_url)}
          </div>
        </div>
      `;
    }

  } catch (err) {
    console.error('Failed to load diagnostics:', err);
  }
}

async function pingMongoDbAction() {
  const pingBtn = document.getElementById('diag-mongo-ping-btn');
  if (pingBtn) pingBtn.innerText = 'Pinging...';
  await loadDiagnosticsHub();
  if (pingBtn) pingBtn.innerText = 'Ping Port 27017 ↻';
  showToast('MongoDB socket diagnostics updated.');
}


// ============================================================================
// PART D: MONGODB ACCESS EMAILS & AI ASSISTANT EXPLORER
// ============================================================================

let currentMongoCollection = 'access_emails';

async function switchMongoTab(collectionName) {
  currentMongoCollection = collectionName;
  const emailsBtn = document.getElementById('mongo-tab-emails-btn');
  const chatsBtn = document.getElementById('mongo-tab-chats-btn');

  if (collectionName === 'access_emails') {
    if (emailsBtn) emailsBtn.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold text-white bg-brand-teal shadow-xs transition-all";
    if (chatsBtn) chatsBtn.className = "px-3.5 py-1.5 rounded-xl text-xs font-medium text-brand-navy bg-brand-bg hover:bg-brand-accent transition-all";
  } else {
    if (emailsBtn) emailsBtn.className = "px-3.5 py-1.5 rounded-xl text-xs font-medium text-brand-navy bg-brand-bg hover:bg-brand-accent transition-all";
    if (chatsBtn) chatsBtn.className = "px-3.5 py-1.5 rounded-xl text-xs font-bold text-white bg-brand-teal shadow-xs transition-all";
  }

  await loadMongoDbCollectionData();
}

async function loadMongoDbCollectionData() {
  const container = document.getElementById('mongo-docs-container');
  const countBadge = document.getElementById('mongo-docs-count-badge');
  const searchVal = document.getElementById('mongo-search-input') ? document.getElementById('mongo-search-input').value : '';

  if (!container) return;
  container.innerHTML = `<div class="p-8 text-center text-xs text-brand-muted">Loading MongoDB ${escapeHtml(currentMongoCollection)} documents...</div>`;

  try {
    if (currentMongoCollection === 'access_emails') {
      let url = '/api/v1/admin/mongodb/access-emails?limit=30';
      if (searchVal) url += `&search=${encodeURIComponent(searchVal)}`;
      const res = await apiGet(url);

      if (countBadge) {
        countBadge.innerText = `${res.total} Access Emails (${res.source})`;
      }

      if (!res.emails || res.emails.length === 0) {
        container.innerHTML = `<div class="p-8 text-center text-xs text-brand-muted">No access emails found. Click '+ Simulate Access Email' to create one.</div>`;
        return;
      }

      let html = `<div class="space-y-3">`;
      res.emails.forEach(e => {
        let typeBadge = 'bg-sky-50 text-sky-700 border-sky-200';
        if (e.email_type === 'welcome_access') typeBadge = 'bg-emerald-50 text-emerald-700 border-emerald-200';
        else if (e.email_type === 'password_reset') typeBadge = 'bg-amber-50 text-amber-700 border-amber-200';
        else if (e.email_type === 'login_alert') typeBadge = 'bg-indigo-50 text-indigo-700 border-indigo-200';

        html += `
          <div class="p-4 rounded-2xl bg-white border border-brand-border hover:border-brand-teal/50 transition-all space-y-2 shadow-2xs">
            <div class="flex items-start justify-between gap-2">
              <div>
                <div class="flex items-center gap-2">
                  <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold uppercase border ${typeBadge}">
                    ${escapeHtml(e.email_type)}
                  </span>
                  <span class="text-xs font-bold text-brand-navy">${escapeHtml(e.subject)}</span>
                </div>
                <div class="text-[11px] text-brand-muted mt-1">
                  Recipient: <strong class="text-brand-navy">${escapeHtml(e.recipient_name)}</strong> &lt;<span class="text-brand-teal font-mono">${escapeHtml(e.recipient_email)}</span>&gt;
                  • Role: <span class="text-brand-navy capitalize">${escapeHtml(e.recipient_role)}</span>
                </div>
              </div>
              <div class="text-right flex-shrink-0">
                <span class="px-2 py-0.5 rounded-full text-[10px] font-mono font-bold bg-emerald-50 text-emerald-700 border border-emerald-200 uppercase">
                  ${escapeHtml(e.status)}
                </span>
                <span class="text-[10px] text-brand-muted block font-mono mt-1">${formatDateShort(e.created_at)}</span>
              </div>
            </div>

            <div class="p-2.5 rounded-xl bg-brand-bg border border-brand-border text-xs text-brand-navy font-sans leading-relaxed">
              ${escapeHtml(e.body_text)}
            </div>

            ${e.facility_name ? `<div class="text-[10px] text-brand-muted font-mono">Facility: ${escapeHtml(e.facility_name)} • DocID: ${escapeHtml(e._id || e.email_id)}</div>` : ''}
          </div>
        `;
      });
      html += `</div>`;
      container.innerHTML = html;

    } else {
      // AI Assistant Chats
      let url = '/api/v1/admin/mongodb/ai-chats?limit=30';
      if (searchVal) url += `&search=${encodeURIComponent(searchVal)}`;
      const res = await apiGet(url);

      if (countBadge) {
        countBadge.innerText = `${res.total} AI Assistant Turns (${res.source})`;
      }

      if (!res.interactions || res.interactions.length === 0) {
        container.innerHTML = `<div class="p-8 text-center text-xs text-brand-muted">No AI assistant interaction records found.</div>`;
        return;
      }

      let html = `<div class="space-y-3">`;
      res.interactions.forEach(c => {
        const concepts = c.retrieved_concepts || [];
        html += `
          <div class="p-4 rounded-2xl bg-white border border-brand-border hover:border-brand-teal/50 transition-all space-y-2.5 shadow-2xs">
            <div class="flex items-start justify-between gap-2">
              <div class="flex items-center gap-2">
                <span class="px-2 py-0.5 rounded text-[10px] font-mono font-bold bg-brand-tealLight text-brand-teal border border-brand-teal/20 uppercase">
                  ${escapeHtml(c.grounding_status)}
                </span>
                <span class="text-xs font-bold text-brand-navy">Q: "${escapeHtml(c.question)}"</span>
              </div>
              <div class="flex items-center gap-2">
                <span class="px-2 py-0.5 rounded-full text-[10px] font-mono text-brand-navy bg-brand-bg border border-brand-border">
                  ⚡ ${c.response_time_ms} ms
                </span>
                <span class="text-[10px] text-brand-muted font-mono">${formatDateShort(c.created_at)}</span>
              </div>
            </div>

            <div class="p-3 rounded-xl bg-brand-bg border border-brand-border text-xs text-brand-navy leading-relaxed font-sans">
              <strong class="text-brand-teal block mb-1">Grounded Response:</strong>
              ${escapeHtml(c.response)}
            </div>

            ${concepts.length > 0 ? `
              <div class="flex flex-wrap items-center gap-1.5 pt-1">
                <span class="text-[10px] font-bold uppercase text-brand-muted">Grounded Codes:</span>
                ${concepts.map(con => `
                  <span class="px-2 py-0.5 rounded-md bg-brand-accent text-brand-navy border border-brand-border text-[10px] font-mono">
                    ${escapeHtml(con.namaste_code || con.code || '')} ${escapeHtml(con.namaste_display || con.display || '')}
                  </span>
                `).join('')}
              </div>
            ` : ''}

            <div class="text-[10px] text-brand-muted font-mono flex items-center justify-between pt-1 border-t border-brand-border">
              <span>Practitioner: ${escapeHtml(c.user_name || 'Clinician')} (${escapeHtml(c.user_role || 'practitioner')})</span>
              <span>Session: ${escapeHtml(c.session_id)}</span>
            </div>
          </div>
        `;
      });
      html += `</div>`;
      container.innerHTML = html;
    }

  } catch (err) {
    container.innerHTML = `<div class="p-6 text-center text-xs text-rose-600">Error loading MongoDB data: ${escapeHtml(err.message)}</div>`;
  }
}

async function simulateMongoAccessEmail() {
  const email = prompt("Enter practitioner email address to simulate access notice:", "dr.neha.singh@ayurveda.gov.in");
  if (!email) return;

  try {
    const res = await apiPost('/api/v1/admin/mongodb/access-emails/simulate', {
      recipient_email: email,
      recipient_name: "Dr. Neha Singh, BAMS",
      recipient_role: "ayush_practitioner",
      email_type: "welcome_access",
      subject: "AYUSHBridge Clinical Terminology Access Confirmation",
      body_text: "Welcome Dr. Neha Singh. Your access to AYUSHBridge NAMASTE & ICD-11 TM2 dual-coding platform has been officially provisioned."
    });
    showToast('Simulated access email document inserted into MongoDB!');
    await switchMongoTab('access_emails');
  } catch (err) {
    showToast(err.message, 'error');
  }
}

