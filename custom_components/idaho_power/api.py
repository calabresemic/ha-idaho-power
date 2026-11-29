"""Small async client for Idaho Power's My Account web API (unofficial)."""

from __future__ import annotations

import asyncio
from datetime import date, datetime
import html
import io
import logging
import re
import time
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from http.cookies import SimpleCookie
from typing import Any
from urllib.parse import urljoin, urlsplit

import aiohttp
from yarl import URL

_LOGGER = logging.getLogger(__name__)

TOOLS_URL = "https://tools.idahopower.com"
API_URL = "https://api.idahopower.com"
USER_AGENT = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/142.0.0.0 Safari/537.36")

_FORM_RE = re.compile(r"<form\b[^>]*>(.*?)</form>", re.I | re.S)
_INPUT_RE = re.compile(r"<input\b[^>]*>", re.I)
_ATTR_RE = re.compile(r"""([\w:-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""")
_TOKEN_RE = re.compile(r"""data-access-token\s*=\s*["']([^"']+)["']""", re.I)


class IdahoPowerError(Exception):
    """Generic API error."""


class IdahoPowerAuthError(IdahoPowerError):
    """Username, password or verification code rejected."""


class IdahoPowerTwoFactorRequired(IdahoPowerError):
    """Idaho Power wants an authenticator code before finishing sign-in."""


def _attrs(tag: str) -> dict[str, str]:
    return {m.group(1).lower(): html.unescape(m.group(2) if m.group(2) is not None else m.group(3))
            for m in _ATTR_RE.finditer(tag)}


def parse_forms(page: str) -> list[tuple[dict[str, str], dict[str, str]]]:
    """Return [(form_attrs, {input_name: value})] for every form in the page."""
    forms = []
    for match in _FORM_RE.finditer(page):
        open_tag = page[match.start(): page.index(">", match.start()) + 1]
        fields: dict[str, str] = {}
        for tag in _INPUT_RE.findall(match.group(1)):
            a = _attrs(tag)
            if "name" in a and a.get("type", "text").lower() not in ("checkbox", "submit") and a["name"] not in fields:
                fields[a["name"]] = a.get("value", "")
        forms.append((_attrs(open_tag), fields))
    return forms


def parse_access_token(page: str) -> str | None:
    m = _TOKEN_RE.search(page)
    return html.unescape(m.group(1)) if m else None


_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_ERROR_RE = re.compile(
    r"""<(div|span|ul|p)\b[^>]*class\s*=\s*["'][^"']*(?:danger|validation-summary-errors|field-validation-error|error)[^"']*["'][^>]*>(.*?)</\1>""",
    re.I | re.S)


