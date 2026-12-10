// frontend/patient/patient.js - AYUSHBridge 2.0 Patient Companion Controller

let patientState = {
  dashboard: null,
  bodyMap: null,
  symptomCatalog: [],
  selectedSymptoms: new Set(),
  skinFiles: [],
  doctors: [],
  speechOutputEnabled: false,
  currentLanguage: 'en',
  activeTab: 'home'
};

function esc(str) {
  return String(str ?? '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;');
}

function togglePatientSidebar(forceOpen) {
  const sidebar = document.getElementById('patient-sidebar');
  const backdrop = document.getElementById('patient-sidebar-backdrop');
  if (!sidebar || !backdrop) return;
  const open = typeof forceOpen === 'boolean' ? forceOpen : sidebar.classList.contains('-translate-x-full');
  sidebar.classList.toggle('-translate-x-full', !open);
  backdrop.classList.toggle('hidden', !open);
}

function switchPatientTab(tabId) {
  patientState.activeTab = tabId;
  document.querySelectorAll('.pat-view').forEach((v) => v.classList.add('hidden'));
  const target = document.getElementById(`view-${tabId}`);
  if (target) target.classList.remove('hidden');

  document.querySelectorAll('.pat-nav-btn').forEach((btn) => {
    const active = btn.getAttribute('data-tab') === tabId;
    btn.classList.toggle('bg-teal-600', active);
    btn.classList.toggle('text-white', active);
    btn.classList.toggle('shadow-xs', active);
    btn.classList.toggle('text-slate-600', !active);
    btn.classList.toggle('hover:bg-slate-100', !active);
  });

  document.querySelectorAll('.pat-mob-btn').forEach((btn) => {
    const active = btn.getAttribute('data-tab') === tabId;
    btn.classList.toggle('text-teal-700', active);
    btn.classList.toggle('font-extrabold', active);
  });

  togglePatientSidebar(false);

  if (tabId === 'find-doctor') loadDoctorsList();
  if (tabId === 'my-health') renderVitalsChart();
}

function onGlobalLanguageChange(lang) {
  patientState.currentLanguage = lang || 'en';
  ['global-language-select', 'chat-lang-select', 'prof-lang'].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.value = patientState.currentLanguage;
  });
}

function syncMeasurementUnit() {
  const sel = document.getElementById('meas-type')?.value;
  const unitEl = document.getElementById('meas-unit');
  const v2Wrap = document.getElementById('meas-val2-wrap');
  if (!unitEl || !v2Wrap) return;
  const units = {
    blood_pressure: 'mmHg',
    blood_glucose: 'mg/dL',
    weight: 'kg',
    temperature: '°F',
    symptom_score: '/10'
  };
  unitEl.value = units[sel] || '';
  v2Wrap.classList.toggle('hidden', sel !== 'blood_pressure');
}

function badgeForOrigin(origin) {
  if (origin === 'clinician_verified' || origin === 'clinician_reviewed') {
    return '<span class="px-2 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200 text-[10px] font-bold">Clinician Verified</span>';
  }
  if (origin === 'ai_preliminary') {
    return '<span class="px-2 py-0.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200 text-[10px] font-bold">Preliminary AI</span>';
  }
  return '<span class="px-2 py-0.5 rounded-full bg-sky-50 text-sky-700 border border-sky-200 text-[10px] font-bold">Patient Entered</span>';
}

function renderTimelineItems(containerId, items) {
  const el = document.getElementById(containerId);
  if (!el) return;
  if (!items || !items.length) {
    el.innerHTML = '<p class="text-slate-400">No health timeline records yet.</p>';
    return;
  }
  el.innerHTML = items.map((item) => `
    <div class="p-3 rounded-xl border border-slate-100 bg-slate-50 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
      <div class="space-y-0.5">
        <div class="flex items-center gap-2 flex-wrap">
          <span class="font-bold text-slate-900">${esc(item.title)}</span>
          ${badgeForOrigin(item.verification)}
        </div>
        <p class="text-slate-600">${esc(item.detail)}</p>
      </div>
      <span class="text-[11px] font-mono text-slate-400 shrink-0">${esc((item.created_at || '').slice(0, 10))}</span>
    </div>
  `).join('');
}

function renderVitalsChart() {
  const container = document.getElementById('vitals-svg-chart');
  const metric = document.getElementById('chart-metric-filter')?.value || 'blood_pressure';
  const rows = ((patientState.dashboard && patientState.dashboard.measurements) || [])
    .filter((m) => m.metric_type === metric && m.value_numeric !== null)
    .slice(0, 12)
    .reverse();

  if (!container) return;
  if (!rows.length) {
    container.innerHTML = '<span class="text-slate-400">No measurements logged for this metric yet.</span>';
    return;
  }

  const vals = rows.map((r) => Number(r.value_numeric));
  const minVal = Math.min(...vals);
  const maxVal = Math.max(...vals);
  const span = Math.max(1, maxVal - minVal);
  const w = 460;
  const h = 140;
  const pad = 22;

  const points = rows.map((r, idx) => {
    const x = pad + (rows.length === 1 ? (w - 2 * pad) / 2 : (idx * (w - 2 * pad)) / (rows.length - 1));
    const y = h - pad - ((Number(r.value_numeric) - minVal) / span) * (h - 2 * pad);
    return { x, y, r };
  });

  const polyline = points.map((p) => `${p.x.toFixed(1)},${p.y.toFixed(1)}`).join(' ');
  container.innerHTML = `
    <svg viewBox="0 0 ${w} ${h}" class="w-full h-40">
      <polyline fill="none" stroke="#0d9488" stroke-width="2.5" points="${polyline}" />
      ${points.map((p) => `
        <circle cx="${p.x.toFixed(1)}" cy="${p.y.toFixed(1)}" r="4.5" fill="#0d9488" stroke="#fff" stroke-width="1.5">
          <title>${esc(p.r.value_numeric)} ${esc(p.r.unit)} (${esc((p.r.recorded_at || '').slice(0, 10))})</title>
        </circle>
        <text x="${p.x.toFixed(1)}" y="${(p.y - 8).toFixed(1)}" text-anchor="middle" font-size="9" fill="#0f766e" font-weight="700">${esc(p.r.value_numeric)}</text>
      `).join('')}
    </svg>
  `;
}

