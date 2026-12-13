"""pypocketoption Socket.IO/EIO=4 engine and event dispatcher."""

import asyncio
import json
import ssl
import time
import logging
import inspect
from typing import Optional, Dict, Any, List, Generic, TypeVar, Callable
from datetime import datetime
import websockets

from pypocketoption.exceptions import ConnectionError, AuthenticationError, WebSocketError
from pypocketoption.types import Balance, Candle, OrderDirection, OrderStatus, OrderResult
from pypocketoption.utils.candles import CandleAggregator

logger = logging.getLogger("pypocketoption.api")
logger.setLevel(logging.INFO)

T = TypeVar("T")

class WaitableSlot(Generic[T]):
    """Event-driven wait primitive for one-shot signals."""
    __slots__ = ("_value", "_event")

    def __init__(self) -> None:
        self._value: Optional[T] = None
        self._event: Optional[asyncio.Event] = None

    @property
    def event(self) -> asyncio.Event:
        if self._event is None:
            self._event = asyncio.Event()
        return self._event

    def set(self, value: T) -> None:
        if value is None:
            raise ValueError("WaitableSlot.set() does not accept None")
        self._value = value
        self.event.set()

    def clear(self) -> None:
        self._value = None
        if self._event is not None:
            self._event.clear()

    def is_set(self) -> bool:
        return self._event is not None and self._event.is_set()

    async def wait(self, timeout: float = 15.0) -> T:
        await asyncio.wait_for(self.event.wait(), timeout=timeout)
        return self._value  # type: ignore

class SlotRegistry:
    """Registry of WaitableSlots to route async responses from WebSocket."""
    def __init__(self) -> None:
        # Named slots
        self.auth_status: WaitableSlot[bool] = WaitableSlot()
        self.balance: WaitableSlot[Dict[str, Any]] = WaitableSlot()
        
        # Keyed slots
        self._order_confirm: Dict[str, WaitableSlot[Dict[str, Any]]] = {}
        self._win_result: Dict[str, WaitableSlot[Dict[str, Any]]] = {}
        self._candles: Dict[str, WaitableSlot[List[Any]]] = {}

    def order_confirm(self, request_id: str) -> WaitableSlot[Dict[str, Any]]:
        if request_id not in self._order_confirm:
            self._order_confirm[request_id] = WaitableSlot()
        return self._order_confirm[request_id]

    def release_order_confirm(self, request_id: str) -> None:
        self._order_confirm.pop(request_id, None)

    def win_result(self, lookup_id: str) -> WaitableSlot[Dict[str, Any]]:
        if lookup_id not in self._win_result:
            self._win_result[lookup_id] = WaitableSlot()
        return self._win_result[lookup_id]

    def release_win_result(self, lookup_id: str) -> None:
        self._win_result.pop(lookup_id, None)

    def candles(self, key: str) -> WaitableSlot[List[Any]]:
        if key not in self._candles:
            self._candles[key] = WaitableSlot()
        return self._candles[key]

    def release_candles(self, key: str) -> None:
        self._candles.pop(key, None)

REGIONS = {
    "EUROPA": "wss://api-eu.po.market/socket.io/?EIO=4&transport=websocket",
    "UNITED_STATES": "wss://api-us-north.po.market/socket.io/?EIO=4&transport=websocket",
    "HONGKONG": "wss://api-hk.po.market/socket.io/?EIO=4&transport=websocket",
    "ASIA": "wss://api-asia.po.market/socket.io/?EIO=4&transport=websocket",
    "DEMO": "wss://demo-api-eu.po.market/socket.io/?EIO=4&transport=websocket",
}

