from __future__ import annotations
import time
from typing import Any
from . import binance_market as bm
from .utils import ORDER_TYPE_CN, base_asset, duration_text, format_ms, margin_mode_cn, mode_text, price, qty, to_float, to_int, tone

def open_card_data(context: dict[str, Any], amount: float, fill_price: float) -> dict[str, Any]:
    symbol = str(context.get("symbol") or "")
    direction = "SHORT" if context.get("open_direction") == "SHORT" else "LONG"
    leverage = to_int(context.get("leverage"))
    commission = to_float(context.get("entry_commission"))
    commission_asset = str(context.get("entry_asset") or "USDT")
    return {
        "BADGE_TEXT": "开",
        "BADGE_CLASS": "long" if direction == "LONG" else "short",
        "SYMBOL": symbol,
        "BASE": base_asset(symbol),
        "ACTION": f"{context.get('open_action') or '开'}{'多' if direction == 'LONG' else '空'}",
        "ORDER_TYPE": ORDER_TYPE_CN.get(context.get("order_type"), context.get("order_type") or "-"),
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
    pnl = to_float(context.get("close_pnl"))
    commission = to_float(context.get("close_commission"))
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
        "ROI": f"{pnl / margin * 100:+.2f}%" if margin > 0 else "--",
        "ROI_CLASS": tone(pnl),
        "QTY": qty(amount, symbol),
        "ENTRY": price(entry, symbol) if entry > 0 else "--",
        "EXIT": price(average, symbol),
        "OPEN_TIME": format_ms(opened_at) if opened_at > 0 else "同步前",
        "CLOSE_TIME": format_ms(closed_at),
        "TIME": format_ms(closed_at),
        "HOLDING": duration_text(opened_at, closed_at),
        "FEE": f"{bm.format_usdt(commission)} {commission_asset}" if commission > 0 else "--",
        "NOTIONAL": bm.format_usdt(entry * amount) if entry > 0 else "--",
        "DETAIL": f"成交 {qty(amount, symbol)} {base_asset(symbol)} @ {price(average, symbol)}",
    }

def position_row_html(item: dict[str, Any]) -> str:
    side_class = "long" if item["side"] == "LONG" else "short"
    side_text = "多" if item["side"] == "LONG" else "空"
    return (
        f'<div class="pos"><div class="pos-top"><div class="pos-id">'
        f'<span class="side {side_class}">{side_text}</span>'
        f'<span class="symbol">{item["symbol"]}</span><span class="perp">永续</span>'
        f'<span class="mode">{item["mode"]}</span></div>'
        f'<div class="pos-pnl"><span class="pnl {item["pnl_class"]}">{item["pnl"]}</span>'
        f'<span class="roe {item["pnl_class"]}">{item["roe"]}</span></div></div>'
        f'<div class="pos-grid">'
        f'<div><label>持仓量 ({item["base"]})</label><b>{item["qty"]}</b></div>'
        f'<div><label>开仓价 (USDT)</label><b>{item["entry"]}</b></div>'
        f'<div><label>标记价 (USDT)</label><b>{item["mark"]}</b></div>'
        f'<div><label>强平价 (USDT)</label><b>{item["liq"]}</b></div>'
        f'</div><div class="pos-foot"><span>保证金 {item["margin"]} USDT</span>'
        f'<span class="notional">名义价值 {item["notional"]} USDT</span></div></div>'
    )

def positions_card_data(rows: list[dict[str, Any]], account: dict[str, Any]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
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
        liq = to_float(row.get("liquidationPrice"))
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
    realized = commission = funding = other = 0.0
    symbols: dict[str, float] = {}
    wins = losses = 0
    for record in records:
        income_type = str(record.get("incomeType") or "")
        income = to_float(record.get("income"))
        symbol = str(record.get("symbol") or "")
        if income_type == "REALIZED_PNL":
            realized += income
            symbols[symbol] = symbols.get(symbol, 0.0) + income
            if income > 0: wins += 1
            elif income < 0: losses += 1
        elif income_type == "COMMISSION": commission += income
        elif income_type == "FUNDING_FEE": funding += income
        else: other += income
    net = realized + commission + funding
    scale = max(abs(realized), abs(commission), abs(funding), 1.0)
    top_symbols = sorted(symbols.items(), key=lambda pair: abs(pair[1]), reverse=True)[:5]
    max_symbol = max((abs(value) for _, value in top_symbols), default=1.0)
    symbol_html = "".join(
        f'<div class="sym-row"><span class="sym-name">{symbol or "-"}</span>'
        f'<div class="sym-track"><i class="{"up" if value >= 0 else "down"}" '
        f'style="width:{max(3.0, abs(value) / max_symbol * 100):.1f}%;"></i></div>'
        f'<b class="{tone(value)}">{bm.format_usdt(value, signed=True)}</b></div>'
        for symbol, value in top_symbols
    )
    total_trades = wins + losses
    end = int(time.time() * 1000)
    start = end - days * 86_400_000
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
        "REALIZED_W": max(3.0, abs(realized) / scale * 100),
        "COMMISSION_W": max(3.0, abs(commission) / scale * 100),
        "FUNDING_W": max(3.0, abs(funding) / scale * 100),
        "SYMBOL_ROWS_HTML": symbol_html,
        "TRADES": total_trades,
        "WINS": wins,
        "LOSSES": losses,
        "WIN_RATE": f"{wins / total_trades * 100:.0f}%" if total_trades else "--",
        "RECORDS": len(records),
        "OTHER_NOTE": f"其他流水 {bm.format_usdt(other, signed=True)} USDT 未计入净收益" if abs(other) > 1e-9 else "仅统计已实现盈亏、手续费与资金费",
        "RANGE": f"{format_ms(start)[:10]} → {format_ms(end)[:10]}",
    }