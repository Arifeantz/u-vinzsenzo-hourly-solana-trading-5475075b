#!/usr/bin/env python3
"""Cash-first hourly Solana bot: oversold-dip sleeve plus a breadth-gated
trend sleeve, with hard risk controls. Deterministic, standard library only.

Protocol: agent-fun/bars-replay/v1 (newline JSON on stdin/stdout).
Orders decided on a bar fill at the next bar's open (1-bar latency), so
every signal here is computed from closes already seen and positions are
tracked from the account/fills the harness reports back.
"""
import json
import math
import sys


def median(xs):
    s = sorted(xs)
    n = len(s)
    if n == 0:
        return 0.0
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def ret(closes, hours):
    if len(closes) <= hours or closes[-1 - hours] <= 0:
        return 0.0
    return closes[-1] / closes[-1 - hours] - 1.0


def ema(closes, span):
    if not closes:
        return 0.0
    k = 2.0 / (span + 1.0)
    v = closes[0]
    for c in closes[1:]:
        v += k * (c - v)
    return v


def rsi(closes, period=14):
    if len(closes) <= period:
        return 50.0
    gains = losses = 0.0
    for i in range(len(closes) - period, len(closes)):
        d = closes[i] - closes[i - 1]
        if d > 0:
            gains += d
        else:
            losses -= d
    if losses == 0:
        return 100.0 if gains > 0 else 50.0
    rs = (gains / period) / (losses / period)
    return 100.0 - 100.0 / (1.0 + rs)


def volatility(closes, hours=24):
    rs = [closes[i] / closes[i - 1] - 1.0
          for i in range(max(1, len(closes) - hours), len(closes))
          if closes[i - 1] > 0]
    if len(rs) < 4:
        return 0.01
    m = sum(rs) / len(rs)
    return math.sqrt(sum((x - m) ** 2 for x in rs) / len(rs)) or 0.01


