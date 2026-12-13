/* Page controllers. Each page exposes load() and optionally refresh() for live polling. */
'use strict';

const Meta = {
  data: { campaigns: [], groups: [], accounts: [], templates: [] },
  async load() {
    this.data = await GET('/api/meta', { silent: true });
    return this.data;
  },
  groupOptions(selected, placeholder = '') {
    return (placeholder ? `<option value="">${esc(placeholder)}</option>` : '') +
      this.data.groups.map(g => `<option value="${g.id}" ${String(g.id) === String(selected) ? 'selected' : ''}>${esc(g.name)}</option>`).join('');
  },
};

const STATUS_LABEL = { retry: 'retry / paused', sending: 'sending' };

// Rebuild the chart with the new palette when the theme changes.
document.addEventListener('themechange', () => {
  if (!DashboardPage.chart) return;
  DashboardPage.chart.destroy();
  DashboardPage.chart = null;
  if (DashboardPage.lastRows) DashboardPage.renderChart(DashboardPage.lastRows);
});

/* ======================================================================= DASHBOARD */
const DashboardPage = {
  chart: null,
  async load() { await this.refresh(); },
  async refresh(silent = false) {
    const d = await GET('/api/dashboard', { silent });
    App.updateWorker(d.worker, d.campaigns.running);
    this.renderChecklist(d);
    const e = d.emails;
    const cards = [
      ['Total contacts', num(d.contacts.total), `${num(d.contacts.active)} active`, 'people', 'indigo'],
      ['Total campaigns', num(d.campaigns.total), `${num(d.campaigns.running)} running · ${num(d.campaigns.paused)} paused`, 'megaphone', 'violet'],
      ['Emails sent', num(e.sent), `${num(e.sent_today)} today`, 'send-check', 'green'],
      ['Emails pending', num(e.pending), 'queued for sending', 'hourglass-split', 'amber'],
      ['Failed emails', num(e.failed), `${num(e.suppressed)} suppressed`, 'exclamation-octagon', 'red'],
      ['Emails remaining', num(e.remaining), `${num(e.quota_left_today)} can still go out today`, 'inboxes', 'sky'],
    ];
    $('#statGrid').innerHTML = cards.map(([l, v, m, i, t]) => `
      <div class="card stat-card"><div class="stat-icon tone-${t}"><i class="bi bi-${i}"></i></div>
        <div class="label">${l}</div><div class="value">${v}</div><div class="meta">${m}</div></div>`).join('') + `
      <div class="card stat-card has-ring"><div class="ring" style="--p:${e.completion}"><span>${Math.round(e.completion)}%</span></div>
        <div class="label">Campaign completion</div><div class="value">${e.completion}%</div><div class="meta">of all queued emails processed</div></div>`;

    this.renderChart(d.chart);
    $('#activityList').innerHTML = d.activity.length ? d.activity.map(a => {
      const map = { sent: ['check2', 'green'], failed: ['x-lg', 'red'], retry: ['arrow-repeat', 'amber'], test: ['send', 'sky'] };
      const [ic, tone] = map[a.status] || ['dot', 'slate'];
      return `<div class="activity-item"><div class="ico tone-${tone}"><i class="bi bi-${ic}"></i></div>
        <div class="min-w-0 flex-grow-1"><div class="text-truncate fw-500">${esc(a.recipient_email)}</div>
        <div class="small text-muted text-truncate">${esc(a.campaign_name || '')}${a.error_message ? ' · ' + esc(a.error_message) : ''}</div></div>
        <div class="small text-muted text-nowrap">${timeAgo(a.created_at)}</div></div>`;
    }).join('') : emptyState('clock-history', 'No activity yet', 'Sent emails will appear here.');

    $('#dashCampaigns').innerHTML = d.recent_campaigns.length
      ? d.recent_campaigns.map(c => CampaignsPage.row(c, true)).join('')
      : emptyState('megaphone', 'No campaigns yet', 'Create your first campaign to start sending.', '<a href="#campaigns/new" class="btn btn-primary"><i class="bi bi-plus-lg"></i>New campaign</a>');
    CampaignsPage.bindRowActions($('#dashCampaigns'), () => this.refresh());
  },
  renderChecklist(d) {
    const steps = [
      [d.active_accounts > 0, 'Connect a sending account', 'Gmail App Password, Gmail API or any SMTP server.', '#accounts'],
      [d.contacts.total > 0, 'Import your contacts', 'Upload an Excel or CSV file with e-mail addresses.', '#contacts?import=1'],
      [d.campaigns.total > 0, 'Create a campaign', 'Write a personalised email and choose recipients.', '#campaigns/new'],
    ];
    if (steps.every(s => s[0])) { $('#setupChecklist').innerHTML = ''; return; }
    $('#setupChecklist').innerHTML = `<div class="card mb-4"><div class="card-body">
      <div class="d-flex align-items-center mb-2"><div><div class="fw-bold">Get started</div><div class="small text-muted">Complete these steps to send your first campaign.</div></div>
      <span class="ms-auto small text-muted">${steps.filter(s => s[0]).length}/3 done</span></div>
      <div class="checklist">${steps.map(([done, t, s, href]) => `
        <div class="item ${done ? 'done' : ''}"><div class="tick"><i class="bi bi-${done ? 'check-lg' : 'circle'}"></i></div>
        <div class="flex-grow-1"><div class="fw-600">${t}</div><div class="small text-muted">${s}</div></div>
        ${done ? '' : `<a class="btn btn-sm btn-soft-primary" href="${href}">Start</a>`}</div>`).join('')}</div></div></div>`;
  },
  renderChart(rows) {
    this.lastRows = rows;
    const labels = rows.map(r => new Date(r.date + 'T00:00').toLocaleDateString(undefined, { month: 'short', day: 'numeric' }));
    const sent = rows.map(r => r.sent), failed = rows.map(r => r.failed);
    if (this.chart) {
      this.chart.data.labels = labels;
      this.chart.data.datasets[0].data = sent;
      this.chart.data.datasets[1].data = failed;
      this.chart.update('none');
      return;
    }
    if (typeof Chart === 'undefined') return;
    const col = Theme.chartColors();
    Chart.defaults.font.family = getComputedStyle(document.body).fontFamily;
    Chart.defaults.color = col.text;
    this.chart = new Chart($('#activityChart'), {
      type: 'bar',
      data: { labels, datasets: [
        { label: 'Sent', data: sent, backgroundColor: col.sent, borderRadius: 6, maxBarThickness: 28 },
        { label: 'Failed', data: failed, backgroundColor: col.failed, borderRadius: 6, maxBarThickness: 28 },
      ] },
      options: {
        maintainAspectRatio: false, interaction: { mode: 'index', intersect: false },
        plugins: { legend: { position: 'top', align: 'end', labels: { usePointStyle: true, boxWidth: 8 } } },
        scales: { x: { stacked: true, grid: { display: false } }, y: { stacked: true, beginAtZero: true, ticks: { precision: 0 }, grid: { color: col.grid } } },
      },
    });
  },
};

