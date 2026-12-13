"""pypocketoption authentication and session management module."""

import os
import json
import logging
import time
import asyncio
from typing import Optional, Dict, Any
from dotenv import load_dotenv

from selenium.webdriver.common.by import By
import undetected_chromedriver as uc  # type: ignore

logger = logging.getLogger("pypocketoption.auth")
logger.setLevel(logging.INFO)

SESSION_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    "session.json"
)

def load_credentials() -> tuple[Optional[str], Optional[str]]:
    """Load credentials from .env file."""
    # Find .env in the project root
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env_path = os.path.join(project_root, ".env")
    if os.path.exists(env_path):
        load_dotenv(env_path)
    
    email = os.getenv("PocketOption_EMAIL")
    password = os.getenv("PocketOption_PASSWORD")
    return email, password

def _is_cache_valid(data: dict, max_age_seconds: float = 24 * 3600) -> bool:
    updated_at = data.get("updated_at", 0)
    return (time.time() - updated_at) < max_age_seconds

def load_cached_session(max_age_seconds: float = 24 * 3600) -> Optional[str]:
    """Load SSID session string from local cache if not expired."""
    if os.path.exists(SESSION_FILE):
        try:
            with open(SESSION_FILE, "r") as f:
                data = json.load(f)
                if _is_cache_valid(data, max_age_seconds):
                    return data.get("ssid")
                else:
                    logger.info("Cached session has expired.")
        except Exception as e:
            logger.warning(f"Failed to read session cache: {e}")
    return None

def load_cached_user_agent(max_age_seconds: float = 24 * 3600) -> Optional[str]:
    """Load User-Agent string from local cache if not expired."""
    if os.path.exists(SESSION_FILE):
        try:
            with open(SESSION_FILE, "r") as f:
                data = json.load(f)
                if _is_cache_valid(data, max_age_seconds):
                    return data.get("user_agent")
        except Exception as e:
            logger.warning(f"Failed to read session cache for user agent: {e}")
    return None

def load_cached_ws_url(max_age_seconds: float = 24 * 3600) -> Optional[str]:
    """Load WebSocket URL string from local cache if not expired."""
    if os.path.exists(SESSION_FILE):
        try:
            with open(SESSION_FILE, "r") as f:
                data = json.load(f)
                if _is_cache_valid(data, max_age_seconds):
                    return data.get("ws_url")
        except Exception as e:
            logger.warning(f"Failed to read session cache for ws_url: {e}")
    return None

def load_cached_cookies(max_age_seconds: float = 24 * 3600) -> Optional[str]:
    """Load cookies string from local cache if not expired."""
    if os.path.exists(SESSION_FILE):
        try:
            with open(SESSION_FILE, "r") as f:
                data = json.load(f)
                if _is_cache_valid(data, max_age_seconds):
                    return data.get("cookies")
        except Exception as e:
            logger.warning(f"Failed to read session cache for cookies: {e}")
    return None

def save_session(
    ssid: str,
    user_agent: Optional[str] = None,
    ws_url: Optional[str] = None,
    cookies: Optional[str] = None
) -> None:
    """Save SSID session string, User-Agent, WebSocket URL, and Cookies to local cache."""
    try:
        data = {
            "ssid": ssid,
            "updated_at": time.time()
        }
        if user_agent:
            data["user_agent"] = user_agent
        if ws_url:
            data["ws_url"] = ws_url
        if cookies:
            data["cookies"] = cookies
        with open(SESSION_FILE, "w") as f:
            json.dump(data, f, indent=2)
        logger.info(f"Session saved to {SESSION_FILE}")
    except Exception as e:
        logger.error(f"Failed to save session cache: {e}")

