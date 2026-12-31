"""Admin-controlled CSS cutscenes.

A cutscene is a full-screen, CSS-styled moment shown in the web client.  The
admin picks a template (or writes custom HTML/CSS), writes the copy, chooses
everyone or a specific audience, and optionally sets an auto-close duration.

The database stores a snapshot of the HTML/CSS with every sent cutscene, so
editing or deleting a template never changes something people have already
seen.  Delivery is best-effort: online users get a WebSocket event immediately,
while offline users receive it from ``/cutscenes/pending`` on their next login.
"""
from datetime import datetime, timedelta, timezone
import json

from . import models, serializers
from .html_safety import sanitize_css, sanitize_html

# Additive protocol message types.  Older clients ignore unknown types.
CUTSCENE_SHOW = 830
CUTSCENE_STOP = 831

DEFAULT_HTML = """
<div class="cutscene-stage">
  <section class="cutscene-card">
    <div class="cutscene-kicker">ANNOUNCEMENT</div>
    <h1 class="cutscene-title">{{title}}</h1>
    <div class="cutscene-body">{{message}}</div>
    <div class="cutscene-countdown" data-cutscene-countdown hidden></div>
    <button class="cutscene-btn" data-cutscene-close>Continue</button>
  </section>
</div>
""".strip()

WELCOME_HTML = """
<div class="cutscene-stage welcome">
  <div class="cutscene-aurora"></div>
  <section class="cutscene-card">
    <div class="cutscene-kicker">WELCOME TO CHATAPP</div>
    <h1 class="cutscene-title">{{title}}</h1>
    <p class="cutscene-body">{{message}}</p>
    <div class="cutscene-countdown" data-cutscene-countdown hidden></div>
    <button class="cutscene-btn" data-cutscene-close>Enter ChatApp</button>
    <div class="cutscene-sign">Hey {{username}} — good to see you.</div>
  </section>
</div>
""".strip()

WELCOME_CSS = """
.cutscene-stage.welcome {
  background:
    radial-gradient(circle at 20% 12%, rgba(0, 224, 255, .22), transparent 42%),
    radial-gradient(circle at 82% 88%, rgba(126, 92, 255, .22), transparent 46%),
    linear-gradient(145deg, #04111d 0%, #071a2b 50%, #050b16 100%);
}
.cutscene-stage.welcome .cutscene-card {
  border-color: rgba(0, 224, 255, .42);
  box-shadow: 0 0 90px rgba(0, 224, 255, .20), 0 28px 80px rgba(0, 0, 0, .65);
}
.cutscene-aurora {
  position: absolute;
  inset: -28%;
  background: conic-gradient(from 180deg at 50% 50%,
    transparent 0deg, rgba(0, 224, 255, .16) 80deg,
    transparent 150deg, rgba(126, 92, 255, .18) 250deg, transparent 360deg);
  filter: blur(28px);
  animation: csSpin 18s linear infinite;
}
.cutscene-stage.welcome .cutscene-kicker { color: #6ff5ff; }
.cutscene-stage.welcome .cutscene-btn {
  background: linear-gradient(135deg, #00e0ff, #008cff);
  color: #03101c;
  box-shadow: 0 12px 36px rgba(0, 190, 255, .35);
}
.cutscene-sign {
  margin-top: 22px;
  color: #7f9bb3;
  font-size: 12px;
  letter-spacing: .08em;
  text-transform: uppercase;
}
@keyframes csSpin { to { transform: rotate(360deg); } }
""".strip()

UPDATE_HTML = """
<div class="cutscene-stage update">
  <div class="cutscene-grid"></div>
  <section class="cutscene-card">
    <div class="cutscene-kicker">PRODUCT UPDATE</div>
    <h1 class="cutscene-title">{{title}}</h1>
    <div class="cutscene-body">{{message}}</div>
    <div class="cutscene-countdown" data-cutscene-countdown></div>
    <button class="cutscene-btn" data-cutscene-close>Continue</button>
  </section>
</div>
""".strip()

