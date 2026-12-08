// frontend/user/chatbot.js - Local SLM Clinical & Document Assistant Controller

let currentChatSessionId = null;
let isChatSubmitting = false;
let isAiFullscreen = false;
let isFloatingAiOpen = false;
let lastUserPromptText = '';
let lastPromptContext = null;
let activeSpeechRecognizer = null;
let lastSubmittedTarget = 'main'; // 'main' | 'floating'
let isVoiceAssistantEnabled = localStorage.getItem('ayush_voice_mode') === '1';
let voiceAutoSend = localStorage.getItem('ayush_voice_autosend') !== '0';
let voiceAutoSpeak = localStorage.getItem('ayush_voice_autospeak') !== '0';
let voiceLanguage = localStorage.getItem('ayush_voice_lang') || 'en-IN';
let activeSpeechButton = null;
let lastInputWasVoice = false;
let attachedAiDocuments = [];
let selectedAiPatientId = '';

document.addEventListener('DOMContentLoaded', () => {
  applyVoiceAssistantUiState();
});

const DEFAULT_HOME_PROMPTS = [
  'Explain NAMASTE and ICD-11 TM2.',
  'How does terminology mapping work?',
  'Explain FHIR R4.',
  'Help me find a terminology.',
  'Show me how to use AYUSHBridge.',
  'Explain my mapping results.',
];

// Initialize Main Chat Module
async function initChatbotModule() {
  const user = typeof getStoredUser === 'function' ? getStoredUser() : null;
  const greetEl = document.getElementById('ai-home-greeting');
  if (greetEl && user && user.full_name) {
    greetEl.innerText = `Hello, ${user.full_name}`;
  }
  applyVoiceAssistantUiState();
  await loadChatSessions();
  await loadSuggestedQuestions();
  await loadAiPatientContextOptions();
  renderAiHomePromptChips();
  renderAttachedDocumentsBar();
}

async function loadAiPatientContextOptions() {
  const sel = document.getElementById('ai-patient-context-select');
  if (!sel) return;
  const prev = selectedAiPatientId || sel.value || '';
  try {
    const patients = await apiGet('/api/v1/patients');
    sel.innerHTML = '<option value="">No Patient Linked</option>';
    (patients || []).forEach(p => {
      const opt = document.createElement('option');
      opt.value = p.id;
      opt.textContent = `${p.name} (${p.abha_id})`;
      sel.appendChild(opt);
    });
    if (prev && Array.from(sel.options).some(o => o.value === prev)) {
      sel.value = prev;
    }
  } catch (err) {
    console.warn('Could not load patient options for AI context:', err);
  }
}

async function handleAiPatientContextChange() {
  const sel = document.getElementById('ai-patient-context-select');
  if (!sel) return;
  selectedAiPatientId = sel.value || '';
  if (!selectedAiPatientId) {
    renderAttachedDocumentsBar();
    return;
  }
  try {
    const res = await apiGet(`/api/v1/patients/${selectedAiPatientId}/documents`);
    const docs = res.documents || [];
    docs.forEach(d => {
      if (!attachedAiDocuments.some(a => a.id === d.id)) {
        attachedAiDocuments.push(d);
      }
    });
    renderAttachedDocumentsBar();
    if (docs.length > 0) {
      showToast(`Linked patient with ${docs.length} uploaded PDF/image document(s).`);
    } else {
      showToast('Patient linked. You can attach a PDF/image or ask about their records.');
    }
  } catch (err) {
    console.warn('Failed to load patient documents:', err);
  }
}

function renderAttachedDocumentsBar() {
  const bar = document.getElementById('ai-attached-docs-bar');
  if (!bar) return;
  if (!attachedAiDocuments.length) {
    bar.innerHTML = '';
    bar.classList.add('hidden');
    return;
  }
  bar.classList.remove('hidden');
  bar.innerHTML = attachedAiDocuments.map(d => {
    const icon = (d.file_ext || '').toLowerCase() === '.pdf' ? '📄' : '🖼️';
    const codesCnt = Array.isArray(d.detected_codes) ? d.detected_codes.length : (d.detected_codes_count || 0);
    return `
      <span class="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-sky-50 border border-sky-200 text-sky-900 font-medium">
        <span>${icon}</span>
        <span class="max-w-[160px] truncate">${escapeHtml(d.filename)}</span>
        <span class="text-[10px] text-sky-700 font-mono">(${escapeHtml(d.extraction_method || 'OCR')}${codesCnt ? ` • ${codesCnt} codes` : ''})</span>
        <button type="button" onclick="detachAiDocument('${escapeJsString(d.id)}')" class="text-slate-400 hover:text-rose-600 font-bold ml-0.5" title="Detach file">✕</button>
      </span>
    `;
  }).join('');
}

function detachAiDocument(docId) {
  attachedAiDocuments = attachedAiDocuments.filter(d => d.id !== docId);
  renderAttachedDocumentsBar();
}

