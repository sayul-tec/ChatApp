"""Community programs shared by the web client and the admin panel.

This module owns the badge pixel-art generator and the serializers for
feedback suggestions, polls and weekly updates.  Keeping it outside the
routers means the same data shape is used by both the user hub and admin
endpoints.
"""
from __future__ import annotations

import json
import random
import re
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.orm import Session

from . import models, serializers

EARLY_LIMIT = 50
EARLY_BADGE_NAME = "Early Member"

INVITE_BADGES = [
    {
        "name": "First Friend",
        "description": "Invited your first friend to ChatApp.",
        "color": "#6ee7b7",
        "rarity": "common",
        "threshold": 1,
        "seed": "chatapp-invite-first-friend-v1",
    },
    {
        "name": "Connector",
        "description": "Invited five friends to ChatApp.",
        "color": "#79c9e8",
        "rarity": "rare",
        "threshold": 5,
        "seed": "chatapp-invite-connector-v1",
    },
    {
        "name": "Community Builder",
        "description": "Invited ten friends to ChatApp.",
        "color": "#b39dff",
        "rarity": "epic",
        "threshold": 10,
        "seed": "chatapp-invite-builder-v1",
    },
]

EARLY_BADGE = {
    "name": EARLY_BADGE_NAME,
    "description": f"One of the first {EARLY_LIMIT} people in ChatApp.",
    "color": "#ffd166",
    "rarity": "legendary",
    "threshold": 0,
    "seed": "chatapp-early-member-v1",
}

FEEDBACK_STATUSES = {
    "new": "New",
    "reviewing": "Reviewing",
    "planned": "Planned",
    "in_progress": "In progress",
    "shipped": "Shipped",
    "declined": "Not planned",
}

FEEDBACK_CATEGORIES = {
    "feature": "Feature idea",
    "bug": "Bug report",
    "design": "Design / usability",
    "other": "Other",
}

RARITIES = {"common", "rare", "epic", "legendary"}

_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def _normalize_hex(value: str | None, fallback: str = "#00e0ff") -> str:
    value = (value or "").strip()
    return value.lower() if _HEX_RE.match(value) else fallback


def _mix(a: str, b: str, t: float) -> str:
    a = _normalize_hex(a)
    b = _normalize_hex(b)
    ar, ag, ab = int(a[1:3], 16), int(a[3:5], 16), int(a[5:7], 16)
    br, bg, bb = int(b[1:3], 16), int(b[3:5], 16), int(b[5:7], 16)
    return "#{:02x}{:02x}{:02x}".format(
        round(ar + (br - ar) * t),
        round(ag + (bg - ag) * t),
        round(ab + (bb - ab) * t),
    )


def generate_pixels(seed: str, color: str, size: int = 12) -> list[list[str]]:
    """Create deterministic, horizontally mirrored pixel art for a badge."""
    color = _normalize_hex(color)
    rnd = random.Random(seed or color)
    palette = [
        color,
        _mix(color, "#ffffff", 0.45),
        _mix(color, "#000000", 0.35),
        _mix(color, "#00e0ff", 0.35),
    ]
    grid = [["" for _ in range(size)] for _ in range(size)]
    half = (size + 1) // 2
    for y in range(size):
        for x in range(half):
            edge = x == 0 or y == 0 or y == size - 1
            chance = 0.78 if edge else 0.54
            if rnd.random() >= chance:
                continue
            weights = [5, 2, 2, 1] if not edge else [3, 2, 3, 1]
            cell = rnd.choices(palette, weights=weights, k=1)[0]
            grid[y][x] = cell
            grid[y][size - 1 - x] = cell
    # A small bright core makes the random art read as an emblem.
    cy, cx = size // 2, size // 2
    grid[cy][cx] = palette[1]
    if size > 6:
        grid[cy - 1][cx] = palette[1]
        grid[cy][cx - 1] = palette[1]
        grid[cy][cx + 1] = palette[1]
        grid[cy + 1][cx] = palette[1]
    return grid


def _parse_pixels(raw: str | None, seed: str, color: str) -> list[list[str]]:
    try:
        value = json.loads(raw or "[]")
        if isinstance(value, list) and len(value) == 12 and all(
            isinstance(row, list) and len(row) == 12 for row in value
        ):
            return value
    except (TypeError, ValueError):
        pass
    return generate_pixels(seed, color)


