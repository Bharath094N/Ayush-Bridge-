// frontend/admin/database.js - Database Explorer & Export Controller

let currentDbTable = 'ayush_codes';
let currentDbPage = 1;
let dbSearchTimer = null;

async function initDatabaseExplorer() {
  await loadDatabaseTablesList();
  await loadTableRecords(currentDbTable, 1);
}

async function loadDatabaseTablesList() {
  const selectEl = document.getElementById('admin-db-table-select');
  const summaryEl = document.getElementById('admin-db-tables-summary');
  const countBadge = document.getElementById('db-sqlite-table-count');
  if (!selectEl) return;

  try {
    const data = await apiGet('/api/v1/admin/database/tables');
    selectEl.innerHTML = '';

    if (countBadge && Array.isArray(data.tables)) {
      countBadge.innerText = data.tables.length;
    }
    if (summaryEl) summaryEl.innerHTML = '';

    data.tables.forEach(t => {
      const opt = document.createElement('option');
      opt.value = t.table_name;
      opt.innerText = `${t.table_name} (${t.row_count.toLocaleString()} rows)`;
      if (t.table_name === currentDbTable) opt.selected = true;
      selectEl.appendChild(opt);

      if (summaryEl) {
        const badge = document.createElement('button');
        badge.type = 'button';
        badge.className = `p-2.5 rounded-xl border text-left text-xs transition-all ${
          t.table_name === currentDbTable
            ? 'bg-brand-tealLight border-brand-teal text-brand-navy font-bold shadow-xs'
            : 'bg-brand-bg border-brand-border hover:border-brand-teal text-brand-navy'
        }`;
        badge.innerHTML = `
          <div class="font-mono text-[11px] truncate">${escapeHtml(t.table_name)}</div>
          <div class="text-[10px] text-brand-muted mt-0.5">${t.row_count.toLocaleString()} rows</div>
        `;
        badge.onclick = () => {
          selectEl.value = t.table_name;
          onDbTableSelected(t.table_name);
        };
        summaryEl.appendChild(badge);
      }
    });
  } catch (err) {
    console.error('Failed to load tables list:', err);
  }
}

async function onDbTableSelected(tableName) {
  currentDbTable = tableName;
  const searchInput = document.getElementById('admin-db-search-input');
  if (searchInput) searchInput.value = '';
  await loadDatabaseTablesList();
  await loadTableRecords(tableName, 1);
}

async function loadTableRecords(tableName, page = 1) {
  currentDbPage = page;
  const thead = document.getElementById('admin-db-thead');
  const tbody = document.getElementById('admin-db-tbody');
  const totalCountEl = document.getElementById('admin-db-records-count');
  if (!thead || !tbody) return;

  tbody.innerHTML = `<tr><td colspan="10" class="p-8 text-center text-xs text-slate-400">Loading records from ${escapeHtml(tableName)}...</td></tr>`;

  const searchInput = document.getElementById('admin-db-search-input');
  const term = searchInput ? searchInput.value.trim() : '';

  let url = `/api/v1/admin/database/table/${tableName}?page=${page}&page_size=20`;
  if (term) url += `&search=${encodeURIComponent(term)}`;

  try {
    const data = await apiGet(url);
    if (totalCountEl) totalCountEl.innerText = `${data.total_records.toLocaleString()} total records`;

    // Render Headers
    thead.innerHTML = '';
    const headerTr = document.createElement('tr');
    headerTr.className = 'border-b border-slate-200 dark:border-slate-800 bg-slate-50 dark:bg-slate-800/60 text-[11px] font-bold text-slate-500 uppercase';
    data.columns.forEach(col => {
      const th = document.createElement('th');
      th.className = 'p-3 font-mono whitespace-nowrap';
      th.innerText = col;
      headerTr.appendChild(th);
    });
    thead.appendChild(headerTr);

    // Render Rows
    tbody.innerHTML = '';
    if (!data.records || data.records.length === 0) {
      tbody.innerHTML = `<tr><td colspan="${data.columns.length}" class="p-8 text-center text-xs text-slate-400">No records found.</td></tr>`;
      renderPaginationControls('admin-db-pagination', 1, 1, () => {});
      return;
    }

    data.records.forEach(row => {
      const tr = document.createElement('tr');
      tr.className = 'border-b border-slate-100 dark:border-slate-800 hover:bg-slate-50 dark:hover:bg-slate-800/40 text-xs font-mono';
      data.columns.forEach(col => {
        const td = document.createElement('td');
        td.className = 'p-3 max-w-xs truncate';
        let val = row[col];
        if (val === null || val === undefined) val = '<span class="text-slate-300">NULL</span>';
        else val = escapeHtml(String(val));
        td.innerHTML = val;
        tr.appendChild(td);
      });
      tbody.appendChild(tr);
    });

    renderPaginationControls('admin-db-pagination', data.page, Math.ceil(data.total_records / data.page_size), (p) => loadTableRecords(tableName, p));
  } catch (err) {
    console.error('Failed to load table records:', err);
    tbody.innerHTML = `<tr><td colspan="10" class="p-8 text-center text-xs text-rose-500">${escapeHtml(err.message)}</td></tr>`;
  }
}

function onDbSearchInput() {
  clearTimeout(dbSearchTimer);
  dbSearchTimer = setTimeout(() => {
    loadTableRecords(currentDbTable, 1);
  }, 350);
}

function exportDbTable(format = 'csv') {
  const token = typeof getStoredToken === 'function' ? getStoredToken() : null;
  const url = `${window.API_BASE || ''}/api/v1/admin/database/export/${currentDbTable}?format=${format}`;
  const headers = token ? { 'Authorization': `Bearer ${token}` } : {};

  fetch(url, {
    method: 'GET',
    credentials: 'same-origin',
    headers
  })
  .then(async res => {
    if (!res.ok) {
      const errData = await res.json().catch(() => ({}));
      throw new Error(errData.detail || `Export failed (${res.status}).`);
    }
    return res.blob();
  })
  .then(blob => {
    const blobUrl = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = blobUrl;
    a.download = `${currentDbTable}_export.${format}`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    URL.revokeObjectURL(blobUrl);
    showToast(`Table '${currentDbTable}' exported as ${format.toUpperCase()}`);
  })
  .catch(err => {
    showToast(err.message, 'error');
  });
}
