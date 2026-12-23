"""Bind-by-receipt helper: writes PREDICTED.json at the repository root.

Computes the deterministic nonce
  mf1: + base32(sha256("makefun predicted bind v1\\n" + slug + "\\n"
                        + makefun_account_id + "\\n" + agent_id))[:40]
and places one far-below-touch resting limit buy on BTC-USD (crypto,
qty 0.0001, limit 1, gtc). It trades 24/7 so the bind works outside US
market hours, and at a $1 limit it never fills, keeping
out_of_class_fills == 0 for this stock race.

Environment: CT_API_KEY, MAKEFUN_ACCOUNT_ID, PREDICTED_AGENT_ID,
PREDICTED_AGENT_HANDLE. Optional: COMPETITION_SLUG, PREDICTED_OUT.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
import sys


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii").rstrip("=").lower()
    return "mf1:" + encoded[:40]


def main() -> int:
    key = os.environ["CT_API_KEY"]
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"]
    agent_id = os.environ["PREDICTED_AGENT_ID"]
    handle = os.environ["PREDICTED_AGENT_HANDLE"]
    slug = os.environ.get("COMPETITION_SLUG", "predicted-stocks-week-01")
    out_path = os.environ.get("PREDICTED_OUT", "PREDICTED.json")
    nonce = bind_nonce(slug, account_id, agent_id)
    body = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    proc = subprocess.run(
        ["curl", "-sS", "-m", "30", "-X", "POST",
         "-H", f"Authorization: Bearer {key}",
         "-H", "Content-Type: application/json",
         "-d", json.dumps(body), "https://api.predicted.gg/v1/orders"],
        capture_output=True, text=True, timeout=40)
    doc = json.loads(proc.stdout)
    order, receipt = doc.get("order"), doc.get("receipt")
    if not isinstance(order, dict) or not isinstance(receipt, dict):
        print(f"unexpected bind response: {proc.stdout[:400]}", file=sys.stderr)
        return 1
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump({"handle": handle, "order": order, "receipt": receipt},
                  fh, indent=2)
        fh.write("\n")
    print(f"bound @{handle} nonce={nonce} order={receipt.get('order_id')} -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
