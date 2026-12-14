"""Report a problem (without Qt): anonymous diagnostics, an ALTCHA v2 challenge solved with hashlib and delivery to the
project's report receiver (contract: GET /challenge and POST /reports under `project.reports_url()`).

Files of works, environment variables or tokens are never sent: only the description, an optional email and, if the
person leaves it checked, the diagnostics of `collect_diagnostics` (which she can see in full before sending)."""
from __future__ import annotations

import base64
import getpass
import hashlib
import http.client
import json
import platform
import re
import sys
import urllib.error
import urllib.request
from importlib import metadata
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlencode

from zapada import project
from zapada.runtime import device
from zapada.runtime.engines import ENGINES

DESCRIPTION_MIN_LENGTH = 10
DESCRIPTION_MAX_LENGTH = 5000
EMAIL_MAX_LENGTH = 254
EMAIL_PATTERN = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
REQUEST_TIMEOUT_SECONDS = 20
# Maximum counter tried when solving: the receiver draws up to 2000, so going past it is someone else's or a broken
# challenge.
SOLVE_COUNTER_LIMIT = 200_000
HOME_PLACEHOLDER = "~"
USER_PLACEHOLDER = "<user>"
# Maximum length of a prefilled issue's URL: beyond it, GitHub or the browser rejects it.
ISSUE_URL_MAX_LENGTH = 6000
ISSUE_TITLE_MAX_LENGTH = 80
PBKDF2_DIGESTS = {"PBKDF2/SHA-256": "sha256", "PBKDF2/SHA-384": "sha384", "PBKDF2/SHA-512": "sha512"}

KIND_OFFLINE = "offline"
KIND_CAPTCHA = "captcha"
KIND_RATE_LIMITED = "rate_limited"
KIND_REJECTED = "rejected"
KIND_SERVER = "server"


class ReportError(Exception):
    """The sending failed. `kind` is one of the KIND_* (the interface translates it into a message); `detail` is the
    technical reason."""

    def __init__(self, kind: str, detail: str = "") -> None:
        super().__init__(f"{kind}: {detail}" if detail else kind)
        self.kind = kind
        self.detail = detail


def is_valid_email(address: str) -> bool:
    return len(address) <= EMAIL_MAX_LENGTH and EMAIL_PATTERN.fullmatch(address) is not None


def is_description_valid(description: str) -> bool:
    return DESCRIPTION_MIN_LENGTH <= len(description.strip()) <= DESCRIPTION_MAX_LENGTH


def current_user_name() -> str:
    """The login name, or the home folder's name when the system has no entry for the user (containers, services)."""
    try:
        return getpass.getuser()
    except (KeyError, OSError):
        return Path.home().name


def anonymize(text: str) -> str:
    """The user's home becomes `~` and their username `<user>`, anywhere in the text."""
    anonymous = text
    home = Path.home()
    if str(home) and str(home) != home.anchor:
        # Windows paths are case-insensitive: `c:\\users\\ana` is the same home as `C:\\Users\\Ana`. They also show
        # with forward slashes (Qt writes `C:/Users/Ana`), so both spellings of the home are replaced.
        flags = re.IGNORECASE if sys.platform == "win32" else 0
        for spelling in sorted({str(home), home.as_posix()}, key=len, reverse=True):
            anonymous = re.sub(re.escape(spelling), lambda _match: HOME_PLACEHOLDER, anonymous, flags=flags)
    user = current_user_name()
    if user:
        anonymous = re.sub(rf"(?<![\w.-]){re.escape(user)}(?![\w.-])", USER_PLACEHOLDER, anonymous)
    return anonymous


def anonymize_value(value: Any) -> Any:
    if isinstance(value, str):
        return anonymize(value)
    if isinstance(value, dict):
        return {key: anonymize_value(item) for key, item in value.items()}
    if isinstance(value, list):
        return [anonymize_value(item) for item in value]
    return value


def read_gpu() -> dict[str, str] | None:
    """Backend (cuda, rocm, xpu or mps), name and driver of the GPU the engines use; None if there is none."""
    return device.read_gpu()


def read_package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def collect_diagnostics() -> dict[str, Any]:
    """The minimum to reproduce a problem: versions, system, GPU and installed engines. Without personal paths, without
    environment variables and without anything from the works. The app does not keep a log on disk, so there is no log
    tail."""
    diagnostics = {
        "app_version": project.read_version(),
        "os": {"system": platform.system(), "release": platform.release(), "version": platform.version(),
               "architecture": platform.machine()},
        "python": sys.version.split()[0],
        "pyside6": read_package_version("PySide6"),
        "gpu": read_gpu(),
        "torch": device.read_torch_build(),
        "engines": {name: engine.is_available() for name, engine in ENGINES.items()},
    }
    return anonymize_value(diagnostics)


JOB_LOG_TAIL_LINES = 40
JOB_LOG_TAIL_CHARACTERS = 4000


