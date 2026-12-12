"""Login automático EXPERIMENTAL a PocketOption con tu correo y clave de Railway.

No se probó contra PocketOption real. Puede fallar si PocketOption exige captcha, verificación
en dos pasos o cambia su página. Los datos de acceso NUNCA se registran en logs ni se envían al navegador.
"""
from __future__ import annotations

import html
import logging
import re
from typing import Tuple

import requests

log = logging.getLogger("nexus.login")

BASE = "https://pocketoption.com"
UA = "Mozilla/5.0 (X11; Linux x86_64; rv:156.0) Gecko/20100101 Firefox/156.0"


class LoginError(Exception):
    pass


def hidden_inputs(page: str) -> dict:
    out = {}
    for m in re.finditer(r"<input[^>]+type=[\"']hidden[\"'][^>]*>", page, re.I):
        tag = m.group(0)
        n = re.search(r"name=[\"']([^\"']+)[\"']", tag)
        v = re.search(r"value=[\"']([^\"']*)[\"']", tag)
        if n:
            out[n.group(1)] = html.unescape(v.group(1)) if v else ""
    return out


def find_uid(page: str):
    for pat in (r"\"uid\"\s*:\s*\"?(\d{3,})", r"data-uid=[\"'](\d{3,})", r"\buid[\"']?\s*[:=]\s*[\"']?(\d{3,})"):
        m = re.search(pat, page)
        if m:
            return int(m.group(1))
    return None


def fetch_session(email: str, password: str, timeout: int = 25) -> Tuple[str, int]:
    """Devuelve (valor crudo de la cookie ci_session, uid). Lanza LoginError con un motivo claro."""
    if not email or not password:
        raise LoginError("Faltan PO_EMAIL y PO_PASSWORD en las variables de Railway.")
    s = requests.Session()
    s.headers.update({"User-Agent": UA, "Accept-Language": "es-MX,es;q=0.9,en;q=0.8"})
    try:
        r = s.get(BASE + "/en/login/", timeout=timeout)
    except requests.RequestException as e:
        raise LoginError(f"No pude abrir PocketOption: {type(e).__name__}")
    if r.status_code >= 400:
        raise LoginError(f"PocketOption respondió {r.status_code} al abrir el login.")
    form = hidden_inputs(r.text)
    form.update({"email": email, "password": password, "remember": "1"})
    try:
        r2 = s.post(BASE + "/en/login/", data=form, timeout=timeout, allow_redirects=True,
                    headers={"Referer": BASE + "/en/login/", "Origin": BASE})
    except requests.RequestException as e:
        raise LoginError(f"Falló el envío del login: {type(e).__name__}")
    try:
        r3 = s.get(BASE + "/en/cabinet/demo-quick-high-low/", timeout=timeout, allow_redirects=True)
    except requests.RequestException as e:
        raise LoginError(f"No pude abrir tu cuenta: {type(e).__name__}")
    text = r3.text or ""
    if "/login" in r3.url or re.search(r"name=[\"']password[\"']", text, re.I):
        why = "PocketOption pidió captcha o verificación" if re.search(
            r"captcha|turnstile|2fa|two-factor|verification", r2.text + text, re.I) else "correo o clave incorrectos"
        raise LoginError(f"No se pudo iniciar sesión ({why}). El login automático no puede continuar.")
    cookie = None
    for c in s.cookies:
        if c.name == "ci_session":
            cookie = c.value
    if not cookie:
        raise LoginError("Inicié sesión pero no encontré la cookie de sesión (PocketOption cambió algo).")
    uid = find_uid(text)
    if not uid:
        raise LoginError("Inicié sesión pero no pude leer tu ID de usuario.")
    return cookie, uid
