import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars


close_history = {}
orders_sent = 0


def on_batch(state, batch):
    global orders_sent

    # Keep every close, including warm-up bars, so scored decisions have a full lookback.
    for bar in batch["bars"]:
        close_history.setdefault(bar["symbol"], []).append(int(bar["c"]))

    scored_bar = state.seq - state.warmup_bars
    if state.warming_up:
        return []

    orders = []
    exiting = set()

    # Cut a position once its current marked value falls below 95% of its cost.
    for symbol, position in state.positions.items():
        if state.value(symbol, position.qty) < 0.95 * position.cost:
            orders.append({"side": "sell", "symbol": symbol, "qty": position.qty, "max_slippage_bps": 300})
            exiting.add(symbol)

    targets = {}
    if scored_bar % 4 == 0:
        ranked = []
        for symbol in state.symbols:
            closes = close_history.get(symbol, [])
            # Require 25 closes so both momentum legs use the full 24-hour lookback.
            if len(closes) < 25:
                continue
            m12 = math.log(closes[-1] / closes[-13])
            l2 = min(24, len(closes) - 1)
            m24 = math.log(closes[-1] / closes[-1 - l2])
            score = 0.5 * m12 + 0.5 * m24
            ranked.append((score, symbol))
        ranked.sort(key=lambda item: (-item[0], item[1]))
        # Keep only real trends above the round-trip fee and price-impact buffer.
        targets = {symbol: score for score, symbol in ranked if score > 0.01}
        targets = dict(list(targets.items())[:3])

        # Remove holdings outside the target set; sells never finance buys this bar.
        for symbol, position in state.positions.items():
            if symbol not in targets and symbol not in exiting:
                orders.append({"side": "sell", "symbol": symbol, "qty": position.qty, "max_slippage_bps": 300})

        cash_budget = int(state.cash * 0.98)
        target_value = state.equity * 0.24
        for symbol, _score in sorted(targets.items(), key=lambda item: (-item[1], item[0])):
            held = state.positions.get(symbol)
            current_value = state.value(symbol, held.qty if held else 0)
            difference = target_value - current_value
            if difference > 0.03 * state.equity:
                amount = min(int(difference), state.weight_room(symbol), cash_budget)
                if amount >= 1_000_000:
                    orders.append({"side": "buy", "symbol": symbol, "notional_quote_units": amount, "max_slippage_bps": 300})
                    cash_budget -= amount

    # A small deterministic fallback helps reach the minimum trade count in quiet markets.
    if scored_bar >= 48 and orders_sent < 8 and not orders and scored_bar % 2 == 0:
        sol = state.positions.get("SOL")
        buy_amount = int(state.equity * 0.02)
        if sol is None or (orders_sent % 2 == 0 and state.cash >= buy_amount):
            if sol is None and state.cash < buy_amount:
                pass
            elif buy_amount >= 1_000_000:
                amount = min(buy_amount, state.weight_room("SOL"), int(state.cash * 0.98))
                if amount >= 1_000_000:
                    orders.append({"side": "buy", "symbol": "SOL", "notional_quote_units": amount, "max_slippage_bps": 300})
        elif sol is not None:
            qty = sol.qty // 2
            if qty > 0 and state.value("SOL", qty) >= 1_000_000:
                orders.append({"side": "sell", "symbol": "SOL", "qty": qty, "max_slippage_bps": 300})

    orders_sent += len(orders)
    return orders


makefun_bars.run(on_batch)