def _save_art(badge: models.Badge, seed: str | None = None) -> None:
    badge.art_seed = (seed or badge.art_seed or badge.id or badge.name)[:64]
    badge.pixels = json.dumps(generate_pixels(badge.art_seed, badge.color or "#00e0ff"))


def badge_to_dict(
    badge: models.Badge,
    *,
    user_count: int = 0,
    holders: list[dict] | None = None,
    earned: bool | None = None,
    progress: float | None = None,
) -> dict:
    data = {
        "id": badge.id,
        "name": badge.name,
        "description": badge.description or "",
        "color": badge.color or "#00e0ff",
        "rarity": badge.rarity or "common",
        "kind": badge.kind or "manual",
        "threshold": int(badge.threshold or 0),
        "auto_award": bool(badge.auto_award),
        "active": bool(badge.active),
        "pixels": _parse_pixels(badge.pixels, badge.art_seed or badge.id, badge.color or "#00e0ff"),
        "user_count": user_count,
        "created_at": serializers.to_iso(badge.created_at),
    }
    if holders is not None:
        data["holders"] = holders
    if earned is not None:
        data["earned"] = bool(earned)
    if progress is not None:
        data["progress"] = max(0.0, min(1.0, float(progress)))
    return data


def _find_badge(db: Session, name: str) -> models.Badge | None:
    return db.query(models.Badge).filter(func.lower(models.Badge.name) == name.lower()).first()


def ensure_default_badges(db: Session) -> None:
    """Create the Early Member and invite-reward badges when missing."""
    changed = False
    specs = [{
        **EARLY_BADGE,
        "kind": "early_member",
        "auto_award": True,
    }]
    specs += [{
        **spec,
        "kind": "invite",
        "auto_award": True,
    } for spec in INVITE_BADGES]

    for spec in specs:
        badge = _find_badge(db, spec["name"])
        if badge is None:
            badge = models.Badge(
                name=spec["name"],
                description=spec["description"],
                color=spec["color"],
                rarity=spec["rarity"],
                kind=spec["kind"],
                threshold=spec["threshold"],
                auto_award=True,
                active=True,
                art_seed=spec["seed"],
            )
            _save_art(badge, spec["seed"])
            db.add(badge)
            changed = True
        else:
            # Repair badges created before the pixel-art column existed.
            if not badge.pixels or badge.pixels.strip() in ("", "[]"):
                _save_art(badge, spec["seed"])
                changed = True
            if not badge.art_seed:
                badge.art_seed = spec["seed"]
                changed = True
    if changed:
        db.commit()


def _award(db: Session, user_id: str, badge: models.Badge, source: str,
           granted_by: str = "") -> bool:
    excluded = db.query(models.BadgeExclusion).filter(
        models.BadgeExclusion.user_id == user_id,
        models.BadgeExclusion.badge_id == badge.id,
    ).first()
    if excluded:
        return False
    existing = db.query(models.UserBadge).filter(
        models.UserBadge.user_id == user_id,
        models.UserBadge.badge_id == badge.id,
    ).first()
    if existing:
        return False
    db.add(models.UserBadge(
        user_id=user_id,
        badge_id=badge.id,
        source=source,
        granted_by=granted_by or "",
    ))
    return True


def accepted_invite_count(db: Session, user_id: str) -> int:
    """Accepted friend requests sent by this user count as successful invites."""
    return db.query(models.FriendRequest).filter(
        models.FriendRequest.from_user_id == user_id,
        models.FriendRequest.status == "accepted",
    ).count()


def sync_early_member_badges(db: Session) -> list[tuple[str, models.Badge]]:
    badge = _find_badge(db, EARLY_BADGE_NAME)
    if badge is None or not badge.active:
        return []
    users = (
        db.query(models.User)
        .order_by(models.User.created_at.asc(), models.User.id.asc())
        .limit(EARLY_LIMIT)
        .all()
    )
    newly = []
    for user in users:
        if _award(db, user.id, badge, "early_member"):
            newly.append((user.id, badge))
    if newly:
        db.commit()
    return newly


