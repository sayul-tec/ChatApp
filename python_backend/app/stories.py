"""Interactive Story Moments: branching, CSS-styled story experiences.

Published stories are immutable snapshots.  Each user gets one persisted run
per story, so branching progress survives reloads and logins.  A run can end
at a terminal step (a step with no choices) or immediately when a choice
points at ``__end__``.  Completing a run can award one existing badge once.
"""
from datetime import datetime, timezone
import json

from . import models, serializers
from .html_safety import sanitize_css, sanitize_html

# Additive protocol message types. Older clients ignore unknown types.
STORY_SHOW = 832
STORY_STOP = 833

STORY_END = "__end__"
MAX_STEPS = 30
MAX_CHOICES = 4
DEFAULT_STORY_HTML = """
<div class="cutscene-stage story-stage">
  <section class="cutscene-card story-card">
    <div class="cutscene-kicker">STORY MOMENT</div>
    <h1 class="cutscene-title">{{title}}</h1>
    <div class="cutscene-body">{{message}}</div>
  </section>
</div>
""".strip()


class StoryActionError(Exception):
    """A user-facing error raised by story transition helpers."""

    def __init__(self, detail: str, status_code: int = 400):
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _json_list(raw) -> list:
    try:
        value = json.loads(raw or "[]")
    except (TypeError, ValueError):
        return []
    return value if isinstance(value, list) else []


def _json_dict(raw) -> dict:
    try:
        value = json.loads(raw or "{}")
    except (TypeError, ValueError):
        return {}
    return value if isinstance(value, dict) else {}


def parse_target_ids(story: models.Story) -> list[str]:
    values = _json_list(story.target_user_ids)
    return list(dict.fromkeys(str(value) for value in values if str(value)))


def story_target_ids(db, story: models.Story) -> list[str]:
    """Active, non-bot accounts that can receive this story."""
    if story.audience != "users":
        rows = db.query(models.User.id).filter(
            models.User.is_bot.isnot(True),
            models.User.deactivated.isnot(True),
        ).all()
        return [row[0] for row in rows]
    wanted = set(parse_target_ids(story))
    if not wanted:
        return []
    rows = db.query(models.User.id).filter(
        models.User.id.in_(wanted),
        models.User.is_bot.isnot(True),
        models.User.deactivated.isnot(True),
    ).all()
    return [row[0] for row in rows]


def story_targets_user(story: models.Story, user_id: str) -> bool:
    if story.audience != "users":
        return True
    return user_id in set(parse_target_ids(story))


def steps_for_story(db, story_id: str) -> list[models.StoryStep]:
    return db.query(models.StoryStep).filter(
        models.StoryStep.story_id == story_id,
    ).order_by(models.StoryStep.position.asc(), models.StoryStep.created_at.asc()).all()


def step_choices(step: models.StoryStep) -> list[dict]:
    """Return normalized, usable choices for a step."""
    out: list[dict] = []
    for index, raw in enumerate(_json_list(step.choices)):
        if not isinstance(raw, dict):
            continue
        label = str(raw.get("label") or "").strip()
        if not label:
            continue
        choice_id = str(raw.get("id") or "").strip() or f"choice-{index + 1}"
        next_step_id = str(raw.get("next_step_id") or STORY_END).strip() or STORY_END
        out.append({
            "id": choice_id,
            "label": label,
            "next_step_id": next_step_id,
        })
    return out


def step_to_payload(step: models.StoryStep, *, hide_choices: bool = False) -> dict:
    choices = [] if hide_choices else [
        {"id": choice["id"], "label": choice["label"]}
        for choice in step_choices(step)
    ]
    return {
        "id": step.id,
        "name": step.name or "",
        "title": step.title or "",
        "message": step.message or "",
        "html": sanitize_html(step.html or ""),
        "css": sanitize_css(step.css or ""),
        "template_name": step.template_name or "",
        "choices": choices,
        "terminal": len(choices) == 0,
    }


def step_to_admin_dict(step: models.StoryStep) -> dict:
    return {
        "id": step.id,
        "position": int(step.position or 0),
        "name": step.name or "",
        "title": step.title or "",
        "message": step.message or "",
        "html": sanitize_html(step.html or ""),
        "css": sanitize_css(step.css or ""),
        "template_id": step.template_id or "",
        "template_name": step.template_name or "",
        "choices": step_choices(step),
    }


def story_meta(story: models.Story) -> dict:
    return {
        "id": story.id,
        "title": story.title or "",
        "description": story.description or "",
    }


