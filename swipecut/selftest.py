"""End-to-end check of the agent contract. An integrating agent runs this until every step passes.

It only uses items flagged test=true: they never show in the app and are deleted at the end.
"""
from __future__ import annotations

import tempfile
import time
from pathlib import Path

import httpx


def run(url: str, key: str, media: str | None = None) -> int:
    base = url.rstrip("/")
    api = httpx.Client(base_url=base + "/api/v1", headers={"Authorization": f"Bearer {key}"}, timeout=60)
    results: list[tuple[str, bool, str]] = []

    def step(name: str, fn):
        try:
            detail = fn() or ""
            results.append((name, True, str(detail)))
            print(f"  PASS  {name}  {detail}")
            return True
        except Exception as exc:  # noqa: BLE001
            results.append((name, False, str(exc)))
            print(f"  FAIL  {name}  {exc}")
            return False

    def call(method, path, **kw):
        r = api.request(method, path, **kw)
        if r.status_code >= 400:
            raise AssertionError(f"{method} {path} -> {r.status_code} {r.text[:300]}")
        return r.json()

    print(f"swipecut self-test against {base}")
    ctx: dict = {}

    def health():
        h = httpx.get(base + "/api/v1/health", timeout=10).json()
        assert h.get("ok"), h
        return f"version {h['version']}, webhook {'on' if h['webhook'] else 'off (polling)'}"

    def auth():
        r = httpx.get(base + "/api/v1/items", timeout=10)
        assert r.status_code == 401, "API answered without a key"
        call("GET", "/items", params={"limit": 1})
        return "key accepted, anonymous refused"

    def story():
        s = call("POST", "/stories", json={"title": "selftest story", "body": "Once upon a test.", "test": True,
                                           "external_id": "selftest-1"})
        ctx["story"] = s
        ctx["cursor"] = call("GET", "/events", params={"limit": 1, "include_test": True})["latest_seq"]
        return s["id"]

    def changes():
        call("POST", "/_test/decide", json={"item_id": ctx["story"]["id"], "action": "request_changes",
                                            "note": "make it shorter"})
        ev = wait_event("story.changes_requested", ctx["story"]["id"])
        assert ev["payload"]["note"] == "make it shorter"
        v2 = call("POST", "/stories", json={"title": "selftest story", "body": "Test.", "revises": ctx["story"]["id"],
                                            "test": True})
        assert v2["version"] == 2 and v2["revision_note"] == "make it shorter", v2
        ctx["story"] = v2
        return f"event received, revised as {v2['id']} (v2)"

    def approve_story():
        call("POST", "/_test/decide", json={"item_id": ctx["story"]["id"], "action": "approve"})
        ev = wait_event("story.approved", ctx["story"]["id"])
        return f"event #{ev['seq']}"

    def job():
        j = call("POST", "/jobs", json={"story_id": ctx["story"]["id"], "stages": ["a", "b"], "test": True})
        call("PATCH", f"/jobs/{j['id']}", json={"stage": "b", "progress": 50})
        ctx["job"] = j
        return j["id"]

    def video():
        path = media or str(_tiny_video())
        v = call("POST", "/videos", json={"media_path": path, "description": "selftest", "hashtags": ["selftest"],
                                          "story_id": ctx["story"]["id"], "job_id": ctx["job"]["id"], "test": True})
        assert v["hashtags"] == ["#selftest"], v["hashtags"]
        jobs = call("GET", "/jobs", params={"status": "done"})
        assert any(j["id"] == ctx["job"]["id"] for j in jobs), "job was not closed by the video"
        r = api.get(base + v["media_url"])
        assert r.status_code == 200 and len(r.content) > 0, "video not streamable"
        ctx["video"] = v
        return f"{v['id']}, {v['duration'] or '?'} s"

    def approve_video():
        call("POST", "/_test/decide", json={"item_id": ctx["video"]["id"], "action": "approve"})
        ev = wait_event("video.approved", ctx["video"]["id"])
        path = ev["payload"].get("validated_path")
        assert path and Path(path, "caption.txt").is_file(), "validated folder not written"
        return path

    def reject():
        s = call("POST", "/stories", json={"title": "selftest reject", "body": "Nope.", "test": True})
        call("POST", "/_test/decide", json={"item_id": s["id"], "action": "reject"})
        wait_event("story.rejected", s["id"])
        return "event received"

    def issue():
        i = call("POST", "/issues", json={"title": "selftest issue", "detail": "ignore me"})
        call("POST", f"/issues/{i['id']}/resolve", json={"resolution": "selftest"})
        return i["id"]

    def mcp():
        r = httpx.post(base + "/mcp", headers={"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream",
                                               "Content-Type": "application/json"},
                       json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}, timeout=20)
        assert r.status_code == 200, f"{r.status_code} {r.text[:200]}"
        names = [t["name"] for t in r.json()["result"]["tools"]]
        assert "submit_story" in names, names
        return f"{len(names)} tools"

    def wait_event(type_: str, item_id: str, timeout: float = 15) -> dict:
        end = time.time() + timeout
        while time.time() < end:
            evs = call("GET", "/events", params={"after": ctx["cursor"], "include_test": True, "limit": 200})["events"]
            for ev in evs:
                if ev["type"] == type_ and ev["item_id"] == item_id:
                    return ev
            time.sleep(0.5)
        raise AssertionError(f"no {type_} event for {item_id} within {timeout:g}s")

    steps = [("engine reachable", health), ("API key", auth), ("submit story", story),
             ("change request → revision", changes), ("approve story → event", approve_story),
             ("preparation job", job), ("submit video", video), ("approve video → validated folder", approve_video),
             ("reject → event", reject), ("issues", issue), ("MCP endpoint", mcp)]
    ok = True
    for name, fn in steps:
        if not step(name, fn):
            ok = False
            if name in ("engine reachable", "API key"):
                break
    try:
        call("POST", "/_test/cleanup")
    except Exception:  # noqa: BLE001
        pass
    print("\nALL PASS — the integration contract works." if ok else "\nSOME STEPS FAILED — see above.")
    return 0 if ok else 1


def _tiny_video() -> Path:
    import shutil
    import subprocess
    path = Path(tempfile.gettempdir()) / "swipecut-selftest.mp4"
    if path.exists():
        return path
    exe = shutil.which("ffmpeg")
    if not exe:
        raise AssertionError("no ffmpeg to generate a test video; pass --media /path/to/any.mp4")
    subprocess.run([exe, "-v", "error", "-y", "-f", "lavfi", "-i", "color=c=black:s=180x320:d=2", "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(path)], check=True, timeout=60)
    return path