/* ======================================================================= CONTACTS */
const ContactsPage = {
  state: { page: 1, per_page: 25, q: '', status: '', group_id: '' },
  selected: new Set(),
  bound: false,
  async load(params) {
    if (!this.bound) this.bind();
    await Meta.load();
    this.fillGroupSelects();
    await Promise.all([this.loadContacts(), this.loadGroups()]);
    if (params.get('import')) ImportWizard.open();
  },
  bind() {
    this.bound = true;
    const reload = () => { this.state.page = 1; this.loadContacts(); };
    $('#contactSearch').addEventListener('input', debounce(e => { this.state.q = e.target.value.trim(); reload(); }));
    $('#contactStatus').addEventListener('change', e => { this.state.status = e.target.value; reload(); });
    $('#contactGroup').addEventListener('change', e => { this.state.group_id = e.target.value; reload(); });
    $('#btnAddContact').addEventListener('click', () => this.openContact());
    $('#btnImport').addEventListener('click', () => ImportWizard.open());
    $('#btnAddGroup').addEventListener('click', () => this.openGroup());
    $('#btnExportContacts').addEventListener('click', () => download('/api/contacts/export?' + qs(this.filters())));
    $('#contactCheckAll').addEventListener('change', e => {
      $$('#contactRows input[data-id]').forEach(cb => { cb.checked = e.target.checked; this.toggle(cb.dataset.id, cb.checked); });
    });
    $$('[data-bulk]').forEach(b => b.addEventListener('click', () => this.bulk(b.dataset.bulk, b)));
    $$('[data-bulk-status]').forEach(a => a.addEventListener('click', e => { e.preventDefault(); this.bulk('set_status', null, a.dataset.bulkStatus); }));
    $('#contactForm').addEventListener('submit', e => { e.preventDefault(); this.saveContact(e.submitter); });
    $('#groupForm').addEventListener('submit', e => { e.preventDefault(); this.saveGroup(e.submitter); });
  },
  filters() {
    return { q: this.state.q, status: this.state.status, group_id: this.state.group_id };
  },
  fillGroupSelects() {
    const cur = $('#contactGroup').value;
    $('#contactGroup').innerHTML = '<option value="">All groups</option><option value="-1">— No group —</option>' + Meta.groupOptions(cur);
    $('#bulkGroup').innerHTML = Meta.groupOptions('', 'Choose group…');
  },
  async loadContacts() {
    $('#contactRows').innerHTML = loadingRows(7);
    try {
      const d = await GET('/api/contacts?' + qs({ ...this.filters(), page: this.state.page, per_page: this.state.per_page }), { silent: true });
      $('#cntActive').textContent = num(d.counts.active);
      $('#cntUnsub').textContent = num(d.counts.unsubscribed);
      $('#cntBounced').textContent = num(d.counts.bounced);
      this.selected.clear();
      this.updateBulk();
      $('#contactCheckAll').checked = false;
      if (!d.items.length) {
        const filtered = this.state.q || this.state.status || this.state.group_id;
        $('#contactRows').innerHTML = `<tr><td colspan="7">${filtered
          ? emptyState('search', 'No matching contacts', 'Try a different search or filter.')
          : emptyState('people', 'No contacts yet', 'Import an Excel/CSV file or add contacts one by one.',
            '<button class="btn btn-primary" onclick="ImportWizard.open()"><i class="bi bi-upload"></i>Import contacts</button>')}</td></tr>`;
      } else {
        $('#contactRows').innerHTML = d.items.map(c => `
          <tr>
            <td><input class="form-check-input" type="checkbox" data-id="${c.id}"></td>
            <td><div class="fw-600">${esc(c.name || '—')}</div><div class="small text-muted">${esc(c.email)}</div></td>
            <td class="truncate">${esc(c.company || '—')}</td>
            <td>${c.group_names ? c.group_names.split(', ').map(g => `<span class="chip">${esc(g)}</span>`).join('') : '<span class="text-muted small">—</span>'}</td>
            <td>${badge(c.status)}</td>
            <td class="small text-muted text-nowrap">${fmtDate(c.created_at, false)}</td>
            <td class="text-end text-nowrap">
              <button class="btn btn-light btn-icon btn-sm" data-edit="${c.id}" title="Edit"><i class="bi bi-pencil"></i></button>
              <button class="btn btn-soft-danger btn-icon btn-sm" data-del="${c.id}" data-email="${esc(c.email)}" title="Delete"><i class="bi bi-trash"></i></button>
            </td>
          </tr>`).join('');
      }
      $$('#contactRows input[data-id]').forEach(cb => cb.addEventListener('change', () => this.toggle(cb.dataset.id, cb.checked)));
      $$('#contactRows [data-edit]').forEach(b => b.addEventListener('click', () => this.openContact(b.dataset.edit)));
      $$('#contactRows [data-del]').forEach(b => b.addEventListener('click', () => this.deleteContact(b.dataset.del, b.dataset.email)));
      pager($('#contactPager'), d, p => { this.state.page = p; this.loadContacts(); });
    } catch (err) {
      $('#contactRows').innerHTML = `<tr><td colspan="7" class="text-danger text-center py-4">${esc(err.message)}</td></tr>`;
    }
  },
  toggle(id, on) {
    on ? this.selected.add(Number(id)) : this.selected.delete(Number(id));
    this.updateBulk();
  },
  updateBulk() {
    $('#contactBulk').classList.toggle('show', this.selected.size > 0);
    $('#bulkCount').textContent = `${this.selected.size} selected`;
  },
  async bulk(action, btn, status) {
    const ids = [...this.selected];
    const body = { action, ids, status };
    if (action === 'add_to_group' || action === 'remove_from_group') {
      body.group_id = $('#bulkGroup').value;
      if (!body.group_id) return toast('Choose a group first.', 'warning');
    }
    if (action === 'delete') {
      const ok = await confirmDialog({ title: `Delete ${ids.length} contact(s)?`, text: 'They will be removed from all groups and unsent campaign queues. Sending history is kept.', ok: 'Delete', tone: 'danger', icon: 'trash' });
      if (!ok) return;
    }
    await withButton(btn, async () => {
      const r = await POST('/api/contacts/bulk', body);
      toast(r.message);
      await Promise.all([this.loadContacts(), this.loadGroups()]);
    });
  },
  async loadGroups() {
    const d = await GET('/api/groups', { silent: true });
    Meta.data.groups = d.items.map(g => ({ id: g.id, name: g.name }));
    this.fillGroupSelects();
    $('#groupList').innerHTML = d.items.length ? `<ul class="list-group list-group-flush">${d.items.map(g => `
      <li class="list-group-item d-flex align-items-center gap-2 py-2">
        <a href="#" class="flex-grow-1 min-w-0 text-reset" data-filter-group="${g.id}">
          <div class="fw-600 text-truncate">${esc(g.name)}</div>
          <div class="small text-muted">${num(g.members)} contacts · ${num(g.active_members)} active</div></a>
        <button class="btn btn-light btn-icon btn-sm" data-edit-group="${g.id}" title="Edit"><i class="bi bi-pencil"></i></button>
        <button class="btn btn-soft-danger btn-icon btn-sm" data-del-group="${g.id}" title="Delete"><i class="bi bi-trash"></i></button>
      </li>`).join('')}</ul>` : `<div class="p-4 text-center small text-muted">No groups yet. Groups let you target campaigns at specific lists.</div>`;
    const byId = Object.fromEntries(d.items.map(g => [g.id, g]));
    $$('[data-filter-group]').forEach(a => a.addEventListener('click', e => {
      e.preventDefault();
      $('#contactGroup').value = a.dataset.filterGroup;
      this.state.group_id = a.dataset.filterGroup;
      this.state.page = 1;
      this.loadContacts();
    }));
    $$('[data-edit-group]').forEach(b => b.addEventListener('click', () => this.openGroup(byId[b.dataset.editGroup])));
    $$('[data-del-group]').forEach(b => b.addEventListener('click', async () => {
      const g = byId[b.dataset.delGroup];
      if (!await confirmDialog({ title: `Delete group "${g.name}"?`, text: 'The contacts in this group are <strong>not</strong> deleted.', ok: 'Delete group', tone: 'danger', icon: 'folder-x' })) return;
      await withButton(b, async () => {
        toast((await DEL(`/api/groups/${g.id}`)).message);
        if (String(this.state.group_id) === String(g.id)) { this.state.group_id = ''; }
        await Promise.all([this.loadGroups(), this.loadContacts()]);
      });
    }));
  },
  async openContact(id) {
    const form = $('#contactForm');
    form.reset();
    form.id.value = '';
    let groupIds = [];
    if (id) {
      try {
        const { item } = await GET(`/api/contacts/${id}`);
        fillForm(form, item);
        groupIds = item.group_ids;
      } catch (err) { return toast(err.message, 'error'); }
    }
    $('#contactModalTitle').textContent = id ? 'Edit contact' : 'Add contact';
    $('#contactGroupChecks').innerHTML = Meta.data.groups.length ? Meta.data.groups.map(g => `
      <label class="form-check-label chip py-1 px-2" style="cursor:pointer"><input class="form-check-input me-1" type="checkbox" value="${g.id}" ${groupIds.includes(g.id) ? 'checked' : ''}>${esc(g.name)}</label>`).join('')
      : '<span class="small text-muted">No groups yet.</span>';
    bootstrap.Modal.getOrCreateInstance($('#contactModal')).show();
  },
  async saveContact(btn) {
    const form = $('#contactForm');
    const data = formData(form);
    data.group_ids = $$('#contactGroupChecks input:checked').map(cb => Number(cb.value));
    await withButton(btn, async () => {
      const r = data.id ? await PUT(`/api/contacts/${data.id}`, data) : await POST('/api/contacts', data);
      toast(r.message);
      bootstrap.Modal.getInstance($('#contactModal')).hide();
      await Promise.all([this.loadContacts(), this.loadGroups()]);
    });
  },
  async deleteContact(id, email) {
    if (!await confirmDialog({ title: 'Delete contact?', text: `<strong>${esc(email)}</strong> will be removed. Sending history is kept in the logs.`, ok: 'Delete', tone: 'danger', icon: 'trash' })) return;
    try {
      toast((await DEL(`/api/contacts/${id}`)).message);
      await Promise.all([this.loadContacts(), this.loadGroups()]);
    } catch (err) { toast(err.message, 'error'); }
  },
  openGroup(group) {
    const form = $('#groupForm');
    form.reset();
    form.id.value = group ? group.id : '';
    if (group) fillForm(form, group);
    $('#groupModalTitle').textContent = group ? 'Edit group' : 'New group';
    bootstrap.Modal.getOrCreateInstance($('#groupModal')).show();
  },
  async saveGroup(btn) {
    const data = formData($('#groupForm'));
    await withButton(btn, async () => {
      const r = data.id ? await PUT(`/api/groups/${data.id}`, data) : await POST('/api/groups', data);
      toast(r.message);
      bootstrap.Modal.getInstance($('#groupModal')).hide();
      await this.loadGroups();
    });
  },
};

