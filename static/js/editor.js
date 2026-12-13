/* Email body editor: Visual (WYSIWYG) · HTML source · Plain text. */
'use strict';

const PERSONALIZATION_VARS = [
  ['{{first_name}}', 'First name'], ['{{name}}', 'Full name'], ['{{email}}', 'E-mail'],
  ['{{company}}', 'Company'], ['{{unsubscribe_url}}', 'Unsubscribe link'],
];

class EmailEditor {
  constructor(container) {
    this.root = container;
    this.mode = 'visual';
    this.lastTarget = null;
    this.root.innerHTML = `
      <div class="editor-shell">
        <div class="editor-tabs">
          <button type="button" data-mode="visual" class="active"><i class="bi bi-brush"></i> Visual</button>
          <button type="button" data-mode="html"><i class="bi bi-code-slash"></i> HTML source</button>
          <button type="button" data-mode="text"><i class="bi bi-text-left"></i> Plain text</button>
        </div>
        <div class="editor-toolbar" data-toolbar>
          <button type="button" class="btn" data-cmd="bold" title="Bold"><i class="bi bi-type-bold"></i></button>
          <button type="button" class="btn" data-cmd="italic" title="Italic"><i class="bi bi-type-italic"></i></button>
          <button type="button" class="btn" data-cmd="underline" title="Underline"><i class="bi bi-type-underline"></i></button>
          <span class="sep"></span>
          <button type="button" class="btn" data-block="h2" title="Heading"><i class="bi bi-type-h2"></i></button>
          <button type="button" class="btn" data-block="p" title="Paragraph"><i class="bi bi-paragraph"></i></button>
          <button type="button" class="btn" data-cmd="insertUnorderedList" title="Bulleted list"><i class="bi bi-list-ul"></i></button>
          <button type="button" class="btn" data-cmd="insertOrderedList" title="Numbered list"><i class="bi bi-list-ol"></i></button>
          <span class="sep"></span>
          <button type="button" class="btn" data-cmd="justifyLeft" title="Align left"><i class="bi bi-text-left"></i></button>
          <button type="button" class="btn" data-cmd="justifyCenter" title="Center"><i class="bi bi-text-center"></i></button>
          <span class="sep"></span>
          <button type="button" class="btn" data-action="link" title="Insert link"><i class="bi bi-link-45deg"></i></button>
          <button type="button" class="btn" data-action="button" title="Insert button"><i class="bi bi-hand-index"></i></button>
          <button type="button" class="btn" data-action="image" title="Insert image from URL"><i class="bi bi-image"></i></button>
          <button type="button" class="btn" data-action="hr" title="Divider"><i class="bi bi-hr"></i></button>
          <span class="sep"></span>
          <button type="button" class="btn" data-cmd="removeFormat" title="Clear formatting"><i class="bi bi-eraser"></i></button>
          <button type="button" class="btn" data-cmd="undo" title="Undo"><i class="bi bi-arrow-counterclockwise"></i></button>
          <button type="button" class="btn" data-cmd="redo" title="Redo"><i class="bi bi-arrow-clockwise"></i></button>
        </div>
        <div data-pane="visual"><div class="editor-visual" contenteditable="true" data-placeholder="Write your email… Use the variables above to personalise it."></div></div>
        <div data-pane="html" class="d-none"><textarea class="form-control editor-code" spellcheck="false" placeholder="<p>Hello {{first_name}},</p>"></textarea></div>
        <div data-pane="text" class="d-none">
          <textarea class="form-control editor-code" placeholder="Optional plain-text version. Leave empty to generate it automatically from the HTML body. If there is no HTML body, the email is sent as plain text."></textarea>
        </div>
        <div class="px-3 py-2 small text-muted border-top" data-hint></div>
      </div>`;
    this.visual = $('.editor-visual', this.root);
    this.html = $('[data-pane="html"] textarea', this.root);
    this.text = $('[data-pane="text"] textarea', this.root);
    this.toolbar = $('[data-toolbar]', this.root);
    this.hint = $('[data-hint]', this.root);
    this.fullDocument = false;

    $$('.editor-tabs button', this.root).forEach(b => b.addEventListener('click', () => this.setMode(b.dataset.mode)));
    [this.visual, this.html, this.text].forEach(el => el.addEventListener('focus', () => { this.lastTarget = el; }));
    this.visual.addEventListener('blur', () => this.saveSelection());
    this.visual.addEventListener('keyup', () => this.saveSelection());
    this.visual.addEventListener('mouseup', () => this.saveSelection());

    $$('[data-cmd]', this.toolbar).forEach(b => b.addEventListener('mousedown', e => {
      e.preventDefault();
      document.execCommand(b.dataset.cmd, false, null);
    }));
    $$('[data-block]', this.toolbar).forEach(b => b.addEventListener('mousedown', e => {
      e.preventDefault();
      document.execCommand('formatBlock', false, b.dataset.block);
    }));
    $$('[data-action]', this.toolbar).forEach(b => b.addEventListener('mousedown', e => {
      e.preventDefault();
      this.action(b.dataset.action);
    }));
    this.updateHint();
  }