function hydrateDashboard(dash) {
  patientState.dashboard = dash;
  const user = dash.user || {};
  const prof = dash.patient_profile || {};

  document.getElementById('sidebar-user-name').innerText = user.name || 'Patient';
  document.getElementById('sidebar-user-email').innerText = user.email || '';
  document.getElementById('home-welcome-title').innerText = `Welcome, ${user.name || 'Patient'}`;
  document.getElementById('header-helpline').innerText = dash.emergency_helpline || '112';

  if (user.role && user.role !== 'patient') {
    document.getElementById('btn-switch-clinician')?.classList.remove('hidden');
  }
  if (user.role === 'admin') {
    document.getElementById('btn-switch-admin')?.classList.remove('hidden');
  }

  onGlobalLanguageChange(user.preferred_language || 'en');

  const st = dash.stats || {};
  document.getElementById('stat-skin').innerText = st.skin_assessments ?? 0;
  document.getElementById('stat-reports').innerText = st.uploaded_reports ?? 0;
  document.getElementById('stat-meds').innerText = st.active_medications ?? 0;
  document.getElementById('stat-reminders').innerText = st.pending_reminders ?? 0;

  // Vision AI provider badge
  const vst = dash.vision_ai || {};
  const vBadge = document.getElementById('skin-vision-status-badge');
  if (vBadge) {
    vBadge.innerText = vst.configured ? `Vision AI: ${vst.provider} (${vst.model})` : 'Vision AI: Configuration Required';
    vBadge.className = vst.configured
      ? 'self-start text-[11px] font-bold px-3 py-1.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200'
      : 'self-start text-[11px] font-bold px-3 py-1.5 rounded-full bg-amber-50 text-amber-800 border border-amber-200';
  }

  // Consents
  const c = dash.consents || {};
  document.getElementById('set-consent-ai').checked = Boolean(c.ai_assessment);
  document.getElementById('set-consent-vision').checked = Boolean(c.external_vision);
  document.getElementById('set-consent-doctor').checked = Boolean(c.doctor_sharing);
  const skinConsent = document.getElementById('skin-consent-vision');
  if (skinConsent) skinConsent.checked = Boolean(c.external_vision);

  // Profile fields
  document.getElementById('prof-name').value = user.name || '';
  document.getElementById('prof-age').value = prof.age ?? '';
  document.getElementById('prof-gender').value = prof.gender || 'unknown';
  document.getElementById('prof-phone').value = prof.phone || '';
  document.getElementById('prof-abha').value = prof.abha_id || '';

  // Timelines & Reminders
  renderTimelineItems('home-recent-timeline', (dash.timeline || []).slice(0, 5));
  renderTimelineItems('full-health-timeline', dash.timeline || []);

  const remPreview = document.getElementById('home-reminders-preview');
  const rems = dash.reminders || [];
  const appts = dash.appointments || [];
  if (!rems.length && !appts.length) {
    remPreview.innerHTML = '<p class="text-slate-400">No reminders or appointments scheduled.</p>';
  } else {
    remPreview.innerHTML = [
      ...appts.slice(0, 3).map((a) => `<div class="p-2.5 rounded-xl bg-sky-50 border border-sky-100"><strong>🩺 ${esc(a.doctor_name)}</strong> — ${esc(a.appointment_date)} (${esc(a.status)})</div>`),
      ...rems.slice(0, 3).map((r) => `<div class="p-2.5 rounded-xl bg-slate-50 border border-slate-100">${r.is_completed ? '✅' : '⏰'} <strong>${esc(r.title)}</strong> — ${esc(r.due_at)}</div>`)
    ].join('');
  }

  // Measurements table
  const measBody = document.getElementById('measurements-table-body');
  if (measBody) {
    measBody.innerHTML = (dash.measurements || []).map((m) => {
      const val = m.value_text || (m.value_secondary !== null && m.value_secondary !== undefined ? `${m.value_numeric}/${m.value_secondary}` : `${m.value_numeric}`);
      return `
        <tr class="border-b border-slate-100">
          <td class="py-2 pr-3 font-semibold">${esc(m.metric_type.replace('_', ' '))}</td>
          <td class="py-2 pr-3 font-mono">${esc(val)} ${esc(m.unit)}</td>
          <td class="py-2 pr-3">${badgeForOrigin(m.source_type)}</td>
          <td class="py-2 pr-3 text-slate-400">${esc((m.recorded_at || '').slice(0, 10))}</td>
          <td class="py-2"><button type="button" onclick="deleteMeasurementAction('${esc(m.id)}')" class="text-rose-600 hover:underline font-semibold">Remove</button></td>
        </tr>
      `;
    }).join('') || '<tr><td colspan="5" class="py-4 text-slate-400 text-center">No measurements logged yet.</td></tr>';
  }
  renderVitalsChart();

  // Attach report list to Assistant & Reports view
  const docs = dash.uploaded_reports || [];
  const docSel = document.getElementById('chat-doc-context');
  if (docSel) {
    docSel.innerHTML = '<option value="">None attached</option>' + docs.map((d) => `<option value="${esc(d.id)}">${esc(d.filename)} (${esc(d.extraction_method)})</option>`).join('');
  }
  const repList = document.getElementById('reports-saved-list');
  if (repList) {
    repList.innerHTML = docs.map((d) => `
      <button type="button" onclick="loadReportAnalysisAction('${esc(d.id)}')" class="w-full text-left p-2.5 rounded-xl border border-slate-100 hover:border-teal-400 bg-slate-50 flex items-center justify-between">
        <span class="font-semibold text-slate-800 truncate">${esc(d.filename)}</span>
        <span class="text-[10px] text-slate-400 shrink-0 ml-2">${esc((d.created_at || '').slice(0, 10))}</span>
      </button>
    `).join('') || '<p class="text-slate-400">No reports uploaded yet.</p>';
  }

  // Allergies & Meds
  document.getElementById('allergies-list').innerHTML = (dash.allergies || []).map((a) => `
    <div class="p-2.5 rounded-xl bg-rose-50/50 border border-rose-100 flex items-center justify-between">
      <div><strong>${esc(a.allergen)}</strong> <span class="text-slate-500">${esc(a.reaction)}</span> ${badgeForOrigin(a.source_type)}</div>
      <button type="button" onclick="deleteAllergyAction('${esc(a.id)}')" class="text-rose-600 font-semibold">Remove</button>
    </div>
  `).join('') || '<p class="text-slate-400">No allergies recorded.</p>';

  document.getElementById('medications-list').innerHTML = (dash.medications || []).map((m) => `
    <div class="p-2.5 rounded-xl bg-slate-50 border border-slate-100 flex flex-wrap items-center justify-between gap-2">
      <div><strong>${esc(m.medication_name)}</strong> <span class="text-slate-500">${esc(m.dosage)} ${esc(m.frequency)}</span> ${badgeForOrigin(m.source_type)}</div>
      <div class="flex items-center gap-2">
        <button type="button" onclick="lookupMedicationInfoAction('${esc(m.medication_name)}')" class="text-sky-700 font-semibold hover:underline">Info</button>
        <button type="button" onclick="deleteMedicationAction('${esc(m.id)}')" class="text-rose-600 font-semibold hover:underline">Remove</button>
      </div>
    </div>
  `).join('') || '<p class="text-slate-400">No medications logged.</p>';

  // Clinician consultations
  document.getElementById('clinician-consultations-list').innerHTML = (dash.clinician_consultations || []).map((c) => `
    <div class="p-3 rounded-xl border border-emerald-200 bg-emerald-50/40 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
      <div>
        <div class="font-bold text-slate-900">${esc(c.namaste_display || c.namaste_code || 'Verified Consultation')} → ${esc(c.icd11_tm2_code || 'TM2')}</div>
        <div class="text-slate-600">Clinician: ${esc(c.clinician_name)} • Notes: ${esc(c.symptoms)}</div>
      </div>
      <span class="text-[11px] font-mono text-slate-500">${esc((c.created_at || '').slice(0, 10))}</span>
    </div>
  `).join('') || '<p class="text-slate-400">No verified clinical consultations recorded yet.</p>';

  // Appointments & Reminders lists
  document.getElementById('appointments-list').innerHTML = (dash.appointments || []).map((a) => `
    <div class="p-3 rounded-xl border border-slate-100 bg-slate-50 flex items-center justify-between gap-2">
      <div>
        <div class="font-bold text-slate-900">${esc(a.doctor_name)} <span class="text-slate-500 font-normal">(${esc(a.doctor_specialty)})</span></div>
        <div class="text-slate-500">${esc(a.appointment_date)} • ${esc(a.appointment_type)} • Status: <strong>${esc(a.status)}</strong></div>
      </div>
      ${a.status === 'scheduled' ? `<button type="button" onclick="cancelAppointmentAction('${esc(a.id)}')" class="text-rose-600 font-semibold">Cancel</button>` : ''}
    </div>
  `).join('') || '<p class="text-slate-400">No appointments booked yet.</p>';

  document.getElementById('reminders-list').innerHTML = (dash.reminders || []).map((r) => `
    <div class="p-3 rounded-xl border border-slate-100 bg-slate-50 flex items-center justify-between gap-2">
      <label class="flex items-center gap-2 cursor-pointer">
        <input type="checkbox" ${r.is_completed ? 'checked' : ''} onchange="toggleReminderAction('${esc(r.id)}')">
        <span class="${r.is_completed ? 'line-through text-slate-400' : 'font-semibold text-slate-800'}">${esc(r.title)}</span>
        <span class="text-[10px] px-2 py-0.5 rounded-full bg-white border border-slate-200">${esc(r.due_at)}</span>
      </label>
      <button type="button" onclick="deleteReminderAction('${esc(r.id)}')" class="text-rose-600 font-semibold">Delete</button>
    </div>
  `).join('') || '<p class="text-slate-400">No health reminders set.</p>';
}

