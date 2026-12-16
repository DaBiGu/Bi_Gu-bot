from __future__ import annotations
import math
import time
from datetime import datetime, timedelta, timezone
from typing import Any
from . import binance_market as bm
from .utils import ORDER_TYPE_CN, base_asset, duration_text, format_ms, margin_mode_cn, mode_text, price, qty, to_float, to_int, tone

def axis_step(span: float) -> float:
    raw = max(span / 4, 1e-9)
    unit = 10 ** math.floor(math.log10(raw))
    frac = raw / unit
    nice = 1 if frac <= 1 else 2 if frac <= 2 else 2.5 if frac <= 2.5 else 5 if frac <= 5 else 10
    return nice * unit

def axis_ticks(low: float, high: float) -> list[float]:
    if high <= low: return [low]
    step = axis_step(high - low)
    start = math.floor(low / step) * step
    ticks = []
    value = start
    while value <= high + step * 1e-6 and len(ticks) < 8:
        if value >= low - step * 1e-6: ticks.append(round(value, 10))
        value += step
    if ticks and ticks[-1] < high - step * 0.25: ticks.append(round(high, 10))
    if ticks and ticks[0] > low + step * 0.25: ticks.insert(0, round(low, 10))
    if low <= 0 <= high and not any(abs(item) < 1e-9 for item in ticks): ticks.append(0.0)
    return sorted(set(ticks))

def axis_label(value: float) -> str:
    abs_value = abs(value)
    if abs_value >= 1_000_000: return f"{value / 1_000_000:.1f}M".replace(".0M", "M")
    if abs_value >= 1_000: return f"{value / 1_000:.1f}K".replace(".0K", "K")
    return f"{value:,.0f}"

def open_card_data(context: dict[str, Any], amount: float, fill_price: float) -> dict[str, Any]:
    symbol = str(context.get("symbol") or "")
    direction = "SHORT" if context.get("open_direction") == "SHORT" else "LONG"
    leverage = to_int(context.get("leverage"))
    commission = to_float(context.get("entry_commission"))
    commission_asset = str(context.get("entry_asset") or "USDT")
    return {
        "BADGE_TEXT": "买" if direction == "LONG" else "卖",
        "BADGE_CLASS": "long" if direction == "LONG" else "short",
        "SYMBOL": symbol,
        "BASE": base_asset(symbol),
        "ACTION": f"{context.get('open_action') or '开'}{'多' if direction == 'LONG' else '空'}",
        "ORDER_TYPE": ORDER_TYPE_CN.get(context.get("order_type"), context.get("order_type") or "-"),
        "MODE": mode_text(context.get("margin_type"), leverage),
        "PRICE": price(fill_price, symbol),
        "QTY": qty(amount, symbol),
        "NOTIONAL": bm.format_usdt(amount * fill_price),
        "LEVERAGE": f"{leverage}x" if leverage > 0 else "--",
        "MARGIN_MODE": margin_mode_cn(context.get("margin_type")) or "--",
        "FEE": f"{bm.format_usdt(commission)} {commission_asset}" if commission > 0 else "--",
        "TIME": format_ms(context.get("last_update")),
    }