async function handleChatFileUpload(inputEl) {
  const file = inputEl && inputEl.files && inputEl.files[0];
  if (!file) return;
  const btn = document.getElementById('btn-chat-upload');
  if (btn) btn.disabled = true;

  try {
    const formData = new FormData();
    formData.append('file', file);
    if (selectedAiPatientId) {
      formData.append('patient_id', selectedAiPatientId);
    }
    const token = typeof getStoredToken === 'function' ? getStoredToken() : null;
    const csrf = typeof getCsrfToken === 'function' ? getCsrfToken() : '';
    const res = await fetch(`${window.API_BASE || ''}/api/v1/ai-assistant/upload-document`, {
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
      throw new Error(err.detail || `Upload failed (${res.status})`);
    }
    const data = await res.json();
    if (data.document) {
      attachedAiDocuments = attachedAiDocuments.filter(d => d.id !== data.document.id);
      attachedAiDocuments.push(data.document);
      renderAttachedDocumentsBar();
      const codesCount = (data.document.detected_codes || []).length;
      showToast(`Read "${data.document.filename}" (${data.document.extraction_method}, ${codesCount} matched DB code(s)).`);
      const chatInput = document.getElementById('chat-input-field');
      if (chatInput && !chatInput.value.trim()) {
        chatInput.value = `Read the uploaded file "${data.document.filename}" and map its findings to NAMASTE and ICD-11 TM2.`;
        chatInput.focus();
      }
    }
  } catch (err) {
    console.error('Upload error:', err);
    showToast(err.message || 'Could not read uploaded PDF/image.', 'error');
  } finally {
    if (inputEl) inputEl.value = '';
    if (btn) btn.disabled = false;
  }
}

async function openAiWithPatientDocument(patientId, patientName, docObj) {
  if (typeof closeModal === 'function') closeModal('modal-patient-detail');
  if (typeof switchUserView === 'function') await switchUserView('ai-assistant');
  selectedAiPatientId = patientId || '';
  const sel = document.getElementById('ai-patient-context-select');
  if (sel && selectedAiPatientId) {
    if (!Array.from(sel.options).some(o => o.value === selectedAiPatientId)) {
      const opt = document.createElement('option');
      opt.value = selectedAiPatientId;
      opt.textContent = patientName || selectedAiPatientId;
      sel.appendChild(opt);
    }
    sel.value = selectedAiPatientId;
  }
  if (docObj && docObj.id) {
    attachedAiDocuments = attachedAiDocuments.filter(d => d.id !== docObj.id);
    attachedAiDocuments.push(docObj);
  }
  renderAttachedDocumentsBar();
  const prompt = docObj && docObj.filename
    ? `Analyze the uploaded report "${docObj.filename}" for patient ${patientName || patientId}, summarize key clinical findings, and map them to NAMASTE & ICD-11 TM2 codes.`
    : `Summarize uploaded reports and clinical records for patient ${patientName || patientId}.`;
  await submitAiQueryDirectly(prompt, 'main', {
    patient_id: selectedAiPatientId || undefined,
    document_ids: attachedAiDocuments.map(d => d.id),
  });
}

function renderAiHomePromptChips() {
  const box = document.getElementById('ai-home-suggested-chips');
  if (!box) return;
  box.innerHTML = '';
  DEFAULT_HOME_PROMPTS.forEach(q => {
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.className = 'px-3.5 py-2 rounded-2xl text-xs font-medium bg-white border border-slate-200 text-slate-700 hover:border-sky-400 hover:bg-sky-50 hover:text-sky-800 transition-all shadow-2xs text-left';
    btn.innerText = q;
    btn.onclick = () => submitAiQueryDirectly(q, 'main');
    box.appendChild(btn);
  });
}

// 1. Load Chat Sessions for authenticated user
async function loadChatSessions() {
  const listEl = document.getElementById('chat-sessions-list');
  if (!listEl) return;

  try {
    const sessions = await apiGet('/api/v1/ai-assistant/sessions');
    listEl.innerHTML = '';

    if (!sessions || sessions.length === 0) {
      listEl.innerHTML = `
        <div class="p-4 text-center text-xs text-slate-400 italic">
          No previous conversations.<br>Click "+ New Chat" or ask a question.
        </div>
      `;
      return;
    }

    sessions.forEach(s => {
      const isActive = s.id === currentChatSessionId;
      const item = document.createElement('div');
      item.className = `p-3 rounded-xl cursor-pointer flex items-center justify-between group transition-all text-xs border ${
        isActive
          ? 'bg-sky-50 border-sky-200 text-sky-900 font-semibold'
          : 'bg-white border-slate-200 hover:bg-slate-50 text-slate-700'
      }`;

      const timeStr = formatChatTime(s.updated_at);
      item.innerHTML = `
        <div class="truncate flex-1 pr-2" onclick="selectChatSession('${s.id}')">
          <div class="truncate font-medium">${escapeHtml(s.title)}</div>
          <div class="text-[10px] text-slate-400 mt-0.5">${timeStr} • ${s.message_count} msgs</div>
        </div>
        <div class="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-opacity">
          <button type="button" onclick="renameChatSession('${s.id}', '${escapeJsString(s.title)}', event)" title="Rename conversation" class="p-1 text-slate-400 hover:text-sky-600">
            ✏️
          </button>
          <button type="button" onclick="deleteChatSession('${s.id}', event)" title="Delete conversation" class="p-1 text-slate-400 hover:text-rose-600">
            🗑️
          </button>
        </div>
      `;
      listEl.appendChild(item);
    });
  } catch (err) {
    console.error('Failed to load chat sessions:', err);
    listEl.innerHTML = `<div class="p-4 text-xs text-rose-500">Failed to load conversation history.</div>`;
  }
}

// 2. Start / Clear Conversation Session
async function handleNewChatSession() {
  stopAiSpeech();
  try {
    const newSession = await apiPost('/api/v1/ai-assistant/sessions', {
      title: `Consultation ${new Date().toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })}`,
    });
    currentChatSessionId = newSession.id;
    showAiWelcomeHome();
    await loadChatSessions();
    showToast('Started a new AI conversation.');
  } catch (err) {
    console.error(err);
    showToast('Could not start new chat session.', 'error');
  }
}

function clearCurrentChatDisplay() {
  stopAiSpeech();
  currentChatSessionId = null;
  showAiWelcomeHome();
  const floatThread = document.getElementById('floating-ai-thread');
  if (floatThread) {
    floatThread.innerHTML = `
      <div class="p-4 text-center text-xs text-slate-500">
        Ask any question about NAMASTE, ICD-11 TM2, FHIR R4, or navigating AYUSHBridge.
      </div>
    `;
  }
  loadChatSessions();
}

function showAiWelcomeHome() {
  const home = document.getElementById('ai-home-welcome');
  const thread = document.getElementById('chat-messages-thread');
  if (home) home.classList.remove('hidden');
  if (thread) {
    thread.innerHTML = '';
    thread.classList.add('hidden');
  }
}

function showAiChatThread() {
  const home = document.getElementById('ai-home-welcome');
  const thread = document.getElementById('chat-messages-thread');
  if (home) home.classList.add('hidden');
  if (thread) thread.classList.remove('hidden');
}

// 3. Switch active session and load history
async function selectChatSession(sessionId) {
  currentChatSessionId = sessionId;
  await loadChatSessions();

  const thread = document.getElementById('chat-messages-thread');
  if (!thread) return;
  showAiChatThread();
  thread.innerHTML = `<div class="text-center py-8 text-xs text-slate-400">Loading conversation history...</div>`;

  try {
    const history = await apiGet(`/api/v1/ai-assistant/history/${sessionId}`);
    thread.innerHTML = '';

    if (!history || history.length === 0) {
      showAiWelcomeHome();
      return;
    }

    history.forEach(item => {
      renderUserMessage(item.question, 'main');
      const cards = Array.isArray(item.suggested_codes) && item.suggested_codes.length > 0
        ? item.suggested_codes
        : [];
      renderBotResponse({
        answer: item.response,
        chat_log_id: item.id,
        session_id: item.session_id,
        suggested_codes: cards,
        grounding_source: 'Saved Conversation History',
        retrieved_concepts_count: cards.length || (item.retrieved_concepts || []).length,
        response_time_ms: item.response_time_ms,
        status: item.response_status,
      }, 'main');
    });

    thread.scrollTop = thread.scrollHeight;
  } catch (err) {
    console.error('Failed to load session history:', err);
    thread.innerHTML = `<div class="p-4 text-xs text-rose-500">Could not retrieve messages for this session.</div>`;
  }
}

// 4. Rename & Delete Chat Session
async function renameChatSession(sessionId, oldTitle, event) {
  if (event) event.stopPropagation();
  const nextTitle = prompt('Rename conversation:', oldTitle || 'Clinical Inquiry');
  if (!nextTitle || !nextTitle.trim()) return;

  try {
    const token = typeof getStoredToken === 'function' ? getStoredToken() : null;
    const csrf = typeof getCsrfToken === 'function' ? getCsrfToken() : '';
    const res = await fetch(`${window.API_BASE || ''}/api/v1/ai-assistant/sessions/${sessionId}`, {
      method: 'PATCH',
      credentials: 'same-origin',
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(csrf ? { 'X-CSRF-Token': csrf } : {}),
      },
      body: JSON.stringify({ title: nextTitle.trim() }),
    });
    if (!res.ok) {
      const err = await res.json().catch(() => ({}));
      throw new Error(err.detail || 'Could not rename conversation.');
    }
    await loadChatSessions();
    showToast('Conversation renamed.');
  } catch (err) {
    showToast(err.message || 'Rename failed.', 'error');
  }
}

