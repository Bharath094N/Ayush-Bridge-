// frontend/user/dashboard.js - Healthcare Practitioner Portal Controller

let currentUserView = 'dashboard';
let searchDebounceTimer = null;
let currentPatientId = null;

function _resolveInitialViewFromPath() {
  const path = (window.location.pathname || '/').toLowerCase();
  const routeMap = {
    '/dashboard': 'dashboard',
    '/terminology': 'search',
    '/chatbot': 'ai-assistant',
    '/dual-coding': 'dual-coding',
    '/fhir-generator': 'fhir-gen',
    '/patients': 'patients',
    '/history': 'history',
  };
  return routeMap[path] || 'dashboard';
}

document.addEventListener('DOMContentLoaded', async () => {
  const verifiedUser = await verifySessionWithServer();
  if (!verifiedUser) return;
  initUserSession(verifiedUser);
  setupEventListeners();
  await switchUserView(_resolveInitialViewFromPath());
});

// 1. Session Initialization
function initUserSession(verifiedUser = null) {
  const user = verifiedUser || getStoredUser();

  const userBadge = document.getElementById('user-profile-badge');
  const loginBtn = document.getElementById('btn-header-login');
  const logoutBtn = document.getElementById('btn-header-logout');
  const adminLink = document.getElementById('nav-admin-portal-link');

  if (user) {
    if (userBadge) {
      userBadge.innerHTML = `
        <div class="flex items-center gap-2.5">
          <div class="w-8 h-8 rounded-full bg-sky-700 text-white font-bold flex items-center justify-center text-xs shadow-sm">
            ${escapeHtml((user.full_name || 'U').charAt(0))}
          </div>
          <div class="text-left hidden sm:block">
            <div class="text-xs font-bold text-slate-800 dark:text-white leading-tight">${escapeHtml(user.full_name)}</div>
            <div class="text-[10px] text-sky-700 dark:text-sky-300 font-semibold">${escapeHtml((user.role || '').replace('_', ' ').toUpperCase())}</div>
          </div>
        </div>
      `;
      userBadge.classList.remove('hidden');
    }
    if (loginBtn) loginBtn.classList.add('hidden');
    if (logoutBtn) logoutBtn.classList.remove('hidden');

    // Show Admin Portal link if user is administrator
    if (adminLink) {
      if (user.role === 'admin') {
        adminLink.classList.remove('hidden');
      } else {
        adminLink.classList.add('hidden');
      }
    }
  } else {
    window.location.replace('/login');
  }
}

// 2. Navigation Controller between views
async function switchUserView(viewId) {
  currentUserView = viewId;

  const views = [
    'dashboard', 'search', 'ai-assistant', 'dual-coding',
    'fhir-gen', 'patients', 'shared-records', 'history', 'learning-centre', 'profile', 'help-support'
  ];
  views.forEach(v => {
    const section = document.getElementById(`view-${v}`);
    const navBtn = document.getElementById(`nav-btn-${v}`);
    if (section) {
      if (v === viewId) {
        section.classList.remove('hidden');
        section.classList.add('animate-fade-in');
      } else {
        section.classList.add('hidden');
      }
    }
    if (navBtn) {
      navBtn.className = v === viewId ? "sidebar-link active w-full" : "sidebar-link w-full";
    }
  });

  // Close mobile drawer after navigating
  if (window.innerWidth < 768) {
    toggleUserSidebar(false);
  }

  // Update floating AI widget context badge if open
  const ctxBadge = document.getElementById('floating-ai-context-badge');
  if (ctxBadge) ctxBadge.innerText = `Context: ${viewId}`;

  // Load view-specific data + contextual recommendations
  loadContextualRecommendations(viewId);

  if (viewId === 'dashboard') {
    await loadUserDashboard();
  } else if (viewId === 'search') {
    triggerTerminologySearch();
  } else if (viewId === 'dual-coding') {
    await loadRecentMappingHistory();
  } else if (viewId === 'ai-assistant') {
    await initChatbotModule();
  } else if (viewId === 'patients') {
    await loadPatientsList();
  } else if (viewId === 'shared-records') {
    await loadSharedPatientRecords();
  } else if (viewId === 'history') {
    await switchActivityTab('all');
  } else if (viewId === 'learning-centre') {
    await loadLearningCentre();
  } else if (viewId === 'help-support') {
    await loadHelpSupportCentre();
  } else if (viewId === 'profile') {
    loadProfileDetails();
    await loadUserPreferencesForm();
  }
}

function toggleUserSidebar(forceOpen = null) {
  const sb = document.getElementById('user-sidebar');
  const backdrop = document.getElementById('user-sidebar-backdrop');
  if (!sb) return;
  const shouldOpen = forceOpen !== null ? forceOpen : sb.classList.contains('hidden');
  if (shouldOpen) {
    sb.classList.remove('hidden');
    sb.classList.add('fixed', 'inset-y-0', 'left-0', 'z-40', 'shadow-2xl');
    if (backdrop) backdrop.classList.remove('hidden');
  } else {
    sb.classList.add('hidden');
    sb.classList.remove('fixed', 'inset-y-0', 'left-0', 'z-40', 'shadow-2xl');
    if (backdrop) backdrop.classList.add('hidden');
  }
}

// 3. User Dashboard Data Loader
async function loadUserDashboard() {
  try {
    const data = await apiGet('/api/v1/user/dashboard');

    // Welcome title
    const welcomeEl = document.getElementById('dash-welcome-text');
    if (welcomeEl) {
      welcomeEl.innerText = `Welcome, ${data.user_name}`;
    }
    const hospEl = document.getElementById('dash-hospital-text');
    if (hospEl) {
      hospEl.innerText = `${data.hospital_name} • ${data.user_role}`;
    }

    // Stats
    const statSearches = document.getElementById('stat-searches-count');
    if (statSearches) statSearches.innerText = data.total_searches;

    const statDual = document.getElementById('stat-dual-count');
    if (statDual) statDual.innerText = data.total_dual_codings;

    const statFhir = document.getElementById('stat-fhir-count');
    if (statFhir) statFhir.innerText = data.total_fhir_resources;

    const statChat = document.getElementById('stat-chat-count');
    if (statChat) statChat.innerText = data.total_chat_queries;

    // Show onboarding guide for brand-new users (0 activity or just registered) unless dismissed
    const guideEl = document.getElementById('dash-onboarding-guide');
    if (guideEl) {
      const dismissed = sessionStorage.getItem('ayushbridge_onboarding_dismissed') === '1';
      const isFreshAccount = (Number(data.total_searches || 0) + Number(data.total_dual_codings || 0) + Number(data.total_chat_queries || 0)) === 0;
      const flagged = sessionStorage.getItem('ayushbridge_new_user_onboarding') === '1';
      if (!dismissed && (flagged || isFreshAccount)) {
        guideEl.classList.remove('hidden');
      } else {
        guideEl.classList.add('hidden');
      }
    }

    // Recent activities feed
    const actList = document.getElementById('dash-recent-activities-list');
    if (actList) {
      actList.innerHTML = '';
      if (!data.recent_activities || data.recent_activities.length === 0) {
        actList.innerHTML = `<div class="p-3 text-xs text-slate-400 italic">No recent activities recorded.</div>`;
      } else {
        data.recent_activities.forEach(a => {
          const item = document.createElement('div');
          item.className = 'p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800 flex items-start justify-between text-xs';
          item.innerHTML = `
            <div>
              <div class="font-medium text-slate-800 dark:text-slate-200">${escapeHtml(a.details)}</div>
              <span class="text-[10px] text-sky-700 dark:text-sky-300 font-mono uppercase tracking-wider">${escapeHtml(a.activity_type.replace('_', ' '))}</span>
            </div>
            <div class="text-[10px] text-slate-400 whitespace-nowrap ml-2">${formatDate(a.created_at)}</div>
          `;
          actList.appendChild(item);
        });
      }
    }

    // Recent Searches
    const searchList = document.getElementById('dash-recent-searches-list');
    if (searchList) {
      searchList.innerHTML = '';
      if (!data.recent_searches || data.recent_searches.length === 0) {
        searchList.innerHTML = `<div class="p-3 text-xs text-slate-400 italic">No recent searches.</div>`;
      } else {
        data.recent_searches.forEach(s => {
          const chip = document.createElement('button');
          chip.className = 'px-3 py-1.5 rounded-full text-xs font-semibold bg-sky-50 dark:bg-slate-800 text-sky-800 dark:text-sky-200 border border-sky-100 dark:border-slate-700 hover:border-sky-300 text-left';
          chip.innerText = s.term;
          chip.onclick = () => {
            switchUserView('search');
            const searchInput = document.getElementById('search-query-input');
            if (searchInput) {
              searchInput.value = s.term;
              triggerTerminologySearch();
            }
          };
          searchList.appendChild(chip);
        });
      }
    }

    // Recent Consultations
    const consList = document.getElementById('dash-recent-consultations-list');
    if (consList) {
      consList.innerHTML = '';
      if (!data.recent_consultations || data.recent_consultations.length === 0) {
        consList.innerHTML = `<div class="p-3 text-xs text-slate-400 italic">No recent consultations.</div>`;
      } else {
        data.recent_consultations.forEach(c => {
          const item = document.createElement('div');
          item.className = 'p-3 rounded-xl bg-slate-50 dark:bg-slate-800/60 border border-slate-100 dark:border-slate-800 flex items-center justify-between text-xs';
          item.innerHTML = `
            <div>
              <div class="font-bold text-slate-800 dark:text-slate-100">${escapeHtml(c.patient_name)}</div>
              <div class="text-[11px] text-slate-500">${escapeHtml(c.diagnosis)}</div>
              <div class="text-[10px] font-mono text-sky-700 dark:text-sky-300">NAMASTE: ${escapeHtml(c.namaste_code)} • TM2: ${escapeHtml(c.tm2_code)}</div>
            </div>
            <span class="text-[10px] text-slate-400">${c.visit_date}</span>
          `;
          consList.appendChild(item);
        });
      }
    }
  } catch (err) {
    console.error('Failed to load user dashboard:', err);
  }
}

