"""Reportar un problema (sin Qt): diagnóstico anónimo, desafío ALTCHA v2 resuelto con hashlib y envío al receptor de
reportes del proyecto (contrato: GET /challenge y POST /reports bajo `project.reports_url()`).

Nunca se envían archivos de obras, variables de entorno ni tokens: solo la descripción, un correo opcional y, si la
persona lo deja marcado, el diagnóstico de `collect_diagnostics` (que ella puede ver completo antes de enviar)."""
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
# Contador máximo que se prueba al resolver: el receptor sortea hasta 2000, así que pasarse es un desafío ajeno o roto.
SOLVE_COUNTER_LIMIT = 200_000
HOME_PLACEHOLDER = "~"
USER_PLACEHOLDER = "<usuario>"
# Largo máximo de la URL de un issue prellenado: más allá, GitHub o el navegador la rechazan.
ISSUE_URL_MAX_LENGTH = 6000
ISSUE_TITLE_MAX_LENGTH = 80
PBKDF2_DIGESTS = {"PBKDF2/SHA-256": "sha256", "PBKDF2/SHA-384": "sha384", "PBKDF2/SHA-512": "sha512"}

KIND_OFFLINE = "offline"
KIND_CAPTCHA = "captcha"
KIND_RATE_LIMITED = "rate_limited"
KIND_REJECTED = "rejected"
KIND_SERVER = "server"


class ReportError(Exception):
    """El envío falló. `kind` es uno de los KIND_* (la interfaz lo traduce a un mensaje); `detail` es el motivo
    técnico."""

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
    """El home del usuario pasa a `~` y su nombre de usuario a `<usuario>`, en cualquier lugar del texto."""
    anonymous = text
    home = str(Path.home())
    if home and home != "/":
        # Windows paths are case-insensitive: `c:\\users\\ana` is the same home as `C:\\Users\\Ana`.
        flags = re.IGNORECASE if sys.platform == "win32" else 0
        anonymous = re.sub(re.escape(home), lambda _match: HOME_PLACEHOLDER, anonymous, flags=flags)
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
    """Backend (cuda, rocm, xpu o mps), nombre y driver de la GPU que usan los motores; None si no hay."""
    return device.read_gpu()


def read_package_version(name: str) -> str | None:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def collect_diagnostics() -> dict[str, Any]:
    """Lo mínimo para reproducir un problema: versiones, sistema, GPU y motores instalados. Sin rutas personales, sin
    variables de entorno y sin nada de las obras. La app no guarda un log en disco, así que no hay cola de log."""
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


def solve_challenge(challenge: dict[str, Any]) -> str:
    """Resuelve un desafío ALTCHA v2 (PBKDF2) y devuelve el payload que espera `verify` de altcha-lib v2: el JSON
    {challenge, solution} en base64. Se prueba cada contador hasta que la clave derivada de `nonce + contador (uint32
    big endian)` con `salt` empieza con `keyPrefix`; el desafío se devuelve tal cual llegó (la firma lo cubre)."""
    try:
        parameters = challenge["parameters"]
        digest = PBKDF2_DIGESTS[parameters["algorithm"]]
        nonce = bytes.fromhex(parameters["nonce"])
        salt = bytes.fromhex(parameters["salt"])
        key_prefix = bytes.fromhex(parameters["keyPrefix"])
        cost, key_length = int(parameters["cost"]), int(parameters["keyLength"])
    except (KeyError, TypeError, ValueError) as error:
        raise ReportError(KIND_CAPTCHA, f"desafío no reconocido: {error!r}") from error
    for counter in range(SOLVE_COUNTER_LIMIT):
        derived_key = hashlib.pbkdf2_hmac(digest, nonce + counter.to_bytes(4, "big"), salt, cost, key_length)
        if derived_key.startswith(key_prefix):
            solution = {"counter": counter, "derivedKey": derived_key.hex()}
            return base64.b64encode(json.dumps({"challenge": challenge, "solution": solution}).encode()).decode()
    raise ReportError(KIND_CAPTCHA, "el desafío no tiene solución en el rango esperado")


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
    """GET (sin cuerpo) o POST JSON; los fallos de red y de estado HTTP se vuelven ReportError con su `kind`."""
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
        raise ReportError(KIND_SERVER, f"respuesta que no es JSON: {error}") from error


def send_problem_report(description: str, contact_email: str | None = None,
                        diagnostics: dict[str, Any] | None = None) -> str:
    """Pide el desafío, lo resuelve y envía el reporte; devuelve el número de reporte. Bloquea (corre en un hilo de
    trabajo); ReportError con el motivo si algo falla. Valida antes con `is_description_valid` e `is_valid_email`."""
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
        raise ReportError(KIND_SERVER, "la respuesta no trae el número de reporte") from error


def issue_title(description: str) -> str:
    lines = description.strip().splitlines()
    return lines[0][:ISSUE_TITLE_MAX_LENGTH] if lines else ""


def build_issue_url(description: str, diagnostics: dict[str, Any] | None = None) -> str:
    """URL de un issue nuevo con título y cuerpo prellenados; el diagnóstico va solo si la URL no queda demasiado
    larga."""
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