UPDATE_CSS = """
.cutscene-stage.update {
  background:
    radial-gradient(circle at 50% 0%, rgba(0, 224, 255, .16), transparent 55%),
    linear-gradient(135deg, #06111f 0%, #0a1b31 52%, #050c16 100%);
}
.cutscene-grid {
  position: absolute;
  inset: 0;
  background-image:
    linear-gradient(rgba(0, 224, 255, .09) 1px, transparent 1px),
    linear-gradient(90deg, rgba(0, 224, 255, .09) 1px, transparent 1px);
  background-size: 46px 46px;
  mask-image: radial-gradient(circle at 50% 50%, #000 10%, transparent 72%);
  animation: csGrid 14s linear infinite;
}
.cutscene-stage.update .cutscene-card {
  border-color: rgba(0, 224, 255, .32);
  background: linear-gradient(160deg, rgba(13, 30, 49, .94), rgba(7, 16, 29, .96));
}
.cutscene-stage.update .cutscene-kicker { color: #59e9ff; }
.cutscene-stage.update .cutscene-btn {
  background: transparent;
  border: 1px solid rgba(0, 224, 255, .55);
  color: #9ef4ff;
}
@keyframes csGrid { to { background-position: 46px 46px, 46px 46px; } }
""".strip()

COUNTDOWN_HTML = """
<div class="cutscene-stage countdown">
  <div class="cutscene-rings" aria-hidden="true"><span></span><span></span><span></span></div>
  <section class="cutscene-card">
    <div class="cutscene-kicker">STARTING SOON</div>
    <h1 class="cutscene-title">{{title}}</h1>
    <div class="cutscene-clock" data-cutscene-countdown>--:--</div>
    <p class="cutscene-body">{{message}}</p>
    <button class="cutscene-btn" data-cutscene-close>I'm ready</button>
  </section>
</div>
""".strip()

COUNTDOWN_CSS = """
.cutscene-stage.countdown {
  background:
    radial-gradient(circle at 50% 38%, rgba(126, 92, 255, .22), transparent 48%),
    linear-gradient(160deg, #080b18 0%, #11142a 55%, #060811 100%);
}
.cutscene-stage.countdown .cutscene-card {
  border-color: rgba(154, 130, 255, .38);
  box-shadow: 0 0 100px rgba(126, 92, 255, .20), 0 30px 80px rgba(0, 0, 0, .65);
}
.cutscene-stage.countdown .cutscene-kicker { color: #c3b5ff; }
.cutscene-stage.countdown .cutscene-btn {
  background: linear-gradient(135deg, #8d7bff, #5b48d8);
  color: #fff;
  box-shadow: 0 12px 36px rgba(126, 92, 255, .32);
}
.cutscene-clock {
  margin: 20px auto 8px;
  font-variant-numeric: tabular-nums;
  font-size: clamp(42px, 10vw, 92px);
  font-weight: 800;
  line-height: 1;
  letter-spacing: -.04em;
  color: #dcd7ff;
  text-shadow: 0 0 38px rgba(141, 123, 255, .6);
}
.cutscene-rings { position: absolute; inset: 0; pointer-events: none; }
.cutscene-rings span {
  position: absolute;
  left: 50%;
  top: 50%;
  width: 44vmax;
  height: 44vmax;
  margin: -22vmax;
  border: 1px solid rgba(154, 130, 255, .18);
  border-radius: 50%;
  animation: csPulse 4s ease-in-out infinite;
}
.cutscene-rings span:nth-child(2) { animation-delay: 1.3s; }
.cutscene-rings span:nth-child(3) { animation-delay: 2.6s; }
@keyframes csPulse {
  0%, 100% { transform: scale(.78); opacity: .15; }
  50% { transform: scale(1.05); opacity: .55; }
}
""".strip()

BUILTIN_TEMPLATES = [
    {
        "name": "Welcome",
        "description": "A warm full-screen greeting with an aurora glow.",
        "html": WELCOME_HTML,
        "css": WELCOME_CSS,
    },
    {
        "name": "Update",
        "description": "Clean product-update card with a moving grid and countdown.",
        "html": UPDATE_HTML,
        "css": UPDATE_CSS,
    },
    {
        "name": "Countdown",
        "description": "Big clock for launches, events and maintenance windows.",
        "html": COUNTDOWN_HTML,
        "css": COUNTDOWN_CSS,
    },
]


def utcnow_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def ensure_builtin_templates(db) -> None:
    """Insert the starter templates once, without overwriting admin edits."""
    for spec in BUILTIN_TEMPLATES:
        existing = db.query(models.CutsceneTemplate).filter(
            models.CutsceneTemplate.name == spec["name"]).first()
        if existing:
            continue
        db.add(models.CutsceneTemplate(
            name=spec["name"],
            description=spec["description"],
            html=spec["html"],
            css=spec["css"],
            builtin=True,
        ))
    db.commit()