// 4. Terminology Search Module + Autocomplete Suggestions
let suggestionDebounceTimer = null;

function hideSearchSuggestions() {
  const box = document.getElementById('search-suggestions-dropdown');
  if (box) box.classList.add('hidden');
}

async function fetchSearchSuggestions(q) {
  const box = document.getElementById('search-suggestions-dropdown');
  if (!box) return;
  if (!q || q.trim().length < 2) {
    hideSearchSuggestions();
    return;
  }
  const sys = document.getElementById('search-system-filter')?.value;
  let url = `/api/v1/terminology/suggestions?q=${encodeURIComponent(q.trim())}&limit=6`;
  if (sys && sys !== 'all') url += `&system=${encodeURIComponent(sys)}`;
  try {
    const res = await apiGet(url);
    const items = res.suggestions || [];
    box.innerHTML = '';
    if (!items.length) {
      hideSearchSuggestions();
      return;
    }
    items.forEach(s => {
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'w-full text-left px-4 py-2.5 hover:bg-sky-50 dark:hover:bg-slate-800 flex items-center justify-between gap-2 text-xs transition-colors';
      btn.innerHTML = `
        <div>
          <span class="font-bold text-slate-900 dark:text-white">${escapeHtml(s.display)}</span>
          ${s.native_script ? `<span class="text-[11px] text-slate-500 ml-1">(${escapeHtml(s.native_script)})</span>` : ''}
          <span class="font-mono text-[10px] text-sky-700 ml-2">${escapeHtml(s.namaste_code)}</span>
        </div>
        <span class="text-[10px] font-mono px-2 py-0.5 rounded-full ${s.is_mapped ? 'bg-emerald-50 text-emerald-700' : 'bg-amber-50 text-amber-700'}">
          ${s.is_mapped ? escapeHtml(s.icd11_tm2_code) : 'UNMAPPED'}
        </span>
      `;
      btn.addEventListener('click', () => {
        const inp = document.getElementById('search-query-input');
        if (inp) inp.value = s.namaste_code || s.display;
        hideSearchSuggestions();
        triggerTerminologySearch();
      });
      box.appendChild(btn);
    });
    box.classList.remove('hidden');
  } catch (e) {
    hideSearchSuggestions();
  }
}

function onSearchInputChange() {
  const q = document.getElementById('search-query-input')?.value || '';
  clearTimeout(suggestionDebounceTimer);
  suggestionDebounceTimer = setTimeout(() => fetchSearchSuggestions(q), 140);
  clearTimeout(searchDebounceTimer);
  searchDebounceTimer = setTimeout(() => {
    triggerTerminologySearch();
  }, 300);
}

async function triggerTerminologySearch() {
  const queryInput = document.getElementById('search-query-input');
  const systemFilter = document.getElementById('search-system-filter');
  const resultsContainer = document.getElementById('search-results-list');
  const countEl = document.getElementById('search-match-count');

  if (!resultsContainer) return;
  const q = (queryInput && queryInput.value.trim()) || 'Amavata';
  const system = systemFilter && systemFilter.value !== 'all' ? systemFilter.value : '';

  resultsContainer.innerHTML = `
    <div class="p-8 text-center text-xs text-slate-400 flex items-center justify-center gap-2">
      <svg class="w-4 h-4 text-sky-600 animate-spin" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.5"><path d="M21 12a9 9 0 1 1-6.219-8.56"/></svg>
      <span>Searching 7,358+ concepts...</span>
    </div>
  `;

  try {
    let url = `/api/v1/terminology/search?q=${encodeURIComponent(q)}&limit=10`;
    if (system) url += `&system=${encodeURIComponent(system)}`;

    const res = await apiGet(url);
    resultsContainer.innerHTML = '';

    if (countEl) countEl.innerText = `${res.total_matches} concepts matched`;

    const relatedBox = document.getElementById('search-related-terms-box');
    if (relatedBox) {
      if (res.matches && res.matches.length > 1) {
        relatedBox.classList.remove('hidden');
        const altChips = res.matches.slice(1, 5).map(m2 => {
          const r2 = m2.record;
          return `<button type="button" onclick="document.getElementById('search-query-input').value='${escapeJsString(r2.namaste_display)}'; triggerTerminologySearch();" class="px-2.5 py-1 rounded-full text-[11px] bg-sky-50 text-sky-800 border border-sky-200 hover:bg-sky-100">${escapeHtml(r2.namaste_display)} (${escapeHtml(r2.namaste_code)} → TM2: ${escapeHtml(r2.icd11_tm2_code)})</button>`;
        }).join('');
        relatedBox.innerHTML = `
          <div class="text-[10px] font-bold uppercase tracking-wider text-slate-400">Related Terminology & ICD-11 TM2 Crosswalks</div>
          <div class="flex flex-wrap gap-1.5">${altChips}</div>
        `;
      } else {
        relatedBox.classList.add('hidden');
      }
    }

    if (!res.matches || res.matches.length === 0) {
      resultsContainer.innerHTML = `
        <div class="p-8 text-center text-xs text-slate-400">
          No matching terminology found for "${escapeHtml(q)}". Try searching by code (e.g. AAA-1, BD, A-2) or English name.
        </div>
      `;
      return;
    }

    res.matches.forEach(m => {
      const rec = m.record;
      const card = document.createElement('div');
      card.className = 'p-4 rounded-2xl bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 shadow-xs space-y-3';

      const scriptBadge = rec.native_script ? `<span class="px-2 py-0.5 rounded text-[11px] font-bold bg-slate-100 dark:bg-slate-700 text-slate-700 dark:text-slate-200">${escapeHtml(rec.native_script)}</span>` : '';
      const bioInfo = rec.icd11_bio_code ? `<span class="text-[11px] text-slate-500 font-mono">Biomedical: ${escapeHtml(rec.icd11_bio_code)} (${escapeHtml(rec.icd11_bio_display || '')})</span>` : '';
      const tier = (m.confidence_tier || 'high').toLowerCase();
      const tierClass = tier === 'high' ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
        : (tier === 'medium' ? 'bg-sky-50 text-sky-700 border-sky-200'
          : (tier === 'unmapped' ? 'bg-amber-50 text-amber-800 border-amber-200' : 'bg-rose-50 text-rose-700 border-rose-200'));
      const statusLabel = escapeHtml((m.mapping_status || rec.mapping_status || 'verified').replace('_', ' ').toUpperCase());

      card.innerHTML = `
        <div class="flex items-start justify-between gap-3">
          <div>
            <div class="flex flex-wrap items-center gap-2">
              <span class="px-2 py-0.5 rounded text-[10px] font-bold uppercase tracking-wider bg-sky-100 dark:bg-sky-950 text-sky-800 dark:text-sky-300">${escapeHtml(rec.system_type)}</span>
              <span class="font-mono font-bold text-xs text-sky-700 dark:text-sky-300">${escapeHtml(rec.namaste_code)}</span>
              ${scriptBadge}
              <span class="px-2 py-0.5 rounded-full text-[9px] font-bold bg-slate-100 text-slate-700 border border-slate-200">${statusLabel}</span>
            </div>
            <h4 class="font-bold text-sm text-slate-900 dark:text-white mt-1">${escapeHtml(rec.namaste_display)}</h4>
          </div>
          <div class="text-right flex flex-col items-end">
            <span class="text-[10px] font-bold px-2 py-0.5 rounded-full border ${tierClass}">
              ${(m.score * 100).toFixed(0)}% • ${escapeHtml(tier.toUpperCase())}
            </span>
            <span class="text-[9px] text-slate-400 font-mono mt-0.5">${escapeHtml(m.match_strategy || 'fts5')} • ${escapeHtml(rec.provenance || 'AYUSH-WHO')}</span>
          </div>
        </div>

        <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900/60 border border-slate-100 dark:border-slate-700 text-xs space-y-1">
          <div class="font-semibold text-teal-800 dark:text-teal-300">
            WHO ICD-11 TM2: <span class="font-mono">${escapeHtml(rec.icd11_tm2_code)}</span> — ${escapeHtml(rec.icd11_tm2_display)}
          </div>
          <div>${bioInfo}</div>
          ${rec.ayush_definition ? `<div class="text-[11px] text-slate-600 dark:text-slate-400 mt-1 italic leading-relaxed">${escapeHtml(rec.ayush_definition)}</div>` : ''}
        </div>

        <div class="flex flex-wrap items-center justify-end gap-2 pt-1">
          <button type="button" data-action="save-term" class="px-3 py-1.5 rounded-xl text-xs font-semibold text-slate-600 border border-slate-200 hover:bg-slate-50 transition-colors">
            ★ Save Term
          </button>
          <button type="button" data-action="explain-ai" class="px-3 py-1.5 rounded-xl text-xs font-semibold text-teal-700 bg-teal-50 border border-teal-200 hover:bg-teal-100 transition-colors">
            ✦ Explain this mapping with AI
          </button>
          <button type="button" data-action="use-dual" class="px-3 py-1.5 rounded-xl text-xs font-bold text-white bg-sky-600 hover:bg-sky-700 shadow-xs transition-colors">
            Use in Dual Coding
          </button>
        </div>
      `;
      card.querySelector('[data-action="save-term"]').addEventListener('click', () => saveTerminologyBookmarkAction({
        system_type: rec.system_type,
        namaste_code: rec.namaste_code,
        namaste_display: rec.namaste_display,
        tm2_code: rec.icd11_tm2_code,
        tm2_display: rec.icd11_tm2_display,
        biomedical: rec.icd11_bio_code ? `${rec.icd11_bio_code} (${rec.icd11_bio_display || ''})` : ''
      }));
      card.querySelector('[data-action="explain-ai"]').addEventListener('click', () => explainMappingWithAi({
        system_type: rec.system_type,
        source_code: rec.namaste_code,
        source_display: rec.namaste_display,
        target_code: rec.icd11_tm2_code,
        target_display: rec.icd11_tm2_display,
        biomedical: rec.icd11_bio_code ? `${rec.icd11_bio_code} (${rec.icd11_bio_display || ''})` : 'None',
        equivalence: rec.equivalence || 'related',
        confidence_display: `${(m.score * 100).toFixed(0)}% (${m.match_strategy || 'fts5'})`
      }));
      card.querySelector('[data-action="use-dual"]').addEventListener('click', () => prefillDualCoding(rec.namaste_display, rec.namaste_code));
      resultsContainer.appendChild(card);
    });
  } catch (err) {
    console.error('Search error:', err);
    resultsContainer.innerHTML = `<div class="p-8 text-center text-xs text-rose-500">Failed to load terminology search results.</div>`;
  }
}

