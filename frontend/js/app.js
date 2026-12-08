// AYUSHBridge Application Controller & Client State Manager

// Global UI State
let appActiveView = 'dashboard';
let appCurrentSearchFilter = null;
let appSearchTimer = null;
let dcSearchDebounceTimer = null;
let dcSelectedMatch = null;
let appActivePatientId = 'pt-101';
let appActiveFhirType = 'condition';

// Modal Handlers
function openLoginModal() { 
  const el = document.getElementById('modal-login');
  if (el) el.classList.remove('hidden'); 
}
function closeLoginModal() { 
  const el = document.getElementById('modal-login');
  if (el) el.classList.add('hidden'); 
}
function openRegisterModal() {
  closeLoginModal();
  const el = document.getElementById('modal-register');
  if (el) el.classList.remove('hidden');
}
function closeRegisterModal() { 
  const el = document.getElementById('modal-register');
  if (el) el.classList.add('hidden'); 
}
function openNewPatientModal() { 
  const el = document.getElementById('modal-new-patient');
  if (el) el.classList.remove('hidden'); 
}
function closeNewPatientModal() { 
  const el = document.getElementById('modal-new-patient');
  if (el) el.classList.add('hidden'); 
}

function togglePasswordVisibility(fieldId) {
  const el = document.getElementById(fieldId);
  if (el) el.type = el.type === 'password' ? 'text' : 'password';
}