class PocketOptionAPI:
    """Low-level API handler managing connection lifecycle and event routing."""
    
    def __init__(self, is_demo: bool = True, region: Optional[str] = None):
        self.is_demo = is_demo
        if region is None:
            self.region = "DEMO" if is_demo else "EUROPA"
        else:
            self.region = region
        self.websocket: Optional[Any] = None
        self.slots = SlotRegistry()
        self.is_connected = False
        
        # State caches
        self.realtime_price: Dict[str, float] = {}
        self.server_time_offset: float = 0.0
        self._server_id_to_request_id: Dict[str, str] = {}
        self._balance_cache: Optional[Dict[str, Any]] = None
        self._balance_cache_updated_at: Optional[datetime] = None
        self._assets_cache: List[Dict[str, Any]] = []  # Populated on updateAssets
        self.active_orders: Dict[str, Dict[str, Any]] = {}
        self.settled_orders: Dict[str, OrderResult] = {}
        self._candle_aggregators: Dict[str, Dict[int, CandleAggregator]] = {}
        
        # Last credentials for auto reconnect
        self._last_ssid: Optional[str] = None
        self._last_ua: Optional[str] = None
        self._last_ws_url: Optional[str] = None
        self._last_cookies: Optional[str] = None
        
        self._manual_disconnect: bool = False
        self._disconnect_reported: bool = False
        self._history_locks: Dict[str, asyncio.Lock] = {}
        self._reconnect_task: Optional[asyncio.Task] = None
        self._subscribed_assets: Dict[str, int] = {}
        self.pending_orders: List[Dict[str, Any]] = []
        
        # Async tasks
        self._recv_task: Optional[asyncio.Task] = None
        self._ping_task: Optional[asyncio.Task] = None
        self._ws_send_lock = asyncio.Lock()
        
        # Callback registries
        self._on_message_callbacks: List[Callable[[Any], None]] = []
        self.on_connect: Optional[Callable[[], Any]] = None
        self.on_disconnect: Optional[Callable[[], Any]] = None
        self.on_balance_update: Optional[Callable[[Balance], Any]] = None
        self.on_trade_settled: Optional[Callable[[OrderResult], Any]] = None
        self.on_candle_update: Optional[Callable[[str, int, Candle, bool], Any]] = None

    def _trigger_callback(self, cb: Optional[Callable[..., Any]], *args: Any, **kwargs: Any) -> None:
        """Helper to invoke synchronous or asynchronous callbacks safely."""
        if cb is None:
            return
        try:
            if inspect.iscoroutinefunction(cb):
                asyncio.create_task(cb(*args, **kwargs))
            else:
                cb(*args, **kwargs)
        except Exception as e:
            logger.error(f"Error in callback: {e}", exc_info=True)

    async def connect(
        self,
        ssid: str,
        user_agent: Optional[str] = None,
        ws_url: Optional[str] = None,
        cookies: Optional[str] = None
    ) -> bool:
        """Establish WebSocket connection and authenticate using SSID."""
        self._manual_disconnect = False
        self._disconnect_reported = False
        self._last_ssid = ssid
        self._last_ua = user_agent
        self._last_ws_url = ws_url
        self._last_cookies = cookies
        
        url = ws_url or REGIONS.get(self.region, REGIONS["EUROPA"])
        
        # Parse the saved SSID template to extract all browser keys
        auth_payload = {}
        if '42["auth"' in ssid:
            try:
                json_start = ssid.find("{")
                json_end = ssid.rfind("}") + 1
                auth_payload = json.loads(ssid[json_start:json_end])
            except Exception as e:
                logger.warning(f"Failed to parse SSID template JSON: {e}")
                
        # If it was a raw session ID instead of a template, build minimal payload
        if not auth_payload:
            auth_payload = {
                "session": ssid,
                "sessionToken": ssid,
                "uid": 0,
                "platform": 1,
                "isFastHistory": True,
            }
        # Always set isDemo from self.is_demo — same session works for both live and demo
        auth_payload["isDemo"] = 1 if self.is_demo else 0
        
        auth_msg = f'42["auth",{json.dumps(auth_payload)}]'
        
        # Establish connection
        ssl_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ssl_context.check_hostname = False
        ssl_context.verify_mode = ssl.CERT_NONE
        
        # Set exact user agent to prevent "NotAuthorized" issues
        ua = user_agent or "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"

        headers = {
            "Origin": "https://pocketoption.com",
            "User-Agent": ua,
            "Cache-Control": "no-cache",
        }
        if cookies:
            headers["Cookie"] = cookies

        logger.info(f"Connecting to PocketOption WebSocket at {url}...")
        try:
            self.websocket = await websockets.connect(
                url,
                ssl=ssl_context,
                additional_headers=headers,
                ping_interval=None,
                ping_timeout=None,
            )
            self.is_connected = True
            
            # Start background receive task first to handle handshake messages
            self._recv_task = asyncio.create_task(self._recv_loop(auth_msg))
            
            # Wait for authentication success
            logger.info("Awaiting authorization...")
            try:
                auth_success = await self.slots.auth_status.wait(timeout=15.0)
                if auth_success:
                    logger.info("Successfully authenticated with PocketOption WebSocket!")
                    # Reset all candle aggregators upon successful (re)connection (BUG-35)
                    for symbol in self._candle_aggregators:
                        for period in self._candle_aggregators[symbol]:
                            self._candle_aggregators[symbol][period].reset()
                    self._ping_task = asyncio.create_task(self._ping_loop())
                    return True
                else:
                    await self.disconnect()
                    raise AuthenticationError("Server rejected credentials (NotAuthorized). Session may be expired — delete session.json and try again.")
            except asyncio.TimeoutError:
                logger.error("Authentication timed out.")
                await self.disconnect()
                raise AuthenticationError("WebSocket authentication timed out.")
            
        except (websockets.exceptions.WebSocketException, OSError, asyncio.TimeoutError) as e:
            logger.error(f"WebSocket connection failed: {e}")
            await self.disconnect()
            raise ConnectionError(f"Failed to connect to broker: {e}")

    async def disconnect(self) -> None:
        """Disconnect WebSocket and cancel background tasks."""
        self._manual_disconnect = True
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
            self._reconnect_task = None

        was_connected = self.is_connected
        self.is_connected = False
        self.slots.auth_status.clear()
        
        if self._ping_task:
            self._ping_task.cancel()
            self._ping_task = None
            
        if self._recv_task:
            self._recv_task.cancel()
            self._recv_task = None
            
        if self.websocket:
            await self.websocket.close()
            self.websocket = None
        logger.info("WebSocket disconnected.")
        if was_connected and not getattr(self, "_disconnect_reported", False):
            self._disconnect_reported = True
            self._trigger_callback(self.on_disconnect)

    async def send_message(self, message: str) -> None:
        """Send message string to WebSocket with serialization safety lock."""
        if not self.is_connected or not self.websocket:
            raise WebSocketError("WebSocket is not connected")
        async with self._ws_send_lock:
            logger.info(f"Sending WS message: {message[:120]}...")
            await self.websocket.send(message)

    async def _ping_loop(self) -> None:
        """Periodically send heartbeat pings to keep WebSocket alive."""
        while self.is_connected:
            try:
                await asyncio.sleep(20)
                await self.send_message('42["ps"]')
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.warning(f"Error in ping loop: {e}")
                if self.is_connected:
                    await asyncio.sleep(5.0)
                else:
                    break

    async def _recv_loop(self, auth_msg: str) -> None:
        """Background loop to receive, decode, and dispatch WebSocket frames."""
        pending_event: Optional[str] = None  # Track 451- event name waiting for its payload
        try:
            while self.is_connected and self.websocket:
                raw_msg = await self.websocket.recv()
                
                # Decode bytes to UTF-8
                if isinstance(raw_msg, bytes):
                    msg = raw_msg.decode("utf-8")
                else:
                    msg = raw_msg

                logger.debug(f"Received WS message: {msg[:150]}...")

                # Trigger raw message callbacks
                for cb in self._on_message_callbacks:
                    try:
                        cb(msg)
                    except Exception:
                        pass
                
                # Protocol engine routing
                if msg == "2":
                    # Engine.IO ping -> respond with Engine.IO pong
                    await self.send_message("3")
                elif msg.startswith("0") and "sid" in msg:
                    # Connection established, send Socket.IO connect frame
                    await self.send_message("40")
                elif msg.startswith("40") and "sid" in msg:
                    # Handshake acknowledgment, send credentials SSID payload
                    await self.send_message(auth_msg)
                elif msg.startswith("451-["):
                    # Binary attachment header: 451-["eventName",{"_placeholder":true,"num":0}]
                    # Parse event name and wait for the next frame which is the actual payload
                    try:
                        json_part = msg.split("-", 1)[1]
                        frame = json.loads(json_part)
                        if isinstance(frame, list) and frame:
                            pending_event = frame[0]
                    except Exception:
                        pending_event = None
                elif msg.startswith("42"):
                    await self._parse_and_route_json(msg)
                elif pending_event is not None and (msg.startswith("{") or msg.startswith("[")):
                    # This is the binary payload following a 451- header
                    try:
                        payload = json.loads(msg)
                        await self._route_event(pending_event, payload)
                    except json.JSONDecodeError:
                        pass
                    finally:
                        pending_event = None
                        
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"WebSocket receive error: {e}")
        finally:
            was_connected = self.is_connected
            self.is_connected = False
            if was_connected and not getattr(self, "_disconnect_reported", False):
                self._disconnect_reported = True
                self._trigger_callback(self.on_disconnect)
                if not self._manual_disconnect:
                    if not self._reconnect_task or self._reconnect_task.done():
                        self._reconnect_task = asyncio.create_task(self._auto_reconnect_loop())
            
    async def _parse_and_route_json(self, msg: str) -> None:
        """Parse Socket.IO 42[...] frames and route them to slots."""
        try:
            json_data = json.loads(msg[2:])
            if not isinstance(json_data, list) or not json_data:
                return
            await self._route_event(json_data[0], json_data[1] if len(json_data) > 1 else {})
        except Exception as e:
            logger.debug(f"JSON routing failed: {e}")

    async def _route_event(self, event_type: str, payload: Any) -> None:
        """Route a named Socket.IO event and its payload to the correct slot or cache."""
        def get_direction(p: Dict[str, Any]) -> OrderDirection:
            act = p.get("action")
            cmd = p.get("command")
            if act == "call":
                return OrderDirection.CALL
            elif act == "put":
                return OrderDirection.PUT
            elif cmd is not None:
                # In Pocket Option Quick Options: 1 is PUT (sell), 0 is CALL (buy)
                return OrderDirection.PUT if cmd == 1 or str(cmd).lower() in ("1", "put") else OrderDirection.CALL
            return OrderDirection.CALL

        if event_type in ("successauth", "auth/success"):
            self.slots.auth_status.set(True)
            self._trigger_callback(self.on_connect)
            
        elif event_type == "NotAuthorized":
            logger.error("Server returned NotAuthorized — session may be invalid or expired")
            self.slots.auth_status.set(False)
            
        elif event_type == "successupdateBalance":
            if isinstance(payload, dict) and "balance" in payload:
                self._balance_cache = payload
                self._balance_cache_updated_at = datetime.now()
                if self.slots.balance.is_set():
                    self.slots.balance.clear()
                self.slots.balance.set(payload)
                balance_obj = Balance(
                    balance=float(payload.get("balance", 0.0)),
                    currency=payload.get("currency", "USD"),
                    is_demo=bool(payload.get("isDemo", self.is_demo)),
                    last_updated=datetime.now()
                )
                self._trigger_callback(self.on_balance_update, balance_obj)
            
        elif event_type == "successopenOrder":
            request_id = payload.get("requestId") if isinstance(payload, dict) else None
            if request_id is not None:
                self.slots.order_confirm(str(request_id)).set(payload)
            if isinstance(payload, dict):
                logger.debug(f"[DebugPayload] successopenOrder raw keys: {list(payload.keys())} - values: {payload}")
                deal_id = payload.get("id")
                if deal_id:
                    deal_id_str = str(deal_id)
                    order_info = None
                    if request_id is not None and request_id != 0 and request_id != "0":
                        order_info = self.active_orders.pop(str(request_id), None)
                        self._server_id_to_request_id[deal_id_str] = str(request_id)
                        
                    if order_info is None:
                        amount = float(payload.get("amount", 1.0))
                        asset = payload.get("asset", "UNKNOWN")
                        direction = get_direction(payload)
                        
                        placed_ts = float(payload.get("openTimestamp", time.time()))
                        duration = int(payload.get("time", 60))
                        
                        order_info = {
                            "amount": amount,
                            "asset": asset,
                            "direction": direction,
                            "duration": duration,
                            "placed_at": datetime.fromtimestamp(placed_ts) if placed_ts < 2000000000 else datetime.now()
                        }
                    self.active_orders[deal_id_str] = order_info
                    
        elif event_type == "updateOpenedDeals":
            if isinstance(payload, list):
                new_active = {}
                for deal in payload:
                    if isinstance(deal, dict) and "id" in deal:
                        deal_id = str(deal["id"])
                        amount = float(deal.get("amount", 1.0))
                        asset = deal.get("asset", "UNKNOWN")
                        direction = get_direction(deal)
                        
                        placed_ts = float(deal.get("openTimestamp", time.time()))
                        duration = int(deal.get("time", 60))
                        
                        new_active[deal_id] = {
                            "amount": amount,
                            "asset": asset,
                            "direction": direction,
                            "duration": duration,
                            "placed_at": datetime.fromtimestamp(placed_ts) if placed_ts < 2000000000 else datetime.now()
                        }
                # Update existing/new server deal IDs in self.active_orders
                for deal_id, info in new_active.items():
                    if deal_id in self.active_orders:
                        self.active_orders[deal_id].update(info)
                    else:
                        self.active_orders[deal_id] = info
                
                # Remove stale server deal IDs from self.active_orders (BUG-17)
                for key in list(self.active_orders.keys()):
                    if key.isdigit():
                        if key not in new_active:
                            # It is a server deal ID but not in the latest active list, so it has closed
                            self.active_orders.pop(key, None)
                            # Also check and pop the mapped request ID
                            req_id = self._server_id_to_request_id.pop(key, None)
                            if req_id:
                                self.active_orders.pop(req_id, None)
                    
        elif event_type == "failopenOrder":
            request_id = payload.get("requestId") if isinstance(payload, dict) else None
            if request_id:
                self.slots.order_confirm(request_id).set(payload)
                
        elif event_type == "successcloseOrder":
            if isinstance(payload, dict):
                def process_deal(deal: Dict[str, Any]) -> None:
                    deal_order_id = deal.get("id")
                    if not deal_order_id:
                        return
                    deal_order_str = str(deal_order_id)
                    lookup_id = self._server_id_to_request_id.get(deal_order_str, deal_order_str)
                    
                    original_order = self.active_orders.pop(lookup_id, {})
                    self.active_orders.pop(deal_order_str, None)
                    amount = original_order.get("amount", float(deal.get("amount", 1.0)))
                    profit = float(deal.get("profit", 0.0))
                    
                    if profit > amount:
                        status = OrderStatus.WIN
                    elif profit == 0:
                        status = OrderStatus.LOSE
                    else:
                        # 0 < profit <= amount: draw or partial refund
                        status = OrderStatus.DRAW
                        
                    order_res = OrderResult(
                        order_id=lookup_id,
                        asset=original_order.get("asset", deal.get("asset", "UNKNOWN")),
                        amount=amount,
                        direction=original_order.get("direction", get_direction(deal)),
                        duration=original_order.get("duration", int(deal.get("time", 60))),
                        status=status,
                        placed_at=original_order.get("placed_at", datetime.now()),
                        expires_at=datetime.now(),
                        profit=profit,
                        payout=deal.get("payout")
                    )
                    self.settled_orders[lookup_id] = order_res
                    self._trigger_callback(self.on_trade_settled, order_res)
                    self.slots.win_result(lookup_id).set(deal)

                order_id = payload.get("id")
                if order_id:
                    process_deal(payload)
                elif "deals" in payload and isinstance(payload["deals"], list):
                    for deal in payload["deals"]:
                        process_deal(deal)
                        
        elif event_type == "deals":
            deals_list = []
            if isinstance(payload, list):
                deals_list = payload
            elif isinstance(payload, dict) and "deals" in payload and isinstance(payload["deals"], list):
                deals_list = payload["deals"]
                
            if deals_list:
                new_active = {}
                for deal in deals_list:
                    if isinstance(deal, dict) and "id" in deal:
                        deal_id = str(deal["id"])
                        amount = float(deal.get("amount", 1.0))
                        asset = deal.get("asset", "UNKNOWN")
                        direction = get_direction(deal)
                        
                        placed_ts = float(deal.get("time", time.time()))
                        duration = int(deal.get("duration", 60))
                        
                        new_active[deal_id] = {
                            "amount": amount,
                            "asset": asset,
                            "direction": direction,
                            "duration": duration,
                            "placed_at": datetime.fromtimestamp(placed_ts) if placed_ts < 2000000000 else datetime.now()
                        }
                self.active_orders.clear()
                self.active_orders.update(new_active)
                
        elif event_type in ("updateHistoryNewFast", "loadHistoryPeriod", "loadHistoryPeriodFast"):
            # Candle history: payload is {"asset": ..., "period": ..., "history": [[ts, price], ...]} or has dict "data"
            if isinstance(payload, dict):
                asset = payload.get("asset")
                period = payload.get("period")
                index = payload.get("index")
                if asset and period:
                    key = f"{asset}_{period}"
                    candles = payload.get("history") or payload.get("candles", []) or payload.get("data", [])
                    if event_type == "updateHistoryNewFast":
                        # Only set the slot if we are actively waiting for it via get_candles
                        if getattr(self, "_waiting_for_change_symbol", None) == key:
                            self._waiting_for_change_symbol = None
                            self.slots.candles(key).set(candles)
                    else:
                        self.slots.candles(key).set(candles)
                        
                    if index:
                        self.slots.candles(f"{key}_{index}").set(candles)
                    
        elif event_type == "updateStream":
            # Real-time ticks: [[asset, timestamp, price], ...]
            if isinstance(payload, list):
                for tick in payload:
                    if isinstance(tick, list) and len(tick) >= 3 and isinstance(tick[0], str):
                        symbol = tick[0]
                        if symbol not in self._subscribed_assets:
                            continue
                            
                        timestamp = float(tick[1])
                        price = float(tick[2])
                        
                        self.realtime_price[symbol] = price
                        
                        # Smooth server time offset using EMA (BUG-31)
                        new_offset = timestamp - time.time()
                        if self.server_time_offset == 0.0:
                            self.server_time_offset = new_offset
                        else:
                            self.server_time_offset = 0.9 * self.server_time_offset + 0.1 * new_offset
                        
                        self._process_pending_orders(symbol, price)
                        
                        if symbol in self._candle_aggregators:
                            for period, aggregator in self._candle_aggregators[symbol].items():
                                candle, is_closed = aggregator.add_tick(price, timestamp)
                                self._trigger_callback(
                                    self.on_candle_update,
                                    symbol,
                                    period,
                                    candle,
                                    is_closed
                                )

        elif event_type == "updateAssets":
            # Full asset list: list of [id, symbol, name, category, ...]
            if isinstance(payload, list):
                self._assets_cache = []
                for item in payload:
                    if isinstance(item, list) and len(item) >= 3:
                        self._assets_cache.append({
                            "id": item[0],
                            "symbol": item[1],
                            "name": item[2],
                            "category": item[3] if len(item) > 3 else "unknown",
                            "payout": item[5] if len(item) > 5 else 0,
                            "is_open": bool(item[14]) if len(item) > 14 else False,
                        })

    async def _route_direct_json(self, data: Any) -> None:
        """Fallback route for raw JSON objects (e.g. balance, deals) without an event wrapper."""
        if isinstance(data, dict) and "balance" in data:
            self._balance_cache = data
            if not self.slots.balance.is_set():
                self.slots.balance.set(data)

    def get_server_time(self) -> float:
        """
        Get estimated synchronized server time in epoch seconds.
        
        Returns:
            float: Current server timestamp in seconds.
        """
        return time.time() + self.server_time_offset

    async def _auto_reconnect_loop(self) -> None:
        """Background loop to handle automatic reconnection with exponential backoff."""
        logger.info("Starting automatic reconnection loop...")
        attempt = 0
        max_delay = 60.0
        
        while not self.is_connected and not self._manual_disconnect:
            attempt += 1
            delay = min(2.0 ** attempt, max_delay)
            logger.info(f"Reconnection attempt {attempt} in {delay:.1f} seconds...")
            await asyncio.sleep(delay)
            
            if self._manual_disconnect:
                break
                
            try:
                if self._last_ssid is not None:
                    success = await self.connect(
                        ssid=self._last_ssid,
                        user_agent=self._last_ua,
                        ws_url=self._last_ws_url,
                        cookies=self._last_cookies
                    )
                else:
                    success = False
                
                if success:
                    logger.info("Successfully reconnected to PocketOption!")
                    for asset, timeframe in list(self._subscribed_assets.items()):
                        logger.info(f"Restoring subscription for {asset} ({timeframe}s)...")
                        payload = {
                            "asset": asset,
                            "period": timeframe
                        }
                        await self.send_message(f'42["changeSymbol",{json.dumps(payload)}]')
                    break
            except Exception as e:
                logger.error(f"Reconnection attempt {attempt} failed: {e}")

    def _process_pending_orders(self, symbol: str, price: float) -> None:
        """Process active client-side pending orders against the current price tick."""
        if not self.is_connected:
            return
            
        triggered = []
        for order in self.pending_orders:
            if order["symbol"] != symbol:
                continue
                
            last_price = order.get("last_price")
            target = order["target_price"]
            comparison = order.get("comparison", "touch")
            
            should_trigger = False
            
            if comparison == "gte" and price >= target:
                should_trigger = True
            elif comparison == "lte" and price <= target:
                should_trigger = True
            elif comparison == "cross_above" and last_price is not None and last_price < target and price >= target:
                should_trigger = True
            elif comparison == "cross_below" and last_price is not None and last_price > target and price <= target:
                should_trigger = True
            elif comparison == "touch":
                if last_price is not None:
                    if (last_price <= target <= price) or (last_price >= target >= price):
                        should_trigger = True
                else:
                    if price == target:
                        should_trigger = True
                        
            order["last_price"] = price
            
            if should_trigger:
                triggered.append(order)
                
        for order in triggered:
            if order in self.pending_orders:
                self.pending_orders.remove(order)
                
            logger.info(f"[PendingOrder] Triggered and executing trade for {order['symbol']} at {price} (Target: {order['target_price']})")
            try:
                async def execute_pending_buy(o):
                    try:
                        await getattr(self, "buy")(
                            amount=o["amount"],
                            asset=o["symbol"],
                            action=o["action"],
                            duration=o["duration"]
                        )
                    except Exception as e:
                        logger.error(f"[PendingOrder] Failed to execute triggered trade for {o['symbol']}: {e}", exc_info=True)
                
                asyncio.get_running_loop().create_task(execute_pending_buy(order))
            except RuntimeError:
                pass