// 5. Dual Coding Module
function prefillDualCoding(term, code) {
  switchUserView('dual-coding');
  const termInput = document.getElementById('dc-term-input');
  if (termInput) {
    termInput.value = term || code;
    generateDualCoding();
  }
}

async function generateDualCoding() {
  const termInput = document.getElementById('dc-term-input');
  const previewBox = document.getElementById('dc-results-preview');
  const term = (termInput && termInput.value.trim()) || 'Amavata';

  if (!previewBox) return;
  previewBox.innerHTML = `<div class="p-6 text-center text-xs text-slate-400">Resolving dual-coding bindings...</div>`;

  try {
    const res = await apiPost('/api/v1/condition/dual-code', {
      term: term,
      patient_id: 'Patient/pt-101',
      clinical_status: 'active',
      verification_status: 'confirmed',
      include_biomedical: true
    });

    const codings = (res.code && res.code.coding) || [];
    const namasteCoding = codings.find(c => c.system && c.system.includes('namaste')) || codings[0] || {};
    const tm2Coding = codings.find(c => c.system && c.system.includes('icd')) || codings[1] || {};
    const bioCoding = codings.find(c => c.system && c.system.includes('bio')) || codings[2] || null;

    previewBox.innerHTML = `
      <div class="space-y-4">
        <div class="p-4 rounded-2xl bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 space-y-3">
          <div class="flex items-center justify-between border-b border-slate-100 dark:border-slate-700 pb-2">
            <span class="text-xs font-bold text-slate-800 dark:text-white">Condition: ${escapeHtml(res.code.text || term)}</span>
            <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-emerald-50 text-emerald-700 border border-emerald-200">Dual-Coded</span>
          </div>

          <div class="grid grid-cols-1 sm:grid-cols-2 gap-3 text-xs">
            <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-100 dark:border-slate-800 space-y-1">
              <span class="text-[10px] font-bold text-sky-700 uppercase">Primary NAMASTE Coding</span>
              <div class="font-bold text-slate-800 dark:text-white font-mono">${escapeHtml(namasteCoding.code || 'UNMAPPED')}</div>
              <div class="text-[11px] text-slate-600 dark:text-slate-300">${escapeHtml(namasteCoding.display || term)}</div>
            </div>

            <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-100 dark:border-slate-800 space-y-1">
              <span class="text-[10px] font-bold text-teal-700 uppercase">Secondary WHO ICD-11 TM2</span>
              <div class="font-bold text-slate-800 dark:text-white font-mono">${escapeHtml(tm2Coding.code || 'PENDING')}</div>
              <div class="text-[11px] text-slate-600 dark:text-slate-300">${escapeHtml(tm2Coding.display || 'Pending Verification')}</div>
            </div>
          </div>

          ${bioCoding ? `
            <div class="p-2.5 rounded-xl bg-sky-50 dark:bg-slate-900 text-xs text-sky-900 dark:text-sky-300">
              <span class="font-bold">Biomedical MMS Crosswalk:</span> ${escapeHtml(bioCoding.code)} — ${escapeHtml(bioCoding.display)}
            </div>
          ` : ''}

          <div class="flex flex-wrap items-center justify-between gap-2 pt-2">
            <div class="flex items-center gap-2">
              <button onclick="submitMappingForVerification('${escapeJsString(namasteCoding.code)}', '${escapeJsString(namasteCoding.display)}', '${escapeJsString(tm2Coding.code)}', '${escapeJsString(tm2Coding.display)}')" class="px-3 py-1.5 rounded-xl text-xs font-semibold text-slate-700 border border-slate-200 hover:bg-slate-100 transition-colors">
                Submit for Expert Verification
              </button>
              <button type="button" onclick='explainMappingWithAi(${JSON.stringify({
                system_type: "AYUSH",
                source_code: namasteCoding.code || term,
                source_display: namasteCoding.display || term,
                target_code: tm2Coding.code || "PENDING",
                target_display: tm2Coding.display || "Pending Verification",
                biomedical: bioCoding ? `${bioCoding.code} (${bioCoding.display})` : "None",
                equivalence: "crosswalk",
                confidence_display: "Calculated via Dual-Coding Service"
              })})' class="px-3 py-1.5 rounded-xl text-xs font-semibold text-teal-700 bg-teal-50 border border-teal-200 hover:bg-teal-100 transition-colors">
                ✦ Explain this mapping with AI
              </button>
            </div>
            <button onclick="switchUserView('fhir-gen'); document.getElementById('fhir-term-input').value='${escapeJsString(term)}'; generateFhirCondition();" class="px-4 py-2 rounded-xl text-xs font-bold text-white bg-sky-600 hover:bg-sky-700 shadow-xs">
              View FHIR R4 Resource ↗
            </button>
          </div>
        </div>
      </div>
    `;
  } catch (err) {
    console.error('Dual coding error:', err);
    previewBox.innerHTML = `<div class="p-6 text-center text-xs text-rose-500">Failed to generate dual coding.</div>`;
  }
}

