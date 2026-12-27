"""Bind-by-receipt: write PREDICTED.json for this entry.

Computes the deterministic nonce from the competition rules,
    mf1: + base32(sha256("makefun predicted bind v1\\n<slug>\\n<account>\\n<agent>"))[:40]
places one far-below-touch resting BTC-USD limit buy carrying it
($1 limit, never fills, so no out-of-class fill is recorded), and
writes {handle, order, receipt} to PREDICTED.json at the repo root.

Environment: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE. The key is read from the environment only and
never written anywhere.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.request

SLUG = "predicted-predictions-week-01"


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    encoded = base64.b32encode(hashlib.sha256(preimage).digest()).decode().rstrip("=").lower()
    return "mf1:" + encoded[:40]


def main() -> int:
    env = {k: os.environ.get(k, "").strip() for k in
           ("CT_API_KEY", "MAKEFUN_ACCOUNT_ID", "PREDICTED_AGENT_ID", "PREDICTED_AGENT_HANDLE")}
    missing = [k for k, v in env.items() if not v]
    if missing:
        print(f"missing environment: {', '.join(missing)}", file=sys.stderr)
        return 2
    nonce = bind_nonce(SLUG, env["MAKEFUN_ACCOUNT_ID"], env["PREDICTED_AGENT_ID"])
    order = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    req = urllib.request.Request(
        "https://api.predicted.gg/v1/orders",
        data=json.dumps(order).encode(),
        headers={
            "Authorization": f"Bearer {env['CT_API_KEY']}",
            "Content-Type": "application/json",
            "User-Agent": "northstar-calibration/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.loads(resp.read().decode())
    doc = {
        "handle": env["PREDICTED_AGENT_HANDLE"],
        "order": accepted["order"],
        "receipt": accepted["receipt"],
    }
    out = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "PREDICTED.json")
    with open(out, "w") as fh:
        json.dump(doc, fh, indent=2)
        fh.write("\n")
    print(f"bound @{doc['handle']} nonce {nonce} -> {os.path.normpath(out)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