async function deleteChatSession(sessionId, event) {
  if (event) event.stopPropagation();
  if (!confirm('Permanently delete this conversation history?')) return;

  try {
    await apiDelete(`/api/v1/ai-assistant/history/${sessionId}`);
    if (currentChatSessionId === sessionId) {
      currentChatSessionId = null;
      showAiWelcomeHome();
    }
    await loadChatSessions();
    showToast('Conversation deleted.');
  } catch (err) {
    console.error('Delete error:', err);
    showToast('Failed to delete conversation.', 'error');
  }
}

// 5. Fullscreen & Floating Assistant Controls
function toggleAiFullscreen() {
  const sec = document.getElementById('view-ai-assistant');
  const btn = document.getElementById('btn-ai-fullscreen');
  if (!sec) return;
  isAiFullscreen = !isAiFullscreen;
  sec.classList.toggle('ai-fullscreen-active', isAiFullscreen);
  if (btn) {
    btn.innerText = isAiFullscreen ? 'Exit Fullscreen' : 'Fullscreen ⛶';
  }
}

function toggleFloatingAiWidget(forceOpen = null) {
  const drawer = document.getElementById('floating-ai-widget');
  const badge = document.getElementById('floating-ai-context-badge');
  if (!drawer) return;

  isFloatingAiOpen = forceOpen !== null ? forceOpen : !isFloatingAiOpen;
  drawer.classList.toggle('hidden', !isFloatingAiOpen);

  if (isFloatingAiOpen && badge && typeof currentUserView !== 'undefined') {
    badge.innerText = `Context: ${currentUserView}`;
  }
  if (isFloatingAiOpen) {
    const inp = document.getElementById('floating-ai-input');
    if (inp) setTimeout(() => inp.focus(), 80);
  }
}

function expandFloatingToFullView() {
  toggleFloatingAiWidget(false);
  if (typeof switchUserView === 'function') {
    switchUserView('ai-assistant');
  }
}

// 6. Send & Stream Messages (Main + Floating)
function sendChatMessage() {
  const input = document.getElementById('chat-input-field');
  if (!input) return;
  const query = input.value.trim();
  if (!query) return;
  input.value = '';
  submitAiQueryDirectly(query, 'main');
}

function sendFloatingChatMessage() {
  const input = document.getElementById('floating-ai-input');
  if (!input) return;
  const query = input.value.trim();
  if (!query) return;
  input.value = '';
  submitAiQueryDirectly(query, 'floating');
}

