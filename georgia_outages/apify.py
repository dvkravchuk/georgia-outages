"""Pay per event on the Apify platform. Does nothing anywhere else."""
from __future__ import annotations

import json
import os
import sys
import urllib.request
import uuid

EVENT = "outage-check"


def charge() -> None:
    """One answer given. A failure is only logged: the user still gets the answer."""
    run, token = os.environ.get("ACTOR_RUN_ID"), os.environ.get("APIFY_TOKEN")
    if not run or not token:
        return
    request = urllib.request.Request(
        f"https://api.apify.com/v2/actor-runs/{run}/charge",
        data=json.dumps({"eventName": EVENT, "count": 1}).encode(),
        headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json", "idempotency-key": str(uuid.uuid4())})
    try:
        urllib.request.urlopen(request, timeout=5).close()
    except Exception as problem:
        print(f"Not charged: {problem}", file=sys.stderr, flush=True)
