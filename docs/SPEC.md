# swipecut — behaviour spec (v0.1)

## Scope
The human decision layer between an AI story/video pipeline and manual posting. Out of scope: posting to
platforms, scheduling, analytics, editing content in the app (every change goes through the AI).

## Items
Two kinds, `story` and `video`. Each has a `version`; a revision is a new item with `revises` = previous id,
and the previous item becomes `superseded`. A video may link to its `story_id`.

Statuses: `pending` → `approved` | `rejected` | `changes_requested`; `superseded` (replaced by a revision);
video only: `approved` ⇄ `posted`.

## Decisions and undo
- A swipe changes the item's status immediately and records a decision with `commit_at = now + grace`.
- The worker commits due decisions: emits `<kind>.<status>` and, for an approved video, copies it to the
  validated folder.
- Rewind (per kind: stories and videos have separate stacks) undoes the latest not-yet-undone decision:
  - before commit: silently restores `pending`, the AI never hears about it;
  - after commit: restores `pending`, deletes the validated copy, emits `<kind>.decision_undone`
    with `undone_action`;
  - refused if the item changed since (a revision was submitted, or it was marked posted).
- Repeated rewinds walk further back.

## Events
Append-only, ordered by `seq`. Types: `story.approved|rejected|changes_requested|decision_undone`,
`video.approved|rejected|changes_requested|decision_undone|posted|unposted`, `issue.opened`.
Delivered by polling (`GET /events`, server-side cursor advanced by `POST /events/ack`) and/or webhook
(ordered, HMAC-signed, retried with backoff, stops at the first failure to keep order).

## Jobs ("in preparation")
Created and updated by the agent: title, optional story, ordered stages, current stage, progress, message,
status `running|done|failed|cancelled`. Submitting a video with `job_id` (or for a story with a running job)
closes it. `failed` opens an issue. No update for `JOB_STALE_MINUTES` opens a "stalled" issue.

## Issues
Opened by the engine (export failure, webhook failing, stalled job, worker error) or by the agent.
Deduplicated by fingerprint (occurrence counter). Closed by the agent with a resolution after a manual fix in
chat. Nothing retries itself beyond webhook delivery.

## Validated folder
`<VALIDATED_DIR>/<YYYY-MM-DD>_<slug>_<video id>/` containing `video.<ext>`, `caption.txt` (description +
hashtags) and `info.json`. "Mark posted" moves it to `<VALIDATED_DIR>/posted/`, so the folder's top level is
always the to-post list.

## Security
Single user. Web app: password → signed session cookie (30 days). Agent API and MCP: bearer API key.
Test items (`test: true`) are hidden from the UI, decidable through `/_test/decide`, removed by `/_test/cleanup`.
Listen on localhost or a Tailscale address; for public exposure use a tunnel with https.