async function submitAiQueryDirectly(query, target = 'main', extraOptions = {}) {
  if (isChatSubmitting || !query) return;
  isChatSubmitting = true;
  lastUserPromptText = query;
  lastSubmittedTarget = target;
  lastPromptContext = extraOptions;

  const isFloating = target === 'floating';
  const sendBtn = document.getElementById(isFloating ? 'btn-floating-ai-send' : 'btn-chat-send');
  if (sendBtn) sendBtn.disabled = true;

  if (!isFloating) {
    showAiChatThread();
  }

  const thread = document.getElementById(isFloating ? 'floating-ai-thread' : 'chat-messages-thread');
  if (!thread) {
    isChatSubmitting = false;
    return;
  }

  renderUserMessage(query, target);
  thread.scrollTop = thread.scrollHeight;

  // Create streaming AI bubble container
  const streamBubbleId = `ai-stream-${Date.now()}`;
  const streamDiv = document.createElement('div');
  streamDiv.id = streamBubbleId;
  streamDiv.className = 'flex gap-2.5 items-start animate-fade-in';
  streamDiv.innerHTML = `
    <div class="w-8 h-8 rounded-xl bg-gradient-to-br from-sky-600 to-teal-500 text-white flex items-center justify-center font-bold text-xs flex-shrink-0 shadow-xs">✦</div>
    <div class="chat-bubble-ai flex-1 max-w-2xl text-xs space-y-2.5">
      <div id="${streamBubbleId}-typing" class="flex items-center gap-2 text-slate-500">
        <span class="typing-dot"></span><span class="typing-dot"></span><span class="typing-dot"></span>
        <span class="ml-1">Analyzing NAMASTE & ICD-11 TM2 registry...</span>
      </div>
      <div id="${streamBubbleId}-body" class="md-prose leading-relaxed hidden"></div>
      <div id="${streamBubbleId}-footer"></div>
    </div>
  `;
  thread.appendChild(streamDiv);
  thread.scrollTop = thread.scrollHeight;

  const learningEl = document.getElementById('ai-learning-mode-toggle');
  const webEl = document.getElementById('ai-web-enrichment-toggle');
  const docIds = Array.isArray(extraOptions && extraOptions.document_ids)
    ? extraOptions.document_ids
    : attachedAiDocuments.map(d => d.id);
  const payload = {
    message: query,
    session_id: currentChatSessionId || undefined,
    current_view: typeof currentUserView !== 'undefined' ? currentUserView : 'dashboard',
    learning_mode: !!(learningEl && learningEl.checked),
    include_web_info: webEl ? !!webEl.checked : true,
    patient_id: (extraOptions && extraOptions.patient_id) || selectedAiPatientId || undefined,
    document_ids: docIds.length > 0 ? docIds : undefined,
    ...(extraOptions || {}),
  };

  const controller = new AbortController();
  const timeoutHandle = setTimeout(() => controller.abort(), 35000);

  try {
    const token = typeof getStoredToken === 'function' ? getStoredToken() : null;
    const csrf = typeof getCsrfToken === 'function' ? getCsrfToken() : '';
    const response = await fetch(`${window.API_BASE || ''}/api/v1/ai-assistant/stream`, {
      method: 'POST',
      credentials: 'same-origin',
      signal: controller.signal,
      headers: {
        'Content-Type': 'application/json',
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...(csrf ? { 'X-CSRF-Token': csrf } : {}),
      },
      body: JSON.stringify(payload),
    });

    if (response.status === 401) {
      if (typeof clearSession === 'function') clearSession();
      window.location.replace(`/login?next=${encodeURIComponent(window.location.pathname || '/chatbot')}`);
      return;
    }

    if (!response.ok || !response.body) {
      const errData = await response.json().catch(() => ({}));
      throw new Error(errData.detail || `Assistant request failed (${response.status})`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder();
    let buffer = '';
    let accumulatedText = '';
    let finalMeta = null;

    const typingEl = document.getElementById(`${streamBubbleId}-typing`);
    const bodyEl = document.getElementById(`${streamBubbleId}-body`);

    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });

      const parts = buffer.split(/\r?\n\r?\n/);
      buffer = parts.pop() || '';

      for (const part of parts) {
        const line = part.trim();
        if (!line.startsWith('data:')) continue;
        const jsonStr = line.slice(5).trim();
        if (!jsonStr) continue;
        let evt;
        try {
          evt = JSON.parse(jsonStr);
        } catch (e) {
          continue;
        }

        if (evt.type === 'chunk' && evt.text) {
          if (typingEl) typingEl.classList.add('hidden');
          if (bodyEl) {
            bodyEl.classList.remove('hidden');
            accumulatedText += evt.text;
            bodyEl.innerHTML = formatMarkdownText(accumulatedText);
          }
          thread.scrollTop = thread.scrollHeight;
        } else if (evt.type === 'done') {
          finalMeta = evt;
        }
      }
    }

    if (finalMeta) {
      if (finalMeta.session_id) currentChatSessionId = finalMeta.session_id;
      if (typingEl) typingEl.remove();
      if (bodyEl) {
        bodyEl.classList.remove('hidden');
        bodyEl.innerHTML = formatMarkdownText(finalMeta.answer || accumulatedText);
      }
      const footerEl = document.getElementById(`${streamBubbleId}-footer`);
      if (footerEl) {
        footerEl.innerHTML = buildBotResponseFooterHtml(finalMeta);
        attachFooterActionHandlers(footerEl, finalMeta.answer || accumulatedText);
      }
      if (isVoiceAssistantEnabled && voiceAutoSpeak) {
        speakAiResponseText(finalMeta.answer || accumulatedText);
      } else if (lastInputWasVoice) {
        speakAiResponseText(finalMeta.answer || accumulatedText);
      }
      lastInputWasVoice = false;
      await loadChatSessions();
      if (typeof loadContextualRecommendations === 'function') {
        loadContextualRecommendations(typeof currentUserView !== 'undefined' ? currentUserView : 'dashboard');
      }
    } else if (!accumulatedText) {
      throw new Error('No response received from AI Assistant.');
    }
  } catch (err) {
    lastInputWasVoice = false;
    console.error('Streaming chat error:', err);
    const errMsg = err && err.name === 'AbortError'
      ? 'AI request timed out. Please try again.'
      : (err.message || 'Temporary error communicating with assistant.');
    const el = document.getElementById(streamBubbleId);
    if (el) {
      el.innerHTML = `
        <div class="w-8 h-8 rounded-xl bg-rose-600 text-white flex items-center justify-center font-bold text-xs flex-shrink-0">!</div>
        <div class="chat-bubble-ai border-rose-200 bg-rose-50 text-rose-800 text-xs space-y-2">
          <div class="font-bold">Unable to complete AI request</div>
          <div>${escapeHtml(errMsg)}</div>
          <button type="button" onclick="regenerateLastAiResponse()" class="px-3 py-1 rounded-lg bg-white border border-rose-200 text-rose-700 font-semibold hover:bg-rose-100">Retry</button>
        </div>
      `;
    }
    showToast(errMsg, 'error');
  } finally {
    clearTimeout(timeoutHandle);
    isChatSubmitting = false;
    if (sendBtn) sendBtn.disabled = false;
    thread.scrollTop = thread.scrollHeight;
  }
}

async function regenerateLastAiResponse() {
  if (!lastUserPromptText || isChatSubmitting) return;
  await submitAiQueryDirectly(lastUserPromptText, lastSubmittedTarget, {
    ...(lastPromptContext || {}),
    regenerate: true,
  });
}

// 7. Render User & Bot Message Bubbles
function renderUserMessage(text, target = 'main') {
  const thread = document.getElementById(target === 'floating' ? 'floating-ai-thread' : 'chat-messages-thread');
  if (!thread) return;

  const div = document.createElement('div');
  div.className = 'flex gap-2.5 items-start justify-end animate-fade-in';
  div.innerHTML = `
    <div class="chat-bubble-user max-w-xl text-xs">
      <p class="whitespace-pre-wrap">${escapeHtml(text)}</p>
    </div>
    <div class="w-8 h-8 rounded-xl bg-slate-200 text-slate-700 flex items-center justify-center font-bold text-xs flex-shrink-0">You</div>
  `;
  thread.appendChild(div);
}

