/* Hash router, live polling and global status. */
'use strict';

const PAGES = {
  dashboard: { el: 'dashboard', title: 'Dashboard', subtitle: 'Overview of your contacts, campaigns and sending activity', ctrl: DashboardPage, poll: 4000 },
  contacts: { el: 'contacts', title: 'Contacts', subtitle: 'Import, validate and organise your audience', ctrl: ContactsPage },
  campaigns: { el: 'campaigns', title: 'Campaigns', subtitle: 'Create, launch and monitor email campaigns', ctrl: CampaignsPage, poll: 3000 },
  editor: { el: 'editor', title: 'Campaign', subtitle: '', ctrl: EditorPage, nav: 'campaigns' },
  templates: { el: 'templates', title: 'Templates', subtitle: 'Reusable email content', ctrl: TemplatesPage },
  automation: { el: 'automation', title: 'Automation', subtitle: 'Start, pause, resume or stop sending and tune the sending rules', ctrl: AutomationPage, poll: 2500 },
  logs: { el: 'logs', title: 'Email Logs', subtitle: 'Complete sending history for every recipient', ctrl: LogsPage, poll: 5000 },
  accounts: { el: 'accounts', title: 'Email Accounts', subtitle: 'Connect Gmail or an SMTP server to send from', ctrl: AccountsPage },
};

const App = {
  current: null,
  timer: null,

  init() {
    Theme.init();
    window.addEventListener('hashchange', () => this.route());
    document.addEventListener('visibilitychange', () => { if (!document.hidden) this.refreshCurrent(); });
    this.route();
    this.pollBackground();
    setInterval(() => this.pollBackground(), 10000);
  },

  parse() {
    const raw = location.hash.replace(/^#\/?/, '') || 'dashboard';
    const [path, query = ''] = raw.split('?');
    const parts = path.split('/').filter(Boolean);
    let key = parts[0] || 'dashboard';
    let arg = null;
    if (key === 'campaigns' && parts[1]) { key = 'editor'; arg = parts[1]; }
    if (!PAGES[key]) key = 'dashboard';
    return { key, arg, params: new URLSearchParams(query) };
  },

  async route() {
    const { key, arg, params } = this.parse();
    const page = PAGES[key];
    this.current = key;
    clearInterval(this.timer);
    document.body.classList.remove('sidebar-open');
    $$('.page').forEach(p => p.classList.toggle('active', p.id === `page-${page.el}`));
    $$('[data-nav]').forEach(a => a.classList.toggle('active', a.dataset.nav === (page.nav || key)));
    this.setTitle(page.title, page.subtitle);
    window.scrollTo(0, 0);
    try {
      await page.ctrl.load(params, arg);
    } catch (err) {
      toast(err.message, 'error');
    }
    if (page.poll && page.ctrl.refresh) {
      this.timer = setInterval(() => {
        if (document.hidden || this.current !== key || document.querySelector('.modal.show')) return;
        page.ctrl.refresh(true).catch(() => {});
      }, page.poll);
    }
  },

  refreshCurrent() {
    const page = PAGES[this.current];
    if (page && page.ctrl.refresh) page.ctrl.refresh(true).catch(() => {});
  },

  setTitle(title, subtitle) {
    $('#pageTitle').textContent = title;
    $('#pageSubtitle').textContent = subtitle || '';
    document.title = `${title} · Email Automation`;
  },

  async pollBackground() {
    if (document.hidden || ['dashboard', 'automation'].includes(this.current)) return;
    try {
      const d = await GET('/api/automation/status', { silent: true });
      this.updateWorker(d.worker, d.campaigns.filter(c => c.status === 'running').length);
    } catch (_) { /* ignore */ }
  },

  updateWorker(w, running) {
    const pill = $('#workerPill');
    let dot = 'red', text = 'Worker offline';
    if (w && w.alive && w.has_lock) {
      if (running > 0) {
        dot = w.schedule_open ? 'green pulse' : 'amber';
        text = w.schedule_open ? `Sending · ${running} running` : 'Waiting for schedule';
      } else { dot = 'green'; text = 'Worker idle'; }
    } else if (w && w.alive) {
      dot = 'amber'; text = 'Another instance is sending';
    }
    pill.innerHTML = `<span class="dot ${dot}"></span><span>${esc(text)}</span>`;
    pill.title = w && w.last_error ? `Last worker error: ${w.last_error}` : 'Background sending worker';
    const badgeEl = $('#navRunning');
    badgeEl.textContent = running || '';
    badgeEl.classList.toggle('d-none', !running);
  },
};

document.addEventListener('DOMContentLoaded', () => App.init());