async function submitMappingForVerification(sourceCode, sourceDisplay, targetCode, targetDisplay) {
  try {
    await apiPost('/api/v1/verifications/submit-candidate', {
      system_type: 'Ayurveda',
      source_code: sourceCode,
      source_display: sourceDisplay,
      target_code: targetCode,
      target_display: targetDisplay,
      comments: 'Clinician submitted candidate mapping for human-in-the-loop expert review.',
      ai_confidence: 0.92,
      match_strategy: 'clinician_submitted'
    });
    showToast('Mapping submitted to expert verification queue.');
  } catch (err) {
    showToast(err.message || 'Mapping submission failed.', 'error');
  }
}

// 6. FHIR R4 Generator & Conformance Validator
async function validateFhirConditionResource() {
  const resultEl = document.getElementById('fhir-validation-result');
  const codeBox = document.getElementById('fhir-json-output');
  if (!resultEl) return;
  let resourceObj = null;
  try {
    resourceObj = JSON.parse(window.lastGeneratedFhirJson || (codeBox ? codeBox.innerText : '{}'));
  } catch (e) {
    resultEl.className = 'p-3.5 rounded-xl border border-rose-200 bg-rose-50 text-xs text-rose-700';
    resultEl.classList.remove('hidden');
    resultEl.innerText = 'Please generate a valid FHIR R4 Condition JSON first.';
    return;
  }
  try {
    const rep = await apiPost('/api/v1/condition/validate', resourceObj);
    resultEl.classList.remove('hidden');
    resultEl.className = rep.valid
      ? 'p-3.5 rounded-xl border border-emerald-200 bg-emerald-50 text-xs text-emerald-800 space-y-1'
      : 'p-3.5 rounded-xl border border-rose-200 bg-rose-50 text-xs text-rose-800 space-y-1';
    const errs = (rep.errors || []).map(e => `<li>✕ ${escapeHtml(e)}</li>`).join('');
    const warns = (rep.warnings || []).map(w => `<li>⚠ ${escapeHtml(w)}</li>`).join('');
    const passed = (rep.checks_passed || []).map(c => `<span class="px-2 py-0.5 rounded-full bg-white border border-emerald-200 text-[10px] font-semibold">✓ ${escapeHtml(c)}</span>`).join(' ');
    resultEl.innerHTML = `
      <div class="font-bold">${rep.valid ? '✓ Valid HL7 FHIR R4 Condition' : '✕ Conformance Errors Detected'} — Compliance Score: ${rep.compliance_score}% ${rep.dual_coded ? '(Dual-Coded ✓)' : ''}</div>
      <div class="flex flex-wrap gap-1 pt-1">${passed}</div>
      ${errs ? `<ul class="pt-1 text-rose-700">${errs}</ul>` : ''}
      ${warns ? `<ul class="pt-1 text-amber-700">${warns}</ul>` : ''}
    `;
  } catch (err) {
    showToast(err.message || 'Validation failed.', 'error');
  }
}
async function generateFhirCondition() {
  const input = document.getElementById('fhir-term-input');
  const codeBox = document.getElementById('fhir-json-output');
  const term = (input && input.value.trim()) || 'Amavata';

  if (!codeBox) return;
  codeBox.innerText = '// Generating NRCES FHIR R4 Condition...';

  try {
    const res = await apiPost('/api/v1/condition/dual-code', {
      term: term,
      patient_id: 'Patient/pt-101',
      clinical_status: 'active',
      verification_status: 'confirmed',
      include_biomedical: true
    });

    window.lastGeneratedFhirJson = JSON.stringify(res, null, 2);
    codeBox.innerText = window.lastGeneratedFhirJson;
    showToast('FHIR R4 Condition generated & NRCES validated.');
  } catch (err) {
    console.error('FHIR error:', err);
    codeBox.innerText = '// Error generating FHIR resource';
  }
}

