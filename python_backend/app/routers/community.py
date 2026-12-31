"""User-facing community programs: feedback, polls, updates and badges."""
from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

from ..database import get_db
from ..deps import get_current_user
from .. import community, models

router = APIRouter(prefix="/community", tags=["community"])


class FeedbackCreateRequest(BaseModel):
    title: str
    body: str = ""
    category: str = "feature"


class PollVoteRequest(BaseModel):
    option_id: str


def _feedback_or_404(db: Session, feedback_id: str) -> models.FeedbackSuggestion:
    row = db.query(models.FeedbackSuggestion).filter(
        models.FeedbackSuggestion.id == feedback_id
    ).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Suggestion not found")
    return row


def _poll_or_404(db: Session, poll_id: str) -> models.Poll:
    row = db.query(models.Poll).filter(models.Poll.id == poll_id).first()
    if not row:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Poll not found")
    return row


@router.get("/me")
def community_me(user: models.User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    payload = community.my_badges_payload(db, user.id)
    latest = (
        db.query(models.WeeklyUpdate)
        .filter(models.WeeklyUpdate.published == True)  # noqa: E712
        .order_by(models.WeeklyUpdate.published_at.desc(), models.WeeklyUpdate.created_at.desc())
        .first()
    )
    payload["latest_update"] = community.update_to_dict(latest) if latest else None
    payload["feedback_count"] = db.query(models.FeedbackSuggestion).count()
    payload["open_polls"] = db.query(models.Poll).filter(
        models.Poll.active == True  # noqa: E712
    ).count()
    return payload


@router.get("/feedback")
def list_feedback(user: models.User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    rows = db.query(models.FeedbackSuggestion).order_by(
        models.FeedbackSuggestion.created_at.desc()
    ).limit(150).all()
    items = [community.feedback_to_dict(db, row, user.id) for row in rows]
    items.sort(key=lambda row: (-int(row.get("votes") or 0), row.get("created_at") or ""))
    return {
        "suggestions": items,
        "categories": community.FEEDBACK_CATEGORIES,
        "statuses": community.FEEDBACK_STATUSES,
    }


@router.post("/feedback")
def create_feedback(body: FeedbackCreateRequest,
                    user: models.User = Depends(get_current_user),
                    db: Session = Depends(get_db)):
    title = (body.title or "").strip()
    text = (body.body or "").strip()
    category = (body.category or "feature").strip().lower()
    if len(title) < 4 or len(title) > 160:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Title must be 4-160 characters")
    if len(text) < 1 or len(text) > 3000:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Suggestion must be 1-3000 characters")
    if category not in community.FEEDBACK_CATEGORIES:
        category = "other"
    recent = db.query(func.count(models.FeedbackSuggestion.id)).filter(
        models.FeedbackSuggestion.user_id == user.id
    ).scalar() or 0
    if recent >= 25:
        raise HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                            detail="You have already posted 25 suggestions")
    row = models.FeedbackSuggestion(
        user_id=user.id,
        title=title,
        body=text,
        category=category,
        status="new",
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return {"success": True, "suggestion": community.feedback_to_dict(db, row, user.id)}


@router.post("/feedback/{feedback_id}/vote")
def vote_feedback(feedback_id: str,
                  user: models.User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    row = _feedback_or_404(db, feedback_id)
    vote = db.query(models.FeedbackVote).filter(
        models.FeedbackVote.feedback_id == row.id,
        models.FeedbackVote.user_id == user.id,
    ).first()
    if vote:
        db.delete(vote)
        voted = False
    else:
        db.add(models.FeedbackVote(feedback_id=row.id, user_id=user.id))
        voted = True
    db.commit()
    data = community.feedback_to_dict(db, row, user.id)
    data["voted"] = voted
    return {"success": True, "suggestion": data}


@router.get("/polls")
def list_polls(user: models.User = Depends(get_current_user),
               db: Session = Depends(get_db)):
    rows = db.query(models.Poll).order_by(
        models.Poll.active.desc(), models.Poll.created_at.desc()
    ).limit(80).all()
    return {"polls": [community.poll_to_dict(db, row, user.id) for row in rows]}


@router.post("/polls/{poll_id}/vote")
def vote_poll(poll_id: str, body: PollVoteRequest,
              user: models.User = Depends(get_current_user),
              db: Session = Depends(get_db)):
    poll = _poll_or_404(db, poll_id)
    data = community.poll_to_dict(db, poll, user.id)
    if not data["is_open"]:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="This poll is closed")
    option_id = (body.option_id or "").strip()
    if option_id not in {option["id"] for option in data["options"]}:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST,
                            detail="Choose one of the poll options")
    vote = db.query(models.PollVote).filter(
        models.PollVote.poll_id == poll.id,
        models.PollVote.user_id == user.id,
    ).first()
    if vote:
        vote.option_id = option_id
        vote.created_at = models.utcnow()
    else:
        db.add(models.PollVote(
            poll_id=poll.id, user_id=user.id, option_id=option_id
        ))
    db.commit()
    return {"success": True, "poll": community.poll_to_dict(db, poll, user.id)}


@router.get("/updates")
def list_updates(user: models.User = Depends(get_current_user),
                 db: Session = Depends(get_db)):
    rows = db.query(models.WeeklyUpdate).filter(
        models.WeeklyUpdate.published == True  # noqa: E712
    ).order_by(
        models.WeeklyUpdate.published_at.desc(),
        models.WeeklyUpdate.created_at.desc(),
    ).limit(30).all()
    return {"updates": [community.update_to_dict(row) for row in rows]}
