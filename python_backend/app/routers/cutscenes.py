"""User-facing cutscene delivery: pending list, seen and dismissed."""
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from .. import cutscenes as cutscene_lib, models
from ..database import get_db
from ..deps import get_current_user

router = APIRouter(prefix="/cutscenes", tags=["cutscenes"])


def _available_scene_or_404(db: Session, scene_id: str,
                            user: models.User) -> models.Cutscene:
    scene = db.query(models.Cutscene).filter(models.Cutscene.id == scene_id).first()
    if (not scene or scene.status != "active"
            or cutscene_lib.scene_is_expired(scene)
            or not cutscene_lib.scene_targets_user(db, scene, user.id)):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND,
                            detail="Cutscene not found")
    return scene


@router.get("/pending")
def cutscene_pending(user: models.User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    scenes = cutscene_lib.pending_for_user(db, user.id)
    return {"cutscenes": [cutscene_lib.scene_to_payload(scene) for scene in scenes]}


@router.post("/{scene_id}/seen")
def cutscene_seen(scene_id: str,
                  user: models.User = Depends(get_current_user),
                  db: Session = Depends(get_db)):
    scene = _available_scene_or_404(db, scene_id, user)
    cutscene_lib.mark_view(db, scene, user.id, seen=True)
    return {"success": True}


@router.post("/{scene_id}/dismiss")
def cutscene_dismiss(scene_id: str,
                     user: models.User = Depends(get_current_user),
                     db: Session = Depends(get_db)):
    scene = _available_scene_or_404(db, scene_id, user)
    cutscene_lib.mark_view(db, scene, user.id, dismissed=True)
    return {"success": True}
