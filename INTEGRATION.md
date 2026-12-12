# Integrating swipecut into a pipeline — instructions for the AI agent

You are the agent that runs a story → video pipeline. A human reviews your output in **swipecut**:
they swipe stories and videos to approve or reject them, or send them back with change notes.
Your job is to plug the pipeline into swipecut so that **nothing moves forward without a swipe**.
Follow the steps in order. You are done when `swipecut selftest` prints `ALL PASS` **and** the
checklist at the end is true.

## 0. Facts you need

| What | Where |
|---|---|
| Engine URL | `http://127.0.0.1:8770` by default (`SWIPECUT_HOST` / `SWIPECUT_PORT` in swipecut's `.env`) |
| API key | `SWIPECUT_API_KEY` in swipecut's `.env`. Send it as `Authorization: Bearer <key>`. Never print it or commit it. |
| API reference | `GET <url>/docs` (Swagger UI) or `GET <url>/openapi.json` |
| MCP endpoint | `<url>/mcp` (streamable HTTP, same bearer key). Optional — HTTP is enough. |
| Reference client | `swipecut/demo.py` (`FakeAgent`) — a complete, working integration that only uses the public API. Copy from it. |

The engine runs on the same machine as the pipeline, so video files are passed **by path**, not uploaded.
(If the pipeline runs elsewhere, upload with `POST /api/v1/media` first and use the returned `media_path`.)

## 1. The lifecycle

```
pipeline writes story ──► POST /stories ──► human swipes
                                              ├─ story.approved          → make the video (step 3)
                                              ├─ story.rejected          → move story to YOUR rejected bin
                                              ├─ story.changes_requested → rewrite with payload.note, POST /stories {revises}
                                              └─ story.decision_undone   → undo what you started for it
video job starts ──► POST /jobs, PATCH /jobs/{id} as it progresses
video rendered  ──► POST /videos {story_id, job_id} ──► human swipes
                                              ├─ video.approved          → nothing to do: swipecut copied it to the validated folder
                                              ├─ video.rejected          → move video to YOUR rejected bin
                                              ├─ video.changes_requested → re-edit with payload.note, POST /videos {revises}
                                              └─ video.decision_undone   → undo what you did for it
```

Decisions reach you a few seconds late on purpose (the human's undo window, `SWIPECUT_UNDO_GRACE_SECONDS`).
If the human rewinds after that window, you get a `*.decision_undone` event with `payload.undone_action`.

## 2. Send stories

Find the place where the pipeline currently finishes a story (and, today, probably continues straight to video).
Replace "continue to video" with:

```python
import httpx
SC = httpx.Client(base_url="http://127.0.0.1:8770/api/v1",
                  headers={"Authorization": f"Bearer {SWIPECUT_API_KEY}"}, timeout=60)

story = SC.post("/stories", json={
    "title": "The Lighthouse Keeper's Last Letter",
    "body": full_story_text,
    "external_id": "your-own-id-123",      # optional: your id, echoed back in every event
    "meta": {"series": "lighthouse"},        # optional: anything you want echoed back
}).raise_for_status().json()
# store story["id"] next to your own record — every event refers to it
```

The pipeline must **stop here** and wait for an event. Do not generate the video before `story.approved`.

## 3. Listen for decisions

Pick **one**:

**A. Polling (simplest, works everywhere).** Every few seconds:

```python
batch = SC.get("/events").json()            # events after your last ack, oldest first
for ev in batch["events"]:
    handle(ev)                              # see the table in step 1
    SC.post("/events/ack", json={"seq": ev["seq"]})   # ack only after handling succeeded
```

Unacked events are returned again, so a crash never loses a decision. Handle each event idempotently.

**B. Webhook.** Set `SWIPECUT_WEBHOOK_URL=http://127.0.0.1:<port>/swipecut` in swipecut's `.env` and restart it.
Every event is POSTed as JSON (same shape as in `/events`), in order, with header
`X-Swipecut-Signature: sha256=<hex HMAC-SHA256 of the raw body with SWIPECUT_WEBHOOK_SECRET>`.
Return 2xx once handled. Failed deliveries are retried; after 3 failures an issue appears in the app.
Events stay readable through `/events` either way.

Event shape:

```json
{"seq": 42, "type": "story.changes_requested", "item_id": "st_1a2b3c4d", "created_at": 1765580000.0,
 "payload": {"id": "st_1a2b3c4d", "kind": "story", "external_id": "your-own-id-123", "version": 1,
             "title": "...", "note": "Stronger hook. Make the ending sadder", "body": "..."}}
```

## 4. Report video preparation

When `story.approved` arrives and you start making the video:

```python
job = SC.post("/jobs", json={"story_id": story_id,
                             "stages": ["script", "voice", "visuals", "edit", "render"]}).json()
SC.patch(f"/jobs/{job['id']}", json={"stage": "voice", "progress": 30})          # as often as useful
SC.patch(f"/jobs/{job['id']}", json={"status": "failed", "message": "TTS 504"})  # on failure → opens an issue
```

Use the pipeline's real stage names. A job without an update for `SWIPECUT_JOB_STALE_MINUTES` (default 30)
is flagged as stalled.

## 5. Send videos

```python
video = SC.post("/videos", json={
    "media_path": "/absolute/path/to/final.mp4",
    "description": "Caption text for the post",
    "hashtags": ["storytime", "#fyp"],       # with or without '#'
    "story_id": story_id,                    # the approved story
    "job_id": job["id"],                     # closes the preparation job
}).raise_for_status().json()
```

swipecut keeps its own copy (hard link when possible), so you may delete or move your file afterwards.
Videos under `SWIPECUT_MIN_VIDEO_SECONDS` (61 s by default — TikTok Creator Rewards only pays for videos
over one minute) are flagged "short" in the app but still reviewable.

## 6. Revisions

On `*.changes_requested`, apply `payload.note`, then submit the new version with `revises` = the old id:

```python
SC.post("/stories", json={"title": t, "body": new_text, "revises": ev["item_id"]})
SC.post("/videos",  json={"media_path": p, "description": d, "hashtags": h, "revises": ev["item_id"]})
```

The app shows it as v2 with the human's note. For a video revision, open a job first (step 4) so the
human sees it being re-made.

## 7. Rejected bin

swipecut does not delete anything you own. On `*.rejected`, move the item's files/record into the pipeline's
rejected bin (create one if the pipeline has none, e.g. `rejected/<swipecut id>/` with the payload as JSON).
On `*.decision_undone` with `undone_action == "rejected"`, move it back.

## 8. Problems

Anything the pipeline cannot handle goes to the app's Issues tab:

```python
SC.post("/issues", json={"title": "Render crashed on story X", "detail": traceback_text, "item_id": story_id})
```

Do not retry forever. The human will paste the issue into the chat with you; once fixed, close it:
`POST /issues/{id}/resolve {"resolution": "what you did"}`. Check `GET /issues` when a chat starts.

## 9. Verify

Run, from the swipecut folder:

```bash
.venv/bin/swipecut selftest
```

It exercises the whole contract with hidden test items (never visible in the app, deleted afterwards).
Fix whatever fails and run it again until it prints `ALL PASS`. Then do one real round trip: let the
pipeline send one story, ask the human to approve it in the app, and confirm the video arrives in the Videos tab.

## Checklist

- [ ] Stories are submitted and the pipeline waits for `story.approved` before making a video.
- [ ] Events are handled in `seq` order and acked (or the webhook returns 2xx) only after handling.
- [ ] Change requests produce a new version with `revises`, using `payload.note`.
- [ ] Rejected items go to the pipeline's rejected bin; `decision_undone` reverses what was done.
- [ ] Video jobs report progress with the pipeline's real stages; failures call `status: failed`.
- [ ] Videos are submitted with `story_id` and `job_id`.
- [ ] Unhandled errors become issues; you call `resolve_issue` after fixing one.
- [ ] `swipecut selftest` prints `ALL PASS`.
- [ ] The API key lives only in config files, never in code or chat.
