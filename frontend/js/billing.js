// frontend/js/billing.js - Commercial Monetization, Metering & API Key Manager

var appCurrentSubscription = null;

async function loadBillingDashboard() {
  await Promise.all([
    loadSubscriptionMetering(),
    loadCommercialPlans(),
    loadApiKeysList(),
    loadCompetitiveMatrix()
  ]);
}

// 1. Load Subscription & Metered API Quota
async function loadSubscriptionMetering() {
  try {
    const res = await apiClient('/api/v1/billing/subscription');
    if (!res.ok) return;
    const data = await res.json();
    appCurrentSubscription = data;

    const t = data.tenant;
    const m = data.metering;

    // Update Metering UI in billing module
    const planNameEl = document.getElementById('bill-current-plan');
    const tierBadgeEl = document.getElementById('bill-tier-badge');
    const orgNameEl = document.getElementById('bill-org-name');
    const usageProgressEl = document.getElementById('bill-usage-progress');
    const usageTextEl = document.getElementById('bill-usage-text');
    const callsRemainEl = document.getElementById('bill-calls-remaining');

    if (planNameEl) planNameEl.innerText = t.plan_name;
    if (tierBadgeEl) {
      tierBadgeEl.innerText = t.tier.toUpperCase();
      if (t.tier === 'enterprise') tierBadgeEl.className = 'px-2.5 py-0.5 rounded-full text-[10px] font-mono font-bold bg-purple-100 text-purple-800 border border-purple-200';
      else if (t.tier === 'pro') tierBadgeEl.className = 'px-2.5 py-0.5 rounded-full text-[10px] font-mono font-bold bg-brand-100 text-brand-800 border border-brand-200';
      else tierBadgeEl.className = 'px-2.5 py-0.5 rounded-full text-[10px] font-mono font-bold bg-slate-100 text-slate-800 border border-slate-200';
    }
    if (orgNameEl) orgNameEl.innerText = `${t.name} (Seats: ${t.practitioner_seats})`;
    if (usageProgressEl) usageProgressEl.style.width = `${m.usage_percentage}%`;
    if (usageTextEl) usageTextEl.innerText = `${m.calls_used_this_month.toLocaleString()} / ${m.monthly_quota.toLocaleString()} API calls used (${m.usage_percentage}%)`;
    if (callsRemainEl) callsRemainEl.innerText = `${m.calls_remaining.toLocaleString()} calls remaining`;
  } catch (err) {
    console.error('Error loading subscription metering:', err);
  }
}

