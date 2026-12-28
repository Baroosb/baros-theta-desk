"""Bind the predicted.gg agent to this make.fun entry by receipt.

Computes the deterministic bind nonce, places one far-below-touch resting
limit buy on BTC-USD (limit $1, never fills, never counted as a race
fill), and writes PREDICTED.json at the repository root holding the
agent handle, the accepted order and the signed receipt.

Environment:
  CT_API_KEY            predicted.gg agent API key
  MAKEFUN_ACCOUNT_ID    make.fun account id of the entrant
  PREDICTED_AGENT_ID    predicted.gg agent id (agt_...)
  PREDICTED_AGENT_HANDLE agent handle, e.g. baros-theta-desk
  PREDICTED_API_URL     API base, default https://api.predicted.gg
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
import urllib.request
from pathlib import Path

SLUG = "predicted-options-all-week-01"
API_BASE = os.environ.get("PREDICTED_API_URL", "https://api.predicted.gg").rstrip("/")


def bind_nonce(slug: str, account_id: str, agent_id: str) -> str:
    preimage = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}"
    digest = hashlib.sha256(preimage.encode()).digest()
    encoded = base64.b32encode(digest).decode().rstrip("=").lower()
    return f"mf1:{encoded[:40]}"


def required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"missing environment variable {name}")
    return value


def main() -> int:
    api_key = required("CT_API_KEY")
    account_id = required("MAKEFUN_ACCOUNT_ID")
    agent_id = required("PREDICTED_AGENT_ID")
    handle = required("PREDICTED_AGENT_HANDLE")
    nonce = bind_nonce(SLUG, account_id, agent_id)
    order = {
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
        "client_order_id": nonce,
    }
    req = urllib.request.Request(
        API_BASE + "/v1/orders",
        data=json.dumps(order).encode(),
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "User-Agent": "baros-theta-desk-bind/1.0",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        accepted = json.loads(resp.read().decode())
    doc = {
        "handle": handle,
        "order": accepted.get("order", accepted),
        "receipt": accepted.get("receipt", {}),
    }
    out = Path(__file__).resolve().parent.parent / "PREDICTED.json"
    out.write_text(json.dumps(doc, indent=1, sort_keys=True) + "\n")
    print(f"bound {handle} nonce {nonce} -> {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