/* ------------------------------------------------------------ import wizard */
const ImportWizard = {
  info: null,
  bound: false,
  bind() {
    this.bound = true;
    const dz = $('#dropzone');
    $('#importFile').addEventListener('change', e => e.target.files[0] && this.upload(e.target.files[0]));
    ['dragenter', 'dragover'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.add('drag'); }));
    ['dragleave', 'drop'].forEach(ev => dz.addEventListener(ev, e => { e.preventDefault(); dz.classList.remove('drag'); }));
    dz.addEventListener('drop', e => e.dataTransfer.files[0] && this.upload(e.dataTransfer.files[0]));
    $('#importCommit').addEventListener('click', e => this.commit(e.currentTarget));
  },
  open() {
    if (!this.bound) this.bind();
    this.info = null;
    $('#importFile').value = '';
    $('#importNewGroup').value = '';
    $('#importUpdate').checked = false;
    $('#importGroup').innerHTML = Meta.groupOptions('', '— None —');
    this.step(1);
    bootstrap.Modal.getOrCreateInstance($('#importModal')).show();
  },
  step(n) {
    $$('#importModal .step').forEach(s => {
      const i = Number(s.dataset.step);
      s.classList.toggle('active', i === n);
      s.classList.toggle('done', i < n);
    });
    $$('#importModal [data-pane]').forEach(p => p.classList.toggle('d-none', Number(p.dataset.pane) !== n));
    $('#importCommit').classList.toggle('d-none', n !== 2);
    $('#importCancel').textContent = n === 3 ? 'Close' : 'Cancel';
  },
  async upload(file) {
    const fd = new FormData();
    fd.append('file', file);
    $('#dropzone').innerHTML = '<div class="spinner-border text-primary"></div><div class="mt-2 fw-600">Reading file…</div>';
    try {
      this.info = await api('POST', '/api/contacts/import/preview', fd);
      this.renderMapping();
      this.step(2);
    } catch (err) {
      toast(err.message, 'error');
    } finally {
      $('#dropzone').innerHTML = `<i class="bi bi-cloud-arrow-up"></i><div class="fw-600 mt-2">Drop your Excel or CSV file here</div>
        <div class="small text-muted">or click to browse · .xlsx, .xlsm, .csv · max 16 MB</div>
        <input type="file" id="importFile" accept=".xlsx,.xlsm,.csv,.txt" hidden>`;
      $('#importFile').addEventListener('change', e => e.target.files[0] && this.upload(e.target.files[0]));
    }
  },
  renderMapping() {
    const i = this.info;
    $('#importFileName').textContent = i.filename;
    $('#importRowCount').textContent = `${num(i.total_rows)} rows · ${i.columns.length} columns`;
    const fields = [['email', 'E-mail column *'], ['name', 'Full name'], ['first_name', 'First name'], ['last_name', 'Last name'], ['company', 'Company']];
    $('#importMapping').innerHTML = fields.map(([key, label]) => `
      <div class="col-md-${key === 'email' ? 12 : 3}"><label class="form-label">${label}
        ${key === 'email' && i.mapping.email ? '<span class="badge text-bg-success ms-1">auto-detected</span>' : ''}</label>
        <select class="form-select form-select-sm" data-map="${key}"><option value="">— ${key === 'email' ? 'Select column' : 'Not used'} —</option>
        ${i.columns.map(c => `<option ${i.mapping[key] === c ? 'selected' : ''}>${esc(c)}</option>`).join('')}</select></div>`).join('');
    $('#importPreview').innerHTML = `<thead><tr>${i.columns.map(c => `<th>${esc(c)}</th>`).join('')}</tr></thead>
      <tbody>${i.rows.map(r => `<tr>${r.map(v => `<td class="text-nowrap">${esc(v)}</td>`).join('')}</tr>`).join('')}</tbody>`;
    if (!i.mapping.email) toast('Could not detect the e-mail column automatically - please select it.', 'warning');
  },
  async commit(btn) {
    const mapping = {};
    $$('[data-map]').forEach(s => { mapping[s.dataset.map] = s.value; });
    if (!mapping.email) return toast('Select the column that contains e-mail addresses.', 'warning');
    await withButton(btn, async () => {
      const r = await POST('/api/contacts/import/commit', {
        token: this.info.token, filename: this.info.filename, mapping,
        group_id: $('#importGroup').value, new_group: $('#importNewGroup').value.trim(), update_existing: $('#importUpdate').checked,
      });
      const s = r.summary;
      const tile = (v, l, tone = '') => `<div class="col-6 col-md-3"><div class="summary-tile"><div class="v ${tone}">${num(v)}</div><div class="l">${l}</div></div></div>`;
      $('#importResult').innerHTML = `
        <div class="text-center mb-4"><div class="confirm-icon tone-green mx-auto"><i class="bi bi-check2-all"></i></div>
          <h5 class="fw-bold">Import finished</h5><div class="text-muted">${num(s.imported)} new contact(s) added from ${num(s.total_rows)} rows.</div></div>
        <div class="row g-3 mb-3">${tile(s.imported, 'New contacts', 'text-success')}${tile(s.already_existing, 'Already existed')}
          ${tile(s.duplicates_in_file, 'Duplicates in file')}${tile(s.invalid, 'Invalid addresses', s.invalid ? 'text-danger' : '')}</div>
        ${s.added_to_group ? `<div class="alert alert-info small py-2"><i class="bi bi-folder-check"></i> ${num(s.added_to_group)} contact(s) added to the group.</div>` : ''}
        ${s.updated ? `<div class="alert alert-info small py-2">${num(s.updated)} existing contact(s) updated.</div>` : ''}
        ${s.invalid_samples.length ? `<div class="small-caps mb-2">Invalid rows (first ${s.invalid_samples.length})</div>
          <div class="border rounded-3 small" style="max-height:160px;overflow:auto"><table class="table table-sm mb-0">
          ${s.invalid_samples.map(x => `<tr><td class="text-muted" style="width:80px">Row ${x.row}</td><td class="mono">${esc(x.value)}</td></tr>`).join('')}</table></div>` : ''}`;
      this.step(3);
      if (App.current === 'contacts') { await Meta.load(); ContactsPage.loadContacts(); ContactsPage.loadGroups(); }
    });
  },
};