function buildBotResponseFooterHtml(data) {
  let conceptsHtml = '';
  if (data.suggested_codes && data.suggested_codes.length > 0) {
    conceptsHtml = `
      <div class="pt-2.5 border-t border-slate-100 space-y-2">
        <span class="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Grounded Concept Alignments (${data.retrieved_concepts_count || data.suggested_codes.length})</span>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
          ${data.suggested_codes.map(c => `
            <div class="p-2.5 rounded-xl bg-slate-50 border border-slate-200 text-[11px] space-y-1">
              <div class="flex items-center justify-between gap-1">
                <span class="font-mono font-bold text-sky-700">${escapeHtml(c.namaste_code)}</span>
                <div class="flex items-center gap-1">
                  ${c.verification_status ? `<span class="text-[9px] font-bold px-1.5 py-0.5 rounded-full bg-emerald-50 text-emerald-700 border border-emerald-200">${escapeHtml(String(c.verification_status).toUpperCase())}</span>` : ''}
                  <span class="text-[9px] font-bold px-1.5 py-0.5 rounded bg-sky-100 text-sky-700">${escapeHtml(c.system)}</span>
                </div>
              </div>
              <div class="font-semibold text-slate-800 truncate">${escapeHtml(c.namaste_display)}</div>
              <div class="text-[10px] text-teal-700 font-medium">TM2: ${escapeHtml(c.tm2_code)} (${escapeHtml(c.tm2_display)})</div>
              ${c.biomedical && c.biomedical !== 'None' ? `<div class="text-[10px] text-slate-500 truncate">MMS: ${escapeHtml(c.biomedical)}</div>` : ''}
              ${c.match_strategy || c.provenance ? `<div class="text-[9px] text-slate-400 font-mono truncate">${escapeHtml(c.match_strategy || 'fts5')} • ${escapeHtml(c.provenance || 'AYUSH-WHO')}</div>` : ''}
            </div>
          `).join('')}
        </div>
      </div>
    `;
  }

  let navHtml = '';
  if (data.navigation_actions && data.navigation_actions.length > 0) {
    navHtml = `
      <div class="flex flex-wrap items-center gap-1.5 pt-2">
        <span class="text-[10px] font-bold uppercase text-slate-400 mr-1">Go to:</span>
        ${data.navigation_actions.map(nav => `
          <button type="button" onclick="navigateFromAiAssistant('${escapeJsString(nav.view)}')" class="px-2.5 py-1 rounded-full text-[11px] font-semibold bg-teal-50 text-teal-800 border border-teal-200 hover:bg-teal-100 transition-colors">
            ${escapeHtml(nav.label)}
          </button>
        `).join('')}
      </div>
    `;
  }

  let docsHtml = '';
  if (data.analyzed_documents && data.analyzed_documents.length > 0) {
    docsHtml = `
      <div class="pt-2 flex flex-wrap items-center gap-1.5 text-[10px]">
        <span class="font-bold uppercase tracking-wider text-slate-400">Read Files:</span>
        ${data.analyzed_documents.map(d => `
          <span class="px-2 py-0.5 rounded-full bg-indigo-50 text-indigo-800 border border-indigo-200 font-medium">
            📎 ${escapeHtml(d.filename)} (${escapeHtml(d.extraction_method || 'OCR')})
          </span>
        `).join('')}
      </div>
    `;
  }

  let webHtml = '';
  if (data.web_sources && data.web_sources.length > 0) {
    webHtml = `
      <div class="pt-2.5 border-t border-slate-100 space-y-1.5">
        <span class="text-[10px] font-bold uppercase tracking-wider text-slate-400 block">Supplemental Internet Sources</span>
        <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
          ${data.web_sources.map(w => `
            <a href="${escapeHtml(w.url)}" target="_blank" rel="noopener noreferrer" class="block p-2 rounded-xl bg-sky-50/60 border border-sky-100 hover:border-sky-300 text-[11px] transition-colors">
              <div class="font-semibold text-sky-900 truncate">${escapeHtml(w.title)} ↗</div>
              <div class="text-[10px] text-slate-500 truncate">${escapeHtml(w.source || 'Web Reference')}</div>
            </a>
          `).join('')}
        </div>
      </div>
    `;
  }

  const logIdAttr = data.chat_log_id ? data.chat_log_id : 'null';
  const sessAttr = escapeJsString(data.session_id || currentChatSessionId || 'default');
  const tokenStr = data.token_usage && data.token_usage.total_tokens ? ` • ${data.token_usage.total_tokens} tokens` : '';

  return `
    ${docsHtml}
    ${conceptsHtml}
    ${webHtml}
    ${navHtml}
    <div class="pt-2 flex flex-wrap items-center justify-between gap-2 text-[10px] text-slate-400 font-mono border-t border-slate-100 mt-2">
      <span class="flex items-center gap-1 text-emerald-700 font-medium">
        <span>✓</span>
        <span>${escapeHtml(data.grounding_source || 'AYUSH Grounded DB')}</span>
        ${data.response_time_ms ? `<span class="text-slate-400">(${data.response_time_ms}ms${tokenStr})</span>` : ''}
      </span>
      <div class="flex items-center gap-1 font-sans">
        <button type="button" data-ai-action="listen" title="Listen / Stop" class="px-2 py-0.5 rounded hover:bg-sky-50 hover:text-sky-700 text-slate-500 transition-colors">🔊 Listen</button>
        <button type="button" onclick="submitAiFeedbackAction(this, '${sessAttr}', ${logIdAttr}, 'helpful')" title="Helpful" class="px-2 py-0.5 rounded hover:bg-emerald-50 hover:text-emerald-700 text-slate-500 transition-colors">👍 Helpful</button>
        <button type="button" onclick="submitAiFeedbackAction(this, '${sessAttr}', ${logIdAttr}, 'not_helpful')" title="Not Helpful" class="px-2 py-0.5 rounded hover:bg-rose-50 hover:text-rose-700 text-slate-500 transition-colors">👎</button>
        <button type="button" onclick="regenerateLastAiResponse()" title="Regenerate" class="px-2 py-0.5 rounded hover:bg-slate-100 text-slate-500 hover:text-sky-700 transition-colors">↻ Regenerate</button>
        <button type="button" data-ai-action="copy" class="px-2 py-0.5 rounded hover:bg-slate-100 text-slate-500 hover:text-sky-700 transition-colors">Copy</button>
      </div>
    </div>
    ${data.disclaimer ? `<div class="text-[10px] text-slate-400 italic pt-1">${escapeHtml(data.disclaimer)}</div>` : ''}
  `;
}

function attachFooterActionHandlers(container, answerText) {
  if (!container) return;
  const listenBtn = container.querySelector('[data-ai-action="listen"]');
  if (listenBtn) {
    listenBtn.onclick = () => toggleSpeakBubble(listenBtn, answerText);
  }
  const copyBtn = container.querySelector('[data-ai-action="copy"]');
  if (copyBtn) {
    copyBtn.onclick = () => copyToClipboard(copyBtn, answerText);
  }
}

