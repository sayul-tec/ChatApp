"""User-facing Interactive Story Moments: pending, start, choose, dismiss."""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy.orm import Session

from .. import models, stories as story_lib
from ..database import get_db
from ..deps import get_current_user
from ..ws_handlers import notify_user

router = APIRouter(prefix="/stories", tags=["stories"])


class StoryChooseRequest(BaseModel):
    choice_id: str = ""


def _available_story_or_404(db: Session, story_id: str,
                            user: models.User) -> models.Story:
    story = db.query(models.Story).filter(models.Story.id == story_id).first()
    if (not story or story.status != "published"
            or not story_lib.story_targets_user(story, user.id)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Story not found")
    return story


def _raise_action_error(exc: story_lib.StoryActionError):
    raise HTTPException(status_code=exc.status_code, detail=exc.detail)


async def _notify_new_badge(db: Session, user: models.User, story: models.Story,
                            result: dict) -> None:
    if not (result.get("new_badge") and result.get("completed")):
        return
    badge = (result.get("rewards") or {}).get("badge") or {}
    if not badge.get("name"):
        return
    try:
        await notify_user(
            db, user.id, "badge",
            f"Badge unlocked: {badge['name']}",
            f"You completed the story \"{story.title or 'Story Moment'}\".",
            {"badge_id": badge.get("id", ""), "story_id": story.id},
        )
    except Exception:
        # A notification failure must never undo or block the earned reward.
        pass


@router.get("/pending")
def story_pending(user: models.User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    return {"stories": story_lib.pending_for_user(db, user.id)}


@router.post("/{story_id}/start")
async def story_start(story_id: str,
                      user: models.User = Depends(get_current_user),
                      db: Session = Depends(get_db)):
    story = _available_story_or_404(db, story_id, user)
    try:
        result = story_lib.start_story(db, story, user)
    except story_lib.StoryActionError as exc:
        _raise_action_error(exc)
    await _notify_new_badge(db, user, story, result)
    return result


@router.post("/{story_id}/choose")
async def story_choose(story_id: str, body: StoryChooseRequest,
                       user: models.User = Depends(get_current_user),
                       db: Session = Depends(get_db)):
    story = _available_story_or_404(db, story_id, user)
    try:
        result = story_lib.choose_story(db, story, user,
                                        (body.choice_id or "").strip())
    except story_lib.StoryActionError as exc:
        _raise_action_error(exc)
    await _notify_new_badge(db, user, story, result)
    return result


@router.post("/{story_id}/dismiss")
def story_dismiss(story_id: str,
                  user: models.User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    story = _available_story_or_404(db, story_id, user)
    try:
        return story_lib.dismiss_story(db, story, user)
    except story_lib.StoryActionError as exc:
        _raise_action_error(exc)
