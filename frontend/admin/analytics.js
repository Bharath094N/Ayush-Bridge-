// frontend/admin/analytics.js - Platform Analytics & Trend Visualizer

async function loadAdminAnalytics() {
  const container = document.getElementById('admin-analytics-container');
  if (!container) return;

  try {
    const data = await apiGet('/api/v1/admin/analytics');
    
    // 1. System Distribution
    const sysEl = document.getElementById('analytics-systems-bars');
    if (sysEl) {
      sysEl.innerHTML = '';
      const total = Object.values(data.system_distribution || {}).reduce((a, b) => a + b, 0) || 1;
      const colors = { Ayurveda: 'bg-emerald-500', Siddha: 'bg-sky-500', Unani: 'bg-amber-500' };

      for (const [sys, cnt] of Object.entries(data.system_distribution || {})) {
        const pct = ((cnt / total) * 100).toFixed(1);
        const bar = document.createElement('div');
        bar.className = 'space-y-1';
        bar.innerHTML = `
          <div class="flex items-center justify-between text-xs">
            <span class="font-bold text-brand-navy">${escapeHtml(sys)}</span>
            <span class="font-mono text-brand-muted">${cnt.toLocaleString()} codes (${pct}%)</span>
          </div>
          <div class="w-full bg-brand-bg h-2.5 rounded-full overflow-hidden border border-brand-border">
            <div class="${colors[sys] || 'bg-brand-teal'} h-full rounded-full transition-all duration-500" style="width: ${pct}%"></div>
          </div>
        `;
        sysEl.appendChild(bar);
      }
    }

    // 2. Mapping Equivalence
    const eqEl = document.getElementById('analytics-equivalence-bars');
    if (eqEl) {
      eqEl.innerHTML = '';
      const total = Object.values(data.mapping_equivalence || {}).reduce((a, b) => a + b, 0) || 1;
      for (const [eq, cnt] of Object.entries(data.mapping_equivalence || {})) {
        const pct = ((cnt / total) * 100).toFixed(1);
        const item = document.createElement('div');
        item.className = 'p-3 rounded-xl bg-brand-bg border border-brand-border flex items-center justify-between text-xs';
        item.innerHTML = `
          <div class="font-semibold text-brand-navy capitalize font-mono">${escapeHtml(eq.replace(/_/g, ' '))}</div>
          <span class="font-bold text-brand-teal font-mono">${cnt.toLocaleString()} (${pct}%)</span>
        `;
        eqEl.appendChild(item);
      }
    }

    // 3. Verification Decisions
    const verEl = document.getElementById('analytics-verifications-bars');
    if (verEl) {
      verEl.innerHTML = '';
      for (const [status, cnt] of Object.entries(data.verification_breakdown || {})) {
        let badgeColor = 'bg-sky-100 text-sky-700';
        if (status === 'approved') badgeColor = 'bg-emerald-100 text-emerald-800';
        else if (status === 'pending') badgeColor = 'bg-amber-100 text-amber-800';
        else if (status === 'rejected') badgeColor = 'bg-rose-100 text-rose-800';

        const item = document.createElement('div');
        item.className = 'p-3 rounded-xl bg-brand-bg border border-brand-border flex items-center justify-between text-xs';
        item.innerHTML = `
          <span class="px-2 py-0.5 rounded-full text-[10px] font-bold uppercase ${badgeColor}">${escapeHtml(status)}</span>
          <span class="font-bold font-mono text-brand-navy">${cnt}</span>
        `;
        verEl.appendChild(item);
      }
    }

    // 4. User Role Distribution
    const roleEl = document.getElementById('analytics-roles-bars');
    if (roleEl) {
      roleEl.innerHTML = '';
      for (const [role, cnt] of Object.entries(data.user_role_distribution || {})) {
        const item = document.createElement('div');
        item.className = 'p-3 rounded-xl bg-brand-bg border border-brand-border flex items-center justify-between text-xs';
        item.innerHTML = `
          <span class="font-semibold text-brand-navy capitalize">${escapeHtml(role.replace(/_/g, ' '))}</span>
          <span class="font-bold font-mono text-brand-teal">${cnt}</span>
        `;
        roleEl.appendChild(item);
      }
    }
  } catch (err) {
    console.error('Failed to load analytics:', err);
  }
}
