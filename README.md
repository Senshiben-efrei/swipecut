# swipecut

A swipe-to-approve layer for AI content pipelines. Your AI writes short stories and turns approved ones into
videos; swipecut puts a human decision in front of every step, from a phone or a desktop browser:

- **Stories**: swipe right to approve, left to reject, ✎ to send it back with notes (chips + free text). Rewind any swipe.
- **Videos**: same, with the video, its description and hashtags. Videos under 61 s are flagged (TikTok Creator Rewards threshold).
- **In prep**: videos the AI is making, with their stages and progress.
- **Validated**: approved videos, ready to post by hand: download, copy the caption, mark as posted.
  They are also copied to a folder (`data/validated/<date>_<title>_<id>/` with `video.mp4`, `caption.txt`, `info.json`).
- **Issues**: anything that broke (failed job, stalled render, webhook down…), with a "copy for chat" button.

Decisions go back to the AI as events (polling or webhook, plus MCP tools). A 10-second undo window means a
quick rewind never reaches the AI at all.

swipecut does **not** post to TikTok or YouTube: TikTok's API only allows private posts for unaudited personal apps.

## Install (no Docker)

Needs Python ≥ 3.11 and ffmpeg/ffprobe (for durations and thumbnails; optional but recommended).

```bash
git clone <this repo> swipecut && cd swipecut
python3 -m venv .venv && .venv/bin/pip install -e .
.venv/bin/swipecut init --host 127.0.0.1 --port 8770   # writes .env (mode 600) and prints the password + API key
.venv/bin/swipecut serve
```

Open `http://127.0.0.1:8770`. To reach it from a phone, put it behind Tailscale (`--host <tailscale ip>`, or
`tailscale serve 8770`) or a Cloudflare tunnel pointing at `http://127.0.0.1:8770`. Set `SWIPECUT_PUBLIC_URL`
to the https URL when behind a tunnel (secure cookie). On a phone, "Add to Home Screen" installs it as an app.

Run it as a service: see `deploy/swipecut.service`.

## Try it without a pipeline

```bash
.venv/bin/swipecut demo
```

Fills the engine with dummy stories, videos (generated with ffmpeg), jobs and an issue, then runs a fake
pipeline agent that reacts to your swipes: approved stories turn into videos after ~40 s, change requests come
back as v2, rejected items go to `data/demo-agent/rejected-bin/`. Use a separate `--env` / data dir if you don't
want demo content in your real instance.

## Plug in your pipeline

Give your AI agent [`INTEGRATION.md`](INTEGRATION.md). It describes the contract step by step and ends with
`swipecut selftest`, an end-to-end check the agent runs until it prints `ALL PASS`.

## Settings (`.env`)

| Variable | Default | |
|---|---|---|
| `SWIPECUT_HOST` / `SWIPECUT_PORT` | `127.0.0.1` / `8770` | where the engine listens |
| `SWIPECUT_PASSWORD` | — | web app password |
| `SWIPECUT_API_KEY` | — | bearer key for the agent API and MCP |
| `SWIPECUT_SECRET` | derived | signs the session cookie |
| `SWIPECUT_DATA_DIR` | `./data` | database + media |
| `SWIPECUT_VALIDATED_DIR` | `<data>/validated` | where approved videos are copied |
| `SWIPECUT_UNDO_GRACE_SECONDS` | `10` | delay before a decision reaches the AI |
| `SWIPECUT_MIN_VIDEO_SECONDS` | `61` | videos shorter than this are flagged |
| `SWIPECUT_JOB_STALE_MINUTES` | `30` | a job without updates for this long opens an issue |
| `SWIPECUT_WEBHOOK_URL` / `SWIPECUT_WEBHOOK_SECRET` | — / API key | optional push delivery of events |
| `SWIPECUT_PUBLIC_URL` | `http://host:port` | set to the https URL behind a tunnel |

## Keyboard (desktop)

`→` approve · `←` reject · `↑` or `E` ask for changes · `Z` rewind · `Space` play/pause · `1`–`5` tabs.

## Layout

```
swipecut/engine.py      state machine: items, decisions + undo, jobs, events, issues
swipecut/worker.py      commits decisions after the undo window, webhooks, stalled-job check
swipecut/app.py         HTTP: /api/v1 (agent), /mcp, /ui (web app API), /media
swipecut/mcp_server.py  MCP tools
swipecut/web/           the web app (plain HTML/CSS/JS, no build step)
swipecut/selftest.py    integration check
swipecut/demo.py        dummy content + fake agent (reference integration)
docs/SPEC.md            behaviour spec
```

MIT licence.