def template_to_dict(template: models.CutsceneTemplate) -> dict:
    return {
        "id": template.id,
        "name": template.name,
        "description": template.description or "",
        # Sanitize on read as well so legacy rows cannot deliver unsafe markup.
        "html": sanitize_html(template.html or ""),
        "css": sanitize_css(template.css or ""),
        "builtin": bool(template.builtin),
        "created_at": serializers.to_iso(template.created_at),
        "updated_at": serializers.to_iso(template.updated_at),
    }


def parse_target_ids(scene: models.Cutscene) -> list[str]:
    try:
        raw = json.loads(scene.target_user_ids or "[]")
    except (TypeError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    return [str(value) for value in raw if str(value)]


def scene_target_ids(db, scene: models.Cutscene) -> list[str]:
    """User ids this scene is for (active, non-bot accounts for "all")."""
    if scene.audience != "users":
        rows = db.query(models.User.id).filter(
            models.User.is_bot.isnot(True),
            models.User.deactivated.isnot(True),
        ).all()
        return [row[0] for row in rows]
    wanted = set(parse_target_ids(scene))
    if not wanted:
        return []
    rows = db.query(models.User.id).filter(
        models.User.id.in_(wanted),
        models.User.is_bot.isnot(True),
        models.User.deactivated.isnot(True),
    ).all()
    return [row[0] for row in rows]


def scene_targets_user(db, scene: models.Cutscene, user_id: str) -> bool:
    if scene.audience != "users":
        return True
    return user_id in set(parse_target_ids(scene))


def scene_is_expired(scene: models.Cutscene) -> bool:
    return bool(scene.expires_at and scene.expires_at <= utcnow_naive())


def active_scenes(db) -> list[models.Cutscene]:
    rows = db.query(models.Cutscene).filter(
        models.Cutscene.status == "active"
    ).order_by(models.Cutscene.created_at.asc()).all()
    return [row for row in rows if not scene_is_expired(row)]


def pending_for_user(db, user_id: str) -> list[models.Cutscene]:
    out: list[models.Cutscene] = []
    for scene in active_scenes(db):
        if not scene_targets_user(db, scene, user_id):
            continue
        view = db.query(models.CutsceneView).filter(
            models.CutsceneView.cutscene_id == scene.id,
            models.CutsceneView.user_id == user_id,
        ).first()
        if view and view.dismissed_at:
            continue
        out.append(scene)
    return out


def scene_to_payload(scene: models.Cutscene) -> dict:
    return {
        "id": scene.id,
        "title": scene.title or "",
        "message": scene.message or "",
        "html": sanitize_html(scene.html or DEFAULT_HTML),
        "css": sanitize_css(scene.css or ""),
        "template_name": scene.template_name or "",
        "duration_seconds": int(scene.duration_seconds or 0),
        "dismissible": bool(scene.dismissible),
        "created_by": scene.created_by or "",
        "sent_at": serializers.to_iso(scene.sent_at),
    }


def scene_to_admin_dict(db, scene: models.Cutscene) -> dict:
    seen = db.query(models.CutsceneView).filter(
        models.CutsceneView.cutscene_id == scene.id,
        models.CutsceneView.seen_at.isnot(None),
    ).count()
    dismissed = db.query(models.CutsceneView).filter(
        models.CutsceneView.cutscene_id == scene.id,
        models.CutsceneView.dismissed_at.isnot(None),
    ).count()
    targets = scene_target_ids(db, scene)
    status = scene.status or "active"
    if status == "active" and scene_is_expired(scene):
        status = "expired"
    return {
        **scene_to_payload(scene),
        "audience": scene.audience or "all",
        "target_user_ids": parse_target_ids(scene),
        "target_count": len(targets),
        "seen_count": seen,
        "dismissed_count": dismissed,
        "status": status,
        "expires_at": serializers.to_iso(scene.expires_at),
        "created_at": serializers.to_iso(scene.created_at),
    }


def mark_view(db, scene: models.Cutscene, user_id: str,
              seen: bool = False, dismissed: bool = False) -> None:
    view = db.query(models.CutsceneView).filter(
        models.CutsceneView.cutscene_id == scene.id,
        models.CutsceneView.user_id == user_id,
    ).first()
    if not view:
        view = models.CutsceneView(cutscene_id=scene.id, user_id=user_id)
        db.add(view)
    now = models.utcnow()
    if seen and not view.seen_at:
        view.seen_at = now
    if dismissed:
        if not view.seen_at:
            view.seen_at = now
        view.dismissed_at = now
    db.commit()