  saveSelection() {
    const sel = window.getSelection();
    if (sel.rangeCount && this.visual.contains(sel.anchorNode)) this.range = sel.getRangeAt(0).cloneRange();
  }

  restoreSelection() {
    this.visual.focus();
    if (this.range) {
      const sel = window.getSelection();
      sel.removeAllRanges();
      sel.addRange(this.range);
    }
  }

  action(name) {
    const insert = html => { this.restoreSelection(); document.execCommand('insertHTML', false, html); this.saveSelection(); };
    if (name === 'link') {
      const url = prompt('Link URL (https://…)', 'https://');
      if (!url || url === 'https://') return;
      const sel = window.getSelection().toString();
      insert(`<a href="${esc(url)}" style="color:#4f46e5">${esc(sel || url)}</a>`);
    } else if (name === 'button') {
      const label = prompt('Button text', 'Book a call');
      if (!label) return;
      const url = prompt('Button link (https://…)', 'https://');
      if (!url) return;
      insert(`<p><a href="${esc(url)}" style="display:inline-block;background:#4f46e5;color:#ffffff;padding:12px 22px;border-radius:8px;text-decoration:none;font-weight:600">${esc(label)}</a></p>`);
    } else if (name === 'image') {
      const url = prompt('Image URL (must be publicly accessible, https://…)', 'https://');
      if (!url || url === 'https://') return;
      insert(`<img src="${esc(url)}" alt="" style="max-width:100%;height:auto">`);
    } else if (name === 'hr') {
      insert('<hr style="border:0;border-top:1px solid #e5e7eb;margin:24px 0">');
    }
  }

  setMode(mode) {
    if (mode === this.mode) return;
    if (this.mode === 'html') this.fullDocument = /<html|<body|<style|<table/i.test(this.html.value);
    if (mode === 'visual' && this.fullDocument) {
      toast('This body is a full HTML document (tables/styles). Edit it in HTML source to keep the layout intact.', 'info');
      return;
    }
    if (this.mode === 'visual') this.html.value = this.cleanVisual();   // visual -> html
    if (mode === 'visual') this.visual.innerHTML = this.html.value;      // html -> visual
    this.show(mode);
  }

  show(mode) {
    this.mode = mode;
    $$('.editor-tabs button', this.root).forEach(b => b.classList.toggle('active', b.dataset.mode === mode));
    $$('[data-pane]', this.root).forEach(p => p.classList.toggle('d-none', p.dataset.pane !== mode));
    this.toolbar.classList.toggle('d-none', mode !== 'visual');
    this.lastTarget = mode === 'visual' ? this.visual : mode === 'html' ? this.html : this.text;
    this.updateHint();
  }

  updateHint() {
    const hints = {
      visual: '<i class="bi bi-info-circle"></i> Formatting is converted to email-safe HTML. Personalise with variables such as {{first_name}}; add a fallback with {{first_name|there}}.',
      html: '<i class="bi bi-code-slash"></i> Paste or write raw HTML. Inline styles work best in email clients.',
      text: '<i class="bi bi-text-left"></i> Plain-text alternative for clients that do not display HTML.',
    };
    this.hint.innerHTML = hints[this.mode].replace(/\{\{/g, '<span class="mono">{{').replace(/\}\}/g, '}}</span>');
  }

  cleanVisual() {
    const html = this.visual.innerHTML.trim();
    if (html === '<br>' || html === '<p><br></p>') return '';
    return html;
  }

  insertVariable(token) {
    const target = this.lastTarget || (this.mode === 'visual' ? this.visual : this.mode === 'html' ? this.html : this.text);
    if (target === this.visual) {
      this.restoreSelection();
      document.execCommand('insertText', false, token);
      this.saveSelection();
    } else {
      insertAtCursor(target, token);
    }
  }


  setValue({ body_html = '', body_text = '' } = {}) {
    body_html = body_html || '';
    body_text = body_text || '';
    this.html.value = body_html;
    this.text.value = body_text;
    this.fullDocument = /<html|<body|<style|<table/i.test(body_html);
    this.visual.innerHTML = this.fullDocument ? '' : body_html;
    this.range = null;
    this.show(this.fullDocument ? 'html' : (!body_html && body_text ? 'text' : 'visual'));
  }

  getValue() {
    const bodyHtml = this.mode === 'visual' ? this.cleanVisual() : this.html.value.trim();
    return { body_html: bodyHtml, body_text: this.text.value.trim() };
  }
}

function insertAtCursor(input, token) {
  input.focus();
  const start = input.selectionStart ?? input.value.length;
  const end = input.selectionEnd ?? input.value.length;
  input.value = input.value.slice(0, start) + token + input.value.slice(end);
  input.selectionStart = input.selectionEnd = start + token.length;
  input.dispatchEvent(new Event('input', { bubbles: true }));
}