function renderBotResponse(data, target = 'main') {
  const thread = document.getElementById(target === 'floating' ? 'floating-ai-thread' : 'chat-messages-thread');
  if (!thread) return;

  const div = document.createElement('div');
  div.className = 'flex gap-2.5 items-start animate-fade-in';
  div.innerHTML = `
    <div class="w-8 h-8 rounded-xl bg-gradient-to-br from-sky-600 to-teal-500 text-white flex items-center justify-center font-bold text-xs flex-shrink-0 shadow-xs">✦</div>
    <div class="chat-bubble-ai flex-1 max-w-2xl text-xs space-y-2.5">
      <div class="md-prose leading-relaxed">${formatMarkdownText(data.answer)}</div>
      ${buildBotResponseFooterHtml(data)}
    </div>
  `;
  attachFooterActionHandlers(div, data.answer || '');
  thread.appendChild(div);
}

function navigateFromAiAssistant(viewId) {
  stopAiSpeech();
  if (isFloatingAiOpen) toggleFloatingAiWidget(false);
  if (isAiFullscreen) toggleAiFullscreen();
  if (typeof switchUserView === 'function') {
    switchUserView(viewId);
  }
}

async function submitAiFeedbackAction(btn, sessionId, chatLogId, rating) {
  try {
    await apiPost('/api/v1/ai-assistant/feedback', {
      session_id: sessionId || 'default',
      chat_log_id: chatLogId,
      rating: rating,
    });
    btn.classList.add(rating === 'helpful' ? 'text-emerald-700' : 'text-rose-700', 'font-bold');
    showToast(rating === 'helpful' ? 'Thank you for your feedback!' : 'Feedback recorded — we will improve this response.');
  } catch (err) {
    showToast(err.message || 'Could not submit feedback.', 'error');
  }
}

// 8. Mapping Explanation & Contextual Helpers
function explainMappingWithAi(mappingObj) {
  if (typeof switchUserView === 'function') {
    switchUserView('ai-assistant');
  }
  const prompt = `Explain the terminology mapping for ${mappingObj.source_display} (${mappingObj.source_code}) to WHO ICD-11 TM2 ${mappingObj.target_code} (${mappingObj.target_display}).`;
  submitAiQueryDirectly(prompt, 'main', {
    context_code: mappingObj.source_code,
    context_mapping: mappingObj,
  });
}

function askAiTutorPreset(promptText, learningMode = true) {
  const learningToggle = document.getElementById('ai-learning-mode-toggle');
  if (learningToggle) learningToggle.checked = !!learningMode;
  if (typeof switchUserView === 'function') {
    switchUserView('ai-assistant');
  }
  submitAiQueryDirectly(promptText, 'main', { learning_mode: !!learningMode });
}

// 9. Voice Assistant (Speech-to-Text + Text-to-Speech via Web Speech API)
function applyVoiceAssistantUiState() {
  const modeBtn = document.getElementById('btn-voice-mode-toggle');
  const modeLabel = document.getElementById('voice-mode-label');
  const voiceBar = document.getElementById('ai-voice-assistant-bar');
  const floatBtn = document.getElementById('btn-floating-voice-mode');
  const autoSendEl = document.getElementById('voice-auto-send-toggle');
  const autoSpeakEl = document.getElementById('voice-auto-speak-toggle');
  const langEl = document.getElementById('voice-lang-select');

  if (autoSendEl) autoSendEl.checked = voiceAutoSend;
  if (autoSpeakEl) autoSpeakEl.checked = voiceAutoSpeak;
  if (langEl) langEl.value = voiceLanguage;

  if (modeLabel) modeLabel.innerText = isVoiceAssistantEnabled ? 'Voice Mode: ON' : 'Voice Mode: OFF';
  if (modeBtn) {
    modeBtn.className = isVoiceAssistantEnabled
      ? 'text-xs font-bold px-2.5 py-1 rounded-lg border border-sky-400 bg-sky-50 text-sky-800 transition-colors flex items-center gap-1'
      : 'text-xs font-semibold px-2.5 py-1 rounded-lg border border-slate-200 bg-white text-slate-600 hover:border-sky-400 hover:text-sky-700 transition-colors flex items-center gap-1';
  }
  if (voiceBar) {
    voiceBar.classList.toggle('hidden', !isVoiceAssistantEnabled);
  }
  if (floatBtn) {
    floatBtn.innerText = isVoiceAssistantEnabled ? '🔊 Voice: ON' : '🔇 Voice';
    floatBtn.className = isVoiceAssistantEnabled
      ? 'px-2 py-1 rounded-lg bg-emerald-500/30 hover:bg-emerald-500/40 text-[11px] font-bold text-white'
      : 'px-2 py-1 rounded-lg bg-white/15 hover:bg-white/25 text-[11px] font-semibold';
  }
}

function toggleVoiceAssistantMode() {
  isVoiceAssistantEnabled = !isVoiceAssistantEnabled;
  localStorage.setItem('ayush_voice_mode', isVoiceAssistantEnabled ? '1' : '0');
  if (!isVoiceAssistantEnabled) {
    stopAiSpeech();
    if (activeSpeechRecognizer) {
      activeSpeechRecognizer.stop();
    }
  }
  applyVoiceAssistantUiState();
  showToast(
    isVoiceAssistantEnabled
      ? 'Voice Assistant enabled: speak into 🎤 for hands-free queries & spoken responses.'
      : 'Voice Assistant turned off.',
    'info'
  );
}

function syncVoiceAssistantSettings() {
  const autoSendEl = document.getElementById('voice-auto-send-toggle');
  const autoSpeakEl = document.getElementById('voice-auto-speak-toggle');
  const langEl = document.getElementById('voice-lang-select');

  if (autoSendEl) voiceAutoSend = !!autoSendEl.checked;
  if (autoSpeakEl) voiceAutoSpeak = !!autoSpeakEl.checked;
  if (langEl && langEl.value) voiceLanguage = langEl.value;

  localStorage.setItem('ayush_voice_autosend', voiceAutoSend ? '1' : '0');
  localStorage.setItem('ayush_voice_autospeak', voiceAutoSpeak ? '1' : '0');
  localStorage.setItem('ayush_voice_lang', voiceLanguage);
}

function setVoiceStatus(text, state = 'idle') {
  const statusEl = document.getElementById('voice-status-text');
  const dotEl = document.getElementById('voice-status-dot');
  if (statusEl) statusEl.innerText = text;
  if (dotEl) {
    if (state === 'listening') {
      dotEl.className = 'w-2.5 h-2.5 rounded-full bg-rose-500 animate-ping';
    } else if (state === 'speaking') {
      dotEl.className = 'w-2.5 h-2.5 rounded-full bg-emerald-500 animate-pulse';
    } else {
      dotEl.className = 'w-2 h-2 rounded-full bg-sky-500';
    }
  }
}

