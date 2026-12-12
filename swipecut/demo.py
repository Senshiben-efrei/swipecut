"""Dummy content + a fake pipeline agent, so the app can be tried without a real pipeline.

The fake agent is also the reference integration: it only uses the public HTTP API, the way a real agent should.
"""
from __future__ import annotations

import json
import logging
import random
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

import httpx

log = logging.getLogger("swipecut.demo")

STORIES = [
    ("The Lighthouse Keeper's Last Letter",
     "Every night for forty years, Elias lit the lamp and wrote a letter he never sent. When the coast guard "
     "finally automated the lighthouse, they found 14,600 envelopes stacked in the lamp room — all addressed to "
     "the same woman, all starting with the same line: 'The sea was calm tonight, and I thought of you.' "
     "The last one was different. It just said: 'I'm coming home.' Nobody knew where home was. Then a woman "
     "of ninety walked up the cliff path, holding a single envelope of her own."),
    ("The Vending Machine That Gave Advice",
     "Floor 3's vending machine stopped dispensing snacks and started printing receipts with advice. "
     "'Call your mother.' 'Ask for the raise.' 'He's not coming back, eat the cookie.' IT said it was a "
     "firmware bug. Then Dana got one that read: 'Don't take the elevator at 5:42.' She took the stairs. "
     "At 5:42, the lights in the elevator shaft went out — and the machine printed one more receipt: "
     "'You're welcome. Now restock me.'"),
    ("Two Minutes Late",
     "Maya missed her train by two minutes and cursed the whole platform. The next one was empty except for "
     "an old man reading her favourite book — the out-of-print one nobody had heard of. He looked up and said, "
     "'Chapter twelve is where it gets good.' She'd never told anyone that. He got off at a station that "
     "wasn't on the map. The book was left on the seat, with her name written inside the cover, in her own "
     "handwriting, dated thirty years from now."),
    ("The Dog Who Waited at Gate 14",
     "For three months a golden retriever sat at Gate 14 of a small airport, every day at 4 p.m., watching "
     "the arrivals door. Staff fed him, named him Captain, and tried to find his owner. Nothing. Then one "
     "rainy Tuesday a pilot walked out of the door, dropped her bag, and fell to her knees. Captain didn't run. "
     "He walked to her slowly, like he'd always known she'd be on time — just not today's schedule."),
    ("Rent Is Due on Mars",
     "The first landlord on Mars charged rent in oxygen. Leo paid on time for two years, until the day the "
     "bill doubled. 'Market rates,' the landlord said. So Leo planted a single tomato plant in his window. "
     "Then ten. Then a hundred. Six months later, every tenant in the dome breathed for free, the landlord "
     "was asking Leo for a discount — and Mars had its first tenants' union, founded in a greenhouse."),
    ("The Grandma Who Hacked the Bank",
     "Everyone thought Grandma Rose spent her afternoons playing solitaire. In reality she was emailing the "
     "scammers who kept calling her — and wasting their time with a fake bank account she'd built herself. "
     "Three years, 412 scammers, zero euros lost. When the police finally traced a fraud ring, the lead "
     "detective found a 200-page dossier on his desk, signed: 'You're welcome, dear. — Rose, 84.'"),
    ("Silent Floor",
     "The library's fourth floor was so quiet you could hear people think. Literally. Sam found out when he "
     "sat down and heard the girl across the table worrying about her exam — question seven, the one on "
     "photosynthesis. He wrote the answer on a sticky note and slid it over. She read it, smiled, and thought "
     "back, loud and clear: 'I know. I was testing whether you could hear me too.'"),
    ("The Last Customer",
     "On the night the old diner closed for good, one customer stayed past midnight, ordering coffee after "
     "coffee. The owner, too tired to argue, sat with him. They talked until sunrise — about the war, the "
     "recipes, the wife who'd built the place. When the man finally left, he paid with a photo: the owner's "
     "wife, young, behind this same counter, and a stranger at her side who hadn't aged a single day."),
]

HASHTAGS = ["#storytime", "#shortstory", "#fyp", "#plottwist", "#storytelling", "#booktok", "#wholesome",
            "#scifi", "#mystery", "#mustwatch"]
COLORS = ["0x1d3557", "0x3a0ca3", "0x7f1d1d", "0x14532d", "0x4a044e", "0x0c4a6e", "0x713f12", "0x1e293b"]
STAGES = ["script", "voice", "visuals", "edit", "render"]


def _font() -> str | None:
    for f in ("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf", "/usr/share/fonts/TTF/DejaVuSans-Bold.ttf",
              "/System/Library/Fonts/Supplemental/Arial Bold.ttf"):
        if Path(f).exists():
            return f
    return None