async function refreshPatientDashboard() {
  const dash = await apiGet('/api/v1/patient-portal/dashboard');
  hydrateDashboard(dash);
}

// ---------- Skin & Rash Analyzer ----------
function checkSkinEmergencyLive() {
  const em = ['skin-em-breathing', 'skin-em-swelling', 'skin-em-rapid', 'skin-em-severe']
    .some((id) => document.getElementById(id)?.checked);
  document.getElementById('skin-live-emergency-banner')?.classList.toggle('hidden', !em);
}

function addSkinPhotos(fileList) {
  for (const f of Array.from(fileList || [])) {
    if (patientState.skinFiles.length >= 4) {
      showToast('Maximum 4 skin photos per assessment.', 'warning');
      break;
    }
    patientState.skinFiles.push(f);
  }
  renderSkinPreviews();
}

function removeSkinPhoto(idx) {
  patientState.skinFiles.splice(idx, 1);
  renderSkinPreviews();
}

function renderSkinPreviews() {
  const grid = document.getElementById('skin-preview-grid');
  if (!grid) return;
  grid.innerHTML = patientState.skinFiles.map((file, idx) => {
    const url = URL.createObjectURL(file);
    return `
      <div class="relative rounded-xl overflow-hidden border border-slate-200 bg-slate-50">
        <img src="${url}" alt="Selected skin photo ${idx + 1}" class="w-full h-24 object-cover">
        <button type="button" onclick="removeSkinPhoto(${idx})" class="absolute top-1 right-1 w-6 h-6 rounded-full bg-slate-900/75 text-white text-xs font-bold">✕</button>
      </div>
    `;
  }).join('');
}

