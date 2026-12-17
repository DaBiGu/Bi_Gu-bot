from __future__ import annotations
import aiohttp, asyncio, json, os, threading, time
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from nonebot.log import logger
from utils.utils import get_IO_path
from . import binance_market as bm
from . import card_data as tc
from .utils import ORDER_TYPE_CN, ago, format_ms, price as fmt_price, qty as fmt_qty, to_float, to_int
MAX_SEEN = 5000
MAX_ORDERS = 500

class ListenKeyExpired(Exception): pass
class BinanceLiveSync:
    def __init__(self) -> None:
        self.lock = threading.RLock()
        self.subscriber_ids: set[int] = set()
        self.positions: dict[str, dict[str, Any]] = {}
        self.symbol_meta: dict[str, dict[str, Any]] = {}
        self.orders: dict[str, dict[str, Any]] = {}
        self.seen: dict[str, None] = {}
        self.send: Callable[[int, str], None] | None = None
        self.send_image: Callable[[int, str], None] | None = None
        self.card_tasks: set[asyncio.Task[Any]] = set()
        self.listen_key: str | None = None
        self.running = False
        self.linked = False
        self.has_connected = False
        self.thread: threading.Thread | None = None
        self.stop_event = threading.Event()
        self.loop: asyncio.AbstractEventLoop | None = None
        self.ws: Any = None
        self.stream_done: asyncio.Event | None = None
        self.stream_error = ""
        self.stream_expired = False
        self.started_at = 0.0
        self.last_connected_at = 0.0
        self.last_event_at = 0.0
        self.event_count = 0
        self.last_error = ""
        self.wallet: dict[str, float] = {}
        self.groups_file = os.environ.get("CRYPTO_LIVE_GROUPS_FILE") or get_IO_path("crypto_live_groups", "json")
        self.load_subscribers()

    def load_subscribers(self) -> None:
        try:
            with open(self.groups_file, "r", encoding="utf-8") as file: data = json.load(file)
            if isinstance(data, list): self.subscriber_ids = {int(item) for item in data}
        except FileNotFoundError: pass
        except Exception as exc: logger.warning(f"读取实盘同步群列表失败：{exc}")

    def save_subscribers(self) -> None:
        try:
            os.makedirs(os.path.dirname(self.groups_file), exist_ok=True)
            temp_path = self.groups_file + ".tmp"
            with open(temp_path, "w", encoding="utf-8") as file: json.dump(sorted(self.subscriber_ids), file, ensure_ascii=False)
            os.replace(temp_path, self.groups_file)
        except Exception as exc: logger.warning(f"保存实盘同步群列表失败：{exc}")

    def subscribe(self, group_id: int) -> bool:
        with self.lock:
            if group_id in self.subscriber_ids: return False
            self.subscriber_ids.add(group_id)
            self.save_subscribers()
            return True

    def unsubscribe(self, group_id: int) -> bool:
        with self.lock:
            if group_id not in self.subscriber_ids: return False
            self.subscriber_ids.discard(group_id)
            self.save_subscribers()
            return True

    def subscribers(self) -> list[int]:
        with self.lock: return sorted(self.subscriber_ids)

    def set_sender(self, sender: Callable[[int, str], None] | None) -> None:
        self.send = sender

    def set_image_sender(self, sender: Callable[[int, str], None] | None) -> None:
        self.send_image = sender

    @property
    def started(self) -> bool:
        return self.running

    @property
    def connected(self) -> bool:
        return self.linked

    def status_text(self) -> str:
        with self.lock:
            started = self.running
            connected = self.linked
            key = bm.masked_key()
            listen_key = self.listen_key or ""
            subscribers = len(self.subscriber_ids)
            positions = sum(1 for item in self.positions.values() if item.get("amount", 0) > 0)
            last_event = self.last_event_at
            event_count = self.event_count
            error = self.last_error
            started_at = self.started_at
        if not bm.has_credentials(): state = "未配置 API Key"
        elif started and connected: state = "运行中（已连接）"
        elif started: state = "运行中（连接中/重连中）"
        else: state = "未启动"
        lines = ["Binance 永续实盘同步", f"状态：{state}", f"API Key：{key}", f"订阅群：{subscribers} 个",
            f"当前持仓：{positions} 个", f"累计事件：{event_count} 条", f"最近事件：{ago(last_event)}",
            f"启动时间：{format_ms(started_at * 1000) if started_at else '-'}"]
        if listen_key: lines.append(f"listenKey：…{listen_key[-6:]}")
        if error: lines.append(f"最近错误：{error}")
        if not started: lines.append("提示：发送 /crypto sync on 开启本群同步")
        return "\n".join(lines)

    def positions_text(self) -> str:
        try: rows = bm.get_position_risk()
        except bm.BinanceError as exc: return f"持仓获取失败：{exc}"
        except Exception as exc: return f"持仓获取失败：{type(exc).__name__}"
        items = []
        for row in rows:
            amount = to_float(row.get("positionAmt"))
            if abs(amount) < 1e-12: continue
            side = str(row.get("positionSide") or "BOTH").upper()
            direction = side if side in ("LONG", "SHORT") else ("LONG" if amount > 0 else "SHORT")
            items.append((row, abs(amount), direction))
        if not items: return "当前没有 Binance 永续持仓"
        items.sort(key=lambda item: abs(to_float(item[0].get("notional")) or item[1] * to_float(item[0].get("markPrice"))), reverse=True)
        lines = [f"当前 Binance 永续持仓（{len(items)} 个）"]
        for row, amount, direction in items:
            symbol = str(row.get("symbol") or "")
            entry = to_float(row.get("entryPrice"))
            mark = to_float(row.get("markPrice"))
            pnl = to_float(row.get("unRealizedProfit"))
            leverage = to_int(row.get("leverage"))
            margin_type = str(row.get("marginType") or "")
            margin_cn = "逐仓" if margin_type.lower() == "isolated" else "全仓" if margin_type else ""
            lines.append(f"{symbol} {'多' if direction == 'LONG' else '空'} {fmt_qty(amount, symbol)}")
            lines.append(
                f"  开仓 {fmt_price(entry, symbol)} | 标记 {fmt_price(mark, symbol)}"
                f" | 浮盈 {bm.format_usdt(pnl, signed=True)} USDT"
                f" | {leverage}x {margin_cn}".rstrip()
            )
        return "\n".join(lines)

    def pnl_text(self, days: int = 1) -> str:
        days = max(1, min(int(days), 30))
        now = datetime.now(timezone.utc)
        start_at = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=days - 1)
        now_ms = int(time.time() * 1000)
        start_ms = int(start_at.timestamp() * 1000)
        try: records = self.collect_income(start_ms, now_ms)
        except bm.BinanceError as exc: return f"盈亏统计失败：{exc}"
        except Exception as exc: return f"盈亏统计失败：{type(exc).__name__}"
        records = [item for item in records if start_ms <= to_int(item.get("time")) <= now_ms]
        if not records: return f"最近 {days} 天没有已实现盈亏记录"
        totals: dict[str, dict[str, float]] = {}
        realized_count = 0
        for item in records:
            asset = str(item.get("asset") or "USDT")
            income_type = str(item.get("incomeType") or "OTHER")
            value = to_float(item.get("income"))
            bucket = totals.setdefault(asset, {"REALIZED_PNL": 0.0, "COMMISSION": 0.0, "FUNDING_FEE": 0.0, "OTHER": 0.0, "NET": 0.0})
            if income_type == "REALIZED_PNL":
                bucket["REALIZED_PNL"] += value
                bucket["NET"] += value
            elif income_type == "FUNDING_FEE":
                bucket["FUNDING_FEE"] += value
                bucket["NET"] += value
            elif income_type in ("COMMISSION", "COMMISSION_REBATE", "API_REBATE"):
                bucket["COMMISSION"] += value
                bucket["NET"] += value
            else: bucket["OTHER"] += value
            if income_type == "REALIZED_PNL": realized_count += 1
        lines = [f"Binance 永续盈亏统计（最近 {days} 天，UTC+8 每日 08:00 切日）"]
        for asset, bucket in sorted(totals.items()):
            lines.append(f"—— {asset} ——")
            lines.append(f"已实现盈亏  {bm.format_usdt(bucket['REALIZED_PNL'], signed=True)}")
            lines.append(f"手续费      {bm.format_usdt(bucket['COMMISSION'], signed=True)}")
            lines.append(f"资金费      {bm.format_usdt(bucket['FUNDING_FEE'], signed=True)}")
            if abs(bucket["OTHER"]) > 1e-12: lines.append(f"其他流水    {bm.format_usdt(bucket['OTHER'], signed=True)}（不计入净收益）")
            lines.append(f"净收益      {bm.format_usdt(bucket['NET'], signed=True)}（已实现盈亏 + 手续费 + 资金费）")
        lines.append(f"记录 {len(records)} 条，其中已实现盈亏 {realized_count} 笔")
        if len(records) >= 10000: lines.append("提示：记录较多，仅统计最近 10000 条")
        return "\n".join(lines)

    def collect_income(self, start_ms: int, end_ms: int) -> list[dict[str, Any]]:
        records: list[dict[str, Any]] = []
        window_end = end_ms
        while window_end > start_ms and len(records) < 10000:
            window_start = max(start_ms, window_end - 7 * 86400 * 1000 + 1)
            cursor = window_end
            while len(records) < 10000:
                batch = bm.get_income(start_time=window_start, end_time=cursor, limit=1000)
                if not batch: break
                records.extend(batch)
                if len(batch) < 1000: break
                oldest = min(to_int(item.get("time")) for item in batch)
                if oldest <= window_start: break
                cursor = oldest - 1
            window_end = window_start - 1
        return records

    def start(self) -> None:
        if self.running: return
        if self.thread is not None and self.thread.is_alive(): raise bm.BinanceConfigError("实盘同步线程仍在退出中，请稍后重试")
        if not bm.SDK_AVAILABLE: raise bm.BinanceConfigError("Binance SDK 不可用：请使用 Python 3.11+ 并安装 binance-sdk-derivatives-trading-usds-futures")
        if not bm.has_credentials():
            raise bm.BinanceConfigError(
                "未配置 Binance API Key。请在 passwords/passwords.py 中加入 "
                "binance_api_key 和 binance_api_secret（只需合约只读权限）"
            )
        listen_key = bm.create_listen_key()
        self.listen_key = listen_key
        self.stop_event.clear()
        self.running = True
        self.started_at = time.time()
        self.last_error = ""
        try: self.seed_positions()
        except Exception as exc: logger.warning(f"实盘同步初始化持仓快照失败：{exc}")
        try: bm.list_usdt_perpetuals()
        except Exception as exc: logger.warning(f"实盘同步预加载合约信息失败：{exc}")
        self.thread = threading.Thread(target=self.thread_main, name="binance-live-sync", daemon=True)
        self.thread.start()
        logger.info("Binance 永续实盘同步已启动")

    def stop(self) -> None:
        if not self.running and self.thread is None: return
        self.stop_event.set()
        self.running = False
        listen_key = self.listen_key
        self.listen_key = None
        loop = self.loop
        ws = self.ws
        if loop is not None and loop.is_running():
            try:
                if self.stream_done is not None: loop.call_soon_threadsafe(self.stream_done.set)
                if ws is not None: asyncio.run_coroutine_threadsafe(ws.close(), loop)
            except Exception: pass
        if self.thread is not None:
            self.thread.join(timeout=15)
            if self.thread.is_alive(): logger.warning("实盘同步线程未在 15 秒内退出，暂时不能重新启动")
            else: self.thread = None
        if listen_key:
            try: bm.close_listen_key(listen_key)
            except Exception: pass
        self.linked = False
        self.ws = None
        logger.info("Binance 永续实盘同步已停止")

    def thread_main(self) -> None:
        try: asyncio.run(self.run())
        except Exception as exc:
            self.last_error = f"{type(exc).__name__}: {exc}"
            logger.exception("实盘同步线程异常退出")
        finally:
            self.linked = False
            if not self.stop_event.is_set(): self.running = False

    async def run(self) -> None:
        self.loop = asyncio.get_running_loop()
        backoff = 5
        while not self.stop_event.is_set():
            key = self.listen_key
            reader: asyncio.Task[Any] | None = None
            session: aiohttp.ClientSession | None = None
            ws: aiohttp.ClientWebSocketResponse | None = None
            try:
                if not key:
                    key = await asyncio.to_thread(bm.create_listen_key)
                    self.listen_key = key
                logger.info("正在连接 Binance 私有流")
                session = aiohttp.ClientSession()
                ws = await session.ws_connect(bm.private_stream_url(key), proxy=bm.proxy_url(), heartbeat=20, max_msg_size=16 * 1024 * 1024)
                self.ws = ws
                loop = asyncio.get_running_loop()
                self.stream_done = asyncio.Event()
                self.stream_error = ""
                self.stream_expired = False

                def wake(reason: str = "") -> None:
                    if reason: self.stream_error = reason
                    if self.stream_done is not None: loop.call_soon_threadsafe(self.stream_done.set)
                async def read_events() -> None:
                    reason = "WebSocket closed"
                    try:
                        async for message in ws:
                            if message.type == aiohttp.WSMsgType.TEXT:
                                try: event = json.loads(message.data)
                                except Exception: continue
                                self.handle_stream_event(event)
                            elif message.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.ERROR):
                                break
                    except asyncio.CancelledError: raise
                    except Exception as exc: reason = f"WebSocket error: {exc}"
                    wake(reason)
                reader = asyncio.create_task(read_events())
                self.linked = True
                self.last_connected_at = time.time()
                self.last_error = ""
                logger.info("Binance 私有流已连接")
                await self.resync_snapshot(send_diff=self.has_connected)
                self.has_connected = True
                backoff = 5
                await self.wait_stream(key)
            except ListenKeyExpired:
                self.listen_key = None
                self.last_error = "listenKey 已过期，正在重建"
                logger.warning("listenKey 已过期，准备重建")
            except asyncio.CancelledError: break
            except Exception as exc:
                self.last_error = f"{type(exc).__name__}: {exc}"
                if not self.stop_event.is_set(): logger.warning(f"Binance 私有流断开：{self.last_error}")
            finally:
                self.linked = False
                self.ws = None
                if reader is not None:
                    reader.cancel()
                    try: await reader
                    except Exception: pass
                if ws is not None:
                    try: await ws.close()
                    except Exception: pass
                if session is not None:
                    try: await session.close()
                    except Exception: pass
            if self.stop_event.is_set(): break
            for tick in range(backoff):
                if self.stop_event.is_set(): break
                await asyncio.sleep(1)
            backoff = min(backoff * 2, 60)

    def on_stream_message(self, message: Any) -> None:
        try: event = bm.event_to_dict(message)
        except Exception:
            logger.exception("解析 Binance 私有流消息失败")
            return
        loop = self.loop
        if loop is not None and loop.is_running(): loop.call_soon_threadsafe(self.handle_stream_event, event)
        else: self.handle_stream_event(event)

    def handle_stream_event(self, event: dict[str, Any]) -> None:
        if str(event.get("e") or "") == "listenKeyExpired":
            self.stream_expired = True
            if self.stream_done is not None: self.stream_done.set()
            return
        try: self.handle_event(event)
        except ListenKeyExpired:
            self.stream_expired = True
            if self.stream_done is not None: self.stream_done.set()
        except Exception: logger.exception(f"处理私有流事件失败：{event.get('e')}")

    async def wait_stream(self, key: str) -> None:
        last_keepalive = time.monotonic()
        while not self.stop_event.is_set():
            done = self.stream_done
            if done is None: raise ConnectionError("私有流未初始化")
            if done.is_set():
                if self.stream_expired: raise ListenKeyExpired
                raise ConnectionError(self.stream_error or "WebSocket 已断开")
            try: await asyncio.wait_for(done.wait(), timeout=30)
            except asyncio.TimeoutError: pass
            if time.monotonic() - last_keepalive >= 1500:
                try:
                    await asyncio.to_thread(bm.keepalive_listen_key, key)
                    last_keepalive = time.monotonic()
                    logger.debug("listenKey 已续期")
                except Exception as exc: raise ListenKeyExpired(f"listenKey 续期失败：{exc}") from exc

    def seed_positions(self) -> None:
        rows = bm.get_position_risk()
        with self.lock:
            self.positions.clear()
            for row in rows:
                amount = to_float(row.get("positionAmt"))
                if abs(amount) < 1e-12: continue
                symbol = str(row.get("symbol") or "")
                self.symbol_meta[symbol] = {"leverage": to_int(row.get("leverage")), "margin_type": str(row.get("marginType") or "")}
                self.positions[self.pos_key(symbol, str(row.get("positionSide") or "BOTH"))] = self.position_from_risk(row)

    async def resync_snapshot(self, send_diff: bool) -> None:
        try: rows = await asyncio.to_thread(bm.get_position_risk)
        except Exception as exc:
            logger.warning(f"重连后对齐持仓失败：{exc}")
            return
        snapshot = {}
        previous = self.positions
        for row in rows:
            amount = to_float(row.get("positionAmt"))
            if abs(amount) < 1e-12: continue
            symbol = str(row.get("symbol") or "")
            self.symbol_meta[symbol] = {"leverage": to_int(row.get("leverage")), "margin_type": str(row.get("marginType") or "")}
            key = self.pos_key(symbol, str(row.get("positionSide") or "BOTH"))
            position = self.position_from_risk(row)
            old = previous.get(key) or {}
            if old.get("side") == position.get("side"):
                for field in ("opened_at", "entry_commission", "entry_order_id", "entry_asset", "open_info_checked"):
                    if field in old: position[field] = old[field]
            snapshot[key] = position
        with self.lock:
            old = {key: round(item.get("amount", 0), 10) for key, item in self.positions.items() if item.get("amount", 0) > 0}
            new = {key: round(item.get("amount", 0), 10) for key, item in snapshot.items()}
            self.positions = snapshot
        if not send_diff or old == new: return
        lines = ["⚠️ 实盘同步连接中断后已重新对齐持仓"]
        if not new: lines.append("当前无持仓")
        else:
            for key, amount in new.items():
                symbol = key.split(":")[0]
                entry = (snapshot.get(key) or {}).get("entry_price", 0.0)
                lines.append(f"{symbol} {fmt_qty(amount, symbol)} @ {fmt_price(entry, symbol)}")
        self.send_text("\n".join(lines))

    @staticmethod
    def position_from_risk(row: dict[str, Any]) -> dict[str, Any]:
        amount = to_float(row.get("positionAmt"))
        side = str(row.get("positionSide") or "BOTH").upper()
        if side not in ("LONG", "SHORT"): side = "LONG" if amount > 0 else "SHORT"
        return {
            "symbol": str(row.get("symbol") or ""),
            "amount": abs(amount),
            "signed_amount": abs(amount) if side == "LONG" else -abs(amount),
            "side": side,
            "entry_price": to_float(row.get("entryPrice")),
            "mark_price": to_float(row.get("markPrice")),
            "liq_price": to_float(row.get("liquidationPrice")),
            "unrealized": to_float(row.get("unRealizedProfit")),
            "leverage": to_int(row.get("leverage")),
            "margin_type": str(row.get("marginType") or ""),
            "margin": to_float(row.get("margin") or row.get("initialMargin")),
            "maint_margin": to_float(row.get("maintMargin")),
            "opened_at": 0,
            "updated_ts": 0,
        }

    def handle_event(self, event: dict[str, Any]) -> None:
        event_type = str(event.get("e") or "")
        if event_type == "ORDER_TRADE_UPDATE": self.on_order(event)
        elif event_type == "ACCOUNT_UPDATE": self.on_account(event)
        elif event_type == "MARGIN_CALL": logger.debug("忽略保证金预警")
        elif event_type == "ACCOUNT_CONFIG_UPDATE": self.on_account_config(event)
        elif event_type == "TRADE_LITE": logger.debug("收到 TRADE_LITE（由 ORDER_TRADE_UPDATE 负责完整处理）")
        elif event_type == "listenKeyExpired": raise ListenKeyExpired
        else: logger.debug(f"忽略私有流事件：{event_type}")
        with self.lock:
            self.last_event_at = time.time()
            self.event_count += 1

    def record_seen(self, key: str) -> bool:
        with self.lock:
            if key in self.seen: return False
            self.seen[key] = None
            while len(self.seen) > MAX_SEEN: self.seen.pop(next(iter(self.seen)))
            return True

    @staticmethod
    def pos_key(symbol: str, position_side: str) -> str:
        side = str(position_side or "BOTH").upper()
        return symbol if side == "BOTH" else f"{symbol}:{side}"

    def on_order(self, event: dict[str, Any]) -> None:
        order = event.get("o") or {}
        symbol = str(order.get("s") or "")
        order_id = order.get("i")
        if not symbol or order_id is None: return
        execution = str(order.get("x") or "")
        status = str(order.get("X") or "")
        trade_id = to_int(order.get("t"))
        last_qty = to_float(order.get("l"))
        last_price = to_float(order.get("L"))
        filled_qty = to_float(order.get("z"))
        side = str(order.get("S") or "")
        position_side = str(order.get("ps") or "BOTH").upper()
        order_type = str(order.get("o") or "")
        reduce_only = bool(order.get("R"))
        order_key = f"{symbol}:{order_id}"
        dedupe = f"ORDER:{symbol}:{order_id}:{execution}:{trade_id}:{filled_qty}"
        if not self.record_seen(dedupe): return
        messages: list[str] = []
        cards: list[tuple[str, dict[str, Any], str]] = []
        with self.lock:
            context = self.orders.get(order_key)
            if context is None:
                meta = self.symbol_meta.get(symbol) or {}
                context = {
                    "symbol": symbol,
                    "side": side,
                    "position_side": position_side,
                    "order_type": order_type,
                    "entry_qty": 0.0,
                    "entry_notional": 0.0,
                    "entry_price": 0.0,
                    "entry_time": 0,
                    "entry_commission": 0.0,
                    "entry_asset": "USDT",
                    "leverage": to_int(meta.get("leverage")),
                    "margin_type": str(meta.get("margin_type") or ""),
                    "open_notified": False,
                    "open_info_checked": False,
                    "close_qty": 0.0,
                    "close_notional": 0.0,
                    "close_pnl": 0.0,
                    "close_commission": 0.0,
                    "close_asset": "USDT",
                    "close_notified": False,
                    "maker": False,
                    "last_update": 0,
                }
                self.orders[order_key] = context
                while len(self.orders) > MAX_ORDERS: self.orders.pop(next(iter(self.orders)))
            if execution not in ("TRADE", "CALCULATED") or last_qty <= 0:
                if execution in ("CANCELED", "EXPIRED", "EXPIRED_IN_MATCH") and context["close_qty"] > 0 and not context["close_notified"]:
                    self.apply_close(context, symbol, order.get("i"))
                    remaining = self.position_remaining(symbol, position_side)
                    cards.append(("close", self.close_card_data(context, remaining, execution), self.close_message(context, order, remaining, final_status=execution)))
                    context["close_notified"] = True
                for text in messages: self.send_text(text)
                for kind, data, fallback in cards: self.emit_trade(kind, data, fallback)
                return
            if last_price <= 0: return
            position_key = self.pos_key(symbol, position_side)
            position = self.positions.get(position_key) or {}
            before_amount = to_float(position.get("amount"))
            before_signed = to_float(position.get("signed_amount"))
            before_entry = to_float(position.get("entry_price"))
            closing = position_side in ("LONG", "SHORT") and ((position_side == "LONG" and side == "SELL") or (position_side == "SHORT" and side == "BUY"))
            if before_amount > 0 or reduce_only or closing:
                if not context["entry_price"]: context["entry_price"] = before_entry
                if not context["entry_time"]: context["entry_time"] = to_int(position.get("opened_at"))
                if not context["entry_commission"]:
                    context["entry_commission"] = to_float(position.get("entry_commission"))
                    context["entry_asset"] = str(position.get("entry_asset") or context["entry_asset"])
            if not context["leverage"]: context["leverage"] = to_int(position.get("leverage"))
            if not context["margin_type"]: context["margin_type"] = str(position.get("margin_type") or "")
            close_qty = open_qty = 0.0
            close_direction = open_direction = ""
            if position_side in ("LONG", "SHORT"):
                if (position_side == "LONG" and side == "SELL") or (position_side == "SHORT" and side == "BUY"):
                    close_qty = last_qty
                    close_direction = position_side
                else:
                    open_qty = last_qty
                    open_direction = position_side
            else:
                delta = last_qty if side == "BUY" else -last_qty
                after_signed = before_signed + delta
                if reduce_only:
                    close_qty = last_qty
                    close_direction = ("LONG" if before_signed > 0 else "SHORT") if before_signed else ("LONG" if side == "SELL" else "SHORT")
                elif before_signed != 0 and (before_signed > 0) != (side == "BUY"):
                    close_qty = min(last_qty, abs(before_signed))
                    close_direction = "LONG" if before_signed > 0 else "SHORT"
                    open_qty = max(0.0, last_qty - close_qty)
                    if open_qty < 1e-12: open_qty = 0.0
                    open_direction = "LONG" if side == "BUY" else "SHORT"
                else:
                    open_qty = last_qty
                    open_direction = "LONG" if after_signed > 0 else "SHORT"
            context["maker"] = bool(order.get("m"))
            context["last_update"] = to_int(event.get("T")) or to_int(order.get("T"))
            final_status = status in ("FILLED", "CANCELED", "EXPIRED", "EXPIRED_IN_MATCH")
            if close_qty > 1e-12:
                if (not context["entry_time"] or context["entry_commission"] <= 0) and not context["open_info_checked"]:
                    context["open_info_checked"] = True
                    opened_at, opened_commission, _, opened_asset = self.find_open_info(symbol, position_side, close_direction, exclude_order=order_id)
                    if not context["entry_time"]: context["entry_time"] = opened_at
                    if context["entry_commission"] <= 0 and opened_commission > 0:
                        context["entry_commission"] = opened_commission
                        context["entry_asset"] = opened_asset
                close_price = last_price
                commission = abs(to_float(order.get("n")))
                commission_asset = str(order.get("N") or "USDT")
                realized = to_float(order.get("rp"))
                if realized == 0 and before_entry > 0:
                    realized = (close_price - before_entry) * close_qty if close_direction == "LONG" else (before_entry - close_price) * close_qty
                context["close_qty"] += close_qty
                context["close_notional"] += close_qty * close_price
                context["close_pnl"] += realized
                context["close_commission"] += commission
                context["close_asset"] = commission_asset
                context["close_direction"] = close_direction
                self.close_position(position_key, position_side, close_direction, close_qty, context["last_update"])
                remaining = self.position_remaining(symbol, position_side)
                if final_status or (status == "PARTIALLY_FILLED" and before_amount > 0 and remaining <= 0):
                    if not context["close_notified"]:
                        if final_status: self.apply_close(context, symbol, order.get("i"))
                        cards.append(("close", self.close_card_data(context, remaining, status), self.close_message(context, order, remaining, final_status=status)))
                        context["close_notified"] = True
            if open_qty > 1e-12:
                open_price = last_price
                same_direction = (
                    (position_side in ("LONG", "SHORT") and before_amount > 0)
                    or (position_side == "BOTH" and before_signed != 0 and (before_signed > 0) == (open_direction == "LONG"))
                )
                context["open_direction"] = open_direction
                if not context.get("open_action"): context["open_action"] = "加" if same_direction else "开"
                context["entry_qty"] += open_qty
                context["entry_notional"] += open_qty * open_price
                context["entry_price"] = context["entry_notional"] / context["entry_qty"]
                context["entry_commission"] += abs(to_float(order.get("n")))
                context["entry_asset"] = str(order.get("N") or "USDT")
                self.open_position(position_key, symbol, position_side, open_direction, open_qty, open_price, context["last_update"], abs(to_float(order.get("n"))), str(order.get("N") or "USDT"), order_id)
                opened_position = self.positions.get(position_key)
                if opened_position is not None:
                    if context["leverage"] > 0:
                        opened_position["leverage"] = context["leverage"]
                    if context["margin_type"]:
                        opened_position["margin_type"] = context["margin_type"]
                if not context["entry_time"]:
                    context["entry_time"] = to_int((opened_position or {}).get("opened_at")) or context["last_update"]
                if final_status:
                    self.apply_open(context, symbol, order_id, position_key, position_side, open_direction, context["last_update"])
                if final_status and not context["open_notified"]:
                    cards.append(("open", self.open_card_data(context, context["entry_qty"], context["entry_price"]), self.open_message(context, context["entry_qty"], context["entry_price"])))
                    context["open_notified"] = True
        for text in messages: self.send_text(text)
        for kind, data, fallback in cards: self.emit_trade(kind, data, fallback)

    def on_account(self, event: dict[str, Any]) -> None:
        account = event.get("a") or {}
        event_ts = to_int(event.get("T"))
        with self.lock:
            for balance in account.get("B") or []:
                asset = str(balance.get("a") or "")
                if asset: self.wallet[asset] = to_float(balance.get("wb"))
            for item in account.get("P") or []:
                symbol = str(item.get("s") or "")
                if not symbol: continue
                position_side = str(item.get("ps") or "BOTH").upper()
                key = self.pos_key(symbol, position_side)
                margin_type = str(item.get("mt") or "")
                if margin_type: self.symbol_meta.setdefault(symbol, {})["margin_type"] = margin_type
                current = self.positions.get(key)
                if current is not None and to_int(current.get("updated_ts")) > event_ts: continue
                amount = to_float(item.get("pa"))
                side = position_side if position_side in ("LONG", "SHORT") else ("LONG" if amount > 0 else "SHORT")
                prev = current or {}
                same_side = prev.get("side") == side
                keep = {
                    "opened_at": to_int(prev.get("opened_at")) if same_side else 0,
                    "entry_commission": to_float(prev.get("entry_commission")) if same_side else 0.0,
                    "entry_order_id": prev.get("entry_order_id") if same_side else None,
                    "entry_asset": str(prev.get("entry_asset") or "USDT") if same_side else "USDT",
                    "open_info_checked": bool(prev.get("open_info_checked")) if same_side else False,
                    "liq_price": to_float(prev.get("liq_price")),
                    "margin": to_float(prev.get("margin")),
                    "maint_margin": to_float(prev.get("maint_margin")),
                }
                if abs(amount) < 1e-12:
                    keep.update({
                        "opened_at": to_int(prev.get("opened_at")),
                        "entry_commission": to_float(prev.get("entry_commission")),
                        "entry_order_id": prev.get("entry_order_id"),
                        "entry_asset": str(prev.get("entry_asset") or "USDT"),
                        "open_info_checked": bool(prev.get("open_info_checked")),
                    })
                    self.positions[key] = {
                        "symbol": symbol,
                        "amount": 0.0,
                        "signed_amount": 0.0,
                        "side": str(prev.get("side") or side),
                        "entry_price": to_float(prev.get("entry_price")),
                        "mark_price": to_float((current or {}).get("mark_price")),
                        "unrealized": 0.0,
                        "leverage": to_int((current or {}).get("leverage")),
                        "margin_type": str(item.get("mt") or (current or {}).get("margin_type") or ""),
                        "updated_ts": event_ts,
                        **keep,
                    }
                else:
                    signed = amount if side == "LONG" else -amount
                    self.positions[key] = {
                        "symbol": symbol,
                        "amount": abs(amount),
                        "signed_amount": signed,
                        "side": side,
                        "entry_price": to_float(item.get("ep")),
                        "mark_price": to_float((current or {}).get("mark_price")),
                        "unrealized": to_float(item.get("up")),
                        "leverage": to_int((current or {}).get("leverage")),
                        "margin_type": str(item.get("mt") or (current or {}).get("margin_type") or ""),
                        "updated_ts": event_ts,
                        **keep,
                    }

    def on_account_config(self, event: dict[str, Any]) -> None:
        config = event.get("ac") or {}
        symbol = str(config.get("s") or "")
        leverage = to_int(config.get("l"))
        if not symbol or leverage <= 0: return
        with self.lock:
            self.symbol_meta.setdefault(symbol, {})["leverage"] = leverage
            for key, position in self.positions.items():
                if position.get("symbol") == symbol: position["leverage"] = leverage

    def open_position(self, key: str, symbol: str, position_side: str, direction: str, qty: float, price: float, updated_ts: int, commission: float = 0.0, commission_asset: str = "USDT", order_id: Any = None) -> None:
        position = self.positions.get(key) or {}
        current = dict(position) if position else {}
        before = to_float(current.get("amount"))
        if before <= 0:
            current["entry_commission"] = 0.0
            current["entry_asset"] = commission_asset
            current["entry_order_id"] = order_id
            current["open_info_checked"] = False
        current["entry_commission"] = to_float(current.get("entry_commission")) + max(0.0, commission)
        current["entry_asset"] = str(current.get("entry_asset") or commission_asset)
        if order_id is not None and not current.get("entry_order_id"): current["entry_order_id"] = order_id
        before_entry = to_float(current.get("entry_price")) if before > 0 else 0.0
        total_qty = before + qty
        entry = (before * before_entry + qty * price) / total_qty if total_qty > 0 else price
        current.update({"symbol": symbol, "amount": total_qty, "entry_price": entry, "side": direction, "updated_ts": updated_ts})
        if before <= 0: current["opened_at"] = updated_ts
        if to_float(current.get("mark_price")) <= 0: current["mark_price"] = price
        if position_side in ("LONG", "SHORT"): current["signed_amount"] = total_qty if direction == "LONG" else -total_qty
        else:
            signed_before = to_float(current.get("signed_amount"))
            current["signed_amount"] = signed_before + (qty if direction == "LONG" else -qty)
        self.positions[key] = current

    def close_position(self, key: str, position_side: str, direction: str, qty: float, updated_ts: int) -> None:
        current = dict(self.positions.get(key) or {})
        before = to_float(current.get("amount"))
        after = max(0.0, before - qty)
        if after < 1e-12: after = 0.0
        current["amount"] = after
        current["updated_ts"] = updated_ts
        if after <= 0:
            current["entry_price"] = 0.0
            current["unrealized"] = 0.0
            current["liq_price"] = 0.0
            current["opened_at"] = 0
            current["entry_commission"] = 0.0
            current["entry_order_id"] = None
            current["entry_asset"] = "USDT"
            current["open_info_checked"] = False
        if position_side in ("LONG", "SHORT"):
            current["signed_amount"] = after if direction == "LONG" else -after
        else:
            signed = to_float(current.get("signed_amount"))
            signed += qty if direction == "SHORT" else -qty
            if (direction == "LONG" and signed < 0) or (direction == "SHORT" and signed > 0):
                signed = 0.0
            current["signed_amount"] = signed
        self.positions[key] = current

    def apply_close(self, context: dict[str, Any], symbol: str, order_id: Any) -> None:
        try: fills = bm.get_account_trades(symbol, int(order_id), limit=1000)
        except Exception as exc:
            logger.warning(f"实盘同步：读取订单成交明细失败：{exc}")
            return
        qty = 0.0
        notional = 0.0
        pnl = 0.0
        commission = 0.0
        asset = "USDT"
        for fill in fills:
            filled = abs(to_float(fill.get("qty")))
            if filled <= 0: continue
            qty += filled
            notional += filled * to_float(fill.get("price"))
            pnl += to_float(fill.get("realizedPnl"))
            commission += abs(to_float(fill.get("commission")))
            asset = str(fill.get("commissionAsset") or asset)
        if qty <= 0: return
        context["close_qty"] = qty
        context["close_notional"] = notional
        context["close_pnl"] = pnl
        context["close_commission"] = commission
        context["close_asset"] = asset

    def apply_open(self, context: dict[str, Any], symbol: str, order_id: Any, position_key: str, position_side: str, direction: str, updated_ts: int) -> None:
        try: fills = bm.get_account_trades(symbol, int(order_id), limit=1000)
        except Exception as exc:
            logger.warning(f"实盘同步：读取开仓成交明细失败：{exc}")
            return
        qty = notional = commission = 0.0
        asset = "USDT"
        for fill in fills:
            filled = abs(to_float(fill.get("qty")))
            if filled <= 0: continue
            qty += filled
            notional += filled * to_float(fill.get("price"))
            commission += abs(to_float(fill.get("commission")))
            asset = str(fill.get("commissionAsset") or asset)
        if qty <= 0: return
        previous_qty = to_float(context.get("entry_qty"))
        context["entry_qty"] = qty
        context["entry_notional"] = notional
        context["entry_price"] = notional / qty
        context["entry_commission"] = commission
        context["entry_asset"] = asset
        missing = max(0.0, qty - previous_qty)
        if missing > 1e-12:
            self.open_position(position_key, symbol, position_side, direction, missing, notional / qty, updated_ts)
            current = self.positions.get(position_key)
            if current is not None:
                if previous_qty <= 1e-12: current["entry_commission"] = to_float(current.get("entry_commission")) + commission
                current["entry_asset"] = asset
                current["entry_order_id"] = order_id

    def position_remaining(self, symbol: str, position_side: str) -> float:
        position = self.positions.get(self.pos_key(symbol, position_side)) or {}
        return to_float(position.get("amount"))

    def refresh_position(self, symbol: str) -> dict[str, Any]:
        meta = self.symbol_meta.setdefault(symbol, {})
        try: rows = bm.get_position_risk()
        except Exception as exc:
            logger.warning(f"实盘同步：读取持仓杠杆失败：{exc}")
            return meta
        for row in rows:
            if str(row.get("symbol") or "") != symbol: continue
            side = str(row.get("positionSide") or "BOTH").upper()
            key = self.pos_key(symbol, side)
            old = self.positions.get(key) or {}
            position = self.position_from_risk(row)
            if old.get("side") == position.get("side"):
                for field in ("opened_at", "entry_commission", "entry_order_id", "entry_asset", "open_info_checked"):
                    if field in old: position[field] = old[field]
                if (not position.get("opened_at") or to_float(position.get("entry_commission")) <= 0) and not position.get("open_info_checked"):
                    position["open_info_checked"] = True
                    opened_at, opened_commission, opened_order, opened_asset = self.find_open_info(symbol, side, position.get("side") or "")
                    if not position.get("opened_at"): position["opened_at"] = opened_at
                    if to_float(position.get("entry_commission")) <= 0 and opened_commission > 0:
                        position["entry_commission"] = opened_commission
                        position["entry_order_id"] = opened_order
                        position["entry_asset"] = opened_asset
            self.positions[key] = position
            if position.get("leverage"): meta["leverage"] = position["leverage"]
            if position.get("margin_type"): meta["margin_type"] = position["margin_type"]
        return meta

    def find_open_info(self, symbol: str, position_side: str, side: str, exclude_order: Any = None) -> tuple[int, float, Any, str]:
        if side not in ("LONG", "SHORT"): return 0, 0.0, None, "USDT"
        try:
            end = int(time.time() * 1000)
            trades = bm.get_account_trades(symbol, start_time=end - 7 * 86400 * 1000, end_time=end, limit=1000)
        except Exception as exc:
            logger.warning(f"实盘同步：读取成交记录重建开仓信息失败：{exc}")
            return 0, 0.0, None, "USDT"
        side_key = str(position_side or "BOTH").upper()
        if side_key in ("LONG", "SHORT"): trades = [item for item in trades if str(item.get("positionSide") or "BOTH").upper() == side_key]
        if exclude_order is not None: trades = [item for item in trades if str(item.get("orderId") if item.get("orderId") is not None else "") != str(exclude_order)]
        trades = sorted((item for item in trades if to_int(item.get("time"))), key=lambda item: to_int(item.get("time")))
        signed = 0.0
        opened_at = 0
        opened_commission = 0.0
        opened_order = None
        opened_asset = "USDT"
        target = 1 if side == "LONG" else -1
        for fill in trades:
            qty = abs(to_float(fill.get("qty")))
            if qty <= 0: continue
            fill_side = str(fill.get("side") or "").upper()
            if side_key in ("LONG", "SHORT"):
                delta = qty if ((side_key == "LONG" and fill_side == "BUY") or (side_key == "SHORT" and fill_side == "SELL")) else -qty
            else: delta = qty if fill_side == "BUY" else -qty
            before = signed
            signed += delta
            started = (before <= 0 < signed) if target > 0 else (before >= 0 > signed)
            if started:
                opened_at = to_int(fill.get("time"))
                opened_order = fill.get("orderId")
                opened_asset = str(fill.get("commissionAsset") or "USDT")
                opened_commission = abs(to_float(fill.get("commission")))
            elif (signed <= 0) if target > 0 else (signed >= 0):
                opened_at = 0
                opened_commission = 0.0
                opened_order = None
            elif signed * target > 0 and (abs(signed) > abs(before)):
                opened_commission += abs(to_float(fill.get("commission")))
        return opened_at, opened_commission, opened_order, opened_asset

    def refresh_symbol_meta(self, symbol: str) -> dict[str, Any]:
        meta = self.symbol_meta.setdefault(symbol, {})
        if to_int(meta.get("leverage")) > 0 and meta.get("margin_type"): return meta
        return self.refresh_position(symbol)

    def open_card_data(self, context: dict[str, Any], qty: float, price: float) -> dict[str, Any]:
        symbol = str(context.get("symbol") or "")
        meta = self.refresh_position(symbol)
        if not to_int(context.get("leverage")): context["leverage"] = to_int(meta.get("leverage"))
        if not context.get("margin_type"): context["margin_type"] = str(meta.get("margin_type") or "")
        key = self.pos_key(symbol, str(context.get("position_side") or "BOTH"))
        after = to_float((self.positions.get(key) or {}).get("amount"))
        if after > 0: context["open_action"] = "加" if after > to_float(context.get("entry_qty")) + 1e-9 else "开"
        return tc.open_card_data(context, qty, price)

    def close_card_data(self, context: dict[str, Any], remaining: float, final_status: str = "") -> dict[str, Any]:
        symbol = str(context.get("symbol") or "")
        if not to_int(context.get("leverage")) or not context.get("margin_type"): self.refresh_symbol_meta(symbol)
        return tc.close_card_data(context, remaining, self.symbol_meta.get(symbol))

    def positions_card_data(self) -> dict[str, Any]: return tc.positions_card_data(bm.get_position_risk(), bm.get_account())

    def pnl_card_data(self, days: int = 7) -> dict[str, Any]:
        days = max(1, min(int(days), 30))
        now = datetime.now(timezone.utc)
        start_at = datetime(now.year, now.month, now.day, tzinfo=timezone.utc) - timedelta(days=days - 1)
        end = int(time.time() * 1000)
        start = int(start_at.timestamp() * 1000)
        return tc.pnl_card_data(self.collect_income(start, end), days)

    def emit_trade(self, kind: str, data: dict[str, Any], fallback: str) -> None:
        with self.lock:
            if not self.subscriber_ids:
                logger.info(f"实盘事件（暂无订阅群）：{fallback.replace(chr(10), ' / ')}"); return
        if self.send_image is None: self.send_text(fallback); return
        try: loop = asyncio.get_running_loop()
        except RuntimeError: self.send_text(fallback); return
        task = loop.create_task(self.deliver_trade_card(kind, data, fallback))
        self.card_tasks.add(task)
        task.add_done_callback(self.card_tasks.discard)

    async def deliver_trade_card(self, kind: str, data: dict[str, Any], fallback: str) -> None:
        path: str | None = None
        try:
            from .card_render import build_receipt_card
            path = await build_receipt_card(kind, data)
        except Exception: logger.exception("实盘同步：生成交易卡片失败，退回文字")
        if path: self.send_card_image(path, fallback)
        else: self.send_text(fallback)

    def send_card_image(self, path: str, fallback: str) -> None:
        with self.lock:
            subscribers = sorted(self.subscriber_ids)
        if not subscribers: return
        if self.send_image is None: self.send_text(fallback); return
        for group_id in subscribers:
            try: self.send_image(group_id, path)
            except Exception as exc: logger.warning(f"实盘卡片推送到群 {group_id} 失败：{exc}")

    def open_message(self, context: dict[str, Any], qty: float, price: float) -> str:
        symbol = context["symbol"]
        direction = "多" if context.get("open_direction") == "LONG" else "空"
        action = str(context.get("open_action") or "开")
        position_side = context.get("position_side")
        order_type = ORDER_TYPE_CN.get(context.get("order_type"), context.get("order_type") or "-")
        position = self.positions.get(self.pos_key(symbol, position_side)) or {}
        leverage = to_int(position.get("leverage"))
        lines = [
            f"🟢 {action}{direction} {symbol}",
            f"成交价 {fmt_price(price, symbol)} | 数量 {fmt_qty(qty, symbol)}",
            f"名义价值 {bm.format_usdt(qty * price)} USDT | 类型 {order_type}",
            f"当前持仓 {fmt_qty(to_float(position.get('amount')), symbol)}" + (f" | 杠杆 {leverage}x" if leverage else ""),
            f"时间 {format_ms(context.get('last_update'))}",
        ]
        return "\n".join(lines)

    def close_message(self, context: dict[str, Any], order: dict[str, Any], remaining: float, final_status: str = "") -> str:
        symbol = context["symbol"]
        close_direction = str(context.get("close_direction") or "")
        if close_direction not in ("LONG", "SHORT"): close_direction = "LONG" if context.get("side") == "SELL" else "SHORT"
        direction = "多" if close_direction == "LONG" else "空"
        qty = to_float(context.get("close_qty"))
        avg_price = to_float(context.get("close_notional")) / qty if qty > 0 else 0.0
        gross_pnl = to_float(context.get("close_pnl"))
        commission = to_float(context.get("entry_commission")) + to_float(context.get("close_commission"))
        pnl = gross_pnl - commission
        commission_asset = str(context.get("close_asset") or "USDT")
        order_type = ORDER_TYPE_CN.get(context.get("order_type"), context.get("order_type") or "-")
        if context.get("order_type") == "LIQUIDATION": order_type = "强平"
        lines = [
            f"🔴 平{direction} {symbol}",
            f"成交价 {fmt_price(avg_price, symbol)} | 数量 {fmt_qty(qty, symbol)}",
            f"已实现盈亏 {bm.format_usdt(pnl, signed=True)} USDT",
        ]
        if commission > 0:
            lines.append(f"手续费 -{bm.format_usdt(commission)} {commission_asset}")
        lines.append(f"剩余持仓 {fmt_qty(remaining, symbol)} | 类型 {order_type}")
        if final_status and final_status not in ("FILLED", "PARTIALLY_FILLED"): lines.append(f"（订单 {final_status}，仅统计已成交部分）")
        lines.append(f"时间 {format_ms(context.get('last_update'))}")
        return "\n".join(lines)

    def send_text(self, text: str) -> None:
        with self.lock:
            subscribers = sorted(self.subscriber_ids)
        if not subscribers: logger.info(f"实盘事件（暂无订阅群）：{text.replace(chr(10), ' / ')}"); return
        if self.send is None: logger.warning("实盘同步未设置发送回调，事件无法推送"); return
        for group_id in subscribers:
            try: self.send(group_id, text)
            except Exception as exc: logger.warning(f"实盘事件推送到群 {group_id} 失败：{exc}")
