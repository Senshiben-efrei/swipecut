"""Background loop: commits decisions after the undo grace period, delivers webhooks, flags stalled jobs."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import threading
import time

import httpx

from .engine import Engine

log = logging.getLogger("swipecut.worker")
MAX_SILENT_ATTEMPTS = 3


def sign(secret: str, body: bytes) -> str:
    return "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


class Worker:
    def __init__(self, engine: Engine):
        self.engine = engine
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, name="swipecut-worker", daemon=True)
        self.client = httpx.Client(timeout=10)

    def start(self) -> None:
        self.thread.start()

    def shutdown(self) -> None:
        self.stop.set()
        self.thread.join(timeout=5)

    def _run(self) -> None:
        last_stale = 0.0
        while not self.stop.is_set():
            try:
                self.engine.commit_due()
                if self.engine.s.webhook_url:
                    self.deliver_webhooks()
                if time.time() - last_stale > 60:
                    last_stale = time.time()
                    self.engine.check_stale_jobs()
            except Exception:  # noqa: BLE001 — the loop must survive anything
                log.exception("worker iteration failed")
                try:
                    self.engine.open_issue("engine", "Background worker error",
                                           "See the engine log for the traceback.", fingerprint="worker-error")
                except Exception:  # noqa: BLE001
                    pass
            self.stop.wait(0.5)

    def deliver_webhooks(self) -> None:
        e = self.engine
        url, secret = e.s.webhook_url, e.s.webhook_secret
        now = time.time()
        # deliver strictly in order; stop at the first failure so the agent never sees events out of order
        for r in e._q("SELECT * FROM events WHERE delivered=0 ORDER BY seq LIMIT 20"):
            if r["next_attempt"] > now:
                return
            event = e._event_dict(r)
            body = json.dumps(event).encode()
            try:
                resp = self.client.post(url, content=body, headers={
                    "Content-Type": "application/json",
                    "X-Swipecut-Event": event["type"],
                    "X-Swipecut-Seq": str(event["seq"]),
                    "X-Swipecut-Signature": sign(secret, body),
                })
                ok, err = 200 <= resp.status_code < 300, f"HTTP {resp.status_code}: {resp.text[:300]}"
            except httpx.HTTPError as exc:
                ok, err = False, repr(exc)
            if ok:
                e._x("UPDATE events SET delivered=1, last_error=NULL WHERE seq=?", (r["seq"],))
                continue
            attempts = r["attempts"] + 1
            e._x("UPDATE events SET attempts=?, last_error=?, next_attempt=? WHERE seq=?",
                 (attempts, err, now + min(300, 5 * 2 ** attempts), r["seq"]))
            if attempts >= MAX_SILENT_ATTEMPTS:
                e.open_issue("webhook", "Webhook delivery is failing",
                             f"POST {url} failed for event #{r['seq']} ({r['type']}) after {attempts} attempts: {err}. "
                             "Events are still available with GET /api/v1/events.",
                             fingerprint="webhook-failing", notify=False)
            return