def make_video(dest: Path, title: str, seconds: float, color: str) -> Path:
    """Render a vertical placeholder video with ffmpeg (title + running timer)."""
    exe = shutil.which("ffmpeg")
    if not exe:
        raise SystemExit("the demo needs ffmpeg on PATH to generate dummy videos")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tfile = Path(tmp) / "t.txt"
        words, lines, line = title.split(), [], ""
        for w in words:
            if len(line) + len(w) > 16:
                lines.append(line.strip()); line = ""
            line += w + " "
        lines.append(line.strip())
        tfile.write_text("\n".join(lines))
        font = _font()
        fontopt = f"fontfile={font}:" if font else ""
        vf = (f"drawtext={fontopt}textfile={tfile}:fontcolor=white:fontsize=46:line_spacing=12:"
              f"x=(w-text_w)/2:y=(h-text_h)/2-80,"
              f"drawtext={fontopt}text='swipecut demo  %{{pts\\:hms}}':fontcolor=white@0.6:fontsize=24:"
              f"x=(w-text_w)/2:y=h-140")
        subprocess.run([exe, "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c={color}:s=540x960:r=24:d={seconds}",
                        "-f", "lavfi", "-i", f"sine=frequency=220:sample_rate=22050:duration={seconds}",
                        "-vf", vf, "-af", "volume=0.05", "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30",
                        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "48k", "-shortest", "-movflags", "+faststart",
                        str(dest)], check=True, timeout=300)
    return dest


class Client:
    def __init__(self, url: str, key: str):
        self.http = httpx.Client(base_url=url.rstrip("/") + "/api/v1", headers={"Authorization": f"Bearer {key}"},
                                 timeout=60)

    def call(self, method: str, path: str, **kw):
        r = self.http.request(method, path, **kw)
        if r.status_code >= 400:
            raise RuntimeError(f"{method} {path} -> {r.status_code} {r.text}")
        return r.json()


def _caption(title: str, rnd: random.Random) -> tuple[str, list[str]]:
    desc = f"{title} — wait for the ending 👀 Part 1 of the story, follow for more."
    return desc, ["#storytime", "#shortstory", "#fyp"] + rnd.sample(HASHTAGS[3:], 3)


def seed(api: Client, work: Path) -> None:
    """Fill an empty engine with a realistic mix of states."""
    if api.call("GET", "/items", params={"limit": 1}):
        log.info("engine already has content, skipping seed")
        return
    rnd = random.Random(7)
    log.info("seeding dummy content…")
    pool = list(STORIES)
    # five stories waiting for review
    for title, body in pool[:5]:
        api.call("POST", "/stories", json={"title": title, "body": body, "external_id": f"demo-{title[:12]}"})
    # three videos waiting for review (no linked story: approvals only happen in the UI)
    for idx, (title, _body) in enumerate(pool[5:8]):
        secs = 45 if idx == 1 else 66
        mp4 = make_video(work / f"seed-{idx}.mp4", title, secs, COLORS[(idx + 3) % len(COLORS)])
        desc, tags = _caption(title, rnd)
        api.call("POST", "/videos", json={"media_path": str(mp4), "title": title, "description": desc,
                                          "hashtags": tags})
    # two jobs in preparation
    j1 = api.call("POST", "/jobs", json={"title": "The Midnight Bakery", "stages": STAGES})
    api.call("PATCH", f"/jobs/{j1['id']}", json={"stage": "visuals", "progress": 55, "message": "generating scene 4/7"})
    j2 = api.call("POST", "/jobs", json={"title": "Seven Doors, One Key", "stages": STAGES})
    api.call("PATCH", f"/jobs/{j2['id']}", json={"stage": "voice", "progress": 20})
    # one issue reported by the pipeline
    api.call("POST", "/issues", json={"title": "TTS provider timed out on 'Seven Doors, One Key'",
                                      "detail": "Voice generation failed twice (HTTP 504). Job paused at stage "
                                                "'voice'. Fix in chat: retry, or switch voice provider."})
    log.info("seed done")