def build_job_context(*, stage: str, step: str, engine: str, processor: str, status: str, error_code: str,
                      exit_code: int | None, seconds_without_news: float | None, log_text: str) -> dict[str, Any]:
    """What a step that failed or stalled adds to the diagnostics: which step, in which engine, on which processor,
    how it ended and the last lines of its output, anonymized like the rest (paths and the user name are replaced)."""
    tail = "\n".join(log_text.splitlines()[-JOB_LOG_TAIL_LINES:])[-JOB_LOG_TAIL_CHARACTERS:]
    context = {
        "stage": stage,
        "step": step,
        "engine": engine,
        "processor": processor,
        "status": status,
        "error_code": error_code,
        "exit_code": exit_code,
        "seconds_without_news": None if seconds_without_news is None else round(seconds_without_news),
        "log_tail": tail,
    }
    return anonymize_value(context)


def solve_challenge(challenge: dict[str, Any]) -> str:
    """Solves an ALTCHA v2 challenge (PBKDF2) and returns the payload altcha-lib v2's `verify` expects: the JSON
    {challenge, solution} in base64. Each counter is tried until the key derived from `nonce + counter (uint32 big
    endian)` with `salt` starts with `keyPrefix`; the challenge is returned as it arrived (the signature covers it)."""
    try:
        parameters = challenge["parameters"]
        digest = PBKDF2_DIGESTS[parameters["algorithm"]]
        nonce = bytes.fromhex(parameters["nonce"])
        salt = bytes.fromhex(parameters["salt"])
        key_prefix = bytes.fromhex(parameters["keyPrefix"])
        cost, key_length = int(parameters["cost"]), int(parameters["keyLength"])
    except (KeyError, TypeError, ValueError) as error:
        raise ReportError(KIND_CAPTCHA, f"unrecognized challenge: {error!r}") from error
    for counter in range(SOLVE_COUNTER_LIMIT):
        derived_key = hashlib.pbkdf2_hmac(digest, nonce + counter.to_bytes(4, "big"), salt, cost, key_length)
        if derived_key.startswith(key_prefix):
            solution = {"counter": counter, "derivedKey": derived_key.hex()}
            return base64.b64encode(json.dumps({"challenge": challenge, "solution": solution}).encode()).decode()
    raise ReportError(KIND_CAPTCHA, "the challenge has no solution in the expected range")


def error_for_status(error: urllib.error.HTTPError) -> ReportError:
    try:
        reason = str(json.loads(error.read()).get("error", ""))
    except (ValueError, AttributeError, OSError):
        reason = ""
    detail = f"HTTP {error.code} {reason}".strip()
    if error.code == 429:
        return ReportError(KIND_RATE_LIMITED, detail)
    if error.code == 403:
        return ReportError(KIND_CAPTCHA, detail)
    if error.code in (400, 413):
        return ReportError(KIND_REJECTED, detail)
    return ReportError(KIND_SERVER, detail)


def request_json(url: str, body: dict[str, Any] | None = None) -> Any:
    """GET (without a body) or JSON POST; network and HTTP status failures become ReportError with their `kind`."""
    headers = {"Accept": "application/json"}
    if body is None:
        request = urllib.request.Request(url, headers=headers)
    else:
        request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                         headers={**headers, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as error:
        raise error_for_status(error) from error
    except (urllib.error.URLError, TimeoutError, ConnectionError, http.client.IncompleteRead) as error:
        raise ReportError(KIND_OFFLINE, str(error)) from error
    except ValueError as error:
        raise ReportError(KIND_SERVER, f"the answer is not JSON: {error}") from error


def send_problem_report(description: str, contact_email: str | None = None,
                        diagnostics: dict[str, Any] | None = None) -> str:
    """Requests the challenge, solves it and sends the report; returns the report number. It blocks (it runs in a worker
    thread); ReportError with the reason if something fails. It validates first with `is_description_valid` and
    `is_valid_email`."""
    base_url = project.reports_url()
    challenge = request_json(f"{base_url}/challenge")
    body = {
        "description": description.strip(),
        "contact_email": contact_email or None,
        "app_version": project.read_version(),
        "diagnostics": diagnostics,
        "altcha": solve_challenge(challenge),
    }
    response = request_json(f"{base_url}/reports", body)
    try:
        return str(response["id"])
    except (KeyError, TypeError) as error:
        raise ReportError(KIND_SERVER, "the answer has no report number") from error


def issue_title(description: str) -> str:
    lines = description.strip().splitlines()
    return lines[0][:ISSUE_TITLE_MAX_LENGTH] if lines else ""


def build_issue_url(description: str, diagnostics: dict[str, Any] | None = None) -> str:
    """URL of a new issue with prefilled title and body; the diagnostics go only if the URL does not get too long."""
    def make_url(body: str) -> str:
        return f"{project.ISSUES_URL}/new?" + urlencode({"title": issue_title(description), "body": body},
                                                        quote_via=quote)

    plain_body = f"{description.strip()}\n\nZapada Studio {project.read_version()}"
    if diagnostics is not None:
        diagnostics_json = json.dumps(diagnostics, indent=2, ensure_ascii=False)
        with_diagnostics = make_url(f"{description.strip()}\n\n```json\n{diagnostics_json}\n```")
        if len(with_diagnostics) <= ISSUE_URL_MAX_LENGTH:
            return with_diagnostics
    return make_url(plain_body)


def build_mailto_url(description: str) -> str:
    subject = f"Zapada Studio {project.read_version()}"
    query = urlencode({"subject": subject, "body": description.strip()}, quote_via=quote)
    return f"mailto:{project.CONTACT_EMAIL}?{query}"