/* ======================================================================= CAMPAIGNS */
const CampaignsPage = {
  bound: false,
  async load() {
    if (!this.bound) {
      this.bound = true;
      $('#campaignSearch').addEventListener('input', debounce(() => this.refresh()));
      $('#campaignStatus').addEventListener('change', () => this.refresh());
    }
    $('#campaignList').innerHTML = '<div class="p-4"><div class="skeleton mb-3"></div><div class="skeleton mb-3"></div><div class="skeleton"></div></div>';
    await this.refresh();
  },
  async refresh(silent = false) {
    const d = await GET('/api/campaigns?' + qs({ q: $('#campaignSearch').value.trim(), status: $('#campaignStatus').value }), { silent });
    const filtered = $('#campaignSearch').value || $('#campaignStatus').value;
    $('#campaignList').innerHTML = d.items.length ? d.items.map(c => this.row(c)).join('')
      : filtered ? emptyState('search', 'No matching campaigns', 'Try another search or status.')
        : emptyState('megaphone', 'No campaigns yet', 'A campaign is one email sent automatically to a list of contacts, one by one.',
          '<a href="#campaigns/new" class="btn btn-primary"><i class="bi bi-plus-lg"></i>Create campaign</a>');
    this.bindRowActions($('#campaignList'), () => this.refresh());
  },
  row(c, compact = false) {
    const p = c.progress;
    const w = c.worker;
    let notice = '';
    if (c.status === 'paused' && c.pause_reason && c.pause_reason !== 'Paused by user') {
      notice = `<div class="notice notice-warn"><i class="bi bi-exclamation-triangle"></i><span>${esc(c.pause_reason)}</span></div>`;
    } else if (c.status === 'running' && w && w.message) {
      notice = `<div class="notice notice-info"><i class="bi bi-${w.state === 'sending' ? 'send' : 'clock'}"></i><span>${esc(w.message)}${w.next_at ? ' · next ' + untilText(w.next_at) : ''}</span></div>`;
    }
    const btn = (action, icon, label, cls) => `<button class="btn btn-sm ${cls}" data-action="${action}" data-id="${c.id}" data-name="${esc(c.name)}"><i class="bi bi-${icon}"></i>${label}</button>`;
    const actions = [];
    if (c.status === 'running') actions.push(btn('pause', 'pause-fill', 'Pause', 'btn-soft-warning'), btn('stop', 'stop-fill', 'Stop', 'btn-soft-danger'));
    if (c.status === 'paused') actions.push(btn('resume', 'play-fill', 'Resume', 'btn-soft-success'), btn('stop', 'stop-fill', 'Stop', 'btn-soft-danger'));
    if (['draft', 'stopped'].includes(c.status)) actions.push(btn('start', 'play-fill', c.status === 'draft' ? 'Start' : 'Start again', 'btn-soft-success'));
    if (!compact) {
      if (c.status !== 'running') actions.push(`<a class="btn btn-sm btn-light" href="#campaigns/${c.id}"><i class="bi bi-pencil"></i>Edit</a>`);
      actions.push(`<div class="dropdown"><button class="btn btn-sm btn-light btn-icon" data-bs-toggle="dropdown"><i class="bi bi-three-dots"></i></button>
        <ul class="dropdown-menu dropdown-menu-end">
          <li><a class="dropdown-item" href="#" data-action="recipients" data-id="${c.id}" data-name="${esc(c.name)}"><i class="bi bi-people me-2"></i>Recipients</a></li>
          <li><a class="dropdown-item" href="#logs?campaign_id=${c.id}"><i class="bi bi-journal-text me-2"></i>View logs</a></li>
          ${p.failed ? `<li><a class="dropdown-item" href="#" data-action="retry" data-id="${c.id}" data-name="${esc(c.name)}"><i class="bi bi-arrow-repeat me-2"></i>Retry failed (${p.failed})</a></li>` : ''}
          <li><a class="dropdown-item" href="#" data-action="duplicate" data-id="${c.id}" data-name="${esc(c.name)}"><i class="bi bi-copy me-2"></i>Duplicate</a></li>
          ${c.status !== 'running' ? `<li><hr class="dropdown-divider"></li><li><a class="dropdown-item text-danger" href="#" data-action="delete" data-id="${c.id}" data-name="${esc(c.name)}"><i class="bi bi-trash me-2"></i>Delete</a></li>` : ''}
        </ul></div>`);
    } else {
      actions.push(`<a class="btn btn-sm btn-light btn-icon" href="#campaigns/${c.id}" title="Open"><i class="bi bi-arrow-right"></i></a>`);
    }
    return `<div class="campaign-row">
      <div class="min-w-0">
        <div class="d-flex align-items-center gap-2 mb-1"><a class="title text-truncate" href="#campaigns/${c.id}">${esc(c.name)}</a>${badge(c.status)}</div>
        <div class="sub">${[c.subject !== undefined ? esc(c.subject || 'No subject') : '', c.account_name ? `<i class="bi bi-envelope"></i> ${esc(c.account_name)}` : ''].filter(Boolean).join(' · ')}</div>
        ${notice}
      </div>
      <div>
        <div class="d-flex justify-content-between flex-wrap column-gap-2 small mb-1"><span class="fw-600">${p.percent}%</span>
          <span class="text-muted">${num(p.sent)} sent · ${num(p.pending)} pending · ${num(p.failed)} failed</span></div>
        ${progressStack(p)}
        <div class="small text-muted mt-1">${num(p.recipients)} recipients${p.not_queued && c.status !== 'draft' ? ` · ${num(p.not_queued)} not queued` : ''}${p.suppressed ? ` · ${num(p.suppressed)} suppressed` : ''}</div>
      </div>
      <div class="actions">${actions.join('')}</div>
    </div>`;
  },
  bindRowActions(root, after) {
    $$('[data-action]', root).forEach(el => el.addEventListener('click', e => {
      e.preventDefault();
      this.action(el.dataset.action, Number(el.dataset.id), el.dataset.name, el).then(after);
    }));
  },
  async action(action, id, name, el) {
    const confirms = {
      start: { title: `Start "${name}"?`, text: 'Emails will be sent automatically one by one, using your interval, batch and daily-limit settings. Make sure every recipient has agreed to receive your emails.', ok: 'Start sending', tone: 'success', icon: 'play-fill' },
      stop: { title: `Stop "${name}"?`, text: 'All unsent emails are cancelled. Already-sent recipients will never be e-mailed twice; you can start the campaign again later to send the rest.', ok: 'Stop campaign', tone: 'danger', icon: 'stop-fill' },
      delete: { title: `Delete "${name}"?`, text: 'The campaign, its recipient list and queue are deleted. Sending history stays in the logs.', ok: 'Delete', tone: 'danger', icon: 'trash' },
      retry: { title: 'Retry failed emails?', text: 'Failed messages are put back in the queue. Bounced and unsubscribed contacts are skipped.', ok: 'Re-queue', tone: 'warning', icon: 'arrow-repeat' },
    };
    if (action === 'recipients') return RecipientsModal.open(id, name);
    if (confirms[action] && !await confirmDialog(confirms[action])) return;
    const urls = { start: 'start', pause: 'pause', resume: 'resume', stop: 'stop', retry: 'retry-failed', duplicate: 'duplicate' };
    await withButton(el.tagName === 'BUTTON' ? el : null, async () => {
      const r = action === 'delete' ? await DEL(`/api/campaigns/${id}`) : await POST(`/api/campaigns/${id}/${urls[action]}`);
      toast(r.message);
      if (action === 'duplicate' && r.id) location.hash = `#campaigns/${r.id}`;
    });
  },
};

/* ------------------------------------------------------------ recipients modal */
const RecipientsModal = {
  state: { id: null, page: 1, q: '', status: '' },
  bound: false,
  open(id, name) {
    if (!this.bound) {
      this.bound = true;
      $('#recSearch').addEventListener('input', debounce(e => { this.state.q = e.target.value; this.state.page = 1; this.load(); }));
      $('#recStatus').addEventListener('change', e => { this.state.status = e.target.value; this.state.page = 1; this.load(); });
      $('#recCheckAll').addEventListener('change', e => $$('#recRows input[data-id]').forEach(cb => { cb.checked = e.target.checked; }));
      $('#recRemoveSel').addEventListener('click', e => this.remove(e.currentTarget));
    }
    this.state = { id, page: 1, q: '', status: '' };
    $('#recSearch').value = '';
    $('#recStatus').value = '';
    $('#recipientsTitle').textContent = `Recipients · ${name}`;
    bootstrap.Modal.getOrCreateInstance($('#recipientsModal')).show();
    this.load();
  },
  async load() {
    $('#recRows').innerHTML = loadingRows(7, 3);
    const d = await GET(`/api/campaigns/${this.state.id}/recipients?` + qs({ page: this.state.page, per_page: 50, q: this.state.q, status: this.state.status }), { silent: true });
    $('#recCheckAll').checked = false;
    $('#recRows').innerHTML = d.items.length ? d.items.map(r => `<tr>
      <td><input type="checkbox" class="form-check-input" data-id="${r.contact_id}"></td>
      <td><div class="fw-600">${esc(r.email)}</div><div class="small text-muted">${esc(r.name || '')}</div></td>
      <td>${badge(r.contact_status)}</td>
      <td>${r.queue_status ? badge(r.queue_status) : '<span class="small text-muted">not queued</span>'}${r.next_attempt_at && r.queue_status === 'pending' ? `<div class="small text-muted">retry ${untilText(r.next_attempt_at)}</div>` : ''}</td>
      <td>${r.retry_count || 0}</td><td class="small text-nowrap">${fmtDate(r.sent_at)}</td>
      <td class="small text-danger truncate" title="${esc(r.last_error || '')}">${esc(r.last_error || '')}</td></tr>`).join('')
      : `<tr><td colspan="7">${emptyState('people', 'No recipients', 'Edit the campaign to add contacts or groups.')}</td></tr>`;
    pager($('#recPager'), d, p => { this.state.page = p; this.load(); });
  },
  async remove(btn) {
    const ids = $$('#recRows input[data-id]:checked').map(cb => Number(cb.dataset.id));
    if (!ids.length) return toast('Select recipients to remove.', 'warning');
    const modalEl = $('#recipientsModal');
    const modal = bootstrap.Modal.getOrCreateInstance(modalEl);
    await new Promise(r => { modalEl.addEventListener('hidden.bs.modal', r, { once: true }); modal.hide(); });
    const ok = await confirmDialog({ title: `Remove ${ids.length} recipient(s)?`, text: 'Unsent emails to them are removed from the queue. Recipients who were already e-mailed stay for history.', ok: 'Remove', tone: 'danger', icon: 'person-x' });
    modal.show();
    if (!ok) return;
    await withButton(btn, async () => {
      toast((await POST(`/api/campaigns/${this.state.id}/recipients/remove`, { contact_ids: ids })).message);
      await this.load();
      App.refreshCurrent();
    });
  },
};