function renderSkinResultCard(data) {
  const panel = document.getElementById('skin-result-panel');
  if (!panel) return;
  const urg = data.urgency_level || 'routine';
  const urgBadge = urg === 'emergency'
    ? 'bg-rose-600 text-white'
    : (urg === 'prompt' ? 'bg-amber-100 text-amber-900 border border-amber-300' : 'bg-teal-100 text-teal-800');

  const findings = data.visible_findings || {};
  const poss = data.possible_conditions || [];
  const alts = data.alternative_explanations || [];
  const warnings = data.warning_signs || [];
  const nextSteps = data.recommended_next_steps || [];
  const qs = data.doctor_followup_questions || [];

  panel.innerHTML = `
    <div class="space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h3 class="text-base font-extrabold text-slate-900">Assessment: ${esc(data.body_area)}</h3>
          <p class="text-[11px] text-slate-500">Status: <strong>${esc(data.status)}</strong> • Provider: ${esc(data.vision_provider || 'none')}</p>
        </div>
        <span class="px-3 py-1 rounded-full text-xs font-extrabold uppercase ${urgBadge}">${esc(urg)} Care</span>
      </div>

      ${(data.status === 'emergency' || data.emergency_flagged) ? `
        <div class="p-4 rounded-xl bg-rose-50 border-2 border-rose-500 text-rose-900 space-y-1">
          <p class="font-extrabold text-sm">🚨 IMMEDIATE EMERGENCY ADVICE</p>
          <p>${esc(data.emergency_action || data.emergency_guidance || 'Call emergency services (112) immediately.')}</p>
        </div>
      ` : ''}

      ${data.configuration_message || data.clarity_feedback ? `
        <div class="p-3.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-900">
          <strong>Notice:</strong> ${esc(data.configuration_message || data.clarity_feedback)}
        </div>
      ` : ''}

      ${Object.keys(findings).length ? `
        <div class="p-3.5 rounded-xl bg-slate-50 border border-slate-200 space-y-1">
          <h4 class="font-bold text-slate-900">Visible Characteristics</h4>
          <p>${esc(findings.summary || JSON.stringify(findings))}</p>
        </div>
      ` : ''}

      ${poss.length ? `
        <div class="space-y-2">
          <h4 class="font-bold text-slate-900">Possible Explanations (Non-Diagnostic)</h4>
          ${poss.map((p) => `
            <div class="p-3 rounded-xl border border-slate-200 bg-white">
              <div class="font-bold text-teal-800">${esc(p.name || p)} ${p.confidence ? `<span class="text-[10px] px-2 py-0.5 rounded-full bg-slate-100 text-slate-600 ml-1">${esc(p.confidence)}</span>` : ''}</div>
              ${p.why_relevant ? `<p class="text-slate-600 mt-1">${esc(p.why_relevant)}</p>` : ''}
            </div>
          `).join('')}
        </div>
      ` : ''}

      ${alts.length ? `<div><h4 class="font-bold text-slate-900 mb-1">Alternative Possibilities</h4><ul class="list-disc pl-5 space-y-1 text-slate-600">${alts.map((a) => `<li>${esc(a.name ? `${a.name}: ${a.note || ''}` : a)}</li>`).join('')}</ul></div>` : ''}
      ${warnings.length ? `<div class="p-3 rounded-xl bg-rose-50/70 border border-rose-200"><h4 class="font-bold text-rose-900 mb-1">Warning Signs Requiring Medical Care</h4><ul class="list-disc pl-5 space-y-1 text-rose-800">${warnings.map((w) => `<li>${esc(w)}</li>`).join('')}</ul></div>` : ''}
      ${nextSteps.length ? `<div><h4 class="font-bold text-slate-900 mb-1">Recommended Next Steps</h4><ul class="list-disc pl-5 space-y-1 text-slate-600">${nextSteps.map((n) => `<li>${esc(n)}</li>`).join('')}</ul></div>` : ''}
      ${qs.length ? `<div><h4 class="font-bold text-slate-900 mb-1">Questions for Your Doctor</h4><ul class="list-disc pl-5 space-y-1 text-slate-600">${qs.map((q) => `<li>${esc(q)}</li>`).join('')}</ul></div>` : ''}

      <p class="text-[11px] text-slate-500 italic">${esc(data.confidence_note || '')} ${esc(data.disclaimer || '')}</p>

      <div class="flex flex-wrap gap-2 pt-2 border-t border-slate-100">
        <button type="button" onclick="shareSkinWithDoctorAction('${esc(data.id)}', true)" class="min-h-[40px] px-4 py-2 rounded-xl bg-sky-600 hover:bg-sky-700 text-white font-bold">Share With Doctor</button>
        <button type="button" onclick="window.print()" class="min-h-[40px] px-4 py-2 rounded-xl border border-slate-200 font-bold hover:bg-slate-50">Print / Save PDF</button>
      </div>
    </div>
  `;
}

async function loadSkinHistory() {
  const res = await apiGet('/api/v1/patient-portal/skin-assessments');
  const list = document.getElementById('skin-history-list');
  if (!list) return;
  const items = res.assessments || [];
  list.innerHTML = items.map((s) => `
    <div class="p-3 rounded-xl border border-slate-100 bg-slate-50 flex flex-col sm:flex-row sm:items-center justify-between gap-2">
      <div>
        <div class="font-bold text-slate-900">${esc(s.body_area)} <span class="text-[10px] px-2 py-0.5 rounded-full bg-white border border-slate-200">${esc(s.urgency_level)}</span></div>
        <div class="text-slate-500">${esc(s.status)} • ${s.shared_with_doctor ? 'Shared with clinician' : 'Private'} ${s.doctor_reviewed ? '• ✅ Doctor Reviewed' : ''}</div>
        ${s.doctor_notes ? `<div class="mt-1 text-emerald-800 font-medium">${esc(s.doctor_notes)}</div>` : ''}
      </div>
      <button type="button" onclick="shareSkinWithDoctorAction('${esc(s.id)}', ${s.shared_with_doctor ? 'false' : 'true'})" class="px-3 py-1.5 rounded-lg border border-slate-200 bg-white font-semibold hover:bg-slate-100 shrink-0">
        ${s.shared_with_doctor ? 'Unshare' : 'Share w/ Doctor'}
      </button>
    </div>
  `).join('') || '<p class="text-slate-400">No skin assessments saved yet.</p>';
}