def story_reward_summary(run: models.StoryRun) -> dict:
    return _json_dict(run.reward_summary)


def run_to_dict(run: models.StoryRun) -> dict:
    visited = _json_list(run.visited_steps)
    return {
        "id": run.id,
        "story_id": run.story_id,
        "status": run.status or "in_progress",
        "current_step_id": run.current_step_id or "",
        "visited": [str(value) for value in visited],
        "visited_count": len(visited),
        "started_at": serializers.to_iso(run.started_at),
        "updated_at": serializers.to_iso(run.updated_at),
        "completed_at": serializers.to_iso(run.completed_at),
        "dismissed_at": serializers.to_iso(run.dismissed_at),
    }


def _action_result(story: models.Story, run: models.StoryRun, step: models.StoryStep,
                   *, completed: bool, hide_choices: bool = False,
                   new_badge: bool = False, resumed: bool = False) -> dict:
    return {
        "story": story_meta(story),
        "step": step_to_payload(step, hide_choices=hide_choices),
        "run": run_to_dict(run),
        "completed": bool(completed),
        "rewards": story_reward_summary(run) if completed else None,
        "new_badge": bool(new_badge),
        "resumed": bool(resumed),
    }


def _find_step(steps: list[models.StoryStep], step_id: str) -> models.StoryStep | None:
    for step in steps:
        if step.id == step_id:
            return step
    return None


def _run_for(db, story_id: str, user_id: str) -> models.StoryRun | None:
    return db.query(models.StoryRun).filter(
        models.StoryRun.story_id == story_id,
        models.StoryRun.user_id == user_id,
    ).first()


def grant_completion_reward(db, story: models.Story, user_id: str) -> tuple[dict, bool]:
    """Build the reward snapshot and grant the configured badge once.

    Returns ``(summary, new_badge)``.  The caller is responsible for committing
    the session; the run row itself is the idempotency barrier because a
    completed run never re-enters this function from user actions.
    """
    summary: dict = {
        "badge": None,
        "text": story.reward_text or "",
        "link_label": story.reward_link_label or "",
        "link_url": story.reward_link_url or "",
    }
    new_badge = False
    if story.reward_badge_id:
        badge = db.query(models.Badge).filter(
            models.Badge.id == story.reward_badge_id).first()
        if badge:
            existing = db.query(models.UserBadge).filter(
                models.UserBadge.user_id == user_id,
                models.UserBadge.badge_id == badge.id,
            ).first()
            if not existing:
                db.add(models.UserBadge(
                    user_id=user_id,
                    badge_id=badge.id,
                    source="story",
                    granted_by=story.id[:32],
                ))
                # Granting again deliberately clears a prior admin revocation.
                db.query(models.BadgeExclusion).filter(
                    models.BadgeExclusion.user_id == user_id,
                    models.BadgeExclusion.badge_id == badge.id,
                ).delete(synchronize_session=False)
                new_badge = True
            summary["badge"] = {
                "id": badge.id,
                "name": badge.name,
                "description": badge.description or "",
                "color": badge.color or "#00e0ff",
                "rarity": badge.rarity or "common",
            }
    return summary, new_badge


def pending_payload_for(db, story: models.Story,
                        run: models.StoryRun | None) -> dict | None:
    """The payload used for both login pending lists and live WS delivery."""
    steps = steps_for_story(db, story.id)
    if not steps:
        return None
    if run and run.status == "in_progress":
        step = _find_step(steps, run.current_step_id or "") or steps[0]
        return {
            "story": story_meta(story),
            "step": step_to_payload(step),
            "resume": True,
        }
    if run and run.status in ("completed", "dismissed"):
        return None
    first = steps[0]
    return {
        "story": story_meta(story),
        "step": step_to_payload(first),
        "resume": False,
    }


def pending_for_user(db, user_id: str) -> list[dict]:
    stories = db.query(models.Story).filter(
        models.Story.status == "published",
    ).order_by(models.Story.published_at.asc(), models.Story.created_at.asc()).all()
    out: list[dict] = []
    for story in stories:
        if not story_targets_user(story, user_id):
            continue
        run = _run_for(db, story.id, user_id)
        payload = pending_payload_for(db, story, run)
        if payload is not None:
            out.append(payload)
    return out