/* ======================================================================= CAMPAIGN EDITOR */
const EditorPage = {
  editor: null,
  id: null,
  campaign: null,
  lastFocus: null,
  bound: false,
  bind() {
    this.bound = true;
    this.editor = new EmailEditor($('#campaignEditor'));
    $('#varChips').insertAdjacentHTML('beforeend', PERSONALIZATION_VARS.map(([v, l]) => `<span class="var-chip" data-var="${v}" title="${l}">${v}</span>`).join(''));
    const subject = $('#campaignForm [name=subject]');
    subject.addEventListener('focus', () => { this.lastFocus = subject; });
    [this.editor.visual, this.editor.html, this.editor.text].forEach(el => el.addEventListener('focus', () => { this.lastFocus = null; }));
    $$('#varChips [data-var]').forEach(ch => ch.addEventListener('mousedown', e => {
      e.preventDefault();
      if (this.lastFocus === subject) insertAtCursor(subject, ch.dataset.var);
      else this.editor.insertVariable(ch.dataset.var);
    }));
    $('#campaignForm').addEventListener('submit', e => { e.preventDefault(); this.save(e.submitter); });
    $('#btnSaveStart').addEventListener('click', e => this.save(e.currentTarget, true));
    $('#btnPreview').addEventListener('click', () => PreviewModal.open(this.content()));
    $('#btnTest').addEventListener('click', () => TestModal.open(this.content()));
    $('#btnSaveTemplate').addEventListener('click', e => this.saveAsTemplate(e.currentTarget));
    $('#btnViewRecipients').addEventListener('click', () => RecipientsModal.open(this.id, this.campaign.name));
    $('#editorTemplate').addEventListener('change', e => this.applyTemplate(e.target.value));
    $('#recAll').addEventListener('change', () => this.updateRecipientCount());
  },
  async load(params, id) {
    if (!this.bound) this.bind();
    this.id = id && id !== 'new' ? Number(id) : null;
    const form = $('#campaignForm');
    form.reset();
    this.campaign = null;
    await Meta.load();
    const [groups, contacts] = await Promise.all([GET('/api/groups', { silent: true }), GET('/api/contacts?per_page=5&status=active', { silent: true })]);
    this.groups = groups.items;
    this.activeCount = contacts.counts.active || 0;
    $('#recAllCount').textContent = `(${num(this.activeCount)})`;
    $('[name=smtp_account_id]', form).innerHTML = '<option value="">Default account</option>' +
      Meta.data.accounts.map(a => `<option value="${a.id}">${esc(a.name)} · ${esc(a.from_email)}${a.is_active ? '' : ' (disabled)'}</option>`).join('');
    $('#editorTemplate').innerHTML = '<option value="">— Blank —</option>' + Meta.data.templates.map(t => `<option value="${t.id}">${esc(t.name)}</option>`).join('');
    $('#recGroups').innerHTML = this.groups.length ? this.groups.map(g => `
      <div class="form-check"><input class="form-check-input" type="checkbox" value="${g.id}" id="rg${g.id}" data-active="${g.active_members}">
      <label class="form-check-label" for="rg${g.id}">${esc(g.name)} <span class="text-muted small">(${num(g.active_members)} active)</span></label></div>`).join('')
      : '<div class="small text-muted">No groups yet — <a href="#contacts">create one</a> or use all active contacts.</div>';
    $$('#recGroups input').forEach(cb => cb.addEventListener('change', () => this.updateRecipientCount()));

    if (this.id) {
      const { item } = await GET(`/api/campaigns/${this.id}`);
      this.campaign = item;
      fillForm(form, item);
      $('[name=smtp_account_id]', form).value = item.smtp_account_id || '';
      this.editor.setValue(item);
      $('#editorStatus').innerHTML = badge(item.status);
      $('#btnViewRecipients').classList.remove('d-none');
      $('#btnSaveStart').innerHTML = item.status === 'paused' ? '<i class="bi bi-play-fill"></i>Save &amp; resume sending' : '<i class="bi bi-play-fill"></i>Save &amp; start sending';
      App.setTitle(item.name, 'Edit campaign');
      if (item.status === 'running') toast('This campaign is running. Pause it to edit.', 'info');
    } else {
      this.editor.setValue({ body_html: '<p>Hi {{first_name|there}},</p><p></p><p>Best regards,<br>Your Name</p>' });
      $('#editorStatus').innerHTML = badge('draft', 'new');
      $('#btnViewRecipients').classList.add('d-none');
      $('#btnSaveStart').innerHTML = '<i class="bi bi-play-fill"></i>Save &amp; start sending';
      App.setTitle('New campaign', 'Write your email and choose recipients');
      const tpl = params.get('template');
      if (tpl) { $('#editorTemplate').value = tpl; await this.applyTemplate(tpl, true); }
    }
    this.updateRecipientCount();
  },
  updateRecipientCount() {
    const existing = this.campaign ? this.campaign.progress.recipients : 0;
    let extra = '';
    if ($('#recAll').checked) extra = ` + up to ${num(this.activeCount)}`;
    else {
      const n = $$('#recGroups input:checked').reduce((s, cb) => s + Number(cb.dataset.active), 0);
      if (n) extra = ` + up to ${num(n)}`;
    }
    $('#recipientCount').textContent = existing ? `${num(existing)}${extra}` : (extra ? extra.replace(' + ', '') : '0');
  },
  content() {
    const f = formData($('#campaignForm'));
    return { campaign_id: this.id, name: f.name, subject: f.subject, smtp_account_id: f.smtp_account_id || null,
      include_unsubscribe: f.include_unsubscribe, ...this.editor.getValue() };
  },
  async applyTemplate(id, silent) {
    if (!id) return;
    const { items } = await GET('/api/templates', { silent: true });
    const t = items.find(x => String(x.id) === String(id));
    if (!t) return;
    const cur = this.editor.getValue();
    if (!silent && (cur.body_html.replace(/<[^>]+>|\s|Hi \{\{first_name\|there\}\},|Best regards,|Your Name/g, '') || cur.body_text) &&
        !await confirmDialog({ title: 'Replace current content?', text: `Load template <strong>${esc(t.name)}</strong>? The current subject and body will be replaced.`, ok: 'Load template', icon: 'file-earmark-richtext' })) {
      $('#editorTemplate').value = '';
      return;
    }
    const subj = $('#campaignForm [name=subject]');
    if (t.subject) subj.value = t.subject;
    this.editor.setValue(t);
    this.templateId = t.id;
  },
  validate(c, forStart) {
    if (!c.name.trim()) throw new Error('Enter a campaign name.');
    if (forStart && !c.subject.trim()) throw new Error('Enter an email subject.');
    if (forStart && !c.body_html.trim() && !c.body_text.trim()) throw new Error('Write the email body.');
  },
  async save(btn, andStart = false) {
    const c = this.content();
    try { this.validate(c, andStart); } catch (err) { return toast(err.message, 'warning'); }
    if (this.campaign && this.campaign.status === 'running') return toast('Pause the campaign before editing it.', 'warning');
    const body = { ...c, template_id: $('#editorTemplate').value || this.templateId || null,
      recipients: { all_active: $('#recAll').checked, group_ids: $$('#recGroups input:checked').map(cb => Number(cb.value)) } };
    if (andStart) {
      const resume = this.campaign && this.campaign.status === 'paused';
      if (!await confirmDialog({ title: resume ? 'Save and resume sending?' : 'Save and start sending?', text: 'Emails will be sent automatically one by one according to your automation settings. Only send to contacts who have agreed to receive your emails.', ok: resume ? 'Resume' : 'Start sending', tone: 'success', icon: 'play-fill' })) return;
    }
    await withButton(btn, async () => {
      let id = this.id;
      if (id) await PUT(`/api/campaigns/${id}`, body);
      else id = (await POST('/api/campaigns', body)).id;
      if (andStart) {
        const action = this.campaign && this.campaign.status === 'paused' ? 'resume' : 'start';
        try {
          toast((await POST(`/api/campaigns/${id}/${action}`)).message);
          location.hash = '#campaigns';
          return;
        } catch (err) {
          toast(`Saved, but could not start: ${err.message}`, 'error');
        }
      } else {
        toast('Campaign saved.');
      }
      if (!this.id) { history.replaceState(null, '', `#campaigns/${id}`); }
      await this.load(new URLSearchParams(), id);
    });
  },
  async saveAsTemplate(btn) {
    const c = this.content();
    if (!c.body_html && !c.body_text) return toast('Write the email body first.', 'warning');
    const name = prompt('Template name', c.name || 'New template');
    if (!name) return;
    await withButton(btn, async () => {
      const r = await POST('/api/templates', { name, subject: c.subject, body_html: c.body_html, body_text: c.body_text });
      toast(r.message);
    });
  },
};

