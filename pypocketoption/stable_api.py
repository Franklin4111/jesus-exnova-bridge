"""pypocketoption stable high-level API wrapper."""

import asyncio
import json
import logging
import time
import uuid
from typing import Optional, Dict, Any, List, Union
from datetime import datetime, timedelta

from pypocketoption.api import PocketOptionAPI, REGIONS
from pypocketoption.auth import load_cached_session, load_cached_user_agent, load_cached_ws_url, load_cached_cookies, save_session, get_ssid_via_browser, load_credentials
from pypocketoption.exceptions import PocketOptionError, AuthenticationError, ConnectionError
from pypocketoption.types import Balance, Candle, OrderDirection, OrderStatus, OrderResult
from pypocketoption.utils.candles import CandleAggregator

logger = logging.getLogger("pypocketoption.client")
logger.setLevel(logging.INFO)

class PocketOption(PocketOptionAPI):
    """High-level user interface for PocketOption client."""

    def __init__(
        self,
        email: Optional[str] = None,
        password: Optional[str] = None,
        is_demo: bool = True,
        region: Optional[str] = None,
        headless: bool = False
    ):
        super().__init__(is_demo=is_demo, region=region)
        self.email = email
        self.password = password
        self.headless = headless
        
        # If credentials not provided, load from .env
        if not self.email or not self.password:
            env_email, env_password = load_credentials()
            self.email = self.email or env_email
            self.password = self.password or env_password

        # Active order tracking
        self.active_orders: Dict[str, Dict[str, Any]] = {}

    async def connect(
        self,
        ssid: Optional[str] = None,
        user_agent: Optional[str] = None,
        ws_url: Optional[str] = None,
        cookies: Optional[str] = None,
        headless: Optional[bool] = None
    ) -> bool:
        """
        Connect to PocketOption.
        Checks for cached SSID session first, then falls back to Selenium browser sign-in.
        """
        if ssid:
            try:
                success = await super().connect(ssid, user_agent, ws_url, cookies)
                if success:
                    return True
            except Exception as e:
                logger.error(f"Explicit credentials connection failed: {e}")
                return False

        ssid_cached = load_cached_session()
        user_agent_cached = load_cached_user_agent()
        ws_url_cached = load_cached_ws_url()
        cookies_cached = load_cached_cookies()
        
        if ssid_cached:
            try:
                # Try connecting with cached SSID
                success = await super().connect(ssid_cached, user_agent_cached, ws_url_cached, cookies_cached)
                if success:
                    return True
            except Exception as e:
                logger.warning(f"Cached session connection failed: {e}. Attempting browser login...")
        
        # Run Selenium fallback login to extract fresh SSID
        try:
            hl = headless if headless is not None else getattr(self, "headless", False)
            logger.warning("No cached session found or validation failed. Launching browser to obtain a fresh session...")
            ssid_fresh = await get_ssid_via_browser(headless=hl, is_demo=self.is_demo)
            user_agent_fresh = load_cached_user_agent()
            ws_url_fresh = load_cached_ws_url()
            cookies_fresh = load_cached_cookies()
            success = await super().connect(ssid_fresh, user_agent_fresh, ws_url_fresh, cookies_fresh)
            return success
        except Exception as e:
            logger.error(f"Failed to connect via browser session: {e}")
            return False

    async def get_balance(self) -> Balance:
        """Retrieve the current account balance."""
        # Return cached balance if already received during handshake
        if self._balance_cache:
            data = self._balance_cache
            return Balance(
                balance=float(data.get("balance", 0.0)),
                currency=data.get("currency", "USD"),
                is_demo=bool(data.get("isDemo", self.is_demo)),
                last_updated=getattr(self, "_balance_cache_updated_at", None) or datetime.now()
            )
        
        # Otherwise request a fresh balance
        self.slots.balance.clear()
        await self.send_message('42["getBalance"]')
        try:
            data = await self.slots.balance.wait(timeout=10.0)
            return Balance(
                balance=float(data.get("balance", 0.0)),
                currency=data.get("currency", "USD"),
                is_demo=bool(data.get("isDemo", self.is_demo)),
                last_updated=datetime.now()
            )
        except asyncio.TimeoutError:
            raise PocketOptionError("Timed out waiting for balance response.")

    def get_assets(self, category: Optional[str] = None) -> List[Dict]:
        """
        Return cached asset list received during connection handshake.
        
        Args:
            category: Optional filter by category (e.g. "currency", "stock", "crypto", "otc")
        
        Returns:
            List of dicts with keys: id, symbol, name, category
        """
        assets = self._assets_cache
        if category:
            cat = category.lower()
            assets = [a for a in assets if cat in a.get("category", "").lower()]
        return assets

    def is_asset_tradable(self, symbol: str) -> bool:
        """
        Check if an asset is active and open for trading.
        
        Args:
            symbol: Symbol name (e.g. "EURUSD_otc")
            
        Returns:
            bool: True if the asset is active and open, False otherwise.
        """
        for asset in self._assets_cache:
            if asset.get("symbol") == symbol:
                return bool(asset.get("is_open", False))
        return False

    def get_highest_payout_assets(
        self,
        min_payout: float = 0.0,
        category: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """
        Filter active and open assets by minimum payout rate, sorted in descending order of payout.
        
        Args:
            min_payout: Minimum payout rate percentage (e.g. 80.0)
            category: Optional category filter (e.g. "currency", "stock")
            
        Returns:
            List[Dict[str, Any]]: Sorted list of asset dictionaries.
        """
        filtered = []
        for asset in self._assets_cache:
            if not asset.get("is_open", False):
                continue
            
            payout = float(asset.get("payout", 0.0))
            if payout < min_payout:
                continue
                
            if category:
                cat = category.lower()
                if cat not in asset.get("category", "").lower():
                    continue
                    
            filtered.append(asset)
            
        # Sort by payout descending
        filtered.sort(key=lambda x: x.get("payout", 0.0), reverse=True)
        return filtered

    def setup_candle_stream(self, symbol: str, periods: List[int] = [60]) -> None:
        """
        Configure timeframe aggregators to build live candles from streamed ticks.
        
        Args:
            symbol: Asset symbol (e.g. "EURUSD_otc")
            periods: List of timeframes in seconds (default: [60])
        """
        if symbol not in self._candle_aggregators:
            self._candle_aggregators[symbol] = {}
            
        for period in periods:
            if period not in self._candle_aggregators[symbol]:
                self._candle_aggregators[symbol][period] = CandleAggregator(symbol, period_seconds=period)

    async def buy(self, amount: float, asset: str, action: str, duration: int) -> OrderResult:
        """
        Place a binary options trade.
        
        Args:
            amount: Amount in USD to trade (e.g. 1.0)
            asset: Asset name (e.g. "EURUSD_otc")
            action: Trade direction ("call"/"put", "up"/"down", "buy"/"sell")
            duration: Option duration in seconds (e.g. 60)
            
        Returns:
            OrderResult: Detail of the placed order.
        """
        # Map trade action string
        action_clean = action.lower().strip()
        if action_clean in ("call", "up", "buy"):
            direction = OrderDirection.CALL
        elif action_clean in ("put", "down", "sell"):
            direction = OrderDirection.PUT
        else:
            raise ValueError(f"Invalid trade action: {action}")

        # Unique request ID
        request_id = str(uuid.uuid4())
        
        self.slots.order_confirm(request_id).clear()
        
        # Format payload
        payload = {
            "asset": asset,
            "amount": amount,
            "action": "call" if direction == OrderDirection.CALL else "put",
            "isDemo": 1 if self.is_demo else 0,
            "requestId": request_id,
            "optionType": 100,  # Fast option type
            "time": duration
        }
        message = f'42["openOrder",{json.dumps(payload)}]'
        
        # Save order context locally before sending
        placed_at = datetime.now()
        self.active_orders[request_id] = {
            "amount": amount,
            "asset": asset,
            "direction": direction,
            "duration": duration,
            "placed_at": placed_at
        }
        
        logger.info(f"Placing option: {direction.value} {asset} ${amount} ({duration}s)...")
        await self.send_message(message)
        
        try:
            confirm = await self.slots.order_confirm(request_id).wait(timeout=15.0)
            
            # Check if server rejected the order (failopenOrder response)
            if "error" in confirm:
                self.active_orders.pop(request_id, None)
                raise PocketOptionError(f"Order rejected by server: {confirm['error']}")
            
            logger.info(f"Order confirmed successfully: ID {confirm.get('id')}")
            
            # Map request ID to the server order ID if returned
            server_id = confirm.get("id")
            if server_id:
                self._server_id_to_request_id[str(server_id)] = request_id
                
            return OrderResult(
                order_id=request_id,
                asset=asset,
                amount=amount,
                direction=direction,
                duration=duration,
                status=OrderStatus.ACTIVE,
                placed_at=placed_at,
                expires_at=placed_at + timedelta(seconds=duration),
                payout=confirm.get("payout")
            )
        except asyncio.TimeoutError:
            self.active_orders.pop(request_id, None)
            raise PocketOptionError("Timed out waiting for order placement confirmation.")

    async def check_win(self, order_id: str, timeout: float = 300.0) -> OrderResult:
        """
        Block and wait for the trade result.
        
        Args:
            order_id: The request_id returned when the order was placed.
            timeout: Maximum wait time in seconds (default 5 minutes).
            
        Returns:
            OrderResult: The final outcome of the trade.
        """
        if order_id in self.settled_orders:
            return self.settled_orders.pop(order_id)

        slot = self.slots.win_result(order_id)
        try:
            await slot.wait(timeout=timeout)
        except asyncio.TimeoutError:
            raise PocketOptionError(f"Timed out waiting for trade result of order {order_id}")
        finally:
            self.slots.release_win_result(order_id)
            
        result = self.settled_orders.pop(order_id, None)
        if result is None:
            raise PocketOptionError(f"Trade settled, but no result found for order {order_id}")
        return result

    async def get_candles(self, asset: str, timeframe: int, count: int = 100) -> List[Candle]:
        """
        Fetch historical candle data for a given asset and timeframe.
        
        Args:
            asset: Asset name (e.g. "EURUSD_otc")
            timeframe: Period in seconds (e.g. 60 for M1)
            count: Number of candles (currently returned as raw history list from broker)
        """
        key = f"{asset}_{timeframe}"
        self.slots.candles(key).clear()
        self._waiting_for_change_symbol = key # Set flag to handle push updates (BUG-34)
        
        # Check if we need to restore another symbol's subscription afterwards (BUG-23)
        restore_asset = None
        restore_timeframe = None
        if getattr(self, "_last_active_subscribed_symbol", None) and self._last_active_subscribed_symbol != asset:
            restore_asset = self._last_active_subscribed_symbol
            restore_timeframe = self._subscribed_assets.get(restore_asset, 60)
            
        # Request history / change symbol subscription
        payload = {
            "asset": asset,
            "period": timeframe
        }
        await self.send_message(f'42["changeSymbol",{json.dumps(payload)}]')
        
        try:
            raw_candles = await self.slots.candles(key).wait(timeout=15.0)
            
            parsed_candles: List[Candle] = []
            for item in raw_candles:
                if isinstance(item, dict):
                    # Direct dict bar: {"time": ..., "open": ..., "close": ..., "high": ..., "low": ..., "volume": ...}
                    parsed_candles.append(Candle(
                        timestamp=datetime.fromtimestamp(float(item.get("time") or 0)),
                        open=float(item.get("open") or 0.0),
                        high=float(item.get("high") or 0.0),
                        low=float(item.get("low") or 0.0),
                        close=float(item.get("close") or 0.0),
                        volume=float(item.get("volume") or 0.0),
                        asset=asset,
                        timeframe=timeframe
                    ))
                elif isinstance(item, (list, tuple)):
                    if len(item) >= 5:
                        # Full OHLCV bar: [timestamp, open, high, low, close, volume?]
                        parsed_candles.append(Candle(
                            timestamp=datetime.fromtimestamp(float(item[0])),
                            open=float(item[1]),
                            high=float(item[2]),
                            low=float(item[3]),
                            close=float(item[4]),
                            volume=float(item[5]) if len(item) > 5 else 0.0,
                            asset=asset,
                            timeframe=timeframe
                        ))
                    elif len(item) == 2:
                        # Tick data: [timestamp, price] — aggregate into period candles
                        ts = float(item[0])
                        price = float(item[1])
                        bar_ts = int(ts // timeframe) * timeframe
                        if parsed_candles and parsed_candles[-1].timestamp == datetime.fromtimestamp(bar_ts):
                            bar = parsed_candles[-1]
                            bar.high = max(bar.high, price)
                            bar.low = min(bar.low, price)
                            bar.close = price
                        else:
                            parsed_candles.append(Candle(
                                timestamp=datetime.fromtimestamp(bar_ts),
                                open=price,
                                high=price,
                                low=price,
                                close=price,
                                volume=0.0,
                                asset=asset,
                                timeframe=timeframe
                            ))
            return parsed_candles
        except asyncio.TimeoutError:
            raise PocketOptionError(f"Timed out waiting for candle history for {asset}.")
        finally:
            self.slots.release_candles(key)
            self._waiting_for_change_symbol = None
            if restore_asset and restore_timeframe:
                logger.info(f"Restoring tick stream subscription for {restore_asset}...")
                payload = {
                    "asset": restore_asset,
                    "period": restore_timeframe
                }
                # Use send_message in a background task so it doesn't block the return of historical candles
                asyncio.create_task(self.send_message(f'42["changeSymbol",{json.dumps(payload)}]'))

    async def get_candles_history(self, asset: str, timeframe: int, limit: Optional[int] = None, days: Optional[float] = None, progress_callback: Any = None) -> List[Candle]:
        """
        Fetch extensive historical candle data for an asset using pagination.
        
        Args:
            asset: Asset name (e.g. "EURUSD_otc")
            timeframe: Period in seconds (e.g. 60 for M1)
            limit: Maximum number of candles to retrieve (optional)
            days: Time span in days to retrieve (optional)
            progress_callback: Callback function called on each page retrieval (optional)
        """
        if limit is None and days is None:
            days = 1.0 # Default to 1 day if not specified
            
        key = f"{asset}_{timeframe}"
        all_candles: List[Candle] = []
        seen_timestamps = set()
        
        current_time = int(time.time())
        target_duration = timedelta(days=days) if days else None
        start_time = datetime.now()
        
        try:
            while True:
                self.slots.candles(key).clear()
            
                payload = {
                    "asset": asset,
                    "index": current_time,
                    "time": current_time,
                    "offset": 3600 * 24, # Fetch standard daily chunks
                    "period": timeframe
                }
                await self.send_message(f'42["loadHistoryPeriod",{json.dumps(payload)}]')
                
                try:
                    raw_candles = await self.slots.candles(key).wait(timeout=10.0)
                    if not raw_candles:
                        break
                        
                    # Parse the current batch of candles
                    parsed_batch: List[Candle] = []
                    for item in raw_candles:
                        if isinstance(item, dict):
                            c = Candle(
                                timestamp=datetime.fromtimestamp(float(item.get("time") or 0)),
                                open=float(item.get("open") or 0.0),
                                high=float(item.get("high") or 0.0),
                                low=float(item.get("low") or 0.0),
                                close=float(item.get("close") or 0.0),
                                volume=float(item.get("volume") or 0.0),
                                asset=asset,
                                timeframe=timeframe
                            )
                            parsed_batch.append(c)
                        elif isinstance(item, (list, tuple)):
                            if len(item) >= 5:
                                c = Candle(
                                    timestamp=datetime.fromtimestamp(float(item[0])),
                                    open=float(item[1]),
                                    high=float(item[2]),
                                    low=float(item[3]),
                                    close=float(item[4]),
                                    volume=float(item[5]) if len(item) > 5 else 0.0,
                                    asset=asset,
                                    timeframe=timeframe
                                )
                                parsed_batch.append(c)
                            elif len(item) == 2:
                                # Tick data: aggregate ticks
                                ts = float(item[0])
                                price = float(item[1])
                                bar_ts = int(ts // timeframe) * timeframe
                                if parsed_batch and parsed_batch[-1].timestamp == datetime.fromtimestamp(bar_ts):
                                    bar = parsed_batch[-1]
                                    bar.high = max(bar.high, price)
                                    bar.low = min(bar.low, price)
                                    bar.close = price
                                else:
                                    parsed_batch.append(Candle(
                                        timestamp=datetime.fromtimestamp(bar_ts),
                                        open=price,
                                        high=price,
                                        low=price,
                                        close=price,
                                        volume=0.0,
                                        asset=asset,
                                        timeframe=timeframe
                                    ))
                    
                    if not parsed_batch:
                        break
                        
                    # Filter out duplicates and append
                    new_candles = []
                    for c in parsed_batch:
                        if c.timestamp not in seen_timestamps:
                            seen_timestamps.add(c.timestamp)
                            new_candles.append(c)
                            
                    if not new_candles:
                        break
                        
                    all_candles.extend(new_candles)
                    
                    # Find oldest timestamp in current batch
                    sorted_batch = sorted(parsed_batch, key=lambda x: x.timestamp)
                    oldest_dt = sorted_batch[0].timestamp
                    current_time = int(oldest_dt.timestamp())
                    
                    # Trigger progress callback if provided
                    if progress_callback:
                        if target_duration:
                            total_secs = int(target_duration.total_seconds())
                            elapsed_secs = int((start_time - oldest_dt).total_seconds())
                            remaining_secs = max(0, total_secs - elapsed_secs)
                        elif limit:
                            total_secs = limit
                            remaining_secs = max(0, limit - len(all_candles))
                        else:
                            total_secs = 0
                            remaining_secs = 0
                        try:
                            progress_callback(remaining_secs, total_secs, len(all_candles), 1)
                        except Exception:
                            pass
                    
                    # Check exit criteria using datetime.now() so long-running pagination
                    # doesn't break early against a stale start_time snapshot (BUG-06)
                    if target_duration and oldest_dt < (datetime.now() - target_duration):
                        break
                        
                    if limit and len(all_candles) >= limit:
                        all_candles = all_candles[:limit]
                        break
                        
                    await asyncio.sleep(0.02) # brief pause to prevent rate limiting
                    
                except asyncio.TimeoutError:
                    logger.warning(f"Timeout waiting for candle history chunk for {asset}.")
                    break
        finally:
            self.slots.release_candles(key)
                
        # Return sorted ascending
        all_candles = sorted(all_candles, key=lambda x: x.timestamp)
        return all_candles

    async def get_candles_history_parallel(
        self, 
        asset: str, 
        timeframe: int, 
        days: float, 
        concurrency: int = 15, 
        progress_callback: Any = None
    ) -> List[Candle]:
        """
        Fetch historical candles in parallel using pre-calculated time grids.
        
        Args:
            asset: Asset symbol (e.g., EURUSD_otc)
            timeframe: Timeframe in seconds (e.g. 60 for M1)
            days: Days of history to fetch
            concurrency: Number of parallel requests (default 15)
            progress_callback: Progress callback
        """
        # Calculate time chunk size (150 candles = 150 * timeframe seconds)
        chunk_seconds = 150 * timeframe
        total_seconds = int(days * 86400)
        
        # Calculate the start timestamps of all chunks
        now_ts = int(time.time())
        timestamps = [now_ts - i * chunk_seconds for i in range(total_seconds // chunk_seconds + 1)]
        
        all_candles: List[Candle] = []
        seen_timestamps = set()
        completed_count = 0
        total_requests = len(timestamps)
        
        semaphore = asyncio.Semaphore(concurrency)
        
        async def fetch_chunk(target_ts: int):
            nonlocal completed_count
            key = f"{asset}_{timeframe}_{target_ts}"
            
            lock = self._history_locks.setdefault(key, asyncio.Lock())
            async with lock:
                async with semaphore:
                    # Add a tiny delay to pace out concurrent requests and prevent drops
                    await asyncio.sleep(0.04)
                
                payload = {
                    "asset": asset,
                    "index": target_ts,
                    "time": target_ts,
                    "offset": chunk_seconds,
                    "period": timeframe
                }
                
                # Retry loop for resilience
                for attempt in range(3):
                    self.slots.candles(key).clear()
                    await self.send_message(f'42["loadHistoryPeriod",{json.dumps(payload)}]')
                    try:
                        raw_candles = await self.slots.candles(key).wait(timeout=1.5)
                        if raw_candles:
                            # Parse candles
                            chunk_candles = []
                            for item in raw_candles:
                                if isinstance(item, dict):
                                    c = Candle(
                                        timestamp=datetime.fromtimestamp(float(item.get("time") or 0)),
                                        open=float(item.get("open") or 0.0),
                                        high=float(item.get("high") or 0.0),
                                        low=float(item.get("low") or 0.0),
                                        close=float(item.get("close") or 0.0),
                                        volume=float(item.get("volume") or 0.0),
                                        asset=asset,
                                        timeframe=timeframe
                                    )
                                    chunk_candles.append(c)
                                elif isinstance(item, (list, tuple)) and len(item) >= 5:
                                    c = Candle(
                                        timestamp=datetime.fromtimestamp(float(item[0])),
                                        open=float(item[1]),
                                        high=float(item[2]),
                                        low=float(item[3]),
                                        close=float(item[4]),
                                        volume=float(item[5]) if len(item) > 5 else 0.0,
                                        asset=asset,
                                        timeframe=timeframe
                                    )
                                    chunk_candles.append(c)
                            return chunk_candles
                    except asyncio.TimeoutError:
                        pass
                    finally:
                        self.slots.release_candles(key)
                        self._history_locks.pop(key, None)
                    await asyncio.sleep(0.2) # retry wait
                return []

        # Create tasks
        tasks = [asyncio.create_task(fetch_chunk(ts)) for ts in timestamps]
        
        # We gather results as they complete to trigger progress updates
        for chunk_future in asyncio.as_completed(tasks):
            chunk_candles = await chunk_future
            completed_count += 1
            
            # Deduplicate and append
            for c in chunk_candles:
                if c.timestamp not in seen_timestamps:
                    seen_timestamps.add(c.timestamp)
                    all_candles.append(c)
                    
            if progress_callback:
                try:
                    remaining_req = total_requests - completed_count
                    progress_callback(remaining_req, total_requests, len(all_candles), 1)
                except Exception:
                    pass
                    
        all_candles.sort(key=lambda x: x.timestamp)
        return all_candles

    async def _fetch_historical_batch(
        self,
        asset: str,
        fetch_time: int,
        offset: int,
        period: int,
        index: int,
        timeout: float = 5.0
    ) -> List[Any] | None:
        """Fetch raw candles for a specific timestamp and index."""
        key = f"{asset}_{period}_{index}"
        payload = {
            "asset": asset,
            "index": index,
            "time": fetch_time,
            "offset": offset,
            "period": period
        }
        self.slots.candles(key).clear()
        try:
            await self.send_message(f'42["loadHistoryPeriod",{json.dumps(payload)}]')
            raw_candles = await self.slots.candles(key).wait(timeout=timeout)
            return raw_candles
        except asyncio.TimeoutError:
            return None
        finally:
            self.slots.release_candles(key)

    async def get_historical_candles(
        self,
        asset: str,
        amount_of_seconds: int,
        period: int,
        timeout: float = 5.0,
        max_workers: int = 5,
        progress_callback: Any = None
    ) -> List[Candle]:
        """
        Retrieves extensive historical candle data using a hybrid parallel-sequential approach (matching pyquotex).
        Divides the total time range into blocks assigned to parallel workers.
        Each worker fetches its block sequentially to ensure no gaps.
        """
        all_candles_map: Dict[datetime, Candle] = {}
        current_time = int(time.time())
        target_start_time = current_time - amount_of_seconds

        # Divide total range into large blocks for each worker
        block_size = amount_of_seconds // max_workers
        chunk_seconds = period * 200 # Request size per batch
        semaphore = asyncio.Semaphore(max_workers)
        
        # A simple thread-safe/coroutine-safe counter for request index
        class Counter:
            def __init__(self):
                self.val = int(time.time() * 1000) % 10000000
            def next(self):
                self.val += 1
                return self.val
        
        counter = Counter()

        async def worker(start_t: int, end_t: int, worker_id: int) -> List[Candle]:
            worker_candles: Dict[datetime, Candle] = {}
            worker_label = f"Worker-{worker_id}"
            
            async with semaphore:
                oldest_t = start_t
                while oldest_t > end_t:
                    index = counter.next()

                    raw_data = await self._fetch_historical_batch(
                        asset, oldest_t, chunk_seconds, period, index, timeout
                    )

                    if not raw_data:
                        # Gap or error, jump back to try continuing
                        oldest_t -= chunk_seconds
                        await asyncio.sleep(0.2)
                        continue

                    # Parse raw_candles into Candle objects
                    parsed_candles: List[Candle] = []
                    for item in raw_data:
                        if isinstance(item, dict):
                            c = Candle(
                                timestamp=datetime.fromtimestamp(float(item.get("time") or 0)),
                                open=float(item.get("open") or 0.0),
                                high=float(item.get("high") or 0.0),
                                low=float(item.get("low") or 0.0),
                                close=float(item.get("close") or 0.0),
                                volume=float(item.get("volume") or 0.0),
                                asset=asset,
                                timeframe=period
                            )
                            parsed_candles.append(c)
                        elif isinstance(item, (list, tuple)) and len(item) >= 5:
                            c = Candle(
                                timestamp=datetime.fromtimestamp(float(item[0])),
                                open=float(item[1]),
                                high=float(item[2]),
                                low=float(item[3]),
                                close=float(item[4]),
                                volume=float(item[5]) if len(item) > 5 else 0.0,
                                asset=asset,
                                timeframe=period
                            )
                            parsed_candles.append(c)

                    if not parsed_candles:
                        oldest_t -= chunk_seconds
                        await asyncio.sleep(0.2)
                        continue

                    # Process and find new boundary
                    batch_times = []
                    for c in parsed_candles:
                        ts = int(c.timestamp.timestamp())
                        if ts >= end_t and ts <= start_t:
                            worker_candles[c.timestamp] = c
                            batch_times.append(ts)

                    if not batch_times:
                        oldest_t -= chunk_seconds
                        await asyncio.sleep(0.2)
                        continue

                    batch_times.sort()
                    new_oldest = batch_times[0]

                    if progress_callback:
                        # Report progress based on how much of the block is covered
                        total_secs = start_t - end_t
                        completed_secs = start_t - new_oldest
                        remaining_secs = max(0, total_secs - completed_secs)
                        try:
                            progress_callback(
                                remaining_secs,
                                total_secs,
                                len(worker_candles),
                                worker_label
                            )
                        except Exception:
                            pass

                    if new_oldest >= oldest_t:
                        oldest_t -= chunk_seconds
                    else:
                        oldest_t = new_oldest

                    # Small throttle
                    await asyncio.sleep(0.1)

            return list(worker_candles.values())

        # Launch workers for each block
        tasks = []
        for i in range(max_workers):
            s = current_time - (i * block_size)
            if i == max_workers - 1:
                e = target_start_time
            else:
                e = s - block_size
            tasks.append(worker(s, e, i))

        results = await asyncio.gather(*tasks)

        # Merge results and deduplicate
        for batch in results:
            for c in batch:
                all_candles_map[c.timestamp] = c

        return sorted(all_candles_map.values(), key=lambda x: x.timestamp)

    async def start_realtime_price(self, asset: str, timeframe: int) -> None:
        """Subscribe to real-time price updates for an asset."""
        self._subscribed_assets[asset] = timeframe
        self._last_active_subscribed_symbol = asset
        payload = {
            "asset": asset,
            "period": timeframe
        }
        await self.send_message(f'42["changeSymbol",{json.dumps(payload)}]')

    async def stop_realtime_price(self, asset: str) -> None:
        """Unsubscribe/stop tracking real-time price updates for an asset.
        
        Note: PocketOption's broker protocol has no explicit unsubscribe message.
        Removing from _subscribed_assets causes client-side tick filtering to ignore
        further updateStream frames for this asset. Server-side streaming will continue
        until a different changeSymbol is issued.
        """
        if asset in self._subscribed_assets:
            del self._subscribed_assets[asset]
            logger.info(f"Stopped tracking real-time prices for {asset} (client-side only).")

    def buy_pending(
        self,
        amount: float,
        asset: str,
        action: str,
        strike_price: float,
        duration: int,
        comparison: str = "touch",
        timeframe: int = 60
    ) -> str:
        """
        Place a client-side pending/limit order. Once the target price is touched or crossed,
        the trade is automatically executed.
        
        Args:
            amount: Trade amount in USD.
            asset: Symbol name (e.g. "EURUSD_otc").
            action: Trade direction ("call"/"put").
            strike_price: Target asset price to trigger order execution.
            duration: Option duration in seconds.
            comparison: Trigger condition ("touch", "gte", "lte", "cross_above", "cross_below").
            timeframe: Tick stream subscription timeframe in seconds (default 60).
            
        Returns:
            str: Unique pending order ID.
        """
        pending_id = str(uuid.uuid4())
        
        order = {
            "id": pending_id,
            "symbol": asset,
            "target_price": strike_price,
            "action": action,
            "amount": amount,
            "duration": duration,
            "comparison": comparison,
            "last_price": self.realtime_price.get(asset)
        }
        
        self.pending_orders.append(order)
        
        # Make sure we start streaming quotes for this asset if we are connected and not yet subscribed
        if self.is_connected and asset not in self._subscribed_assets:
            try:
                asyncio.get_running_loop().create_task(self.start_realtime_price(asset, timeframe))
            except RuntimeError:
                pass
        
        logger.info(f"[PendingOrder] Created client-side limit order {pending_id} for {asset} at target {strike_price} ({comparison})")
        return pending_id

    def cancel_pending_order(self, pending_id: str) -> bool:
        """
        Cancel a pending client-side limit order.
        
        Args:
            pending_id: The unique pending order ID returned by buy_pending.
            
        Returns:
            bool: True if found and canceled, False otherwise.
        """
        for order in self.pending_orders:
            if order["id"] == pending_id:
                self.pending_orders.remove(order)
                logger.info(f"[PendingOrder] Canceled limit order {pending_id}")
                return True
        return False

    async def sell_option(self, amount: float, asset: str, duration: int) -> OrderResult:
        """
        Alias/compatibility wrapper to execute a PUT (sell) binary option trade.
        """
        return await self.buy(amount, asset, "put", duration)

    async def __aenter__(self) -> "PocketOption":
        success = await self.connect(headless=self.headless)
        if not success:
            raise ConnectionError("Failed to connect and authenticate context client.")
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb) -> None:
        await self.disconnect()