async function shareSkinWithDoctorAction(id, shareFlag) {
  try {
    await apiPost(`/api/v1/patient-portal/skin-assessments/${encodeURIComponent(id)}/share?shared=${shareFlag}`, {});
    showToast(shareFlag ? 'Skin assessment shared with authorized clinicians.' : 'Sharing disabled.');
    await loadSkinHistory();
    await refreshPatientDashboard();
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// ---------- Symptom Checker + Body Map ----------
function renderSymptomChips(filterText = '') {
  const el = document.getElementById('symptom-chip-picker');
  if (!el) return;
  const q = filterText.trim().toLowerCase();
  const list = patientState.symptomCatalog.filter((s) => !q || s.toLowerCase().includes(q));
  el.innerHTML = list.map((s) => {
    const active = patientState.selectedSymptoms.has(s);
    return `<button type="button" onclick="toggleSymptomChip('${esc(s)}')" class="px-2.5 py-1 rounded-full text-xs font-semibold border transition-colors ${active ? 'bg-teal-600 text-white border-teal-600' : 'bg-white text-slate-700 border-slate-200 hover:border-teal-400'}">${esc(s)}</button>`;
  }).join('');
}

function filterSymptomChips(val) {
  renderSymptomChips(val);
}

function toggleSymptomChip(name) {
  if (patientState.selectedSymptoms.has(name)) patientState.selectedSymptoms.delete(name);
  else patientState.selectedSymptoms.add(name);
  renderSymptomChips(document.getElementById('sym-search-filter')?.value || '');
}

// ---------- AI Personal Health Assistant + Voice ----------
function askQuickHealthPrompt(text) {
  const input = document.getElementById('health-chat-input');
  if (input) input.value = text;
  document.getElementById('form-health-chat')?.dispatchEvent(new Event('submit'));
}

function toggleSpeechOutput() {
  patientState.speechOutputEnabled = !patientState.speechOutputEnabled;
  const btn = document.getElementById('btn-tts-toggle');
  if (btn) btn.innerText = `🔊 Voice Readout: ${patientState.speechOutputEnabled ? 'On' : 'Off'}`;
  if (!patientState.speechOutputEnabled && window.speechSynthesis) {
    window.speechSynthesis.cancel();
  }
}

function startVoiceDictation() {
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRec) {
    showToast('Speech-to-text requires Chrome/Edge/Safari Web Speech API support.', 'warning');
    return;
  }
  const rec = new SpeechRec();
  const langMap = { en: 'en-IN', hi: 'hi-IN', te: 'te-IN', ta: 'ta-IN', kn: 'kn-IN', ml: 'ml-IN' };
  rec.lang = langMap[patientState.currentLanguage] || 'en-IN';
  const btn = document.getElementById('btn-voice-input');
  if (btn) btn.innerText = '🎙️ Listening...';
  rec.onresult = (event) => {
    const transcript = event.results?.[0]?.[0]?.transcript || '';
    const inp = document.getElementById('health-chat-input');
    if (inp) inp.value = transcript;
  };
  rec.onerror = () => showToast('Microphone access denied or unavailable.', 'warning');
  rec.onend = () => { if (btn) btn.innerText = '🎤 Speak'; };
  rec.start();
}

function appendStructuredHealthReply(res) {
  const box = document.getElementById('health-chat-messages');
  if (!box) return;
  const s = res.structured || {};
  const labels = res.labels || {};
  const card = document.createElement('div');
  card.className = 'p-4 rounded-2xl bg-white border border-slate-200 space-y-2.5';
  card.innerHTML = `
    ${res.emergency_flagged ? `<div class="p-3 rounded-xl bg-rose-50 border border-rose-300 text-rose-900 font-bold">🚨 ${esc(res.emergency_guidance)}</div>` : ''}
    <div class="text-[11px] font-bold text-teal-700">${esc(labels.intro || 'Structured Health Guidance')}</div>
    <div class="grid grid-cols-1 md:grid-cols-2 gap-2.5">
      <div class="p-2.5 rounded-xl bg-slate-50"><strong>${esc(labels.reported || 'What you reported')}:</strong> ${esc(s.what_reported)}</div>
      <div class="p-2.5 rounded-xl bg-slate-50"><strong>${esc(labels.indicate || 'What it may indicate')}:</strong> ${esc(s.what_it_may_indicate)}</div>
      <div class="p-2.5 rounded-xl bg-slate-50"><strong>${esc(labels.possible || 'Possible explanations')}:</strong> ${(s.possible_explanations || []).map((x) => esc(x)).join(' • ')}</div>
      <div class="p-2.5 rounded-xl bg-rose-50/60"><strong>${esc(labels.warning || 'Warning signs')}:</strong> ${(s.warning_signs || []).map((x) => esc(x)).join(' • ')}</div>
      <div class="p-2.5 rounded-xl bg-teal-50/50"><strong>${esc(labels.next || 'Next steps')}:</strong> ${(s.next_steps || []).map((x) => esc(x)).join(' • ')}</div>
      <div class="p-2.5 rounded-xl bg-sky-50/50"><strong>${esc(labels.doctor || 'When to see a doctor')}:</strong> ${esc(s.when_to_see_doctor)}</div>
    </div>
    <p class="text-[11px] text-slate-400 italic">${esc(res.disclaimer)}</p>
  `;
  box.appendChild(card);
  box.scrollTop = box.scrollHeight;

  if (patientState.speechOutputEnabled && window.speechSynthesis) {
    const utter = new SpeechSynthesisUtterance(`${s.what_it_may_indicate || ''} ${s.when_to_see_doctor || ''}`);
    window.speechSynthesis.speak(utter);
  }
}

// ---------- Medical Reports Analyzer ----------
function renderReportAnalysis(payload) {
  const panel = document.getElementById('report-analysis-panel');
  if (!panel) return;
  const doc = payload.document || {};
  const an = payload.analysis || {};
  const labs = an.extracted_values || an.lab_values || [];

  panel.innerHTML = `
    <div class="space-y-4">
      <div class="flex flex-wrap items-center justify-between gap-2 border-b border-slate-100 pb-3">
        <div>
          <h3 class="text-base font-extrabold text-slate-900">${esc(doc.filename)}</h3>
          <p class="text-slate-500">Category: <strong>${esc(an.report_category_label || an.report_category || 'Medical Report')}</strong> • Method: ${esc(doc.extraction_method)} • Pages: ${esc(doc.page_count)}</p>
        </div>
        ${an.abnormal_count > 0 ? `<span class="px-3 py-1 rounded-full bg-rose-100 text-rose-800 font-bold">${an.abnormal_count} Out-of-Range Flag(s)</span>` : '<span class="px-3 py-1 rounded-full bg-emerald-50 text-emerald-700 font-bold">No Out-of-Range Printed Flags</span>'}
      </div>

      ${an.is_imaging_report ? `<div class="p-3.5 rounded-xl bg-amber-50 border border-amber-300 text-amber-900 font-semibold">⚠️ ${esc(an.limitations?.[0] || '')}</div>` : ''}

      <p class="text-slate-700 leading-relaxed">${esc(an.plain_language_summary)}</p>

      ${labs.length ? `
        <div class="overflow-x-auto">
          <table class="w-full text-left border-collapse">
            <thead class="bg-slate-50 text-slate-600 border-b border-slate-200">
              <tr><th class="p-2">Test Name</th><th class="p-2">Value</th><th class="p-2">Printed Range</th><th class="p-2">Status</th><th class="p-2">Plain-Language Note</th></tr>
            </thead>
            <tbody>
              ${labs.map((l) => {
                const stBadge = l.status === 'high' || l.status === 'low'
                  ? 'bg-rose-100 text-rose-800'
                  : (l.status === 'normal' ? 'bg-emerald-50 text-emerald-700' : 'bg-slate-100 text-slate-600');
                return `
                  <tr class="border-b border-slate-100">
                    <td class="p-2 font-bold text-slate-900">${esc(l.test_name)}</td>
                    <td class="p-2 font-mono">${esc(l.value)} ${esc(l.unit)}</td>
                    <td class="p-2 font-mono text-slate-500">${esc(l.printed_reference_range || 'Not printed')}</td>
                    <td class="p-2"><span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${stBadge}">${esc(l.status)}</span></td>
                    <td class="p-2 text-slate-600">${esc(l.explanation)}</td>
                  </tr>
                `;
              }).join('')}
            </tbody>
          </table>
        </div>
      ` : '<p class="text-slate-500">No structured numeric table rows matched. Extracted text preview: ' + esc(doc.extracted_preview) + '</p>'}

      <div class="p-3 rounded-xl bg-sky-50/70 border border-sky-200">
        <h4 class="font-bold text-sky-900 mb-1">Questions to Ask Your Doctor</h4>
        <ul class="list-disc pl-5 space-y-1 text-sky-900">${(an.questions_for_doctor || []).map((q) => `<li>${esc(q)}</li>`).join('')}</ul>
      </div>
      <div class="text-[11px] text-slate-500 space-y-1">
        ${(an.limitations || []).map((lim) => `<p>• ${esc(lim)}</p>`).join('')}
      </div>
    </div>
  `;
}

async function loadReportAnalysisAction(docId) {
  try {
    const res = await apiGet(`/api/v1/patient-portal/reports/${encodeURIComponent(docId)}`);
    renderReportAnalysis(res);
  } catch (e) {
    showToast(e.message, 'error');
  }
}

// ---------- Record Actions & Doctors ----------
async function deleteMeasurementAction(id) {
  try { await apiDelete(`/api/v1/patient-portal/measurements/${encodeURIComponent(id)}`); await refreshPatientDashboard(); } catch (e) { showToast(e.message, 'error'); }
}
async function deleteAllergyAction(id) {
  try { await apiDelete(`/api/v1/patient-portal/allergies/${encodeURIComponent(id)}`); await refreshPatientDashboard(); } catch (e) { showToast(e.message, 'error'); }
}
async function deleteMedicationAction(id) {
  try { await apiDelete(`/api/v1/patient-portal/medications/${encodeURIComponent(id)}`); await refreshPatientDashboard(); } catch (e) { showToast(e.message, 'error'); }
}
async function lookupMedicationInfoAction(name) {
  try {
    const res = await apiGet(`/api/v1/patient-portal/medications/education?name=${encodeURIComponent(name)}`);
    const box = document.getElementById('medication-edu-box');
    if (box) {
      box.classList.remove('hidden');
      box.innerHTML = `<strong>${esc(res.medication)}:</strong> ${esc(res.educational_summary)}<div class="mt-1 text-[11px] text-slate-500">${esc(res.safety_note)}</div>`;
    }
  } catch (e) { showToast(e.message, 'error'); }
}

async function generateDoctorSummaryAction() {
  const approve = Boolean(document.getElementById('summary-approve-share')?.checked);
  try {
    const res = await apiPost('/api/v1/patient-portal/doctor-summaries', { approve_for_sharing: approve });
    const out = document.getElementById('doctor-summary-output');
    if (out) {
      out.innerHTML = `
        <div class="p-4 rounded-xl bg-slate-50 border border-slate-200 space-y-2">
          <div class="flex items-center justify-between">
            <strong class="text-slate-900">Consultation Summary (${esc(res.id)})</strong>
            <span class="px-2.5 py-0.5 rounded-full text-[10px] font-bold ${res.patient_approved ? 'bg-emerald-100 text-emerald-800' : 'bg-amber-100 text-amber-800'}">
              ${res.patient_approved ? 'Approved & Shared' : 'Draft — Not Yet Shared'}
            </span>
          </div>
          <p><strong>Questions for Doctor:</strong> ${(res.questions_for_doctor || []).map((q) => esc(q)).join(' | ')}</p>
          <p class="text-[11px] text-slate-500">${esc(res.notice)}</p>
        </div>
      `;
    }
    showToast(approve ? 'Doctor summary compiled & shared.' : 'Draft doctor summary compiled.');
  } catch (e) { showToast(e.message, 'error'); }
}

async function loadDoctorsList(q = '') {
  try {
    const res = await apiGet(`/api/v1/patient-portal/doctors${q ? `?q=${encodeURIComponent(q)}` : ''}`);
    patientState.doctors = res.doctors || [];
    const grid = document.getElementById('doctors-grid');
    if (grid) {
      grid.innerHTML = patientState.doctors.map((d) => `
        <div class="bg-white rounded-2xl border border-slate-200 p-4 space-y-2">
          <div class="font-bold text-slate-900 text-sm">${esc(d.name)}</div>
          <div class="text-teal-700 font-semibold">${esc(d.specialty)}</div>
          <div class="text-slate-500">${esc(d.hospital)}</div>
          <button type="button" onclick="preselectDoctorAndBook('${esc(d.id)}')" class="w-full min-h-[40px] rounded-xl bg-teal-600 hover:bg-teal-700 text-white font-bold">Book Appointment</button>
        </div>
      `).join('') || '<p class="text-slate-400">No clinicians matched your search.</p>';
    }
    const sel = document.getElementById('apt-doctor-id');
    if (sel) {
      sel.innerHTML = patientState.doctors.map((d) => `<option value="${esc(d.id)}">${esc(d.name)} — ${esc(d.specialty)}</option>`).join('');
    }
  } catch (e) { showToast(e.message, 'error'); }
}

function preselectDoctorAndBook(doctorId) {
  switchPatientTab('appointments');
  const sel = document.getElementById('apt-doctor-id');
  if (sel) sel.value = doctorId;
}

async function cancelAppointmentAction(id) {
  try {
    await apiClient(`/api/v1/patient-portal/appointments/${encodeURIComponent(id)}`, { method: 'PATCH', body: { status: 'cancelled' } });
    await refreshPatientDashboard();
  } catch (e) { showToast(e.message, 'error'); }
}

async function toggleReminderAction(id) {
  try {
    await apiClient(`/api/v1/patient-portal/reminders/${encodeURIComponent(id)}/toggle`, { method: 'PATCH', body: {} });
    await refreshPatientDashboard();
  } catch (e) { showToast(e.message, 'error'); }
}

async function deleteReminderAction(id) {
  try {
    await apiDelete(`/api/v1/patient-portal/reminders/${encodeURIComponent(id)}`);
    await refreshPatientDashboard();
  } catch (e) { showToast(e.message, 'error'); }
}

async function saveConsentPreferences() {
  try {
    await apiPut('/api/v1/patient-portal/consents', {
      ai_assessment: document.getElementById('set-consent-ai').checked,
      external_vision: document.getElementById('set-consent-vision').checked,
      doctor_sharing: document.getElementById('set-consent-doctor').checked
    });
    showToast('Consent preferences updated.');
  } catch (e) { showToast(e.message, 'error'); }
}

async function deleteMyAccountAction() {
  if (!window.confirm('Are you sure you want to permanently delete your personal health data and account?')) return;
  try {
    await apiDelete('/api/v1/patient-portal/delete-my-account?confirm=true');
    window.location.replace('/login');
  } catch (e) { showToast(e.message, 'error'); }
}

// ---------- Initialization ----------
document.addEventListener('DOMContentLoaded', async () => {
  // Offline / Online listeners
  const netBanner = document.getElementById('network-status-banner');
  const updateNet = () => netBanner && netBanner.classList.toggle('hidden', navigator.onLine);
  window.addEventListener('online', updateNet);
  window.addEventListener('offline', updateNet);
  updateNet();

  // Bind navigation buttons
  document.querySelectorAll('.pat-nav-btn').forEach((btn) => {
    btn.addEventListener('click', () => switchPatientTab(btn.getAttribute('data-tab')));
  });

  // Route path deep-link support
  const p = window.location.pathname;
  const pathToTab = {
    '/skin-analyzer': 'skin-analyzer',
    '/symptom-checker': 'symptom-checker',
    '/medical-reports': 'medical-reports',
    '/appointments': 'appointments',
    '/find-doctor': 'find-doctor',
    '/my-health': 'my-health'
  };
  switchPatientTab(pathToTab[p] || 'home');

  try {
    await Promise.all([
      refreshPatientDashboard(),
      loadSkinHistory(),
      loadDoctorsList(),
      apiGet('/api/v1/patient-portal/body-map-catalog').then((cat) => {
        patientState.symptomCatalog = cat.symptoms || [];
        renderSymptomChips();
      })
    ]);
  } catch (e) {
    showToast(e.message || 'Unable to load companion data.', 'error');
  }

  const mountEl = document.getElementById('body-map-mount');
  if (mountEl && window.BodyMapWidget) {
    patientState.bodyMap = new window.BodyMapWidget(mountEl, () => {});
  }

  document.getElementById('skin-file-input')?.addEventListener('change', (e) => addSkinPhotos(e.target.files));
  document.getElementById('skin-camera-input')?.addEventListener('change', (e) => addSkinPhotos(e.target.files));

  document.getElementById('form-skin-analyzer')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const btn = document.getElementById('btn-submit-skin');
    if (btn) btn.disabled = true;
    try {
      const fd = new FormData();
      fd.append('body_area', document.getElementById('skin-body-area').value);
      fd.append('duration_text', document.getElementById('skin-duration').value);
      fd.append('itching', String(document.getElementById('skin-sym-itching').checked));
      fd.append('pain', String(document.getElementById('skin-sym-pain').checked));
      fd.append('burning', String(document.getElementById('skin-sym-burning').checked));
      fd.append('swelling', String(document.getElementById('skin-sym-swelling').checked));
      fd.append('spreading', String(document.getElementById('skin-sym-spreading').checked));
      fd.append('fever', String(document.getElementById('skin-sym-fever').checked));
      fd.append('oozing_or_blisters', String(document.getElementById('skin-sym-blisters').checked));
      fd.append('allergies_text', document.getElementById('skin-allergies').value);
      fd.append('medications_text', document.getElementById('skin-meds').value);
      fd.append('notes', document.getElementById('skin-notes').value);
      fd.append('breathing_difficulty', String(document.getElementById('skin-em-breathing').checked));
      fd.append('tongue_or_throat_swelling', String(document.getElementById('skin-em-swelling').checked));
      fd.append('rapid_worsening', String(document.getElementById('skin-em-rapid').checked));
      fd.append('severe_illness_or_dizziness', String(document.getElementById('skin-em-severe').checked));
      fd.append('consent_external_vision', String(document.getElementById('skin-consent-vision').checked));
      fd.append('language', patientState.currentLanguage);
      patientState.skinFiles.forEach((f) => fd.append('images', f));

      const res = await apiClient('/api/v1/patient-portal/skin-assessments', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Skin assessment failed.');
      renderSkinResultCard(data);
      await loadSkinHistory();
      await refreshPatientDashboard();
    } catch (err) {
      showToast(err.message, 'error');
    } finally {
      if (btn) btn.disabled = false;
    }
  });

  document.getElementById('form-symptom-checker')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const assoc = (document.getElementById('sym-associated').value || '').split(',').map((s) => s.trim()).filter(Boolean);
      const res = await apiPost('/api/v1/patient-portal/symptom-assessments', {
        body_regions: patientState.bodyMap ? patientState.bodyMap.getSelected() : [],
        symptoms: Array.from(patientState.selectedSymptoms),
        duration_text: document.getElementById('sym-duration').value,
        severity: document.getElementById('sym-severity').value,
        frequency: document.getElementById('sym-frequency').value,
        associated_symptoms: assoc,
        history_text: document.getElementById('sym-history').value,
        medications_text: document.getElementById('sym-meds').value,
        allergies_text: document.getElementById('sym-allergies').value,
        free_text: document.getElementById('sym-free-text').value,
        language: patientState.currentLanguage
      });
      const out = document.getElementById('symptom-result-panel');
      if (out) {
        out.innerHTML = `
          <div class="p-4 rounded-xl border ${res.emergency_flagged ? 'border-rose-400 bg-rose-50' : 'border-teal-200 bg-teal-50/40'} space-y-2">
            <div class="font-extrabold text-slate-900">Urgency: ${esc((res.urgency_level || 'routine').toUpperCase())}</div>
            ${res.emergency_flagged ? `<div class="text-rose-900 font-bold">🚨 ${esc(res.emergency_guidance)}</div>` : ''}
            <div><strong>Possible Explanations:</strong> ${(res.possible_explanations || []).map((x) => esc(x)).join(' • ')}</div>
            <div><strong>Questions for Doctor:</strong> ${(res.doctor_questions || []).map((q) => esc(q)).join(' | ')}</div>
            <p class="text-[11px] text-slate-500">${esc(res.disclaimer)}</p>
          </div>
        `;
      }
      await refreshPatientDashboard();
    } catch (err) { showToast(err.message, 'error'); }
  });

  document.getElementById('form-health-chat')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const inp = document.getElementById('health-chat-input');
    const q = (inp?.value || '').trim();
    if (!q) return;
    const box = document.getElementById('health-chat-messages');
    const uBubble = document.createElement('div');
    uBubble.className = 'p-3 rounded-2xl bg-teal-600 text-white ml-auto max-w-lg';
    uBubble.innerText = q;
    box.appendChild(uBubble);
    inp.value = '';
    try {
      const docId = document.getElementById('chat-doc-context')?.value;
      const res = await apiPost('/api/v1/patient-portal/health-chat', {
        question: q,
        language: patientState.currentLanguage,
        document_ids: docId ? [docId] : [],
        body_regions: patientState.bodyMap ? patientState.bodyMap.getSelected() : []
      });
      appendStructuredHealthReply(res);
    } catch (err) { showToast(err.message, 'error'); }
  });

  document.getElementById('form-report-upload')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    const fileInput = document.getElementById('report-file-input');
    const file = fileInput?.files?.[0];
    if (!file) return;
    try {
      const fd = new FormData();
      fd.append('file', file);
      fd.append('save_to_record', String(document.getElementById('report-save-consent').checked));
      const res = await apiClient('/api/v1/patient-portal/reports/analyze', { method: 'POST', body: fd });
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || 'Report analysis failed.');
      renderReportAnalysis(data);
      await refreshPatientDashboard();
    } catch (err) { showToast(err.message, 'error'); }
  });

  document.getElementById('form-add-measurement')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const v1 = parseFloat(document.getElementById('meas-val1').value);
      const v2Raw = document.getElementById('meas-val2').value;
      await apiPost('/api/v1/patient-portal/measurements', {
        metric_type: document.getElementById('meas-type').value,
        value_numeric: v1,
        value_secondary: v2Raw ? parseFloat(v2Raw) : null,
        unit: document.getElementById('meas-unit').value,
        notes: document.getElementById('meas-notes').value
      });
      document.getElementById('meas-val1').value = '';
      document.getElementById('meas-val2').value = '';
      await refreshPatientDashboard();
      showToast('Measurement saved.');
    } catch (err) { showToast(err.message, 'error'); }
  });

  document.getElementById('form-add-allergy')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await apiPost('/api/v1/patient-portal/allergies', {
        allergen: document.getElementById('alg-name').value,
        reaction: document.getElementById('alg-reaction').value
      });
      e.target.reset();
      await refreshPatientDashboard();
    } catch (err) { showToast(err.message, 'error'); }
  });

  document.getElementById('form-add-med')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await apiPost('/api/v1/patient-portal/medications', {
        medication_name: document.getElementById('med-name').value,
        dosage: document.getElementById('med-dose').value
      });
      e.target.reset();
      await refreshPatientDashboard();
    } catch (err) { showToast(err.message, 'error'); }
  });

  document.getElementById('form-book-appointment')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await apiPost('/api/v1/patient-portal/appointments', {
        doctor_id: document.getElementById('apt-doctor-id').value,
        appointment_date: document.getElementById('apt-date').value,
        appointment_type: document.getElementById('apt-type').value,
        reason: document.getElementById('apt-reason').value
      });
      e.target.reset();
      await refreshPatientDashboard();
      showToast('Appointment scheduled.');
    } catch (err) { showToast(err.message, 'error'); }
  });

  document.getElementById('form-add-reminder')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await apiPost('/api/v1/patient-portal/reminders', {
        title: document.getElementById('rem-title').value,
        category: document.getElementById('rem-category').value,
        due_at: document.getElementById('rem-due').value
      });
      e.target.reset();
      await refreshPatientDashboard();
      showToast('Reminder saved.');
    } catch (err) { showToast(err.message, 'error'); }
  });

  document.getElementById('form-patient-profile')?.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      const ageRaw = document.getElementById('prof-age').value;
      await apiClient('/api/v1/patient-portal/profile', {
        method: 'PATCH',
        body: {
          name: document.getElementById('prof-name').value,
          preferred_language: document.getElementById('prof-lang').value,
          age: ageRaw ? parseInt(ageRaw, 10) : null,
          gender: document.getElementById('prof-gender').value,
          phone: document.getElementById('prof-phone').value,
          abha_id: document.getElementById('prof-abha').value
        }
      });
      await refreshPatientDashboard();
      showToast('Profile saved.');
    } catch (err) { showToast(err.message, 'error'); }
  });
});