// 2. Load Commercial Plans (4 Streams)
async function loadCommercialPlans() {
  try {
    const res = await apiClient('/api/v1/billing/plans');
    const data = await res.json();
    const container = document.getElementById('bill-plans-container');
    if (!container) return;
    container.innerHTML = '';

    data.streams.forEach(stream => {
      const streamCard = document.createElement('div');
      streamCard.className = 'p-5 rounded-2xl border border-slate-200 dark:border-slate-800 bg-white dark:bg-slate-900 space-y-4 shadow-sm';
      
      let bodyHtml = '';
      if (stream.tiers) {
        bodyHtml = `
          <div class="grid grid-cols-1 md:grid-cols-3 gap-3 pt-2">
            ${stream.tiers.map(tier => `
              <div class="p-4 rounded-xl border ${tier.recommended ? 'border-brand-500 bg-brand-50/30 dark:bg-brand-950/20 shadow-sm' : 'border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/40'} space-y-2.5 flex flex-col justify-between">
                <div>
                  <div class="flex items-center justify-between">
                    <span class="font-bold text-xs text-slate-900 dark:text-white">${tier.title}</span>
                    ${tier.recommended ? '<span class="text-[9px] font-bold px-1.5 py-0.5 rounded bg-brand-600 text-white">Popular</span>' : ''}
                  </div>
                  <div class="text-xl font-black text-brand-700 dark:text-brand-300 mt-1">₹${tier.price.toLocaleString()}<span class="text-xs font-normal text-slate-500">/${tier.interval}</span></div>
                  <div class="text-[11px] font-mono text-slate-500 font-semibold">${tier.monthly_quota.toLocaleString()} calls/mo</div>
                  <ul class="text-[11px] text-slate-600 dark:text-slate-400 space-y-1 pt-2 border-t border-slate-100 dark:border-slate-800">
                    ${tier.features.map(f => `<li>✓ ${f}</li>`).join('')}
                  </ul>
                </div>
                <button onclick="triggerUpgradePlan('${tier.tier}', '${tier.title}')" class="w-full py-1.5 rounded-lg ${tier.recommended ? 'bg-brand-700 hover:bg-brand-800 text-white font-bold' : 'border border-slate-200 dark:border-slate-700 hover:bg-slate-100 text-slate-700 dark:text-slate-200'} text-xs transition-all">
                  ${tier.tier === (appCurrentSubscription?.tenant?.tier) ? 'Current Plan' : 'Select Plan'}
                </button>
              </div>
            `).join('')}
          </div>
        `;
      } else if (stream.pricing) {
        bodyHtml = `
          <div class="grid grid-cols-1 md:grid-cols-2 gap-3 pt-2">
            ${stream.pricing.map(p => `
              <div class="p-4 rounded-xl border border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/40 space-y-2">
                <div class="font-bold text-xs text-slate-900 dark:text-white">${p.plan}</div>
                <div class="text-xl font-black text-brand-700 dark:text-brand-300">₹${p.price}<span class="text-xs font-normal text-slate-500">/${p.interval}</span></div>
                <ul class="text-[11px] text-slate-600 dark:text-slate-400 space-y-1 pt-1">
                  ${p.features.map(f => `<li>✓ ${f}</li>`).join('')}
                </ul>
                <button onclick="triggerUpgradePlan('pro', '${p.plan}')" class="w-full py-1.5 rounded-lg bg-brand-700 hover:bg-brand-800 text-white font-bold text-xs transition-all mt-2">
                  Subscribe Clinic Workspace
                </button>
              </div>
            `).join('')}
          </div>
        `;
      } else if (stream.offerings) {
        bodyHtml = `
          <div class="grid grid-cols-1 md:grid-cols-3 gap-3 pt-2 text-xs">
            ${stream.offerings.map(o => `
              <div class="p-3.5 rounded-xl border border-slate-100 dark:border-slate-800 bg-slate-50/50 dark:bg-slate-800/40 space-y-1">
                <div class="font-bold text-slate-900 dark:text-white">${o.service}</div>
                <p class="text-[11px] text-slate-500">${o.scope}</p>
                <div class="pt-2 text-[10px] font-bold text-brand-700">Custom Milestone Billing →</div>
              </div>
            `).join('')}
          </div>
        `;
      } else if (stream.features) {
        bodyHtml = `
          <div class="p-4 rounded-xl border border-purple-200 dark:border-purple-900/60 bg-purple-50/30 dark:bg-purple-950/20 space-y-2 text-xs">
            <div class="font-bold text-purple-900 dark:text-purple-300">Annual Institutional Campus License (₹1,50,000 - ₹3,50,000 / Year)</div>
            <ul class="grid grid-cols-1 md:grid-cols-2 gap-2 text-[11px] text-slate-600 dark:text-slate-400">
              ${stream.features.map(f => `<li>🎓 ${f}</li>`).join('')}
            </ul>
            <div class="pt-2 flex justify-end">
              <button onclick="triggerUpgradePlan('enterprise', 'Institutional Campus License')" class="px-4 py-1.5 rounded-lg bg-purple-600 hover:bg-purple-700 text-white font-bold text-xs shadow-sm">
                Inquire Campus License
              </button>
            </div>
          </div>
        `;
      }

      streamCard.innerHTML = `
        <div class="border-b border-slate-100 dark:border-slate-800 pb-2.5">
          <div class="flex items-center justify-between">
            <h4 class="font-bold text-sm text-slate-900 dark:text-white">${stream.name}</h4>
            <span class="text-[10px] font-mono text-slate-400">${stream.billing_model}</span>
          </div>
          <p class="text-xs text-slate-500">${stream.target_audience}</p>
        </div>
        ${bodyHtml}
      `;
      container.appendChild(streamCard);
    });
  } catch (err) {
    console.error('Error loading plans:', err);
  }
}

