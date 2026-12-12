"""MCP tools — the same operations as the HTTP agent API, for agents that speak MCP."""
from __future__ import annotations

from typing import Any

from mcp.server.mcpserver import MCPServer

from .engine import Engine

INSTRUCTIONS = """swipecut is the human review layer of a story → video pipeline.
Loop: submit_story → wait for events → on story.approved make the video (create_job, update_job as you go,
then submit_video with story_id and job_id) → on video.approved the file is already copied to the validated folder.
On *.rejected move your copy to your rejected bin. On *.changes_requested apply payload.note and resubmit with
revises=<id>. On *.decision_undone, undo whatever you started for that item (cancel the job, restore from the
rejected bin...). Call get_events regularly, process them in seq order, then ack_events with the last seq.
Report anything that breaks with report_issue; the human fixes issues with you in chat, then call resolve_issue."""


def build_mcp(engine: Engine) -> MCPServer:
    mcp = MCPServer("swipecut", instructions=INSTRUCTIONS)

    @mcp.tool()
    def submit_story(title: str, body: str, external_id: str | None = None, revises: str | None = None,
                     meta: dict[str, Any] | None = None) -> dict:
        """Send a story to the human for review. Use revises=<story id> when it answers a change request."""
        return engine.submit_story(title, body, external_id, revises, meta)

    @mcp.tool()
    def submit_video(media_path: str, description: str, hashtags: list[str], story_id: str | None = None,
                     job_id: str | None = None, revises: str | None = None, title: str | None = None,
                     external_id: str | None = None, meta: dict[str, Any] | None = None) -> dict:
        """Send a finished video for review. media_path is an absolute path on the engine's machine.
        Pass story_id (the approved story) and job_id (to close the preparation job)."""
        return engine.submit_video(media_path, description, hashtags, story_id, revises, job_id, title,
                                   external_id, None, meta)

    @mcp.tool()
    def create_job(story_id: str | None = None, title: str | None = None, stages: list[str] | None = None) -> dict:
        """Show a video as 'in preparation'. stages: ordered stage names, e.g. ['script','voice','visuals','edit']."""
        return engine.create_job(title, story_id, stages)

    @mcp.tool()
    def update_job(job_id: str, stage: str | None = None, progress: float | None = None, message: str | None = None,
                   status: str | None = None) -> dict:
        """Report progress (0-100), the current stage, or status failed/cancelled. A failed job opens an issue."""
        return engine.update_job(job_id, stage, progress, message, status)

    @mcp.tool()
    def get_events(after: int | None = None, limit: int = 50) -> dict:
        """Decisions and other events since your last ack (or since `after`). Process in seq order."""
        return engine.list_events(after, limit)

    @mcp.tool()
    def ack_events(seq: int) -> dict:
        """Mark every event up to and including seq as processed."""
        return engine.ack_events(seq)

    @mcp.tool()
    def list_items(kind: str | None = None, status: str | None = None, limit: int = 50) -> list[dict]:
        """List stories/videos. kind: story|video. status: pending|approved|rejected|changes_requested|superseded|posted."""
        return engine.list_items(kind, status, limit)

    @mcp.tool()
    def get_item(item_id: str) -> dict:
        """One story or video with its status and the human's last note."""
        return engine.get_item(item_id)

    @mcp.tool()
    def report_issue(title: str, detail: str = "", item_id: str | None = None) -> dict:
        """Report a pipeline problem so it shows in the app's Issues tab."""
        return engine.open_issue("agent", title, detail, item_id)

    @mcp.tool()
    def list_issues(status: str | None = "open") -> list[dict]:
        """Open issues (engine- or agent-reported). status: open|resolved|None for all."""
        return engine.list_issues(status)

    @mcp.tool()
    def resolve_issue(issue_id: str, resolution: str) -> dict:
        """Close an issue once it is fixed, saying what was done."""
        return engine.resolve_issue(issue_id, resolution)

    return mcp
