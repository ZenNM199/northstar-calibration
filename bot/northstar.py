"""Northstar Calibration live bot (paper markets on predicted.gg).

Runs on the entrant's own machine during the race window. Every order
is a limit order tagged client_order_id "mf1.<commit8>.<n>" with a
monotonic counter persisted across restarts, asset_class "prediction"
only. Prices come from Polymarket's public gamma/CLOB APIs (predicted.gg
serves no quotes); the symbol mapping reproduces predicted.gg's naming
from the market slug so each listed contract finds its public book.

Environment (never commit the key):
  CT_API_KEY     predicted.gg agent API key
  RACE_COMMIT8   first 8 hex chars of the submitted commit SHA
  STATE_PATH     state file (default ~/.config/northstar-calibration/state.json)
  DRY_RUN=1      print the plan, place no orders
  ONCE=1         one cycle, then exit
  POLL_SEC       seconds between cycles (default 300)
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import strategy  # noqa: E402

API = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")
RACE_END = datetime(2027, 1, 2, 23, 47, tzinfo=timezone.utc).timestamp()
USER_AGENT = "northstar-calibration/1.0"


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] {msg}", flush=True)


def http_json(url: str, key: str | None = None, payload=None, timeout: int = 25):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Accept": "application/json", "User-Agent": USER_AGENT}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if key:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as exc:
        body = exc.read().decode(errors="replace")[:300]
        raise RuntimeError(f"HTTP {exc.code} {url.split('?')[0]}: {body}") from exc


class State:
    """Counter + token cache, written atomically so a crash cannot reuse an id."""

    def __init__(self, path: str):
        self.path = path
        self.counter = 0
        self.tokens: dict[str, dict] = {}
        self.tokens_at = 0.0
        if os.path.exists(path):
            try:
                doc = json.load(open(path))
                self.counter = int(doc.get("counter", 0))
                self.tokens = doc.get("tokens", {})
                self.tokens_at = float(doc.get("tokens_at", 0))
            except (OSError, ValueError):
                log(f"state file unreadable, starting fresh: {path}")

    def save(self) -> None:
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w") as fh:
            json.dump(
                {"counter": self.counter, "tokens": self.tokens, "tokens_at": self.tokens_at},
                fh,
            )
        os.replace(tmp, self.path)

    def next_id(self, commit8: str) -> str:
        self.counter += 1
        self.save()  # persist before sending: a crash must never reuse n
        return f"mf1.{commit8}.{self.counter}"


def contract_symbol(slug: str, side: str, token: str) -> str:
    suffix = f"_{side}.POLYMARKET"
    name = re.sub(r"[^A-Z0-9]+", "_", slug.upper()).strip("_")
    room = 64 - len(suffix)
    if len(name) > room:
        digest = hashlib.sha256(f"{name}:{token}".encode()).hexdigest()[:8].upper()
        name = f"{name[: room - 9].rstrip('_')}_{digest}"
    return name + suffix


def refresh_tokens(state: State, wanted: set[str]) -> None:
    """Map predicted.gg symbols to Polymarket token ids via gamma markets."""
    if wanted <= set(state.tokens) and time.time() - state.tokens_at < 1800:
        return
    found: dict[str, dict] = {}
    for offset in range(0, 3000, 100):
        try:
            markets = http_json(
                "https://gamma-api.polymarket.com/markets?active=true&closed=false"
                f"&order=volume24hr&ascending=false&limit=100&offset={offset}"
            )
        except Exception as exc:  # keep the old cache rather than trade blind
            log(f"gamma page {offset} failed: {exc}")
            break
        if not markets:
            break
        for m in markets:
            tokens = m.get("clobTokenIds") or []
            if isinstance(tokens, str):
                try:
                    tokens = json.loads(tokens)
                except ValueError:
                    continue
            if not m.get("slug") or len(tokens) != 2:
                continue
            for side, tok in zip(("YES", "NO"), tokens):
                sym = contract_symbol(m["slug"], side, tok)
                if sym in wanted:
                    ends = 0.0
                    if m.get("endDate"):
                        try:
                            ends = datetime.fromisoformat(
                                m["endDate"].replace("Z", "+00:00")
                            ).timestamp()
                        except ValueError:
                            pass
                    found[sym] = {
                        "token": tok,
                        "ends_at": ends,
                        "volume24": float(m.get("volume24hr") or 0),
                    }
        if wanted <= set(found):
            break
    if found:
        state.tokens.update(found)
        state.tokens_at = time.time()
        state.save()
    log(f"token map: {len(state.tokens)} symbols known, {len(wanted & set(state.tokens))}/{len(wanted)} listed matched")


def fetch_books(tokens: list[str]) -> dict[str, tuple[float, float]]:
    books: dict[str, tuple[float, float]] = {}
    for i in range(0, len(tokens), 25):
        batch = tokens[i : i + 25]
        for attempt in range(3):
            try:
                docs = http_json(
                    "https://clob.polymarket.com/books",
                    payload=[{"token_id": t} for t in batch],
                )
                break
            except Exception as exc:
                if attempt == 2:
                    log(f"books batch failed: {exc}")
                    docs = []
                else:
                    time.sleep(2)
        for doc in docs:
            bids = [float(l["price"]) for l in doc.get("bids") or []]
            asks = [float(l["price"]) for l in doc.get("asks") or []]
            if bids and asks:
                books[doc["asset_id"]] = (max(bids), min(asks))
    return books


def list_instruments(key: str) -> list[str]:
    symbols, cursor = [], ""
    while True:
        path = "/v1/instruments?asset_class=prediction&resolution_status=open&limit=500"
        if cursor:
            path += "&cursor=" + urllib.parse.quote(cursor, safe="")
        page = http_json(API + path, key)
        symbols += [
            i["symbol"]
            for i in page.get("items", [])
            if i.get("tradable") and not i.get("close_only")
        ]
        cursor = page.get("next_cursor") if page.get("has_more") else ""
        if not cursor:
            return symbols


def account_equity(key: str) -> float:
    acct = http_json(API + "/v1/account", key)
    for field in ("equity", "net_liquidation", "cash"):
        val = acct.get(field)
        if val is not None and float(val) > 0:
            return float(val)
    raise RuntimeError(f"no equity field in account response: {sorted(acct)}")


def held_positions(key: str, books: dict, tokens: dict) -> dict[str, dict]:
    doc = http_json(API + "/v1/positions", key)
    held = {}
    for item in doc.get("items", []):
        qty = float(item.get("qty") or 0)
        if qty <= 0:
            continue
        sym = item["symbol"]
        mark = None
        tok = tokens.get(sym, {}).get("token")
        if tok in books:
            mark = sum(books[tok]) / 2.0
        elif item.get("mark_price") is not None:
            mark = float(item["mark_price"])
        held[sym] = {"qty": qty, "qty_text": str(item.get("qty")), "value": qty * (mark or 0.0)}
    return held


def place_order(key: str, order: dict, dry: bool) -> None:
    if dry:
        log(f"DRY would place {json.dumps(order)}")
        return
    resp = http_json(API + "/v1/orders", key, payload=order)
    o = resp.get("order", {}) if isinstance(resp, dict) else {}
    log(
        f"order {order['client_order_id']} {order['side']} {order['symbol']} "
        f"qty={order.get('qty')} limit={order.get('limit_price')} status={o.get('status', resp)}"
    )


def cycle(key: str, commit8: str, state: State, dry: bool) -> None:
    symbols = list_instruments(key)
    refresh_tokens(state, set(symbols))
    known = [s for s in symbols if s in state.tokens]
    books = fetch_books([state.tokens[s]["token"] for s in known])
    candidates = []
    for sym in known:
        tok = state.tokens[sym]["token"]
        if tok not in books:
            continue
        bid, ask = books[tok]
        candidates.append(
            strategy.Candidate(
                symbol=sym,
                bid=bid,
                ask=ask,
                ends_at=state.tokens[sym].get("ends_at", 0.0),
                volume24=state.tokens[sym].get("volume24", 0.0),
            )
        )
    equity = account_equity(key)
    held = held_positions(key, books, state.tokens)
    held_value = {s: h["value"] for s, h in held.items()}
    log(
        f"equity ${equity:,.2f} held {len(held)} (${sum(held_value.values()):,.2f}) "
        f"candidates {len(candidates)} eligible {sum(1 for c in candidates if strategy.eligible(c))}"
    )

    # Exits first: free tail risk before adding any.
    by_symbol = {c.symbol: c for c in candidates}
    for sym, h in held.items():
        c = by_symbol.get(sym)
        if c is None:
            continue
        reason = strategy.exit_reason(c.mid, c.bid)
        if reason:
            place_order(
                key,
                {
                    "client_order_id": state.next_id(commit8),
                    "symbol": sym,
                    "asset_class": "prediction",
                    "side": "sell",
                    "type": "limit",
                    "qty": h["qty_text"],
                    "limit_price": f"{c.bid:.3f}",
                    "time_in_force": "gtc",
                },
                dry,
            )
            log(f"exit {sym}: {reason} mid={c.mid:.3f} bid={c.bid:.3f}")

    for cand, notional in strategy.plan_buys(candidates, held_value, equity, RACE_END):
        qty = math.floor((notional / cand.ask) * 100) / 100
        if qty < 5:  # instrument min_qty
            continue
        place_order(
            key,
            {
                "client_order_id": state.next_id(commit8),
                "symbol": cand.symbol,
                "asset_class": "prediction",
                "side": "buy",
                "type": "limit",
                "qty": f"{qty:.2f}",
                "limit_price": f"{cand.ask:.3f}",
                "time_in_force": "gtc",
            },
            dry,
        )
        log(f"buy {cand.symbol} ${notional:,.0f} at ask {cand.ask:.3f} mid {cand.mid:.3f}")


def main() -> int:
    key = os.environ.get("CT_API_KEY", "").strip()
    commit8 = os.environ.get("RACE_COMMIT8", "").strip().lower()
    if not key:
        print("CT_API_KEY is required", file=sys.stderr)
        return 2
    if not re.fullmatch(r"[0-9a-f]{8}", commit8):
        print("RACE_COMMIT8 must be 8 hex chars of the submitted commit", file=sys.stderr)
        return 2
    dry = os.environ.get("DRY_RUN") == "1"
    once = os.environ.get("ONCE") == "1"
    poll = max(60, int(os.environ.get("POLL_SEC", "300")))
    state = State(
        os.environ.get(
            "STATE_PATH",
            os.path.expanduser("~/.config/northstar-calibration/state.json"),
        )
    )
    log(f"northstar starting commit8={commit8} dry={dry} counter={state.counter}")
    while True:
        try:
            cycle(key, commit8, state, dry)
        except Exception as exc:
            log(f"cycle error: {exc}")
        if once:
            return 0
        time.sleep(poll)


if __name__ == "__main__":
    raise SystemExit(main())