// 3. Load & Manage API Keys
async function loadApiKeysList() {
  try {
    const res = await apiClient('/api/v1/billing/api-keys');
    if (!res.ok) return;
    const keys = await res.json();
    const tbody = document.getElementById('bill-apikeys-body');
    if (!tbody) return;
    tbody.innerHTML = '';

    if (keys.length === 0) {
      tbody.innerHTML = '<tr><td colspan="6" class="p-4 text-center text-slate-400 text-xs">No active API keys found for this tenant organization.</td></tr>';
      return;
    }

    keys.forEach(k => {
      const tr = document.createElement('tr');
      tr.className = 'hover:bg-slate-50/50 dark:hover:bg-slate-800/30 text-xs';
      tr.innerHTML = `
        <td class="p-3 font-bold text-slate-900 dark:text-white">${k.name}</td>
        <td class="p-3 font-mono text-slate-600 dark:text-slate-400">${k.key_prefix}</td>
        <td class="p-3 font-mono">${k.calls_count.toLocaleString()} / ${k.monthly_quota.toLocaleString()}</td>
        <td class="p-3">
          <span class="px-2 py-0.5 rounded-full text-[10px] font-bold ${k.is_active ? 'bg-emerald-100 text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300' : 'bg-slate-100 text-slate-600'}">
            ${k.is_active ? 'ACTIVE' : 'REVOKED'}
          </span>
        </td>
        <td class="p-3 text-[11px] text-slate-400">${new Date(k.created_at).toLocaleDateString()}</td>
        <td class="p-3 text-right">
          ${k.is_active ? `<button onclick="revokeApiKeyAction('${k.id}')" class="text-rose-600 hover:underline font-bold text-[11px]">Revoke</button>` : '<span class="text-slate-400 text-[11px]">—</span>'}
        </td>
      `;
      tbody.appendChild(tr);
    });
  } catch (err) {
    console.error('Error loading API keys:', err);
  }
}

// 4. Provision New API Key
async function provisionNewApiKey() {
  const name = prompt('Enter a name for this API Key (e.g. "Apollo Production EHR Gateway"):');
  if (!name || !name.trim()) return;

  try {
    const res = await apiClient('/api/v1/billing/api-keys', {
      method: 'POST',
      body: { name: name.trim(), monthly_quota: 50000 }
    });

    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Could not generate API key.', 'error');
      return;
    }

    // Display raw key modal
    alert(`NEW API KEY GENERATED:\n\n${data.raw_key}\n\n⚠️ IMPORTANT: Copy this key now! For security reasons, you will not be able to view this full secret key again.`);
    showToast('API Key generated successfully.');
    loadApiKeysList();
  } catch (err) {
    console.error(err);
  }
}

async function revokeApiKeyAction(keyId) {
  if (!confirm(`Are you sure you want to revoke API Key ${keyId}? Any active EHR integration using it will immediately be rejected.`)) return;

  try {
    const res = await apiClient(`/api/v1/billing/api-keys/${keyId}`, { method: 'DELETE' });
    const data = await res.json();
    showToast(data.message || 'Key revoked.');
    loadApiKeysList();
  } catch (err) {
    console.error(err);
  }
}

// 5. Upgrade Plan Trigger
async function triggerUpgradePlan(tier, planName) {
  try {
    const res = await apiClient('/api/v1/billing/upgrade', {
      method: 'POST',
      body: { tier, plan_name: planName, practitioner_seats: tier === 'enterprise' ? 25 : 5 }
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || 'Upgrade requires administrative role authorization.', 'error');
      return;
    }
    showToast(data.message);
    loadSubscriptionMetering();
    loadCommercialPlans();
  } catch (err) {
    console.error(err);
  }
}

// 6. Competitive Differentiation Matrix
async function loadCompetitiveMatrix() {
  try {
    const res = await apiClient('/api/v1/billing/competitive-matrix');
    const data = await res.json();
    const tbody = document.getElementById('bill-comp-matrix-body');
    if (!tbody) return;
    tbody.innerHTML = '';

    data.dimensions.forEach(d => {
      const tr = document.createElement('tr');
      tr.className = 'border-b border-slate-100 dark:border-slate-800 text-xs';
      tr.innerHTML = `
        <td class="p-3 font-bold text-slate-900 dark:text-white align-top">${d.capability}</td>
        <td class="p-3 text-slate-500 bg-slate-50/50 dark:bg-slate-800/20 align-top">${d.government_portal}</td>
        <td class="p-3 text-brand-900 dark:text-brand-200 font-semibold bg-brand-50/30 dark:bg-brand-950/20 align-top">${d.ayushbridge_platform}</td>
        <td class="p-3 text-emerald-700 dark:text-emerald-400 font-bold align-top">${d.commercial_advantage}</td>
      `;
      tbody.appendChild(tr);
    });
  } catch (err) {
    console.error(err);
  }
}
