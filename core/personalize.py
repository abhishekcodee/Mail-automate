"""Template personalisation: {{name}}, {{email}}, {{first_name|there}} ..."""
import html
import json
import re

VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*(?:\|\s*([^}]*?)\s*)?\}\}")

# Values inserted as-is in HTML attributes/links (already URL-safe)
_URL_KEYS = {"unsubscribe_url"}

UNSUB_HTML = (
    '<div style="margin-top:32px;padding-top:16px;border-top:1px solid #e5e7eb;'
    'font-family:Arial,sans-serif;font-size:12px;color:#6b7280;text-align:center">'
    "You are receiving this email because you are a contact of ours. "
    '<a href="{{unsubscribe_url}}" style="color:#6b7280;text-decoration:underline">Unsubscribe</a>'
    "</div>"
)
UNSUB_TEXT = "\n\n--\nTo stop receiving these emails, unsubscribe here: {{unsubscribe_url}}\n"


def _snake(key):
    key = re.sub(r"[^0-9a-zA-Z]+", "_", str(key).strip().lower()).strip("_")
    return key or "field"


def contact_context(contact, unsubscribe_link=""):
    custom = {}
    raw = contact.get("custom_fields")
    if raw:
        try:
            custom = json.loads(raw) if isinstance(raw, str) else dict(raw)
        except (ValueError, TypeError):
            custom = {}
    first = (contact.get("first_name") or "").strip()
    last = (contact.get("last_name") or "").strip()
    name = (contact.get("name") or "").strip() or " ".join(p for p in (first, last) if p)
    if not first and name:
        first = name.split()[0]
    ctx = {_snake(k): "" if v is None else str(v) for k, v in custom.items()}
    ctx.update(
        email=contact.get("email") or "",
        name=name,
        first_name=first,
        last_name=last,
        company=(contact.get("company") or "").strip(),
        unsubscribe_url=unsubscribe_link,
    )
    return ctx


def render(template, ctx, escape_html=False):
    if not template:
        return ""

    def repl(match):
        key = match.group(1).lower()
        value = ctx.get(key) or (match.group(2) or "")
        if escape_html and key not in _URL_KEYS:
            return html.escape(value)
        if escape_html:
            return html.escape(value, quote=True)
        return value

    return VAR_RE.sub(repl, template)


def html_to_text(markup):
    if not markup:
        return ""
    text = re.sub(r"(?is)<(script|style|head).*?</\1>", "", markup)
    text = re.sub(r'(?is)<a\s[^>]*href=["\']([^"\']+)["\'][^>]*>(.*?)</a>', r"\2 (\1)", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|h[1-6]|li|tr|table)>", "\n", text)
    text = re.sub(r"(?i)<li[^>]*>", "• ", text)
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n\s*\n\s*\n+", "\n\n", text)
    return text.strip()


def build_email(subject, body_html, body_text, contact, include_unsubscribe, unsubscribe_link):
    """Return (subject, html_or_None, text) personalised for one contact."""
    body_html = (body_html or "").strip()
    body_text = (body_text or "").strip()

    if include_unsubscribe:
        if body_html and "unsubscribe_url" not in body_html:
            if re.search(r"(?i)</body>", body_html):
                body_html = re.sub(r"(?i)</body>", UNSUB_HTML + "</body>", body_html, count=1)
            else:
                body_html += UNSUB_HTML
        if body_text and "unsubscribe_url" not in body_text:
            body_text += UNSUB_TEXT

    ctx = contact_context(contact, unsubscribe_link)
    out_subject = render(subject, ctx).replace("\r", " ").replace("\n", " ").strip()
    out_html = render(body_html, ctx, escape_html=True) if body_html else None
    if body_text:
        out_text = render(body_text, ctx)
    else:
        out_text = html_to_text(out_html)
    return out_subject, out_html, out_text


SAMPLE_CONTACT = {
    "id": 0,
    "email": "jane.doe@example.com",
    "name": "Jane Doe",
    "first_name": "Jane",
    "last_name": "Doe",
    "company": "Example Ltd",
    "custom_fields": None,
}
