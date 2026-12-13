"""Obtiene el SSID de PocketOption solo con correo y contraseña (sin buscarlo a mano).

Abre Chrome, inicia sesión y captura la trama 42["auth",...] del websocket.
El perfil de Chrome se guarda en DATA_DIR/browser_data: el captcha se resuelve UNA sola vez.
El SSID en sí solo se guarda en memoria (12 h)."""
from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Dict, Optional, Tuple

from . import config

log = logging.getLogger("nexus.login")
URLS = {"demo": "https://pocketoption.com/en/cabinet/demo-quick-high-low/",
        "real": "https://pocketoption.com/en/cabinet/quick-high-low/"}
_cache: Dict[str, Tuple[str, float]] = {}


def _headless() -> bool:
    if os.getenv("PO_HEADLESS") in ("1", "true"):
        return True
    return sys.platform.startswith("linux") and not os.getenv("DISPLAY")


def cached(mode: str, max_age: float = 12 * 3600) -> Optional[str]:
    v = _cache.get(mode)
    return v[0] if v and time.time() - v[1] < max_age else None


def forget(mode: str) -> None:
    _cache.pop(mode, None)


def get_ssid(email: str, password: str, mode: str, timeout: float = 180.0) -> str:
    import undetected_chromedriver as uc
    from selenium.webdriver.common.by import By

    profile = os.path.join(config.DATA_DIR, "browser_data")
    os.makedirs(profile, exist_ok=True)
    opts = uc.ChromeOptions()
    opts.add_argument(f"--user-data-dir={os.path.abspath(profile)}")
    if _headless():
        opts.add_argument("--headless=new")
        opts.add_argument("--no-sandbox")
        opts.add_argument("--disable-dev-shm-usage")
    opts.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    drv = uc.Chrome(options=opts, version_main=None)
    try:
        drv.get(URLS[mode])
        time.sleep(3)
        if "login" in drv.current_url or "signin" in drv.current_url:
            try:
                e = drv.find_element(By.NAME, "email"); e.clear(); e.send_keys(email)
                p = drv.find_element(By.NAME, "password"); p.clear(); p.send_keys(password); p.submit()
            except Exception:
                log.warning("No pude rellenar el login; si hay captcha, resuélvelo en la ventana de Chrome")
        socks: Dict[str, str] = {}
        end = time.time() + timeout
        while time.time() < end:
            cur = drv.current_url
            if "cabinet" in cur and cur.rstrip("/") != URLS[mode].rstrip("/"):
                drv.get(URLS[mode])
            for en in drv.get_log("performance"):
                try:
                    m = json.loads(en["message"])["message"]
                    pr = m.get("params", {}); rid = pr.get("requestId")
                    if m["method"] == "Network.webSocketCreated" and "socket.io" in pr.get("url", ""):
                        socks[rid] = pr["url"]
                    elif m["method"] in ("Network.webSocketFrameSent", "Network.webSocketFrameReceived"):
                        pl = pr.get("response", {}).get("payloadData", "")
                        if '42["auth"' in pl and rid in socks and ("demo" in socks[rid]) == (mode == "demo"):
                            _cache[mode] = (pl, time.time())
                            return pl
                except Exception:
                    continue
            time.sleep(1)
        raise TimeoutError("No pude capturar la sesión (¿captcha sin resolver o datos incorrectos?)")
    finally:
        try:
            drv.quit()
        except Exception:
            pass
