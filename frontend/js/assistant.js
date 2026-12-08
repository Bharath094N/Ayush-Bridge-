// frontend/js/assistant.js - Truly Grounded AI Assistant Chat Handler

async function sendAppChatMessage() {
  const input = document.getElementById('ai-chat-input');
  const thread = document.getElementById('ai-chat-thread');
  const query = input.value.trim();
  if (!query) return;

  // Render User Message Bubble
  const userDiv = document.createElement('div');
  userDiv.className = 'flex gap-3 items-start justify-end';
  userDiv.innerHTML = `
    <div class="bg-brand-700 text-white rounded-2xl p-3.5 max-w-xl text-xs space-y-1 shadow-sm">
      <p>${escapeHtml(query)}</p>
    </div>
    <div class="w-7 h-7 rounded-full bg-slate-200 dark:bg-slate-700 text-slate-700 dark:text-slate-200 flex items-center justify-center font-bold text-xs flex-shrink-0">You</div>
  `;
  thread.appendChild(userDiv);
  input.value = '';
  thread.scrollTop = thread.scrollHeight;

  // Render Loading Placeholder
  const loadingDiv = document.createElement('div');
  loadingDiv.id = 'ai-chat-loading-indicator';
  loadingDiv.className = 'flex gap-3 items-start';
  loadingDiv.innerHTML = `
    <div class="w-7 h-7 rounded-full bg-brand-700 text-white flex items-center justify-center font-bold text-xs flex-shrink-0">AI</div>
    <div class="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-2xl p-3.5 text-xs text-slate-400 italic">
      Retrieving from 7,358 NAMASTE & 1,120 ICD-11 TM2 records...
    </div>
  `;
  thread.appendChild(loadingDiv);
  thread.scrollTop = thread.scrollHeight;

  try {
    const res = await apiClient('/api/v1/ai-assistant/query', {
      method: 'POST',
      body: { message: query }
    });

    const data = await res.json();
    loadingDiv.remove();

    const botDiv = document.createElement('div');
    botDiv.className = 'flex gap-3 items-start animate-fade-in';

    let codesHtml = '';
    if (data.suggested_codes && data.suggested_codes.length > 0) {
      codesHtml = `
        <div class="pt-2 border-t border-slate-200 dark:border-slate-700 space-y-1.5">
          <span class="text-[10px] font-bold uppercase text-slate-400 block tracking-wider">Grounded Concepts Retrieved (${data.retrieved_concepts_count}):</span>
          <div class="grid grid-cols-1 sm:grid-cols-2 gap-2">
            ${data.suggested_codes.map(c => `
              <div class="p-2 rounded-xl bg-white dark:bg-slate-900 border border-slate-200 dark:border-slate-700 text-[11px] space-y-0.5">
                <div class="flex items-center justify-between">
                  <span class="font-bold text-brand-700 dark:text-brand-300 font-mono">${c.namaste_code}</span>
                  <span class="text-[9px] font-bold px-1.5 py-0.2 rounded bg-slate-100 dark:bg-slate-800">${c.system}</span>
                </div>
                <div class="font-semibold text-slate-800 dark:text-slate-100 truncate">${c.namaste_display}</div>
                <div class="text-[10px] text-sky-600 dark:text-sky-400">TM2: ${c.tm2_code} (${c.tm2_display})</div>
                <div class="text-[10px] text-slate-400 truncate">Biomedical: ${c.biomedical}</div>
              </div>
            `).join('')}
          </div>
        </div>
      `;
    }

    const groundingBadge = `
      <div class="pt-2 flex items-center justify-between text-[10px] text-slate-400 font-mono border-t border-slate-100 dark:border-slate-700">
        <span class="flex items-center gap-1 text-emerald-600 font-semibold">
          <span>✓</span> <span>${data.grounding_source}</span>
        </span>
        <button onclick="navigateAppView('search'); document.getElementById('app-search-input').value='${escapeHtml(query)}'; onAppSearchTyping('${escapeHtml(query)}');" class="text-brand-700 hover:underline">
          Verify in Terminology Browser ↗
        </button>
      </div>
    `;

    botDiv.innerHTML = `
      <div class="w-7 h-7 rounded-full bg-brand-700 text-white flex items-center justify-center font-bold text-xs flex-shrink-0">AI</div>
      <div class="bg-slate-50 dark:bg-slate-800 border border-slate-200 dark:border-slate-700 rounded-2xl p-4 max-w-xl text-xs space-y-2.5 text-slate-700 dark:text-slate-200 shadow-sm">
        <div class="leading-relaxed whitespace-pre-line">${data.answer}</div>
        ${codesHtml}
        ${groundingBadge}
      </div>
    `;

    thread.appendChild(botDiv);
    thread.scrollTop = thread.scrollHeight;
  } catch (err) {
    loadingDiv.remove();
    console.error(err);
    showToast('AI Assistant retrieval error.', 'error');
  }
}

function askAssistantPreset(text) {
  const input = document.getElementById('ai-chat-input');
  if (input) {
    input.value = text;
    sendAppChatMessage();
  }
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