def start_story(db, story: models.Story, user: models.User) -> dict:
    steps = steps_for_story(db, story.id)
    if not steps:
        raise StoryActionError("This story has no steps yet", 404)
    now = utcnow_naive()
    first = steps[0]
    run = _run_for(db, story.id, user.id)
    if run:
        if run.status == "completed":
            step = _find_step(steps, run.current_step_id or "") or first
            return _action_result(story, run, step, completed=True,
                                  hide_choices=True, resumed=True)
        if run.status == "dismissed":
            raise StoryActionError("You already dismissed this story", 409)
        step = _find_step(steps, run.current_step_id or "") or first
        if run.current_step_id != step.id:
            run.current_step_id = step.id
            run.updated_at = now
            db.commit()
        if not step_choices(step):
            # Recover gracefully from a run left on a terminal step.
            run.status = "completed"
            run.completed_at = run.completed_at or now
            run.updated_at = now
            summary, new_badge = grant_completion_reward(db, story, user.id)
            if not story_reward_summary(run):
                run.reward_summary = json.dumps(summary)
            db.commit()
            db.refresh(run)
            return _action_result(story, run, step, completed=True,
                                  hide_choices=True, new_badge=new_badge, resumed=True)
        return _action_result(story, run, step, completed=False, resumed=True)

    run = models.StoryRun(
        story_id=story.id,
        user_id=user.id,
        status="in_progress",
        current_step_id=first.id,
        visited_steps=json.dumps([first.id]),
        choices="[]",
        reward_summary="{}",
        started_at=now,
        updated_at=now,
    )
    terminal = not step_choices(first)
    if terminal:
        run.status = "completed"
        run.completed_at = now
        run.reward_summary = json.dumps({
            "badge": None, "text": story.reward_text or "",
            "link_label": story.reward_link_label or "",
            "link_url": story.reward_link_url or "",
        })
    db.add(run)
    db.flush()
    new_badge = False
    if terminal:
        summary, new_badge = grant_completion_reward(db, story, user.id)
        run.reward_summary = json.dumps(summary)
    db.commit()
    db.refresh(run)
    return _action_result(story, run, first, completed=terminal,
                          hide_choices=terminal, new_badge=new_badge)


def choose_story(db, story: models.Story, user: models.User, choice_id: str) -> dict:
    steps = steps_for_story(db, story.id)
    if not steps:
        raise StoryActionError("This story has no steps yet", 404)
    run = _run_for(db, story.id, user.id)
    if not run:
        raise StoryActionError("Start the story before making a choice", 409)
    if run.status == "completed":
        raise StoryActionError("This story is already complete", 409)
    if run.status == "dismissed":
        raise StoryActionError("You already dismissed this story", 409)
    current = _find_step(steps, run.current_step_id or "") or steps[0]
    choices = step_choices(current)
    picked = next((choice for choice in choices if choice["id"] == choice_id), None)
    if not picked:
        raise StoryActionError("That choice is not available", 400)

    now = utcnow_naive()
    next_id = picked["next_step_id"] or STORY_END
    if next_id != STORY_END and not _find_step(steps, next_id):
        raise StoryActionError("That branch is unavailable", 409)

    log = _json_list(run.choices)
    log.append({
        "step_id": current.id,
        "step_name": current.name or current.title or "",
        "choice_id": picked["id"],
        "choice_label": picked["label"],
        "next_step_id": next_id,
        "at": now.replace(microsecond=0).isoformat(),
    })
    run.choices = json.dumps(log)
    run.updated_at = now

    if next_id == STORY_END:
        run.status = "completed"
        run.completed_at = now
        summary, new_badge = grant_completion_reward(db, story, user.id)
        run.reward_summary = json.dumps(summary)
        db.commit()
        db.refresh(run)
        return _action_result(story, run, current, completed=True,
                              hide_choices=True, new_badge=new_badge)

    target = _find_step(steps, next_id)
    run.current_step_id = target.id
    visited = _json_list(run.visited_steps)
    visited.append(target.id)
    run.visited_steps = json.dumps(visited[-1000:])

    terminal = not step_choices(target)
    new_badge = False
    if terminal:
        run.status = "completed"
        run.completed_at = now
        summary, new_badge = grant_completion_reward(db, story, user.id)
        run.reward_summary = json.dumps(summary)
    db.commit()
    db.refresh(run)
    return _action_result(story, run, target, completed=terminal,
                          hide_choices=terminal, new_badge=new_badge)