/* ------------------------------------------------------------ preview / test */
const PreviewModal = {
  content: null,
  bound: false,
  async contactOptions(select) {
    const d = await GET('/api/contacts?per_page=50&status=active', { silent: true });
    select.innerHTML = '<option value="">Sample contact (Jane Doe)</option>' +
      d.items.map(c => `<option value="${c.id}">${esc(c.name ? `${c.name} <${c.email}>` : c.email)}</option>`).join('');
  },
  async open(content) {
    if (!this.bound) {
      this.bound = true;
      $('#previewContact').addEventListener('change', () => this.render());
      $$('[data-preview-mode]').forEach(b => b.addEventListener('click', () => {
        $$('[data-preview-mode]').forEach(x => x.classList.toggle('active', x === b));
        const m = b.dataset.previewMode;
        $('#previewFrame').classList.toggle('d-none', m === 'text');
        $('#previewText').classList.toggle('d-none', m !== 'text');
        $('#previewFrame').classList.toggle('mobile', m === 'mobile');
      }));
    }
    this.content = content;
    await this.contactOptions($('#previewContact'));
    await this.render();
    bootstrap.Modal.getOrCreateInstance($('#previewModal')).show();
  },
  async render() {
    try {
      const r = await POST('/api/campaigns/preview', { ...this.content, contact_id: $('#previewContact').value || null });
      $('#previewTo').textContent = r.to;
      $('#previewSubject').textContent = r.subject || '(no subject)';
      $('#previewFrame').srcdoc = r.html
        ? `<base target="_blank"><style>body{font-family:Arial,sans-serif;margin:20px;color:#1f2937;line-height:1.55}img{max-width:100%}</style>${r.html}`
        : `<pre style="white-space:pre-wrap;font-family:Arial,sans-serif;margin:20px">${esc(r.text)}</pre>`;
      $('#previewText').textContent = r.text;
    } catch (err) { toast(err.message, 'error'); }
  },
};

const TestModal = {
  content: null,
  bound: false,
  async open(content) {
    if (!this.bound) {
      this.bound = true;
      $('#testForm').addEventListener('submit', e => { e.preventDefault(); this.send(e.submitter); });
    }
    this.content = content;
    await PreviewModal.contactOptions($('#testContact'));
    const last = localStorage.getItem('lastTestEmail');
    if (last && !$('#testForm [name=to]').value) $('#testForm [name=to]').value = last;
    bootstrap.Modal.getOrCreateInstance($('#testModal')).show();
  },
  async send(btn) {
    const f = formData($('#testForm'));
    if (!f.to) return toast('Enter an e-mail address.', 'warning');
    await withButton(btn, async () => {
      const r = await POST('/api/campaigns/test', { ...this.content, to: f.to, contact_id: f.contact_id || null });
      localStorage.setItem('lastTestEmail', f.to);
      toast(r.message);
      bootstrap.Modal.getInstance($('#testModal')).hide();
    });
  },
};

/* ======================================================================= TEMPLATES */
const TemplatesPage = {
  editor: null,
  bound: false,
  items: [],
  bind() {
    this.bound = true;
    this.editor = new EmailEditor($('#templateEditor'));
    $('#btnNewTemplate').addEventListener('click', () => this.open());
    $('#templateForm').addEventListener('submit', e => { e.preventDefault(); this.save(e.submitter); });
  },
  async load() {
    if (!this.bound) this.bind();
    const d = await GET('/api/templates');
    this.items = d.items;
    $('#templateGrid').innerHTML = d.items.length ? d.items.map(t => `
      <div class="col-md-6 col-xl-4"><div class="card h-100">
        <div class="card-body d-flex flex-column">
          <div class="d-flex gap-3 mb-2"><div class="tone-violet" style="width:42px;height:42px;border-radius:12px;display:grid;place-items:center;flex-shrink:0"><i class="bi bi-file-earmark-richtext"></i></div>
            <div class="min-w-0"><div class="fw-bold text-truncate">${esc(t.name)}</div><div class="small text-muted text-truncate">${esc(t.subject || 'No subject')}</div></div></div>
          <div class="small text-muted flex-grow-1 mb-3" style="display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden">${esc((t.body_text || t.body_html || '').replace(/<[^>]+>/g, ' ').replace(/\s+/g, ' ').slice(0, 220))}</div>
          <div class="d-flex gap-2 align-items-center">
            <a class="btn btn-sm btn-soft-primary" href="#campaigns/new?template=${t.id}"><i class="bi bi-megaphone"></i>Use</a>
            <button class="btn btn-sm btn-light" data-edit-tpl="${t.id}"><i class="bi bi-pencil"></i>Edit</button>
            <button class="btn btn-sm btn-soft-danger btn-icon ms-auto" data-del-tpl="${t.id}" title="Delete"><i class="bi bi-trash"></i></button>
          </div>
          <div class="small text-muted mt-2">Updated ${timeAgo(t.updated_at)}</div>
        </div></div></div>`).join('')
      : `<div class="col-12"><div class="card">${emptyState('file-earmark-richtext', 'No templates yet', 'Save reusable emails and load them into any campaign.', '<button class="btn btn-primary" onclick="TemplatesPage.open()"><i class="bi bi-plus-lg"></i>New template</button>')}</div></div>`;
    $$('[data-edit-tpl]').forEach(b => b.addEventListener('click', () => this.open(this.items.find(t => t.id === Number(b.dataset.editTpl)))));
    $$('[data-del-tpl]').forEach(b => b.addEventListener('click', async () => {
      const t = this.items.find(x => x.id === Number(b.dataset.delTpl));
      if (!await confirmDialog({ title: `Delete "${t.name}"?`, text: 'Campaigns created from this template are not affected.', ok: 'Delete', tone: 'danger', icon: 'trash' })) return;
      await withButton(b, async () => { toast((await DEL(`/api/templates/${t.id}`)).message); await this.load(); });
    }));
  },
  open(t) {
    if (!this.bound) this.bind();
    const form = $('#templateForm');
    form.reset();
    form.id.value = t ? t.id : '';
    if (t) fillForm(form, t);
    this.editor.setValue(t || {});
    $('#templateModalTitle').textContent = t ? 'Edit template' : 'New template';
    bootstrap.Modal.getOrCreateInstance($('#templateModal')).show();
  },
  async save(btn) {
    const f = formData($('#templateForm'));
    const body = { name: f.name, subject: f.subject, ...this.editor.getValue() };
    await withButton(btn, async () => {
      const r = f.id ? await PUT(`/api/templates/${f.id}`, body) : await POST('/api/templates', body);
      toast(r.message);
      bootstrap.Modal.getInstance($('#templateModal')).hide();
      await this.load();
    });
  },
};