async def get_ssid_via_browser(headless: bool = False, timeout: float = 120.0, is_demo: bool = False) -> str:
    """
    Launch a browser using Selenium, attempt login,
    and sniff WebSocket messages to extract the authentication SSID.
    
    Args:
        headless: Run Chrome headlessly.
        timeout: Max seconds to wait for the auth frame.
        is_demo: If True, navigate to the demo cabinet URL so the server
                 sends isDemo=1 in the auth frame.
    """
    email, password = load_credentials()
    if not email or not password:
        raise ValueError(
            "PocketOption_EMAIL and PocketOption_PASSWORD must be set in your .env file."
        )

    # Persistent browser profile so login+reCAPTCHA only happens once.
    # After the first run the profile saves the PocketOption session cookie,
    # so on subsequent runs the browser goes straight to the cabinet.
    project_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    browser_data_dir = os.path.join(project_root, "browser_data")
    os.makedirs(browser_data_dir, exist_ok=True)

    logger.info("Initializing browser (persistent profile) to capture Session SSID...")
    options = uc.ChromeOptions()
    options.add_argument(f"--user-data-dir={browser_data_dir}")
    options.add_argument("--profile-directory=Default")
    if headless:
        options.add_argument("--headless=new")
    # Enable performance logging to capture WebSocket frames
    options.set_capability("goog:loggingPrefs", {"performance": "ALL"})
    options.add_argument("--start-maximized")

    loop = asyncio.get_running_loop()
    def init_driver():
        return uc.Chrome(options=options, version_main=None)

    driver = await loop.run_in_executor(None, init_driver)

    cabinet_url = (
        "https://pocketoption.com/en/cabinet/demo-quick-high-low/"
        if is_demo else
        "https://pocketoption.com/en/cabinet/quick-high-low/"
    )

    try:
        # Navigate directly to the cabinet — if already logged in (saved profile)
        # the broker loads immediately.  If not, it redirects to the login page.
        logger.info(f"Navigating to {'DEMO' if is_demo else 'LIVE'} cabinet...")
        await loop.run_in_executor(None, driver.get, cabinet_url)
        await asyncio.sleep(3)

        # If we ended up on the login page, pre-fill credentials
        current_url = await loop.run_in_executor(None, lambda: driver.current_url)
        if "login" in current_url or "signin" in current_url:
            def fill_creds():
                try:
                    email_field = driver.find_element(By.NAME, "email")
                    email_field.clear()
                    email_field.send_keys(email)
                    pass_field = driver.find_element(By.NAME, "password")
                    pass_field.clear()
                    pass_field.send_keys(password)
                    logger.info("Credentials pre-filled. Submit the form and solve reCAPTCHA if prompted.")
                    pass_field.submit()
                except Exception as e:
                    logger.warning(f"Could not pre-fill login fields: {e}")
            await loop.run_in_executor(None, fill_creds)

        print("\n" + "="*70)
        print("ACTION REQUIRED (first time only):")
        print("If a login/reCAPTCHA appears, complete it once.")
        print("After this your browser profile is saved — no more CAPTCHAs.")
        print("="*70 + "\n")

        # Wait until the cabinet URL is loaded (login/CAPTCHA cleared)
        nav_deadline = time.time() + timeout
        while time.time() < nav_deadline:
            await asyncio.sleep(1)
            try:
                current = await loop.run_in_executor(None, lambda: driver.current_url)
                if "cabinet" in current or "trade" in current:
                    # Ensure we're on the right account mode URL
                    if current.rstrip("/") != cabinet_url.rstrip("/"):
                        await loop.run_in_executor(None, driver.get, cabinet_url)
                        await asyncio.sleep(2)
                    break
            except Exception:
                pass
        
        # Polling performance logs for the WS authentication payload and matching WebSocket URL
        start_time = time.time()
        found_ssid: Optional[str] = None
        ws_url: Optional[str] = None
        connections = {}
        
        while time.time() - start_time < timeout:
            # Fetch performance logs
            try:
                logs = await loop.run_in_executor(None, driver.get_log, "performance")
            except Exception as e:
                logger.warning(f"Failed to fetch performance logs: {e}")
                logs = []
                
            for entry in logs:
                try:
                    log_msg = json.loads(entry["message"])["message"]
                    method = log_msg.get("method")
                    params = log_msg.get("params", {})
                    request_id = params.get("requestId")
                    
                    if method == "Network.webSocketCreated":
                        url = params.get("url")
                        if url and "po.market" in url and "socket.io" in url and request_id:
                            connections[request_id] = url
                            logger.info(f"WebSocket created: {url} (ID: {request_id})")
                            
                    elif method in ("Network.webSocketFrameSent", "Network.webSocketFrameReceived"):
                        payload = params.get("response", {}).get("payloadData")
                        if payload and '42["auth"' in payload:
                            if request_id in connections:
                                url = connections[request_id]
                                is_demo_url = "demo-api" in url
                                if is_demo_url != is_demo:
                                    continue
                                logger.info("Authentication frame intercepted!")
                                found_ssid = payload
                                ws_url = url
                                logger.info(f"Matched WebSocket URL: {ws_url}")
                except Exception:
                    continue
            
            if found_ssid and ws_url:
                break
                
            await asyncio.sleep(1.0)
            
        if not found_ssid:
            raise TimeoutError("SSID capture timed out. Did you log in successfully?")

        user_agent = None
        try:
            user_agent = await loop.run_in_executor(None, driver.execute_script, "return navigator.userAgent")
        except Exception as e:
            logger.warning(f"Could not retrieve User-Agent from driver: {e}")
            
        cookies_str = None
        try:
            cookies = await loop.run_in_executor(None, driver.get_cookies)
            cookies_str = "; ".join([f"{c['name']}={c['value']}" for c in cookies])
        except Exception as e:
            logger.warning(f"Could not retrieve cookies from driver: {e}")
            
        save_session(found_ssid, user_agent, ws_url, cookies_str)
        return found_ssid
        
    finally:
        logger.info("Closing browser...")
        try:
            await loop.run_in_executor(None, driver.quit)
        except Exception:
            pass