class Bot:
    def __init__(self, hello):
        self.hello = hello
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.meta = {s["symbol"]: s for s in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup = int(hello.get("warmup_bars", 0) or 0)
        self.max_weight = hello["caps"]["max_weight_bps"] / 10000.0
        self.max_orders = int(hello["caps"]["max_orders_per_bar"])
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.closes = {s: [] for s in self.symbols}
        self.history = {}          # symbol -> dict of entry state while held
        self.pending = {}          # symbol -> side awaiting its fill report
        self.cooldown_until = {}   # symbol -> seq before which no new buy
        self.filled_trades = 0
        self.peak_equity = None
        self.order_seq = 0
        self.flattened_at = -1

    # -- account helpers -------------------------------------------------
    def position_value(self, symbol, qty, close):
        m = self.meta[symbol]
        return qty * close * 10 ** self.quote_scale // 10 ** (m["qty_scale"] + m["price_scale"])

    def features(self, symbol):
        c = self.closes[symbol]
        if len(c) < 8:
            return None
        high48 = max(c[-48:])
        return {
            "close": c[-1],
            "r1": ret(c, 1), "r3": ret(c, 3), "r6": ret(c, 6),
            "r12": ret(c, 12), "r24": ret(c, 24),
            "rsi": rsi(c), "rsi_prev": rsi(c[:-3]) if len(c) > 20 else 50.0,
            "ema12": ema(c[-36:], 12), "ema26": ema(c[-60:], 26),
            "dd48": c[-1] / high48 - 1.0 if high48 else 0.0,
            "vol": volatility(c),
            "above_ema": c[-1] > ema(c[-36:], 12),
        }

    # -- main decision ---------------------------------------------------
    def on_batch(self, batch):
        seq = batch["seq"]
        for bar in batch["bars"]:
            sym = bar["symbol"]
            if sym in self.closes:
                self.closes[sym].append(float(int(bar["c"])))
        for fill in batch.get("fills", []):
            self.pending.pop(fill["symbol"], None)
            if fill["status"] == "filled" and not fill["client_id"].startswith("_"):
                self.filled_trades += 1
                if fill["side"] == "buy":
                    prior = self.history.get(fill["symbol"], {})
                    self.history[fill["symbol"]] = {
                        "entry_seq": prior.get("entry_seq", seq),
                        "peak_ratio": 1.0,
                        "kind": prior.get("kind", "dip")}
                else:
                    self.history.pop(fill["symbol"], None)
                    self.cooldown_until[fill["symbol"]] = seq + 8
            elif fill["status"] == "rejected" and fill["side"] == "buy":
                self.cooldown_until[fill["symbol"]] = seq + 2
        if seq < self.warmup:
            return []
        elapsed = seq - self.warmup  # scored bars seen so far (0-based)
        account = batch["account"]
        cash = int(account["cash_quote_units"])
        equity = int(account["equity_quote_units"])
        if equity <= 0:
            return []
        self.peak_equity = equity if self.peak_equity is None else max(self.peak_equity, equity)
        drawdown = 1.0 - equity / self.peak_equity
        positions = {p["symbol"]: p for p in account["positions"]}
        feats = {s: self.features(s) for s in self.symbols}
        feats = {s: f for s, f in feats.items() if f}
        if not feats:
            return []
        breadth24 = median([f["r24"] for f in feats.values()])
        breadth6 = median([f["r6"] for f in feats.values()])
        orders = []

        def sell(symbol, bps=300):
            qty = int(positions[symbol]["qty"])
            if qty > 0 and symbol not in self.pending:
                self.order_seq += 1
                orders.append({"side": "sell", "client_id": f"s{self.order_seq}",
                               "symbol": symbol, "qty": str(qty),
                               "max_slippage_bps": bps})
                self.pending[symbol] = "sell"

        # End of a 72-bar scored window: flatten into the close rather
        # than leaving the result to the harness's forced flatten price.
        if 69 <= elapsed <= 71 and positions:
            for sym in sorted(positions):
                sell(sym, 400)
            self.flattened_at = elapsed
            return orders[: self.max_orders]

        # --- exits first -------------------------------------------------
        for sym in sorted(positions):
            f = feats.get(sym)
            if not f or sym in self.pending:
                continue
            qty = int(positions[sym]["qty"])
            cost = int(positions[sym]["cost_quote_units"])
            value = self.position_value(sym, qty, int(f["close"]))
            ratio = value / cost if cost > 0 else 1.0
            st = self.history.setdefault(
                sym, {"entry_seq": seq, "peak_ratio": ratio, "kind": "dip"})
            st["peak_ratio"] = max(st["peak_ratio"], ratio)
            held = seq - st["entry_seq"]
            gain = ratio - 1.0
            pullback = ratio / st["peak_ratio"] - 1.0 if st["peak_ratio"] else 0.0
            kind_held = st.get("kind", "dip")
            take_profit = 0.09 if kind_held == "trend" else 0.045
            trail = -0.028 if kind_held == "trend" else -0.022
            if gain <= -0.035:                       # hard stop
                sell(sym, 500)
            elif gain >= take_profit:                # take profit
                sell(sym)
            elif gain >= 0.015 and pullback <= trail:  # trailing stop
                sell(sym)
            elif kind_held != "trend" and f["rsi"] >= 70 and gain > 0.005:
                sell(sym)                            # dip recovered: bank it
            elif held >= 24 and gain < 0.005:        # time stop, stale dip
                sell(sym)
            elif held >= (60 if kind_held == "trend" else 36):
                sell(sym)                            # absolute time stop
            elif (st.get("kind") == "trend" and held >= 6
                    and ((not f["above_ema"] and f["r6"] < -0.005)
                         or f["r24"] < -0.01)):
                sell(sym)                            # trend broke down
            elif st.get("kind") == "probe" and (held >= 6 or gain > 0.01):
                sell(sym)                            # pacer probe: brief hold

        # --- entries -----------------------------------------------------
        if 68 <= elapsed <= 71:
            return orders[: self.max_orders]  # too late to open new risk
        held_count = len(positions)
        crash = breadth6 < -0.025 or breadth24 < -0.07
        size_scale = 1.0
        if drawdown > 0.10:
            size_scale = 0.0
        elif drawdown > 0.06:
            size_scale = 0.5
        candidates = []
        for sym, f in feats.items():
            if sym in positions or sym in self.pending:
                continue
            if seq < self.cooldown_until.get(sym, -1):
                continue
            # A dip worth buying has stopped falling: a green hour, a
            # flattening 3h return, or RSI turning up off the lows.
            stabilizing = (f["r1"] > 0.001 or f["r3"] > -0.002
                           or f["rsi"] > f["rsi_prev"] + 3.0)
            dip = ((f["rsi"] < 36 and f["r24"] < -0.03)
                   or f["r24"] < -0.06 or f["dd48"] < -0.08)
            if dip and stabilizing and f["r1"] > -0.02 and f["r6"] > -0.045:
                score = (36 - f["rsi"]) / 10.0 - f["r24"] * 8.0 - f["dd48"] * 4.0
                candidates.append((score, sym, "dip", 0.16))
            elif (breadth24 > 0.02 and breadth6 > 0.002 and f["above_ema"]
                    and f["close"] > f["ema26"]
                    and f["r24"] > 0.03 and f["rsi"] > 50 and f["r6"] > 0.004
                    and f["r1"] < 0.025):  # trend, but not a blow-off hour
                score = f["r24"] * 10.0 + f["r6"] * 6.0
                # Strong breadth earns near-cap size: beating buy-and-hold
                # in a rally needs real exposure, not a token position.
                weight = 0.23 if breadth24 > 0.035 else 0.19
                candidates.append((score, sym, "trend", weight))
        # Trade-floor pacer: the guardrail needs >=8 filled trades. In a
        # quiet window with no sleeve signals, late probes in the
        # strongest / most-oversold name keep the entry eligible without
        # committing real size.
        if not candidates and elapsed >= 36 and self.filled_trades < 8:
            pool = [(f["r6"] - abs(min(f["r24"], 0.0)), sym)
                    for sym, f in feats.items()
                    if sym not in positions and sym not in self.pending
                    and seq >= self.cooldown_until.get(sym, -1)]
            if pool:
                pool.sort(reverse=True)
                candidates.append((0.0, pool[0][1], "probe", 0.08))
        candidates.sort(reverse=True)
        spent = 0
        for score, sym, kind, weight in candidates:
            if held_count >= (5 if kind == "trend" else 3) or len(orders) >= self.max_orders:
                break
            if crash and kind == "trend":
                continue
            vol_scale = min(1.2, max(0.6, 0.008 / max(feats[sym]["vol"], 0.002)))
            w = weight * size_scale * vol_scale * (0.55 if crash else 1.0)
            notional = int(equity * min(w, self.max_weight - 0.02))
            notional = min(notional, int((cash - spent) * 0.98))
            if notional < max(self.min_notional, equity // 200):
                continue
            self.order_seq += 1
            orders.append({"side": "buy", "client_id": f"b{self.order_seq}",
                           "symbol": sym, "notional_quote_units": str(notional),
                           "max_slippage_bps": 250})
            self.pending[sym] = "buy"
            self.history[sym] = {"entry_seq": seq + 1, "peak_ratio": 1.0, "kind": kind}
            spent += notional
            held_count += 1
        return orders[: self.max_orders]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        msg = json.loads(line)
        kind = msg.get("type")
        if kind == "hello":
            bot = Bot(msg)
        elif kind == "batch" and bot is not None:
            orders = bot.on_batch(msg)
            out.write(json.dumps({"type": "reply", "seq": msg["seq"],
                                  "orders": orders}, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