def close_card_data(context: dict[str, Any], remaining: float, symbol_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    symbol = str(context.get("symbol") or "")
    direction = str(context.get("close_direction") or "")
    if direction not in ("LONG", "SHORT"):
        direction = "LONG" if context.get("side") == "SELL" else "SHORT"
    amount = to_float(context.get("close_qty"))
    average = to_float(context.get("close_notional")) / amount if amount > 0 else 0.0
    gross_pnl = to_float(context.get("close_pnl"))
    entry_commission = to_float(context.get("entry_commission"))
    commission = to_float(context.get("close_commission"))
    fee = entry_commission + commission
    pnl = gross_pnl - fee
    commission_asset = str(context.get("close_asset") or "USDT")
    meta = symbol_meta or {}
    leverage = to_int(context.get("leverage")) or to_int(meta.get("leverage"))
    margin_type = str(context.get("margin_type") or meta.get("margin_type") or "")
    entry = to_float(context.get("entry_price"))
    margin = entry * amount / leverage if entry > 0 and amount > 0 and leverage > 0 else 0.0
    opened_at = to_int(context.get("entry_time"))
    closed_at = to_int(context.get("last_update"))
    order_type = ORDER_TYPE_CN.get(context.get("order_type"), context.get("order_type") or "-")
    return {
        "BADGE_TEXT": "平",
        "BADGE_CLASS": "gold",
        "SIDE_CLASS": "short" if direction == "SHORT" else "long",
        "SIDE_TEXT": "卖" if direction == "SHORT" else "买",
        "SYMBOL": symbol,
        "BASE": base_asset(symbol),
        "MODE": mode_text(margin_type, leverage),
        "LEVERAGE": f"{leverage}x" if leverage > 0 else "--",
        "MARGIN_MODE": margin_mode_cn(margin_type) or "--",
        "CLOSE_MODE": "完全平仓" if remaining <= 1e-12 else "部分平仓",
        "ACTION": f"平{'空' if direction == 'SHORT' else '多'}",
        "ORDER_TYPE": order_type,
        "PNL": bm.format_usdt(pnl, signed=True),
        "PNL_CLASS": tone(pnl),
        "PNL_CN": "盈利" if pnl > 0 else ("亏损" if pnl < 0 else "持平"),
        "ROI": f"{'+' if pnl >= 0 else '-'}{math.floor(abs(pnl / margin * 100) * 100) / 100:.2f}%" if margin > 0 else "--",
        "ROI_CLASS": tone(pnl),
        "QTY": qty(amount, symbol),
        "ENTRY": price(entry, symbol) if entry > 0 else "--",
        "EXIT": price(average, symbol),
        "OPEN_TIME": format_ms(opened_at) if opened_at > 0 else "同步前",
        "CLOSE_TIME": format_ms(closed_at),
        "TIME": format_ms(closed_at),
        "HOLDING": duration_text(opened_at, closed_at),
        "FEE": f"{bm.format_usdt(fee)} {commission_asset}" if fee > 0 else "--",
        "NOTIONAL": bm.format_usdt(entry * amount) if entry > 0 else "--",
        "DETAIL": f"成交 {qty(amount, symbol)} {base_asset(symbol)} @ {price(average, symbol)}",
    }

def position_row_html(item: dict[str, Any]) -> str:
    side_class = "long" if item["side"] == "LONG" else "short"
    side_text = "多" if item["side"] == "LONG" else "空"
    return (
        f'<div class="pos-card"><div class="pc-head"><div class="pc-id">'
        f'<span class="side {side_class}">{side_text}</span>'
        f'<span class="symbol">{item["symbol"]}</span><span class="tag">永续</span>'
        f'<span class="tag mode">{item["mode"]}</span></div></div>'
        f'<div class="pc-pnl"><div><span class="label">盈亏 (USDT)</span>'
        f'<div class="big {item["pnl_class"]}">{item["pnl"]}</div></div>'
        f'<div class="right"><span class="label">回报率</span>'
        f'<div class="roi {item["pnl_class"]}">{item["roe"]}</div></div></div>'
        f'<div class="pc-grid">'
        f'<div><span class="label">持仓数量 (USDT)</span><b>{item["notional"]}</b></div>'
        f'<div><span class="label">保证金 (USDT)</span><b>{item["margin"]}</b></div>'
        f'<div><span class="label">保证金比率</span><b>{item["margin_ratio"]}</b></div>'
        f'</div><div class="pc-grid">'
        f'<div><span class="label">开仓价格 (USDT)</span><b>{item["entry"]}</b></div>'
        f'<div><span class="label">标记价格 (USDT)</span><b>{item["mark"]}</b></div>'
        f'<div><span class="label">强平价格 (USDT)</span><b>{item["liq"]}</b></div>'
        f'</div><div class="pc-realized"><span class="label">实现盈亏 (USDT)</span>'
        f'<b>{item["realized"]}</b></div></div>'
    )

def positions_card_data(rows: list[dict[str, Any]], account: dict[str, Any]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    account_maint = to_float(account.get("totalMaintMargin"))
    account_balance = to_float(account.get("totalMarginBalance"))
    account_ratio = f"{account_maint / account_balance * 100:.2f}%" if account_maint > 0 and account_balance > 0 else "--"
    brackets = None
    for row in rows:
        amount = abs(to_float(row.get("positionAmt")))
        if amount <= 0:
            continue
        symbol = str(row.get("symbol") or "")
        position_side = str(row.get("positionSide") or "BOTH").upper()
        side = position_side if position_side in ("LONG", "SHORT") else ("LONG" if to_float(row.get("positionAmt")) > 0 else "SHORT")
        leverage = to_int(row.get("leverage"))
        mark = to_float(row.get("markPrice"))
        notional = abs(to_float(row.get("notional"))) or amount * mark
        margin = notional / leverage if leverage > 0 else 0.0
        pnl = to_float(row.get("unRealizedProfit"))
        realized = to_float(row.get("realizedPnl"))
        liq = to_float(row.get("liquidationPrice"))
        margin_type = str(row.get("marginType") or "").lower()
        margin_ratio = account_ratio
        if margin_type == "isolated":
            if brackets is None:
                try: brackets = bm.get_leverage_brackets()
                except Exception: brackets = {}
            maintenance = to_float(row.get("maintenanceMargin") or row.get("maintMargin"))
            if maintenance <= 0 and notional > 0:
                for bracket in brackets.get(symbol, []):
                    if to_float(bracket.get("notionalFloor")) <= notional <= to_float(bracket.get("notionalCap")):
                        maintenance = notional * to_float(bracket.get("maintMarginRatio"))
                        break
            isolated = to_float(row.get("isolatedWallet")) or margin
            margin_ratio = f"{maintenance / isolated * 100:.2f}%" if maintenance > 0 and isolated > 0 else "--"
        items.append({
            "symbol": symbol,
            "base": base_asset(symbol),
            "side": side,
            "mode": mode_text(str(row.get("marginType") or ""), leverage),
            "qty": qty(amount, symbol),
            "entry": price(to_float(row.get("entryPrice")), symbol) or "--",
            "mark": price(mark, symbol) or "--",
            "liq": price(liq, symbol) if liq > 0 else "--",
            "notional": bm.format_usdt(notional),
            "margin": bm.format_usdt(margin) if margin > 0 else "--",
            "pnl": bm.format_usdt(pnl, signed=True),
            "pnl_value": pnl,
            "pnl_class": tone(pnl),
            "roe": f"{pnl / margin * 100:+.2f}%" if margin > 0 else "--",
            "margin_ratio": margin_ratio,
            "realized": bm.format_usdt(realized, signed=True) if realized else "--",
        })
    items.sort(key=lambda item: abs(item["pnl_value"]), reverse=True)
    total_pnl = sum(to_float(row.get("unRealizedProfit")) for row in rows)
    total_margin = sum(
        (abs(to_float(row.get("notional"))) or abs(to_float(row.get("positionAmt"))) * to_float(row.get("markPrice")))
        / max(to_int(row.get("leverage")), 1)
        for row in rows if abs(to_float(row.get("positionAmt"))) > 0
    )
    row_html = "".join(position_row_html(item) for item in items) or '<div class="empty">当前无持仓</div>'
    return {
        "COUNT": len(items),
        "TOTAL_PNL": bm.format_usdt(total_pnl, signed=True),
        "TOTAL_PNL_CLASS": tone(total_pnl),
        "TOTAL_ROI": f"总收益率 {total_pnl / total_margin * 100:+.2f}%" if total_margin > 0 else "总收益率 --",
        "WALLET": bm.format_usdt(to_float(account.get("totalWalletBalance"))),
        "MARGIN_BALANCE": bm.format_usdt(to_float(account.get("totalMarginBalance"))),
        "AVAILABLE": bm.format_usdt(to_float(account.get("availableBalance"))),
        "POSITION_ROWS_HTML": row_html,
        "UPDATED": format_ms(int(time.time() * 1000)),
    }

def pnl_card_data(records: list[dict[str, Any]], days: int) -> dict[str, Any]:
    days = max(1, int(days))
    tz = timezone.utc
    local_tz = timezone(timedelta(hours=8))
    end_date = datetime.now(tz).date()
    start_date = end_date - timedelta(days=days - 1)
    start = datetime(start_date.year, start_date.month, start_date.day, tzinfo=tz)
    start_ms = int(start.timestamp() * 1000)
    end_ms = int(time.time() * 1000)
    end_label = datetime.now(local_tz)
    daily = {start_date + timedelta(days=index): {"net": 0.0, "realized": 0.0, "commission": 0.0, "funding": 0.0} for index in range(days)}
    realized = commission = funding = other = 0.0
    wins = losses = 0
    for record in records:
        stamp = to_int(record.get("time"))
        if stamp < start_ms or stamp > end_ms: continue
        income_type = str(record.get("incomeType") or "")
        income = to_float(record.get("income"))
        bucket = daily.get(datetime.fromtimestamp(stamp / 1000, tz).date())
        if income_type == "REALIZED_PNL":
            realized += income
            if bucket is not None: bucket["realized"] += income
            if income > 0: wins += 1
            elif income < 0: losses += 1
        elif income_type == "COMMISSION":
            commission += income
            if bucket is not None: bucket["commission"] += income
        elif income_type == "FUNDING_FEE":
            funding += income
            if bucket is not None: bucket["funding"] += income
        else: other += income
        if bucket is not None and income_type in ("REALIZED_PNL", "COMMISSION", "FUNDING_FEE"): bucket["net"] += income
    net = realized + commission + funding
    values = [bucket["net"] for bucket in daily.values()]
    cumulative = []
    running = 0.0
    for value in values:
        running += value
        cumulative.append(running)
    bar_high, bar_low = max([0.0] + values), min([0.0] + values)
    bar_span = max(bar_high - bar_low, 1.0)
    def bar_bottom(value: float) -> float: return (value - bar_low) / bar_span * 100
    bar_zero = max(0.0, min(100.0, bar_bottom(0)))
    y_axis = "".join(f'<span style="bottom:{bar_bottom(value):.2f}%">{axis_label(value)}</span>' for value in axis_ticks(bar_low, bar_high))
    line_high, line_low = max([0.0] + cumulative), min([0.0] + cumulative)
    line_span = max(line_high - line_low, 1.0)
    def line_bottom(value: float) -> float: return (value - line_low) / line_span * 100
    line_y_axis = "".join(f'<span style="bottom:{line_bottom(value):.2f}%">{axis_label(value)}</span>' for value in axis_ticks(line_low, line_high))
    line_points = []
    for index, value in enumerate(cumulative):
        x = (index + 0.5) / days * 100
        line_points.append(f"{x:.2f},{100 - line_bottom(value):.2f}")
    line_start = f"0,{100 - line_bottom(0):.2f}"
    line_path = f"M {line_start} L " + " L ".join(line_points)
    best_day, best_bucket = max(daily.items(), key=lambda pair: pair[1]["net"])
    average = net / days
    bars = []
    labels = []
    rows = []
    label_step = max(1, (days + 9) // 10)
    for index, (day, bucket) in enumerate(daily.items()):
        value = bucket["net"]
        bar_y = bar_bottom(value)
        if value >= 0:
            style = f"bottom:{bar_zero:.2f}%;height:{max(bar_y - bar_zero, 0):.2f}%;"
        else:
            style = f"top:{100 - bar_zero:.2f}%;height:{max(bar_zero - bar_y, 0):.2f}%;"
        label = f"{day:%m-%d}" if index % label_step == 0 or index == days - 1 else ""
        bars.append(f'<div class="bar-col"><div class="bar-area"><i class="bar {tone(value)}" style="{style}"></i></div></div>')
        labels.append(f'<div class="chart-label">{label}</div>')
        if days <= 10:
            rows.append(
                f'<div class="daily-row"><span>{day:%m-%d}</span><b class="{tone(value)}">{bm.format_usdt(value, signed=True)}</b>'
                f'<span>{bm.format_usdt(bucket["realized"], signed=True)}</span>'
                f'<span>{bm.format_usdt(bucket["commission"], signed=True)}</span>'
                f'<span>{bm.format_usdt(bucket["funding"], signed=True)}</span></div>'
            )
    if days <= 10:
        detail = '<div class="daily-table"><div class="daily-row daily-head"><span>日期</span><b>净收益</b><span>已实现</span><span>手续费</span><span>资金费</span></div>' + "".join(rows) + '</div>'
    else:
        positive_days = sum(1 for value in values if value > 0)
        negative_days = sum(1 for value in values if value < 0)
        worst_day, worst_bucket = min(daily.items(), key=lambda pair: pair[1]["net"])
        detail = (
            '<div class="daily-summary">'
            f'<div><span>盈利天数</span><b class="up">{positive_days}</b></div>'
            f'<div><span>亏损天数</span><b class="down">{negative_days}</b></div>'
            f'<div><span>最佳单日</span><b class="{tone(best_bucket["net"])}">{bm.format_usdt(best_bucket["net"], signed=True)} · {best_day:%m-%d}</b></div>'
            f'<div><span>最差单日</span><b class="{tone(worst_bucket["net"])}">{bm.format_usdt(worst_bucket["net"], signed=True)} · {worst_day:%m-%d}</b></div>'
            '</div>'
        )
    total_trades = wins + losses
    return {
        "PERIOD": f"近 {days} 天",
        "NET": bm.format_usdt(net, signed=True),
        "NET_CLASS": tone(net),
        "REALIZED": bm.format_usdt(realized, signed=True),
        "REALIZED_CLASS": tone(realized),
        "COMMISSION": bm.format_usdt(commission, signed=True),
        "COMMISSION_CLASS": tone(commission),
        "FUNDING": bm.format_usdt(funding, signed=True),
        "FUNDING_CLASS": tone(funding),
        "AVG": bm.format_usdt(average, signed=True),
        "AVG_CLASS": tone(average),
        "BEST": bm.format_usdt(best_bucket["net"], signed=True),
        "BEST_CLASS": tone(best_bucket["net"]),
        "BEST_DAY": f"{best_day:%m-%d}",
        "CHART_CLASS": "single" if days == 1 else ("many" if days > 10 else ""),
        "CHART_NOTE": "UTC+8 08:00 切日 · 左轴=每日 · 右轴=累计",
        "DAILY_TITLE": "每日明细" if days <= 10 else "区间概览",
        "DAILY_DETAIL_HTML": detail,
        "ZERO_PCT": f"{bar_zero:.2f}",
        "Y_AXIS_HTML": y_axis,
        "LINE_Y_AXIS_HTML": line_y_axis,
        "DAILY_BARS_HTML": "".join(bars),
        "DAILY_LABELS_HTML": "".join(labels),
        "LINE_PATH": line_path,
        "TRADES": total_trades,
        "WINS": wins,
        "LOSSES": losses,
        "WIN_RATE": f"{wins / total_trades * 100:.0f}%" if total_trades else "--",
        "RECORDS": len(records),
        "OTHER_NOTE": f"其他流水 {bm.format_usdt(other, signed=True)} USDT 未计入净收益" if abs(other) > 1e-9 else "仅统计已实现盈亏、手续费与资金费",
        "RANGE": f"{start_date:%Y-%m-%d} 08:00 → {end_label:%Y-%m-%d %H:%M}",
    }