function toSpeakableText(markdown) {
  if (!markdown) return '';
  return String(markdown)
    .replace(/```[\s\S]*?```/g, ' Code snippet omitted. ')
    .replace(/`([^`]+)`/g, '$1')
    .replace(/\|/g, ' ')
    .replace(/^#{1,6}\s+/gm, '')
    .replace(/\*\*(.+?)\*\*/g, '$1')
    .replace(/_(.+?)_/g, '$1')
    .replace(/https?:\/\/\S+/g, '')
    .replace(/[•\-—]{2,}/g, ' ')
    .replace(/\s+/g, ' ')
    .trim();
}

function stopAiSpeech() {
  if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
    window.speechSynthesis.cancel();
  }
  const stopBtn = document.getElementById('btn-ai-stop-speaking');
  if (stopBtn) stopBtn.classList.add('hidden');
  if (activeSpeechButton) {
    activeSpeechButton.innerHTML = '🔊 Listen';
    activeSpeechButton = null;
  }
  setVoiceStatus('Voice Assistant Ready — Click 🎤 to speak', 'idle');
}

function toggleSpeakBubble(btnEl, markdownText) {
  if (!('speechSynthesis' in window)) {
    showToast('Text-to-Speech is not supported in this browser.', 'warning');
    return;
  }
  const isSameActive = activeSpeechButton === btnEl && window.speechSynthesis.speaking;
  if (isSameActive) {
    stopAiSpeech();
    return;
  }
  speakAiResponseText(markdownText, btnEl);
}

function speakAiResponseText(markdownText, btnEl = null) {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) return;
  const cleanText = toSpeakableText(markdownText);
  if (!cleanText) return;

  stopAiSpeech();

  const utterance = new SpeechSynthesisUtterance(cleanText.slice(0, 1800));
  utterance.lang = voiceLanguage || 'en-IN';
  utterance.rate = 1.0;
  utterance.pitch = 1.0;

  const voices = window.speechSynthesis.getVoices ? window.speechSynthesis.getVoices() : [];
  if (voices && voices.length > 0) {
    const langPrefix = (voiceLanguage || 'en-IN').toLowerCase();
    const matched = voices.find(v => (v.lang || '').toLowerCase() === langPrefix)
      || voices.find(v => (v.lang || '').toLowerCase().startsWith(langPrefix.split('-')[0]));
    if (matched) utterance.voice = matched;
  }

  const stopBtn = document.getElementById('btn-ai-stop-speaking');
  utterance.onstart = () => {
    if (stopBtn) stopBtn.classList.remove('hidden');
    if (btnEl) {
      activeSpeechButton = btnEl;
      btnEl.innerHTML = '⏹ Stop';
    }
    setVoiceStatus('Speaking AI response...', 'speaking');
  };
  utterance.onend = () => {
    if (stopBtn) stopBtn.classList.add('hidden');
    if (activeSpeechButton) {
      activeSpeechButton.innerHTML = '🔊 Listen';
      activeSpeechButton = null;
    }
    setVoiceStatus('Voice Assistant Ready — Click 🎤 to speak', 'idle');
  };
  utterance.onerror = () => {
    if (stopBtn) stopBtn.classList.add('hidden');
    if (activeSpeechButton) {
      activeSpeechButton.innerHTML = '🔊 Listen';
      activeSpeechButton = null;
    }
    setVoiceStatus('Voice Assistant Ready — Click 🎤 to speak', 'idle');
  };

  window.speechSynthesis.speak(utterance);
}

function toggleVoiceInput(inputId, btnId, target = null) {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (!SpeechRecognition) {
    showToast('Voice input requires Chrome, Edge, or a Web Speech supported browser.', 'warning');
    return;
  }

  const resolvedTarget = target || (inputId && inputId.includes('floating') ? 'floating' : 'main');
  const btn = document.getElementById(btnId);
  const input = document.getElementById(inputId);
  if (!input) return;

  if (activeSpeechRecognizer) {
    activeSpeechRecognizer.stop();
    activeSpeechRecognizer = null;
    if (btn) btn.classList.remove('text-rose-600', 'border-rose-400', 'bg-rose-50', 'animate-pulse');
    setVoiceStatus('Voice Assistant Ready — Click 🎤 to speak', 'idle');
    return;
  }

  // Stop assistant playback so mic does not capture TTS audio
  stopAiSpeech();

  const recognition = new SpeechRecognition();
  recognition.lang = voiceLanguage || 'en-IN';
  recognition.interimResults = true;
  recognition.maxAlternatives = 1;
  activeSpeechRecognizer = recognition;

  let finalTranscript = '';
  let capturedAnySpeech = false;

  if (btn) btn.classList.add('text-rose-600', 'border-rose-400', 'bg-rose-50', 'animate-pulse');
  setVoiceStatus(`Listening (${recognition.lang})... Speak now`, 'listening');
  showToast('Listening... Speak your AYUSHBridge question.', 'info');

  recognition.onresult = (event) => {
    let interimText = '';
    for (let i = event.resultIndex; i < event.results.length; i++) {
      const piece = event.results[i][0] ? event.results[i][0].transcript : '';
      if (piece) capturedAnySpeech = true;
      if (event.results[i].isFinal) {
        finalTranscript += piece + ' ';
      } else {
        interimText += piece;
      }
    }
    const displayVal = (finalTranscript + interimText).trim();
    if (displayVal) {
      input.value = displayVal;
      input.focus();
    }
  };
  recognition.onerror = (evt) => {
    const errCode = evt && evt.error ? evt.error : 'unknown';
    if (errCode === 'not-allowed' || errCode === 'service-not-allowed') {
      showToast('Microphone access blocked. Allow microphone permission in your browser.', 'warning');
    } else if (errCode === 'no-speech') {
      showToast('No speech detected. Please speak clearly near your microphone.', 'info');
    } else if (errCode === 'audio-capture') {
      showToast('No microphone device found on this system.', 'warning');
    } else if (errCode !== 'aborted') {
      showToast('Could not capture voice input. Check microphone permissions or type your question.', 'warning');
    }
  };
  recognition.onend = () => {
    activeSpeechRecognizer = null;
    if (btn) btn.classList.remove('text-rose-600', 'border-rose-400', 'bg-rose-50', 'animate-pulse');
    setVoiceStatus('Voice Assistant Ready — Click 🎤 to speak', 'idle');

    const spokenText = (finalTranscript || input.value || '').trim();
    if (capturedAnySpeech && spokenText && (voiceAutoSend || !isVoiceAssistantEnabled)) {
      lastInputWasVoice = true;
      input.value = '';
      submitAiQueryDirectly(spokenText, resolvedTarget);
    }
  };

  try {
    recognition.start();
  } catch (startErr) {
    activeSpeechRecognizer = null;
    if (btn) btn.classList.remove('text-rose-600', 'border-rose-400', 'bg-rose-50', 'animate-pulse');
    setVoiceStatus('Voice Assistant Ready — Click 🎤 to speak', 'idle');
    showToast('Voice recognition could not start. Please try again.', 'warning');
  }
}

// 10. Suggested Questions Loader
async function loadSuggestedQuestions() {
  const container = document.getElementById('chat-suggested-questions');
  if (!container) return;

  try {
    const list = await apiGet('/api/v1/ai-assistant/suggested-questions');
    container.innerHTML = '';
    list.forEach(q => {
      const chip = document.createElement('button');
      chip.type = 'button';
      chip.className = 'px-3 py-1 rounded-full text-[11px] font-medium bg-sky-50 border border-sky-100 text-sky-800 hover:bg-sky-100 hover:border-sky-300 transition-all text-left whitespace-nowrap';
      chip.innerText = q.question;
      chip.onclick = () => submitAiQueryDirectly(q.question, 'main');
      container.appendChild(chip);
    });
  } catch (err) {
    console.warn('Failed to load suggested questions:', err);
  }
}

// 11. Safe Rich Markdown Formatter (Tables, Lists, Headings, Code Blocks, Inline)
function formatMarkdownText(text) {
  if (!text) return '';
  const lines = text.replace(/\r\n/g, '\n').split('\n');
  let html = '';
  let inList = null; // 'ul' | 'ol'
  let inCodeBlock = false;
  let codeLines = [];
  let inTable = false;
  let tableRows = [];

  const closeList = () => {
    if (inList) {
      html += `</${inList}>`;
      inList = null;
    }
  };

  const flushTable = () => {
    if (!inTable || tableRows.length === 0) return;
    const headerCells = tableRows[0];
    const bodyRows = tableRows.slice(1).filter(row => !row.every(c => /^[:\-\s]+$/.test(c)));
    html += '<table><thead><tr>' + headerCells.map(c => `<th>${formatInlineMd(c)}</th>`).join('') + '</tr></thead>';
    if (bodyRows.length > 0) {
      html += '<tbody>' + bodyRows.map(r => '<tr>' + r.map(c => `<td>${formatInlineMd(c)}</td>`).join('') + '</tr>').join('') + '</tbody>';
    }
    html += '</table>';
    inTable = false;
    tableRows = [];
  };

  for (const rawLine of lines) {
    const trimmed = rawLine.trim();

    if (trimmed.startsWith('```')) {
      closeList();
      flushTable();
      if (!inCodeBlock) {
        inCodeBlock = true;
        codeLines = [];
      } else {
        html += `<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`;
        inCodeBlock = false;
        codeLines = [];
      }
      continue;
    }

    if (inCodeBlock) {
      codeLines.push(rawLine);
      continue;
    }

    if (trimmed.startsWith('|') && trimmed.endsWith('|')) {
      closeList();
      inTable = true;
      const cells = trimmed.slice(1, -1).split('|').map(c => c.trim());
      tableRows.push(cells);
      continue;
    } else if (inTable) {
      flushTable();
    }

    if (!trimmed) {
      closeList();
      continue;
    }

    if (trimmed.startsWith('### ')) {
      closeList();
      html += `<h4>${formatInlineMd(trimmed.slice(4))}</h4>`;
    } else if (trimmed.startsWith('## ')) {
      closeList();
      html += `<h3>${formatInlineMd(trimmed.slice(3))}</h3>`;
    } else if (trimmed.startsWith('# ')) {
      closeList();
      html += `<h2>${formatInlineMd(trimmed.slice(2))}</h2>`;
    } else if (/^([-*•])\s+/.test(trimmed)) {
      if (inList !== 'ul') {
        closeList();
        inList = 'ul';
        html += '<ul>';
      }
      html += `<li>${formatInlineMd(trimmed.replace(/^([-*•])\s+/, ''))}</li>`;
    } else if (/^\d+\.\s+/.test(trimmed)) {
      if (inList !== 'ol') {
        closeList();
        inList = 'ol';
        html += '<ol>';
      }
      html += `<li>${formatInlineMd(trimmed.replace(/^\d+\.\s+/, ''))}</li>`;
    } else {
      closeList();
      html += `<p>${formatInlineMd(trimmed)}</p>`;
    }
  }

  closeList();
  flushTable();
  if (inCodeBlock && codeLines.length > 0) {
    html += `<pre><code>${escapeHtml(codeLines.join('\n'))}</code></pre>`;
  }
  return html;
}