function downloadFhirJson() {
  if (!window.lastGeneratedFhirJson) {
    showToast('Please generate a FHIR resource first.', 'warning');
    return;
  }
  const blob = new Blob([window.lastGeneratedFhirJson], { type: 'application/json' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `FHIR_Condition_${Date.now()}.json`;
  a.click();
  URL.revokeObjectURL(url);
  showToast('FHIR Condition downloaded.');
}

function copyFhirJson() {
  if (!window.lastGeneratedFhirJson) return;
  navigator.clipboard.writeText(window.lastGeneratedFhirJson).then(() => {
    showToast('FHIR JSON copied to clipboard.');
  });
}

// 7. Patient Management Module
async function loadPatientsList() {
  const container = document.getElementById('patients-table-body');
  if (!container) return;

  container.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-xs text-slate-400">Loading patient records...</td></tr>`;

  try {
    const patients = await apiGet('/api/v1/patients');
    container.innerHTML = '';

    if (!patients || patients.length === 0) {
      container.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-xs text-slate-400">No patients registered. Click "Add Patient" to register one.</td></tr>`;
      return;
    }

    patients.forEach(p => {
      const tr = document.createElement('tr');
      tr.className = 'border-b border-slate-100 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40 text-xs';
      tr.innerHTML = `
        <td class="p-3 font-mono font-bold text-sky-700 dark:text-sky-300">${escapeHtml(p.abha_id)}</td>
        <td class="p-3 font-semibold text-slate-800 dark:text-slate-100">${escapeHtml(p.name)}</td>
        <td class="p-3 text-slate-500">${p.age} yrs / ${escapeHtml(p.gender)}</td>
        <td class="p-3 font-mono">${escapeHtml(p.blood_group || 'O+')}</td>
        <td class="p-3 text-slate-500">${escapeHtml(p.contact || '+91-XXXXX')}</td>
        <td class="p-3 text-right">
          <button onclick="viewPatientDetail('${p.id}')" class="px-3 py-1 rounded-lg text-xs font-semibold bg-sky-50 text-sky-700 hover:bg-sky-100 transition-colors">
            Open File ↗
          </button>
        </td>
      `;
      container.appendChild(tr);
    });
  } catch (err) {
    console.error('Failed to load patients:', err);
    container.innerHTML = `<tr><td colspan="6" class="p-6 text-center text-xs text-rose-500">Failed to load patient records.</td></tr>`;
  }
}

async function viewPatientDetail(patientId) {
  currentPatientId = patientId;
  const modal = document.getElementById('modal-patient-detail');
  const content = document.getElementById('patient-detail-content');
  if (!modal || !content) return;

  modal.classList.remove('hidden');
  content.innerHTML = `<div class="p-8 text-center text-xs text-slate-400">Loading patient dossier...</div>`;

  try {
    const [data, docsRes] = await Promise.all([
      apiGet(`/api/v1/patients/${patientId}`),
      apiGet(`/api/v1/patients/${patientId}/documents`).catch(() => ({ documents: [] })),
    ]);
    const p = data.patient;
    const cons = data.consultations || [];
    const docs = docsRes.documents || [];

    content.innerHTML = `
      <div class="space-y-6">
        <div class="flex items-start justify-between border-b border-slate-200 dark:border-slate-700 pb-4">
          <div>
            <h3 class="text-base font-bold text-slate-900 dark:text-white">${escapeHtml(p.name)}</h3>
            <div class="text-xs text-slate-500 mt-0.5">ABHA ID: <span class="font-mono font-bold text-sky-700">${escapeHtml(p.abha_id)}</span></div>
            <div class="text-xs text-slate-400 mt-0.5">${p.age} years • ${escapeHtml(p.gender)} • Blood Group: ${escapeHtml(p.blood_group || 'O+')}</div>
          </div>
          <button onclick="exportAbdmBundle('${p.id}')" class="px-3 py-1.5 rounded-xl text-xs font-bold text-white bg-sky-600 hover:bg-sky-700 shadow-xs flex items-center gap-1.5">
            <span>📦 Export ABDM Bundle</span>
          </button>
        </div>

        <div class="space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h4 class="text-xs font-bold uppercase tracking-wider text-slate-400">Uploaded Reports — PDFs & Images (${docs.length})</h4>
            <div class="flex items-center gap-2">
              <input id="patient-doc-upload-input" type="file" accept=".pdf,.png,.jpg,.jpeg,.webp,.bmp,.tif,.tiff" class="hidden" onchange="uploadPatientDocumentFile('${p.id}', this)">
              <button type="button" id="btn-patient-doc-upload" onclick="document.getElementById('patient-doc-upload-input').click()" class="px-3 py-1.5 rounded-xl text-xs font-bold text-sky-700 bg-sky-50 border border-sky-200 hover:bg-sky-100 transition-colors">
                📎 Upload PDF / Image
              </button>
            </div>
          </div>

          <div class="space-y-2 max-h-56 overflow-y-auto custom-scrollbar">
            ${docs.length === 0 ? `
              <div class="p-4 rounded-xl bg-slate-50 border border-dashed border-slate-200 text-xs text-slate-400 text-center">
                No PDFs or clinical images uploaded yet. Upload a lab report or prescription for Local SLM OCR reading.
              </div>
            ` : docs.map(d => {
              const icon = (d.file_ext || '').toLowerCase() === '.pdf' ? '📄' : '🖼️';
              const codes = Array.isArray(d.detected_codes) ? d.detected_codes : [];
              const docJson = escapeHtml(JSON.stringify({
                id: d.id,
                filename: d.filename,
                patient_id: p.id,
                extraction_method: d.extraction_method,
                page_count: d.page_count,
                detected_codes: codes,
              }));
              return `
                <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-800/40 border border-slate-200 dark:border-slate-800 text-xs space-y-1.5">
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <div class="font-bold text-slate-800 dark:text-slate-100 flex items-center gap-1.5">
                      <span>${icon}</span>
                      <span>${escapeHtml(d.filename)}</span>
                      <span class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-teal-50 text-teal-700 border border-teal-200">${escapeHtml(d.extraction_method || 'OCR')}</span>
                    </div>
                    <div class="flex items-center gap-1.5">
                      <button type="button" onclick='openAiWithPatientDocument("${p.id}", "${escapeJsString(p.name)}", ${docJson})' class="px-2.5 py-1 rounded-lg text-[11px] font-bold bg-sky-600 text-white hover:bg-sky-700">✦ Ask AI</button>
                      <button type="button" onclick="viewPatientDocumentFile('${p.id}', '${d.id}', '${escapeJsString(d.filename)}')" class="px-2 py-1 rounded-lg text-[11px] font-semibold bg-white border border-slate-200 text-slate-700 hover:bg-slate-100">View</button>
                      <button type="button" onclick="deletePatientDocumentFile('${p.id}', '${d.id}')" class="px-2 py-1 rounded-lg text-[11px] font-semibold text-rose-600 hover:bg-rose-50">✕</button>
                    </div>
                  </div>
                  ${d.extracted_preview ? `<div class="text-[11px] text-slate-600 dark:text-slate-300 bg-white dark:bg-slate-900 p-2 rounded-lg border border-slate-100 dark:border-slate-800 line-clamp-3">${escapeHtml(d.extracted_preview)}</div>` : ''}
                  ${codes.length ? `
                    <div class="flex flex-wrap gap-1 pt-0.5">
                      ${codes.slice(0, 4).map(c => `<span class="text-[10px] font-mono px-1.5 py-0.5 rounded bg-sky-50 text-sky-800 border border-sky-200">${escapeHtml(c.namaste_code)} → ${escapeHtml(c.tm2_code)}</span>`).join('')}
                    </div>
                  ` : ''}
                </div>
              `;
            }).join('')}
          </div>
        </div>

        <div class="space-y-3">
          <div class="flex items-center justify-between">
            <h4 class="text-xs font-bold uppercase tracking-wider text-slate-400">Consultation History (${cons.length})</h4>
            <button onclick="openAddConsultationModal('${p.id}')" class="text-xs text-sky-700 font-bold hover:underline">+ New Consultation</button>
          </div>

          <div class="space-y-2 max-h-64 overflow-y-auto custom-scrollbar">
            ${cons.map(c => `
              <div class="p-3 rounded-xl bg-slate-50 dark:bg-slate-900 border border-slate-100 dark:border-slate-800 text-xs space-y-1">
                <div class="flex items-center justify-between">
                  <span class="font-bold text-slate-800 dark:text-slate-100">${escapeHtml(c.diagnosis_text)}</span>
                  <span class="text-[10px] text-slate-400 font-mono">${c.visit_date}</span>
                </div>
                <div class="text-[11px] text-sky-700 dark:text-sky-300 font-mono">
                  NAMASTE: ${escapeHtml(c.namaste_code)} • WHO TM2: ${escapeHtml(c.icd11_tm2_code)} (${escapeHtml(c.icd11_tm2_display)})
                </div>
                ${c.notes ? `<div class="text-[11px] text-slate-500 italic">${escapeHtml(c.notes)}</div>` : ''}
              </div>
            `).join('')}
          </div>
        </div>
      </div>
    `;
  } catch (err) {
    console.error('Failed to load patient detail:', err);
    content.innerHTML = `<div class="p-6 text-xs text-rose-500">Failed to load patient details.</div>`;
  }
}

async function uploadPatientDocumentFile(patientId, inputEl) {
  const file = inputEl && inputEl.files && inputEl.files[0];
  if (!file) return;
  const btn = document.getElementById('btn-patient-doc-upload');
  if (btn) {
    btn.disabled = true;
    btn.innerText = 'Reading PDF/OCR...';
  }
  try {
    const formData = new FormData();
    formData.append('file', file);
    const token = typeof getStoredToken === 'function' ? getStoredToken() : null;
    const csrf = typeof getCsrfToken === 'function' ? getCsrfToken() : '';
    const res = await fetch(`${window.API_BASE || ''}/api/v1/patients/${patientId}/documents`, {
      method: 'POST',
      credentials: 'same-origin',
      headers: {
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(csrf ? { 'X-CSRF-Token': csrf } : {}),
      },
      body: formData,
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || `Document upload failed (${res.status})`);
    }
    const data = await res.json();
    const doc = data.document || {};
    showToast(`Uploaded "${doc.filename || file.name}" (${doc.extraction_method || 'OCR'}).`);
    await viewPatientDetail(patientId);
  } catch (err) {
    showToast(err.message || 'Failed to upload patient document.', 'error');
  } finally {
    if (inputEl) inputEl.value = '';
    if (btn) {
      btn.disabled = false;
      btn.innerText = '📎 Upload PDF / Image';
    }
  }
}

async function viewPatientDocumentFile(patientId, docId, filename) {
  try {
    const token = typeof getStoredToken === 'function' ? getStoredToken() : null;
    const res = await fetch(`${window.API_BASE || ''}/api/v1/patients/${patientId}/documents/${docId}/file`, {
      credentials: 'same-origin',
      headers: token ? { Authorization: `Bearer ${token}` } : {},
    });
    if (!res.ok) throw new Error('Unable to open file.');
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    window.open(url, '_blank', 'noopener,noreferrer');
    setTimeout(() => URL.revokeObjectURL(url), 60000);
  } catch (err) {
    showToast(err.message || `Could not open ${filename}`, 'error');
  }
}

async function deletePatientDocumentFile(patientId, docId) {
  if (!confirm('Delete this uploaded patient document?')) return;
  try {
    await apiDelete(`/api/v1/patients/${patientId}/documents/${docId}`);
    showToast('Patient document removed.');
    await viewPatientDetail(patientId);
  } catch (err) {
    showToast(err.message || 'Could not delete document.', 'error');
  }
}

async function exportAbdmBundle(patientId) {
  try {
    const bundle = await apiGet(`/api/v1/patients/${patientId}/fhir-bundle`);
    const blob = new Blob([JSON.stringify(bundle, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `ABDM_Bundle_${patientId}.json`;
    a.click();
    URL.revokeObjectURL(url);
    showToast('ABDM FHIR Bundle exported successfully.');
  } catch (err) {
    showToast('Failed to export ABDM bundle.', 'error');
  }
}

async function handleCreatePatientSubmit(e) {
  e.preventDefault();
  const name = document.getElementById('new-patient-name').value;
  const age = parseInt(document.getElementById('new-patient-age').value);
  const gender = document.getElementById('new-patient-gender').value;
  const blood = document.getElementById('new-patient-blood').value;
  const contact = document.getElementById('new-patient-contact').value;
  const address = document.getElementById('new-patient-address').value;

  try {
    await apiPost('/api/v1/patients', {
      name, age, gender, blood_group: blood, contact, address
    });
    closeModal('modal-add-patient');
    await loadPatientsList();
    showToast(`Patient ${name} registered successfully.`);
  } catch (err) {
    showToast(err.message || 'Failed to register patient.', 'error');
  }
}

// 8. User Activity History Feed
async function loadUserHistoryFeed() {
  const container = document.getElementById('user-history-list');
  if (!container) return;

  container.innerHTML = `<div class="p-8 text-center text-xs text-slate-400">Loading activity trail...</div>`;

  try {
    const list = await apiGet('/api/v1/user/history?limit=40');
    container.innerHTML = '';

    if (!list || list.length === 0) {
      container.innerHTML = `<div class="p-8 text-center text-xs text-slate-400">No activity logged yet.</div>`;
      return;
    }

    list.forEach(item => {
      const row = document.createElement('div');
      row.className = 'p-3 rounded-xl bg-white dark:bg-slate-800 border border-slate-200 dark:border-slate-700 flex items-start justify-between text-xs shadow-xs';

      let icon = '⚡';
      if (item.activity_type.includes('search')) icon = '🔍';
      else if (item.activity_type.includes('coding')) icon = '⚖️';
      else if (item.activity_type.includes('fhir')) icon = '📄';
      else if (item.activity_type.includes('chat')) icon = '🤖';
      else if (item.activity_type.includes('patient')) icon = '👤';

      row.innerHTML = `
        <div class="flex items-start gap-2.5">
          <span class="text-base">${icon}</span>
          <div>
            <div class="font-medium text-slate-800 dark:text-slate-100">${escapeHtml(item.details)}</div>
            <span class="text-[10px] font-mono text-sky-700 dark:text-sky-300 uppercase">${escapeHtml(item.activity_type.replace('_', ' '))}</span>
          </div>
        </div>
        <span class="text-[10px] text-slate-400 whitespace-nowrap ml-2">${formatDate(item.created_at)}</span>
      `;
      container.appendChild(row);
    });
  } catch (err) {
    console.error('Failed to load user history:', err);
    container.innerHTML = `<div class="p-8 text-center text-xs text-rose-500">Failed to load activity history.</div>`;
  }
}

// 9. Profile Management
function loadProfileDetails() {
  const user = getStoredUser();
  if (!user) return;

  const nameInput = document.getElementById('prof-name-input');
  const emailInput = document.getElementById('prof-email-input');
  const roleInput = document.getElementById('prof-role-input');
  const hospInput = document.getElementById('prof-hosp-input');
  const licenseInput = document.getElementById('prof-license-input');

  if (nameInput) nameInput.value = user.full_name || '';
  if (emailInput) emailInput.value = user.email || '';
  if (roleInput) roleInput.value = user.role || '';
  if (hospInput) hospInput.value = user.hospital_name || '';
  if (licenseInput) licenseInput.value = user.registration_id || '';
}

async function handleProfileUpdate(e) {
  e.preventDefault();
  const name = document.getElementById('prof-name-input').value;
  const hosp = document.getElementById('prof-hosp-input').value;
  const license = document.getElementById('prof-license-input').value;

  try {
    const res = await apiPut('/api/v1/user/profile', {
      full_name: name,
      hospital_name: hosp,
      registration_id: license
    });
    setSession(getStoredToken(), res.user);
    initUserSession();
    showToast('Profile updated successfully.');
  } catch (err) {
    showToast(err.message || 'Failed to update profile.', 'error');
  }
}

// Modal and UI Helpers
function openModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.remove('hidden');
}

function closeModal(id) {
  const el = document.getElementById(id);
  if (el) el.classList.add('hidden');
}

function setupEventListeners() {
  const loginForm = document.getElementById('form-user-login');
  if (loginForm) {
    loginForm.onsubmit = async (e) => {
      e.preventDefault();
      const id = document.getElementById('login-id-input').value;
      const pwd = document.getElementById('login-pwd-input').value;
      try {
        const res = await loginUser(id, pwd);
        closeModal('modal-login');
        initUserSession();
        await switchUserView('dashboard');
        showToast(`Signed in as ${res.user.full_name}`);
      } catch (err) {
        showToast(err.message, 'error');
      }
    };
  }

  const regForm = document.getElementById('form-user-register');
  if (regForm) {
    regForm.onsubmit = async (e) => {
      e.preventDefault();
      const payload = {
        full_name: document.getElementById('reg-name-input').value,
        email: document.getElementById('reg-email-input').value,
        password: document.getElementById('reg-pwd-input').value,
        role: document.getElementById('reg-role-select').value,
        hospital_name: document.getElementById('reg-hosp-input').value,
        registration_id: document.getElementById('reg-license-input').value
      };
      try {
        const res = await registerUser(payload);
        sessionStorage.setItem('ayushbridge_new_user_onboarding', '1');
        closeModal('modal-register');
        initUserSession();
        await switchUserView('dashboard');
        const guideEl = document.getElementById('dash-onboarding-guide');
        if (guideEl) guideEl.classList.remove('hidden');
        showToast(`Welcome to AYUSHBridge, ${res.user.full_name}! Start with Terminology Search & Mapping.`);
      } catch (err) {
        showToast(err.message, 'error');
      }
    };
  }
}

function formatDate(isoStr) {
  if (!isoStr) return '';
  const d = new Date(isoStr);
  return d.toLocaleDateString([], { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
}

function askAssistantPreset(promptText) {
  switchUserView('ai-assistant');
  if (typeof submitAiQueryDirectly === 'function') {
    submitAiQueryDirectly(promptText, 'main');
  }
}

// ============================================================================
// 10. CONTEXTUAL FEATURE RECOMMENDATIONS ENGINE
// ============================================================================
async function loadContextualRecommendations(viewName = 'dashboard') {
  const dashSec = document.getElementById('dash-recommendations-section');
  const dashList = document.getElementById('dash-recommendations-list');
  const searchBanner = document.getElementById('search-recommendation-banner');

  try {
    const data = await apiGet(`/api/v1/user/recommendations?current_view=${encodeURIComponent(viewName)}`);
    const recs = data.recommendations || [];

    if (dashList && dashSec && viewName === 'dashboard') {
      dashList.innerHTML = '';
      if (recs.length === 0) {
        dashSec.classList.add('hidden');
      } else {
        dashSec.classList.remove('hidden');
        recs.forEach(r => {
          const card = document.createElement('div');
          card.className = 'p-4 rounded-2xl bg-white border border-sky-200 shadow-xs flex flex-col justify-between space-y-3';
          card.innerHTML = `
            <div class="space-y-1.5">
              <div class="flex items-center justify-between gap-2">
                <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-sky-50 text-sky-700 border border-sky-200 uppercase">${escapeHtml(r.badge)}</span>
                <button type="button" onclick="dismissRecommendationCard('${escapeJsString(r.key)}')" class="text-slate-400 hover:text-slate-600 text-xs" title="Dismiss">✕</button>
              </div>
              <h4 class="text-xs font-bold text-slate-900">${escapeHtml(r.title)}</h4>
              <p class="text-[11px] text-slate-600 leading-relaxed">${escapeHtml(r.message)}</p>
            </div>
            <button type="button" onclick="switchUserView('${escapeJsString(r.action_view)}')" class="text-left text-xs font-bold text-teal-700 hover:text-teal-900">
              ${escapeHtml(r.action_label)}
            </button>
          `;
          dashList.appendChild(card);
        });
      }
    }

    if (searchBanner && (viewName === 'search' || viewName === 'dual-coding')) {
      const top = recs[0];
      if (!top) {
        searchBanner.classList.add('hidden');
      } else {
        searchBanner.classList.remove('hidden');
        searchBanner.innerHTML = `
          <div class="flex flex-wrap items-center justify-between gap-2 text-xs">
            <div class="flex items-center gap-2">
              <span class="px-2 py-0.5 rounded-full text-[10px] font-bold bg-teal-100 text-teal-800">✦ ${escapeHtml(top.badge)}</span>
              <span class="text-slate-700"><strong>${escapeHtml(top.title)}:</strong> ${escapeHtml(top.message)}</span>
            </div>
            <div class="flex items-center gap-2">
              <button type="button" onclick="switchUserView('${escapeJsString(top.action_view)}')" class="text-xs font-bold text-sky-700 hover:underline">${escapeHtml(top.action_label)}</button>
              <button type="button" onclick="dismissRecommendationCard('${escapeJsString(top.key)}')" class="text-slate-400 hover:text-slate-600">✕</button>
            </div>
          </div>
        `;
      }
    }
  } catch (err) {
    console.warn('Could not load recommendations:', err);
  }
}

async function dismissRecommendationCard(recKey) {
  try {
    await apiPost('/api/v1/user/recommendations/dismiss', { rec_key: recKey });
    await loadContextualRecommendations(currentUserView || 'dashboard');
    showToast('Recommendation dismissed.');
  } catch (err) {
    console.warn('Failed to dismiss recommendation:', err);
  }
}

// ============================================================================
// 11. SAVED TERMINOLOGY & ENHANCED ACTIVITY CENTRE
// ============================================================================
async function switchActivityTab(tab) {
  const tabs = ['all', 'saved', 'chats'];
  tabs.forEach(t => {
    const pane = document.getElementById(`activity-pane-${t}`);
    const btn = document.getElementById(`activity-tab-${t}`);
    if (pane) pane.classList.toggle('hidden', t !== tab);
    if (btn) {
      btn.className = t === tab
        ? 'px-3.5 py-1.5 rounded-xl text-xs font-bold text-white bg-sky-600 shadow-xs'
        : 'px-3.5 py-1.5 rounded-xl text-xs font-semibold text-slate-600 bg-white border border-slate-200 hover:bg-slate-50';
    }
  });

  if (tab === 'all') {
    await loadUserHistoryFeed();
  } else if (tab === 'saved') {
    await loadSavedTerminology();
  } else if (tab === 'chats') {
    await loadActivityAiChats();
  }
}

async function saveTerminologyBookmarkAction(termObj) {
  try {
    const res = await apiPost('/api/v1/user/saved-terminology', termObj);
    showToast(res.message || 'Saved terminology bookmark.');
  } catch (err) {
    showToast(err.message || 'Could not save terminology.', 'error');
  }
}

async function loadSavedTerminology() {
  const container = document.getElementById('saved-terminology-list');
  if (!container) return;
  container.innerHTML = `<div class="p-6 text-center text-xs text-slate-400">Loading saved terminology...</div>`;

  try {
    const data = await apiGet('/api/v1/user/saved-terminology');
    const items = data.items || [];
    if (items.length === 0) {
      container.innerHTML = `<div class="p-8 text-center text-xs text-slate-400 bg-white rounded-2xl border border-slate-200">No saved terminology yet. Click "★ Save Term" on any search result to bookmark it.</div>`;
      return;
    }

    container.innerHTML = '';
    items.forEach(it => {
      const card = document.createElement('div');
      card.className = 'p-4 rounded-2xl bg-white border border-slate-200 shadow-xs flex flex-wrap items-center justify-between gap-3 text-xs';
      card.innerHTML = `
        <div>
          <div class="flex items-center gap-2">
            <span class="px-2 py-0.5 rounded text-[10px] font-bold bg-sky-100 text-sky-800">${escapeHtml(it.system_type)}</span>
            <span class="font-mono font-bold text-sky-700">${escapeHtml(it.namaste_code)}</span>
            <strong class="text-slate-900">${escapeHtml(it.namaste_display)}</strong>
          </div>
          <div class="text-[11px] text-teal-700 mt-1 font-mono">TM2: ${escapeHtml(it.tm2_code || 'N/A')} — ${escapeHtml(it.tm2_display || '')}</div>
        </div>
        <div class="flex items-center gap-2">
          <button type="button" onclick="prefillDualCoding('${escapeJsString(it.namaste_display)}', '${escapeJsString(it.namaste_code)}')" class="px-3 py-1 rounded-lg bg-sky-50 text-sky-700 font-semibold hover:bg-sky-100">Dual Code</button>
          <button type="button" onclick="removeSavedTerminologyAction('${escapeJsString(it.namaste_code)}')" class="px-2.5 py-1 rounded-lg text-rose-600 hover:bg-rose-50">Remove</button>
        </div>
      `;
      container.appendChild(card);
    });
  } catch (err) {
    container.innerHTML = `<div class="p-6 text-center text-xs text-rose-500">Failed to load saved terminology.</div>`;
  }
}

async function removeSavedTerminologyAction(code) {
  try {
    await apiDelete(`/api/v1/user/saved-terminology/${encodeURIComponent(code)}`);
    showToast('Removed from saved terminology.');
    await loadSavedTerminology();
  } catch (err) {
    showToast(err.message || 'Could not remove bookmark.', 'error');
  }
}

async function loadActivityAiChats() {
  const container = document.getElementById('activity-ai-chats-list');
  if (!container) return;
  container.innerHTML = `<div class="p-6 text-center text-xs text-slate-400">Loading AI conversations...</div>`;

  try {
    const sessions = await apiGet('/api/v1/ai-assistant/sessions');
    if (!sessions || sessions.length === 0) {
      container.innerHTML = `<div class="p-8 text-center text-xs text-slate-400 bg-white rounded-2xl border border-slate-200">No AI conversations yet.</div>`;
      return;
    }
    container.innerHTML = '';
    sessions.forEach(s => {
      const card = document.createElement('div');
      card.className = 'p-4 rounded-2xl bg-white border border-slate-200 shadow-xs flex items-center justify-between text-xs';
      card.innerHTML = `
        <div>
          <div class="font-bold text-slate-900">${escapeHtml(s.title)}</div>
          <div class="text-[11px] text-slate-400 mt-0.5">${s.message_count} messages • Updated ${formatDate(s.updated_at)}</div>
        </div>
        <button type="button" onclick="switchUserView('ai-assistant').then(() => selectChatSession('${escapeJsString(s.id)}'))" class="px-3 py-1.5 rounded-xl bg-sky-600 text-white font-bold hover:bg-sky-700">Continue Chat →</button>
      `;
      container.appendChild(card);
    });
  } catch (err) {
    container.innerHTML = `<div class="p-6 text-center text-xs text-rose-500">Failed to load AI conversations.</div>`;
  }
}

// ============================================================================
// 12. LEARNING CENTRE, HELP & SUPPORT & PREFERENCES
// ============================================================================
let cachedLearningData = null;

async function fetchLearningData() {
  if (cachedLearningData) return cachedLearningData;
  cachedLearningData = await apiGet('/api/v1/user/learning-resources');
  return cachedLearningData;
}

async function loadLearningCentre() {
  const grid = document.getElementById('learning-modules-grid');
  if (!grid) return;
  grid.innerHTML = `<div class="col-span-2 p-8 text-center text-xs text-slate-400">Loading learning guides...</div>`;

  try {
    const data = await fetchLearningData();
    grid.innerHTML = '';
    (data.modules || []).forEach(mod => {
      const card = document.createElement('div');
      card.className = 'p-5 rounded-2xl bg-white border border-slate-200 shadow-xs flex flex-col justify-between space-y-3';
      card.innerHTML = `
        <div class="space-y-2">
          <span class="px-2.5 py-0.5 rounded-full text-[10px] font-bold bg-teal-50 text-teal-800 border border-teal-200 uppercase">${escapeHtml(mod.badge)}</span>
          <h3 class="text-sm font-bold text-slate-900">${escapeHtml(mod.title)}</h3>
          <p class="text-xs text-slate-600 leading-relaxed">${escapeHtml(mod.summary)}</p>
        </div>
        <div class="flex flex-wrap items-center justify-between gap-2 pt-2 border-t border-slate-100">
          <button type="button" onclick="askAiTutorPreset('${escapeJsString(mod.prompt)}', true)" class="px-3 py-1.5 rounded-xl text-xs font-bold text-white bg-sky-600 hover:bg-sky-700 transition-colors">
            ✦ Ask AI Tutor
          </button>
          <button type="button" onclick="switchUserView('${escapeJsString(mod.target_view)}')" class="text-xs font-semibold text-teal-700 hover:underline">
            Open Tool →
          </button>
        </div>
      `;
      grid.appendChild(card);
    });
  } catch (err) {
    grid.innerHTML = `<div class="col-span-2 p-6 text-center text-xs text-rose-500">Failed to load learning modules.</div>`;
  }
}

async function loadHelpSupportCentre() {
  const list = document.getElementById('help-faqs-list');
  if (!list) return;
  list.innerHTML = `<div class="p-6 text-center text-xs text-slate-400">Loading documentation & FAQs...</div>`;

  try {
    const data = await fetchLearningData();
    list.innerHTML = '';
    (data.faqs || []).forEach(f => {
      const card = document.createElement('div');
      card.className = 'p-4 rounded-2xl bg-white border border-slate-200 shadow-xs space-y-1.5 text-xs';
      card.innerHTML = `
        <div class="font-bold text-slate-900">${escapeHtml(f.q)}</div>
        <p class="text-slate-600 leading-relaxed">${escapeHtml(f.a)}</p>
        ${f.view ? `<button type="button" onclick="switchUserView('${escapeJsString(f.view)}')" class="text-[11px] font-bold text-sky-700 hover:underline pt-1">Go to Feature →</button>` : ''}
      `;
      list.appendChild(card);
    });
  } catch (err) {
    list.innerHTML = `<div class="p-6 text-center text-xs text-rose-500">Failed to load FAQs.</div>`;
  }
}

async function loadUserPreferencesForm() {
  try {
    const data = await apiGet('/api/v1/user/preferences');
    const prefs = data.preferences || {};
    const recToggle = document.getElementById('pref-recommendations-toggle');
    const sysSelect = document.getElementById('pref-system-select');
    if (recToggle) recToggle.checked = prefs.recommendations_enabled !== false;
    if (sysSelect) sysSelect.value = prefs.preferred_system || 'all';
  } catch (err) {
    console.warn('Failed to load preferences:', err);
  }
}

async function saveUserPreferencesAction(e) {
  if (e) e.preventDefault();
  const recToggle = document.getElementById('pref-recommendations-toggle');
  const sysSelect = document.getElementById('pref-system-select');
  try {
    await apiPut('/api/v1/user/preferences', {
      recommendations_enabled: recToggle ? recToggle.checked : true,
      preferred_system: sysSelect ? sysSelect.value : 'all',
    });
    showToast('Preferences saved.');
  } catch (err) {
    showToast(err.message || 'Failed to save preferences.', 'error');
  }
}

async function handleUserChangePassword(e) {
  e.preventDefault();
  const cur = document.getElementById('prof-cur-pwd').value;
  const nw = document.getElementById('prof-new-pwd').value;
  try {
    const res = await apiPost('/api/v1/auth/change-password', {
      current_password: cur,
      new_password: nw,
    });
    document.getElementById('prof-cur-pwd').value = '';
    document.getElementById('prof-new-pwd').value = '';
    showToast(res.message || 'Password updated.');
  } catch (err) {
    showToast(err.message || 'Could not change password.', 'error');
  }
}

async function loadRecentMappingHistory() {
  const box = document.getElementById('dc-recent-mappings-list');
  if (!box) return;
  try {
    const items = await apiGet('/api/v1/user/history?limit=15');
    const mappings = (items || []).filter(i => i.activity_type === 'dual_coding' || i.activity_type === 'terminology_search').slice(0, 5);
    if (mappings.length === 0) {
      box.innerHTML = '<div class="text-slate-400 italic">No recent mapping history yet. Execute a dual-coding lookup above to get started.</div>';
      return;
    }
    box.innerHTML = mappings.map(m => `
      <div class="p-2.5 rounded-xl bg-slate-50 border border-slate-100 flex items-center justify-between gap-2">
        <span class="text-slate-700 font-medium">${escapeHtml(m.details)}</span>
        <span class="text-[10px] text-slate-400 font-mono whitespace-nowrap">${formatDate(m.created_at)}</span>
      </div>
    `).join('');
  } catch (err) {
    box.innerHTML = '<div class="text-rose-500">Could not load recent mapping history.</div>';
  }
}

function dismissOnboardingGuide() {
  sessionStorage.setItem('ayushbridge_onboarding_dismissed', '1');
  sessionStorage.removeItem('ayushbridge_new_user_onboarding');
  const guideEl = document.getElementById('dash-onboarding-guide');
  if (guideEl) guideEl.classList.add('hidden');
}

async function loadSharedPatientRecords() {
  const container = document.getElementById('clinician-shared-intake-container');
  if (!container) return;
  try {
    const data = await apiGet('/api/v1/patient-portal/doctor/shared-records');
    const skin = data.shared_skin_assessments || [];
    const sym = data.shared_symptom_assessments || [];
    const sums = data.shared_summaries || [];

    if (!skin.length && !sym.length && !sums.length) {
      container.innerHTML = '<div class="p-6 rounded-2xl bg-white border border-slate-200 text-slate-500">No patient-shared assessments or consultation summaries available yet.</div>';
      return;
    }

    const skinHtml = skin.map((s) => `
      <div class="p-5 rounded-2xl bg-white border border-slate-200 space-y-3">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div>
            <span class="font-bold text-slate-900 text-sm">${escapeHtml(s.patient_name)} — Skin Check (${escapeHtml(s.body_area)})</span>
            <span class="ml-2 px-2 py-0.5 rounded-full bg-amber-50 border border-amber-200 text-amber-800 text-[10px] font-bold">Patient-Shared Preliminary AI</span>
            ${s.doctor_reviewed ? '<span class="ml-1 px-2 py-0.5 rounded-full bg-emerald-50 border border-emerald-200 text-emerald-700 text-[10px] font-bold">Clinician Reviewed</span>' : ''}
          </div>
          <span class="text-[11px] font-mono text-slate-400">${escapeHtml((s.created_at || '').slice(0, 10))}</span>
        </div>
        <p class="text-slate-600">Status: <strong>${escapeHtml(s.status)}</strong> • Urgency: <strong>${escapeHtml(s.urgency_level)}</strong> • Duration: ${escapeHtml(s.duration_text || 'Unspecified')}</p>
        ${(s.images || []).length ? `<div class="flex flex-wrap gap-2">${s.images.map((im) => `<img src="${escapeHtml(im.url)}" alt="Shared skin photo" class="w-24 h-24 object-cover rounded-xl border border-slate-200">`).join('')}</div>` : ''}
        ${s.doctor_notes ? `<div class="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900"><strong>Clinician Note:</strong> ${escapeHtml(s.doctor_notes)}</div>` : ''}
        <div class="flex flex-col sm:flex-row gap-2 pt-1">
          <input id="review-note-${escapeHtml(s.id)}" type="text" placeholder="Enter clinician examination note..." class="flex-1 px-3 py-2 rounded-xl border border-slate-200 bg-slate-50">
          <button type="button" onclick="submitClinicianSkinReview('${escapeHtml(s.id)}')" class="px-4 py-2 rounded-xl bg-teal-600 hover:bg-teal-700 text-white font-bold">Save Clinician Review</button>
        </div>
      </div>
    `).join('');

    const symHtml = sym.map((item) => `
      <div class="p-5 rounded-2xl bg-white border border-slate-200 space-y-2">
        <div class="flex items-center justify-between">
          <div><strong>${escapeHtml(item.patient_name)} — Symptom Check</strong> <span class="ml-2 px-2 py-0.5 rounded-full bg-amber-50 border border-amber-200 text-amber-800 text-[10px] font-bold">Preliminary AI Intake</span></div>
          <span class="text-[11px] font-mono text-slate-400">${escapeHtml((item.created_at || '').slice(0, 10))}</span>
        </div>
        <p class="text-slate-600">Regions: ${escapeHtml((item.body_regions || []).join(', ') || 'General')} • Symptoms: ${escapeHtml((item.symptoms || []).join(', '))} • Urgency: ${escapeHtml(item.urgency_level)}</p>
        ${item.doctor_notes ? `<div class="p-3 rounded-xl bg-emerald-50 border border-emerald-200 text-emerald-900">${escapeHtml(item.doctor_notes)}</div>` : ''}
      </div>
    `).join('');

    const sumHtml = sums.map((sum) => `
      <div class="p-5 rounded-2xl bg-white border border-sky-200 space-y-2">
        <div class="flex items-center justify-between">
          <div><strong>${escapeHtml(sum.patient_name)} — ${escapeHtml(sum.title)}</strong> <span class="ml-2 px-2 py-0.5 rounded-full bg-sky-50 border border-sky-200 text-sky-800 text-[10px] font-bold">Patient-Approved Summary</span></div>
          <span class="text-[11px] font-mono text-slate-400">${escapeHtml((sum.shared_at || sum.created_at || '').slice(0, 10))}</span>
        </div>
        <p class="text-slate-600">Questions: ${escapeHtml(((sum.summary && sum.summary.questions_for_doctor) || []).join(' | '))}</p>
      </div>
    `).join('');

    container.innerHTML = skinHtml + symHtml + sumHtml;
  } catch (err) {
    container.innerHTML = `<div class="p-5 rounded-2xl bg-rose-50 border border-rose-200 text-rose-800">${escapeHtml(err.message || 'Unable to load shared patient records.')}</div>`;
  }
}

async function submitClinicianSkinReview(assessmentId) {
  const inp = document.getElementById(`review-note-${assessmentId}`);
  const notes = (inp?.value || '').trim();
  if (!notes) {
    showToast('Please enter clinician examination notes first.', 'warning');
    return;
  }
  try {
    await apiPost(`/api/v1/patient-portal/doctor/skin-assessments/${encodeURIComponent(assessmentId)}/review`, { notes });
    showToast('Clinician review saved (separate from preliminary AI output).');
    await loadSharedPatientRecords();
  } catch (err) {
    showToast(err.message || 'Failed to save clinician review.', 'error');
  }
}