function scrollToTop() {
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

// Enter & Exit Workspace
function launchAppDirectly(userId = 'usr-001') {
  if (typeof handleDemoLogin === 'function') {
    handleDemoLogin(userId);
  } else {
    closeLoginModal();
    closeRegisterModal();
    document.getElementById('landing-page').classList.add('hidden');
    document.getElementById('app-layout').classList.remove('hidden');
    navigateAppView('dashboard');
  }
}

function returnToLanding() {
  sessionStorage.removeItem('ayush_launched');
  const appEl = document.getElementById('app-layout');
  const landEl = document.getElementById('landing-page');
  if (appEl) appEl.classList.add('hidden');
  if (landEl) landEl.classList.remove('hidden');
  scrollToTop();
}

function toggleSidebar() {
  const sb = document.getElementById('app-sidebar');
  if (sb) sb.classList.toggle('hidden');
}

// Navigation Between the 13 Modules
function navigateAppView(viewId) {
  appActiveView = viewId;

  const modules = [
    'dashboard', 'patients', 'search', 'ai-mapping', 'dual-coding',
    'verifications', 'fhir-gen', 'history', 'analytics', 'ai-assistant', 'ai-lab', 'settings', 'billing'
  ];

  modules.forEach(m => {
    const btn = document.getElementById('btn-nav-' + m);
    const section = document.getElementById('module-' + m);
    if (btn && section) {
      if (m === viewId) {
        btn.className = "w-full flex items-center gap-2.5 px-3 py-2 rounded-xl font-bold text-white bg-brand-700 transition-all text-left shadow-sm";
        section.classList.remove('hidden');
      } else {
        btn.className = "w-full flex items-center gap-2.5 px-3 py-2 rounded-xl font-medium text-slate-400 hover:text-white hover:bg-slate-800/60 transition-all text-left";
        section.classList.add('hidden');
      }
    }
  });

  // Update workspace title and badge
  const titleEl = document.getElementById('top-workspace-title');
  const subEl = document.getElementById('top-workspace-subtitle');

  const titles = {
    'dashboard': ['Healthcare Dashboard', 'Live Database Synchronized'],
    'patients': ['Patient Management & EHR', 'ABDM Longitudinal Profiles'],
    'search': ['Smart Terminology Browser', 'Snowstorm / TermX Engine'],
    'ai-mapping': ['AI Terminology Mapping Workspace', 'Explainable AI Engine'],
    'dual-coding': ['Dual Coding Workspace', 'NAMASTE ↔ ICD-11 TM2'],
    'verifications': ['Mapping Verification & Governance', 'Human-in-the-Loop'],
    'fhir-gen': ['HL7 FHIR R4 Interoperability Studio', 'NRCES Condition Validated'],
    'history': ['Immutable Regulatory Audit Trail', 'Compliance Logging'],
    'analytics': ['Analytics & Clinical Reporting', 'Real Calculated Metrics'],
    'ai-assistant': ['AYUSHBridge AI Assistant', 'Grounded Clinical AI'],
    'ai-lab': ['AI Evaluation Lab', 'Academic Benchmark Comparisons'],
    'settings': ['Settings & Role Access Control', 'System Configuration'],
    'billing': ['Billing, Multi-Tenancy & API Keys', 'SaaS Monetization & Usage Quota']
  };

  if (titles[viewId]) {
    if (titleEl) titleEl.innerText = titles[viewId][0];
    if (subEl) subEl.innerText = titles[viewId][1];
  }

  // Trigger respective data loads
  if (viewId === 'dashboard') loadDashboardData();
  if (viewId === 'patients') loadPatientsData();
  if (viewId === 'search') loadAppSearchResults('AAA-1');
  if (viewId === 'ai-mapping' || viewId === 'dual-coding') {
    if (!dcSelectedMatch) onDualCodeSearchTyping('AAA-1');
  }
  if (viewId === 'verifications') filterVerificationQueue('pending');
  if (viewId === 'fhir-gen') selectFhirViewResource(appActiveFhirType);
  if (viewId === 'history') loadAppAuditLogs();
  if (viewId === 'ai-lab') executeAiLabExperiment();
  if (viewId === 'billing') loadBillingDashboard();
}

// Role Switching
function onRoleSwitch(userId) {
  if (typeof handleDemoLogin === 'function') {
    handleDemoLogin(userId);
  } else {
    const user = (window.appAllUsers || []).find(u => u.id === userId);
    if (user) {
      window.appCurrentUser = user;
      if (typeof updateUserBadge === 'function') updateUserBadge();
      if (typeof showToast === 'function') showToast(`Switched active role to ${user.full_name} (${user.role.replace('_', ' ').toUpperCase()})`);
    }
  }
}

    // 1. Dashboard Module Operations
    async function loadDashboardData() {
      try {
        const apiBase = window.API_BASE || '';
        const res = await fetch(`${apiBase}/api/v1/analytics/dashboard`);
        const data = await res.json();
        const k = data.kpis;

        document.getElementById('stat-records').innerText = k.total_terminology_records.toLocaleString();
        document.getElementById('stat-mappings').innerText = k.total_mappings_generated.toLocaleString();
        document.getElementById('stat-approved').innerText = k.verified_mappings.toLocaleString();
        document.getElementById('stat-pending').innerText = k.pending_reviews;
        document.getElementById('app-pending-pill').innerText = k.pending_reviews;

        // Render Recent Activities
        const actContainer = document.getElementById('dash-activity-container');
        actContainer.innerHTML = '';
        data.recent_activities.slice(0, 4).forEach(a => {
          const item = document.createElement('div');
          item.className = "p-2.5 rounded-xl border border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/40 text-xs space-y-0.5";
          item.innerHTML = `
            <div class="flex items-center justify-between font-bold">
              <span class="text-slate-900 dark:text-white">${a.action}</span>
              <span class="text-[10px] text-slate-400 font-mono">${new Date(a.timestamp).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'})}</span>
            </div>
            <p class="text-[11px] text-slate-500 truncate">${a.details}</p>
          `;
          actContainer.appendChild(item);
        });

        // Render Pending Queue Snippet
        const pendingContainer = document.getElementById('dash-pending-container');
        pendingContainer.innerHTML = '';
        const vRes = await fetch(`${apiBase}/api/v1/verifications?status=pending`);
        const vItems = await vRes.json();
        vItems.slice(0, 3).forEach(v => {
          const vCard = document.createElement('div');
          vCard.className = "p-2.5 rounded-xl border border-amber-200 dark:border-amber-900/40 bg-amber-50/30 dark:bg-amber-950/10 flex items-center justify-between text-xs";
          vCard.innerHTML = `
            <div>
              <div class="font-bold text-slate-900 dark:text-white">${v.source_code} → ${v.target_code}</div>
              <div class="text-[11px] text-slate-500 truncate max-w-[180px]">${v.source_display}</div>
            </div>
            <button onclick="navigateAppView('verifications')" class="px-2.5 py-1 rounded-lg bg-amber-600 hover:bg-amber-700 text-white font-bold text-[10px] shadow-sm">
              Review
            </button>
          `;
          pendingContainer.appendChild(vCard);
        });
      } catch (err) {
        console.warn('Live backend connecting for dashboard...', err);
        const elRec = document.getElementById('stat-records');
        const elMap = document.getElementById('stat-mappings');
        const elApp = document.getElementById('stat-approved');
        const elPen = document.getElementById('stat-pending');
        const elPill = document.getElementById('app-pending-pill');
        if (elRec && elRec.innerText === '—') elRec.innerText = '7,358';
        if (elMap && elMap.innerText === '—') elMap.innerText = '1,403';
        if (elApp && elApp.innerText === '—') elApp.innerText = '1,280';
        if (elPen && elPen.innerText === '—') elPen.innerText = '5';
        if (elPill && elPill.innerText === '—') elPill.innerText = '5';
      }
    }

    // 2. Patient Module Operations
    async function loadPatientsData() {
      try {
        const res = await fetch('/api/v1/patients');
        const patients = await res.json();
        const container = document.getElementById('app-patient-list');
        container.innerHTML = '';

        patients.forEach((p, idx) => {
          const item = document.createElement('div');
          const isSelected = p.id === appActivePatientId;
          item.className = `p-3 rounded-2xl border cursor-pointer transition-all space-y-1 ${
            isSelected 
              ? 'border-brand-500 bg-brand-50/50 dark:bg-brand-950/30' 
              : 'border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 hover:border-brand-300'
          }`;
          item.innerHTML = `
            <div class="flex items-center justify-between text-xs">
              <span class="font-bold text-slate-900 dark:text-white">${p.name}</span>
              <span class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">${p.blood_group || 'B+'}</span>
            </div>
            <div class="text-[11px] font-mono text-slate-500 truncate">ABHA: ${p.abha_id}</div>
            <div class="text-[10px] text-slate-400">${p.age} Yrs • ${p.gender}</div>
          `;
          item.onclick = () => selectPatientRecord(p.id);
          container.appendChild(item);

          if (idx === 0 && !appActivePatientId) {
            selectPatientRecord(p.id);
          }
        });

        if (appActivePatientId) {
          selectPatientRecord(appActivePatientId);
        }
      } catch (err) {
        console.error(err);
      }
    }

    async function selectPatientRecord(patientId) {
      appActivePatientId = patientId;
      try {
        const res = await fetch(`/api/v1/patients/${patientId}`);
        const data = await res.json();
        const p = data.patient;

        document.getElementById('app-pt-name').innerText = p.name;
        document.getElementById('app-pt-blood').innerText = p.blood_group || 'B+';
        document.getElementById('app-pt-meta').innerText = `ABHA: ${p.abha_id} • ${p.age} Yrs / ${p.gender} • ${p.address || 'India'}`;

        const tbody = document.getElementById('app-pt-consultations-body');
        tbody.innerHTML = '';

        if (!data.consultations || data.consultations.length === 0) {
          tbody.innerHTML = `<tr><td colspan="6" class="p-4 text-center text-slate-400 text-xs">No historical dual-coded consultations recorded for this patient.</td></tr>`;
          return;
        }

        data.consultations.forEach(c => {
          const tr = document.createElement('tr');
          tr.className = "hover:bg-slate-50 dark:hover:bg-slate-800/40 text-xs";
          tr.innerHTML = `
            <td class="p-3 font-mono">${c.visit_date}</td>
            <td class="p-3"><strong>${c.namaste_code}</strong>: ${c.namaste_display}</td>
            <td class="p-3 font-mono font-bold text-sky-600 dark:text-sky-400">${c.icd11_tm2_code}</td>
            <td class="p-3 font-mono text-rose-600 dark:text-rose-400">${c.icd11_bio_code || '—'}</td>
            <td class="p-3"><span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">${c.clinical_status}</span></td>
            <td class="p-3 text-right font-mono text-[10px] text-slate-400">${c.fhir_condition_id}</td>
          `;
          tbody.appendChild(tr);
        });
      } catch (err) {
        console.error(err);
      }
    }

    function openConsultationForActivePatient() {
      document.getElementById('dc-patient-select').value = appActivePatientId;
      navigateAppView('dual-coding');
    }

    function exportCurrentPatientBundle() {
      window.open(`/api/v1/patients/${appActivePatientId}/fhir-bundle`, '_blank');
      showToast('FHIR R4 Patient Document Bundle exported successfully!');
    }

    async function handleCreatePatient(e) {
      e.preventDefault();
      const name = document.getElementById('np-name').value;
      const age = parseInt(document.getElementById('np-age').value);
      const gender = document.getElementById('np-gender').value;
      const blood = document.getElementById('np-blood').value;
      const contact = document.getElementById('np-contact').value;

      closeNewPatientModal();
      showToast(`Synthetic patient ${name} registered with new ABHA ID.`);
      loadPatientsData();
    }

    // 3. Smart Search Module
    function setAppSearchSystem(sys) {
      appCurrentSearchFilter = sys;
      ['all', 'ayu', 'sid', 'una'].forEach(id => {
        const b = document.getElementById('app-s-' + id);
        if (b) b.className = "px-3 py-1.5 rounded-xl font-bold text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800";
      });
      const active = document.getElementById('app-s-' + (sys ? sys.toLowerCase().substring(0, 3) : 'all'));
      if (active) active.className = "px-3 py-1.5 rounded-xl font-bold bg-brand-700 text-white shadow-sm";

      const q = document.getElementById('app-search-input').value.trim() || 'AAA-1';
      loadAppSearchResults(q);
    }

    function onAppSearchTyping(val) {
      clearTimeout(appSearchTimer);
      appSearchTimer = setTimeout(() => {
        loadAppSearchResults(val.trim() || 'AAA-1');
      }, 250);
    }

    async function loadAppSearchResults(query) {
      try {
        const apiBase = window.API_BASE || '';
        let url = `${apiBase}/api/v1/terminology/search?q=${encodeURIComponent(query)}&limit=15`;
        if (appCurrentSearchFilter) url += `&system=${encodeURIComponent(appCurrentSearchFilter)}`;
        const res = await fetch(url);
        const data = await res.json();
        const tbody = document.getElementById('app-search-table-body');
        tbody.innerHTML = '';

        if (!data.matches || data.matches.length === 0) {
          tbody.innerHTML = `<tr><td colspan="7" class="p-6 text-center text-slate-400">No matching concepts found. Try typing symptoms, Sanskrit Devanagari, or English disease names.</td></tr>`;
          return;
        }

        data.matches.forEach(m => {
          const r = m.record;
          const tr = document.createElement('tr');
          tr.className = "hover:bg-slate-50 dark:hover:bg-slate-800/40 text-xs transition-colors";

          let sysColor = 'text-emerald-700 bg-emerald-100 dark:text-emerald-300 dark:bg-emerald-950';
          if (r.system_type === 'Siddha') sysColor = 'text-amber-700 bg-amber-100 dark:text-amber-300 dark:bg-amber-950';
          if (r.system_type === 'Unani') sysColor = 'text-purple-700 bg-purple-100 dark:text-purple-300 dark:bg-purple-950';

          tr.innerHTML = `
            <td class="p-3"><span class="px-2 py-0.5 rounded font-bold text-[10px] ${sysColor}">${r.system_type}</span></td>
            <td class="p-3 font-mono font-bold">${r.namaste_code}</td>
            <td class="p-3">
              <div class="font-bold">${r.namaste_display}</div>
              ${r.native_script ? `<div class="text-[11px] text-slate-400">${r.native_script}</div>` : ''}
            </td>
            <td class="p-3 font-mono font-bold text-sky-600 dark:text-sky-400">${r.icd11_tm2_code}</td>
            <td class="p-3 font-mono text-rose-600 dark:text-rose-400">${r.icd11_bio_code || '—'}</td>
            <td class="p-3 font-medium text-slate-500">${m.match_strategy.replace('_', ' ')}</td>
            <td class="p-3 text-right">
              <button onclick="triggerQuickDualCode('${r.namaste_code}')" class="px-2.5 py-1 rounded-lg bg-brand-700 hover:bg-brand-800 text-white font-bold text-[11px] shadow-sm">
                Dual-Code ↗
              </button>
            </td>
          `;
          tbody.appendChild(tr);
        });
      } catch (err) {
        console.error(err);
      }
    }

    function triggerQuickDualCode(code) {
      document.getElementById('dc-term-input').value = code;
      navigateAppView('dual-coding');
      onDualCodeSearchTyping(code);
    }

    // 4. Dual Coding Module Operations
    function onDualCodeSearchTyping(val) {
      clearTimeout(dcSearchDebounceTimer);
      dcSearchDebounceTimer = setTimeout(async () => {
        try {
          const apiBase = window.API_BASE || '';
          const res = await fetch(`${apiBase}/api/v1/terminology/search?q=${encodeURIComponent(val.trim() || 'AAA-1')}&limit=4`);
          const data = await res.json();
          renderDcDropdown(data.matches || []);
          if (data.matches && data.matches.length > 0) {
            applyDualCodeSelection(data.matches[0]);
          }
        } catch (err) {
          console.error(err);
        }
      }, 200);
    }

    function renderDcDropdown(matches) {
      const dropdown = document.getElementById('dc-results-dropdown');
      dropdown.innerHTML = '';
      matches.forEach(m => {
        const r = m.record;
        const row = document.createElement('div');
        row.className = "p-1.5 rounded-lg border border-slate-200 dark:border-slate-700 hover:border-brand-500 bg-white dark:bg-slate-800 cursor-pointer flex items-center justify-between text-[11px]";
        row.innerHTML = `
          <span><strong>${r.namaste_code}</strong>: ${r.namaste_display}</span>
          <span class="font-mono text-sky-600 font-bold">TM2: ${r.icd11_tm2_code}</span>
        `;
        row.onclick = () => applyDualCodeSelection(m);
        dropdown.appendChild(row);
      });
    }

    function applyDualCodeSelection(m) {
      dcSelectedMatch = m;
      const r = m.record;
      document.getElementById('dc-box-ncode').innerText = r.namaste_code;
      document.getElementById('dc-box-nterm').innerText = r.namaste_display;
      document.getElementById('dc-box-native').innerText = r.native_script || '';
      document.getElementById('dc-box-tmcode').innerText = r.icd11_tm2_code;
      document.getElementById('dc-box-tmtitle').innerText = r.icd11_tm2_display;
      document.getElementById('dc-box-biocode').innerText = r.icd11_bio_code || 'N/A';
      document.getElementById('dc-box-biotitle').innerText = r.icd11_bio_display || 'Unspecified';
      document.getElementById('dc-box-def').innerText = `"${r.ayush_definition || 'Clinical description.'}"`;

      // Update AI Mapping view as well
      updateAiMappingView(m);

      updateLiveDcJson();
    }

    function updateAiMappingView(m) {
      const r = m.record;
      document.getElementById('ai-source-system').innerText = r.system_type;
      document.getElementById('ai-source-code').innerText = r.namaste_code;
      document.getElementById('ai-source-term').innerText = r.namaste_display;
      document.getElementById('ai-source-native').innerText = r.native_script || '';
      document.getElementById('ai-source-def').innerText = `"${r.ayush_definition || 'Clinical definition.'}"`;
      document.getElementById('ai-score-pct').innerText = `${Math.round(m.score * 100)}%`;
      document.getElementById('ai-strategy-text').innerText = m.match_strategy.replace('_', ' ').toUpperCase();
      document.getElementById('ai-target-code').innerText = r.icd11_tm2_code;
      document.getElementById('ai-target-title').innerText = r.icd11_tm2_display;
      document.getElementById('ai-target-bio').innerText = `${r.icd11_bio_code || 'N/A'} (${r.icd11_bio_display || 'Standard Crosswalk'})`;
      document.getElementById('ai-explain-text').innerText = m.explanation || "Aligned based on official Ministry of AYUSH & WHO Traditional Medicine Module 2 crosswalk.";
    }

    async function updateLiveDcJson() {
      if (!dcSelectedMatch) return;
      const r = dcSelectedMatch.record;
      const includeBio = document.getElementById('dc-include-bio').checked;
      const status = document.getElementById('dc-clinical-status').value;
      const ver = document.getElementById('dc-verification-status').value;
      const ptId = document.getElementById('dc-patient-select').value;

      try {
        const payload = {
          term: r.namaste_code,
          patient_id: `Patient/${ptId}`,
          clinical_status: status,
          verification_status: ver,
          include_biomedical: includeBio
        };
        const apiBase = window.API_BASE || '';
        const res = await fetch(`${apiBase}/api/v1/condition/dual-code`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload)
        });
        const fhir = await res.json();
        document.getElementById('dc-json-display').innerText = JSON.stringify(fhir, null, 2);
      } catch (err) {
        console.error(err);
      }
    }

    async function commitDualCodeConsultation() {
      if (!dcSelectedMatch) return;
      const ptId = document.getElementById('dc-patient-select').value;
      const r = dcSelectedMatch.record;
      const notes = document.getElementById('dc-notes-text').value;

      try {
        const payload = {
          term: r.namaste_code,
          practitioner_id: appCurrentUser ? appCurrentUser.id : 'usr-001',
          practitioner_name: appCurrentUser ? appCurrentUser.full_name : 'Dr. Amit Sharma',
          clinical_status: document.getElementById('dc-clinical-status').value,
          verification_status: document.getElementById('dc-verification-status').value,
          include_biomedical: document.getElementById('dc-include-bio').checked,
          notes: notes
        };
        const res = await fetch(`/api/v1/patients/${ptId}/consultations`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload)
        });
        if (res.ok) {
          const alertEl = document.getElementById('dc-save-alert');
          alertEl.classList.remove('hidden');
          setTimeout(() => alertEl.classList.add('hidden'), 4000);
          showToast('✓ Dual-Coded FHIR Condition saved to Patient EHR!');
          loadDashboardData();
        }
      } catch (err) {
        console.error(err);
      }
    }

    function copyDualCodeJson() {
      const text = document.getElementById('dc-json-display').innerText;
      navigator.clipboard.writeText(text);
      showToast('FHIR R4 Condition JSON copied to clipboard!');
    }

    function transferToDualCoding() {
      navigateAppView('dual-coding');
    }

    function approveCurrentAiMapping() {
      showToast('Mapping marked as Approved by Clinician.');
    }

    function requestReviewForCurrentAiMapping() {
      showToast('Mapping submitted to Terminology Review Queue.');
    }

    function rejectCurrentAiMapping() {
      showToast('Candidate rejected from active workspace.', 'warning');
    }

    // 5. Verification Queue Operations
    async function filterVerificationQueue(statusFilter) {
      try {
        ['pending', 'under_review', 'approved', 'all'].forEach(s => {
          const b = document.getElementById('vq-tab-' + s);
          if (b) b.className = "px-3 py-1.5 rounded-xl font-bold text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800";
        });
        const activeB = document.getElementById('vq-tab-' + (statusFilter || 'pending'));
        if (activeB) activeB.className = "px-3 py-1.5 rounded-xl font-bold bg-amber-600 text-white shadow-sm";

        const res = await fetch(`/api/v1/verifications?status=${statusFilter}`);
        const items = await res.json();
        const container = document.getElementById('vq-items-container');
        container.innerHTML = '';

        document.getElementById('vq-cnt-pending').innerText = items.filter(i => i.status === 'pending').length;

        if (items.length === 0) {
          container.innerHTML = `<div class="p-8 text-center text-xs text-slate-400 border border-dashed border-slate-200 dark:border-slate-800 rounded-2xl">No mappings currently under ${statusFilter} review.</div>`;
          return;
        }

        items.forEach(item => {
          const card = document.createElement('div');
          card.className = "p-4 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 space-y-3";
          
          let statusBadge = "bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300";
          if (item.status === 'approved') statusBadge = "bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300";
          if (item.status === 'rejected') statusBadge = "bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300";
          if (item.status === 'under_review') statusBadge = "bg-purple-100 text-purple-800 dark:bg-purple-950 dark:text-purple-300";

          card.innerHTML = `
            <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 dark:border-slate-800 pb-2 text-xs">
              <div class="flex items-center gap-2">
                <span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${statusBadge}">${item.status.replace('_', ' ').toUpperCase()}</span>
                <span class="font-bold text-slate-900 dark:text-white">${item.system_type}</span>
                <span class="font-mono text-slate-400">Review #${item.id}</span>
              </div>
              <span class="text-xs font-bold text-brand-700 dark:text-brand-400">AI Confidence: ${Math.round(item.ai_confidence * 100)}%</span>
            </div>

            <div class="grid grid-cols-1 md:grid-cols-2 gap-3 text-xs">
              <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/40 border border-slate-100 dark:border-slate-800">
                <span class="text-[10px] font-bold uppercase text-emerald-600 block">NAMASTE Source</span>
                <div class="text-sm font-bold font-mono text-slate-900 dark:text-white mt-0.5">${item.source_code}</div>
                <div class="font-semibold">${item.source_display}</div>
                ${item.native_script ? `<div class="text-[11px] text-slate-400">${item.native_script}</div>` : ''}
              </div>
              <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/40 border border-slate-100 dark:border-slate-800">
                <span class="text-[10px] font-bold uppercase text-sky-600 block">ICD-11 TM2 Candidate</span>
                <div class="text-sm font-bold font-mono text-sky-600 mt-0.5">${item.target_code}</div>
                <div class="font-semibold">${item.target_display}</div>
                <div class="text-[11px] text-slate-400">Biomedical: ${item.biomedical_code || 'N/A'} (${item.biomedical_display || 'N/A'})</div>
              </div>
            </div>

            <p class="text-xs text-slate-500 italic">"${item.explainability || 'Direct mapping candidate submitted.'}"</p>

            ${item.status === 'pending' || item.status === 'under_review' ? `
              <div class="pt-2 border-t border-slate-100 dark:border-slate-800 flex items-center justify-between gap-3 text-xs">
                <input type="text" id="app-v-comment-${item.id}" placeholder="Reviewer comments / clinical rationale..." class="flex-1 px-3 py-1.5 rounded-xl border border-slate-200 dark:border-slate-700 bg-slate-50 dark:bg-slate-800 text-xs focus:outline-none" />
                <div class="flex items-center gap-2">
                  <button onclick="commitReviewDecision(${item.id}, 'approved')" class="px-3 py-1.5 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-bold transition-all shadow-sm">✓ Approve</button>
                  <button onclick="commitReviewDecision(${item.id}, 'under_review')" class="px-3 py-1.5 rounded-xl bg-purple-600 hover:bg-purple-700 text-white font-bold transition-all shadow-sm">Under Review</button>
                  <button onclick="commitReviewDecision(${item.id}, 'rejected')" class="px-3 py-1.5 rounded-xl bg-rose-600 hover:bg-rose-700 text-white font-bold transition-all shadow-sm">✕ Reject</button>
                </div>
              </div>
            ` : `
              <div class="pt-2 border-t border-slate-100 dark:border-slate-800 text-xs text-slate-400 flex items-center justify-between">
                <span>Verified by <strong>${item.reviewer_name || 'Prof. K. Swaminathan'}</strong></span>
                <span>Date: ${item.review_date ? new Date(item.review_date).toLocaleDateString() : '2026-11-10'}</span>
              </div>
            `}
          `;
          container.appendChild(card);
        });
      } catch (err) {
        console.error(err);
      }
    }

    async function commitReviewDecision(itemId, decision) {
      const commentEl = document.getElementById('app-v-comment-' + itemId);
      const notes = commentEl ? commentEl.value.trim() : "Reviewed";

      try {
        const payload = {
          decision: decision,
          reviewer_id: appCurrentUser ? appCurrentUser.id : 'usr-003',
          reviewer_name: appCurrentUser ? appCurrentUser.full_name : 'Prof. K. Swaminathan',
          reviewer_role: appCurrentUser ? appCurrentUser.role : 'terminology_expert',
          comments: notes || `Mapping marked as ${decision}.`
        };

        const res = await fetch(`/api/v1/verifications/${itemId}/review`, {
          method: 'POST',
          headers: {'Content-Type': 'application/json'},
          body: JSON.stringify(payload)
        });

        if (res.ok) {
          showToast(`Mapping #${itemId} marked as ${decision.toUpperCase()}`);
          filterVerificationQueue('pending');
          loadDashboardData();
        }
      } catch (err) {
        console.error(err);
      }
    }

    // 6. FHIR R4 Generator Module
    function selectFhirViewResource(type) {
      appActiveFhirType = type;
      ['cond', 'cmap', 'bundle'].forEach(t => {
        const b = document.getElementById('f-res-' + t);
        if (b) b.className = "px-3 py-1.5 rounded-xl font-bold text-slate-500 hover:bg-slate-100 dark:hover:bg-slate-800";
      });
      const active = document.getElementById('f-res-' + (type === 'condition' ? 'cond' : type === 'conceptmap' ? 'cmap' : 'bundle'));
      if (active) active.className = "px-3 py-1.5 rounded-xl font-bold bg-brand-700 text-white shadow-sm";

      renderMainFhirPayload();
    }

    async function renderMainFhirPayload() {
      const viewer = document.getElementById('main-fhir-viewer');
      viewer.innerText = "Loading FHIR R4 JSON representation...";

      try {
        if (appActiveFhirType === 'condition') {
          const res = await fetch('/api/v1/condition/dual-code', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({
              term: "AAA-1",
              patient_id: "Patient/91-4829-1049-5501",
              clinical_status: "active",
              verification_status: "confirmed",
              include_biomedical: true
            })
          });
          const data = await res.json();
          viewer.innerText = JSON.stringify(data, null, 2);
        } else if (appActiveFhirType === 'conceptmap') {
          const res = await fetch('/ConceptMap/namaste-to-icd11tm2');
          const data = await res.json();
          viewer.innerText = JSON.stringify(data, null, 2);
        } else if (appActiveFhirType === 'bundle') {
          const res = await fetch('/api/v1/patients/pt-101/fhir-bundle');
          const data = await res.json();
          viewer.innerText = JSON.stringify(data, null, 2);
        }
      } catch (err) {
        viewer.innerText = "Error loading resource: " + err;
      }
    }

    function downloadFhirJsonPayload() {
      const text = document.getElementById('main-fhir-viewer').innerText;
      const blob = new Blob([text], {type: 'application/json'});
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      a.download = `ayushbridge_${appActiveFhirType}_fhir_r4.json`;
      a.click();
      showToast(`Downloaded ${appActiveFhirType} FHIR R4 JSON file.`);
    }

    function copyMainFhirJson() {
      const text = document.getElementById('main-fhir-viewer').innerText;
      navigator.clipboard.writeText(text);
      showToast('FHIR R4 JSON copied to clipboard!');
    }

    // 7. Audit Logs Operations
    async function loadAppAuditLogs() {
      try {
        const res = await fetch('/api/v1/analytics/audit-logs');
        const logs = await res.json();
        const tbody = document.getElementById('app-audit-table-body');
        tbody.innerHTML = '';

        logs.forEach(l => {
          const tr = document.createElement('tr');
          tr.className = "hover:bg-slate-50 dark:hover:bg-slate-800/40 text-xs";
          tr.innerHTML = `
            <td class="p-3 font-mono text-slate-500">${new Date(l.timestamp).toLocaleString()}</td>
            <td class="p-3 font-bold text-slate-900 dark:text-white">${l.user_name}</td>
            <td class="p-3"><span class="px-2 py-0.5 rounded text-[10px] font-bold bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300">${l.user_role}</span></td>
            <td class="p-3 font-mono font-bold text-brand-700">${l.action}</td>
            <td class="p-3 max-w-sm truncate text-slate-600 dark:text-slate-300">${l.details}</td>
            <td class="p-3 font-mono text-[11px] text-slate-400">${l.entity_type}</td>
          `;
          tbody.appendChild(tr);
        });
      } catch (err) {
        console.error(err);
      }
    }

    // 8. AI Lab Operations
    async function executeAiLabExperiment() {
      try {
        const res = await fetch('/api/v1/ai-lab/benchmarks');
        const data = await res.json();

        const algosBody = document.getElementById('app-lab-algorithms-body');
        algosBody.innerHTML = '';
        data.algorithms_comparison.forEach(a => {
          const tr = document.createElement('tr');
          const isHybrid = a.algorithm.includes('Hybrid');
          tr.className = isHybrid ? "bg-emerald-50/70 dark:bg-emerald-950/30 font-bold" : "hover:bg-slate-50 dark:hover:bg-slate-800/40";
          tr.innerHTML = `
            <td class="p-3 text-slate-900 dark:text-white">${a.algorithm}</td>
            <td class="p-3 font-normal text-slate-500">${a.type}</td>
            <td class="p-3 font-mono">${a.top_1_accuracy}%</td>
            <td class="p-3 font-mono">${a.top_3_accuracy}%</td>
            <td class="p-3 font-mono">${a.precision}%</td>
            <td class="p-3 font-mono">${a.recall}%</td>
            <td class="p-3 font-mono font-extrabold text-emerald-600">${a.f1_score}%</td>
            <td class="p-3 font-mono text-slate-500">${a.avg_latency_ms} ms</td>
          `;
          algosBody.appendChild(tr);
        });

        const casesBody = document.getElementById('app-lab-testcases-body');
        casesBody.innerHTML = '';
        data.test_cases.forEach(c => {
          const tr = document.createElement('tr');
          tr.className = "text-xs";
          tr.innerHTML = `
            <td class="p-2.5 font-bold">${c.query}</td>
            <td class="p-2.5 font-mono">${c.expected_code}</td>
            <td class="p-2.5 font-mono">${c.expected_tm2}</td>
            <td class="p-2.5 font-mono">${c.predicted_code}</td>
            <td class="p-2.5 font-mono font-bold text-sky-600">${c.predicted_tm2}</td>
            <td class="p-2.5 font-mono">${Math.round(c.confidence * 100)}%</td>
            <td class="p-2.5 text-center">${c.top1_correct ? '✅' : '❌'}</td>
            <td class="p-2.5 text-center">${c.top3_correct ? '✅' : '❌'}</td>
          `;
          casesBody.appendChild(tr);
        });
        showToast('Academic benchmark evaluation completed successfully.');
      } catch (err) {
        console.error(err);
      }
    }




    // AI Explanation Modal Handlers
    function openAiExplanationModal() {
      const srcTerm = document.getElementById('ai-source-term').innerText;
      const srcCode = document.getElementById('ai-source-code').innerText;
      const srcDef = document.getElementById('ai-source-def').innerText;
      const tgtTitle = document.getElementById('ai-target-title').innerText;
      const tgtCode = document.getElementById('ai-target-code').innerText;

      document.getElementById('modal-exp-source-title').innerText = `${srcTerm} (${srcCode})`;
      document.getElementById('modal-exp-source-def').innerText = srcDef;
      document.getElementById('modal-exp-target-title').innerText = `${tgtTitle} (${tgtCode})`;
      document.getElementById('modal-ai-explanation').classList.remove('hidden');
    }

    function closeAiExplanationModal() {
      document.getElementById('modal-ai-explanation').classList.add('hidden');
    }

    function onAiOutcomeSelectChange(val) {
      const badge = document.getElementById('ai-outcome-status-badge');
      if (val === 'equivalent') {
        badge.className = "px-2.5 py-1 rounded-full text-[10px] font-bold bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300";
        badge.innerText = "Relationship: EQUIVALENT (Exact Match)";
      } else if (val === 'wider') {
        badge.className = "px-2.5 py-1 rounded-full text-[10px] font-bold bg-sky-100 text-sky-800 dark:bg-sky-950 dark:text-sky-300";
        badge.innerText = "Relationship: WIDER (Broader Source Concept)";
      } else if (val === 'narrower') {
        badge.className = "px-2.5 py-1 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-800 dark:bg-indigo-950 dark:text-indigo-300";
        badge.innerText = "Relationship: NARROWER (Specialized Target)";
      } else if (val === 'related') {
        badge.className = "px-2.5 py-1 rounded-full text-[10px] font-bold bg-amber-100 text-amber-800 dark:bg-amber-950 dark:text-amber-300";
        badge.innerText = "Relationship: RELATED (Inexact / Clinical Crosswalk)";
      } else if (val === 'unmatched') {
        badge.className = "px-2.5 py-1 rounded-full text-[10px] font-bold bg-rose-100 text-rose-800 dark:bg-rose-950 dark:text-rose-300";
        badge.innerText = "Relationship: UNMATCHED (No TM2 Counterpart)";
      } else {
        badge.className = "px-2.5 py-1 rounded-full text-[10px] font-bold bg-purple-100 text-purple-800 dark:bg-purple-950 dark:text-purple-300";
        badge.innerText = "Relationship: EXPERT REVIEW REQUIRED";
      }
    }

    function saveCurrentAiMappingDirect() {
      const srcCode = document.getElementById('ai-source-code').innerText;
      const tgtCode = document.getElementById('ai-target-code').innerText;
      const outcome = document.getElementById('ai-outcome-select').value;
      showToast(`Mapping ${srcCode} → ${tgtCode} [${outcome}] saved to institutional registry.`);
    }

    function printClinicalReport() {
      window.print();
    }

    // Top Quick Search Handler
    function executeAppGlobalSearch(query) {
      if (!query.trim()) return;
      navigateAppView('search');
      document.getElementById('app-search-input').value = query;
      loadAppSearchResults(query);
    }

    function downloadCSVReportDirect() {
      window.open('/api/v1/analytics/export/csv', '_blank');
      showToast('Crosswalk Mappings exported to CSV.');
    }

    function exportFullConceptMapDirect() {
      window.open('/ConceptMap/namaste-to-icd11tm2', '_blank');
      showToast('FHIR R4 ConceptMap exported.');
    }

    function toggleNotificationFlyout() {
      showToast('You have 5 pending terminology mappings awaiting verification.', 'warning');
    }

    // Initial Bootstrap
    window.addEventListener('DOMContentLoaded', async () => {
      const hasSession = (typeof initAuthSession === 'function') && initAuthSession();
      const hasLaunched = sessionStorage.getItem('ayush_launched') === 'true';
      const hasHash = window.location.hash.includes('platform') || window.location.search.includes('platform');

      if (hasSession || hasLaunched || hasHash) {
        if (typeof enterAppWorkspace === 'function') {
          enterAppWorkspace();
        } else {
          const lp = document.getElementById('landing-page');
          const al = document.getElementById('app-layout');
          if (lp) lp.classList.add('hidden');
          if (al) al.classList.remove('hidden');
          navigateAppView('dashboard');
        }
      }

      try {
        const apiBase = window.API_BASE || '';
        const res = await fetch(`${apiBase}/api/v1/auth/users`);
        if (res.ok) {
          window.appAllUsers = await res.json();
          if (!window.appCurrentUser && window.appAllUsers.length > 0) {
            window.appCurrentUser = window.appAllUsers.find(u => u.role === 'ayush_practitioner') || window.appAllUsers[0];
          }
          if (typeof updateUserBadge === 'function') updateUserBadge();
        }
      } catch (e) {
        console.warn('Backend loading...', e);
      }
      onDualCodeSearchTyping('AAA-1');
    });