function formatInlineMd(text) {
  let s = escapeHtml(text || '');
  s = s.replace(/`([^`]+)`/g, '<code class="px-1.5 py-0.5 rounded bg-slate-100 text-sky-700 font-mono text-[11px]">$1</code>');
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener noreferrer" class="text-sky-700 underline hover:text-sky-900">$1</a>');
  s = s.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/_(.+?)_/g, '<em>$1</em>');
  return s;
}

function formatChatTime(isoString) {
  if (!isoString) return '';
  const d = new Date(isoString);
  return d.toLocaleDateString([], { month: 'short', day: 'numeric' });
}

function escapeJsString(str) {
  if (!str) return '';
  return String(str)
    .replace(/\\/g, '\\\\')
    .replace(/'/g, "\\'")
    .replace(/`/g, '\\`')
    .replace(/\$/g, '\\$');
}

function copyToClipboard(btn, text) {
  const markCopied = () => {
    const orig = btn.innerHTML;
    btn.innerHTML = `<span class="text-emerald-600 font-bold">✓ Copied</span>`;
    setTimeout(() => { btn.innerHTML = orig; }, 1600);
  };
  const fallbackCopy = () => {
    const ta = document.createElement('textarea');
    ta.value = text || '';
    ta.setAttribute('readonly', '');
    ta.style.position = 'fixed';
    ta.style.opacity = '0';
    document.body.appendChild(ta);
    ta.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    document.body.removeChild(ta);
    if (ok) markCopied();
  };

  if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
    navigator.clipboard.writeText(text || '').then(markCopied).catch(fallbackCopy);
  } else {
    fallbackCopy();
  }
}