def _text(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def page_title(page: str) -> str | None:
    m = _TITLE_RE.search(page)
    return _text(m.group(1)) if m else None


_HEADING_RE = re.compile(r"<(h1|h2)\b[^>]*>(.*?)</\1>", re.I | re.S)


def page_heading(page: str) -> str | None:
    m = _HEADING_RE.search(page)
    return _text(m.group(2))[:80] if m else None


def page_error(page: str) -> str | None:
    """Visible error text on a login page, e.g. 'Invalid username or password'."""
    for m in _ERROR_RE.finditer(page):
        if text := _text(m.group(2)):
            return text[:200]
    return None


# Places a bill-viewer page can point at the PDF, with a base score for each kind.
_HOP_RES = (
    ("frame", 5, re.compile(r"""<(?:iframe|frame|embed)\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.I)),
    ("object", 5, re.compile(r"""<object\b[^>]*\bdata\s*=\s*["']([^"']+)["']""", re.I)),
    ("refresh", 2, re.compile(r"""<meta\b[^>]*http-equiv\s*=\s*["']?refresh["']?[^>]*content\s*=\s*["'][^"']*url\s*=\s*([^"'>\s]+)""", re.I)),
    ("script-redirect", 2, re.compile(r"""(?:window\.)?location(?:\.href)?\s*=\s*["']([^"']+)["']""", re.I)),
    ("script-open", 2, re.compile(r"""window\.open\(\s*["']([^"']+)["']""", re.I)),
    ("link", 1, re.compile(r"""<a\b[^>]*\bhref\s*=\s*["']([^"']+)["']""", re.I)),
    ("script-string", 0, re.compile(r"""["']([^"'\s<>]*\.(?:aspx|ashx|pdf)(?:\?[^"'\s<>]*)?)["']""", re.I)),
)
_BILLISH_RE = re.compile(r"pdf|viewbill|getbill|showbill|billimage|billpdf|document|print", re.I)
_SKIP_RE = re.compile(
    r"(?:^|/)(?:default|index|home)\.(?:htm|html|aspx)$|log(?:in|out|off)|sign(?:in|out)|error|help|faq"
    r"|\.(?:css|js|png|gif|jpe?g|ico|svg|woff2?)$", re.I)
_SCRIPT_SRC_RE = re.compile(r"""<script\b[^>]*\bsrc\s*=\s*["']([^"']+)["']""", re.I)


def _path(url: str) -> str:
    """Path only (no host, query or fragment): queries carry account tokens."""
    return urlsplit(url).path or "/"


def hop_candidates(page: str) -> list[tuple[int, str, str]]:
    """Ranked (score, kind, url) places this page may lead to the PDF; best first."""
    found: dict[str, tuple[int, str]] = {}
    for kind, base, rx in _HOP_RES:
        for m in rx.finditer(page):
            url = html.unescape(m.group(1)).strip()
            if not url or url.startswith(("#", "javascript:", "mailto:")):
                continue
            path = _path(url)
            if _SKIP_RE.search(path) and not _BILLISH_RE.search(path):
                continue
            score = base + (10 if _BILLISH_RE.search(path) else 0)
            if url not in found or found[url][0] < score:
                found[url] = (score, kind)
    ranked = sorted(((sc, kind, url) for url, (sc, kind) in found.items()), key=lambda c: -c[0])
    return [c for c in ranked if c[0] >= 2]


def autosubmit_forms(page: str) -> list[tuple[dict[str, str], dict[str, str]]]:
    """Forms whose inputs are all hidden (the kind a page submits by itself)."""
    result = []
    for match in _FORM_RE.finditer(page):
        tags = _INPUT_RE.findall(match.group(1))
        named = [_attrs(t) for t in tags if "name" in _attrs(t)]
        if named and all(a.get("type", "text").lower() == "hidden" for a in named):
            open_tag = page[match.start(): page.index(">", match.start()) + 1]
            result.append((_attrs(open_tag), {a["name"]: a.get("value", "") for a in named}))
    return result


def page_outline(page: str) -> str:
    """Secret-free summary of a page for error messages: paths and field names only."""
    def uniq(items, limit=12):
        out = []
        for i in items:
            if i not in out:
                out.append(i)
        return out[:limit]
    frames = uniq(_path(html.unescape(m.group(1))) for _, _, rx in _HOP_RES[:2] for m in rx.finditer(page))
    scripts = uniq(_path(html.unescape(m.group(1))) for m in _SCRIPT_SRC_RE.finditer(page))
    links = uniq(_path(html.unescape(m.group(1))) for m in _HOP_RES[5][2].finditer(page)
                 if not m.group(1).startswith(("#", "javascript:", "mailto:")))
    strings = uniq(_path(html.unescape(m.group(1))) for m in _HOP_RES[6][2].finditer(page))
    forms = [(_path(a.get("action") or "") or "(self)", sorted(f)) for a, f in parse_forms(page)]
    return (f"frames={frames} scripts={scripts} links={links} url-strings={strings} forms={forms}"
            f" size={len(page)}")


def _where(url: str) -> str:
    """host + path only: query strings carry one-time codes, so never log them."""
    u = urlsplit(url)
    return f"{u.netloc}{u.path}"


TIMEOUT = aiohttp.ClientTimeout(total=30)
RETRY_DELAY = 3  # seconds before retrying a failed connection (e.g. a DNS timeout)


def new_cookie_jar() -> aiohttp.CookieJar:
    return aiohttp.CookieJar(quote_cookie=False)


def create_session() -> aiohttp.ClientSession:
    """Stand-alone session (used outside Home Assistant, e.g. for testing)."""
    return aiohttp.ClientSession(cookie_jar=new_cookie_jar())


@dataclass
class IdahoPowerData:
    account_id: int
    account_number: int
    address: str | None = None
    bill_to_date: float | None = None
    next_bill_low: float | None = None
    next_bill_high: float | None = None
    balance_due: float | None = None
    due_date: str | None = None
    is_past_due: bool | None = None
    past_due_amount: float | None = None
    autopay: bool | None = None
    last_bill: float | None = None
    last_bill_date: str | None = None
    last_year_bill: float | None = None
    last_year_bill_date: str | None = None
    last_payment: float | None = None
    last_payment_date: str | None = None
    last_bill_url: str | None = None
    # From the latest bill PDF (filled in by the coordinator)
    service_start: date | None = None
    service_end: date | None = None
    next_read: date | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class BillDates:
    service_start: date
    service_end: date
    next_read: date | None


_PERIOD_RE = re.compile(r"(\d{2}/\d{2}/\d{2})\s*-\s*(\d{2}/\d{2}/\d{2})\s*\(\d+\s*days?\)")
_NEXT_READ_RE = re.compile(r"Next Read Date\s+(\d{2}/\d{2}/\d{4})")


def parse_bill_pdf(content: bytes) -> BillDates:
    """Read the service period and Next Read Date from a bill PDF. Blocking: run in an executor."""
    from pypdf import PdfReader  # noqa: PLC0415  (imported here so it never loads in the event loop)

    try:
        reader = PdfReader(io.BytesIO(content))
        text = "\n".join(page.extract_text(extraction_mode="layout") for page in reader.pages)
    except Exception as err:  # pypdf raises many error types for damaged files
        raise IdahoPowerError(f"Couldn't read the bill PDF: {err.__class__.__name__}: {err}") from err
    period = _PERIOD_RE.search(text)
    if not period:
        raise IdahoPowerError("Bill PDF has no service period")
    nxt = _NEXT_READ_RE.search(text)
    return BillDates(
        service_start=datetime.strptime(period.group(1), "%m/%d/%y").date(),
        service_end=datetime.strptime(period.group(2), "%m/%d/%y").date(),
        next_read=datetime.strptime(nxt.group(1), "%m/%d/%Y").date() if nxt else None,
    )


class IdahoPowerClient:
    """Logs in through the website and calls the JSON endpoints it uses."""

    def __init__(self, session: aiohttp.ClientSession, username: str, password: str,
                 remembered: list[dict[str, Any]] | None = None,
                 tools_url: str = TOOLS_URL, api_url: str = API_URL) -> None:
        self._session = session
        self._username = username
        self._password = password
        self._remembered = list(remembered or [])
        self._tools = tools_url.rstrip("/")
        self._api = api_url.rstrip("/")
        self._token: str | None = None
        self._trace: list[str] = []
        self._pending: tuple[str, dict[str, str], dict[str, str]] | None = None
        self._submitted_login = False
        self._submitted_code = False

    # ------------------------------------------------------------------ login
    async def login(self) -> None:
        """Run the browser sign-in flow and capture the API access token.

        Raises IdahoPowerTwoFactorRequired when Idaho Power asks for an authenticator
        code; call submit_code() on the same client to finish signing in.
        """
        self._session.cookie_jar.clear()
        self._load_remembered()
        self._token = None
        self._trace = []
        self._pending = None
        self._submitted_login = self._submitted_code = False
        await self._traced(self._start())

    async def submit_code(self, code: str) -> None:
        """Finish a sign-in that stopped at the verification-code page."""
        if self._pending is None:
            raise IdahoPowerError("No sign-in is waiting for a verification code")
        url, attrs, fields = self._pending
        fields = {**fields, "TwoFactorCode": code.strip().replace(" ", ""), "RememberMachine": "true"}
        target = urljoin(url, attrs.get("action") or url)
        self._submitted_code = True
        self._note(f"code form -> POST {_where(target)} fields "
                   f"{sorted(k for k in fields if k != 'TwoFactorCode')}+TwoFactorCode")
        await self._traced(self._run_after(target, fields))

    @property
    def needs_code(self) -> bool:
        """True while a sign-in is stopped at the verification-code page."""
        return self._pending is not None

    async def _traced(self, coro) -> None:
        try:
            await coro
        except IdahoPowerTwoFactorRequired:
            raise
        except IdahoPowerError as err:
            # Attach the (secret-free) step trace so a plain WARNING line is enough to diagnose.
            raise type(err)(f"{err}. Steps: " + " | ".join(self._trace)) from err

    async def _start(self) -> None:
        await self._run(*await self._request("GET", f"{self._tools}/MyAccount"))

    async def _run_after(self, target: str, fields: dict[str, str]) -> None:
        await self._run(*await self._request("POST", target, fields))

    async def _run(self, page: str, url: str, status: int) -> None:
        for _ in range(8):
            token = parse_access_token(page)
            if token:
                self._note(f"finished: access token found ({len(token)} chars)")
                self._token = token
                self._pending = None
                return
            forms = parse_forms(page)

            code_form = next((f for f in forms if any("twofactor" in k.lower() for k in f[1])), None)
            if code_form:
                self._pending = (url, code_form[0], code_form[1])
                if self._submitted_code:
                    message = page_error(page) or "no message shown"
                    raise IdahoPowerAuthError(f"Idaho Power rejected the verification code: {message}")
                raise IdahoPowerTwoFactorRequired("Idaho Power is asking for an authenticator code")

            login = next((f for f in forms if "Password" in f[1]), None)
            if login:
                if self._submitted_login:
                    message = page_error(page)
                    if message:
                        raise IdahoPowerAuthError(f"Idaho Power rejected the sign-in: {message}")
                    raise IdahoPowerError(
                        f"Login form came back without an error message (HTTP {status}); "
                        "the sign-in page may have changed")
                attrs, fields = login
                hidden = sorted(k for k in fields if k not in ("Username", "Password"))
                fields.update(Username=self._username, Password=self._password,
                              RememberLogin="true", button="login")
                target = urljoin(url, attrs.get("action") or url)
                self._note(f"login form -> POST {_where(target)} fields {hidden}+Username,Password")
                self._submitted_login = True
                page, url, status = await self._request("POST", target, fields)
                continue

            auto = next((f for f in forms if "code" in f[1] or "id_token" in f[1]), None)
            if auto:  # OpenID Connect form_post hand-off back to tools.idahopower.com
                attrs, fields = auto
                page, url, status = await self._request("POST", urljoin(url, attrs["action"]), fields)
                continue

            # Signed in at the auth server but not handed back yet (e.g. landed on /Manage)
            page, url, status = await self._request("GET", f"{self._tools}/MyAccount")
            if parse_access_token(page) is None and not parse_forms(page):
                raise IdahoPowerError(f"Unexpected page during sign-in: {_where(url)} (HTTP {status})")
        raise IdahoPowerError("Sign-in did not finish (too many steps)")

    # -------------------------------------------------- remembered device cookie
    def remembered_cookies(self) -> list[dict[str, Any]]:
        """Persistent cookies (e.g. 'remember this device'), to save and reuse next time."""
        now = time.time()
        saved = []
        for m in self._session.cookie_jar:
            expires_at = None
            if m["max-age"]:
                try:
                    expires_at = now + int(m["max-age"])
                except ValueError:
                    pass
            elif m["expires"]:
                try:
                    expires_at = parsedate_to_datetime(m["expires"]).timestamp()
                except (TypeError, ValueError):
                    pass
            if expires_at and expires_at > now and m["domain"]:
                saved.append({"name": m.key, "value": m.value, "domain": m["domain"].lstrip("."),
                              "path": m["path"] or "/", "expires_at": int(expires_at)})
        return sorted(saved, key=lambda c: (c["domain"], c["name"]))

    def _load_remembered(self) -> None:
        now = time.time()
        loaded = []
        for c in self._remembered:
            remaining = int(c.get("expires_at", 0) - now)
            if remaining <= 0:
                continue
            jar = SimpleCookie()
            jar[c["name"]] = c["value"]
            jar[c["name"]]["path"] = c.get("path", "/")
            jar[c["name"]]["max-age"] = str(remaining)
            self._session.cookie_jar.update_cookies(jar, response_url=URL(f"https://{c['domain']}/"))
            loaded.append(c["name"])
        self._note(f"loaded remembered cookies {sorted(loaded)}")

    def _note(self, text: str) -> None:
        self._trace.append(text)
        _LOGGER.debug("Sign-in step: %s", text)

    async def _request(self, method: str, url: str, data: dict[str, str] | None = None) -> tuple[str, str, int]:
        for attempt in (1, 2):
            try:
                async with self._session.request(method, url, data=data, timeout=TIMEOUT,
                                                 headers={"User-Agent": USER_AGENT}) as resp:
                    page = await resp.text()
                    hops = "".join(f"{h.status} {_where(str(h.url))} -> " for h in resp.history)
                    self._note(f"{method} {_where(url)}: {hops}{resp.status} {_where(str(resp.url))}"
                               f" title={page_title(page)!r} forms={[sorted(f[1]) for f in parse_forms(page)]}")
                    return page, str(resp.url), resp.status
            except aiohttp.ClientConnectorError as err:  # DNS/connect failure: nothing was sent yet
                if attempt == 2:
                    raise
                self._note(f"{method} {_where(url)}: connection failed ({err.__class__.__name__}), retrying")
                await asyncio.sleep(RETRY_DELAY)
        raise AssertionError("unreachable")

    # -------------------------------------------------------------------- API
    async def _get(self, path: str, params: dict[str, Any] | None = None, retry: bool = True) -> Any:
        if self._token is None:
            await self.login()
        q = {"_": int(time.time() * 1000), **(params or {})}
        headers = {"Authorization": f"Bearer {self._token}", "Accept": "application/json",
                   "Origin": self._tools, "Referer": f"{self._tools}/", "User-Agent": USER_AGENT}
        for attempt in (1, 2):
            try:
                resp = await self._session.get(f"{self._api}/{path}", params=q, headers=headers, timeout=TIMEOUT)
                break
            except (aiohttp.ClientConnectorError, TimeoutError) as err:  # GET: safe to repeat
                if attempt == 2:
                    raise
                _LOGGER.debug("API GET %s failed (%s); retrying", path, err.__class__.__name__)
                await asyncio.sleep(RETRY_DELAY)
        async with resp:
            _LOGGER.debug("API GET %s: HTTP %s", path, resp.status)
            if resp.status in (401, 403) and retry:
                _LOGGER.debug("Token rejected (%s); signing in again", resp.status)
                self._token = None
                return await self._get(path, params, retry=False)
            if resp.status in (401, 403):
                raise IdahoPowerAuthError(f"API refused access ({resp.status})")
            resp.raise_for_status()
            body = await resp.json(content_type=None)
        if isinstance(body, dict) and body.get("wasSuccessful") is False:
            raise IdahoPowerError(f"{path}: {body.get('message')}")
        return body

    async def async_download_bill(self, url: str) -> bytes:
        """Fetch a bill PDF from the bill history's download link (follows viewer pages)."""
        steps: list[str] = []
        visited: set[str] = set()
        outlines: list[str] = []
        method, data = "GET", None
        page = ""
        for _ in range(6):
            visited.add(url)
            async with self._session.request(method, url, data=data, timeout=TIMEOUT,
                                             headers={"User-Agent": USER_AGENT}) as resp:
                body = await resp.read()
                where, ctype, final = _where(str(resp.url)), resp.content_type, str(resp.url)
                status = resp.status
            if body[:5] == b"%PDF-":
                _LOGGER.debug("Bill PDF downloaded (%d bytes) after %s", len(body), steps)
                return body
            page = body.decode("utf-8", errors="replace")
            steps.append(f"{method} {where}: HTTP {status} {ctype} title={page_title(page)!r}")
            visited.add(final)
            nxt = next(((sc, kind, urljoin(final, u)) for sc, kind, u in hop_candidates(page)
                        if urljoin(final, u) not in visited), None)
            if nxt:
                steps.append(f"-> {nxt[1]} {_where(nxt[2])}")
                method, data, url = "GET", None, nxt[2]
                continue
            outlines.append(f"{where}: {page_outline(page)}")
            forms = autosubmit_forms(page)
            if len(forms) == 1:  # e.g. an auto-submitting ASP.NET form
                attrs, fields = forms[0]
                target = urljoin(final, attrs.get("action") or final)
                if target not in visited:
                    steps.append(f"-> auto-form {_where(target)}")
                    method = (attrs.get("method") or "post").upper()
                    url, data = target, fields
                    continue
            break
        raise IdahoPowerError("Couldn't get the bill PDF. Steps: " + " | ".join(steps)
                              + " | Pages: " + " || ".join(o[:500] for o in outlines))

    async def async_get_data(self) -> IdahoPowerData:
        accounts = await self._get("myaccount/api/Profile/Accounts/List")
        if not accounts.get("list"):
            raise IdahoPowerError("No accounts on this profile")
        acct = accounts["list"][0]
        d = IdahoPowerData(account_id=acct["accountId"], account_number=acct["accountNumber"],
                           address=(acct.get("addressDisplay") or [None])[0])

        calls = {
            "estimated": (f"myaccount/api/aclara/{d.account_number}/billamount/estimated", None),
            "previous": (f"myaccount/api/billing/{d.account_id}/billamount/previous", None),
            "detail": ("BillingAndPayments/api/Account/Detail", {"accountId": d.account_id}),
            "history": ("billingandpayments/api/Bill/ListSummary", {"accountId": d.account_id}),
        }
        for key, (path, params) in calls.items():
            try:
                d.raw[key] = await self._get(path, params)
            except (IdahoPowerAuthError, IdahoPowerTwoFactorRequired):
                raise
            except (IdahoPowerError, aiohttp.ClientError) as err:
                _LOGGER.warning("Idaho Power %s request failed: %s", key, err)

        if est := (d.raw.get("estimated") or {}).get("object"):
            d.bill_to_date = est.get("billToDateEstimate")
            d.next_bill_low = est.get("nextEstimatedBillLower")
            d.next_bill_high = est.get("nextEstimatedBillUpper")
        if prev := (d.raw.get("previous") or {}).get("object"):
            d.last_year_bill = prev.get("previousYearAmount")
            d.last_year_bill_date = prev.get("previousYearDate")
        if det := (d.raw.get("detail") or {}).get("object"):
            d.balance_due = det.get("balanceDue")
            d.due_date = det.get("dueDate")
            d.is_past_due = det.get("isPastDue")
            d.past_due_amount = det.get("pastDueAmount")
            d.autopay = det.get("isOnAutoPay")
        for item in (d.raw.get("history") or {}).get("list") or []:  # newest first
            kind = item.get("transactionType")
            if kind == "Bill" and d.last_bill is None:
                d.last_bill = item.get("transactionAmount")
                d.last_bill_date = item.get("transactionDate")
                d.last_bill_url = item.get("downloadUrl")
            elif kind == "Payment" and d.last_payment is None:
                d.last_payment = item.get("transactionAmount")
                d.last_payment_date = item.get("transactionDate")
        return d
