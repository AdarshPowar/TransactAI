"""Public, same-origin privacy and deletion resources. No analytics or cookies."""
import re
from html import escape
from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import HTMLResponse, Response

router = APIRouter(tags=["Privacy"])
_HEADERS = {
    "Cache-Control": "no-store",
    "Content-Security-Policy": "default-src 'none'; connect-src 'self'; script-src 'self'; "
                               "style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
    "Referrer-Policy": "no-referrer",
    "X-Content-Type-Options": "nosniff",
}
_POLICY = Path(__file__).with_name("privacy.txt").read_text(encoding="utf-8").strip().split("\n\n")


def validate_label(value: str):
    if (not value.strip() or len(value) > 64 or re.search(
            r"[@₹:\r\n]|https?://|\d{4}|\b(?:otp|inr|rs|debited|credited|balance|utr)\b", value, re.I)):
        raise HTTPException(422, "Use a short label without account or payment details.")


def _page(title, content):
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title}</title><style>
body{{max-width:42rem;margin:3rem auto;padding:0 1.2rem;font:1.05rem/1.6 system-ui;color:#162941}}
h1,h2{{line-height:1.2}} h2{{margin-top:2rem;font-size:1.25rem}}
a{{color:#125581}} label,input,button{{display:block;font:inherit}}
input,button{{margin:.35rem 0 1.2rem;padding:.65rem;border:1px solid #687786;border-radius:6px}}
input{{box-sizing:border-box;width:100%}}button{{background:#992525;color:white;cursor:pointer}}
</style></head><body><main><h1>{title}</h1>{content}</main></body></html>""", headers=_HEADERS)


@router.get("/privacy", response_class=HTMLResponse)
def privacy_policy():
    body = ""
    for section in _POLICY[1:]:
        tag = "h2" if len(section) < 55 and not section.startswith("Updated") else "p"
        body += f"<{tag}>{escape(section)}</{tag}>"
    return _page(_POLICY[0], body.replace("/delete-account", '<a href="/delete-account">/delete-account</a>'))


@router.get("/delete-account", response_class=HTMLResponse)
def deletion_page():
    return _page("Delete your TransactAI account", """
<p>This permanently deletes your account, transaction history, corrections, budgets and sign-in
sessions from the active service. Your phone's SMS inbox is unaffected. Backup copies, if any,
may remain until they expire. This cannot be undone.</p>
<p><a href="/privacy">TransactAI Privacy Policy</a></p>
<noscript>Enable JavaScript or use Delete account in the app's Profile screen.</noscript>
<form method="post" id="erase">
<label>Email<input id="email" type="email" required autocomplete="username"></label>
<label>Current password<input id="password" type="password" required autocomplete="current-password"></label>
<label>Type DELETE to confirm<input id="confirmation" required pattern="DELETE" autocomplete="off"></label>
<button>Permanently delete my account</button></form><p role="status" id="result"></p>
<script src="/delete-account.js" defer></script>""")


@router.get("/delete-account.js", include_in_schema=False)
def deletion_script():
    return Response("""
const form = document.getElementById('erase');
const result = document.getElementById('result');
async function send(action, data, access) {
  const headers = {'Content-Type':'application/json'};
  if (access) headers.Authorization = 'Bearer ' + access;
  const res = await fetch('/auth/auth/' + action, {method:'POST', headers,
    credentials:'omit', redirect:'error', cache:'no-store', body:JSON.stringify(data)});
  if (!res.ok) throw Error();
  return res.json();
}
form.addEventListener('submit', async event => {
  event.preventDefault();
  const button = form.querySelector('button');
  if (button.disabled) return;
  button.disabled = true;
  const password = form.querySelector('#password').value;
  const confirmation = form.querySelector('#confirmation').value;
  const email = form.querySelector('#email').value.trim();
  form.reset();
  result.textContent = 'Checking your request…';
  try {
    const session = await send('login', {email, password});
    if (!session.access_token) throw Error();
    const reply = await send('delete-account', {password, confirmation}, session.access_token);
    if (reply.status !== 'deleted') throw Error();
    form.remove();
    result.textContent = 'Your TransactAI account has been deleted.';
  } catch {
    result.textContent = 'Could not confirm deletion. Check your credentials and connection or contact support.';
    button.disabled = false;
  }
});
""", media_type="application/javascript", headers=_HEADERS)