/* ======================================================================= AUTOMATION */
const AutomationPage = {
  bound: false,
  async load() {
    if (!this.bound) this.bind();
    const d = await GET('/api/automation/status');
    this.fillSettings(d.settings);
    this.render(d);
  },
  bind() {
    this.bound = true;
    const days = [[1, 'Mon'], [2, 'Tue'], [3, 'Wed'], [4, 'Thu'], [5, 'Fri'], [6, 'Sat'], [7, 'Sun']];
    $('#schedDays').innerHTML = days.map(([v, l]) => `<input type="checkbox" class="btn-check" id="day${v}" value="${v}" autocomplete="off">
      <label class="btn btn-sm btn-outline-primary" for="day${v}">${l}</label>`).join('');
    $('#schedEnabled').addEventListener('change', () => this.toggleSched());
    $('#settingsForm').addEventListener('submit', e => { e.preventDefault(); this.save(e.submitter); });
  },
  toggleSched() {
    $('#schedFields').style.opacity = $('#schedEnabled').checked ? 1 : .45;
    $$('#schedFields input').forEach(i => { i.disabled = !$('#schedEnabled').checked; });
  },
  fillSettings(s) {
    const form = $('#settingsForm');
    fillForm(form, s);
    if (s.interval_seconds % 60 === 0 && s.interval_seconds >= 60) {
      $('#intervalValue').value = s.interval_seconds / 60;
      $('#intervalUnit').value = '60';
    } else {
      $('#intervalValue').value = s.interval_seconds;
      $('#intervalUnit').value = '1';
    }
    const days = String(s.schedule_days || '').split(',');
    $$('#schedDays input').forEach(cb => { cb.checked = days.includes(cb.value); });
    this.toggleSched();
  },
  async save(btn) {
    const f = formData($('#settingsForm'));
    f.interval_seconds = Math.round(Number($('#intervalValue').value) * Number($('#intervalUnit').value));
    f.schedule_days = $$('#schedDays input:checked').map(cb => Number(cb.value));
    if (f.interval_seconds < 5 && !await confirmDialog({ title: 'Very short interval', text: 'Sending faster than one email every 5 seconds can trigger provider rate limits or spam filters. Continue?', ok: 'Save anyway', tone: 'warning', icon: 'exclamation-triangle' })) return;
    await withButton(btn, async () => {
      const r = await PUT('/api/automation/settings', f);
      this.fillSettings(r.settings);
      toast(r.message);
      this.refresh(true);
    });
  },
  async refresh(silent = true) {
    this.render(await GET('/api/automation/status', { silent }));
  },
  render(d) {
    App.updateWorker(d.worker, d.campaigns.filter(c => c.status === 'running').length);
    const s = d.settings;
    $('#scheduleState').innerHTML = s.schedule_enabled
      ? (d.schedule_open ? '<span class="dot green me-1"></span>Inside sending window' : '<span class="dot amber me-1"></span>Outside sending window — waiting')
      : '<span class="dot green me-1"></span>Sending any time';
    $('#automationCampaigns').innerHTML = d.campaigns.length ? d.campaigns.map(c => CampaignsPage.row(c)).join('')
      : emptyState('lightning-charge', 'Nothing to automate yet', 'Create a campaign, then start it here.', '<a href="#campaigns/new" class="btn btn-primary"><i class="bi bi-plus-lg"></i>New campaign</a>');
    CampaignsPage.bindRowActions($('#automationCampaigns'), () => this.refresh());
    $('#automationAccounts').innerHTML = d.accounts.length ? d.accounts.map(a => {
      const pct = Math.min(100, a.sent_today * 100 / Math.max(a.effective_limit, 1));
      return `<div class="mb-3"><div class="d-flex justify-content-between small mb-1">
          <span class="fw-600">${esc(a.name)} <span class="text-muted fw-normal">· ${esc(a.from_email)}</span>${a.is_active ? '' : ' <span class="badge text-bg-secondary">disabled</span>'}</span>
          <span>${num(a.sent_today)} / ${num(a.effective_limit)} today</span></div>
        <div class="progress quota-bar"><div class="progress-bar" style="width:${pct}%;${pct >= 100 ? 'background:#ef4444' : ''}"></div></div>
        ${a.last_error ? `<div class="small text-danger mt-1"><i class="bi bi-exclamation-circle"></i> ${esc(a.last_error)}</div>` : ''}
        <div class="small text-muted mt-1">Last send: ${a.last_sent_at ? timeAgo(a.last_sent_at) : 'never'}</div></div>`;
    }).join('') : `<div class="small text-muted">No sending accounts. <a href="#accounts">Add one</a>.</div>`;
  },
};

/* ======================================================================= LOGS */
const LogsPage = {
  state: { page: 1, per_page: 50 },
  bound: false,
  async load(params) {
    if (!this.bound) {
      this.bound = true;
      const reload = () => { this.state.page = 1; this.refresh(false); };
      $('#logSearch').addEventListener('input', debounce(reload));
      ['#logStatus', '#logCampaign', '#logFrom', '#logTo'].forEach(s => $(s).addEventListener('change', reload));
      $('#btnExportLogs').addEventListener('click', () => { download('/api/logs/export?' + qs(this.filters())); toast('Preparing Excel export…', 'info'); });
    }
    await Meta.load();
    const cur = params.get('campaign_id') || $('#logCampaign').value;
    $('#logCampaign').innerHTML = '<option value="">All campaigns</option>' + Meta.data.campaigns.map(c => `<option value="${c.id}" ${String(c.id) === String(cur) ? 'selected' : ''}>${esc(c.name)}</option>`).join('');
    this.state.page = 1;
    $('#logRows').innerHTML = loadingRows(7);
    await this.refresh(false);
  },
  filters() {
    return { q: $('#logSearch').value.trim(), status: $('#logStatus').value, campaign_id: $('#logCampaign').value, date_from: $('#logFrom').value, date_to: $('#logTo').value };
  },
  async refresh(silent = true) {
    const d = await GET('/api/logs?' + qs({ ...this.filters(), page: this.state.page, per_page: this.state.per_page }), { silent });
    const c = d.counts;
    $('#logCounts').innerHTML = ['sent', 'failed', 'retry', 'test'].map(s => `<span class="small">${badge(s, `${STATUS_LABEL[s] || s}: ${num(c[s] || 0)}`)}</span>`).join('');
    $('#logRows').innerHTML = d.items.length ? d.items.map(l => `<tr>
      <td><div class="fw-600">${esc(l.recipient_email)}</div>${l.sender ? `<div class="small text-muted">via ${esc(l.sender)}</div>` : ''}</td>
      <td class="truncate" style="max-width:180px">${esc(l.campaign_name || '—')}</td>
      <td class="truncate" style="max-width:220px" title="${esc(l.subject || '')}">${esc(l.subject || '—')}</td>
      <td class="small text-nowrap">${fmtDate(l.created_at)}</td>
      <td>${badge(l.status, STATUS_LABEL[l.status])}</td>
      <td class="text-center">${l.retry_count}</td>
      <td class="small text-danger truncate" style="max-width:260px" title="${esc(l.error_message || '')}">${esc(l.error_message || '')}</td></tr>`).join('')
      : `<tr><td colspan="7">${emptyState('journal-text', 'No log entries', 'Every sending attempt is recorded here.')}</td></tr>`;
    pager($('#logPager'), d, p => { this.state.page = p; this.refresh(false); });
  },
};