def sync_invite_badges(db: Session, user_id: str) -> list[models.Badge]:
    badges = db.query(models.Badge).filter(
        models.Badge.kind == "invite",
        models.Badge.active == True,  # noqa: E712
    ).order_by(models.Badge.threshold.asc()).all()
    if not badges:
        return []
    count = accepted_invite_count(db, user_id)
    newly = []
    for badge in badges:
        if int(badge.threshold or 0) <= count and _award(db, user_id, badge, "invite"):
            newly.append(badge)
    if newly:
        db.commit()
    return newly


def sync_all_automatic(db: Session) -> list[tuple[str, models.Badge]]:
    """Backfill early-member and invite badges for existing accounts."""
    ensure_default_badges(db)
    newly = sync_early_member_badges(db)
    invite_badges = db.query(models.Badge).filter(
        models.Badge.kind == "invite",
        models.Badge.active == True,  # noqa: E712
    ).order_by(models.Badge.threshold.asc()).all()
    if invite_badges:
        for user in db.query(models.User).all():
            count = accepted_invite_count(db, user.id)
            for badge in invite_badges:
                if int(badge.threshold or 0) <= count and _award(db, user.id, badge, "invite"):
                    newly.append((user.id, badge))
        db.commit()
    return newly


def early_access_stats(db: Session) -> dict:
    badge = _find_badge(db, EARLY_BADGE_NAME)
    claimed = 0
    if badge:
        claimed = db.query(models.UserBadge).filter(
            models.UserBadge.badge_id == badge.id
        ).count()
    return {
        "limit": EARLY_LIMIT,
        "claimed": claimed,
        "remaining": max(0, EARLY_LIMIT - claimed),
    }


def badges_for_user(db: Session, user_id: str) -> list[dict]:
    rows = (
        db.query(models.UserBadge, models.Badge)
        .join(models.Badge, models.Badge.id == models.UserBadge.badge_id)
        .filter(models.UserBadge.user_id == user_id)
        .order_by(models.Badge.created_at.asc(), models.Badge.name.asc())
        .all()
    )
    return [
        {
            **badge_to_dict(badge),
            "source": link.source or "",
            "granted_at": serializers.to_iso(link.created_at),
        }
        for link, badge in rows
    ]


def badge_holders(db: Session, badge_id: str) -> list[dict]:
    rows = (
        db.query(models.UserBadge, models.User)
        .join(models.User, models.User.id == models.UserBadge.user_id)
        .filter(models.UserBadge.badge_id == badge_id)
        .order_by(models.UserBadge.created_at.asc())
        .all()
    )
    return [{
        "user_id": user.id,
        "username": user.username,
        "avatar_url": user.avatar_url or "",
        "source": link.source or "",
        "granted_at": serializers.to_iso(link.created_at),
    } for link, user in rows]


def my_badges_payload(db: Session, user_id: str) -> dict:
    earned = badges_for_user(db, user_id)
    earned_ids = {badge["id"] for badge in earned}
    invites = accepted_invite_count(db, user_id)
    early = early_access_stats(db)
    auto = db.query(models.Badge).filter(
        models.Badge.active == True,  # noqa: E712
        models.Badge.kind.in_(["early_member", "invite"]),
    ).order_by(models.Badge.kind.desc(), models.Badge.threshold.asc()).all()

    rows = []
    seen = set()
    for badge in auto:
        if badge.id in seen:
            continue
        seen.add(badge.id)
        if badge.kind == "invite":
            progress = invites / max(1, int(badge.threshold or 1))
        else:
            progress = 1.0 if badge.id in earned_ids else 0.0
        rows.append(badge_to_dict(
            badge,
            earned=badge.id in earned_ids,
            progress=progress,
        ))
    for badge in earned:
        if badge["id"] in seen:
            continue
        rows.append({**badge, "earned": True, "progress": 1.0})
    rows.sort(key=lambda row: (
        0 if row.get("earned") else 1,
        {"early_member": 0, "invite": 1, "manual": 2}.get(row.get("kind"), 3),
        int(row.get("threshold") or 0),
        row.get("name") or "",
    ))

    next_badge = None
    for badge in auto:
        if badge.kind != "invite":
            continue
        threshold = int(badge.threshold or 0)
        if invites < threshold:
            next_badge = {
                "id": badge.id,
                "name": badge.name,
                "threshold": threshold,
                "remaining": threshold - invites,
                "color": badge.color or "#00e0ff",
            }
            break

    return {
        "early_access": {**early, "is_early_member": any(
            row.get("kind") == "early_member" and row.get("earned") for row in rows
        )},
        "invites": {
            "accepted": invites,
            "next_badge": next_badge,
        },
        "badges": rows,
    }