def dismiss_story(db, story: models.Story, user: models.User) -> dict:
    now = utcnow_naive()
    run = _run_for(db, story.id, user.id)
    if run:
        if run.status == "completed":
            raise StoryActionError("This story is already complete", 409)
        if run.status == "dismissed":
            return {"success": True, "dismissed": True}
        run.status = "dismissed"
        run.dismissed_at = now
        run.updated_at = now
    else:
        run = models.StoryRun(
            story_id=story.id,
            user_id=user.id,
            status="dismissed",
            current_step_id="",
            visited_steps="[]",
            choices="[]",
            reward_summary="{}",
            started_at=now,
            updated_at=now,
            dismissed_at=now,
        )
        db.add(run)
    db.commit()
    return {"success": True, "dismissed": True}


# ---------- admin serialization + analytics ----------


def _run_counts(db, story_id: str) -> tuple[dict, list[models.StoryRun]]:
    runs = db.query(models.StoryRun).filter(models.StoryRun.story_id == story_id).all()
    counts = {
        "started": 0, "in_progress": 0, "completed": 0,
        "dismissed": 0, "dismissed_before_start": 0,
    }
    for run in runs:
        visited = _json_list(run.visited_steps)
        if visited:
            counts["started"] += 1
        if run.status == "in_progress":
            counts["in_progress"] += 1
        elif run.status == "completed":
            counts["completed"] += 1
        elif run.status == "dismissed":
            counts["dismissed"] += 1
            if not visited:
                counts["dismissed_before_start"] += 1
    return counts, runs


def story_to_admin_dict(db, story: models.Story, *, include_steps: bool = False) -> dict:
    counts, runs = _run_counts(db, story.id)
    step_count = db.query(models.StoryStep).filter(
        models.StoryStep.story_id == story.id).count()
    data = {
        "id": story.id,
        "title": story.title or "",
        "description": story.description or "",
        "status": story.status or "draft",
        "audience": story.audience or "all",
        "target_user_ids": parse_target_ids(story),
        "target_count": len(story_target_ids(db, story)),
        "reward_badge_id": story.reward_badge_id or "",
        "reward_text": story.reward_text or "",
        "reward_link_label": story.reward_link_label or "",
        "reward_link_url": story.reward_link_url or "",
        "created_by": story.created_by or "",
        "created_at": serializers.to_iso(story.created_at),
        "updated_at": serializers.to_iso(story.updated_at),
        "published_at": serializers.to_iso(story.published_at),
        "stopped_at": serializers.to_iso(story.stopped_at),
        "step_count": step_count,
        "counts": counts,
    }
    if include_steps:
        data["steps"] = [
            step_to_admin_dict(step) for step in steps_for_story(db, story.id)
        ]
    return data


def analytics_for_story(db, story: models.Story) -> dict:
    steps = steps_for_story(db, story.id)
    counts, runs = _run_counts(db, story.id)
    per_step = {
        step.id: {
            "id": step.id,
            "name": step.name or "",
            "title": step.title or "",
            "reached": 0,
            "currently_here": 0,
            "choices": [
                {"id": c["id"], "label": c["label"], "count": 0, "next_step_id": c["next_step_id"]}
                for c in step_choices(step)
            ],
        }
        for step in steps
    }
    for run in runs:
        visited = {str(value) for value in _json_list(run.visited_steps)}
        for step_id in visited:
            if step_id in per_step:
                per_step[step_id]["reached"] += 1
        if run.status == "in_progress" and run.current_step_id in per_step:
            per_step[run.current_step_id]["currently_here"] += 1
        for entry in _json_list(run.choices):
            if not isinstance(entry, dict):
                continue
            step_id = str(entry.get("step_id") or "")
            choice_id = str(entry.get("choice_id") or "")
            stat = per_step.get(step_id)
            if not stat:
                continue
            for choice in stat["choices"]:
                if choice["id"] == choice_id:
                    choice["count"] += 1
                    break
    reached_total = sum(item["reached"] for item in per_step.values())
    step_rows = []
    for step in steps:
        item = per_step[step.id]
        item["position"] = int(step.position or 0)
        item["share"] = (item["reached"] / counts["started"]) if counts["started"] else 0
        step_rows.append(item)
    return {
        "story_id": story.id,
        "status": story.status or "draft",
        "target_count": len(story_target_ids(db, story)),
        "counts": counts,
        "completion_rate": (counts["completed"] / counts["started"]) if counts["started"] else 0,
        "step_reaches": reached_total,
        "steps": step_rows,
    }