/* ======================================================================= ACCOUNTS */
const AccountsPage = {
  bound: false,
  info: {},
  async load(params) {
    if (!this.bound) {
      this.bound = true;
      $$('[data-new-account]').forEach(b => b.addEventListener('click', () => this.open(null, b.dataset.newAccount)));
      $('#accountForm').addEventListener('submit', e => { e.preventDefault(); this.save(e.submitter); });
    }
    if (params.get('oauth_ok')) { toast('Google account connected successfully.'); history.replaceState(null, '', '#accounts'); }
    if (params.get('oauth_error')) { toast('Google connection failed: ' + params.get('oauth_error'), 'error'); history.replaceState(null, '', '#accounts'); }
    await this.refresh();
  },
  async refresh() {
    const d = await GET('/api/accounts');
    this.info = d;
    this.items = d.items;
    $('#accountGrid').innerHTML = d.items.length ? d.items.map(a => {
      const gmailApi = a.provider === 'gmail_api';
      const pct = Math.min(100, a.sent_today * 100 / Math.max(a.effective_limit, 1));
      const connected = gmailApi ? a.oauth_connected : a.has_password || !a.username;
      return `<div class="col-md-6 col-xxl-4"><div class="card account-card">
        <div class="d-flex gap-3 align-items-start mb-3">
          <div class="provider-icon ${gmailApi ? 'tone-indigo' : (a.host || '').includes('gmail') ? 'tone-red' : 'tone-slate'}"><i class="bi bi-${gmailApi ? 'shield-lock' : (a.host || '').includes('gmail') ? 'google' : 'hdd-network'}"></i></div>
          <div class="min-w-0 flex-grow-1">
            <div class="fw-bold text-truncate">${esc(a.name)} ${a.is_default ? '<span class="badge text-bg-primary ms-1">Default</span>' : ''}</div>
            <div class="small text-muted text-truncate">${esc(a.from_name ? `${a.from_name} <${a.from_email}>` : a.from_email)}</div>
          </div>
          ${a.is_active ? badge(connected ? 'active' : 'paused', connected ? 'ready' : 'not connected') : badge('stopped', 'disabled')}
        </div>
        <div class="small text-muted mb-2">${gmailApi ? 'Gmail API · OAuth 2.0' : `SMTP · ${esc(a.host)}:${a.port} · ${esc(a.security.toUpperCase())}`}${a.credential_source === 'env' ? ' · <span class="chip">from .env</span>' : ''}</div>
        <div class="d-flex justify-content-between small mb-1"><span>Today</span><span>${num(a.sent_today)} / ${num(a.effective_limit)}</span></div>
        <div class="progress quota-bar mb-2"><div class="progress-bar" style="width:${pct}%"></div></div>
        ${a.last_error ? `<div class="small text-danger mb-2"><i class="bi bi-exclamation-circle"></i> ${esc(a.last_error)}</div>` : ''}
        <div class="small text-muted mb-3">${a.last_verified_at ? `Verified ${timeAgo(a.last_verified_at)}` : 'Not verified yet'}</div>
        <div class="d-flex flex-wrap gap-2 mt-auto">
          ${gmailApi ? (a.oauth_connected
            ? `<button class="btn btn-sm btn-light" data-acc="disconnect" data-id="${a.id}"><i class="bi bi-plug"></i>Disconnect</button>`
            : `<a class="btn btn-sm btn-primary" href="/oauth/google/start/${a.id}"><i class="bi bi-google"></i>Connect with Google</a>`) : ''}
          <button class="btn btn-sm btn-soft-primary" data-acc="test" data-id="${a.id}"><i class="bi bi-plug"></i>Test connection</button>
          <button class="btn btn-sm btn-light" data-acc="edit" data-id="${a.id}"><i class="bi bi-pencil"></i>Edit</button>
          ${a.is_default ? '' : `<button class="btn btn-sm btn-light" data-acc="default" data-id="${a.id}"><i class="bi bi-star"></i>Make default</button>`}
          ${a.credential_source === 'env' ? '' : `<button class="btn btn-sm btn-soft-danger btn-icon ms-auto" data-acc="delete" data-id="${a.id}" title="Delete"><i class="bi bi-trash"></i></button>`}
        </div></div></div>`;
    }).join('') : `<div class="col-12"><div class="card">${emptyState('envelope-at', 'No sending account yet', 'Connect Gmail or any SMTP server below. Nothing can be sent until an account is configured.')}</div></div>`;
    $$('[data-acc]').forEach(b => b.addEventListener('click', () => this.action(b.dataset.acc, Number(b.dataset.id), b)));
  },
  async action(action, id, btn) {
    const a = this.items.find(x => x.id === id);
    if (action === 'edit') return this.open(a);
    if (action === 'delete' && !await confirmDialog({ title: `Delete "${a.name}"?`, text: 'Its stored credentials are removed. Campaigns using it will fall back to the default account.', ok: 'Delete', tone: 'danger', icon: 'trash' })) return;
    await withButton(btn, async () => {
      const r = action === 'delete' ? await DEL(`/api/accounts/${id}`)
        : await POST(`/api/accounts/${id}/${action === 'default' ? 'default' : action}`);
      toast(r.message);
      await this.refresh();
    });
  },
  open(a, preset) {
    const form = $('#accountForm');
    form.reset();
    form.id.value = '';
    const provider = a ? a.provider : (preset === 'gmail_api' ? 'gmail_api' : 'smtp');
    form.provider.value = provider;
    $('#accActive').checked = true;
    if (a) {
      fillForm(form, a);
      form.password.value = '';
    } else if (preset === 'gmail_smtp') {
      fillForm(form, { name: 'Gmail', host: 'smtp.gmail.com', port: 587, security: 'starttls', daily_limit: 400 });
    } else if (preset === 'gmail_api') {
      fillForm(form, { name: 'Gmail (API)', daily_limit: 400 });
    } else {
      fillForm(form, { port: 587, security: 'starttls', daily_limit: 300 });
    }
    const isEnv = a && a.credential_source === 'env';
    $('#smtpFields').classList.toggle('d-none', provider !== 'smtp');
    $$('#accountForm input, #accountForm select').forEach(el => {
      el.disabled = isEnv && !['name', 'daily_limit', 'is_active', 'reply_to', 'id', 'provider'].includes(el.name);
    });
    $('#pwHint').textContent = a && a.has_password ? 'Leave empty to keep the current password.' : (preset === 'gmail_smtp' || (a && (a.host || '').includes('gmail')) ? 'Use a 16-character Google App Password, not your Gmail password.' : '');
    const gmailSmtp = preset === 'gmail_smtp' || (a && (a.host || '').includes('gmail'));
    let help = '';
    if (isEnv) help = '<div class="alert alert-secondary small py-2 mb-0"><i class="bi bi-file-earmark-lock"></i> Connection settings and password for this account come from your <span class="mono">.env</span> file (SMTP_*). Edit .env and restart to change them.</div>';
    else if (provider === 'gmail_api') help = `<div class="help-box"><strong>Gmail API setup</strong><ol>
        <li>In Google Cloud Console create a project and enable the <strong>Gmail API</strong>.</li>
        <li>Configure the OAuth consent screen (External, add yourself as a test user).</li>
        <li>Create an OAuth client ID of type <strong>Web application</strong> with redirect URI <code>${esc(this.info.redirect_uri || '')}</code>.</li>
        <li>Download the JSON and save it as <code>${esc(this.info.client_secrets_file || 'credentials.json')}</code> in the project folder.</li>
        <li>Save this account, then click <strong>Connect with Google</strong>.</li></ol>
        ${this.info.gmail_api_available ? '<div class="mt-2 text-success"><i class="bi bi-check-circle"></i> OAuth client file found.</div>' : '<div class="mt-2 text-danger"><i class="bi bi-x-circle"></i> OAuth client file not found yet.</div>'}</div>`;
    else if (gmailSmtp) help = `<div class="help-box"><strong>Gmail App Password</strong><ol>
        <li>Turn on <strong>2-Step Verification</strong> for your Google account.</li>
        <li>Open <strong>myaccount.google.com/apppasswords</strong> and create an app password named "Email Automation".</li>
        <li>Paste the 16-character password below (spaces are removed automatically). Username = your full Gmail address.</li></ol></div>`;
    $('#accountHelp').innerHTML = help;
    $('#accountModalTitle').textContent = a ? `Edit · ${a.name}` : provider === 'gmail_api' ? 'Add Gmail API account' : gmailSmtp ? 'Add Gmail (App Password)' : 'Add SMTP account';
    if (!a && gmailSmtp) {
      form.from_email.addEventListener('input', () => { form.username.value = form.from_email.value; }, { once: false });
    }
    bootstrap.Modal.getOrCreateInstance($('#accountModal')).show();
  },
  async save(btn) {
    const f = formData($('#accountForm'));
    await withButton(btn, async () => {
      const r = f.id ? await PUT(`/api/accounts/${f.id}`, f) : await POST('/api/accounts', f);
      toast(r.message);
      bootstrap.Modal.getInstance($('#accountModal')).hide();
      await this.refresh();
      if (!f.id && f.provider === 'gmail_api') toast('Now click "Connect with Google" on the new account.', 'info', 7000);
      else if (!f.id) toast('Click "Test connection" to verify the account.', 'info');
    });
  },
};