# ---------- serializers shared with admin ----------

def feedback_to_dict(db: Session, suggestion: models.FeedbackSuggestion,
                     viewer_id: str = "") -> dict:
    author = db.query(models.User).filter(models.User.id == suggestion.user_id).first()
    votes = db.query(func.count(models.FeedbackVote.id)).filter(
        models.FeedbackVote.feedback_id == suggestion.id
    ).scalar() or 0
    voted = False
    if viewer_id:
        voted = db.query(models.FeedbackVote.id).filter(
            models.FeedbackVote.feedback_id == suggestion.id,
            models.FeedbackVote.user_id == viewer_id,
        ).first() is not None
    return {
        "id": suggestion.id,
        "title": suggestion.title,
        "body": suggestion.body or "",
        "category": suggestion.category or "feature",
        "category_label": FEEDBACK_CATEGORIES.get(suggestion.category or "feature", "Other"),
        "status": suggestion.status or "new",
        "status_label": FEEDBACK_STATUSES.get(suggestion.status or "new", "New"),
        "admin_note": suggestion.admin_note or "",
        "votes": int(votes),
        "voted": voted,
        "is_mine": suggestion.user_id == viewer_id,
        "author": {
            "id": author.id if author else suggestion.user_id,
            "username": author.username if author else "Unknown",
            "avatar_url": (author.avatar_url or "") if author else "",
        },
        "created_at": serializers.to_iso(suggestion.created_at),
        "updated_at": serializers.to_iso(suggestion.updated_at),
    }


def poll_to_dict(db: Session, poll: models.Poll, viewer_id: str = "") -> dict:
    try:
        raw_options = json.loads(poll.options or "[]")
    except (TypeError, ValueError):
        raw_options = []
    options = []
    for index, option in enumerate(raw_options if isinstance(raw_options, list) else []):
        if isinstance(option, dict):
            oid = str(option.get("id") or index)
            text = str(option.get("text") or "").strip()
        else:
            oid, text = str(index), str(option).strip()
        if text:
            options.append({"id": oid, "text": text[:160]})
    counts = dict(
        db.query(models.PollVote.option_id, func.count(models.PollVote.id))
        .filter(models.PollVote.poll_id == poll.id)
        .group_by(models.PollVote.option_id)
        .all()
    )
    total = sum(int(n or 0) for n in counts.values())
    my_vote = ""
    if viewer_id:
        vote = db.query(models.PollVote).filter(
            models.PollVote.poll_id == poll.id,
            models.PollVote.user_id == viewer_id,
        ).first()
        my_vote = vote.option_id if vote else ""
    for option in options:
        option["votes"] = int(counts.get(option["id"], 0) or 0)
        option["percent"] = round((option["votes"] / total) * 100, 1) if total else 0.0
    is_open = bool(poll.active)
    if poll.closes_at is not None:
        closes = poll.closes_at
        if closes.tzinfo is None:
            closes = closes.replace(tzinfo=timezone.utc)
        is_open = is_open and closes > datetime.now(timezone.utc)
    return {
        "id": poll.id,
        "question": poll.question,
        "description": poll.description or "",
        "options": options,
        "active": bool(poll.active),
        "is_open": is_open,
        "total_votes": total,
        "my_vote": my_vote,
        "created_at": serializers.to_iso(poll.created_at),
        "closes_at": serializers.to_iso(poll.closes_at),
    }


def update_to_dict(update: models.WeeklyUpdate) -> dict:
    return {
        "id": update.id,
        "title": update.title,
        "body": update.body or "",
        "week_of": update.week_of or "",
        "published": bool(update.published),
        "published_at": serializers.to_iso(update.published_at),
        "created_at": serializers.to_iso(update.created_at),
    }