class FakeAgent:
    """Reacts to decisions the way a real pipeline agent would, with fake delays."""

    def __init__(self, api: Client, work: Path):
        self.api, self.work, self.rnd = api, work, random.Random()
        self.tasks: list[tuple[float, callable]] = []
        self.jobs: dict[str, dict] = {}  # job id -> state
        self.rejected = work / "rejected-bin"
        self.rejected.mkdir(parents=True, exist_ok=True)
        self.extra = 0

    def later(self, delay: float, fn) -> None:
        self.tasks.append((time.time() + delay, fn))

    def handle(self, ev: dict) -> None:
        t, p = ev["type"], ev["payload"]
        log.info("event #%s %s %s", ev["seq"], t, p.get("title"))
        if t == "story.approved":
            self.start_job(p, revises=None)
        elif t == "story.changes_requested":
            self.later(6, lambda: self.api.call("POST", "/stories", json={
                "title": p["title"], "revises": p["id"],
                "body": self.api.call("GET", f"/items/{p['id']}")["body"] +
                f"\n\n[v{p['version'] + 1} — rewritten following your note: “{p['note']}”]"}))
        elif t == "video.changes_requested":
            self.start_job(p, revises=p["id"], fast=True)
        elif t in ("story.rejected", "video.rejected"):
            (self.rejected / f"{p['id']}.json").write_text(json.dumps(p, indent=2))
            log.info("moved %s to the rejected bin", p["id"])
        elif t == "story.decision_undone" and p["undone_action"] == "approved":
            for jid, st in list(self.jobs.items()):
                if st["story_id"] == p["id"]:
                    self.api.call("PATCH", f"/jobs/{jid}", json={"status": "cancelled", "message": "approval undone"})
                    self.jobs.pop(jid)
        elif t == "story.decision_undone" and p["undone_action"] == "rejected":
            (self.rejected / f"{p['id']}.json").unlink(missing_ok=True)

    def start_job(self, p: dict, revises: str | None, fast: bool = False) -> None:
        story_id = p["id"] if p["kind"] == "story" else p.get("story_id")
        body = {"title": p["title"] + (" (revision)" if revises else ""), "stages": STAGES}
        if story_id:
            body["story_id"] = story_id
        job = self.api.call("POST", "/jobs", json=body)
        self.jobs[job["id"]] = {"story_id": story_id, "title": p["title"], "step": 0, "revises": revises,
                                "note": p.get("note"), "speed": 2 if fast else 1}
        self.later(3, lambda: self.tick(job["id"]))

    def tick(self, jid: str) -> None:
        st = self.jobs.get(jid)
        if not st:
            return
        st["step"] += st["speed"]
        progress = min(100, st["step"] * 10)
        stage = STAGES[min(len(STAGES) - 1, int(progress / (100 / len(STAGES))))]
        if progress < 100:
            self.api.call("PATCH", f"/jobs/{jid}", json={"stage": stage, "progress": progress})
            self.later(self.rnd.uniform(3, 6), lambda: self.tick(jid))
            return
        self.api.call("PATCH", f"/jobs/{jid}", json={"stage": "render", "progress": 99, "message": "uploading"})
        secs = 66 if self.rnd.random() > 0.25 else 48
        mp4 = make_video(self.work / f"{jid}.mp4", st["title"], secs, self.rnd.choice(COLORS))
        desc, tags = _caption(st["title"], self.rnd)
        if st["note"]:
            desc += f" (edited: {st['note']})"
        self.api.call("POST", "/videos", json={"media_path": str(mp4), "description": desc, "hashtags": tags,
                                               "story_id": st["story_id"], "job_id": jid, "revises": st["revises"],
                                               "title": st["title"]})
        self.jobs.pop(jid, None)

    def refill(self) -> None:
        pending = self.api.call("GET", "/items", params={"kind": "story", "status": "pending"})
        if len(pending) < 2:
            self.extra += 1
            title, body = self.rnd.choice(STORIES)
            self.api.call("POST", "/stories", json={"title": f"{title} — take {self.extra + 1}", "body": body})

    def run(self) -> None:
        log.info("fake agent running (Ctrl+C to stop)")
        last_refill = 0.0
        while True:
            try:
                batch = self.api.call("GET", "/events")
                for ev in batch["events"]:
                    try:
                        self.handle(ev)
                    except Exception as exc:  # noqa: BLE001
                        log.exception("handler failed")
                        self.api.call("POST", "/issues", json={"title": f"Fake agent failed on {ev['type']}",
                                                               "detail": repr(exc), "item_id": ev["item_id"]})
                    self.api.call("POST", "/events/ack", json={"seq": ev["seq"]})
                now = time.time()
                due = [t for t in self.tasks if t[0] <= now]
                self.tasks = [t for t in self.tasks if t[0] > now]
                for _, fn in due:
                    try:
                        fn()
                    except Exception:  # noqa: BLE001
                        log.exception("task failed")
                if now - last_refill > 60:
                    last_refill = now
                    self.refill()
            except httpx.HTTPError as exc:
                log.warning("engine unreachable: %s", exc)
            time.sleep(2)


def run(url: str, key: str, data_dir: Path, seed_only: bool = False) -> None:
    work = Path(data_dir) / "demo-agent"
    work.mkdir(parents=True, exist_ok=True)
    api = Client(url, key)
    seed(api, work)
    if not seed_only:
        try:
            FakeAgent(api, work).run()
        except KeyboardInterrupt:
            pass
