"""Shared defaults for the app.

The "public" server is a single room everyone is a member of, so friends who
install the app can chat together immediately — no invites needed.
"""
from . import models

PUBLIC_SERVER_NAME = "ChatApp"
PUBLIC_CHANNEL_NAME = "general"


def ensure_public_server(db) -> models.Server | None:
    """Create the shared room if needed and add every user to it.

    Runs at server startup and after each registration, so both existing
    accounts and new ones always land in the same room.
    """
    server = db.query(models.Server).filter(models.Server.is_public == True).first()  # noqa: E712

    if server is None:
        first_user = db.query(models.User).order_by(models.User.created_at).first()
        if first_user is None:
            return None  # nobody has registered yet — the first sign-up creates it
        server = models.Server(
            name=PUBLIC_SERVER_NAME,
            description="Everyone lands here — say hi!",
            owner_id=first_user.id,
            is_public=True,
        )
        db.add(server)
        db.commit()
        db.refresh(server)
        db.add(models.Channel(server_id=server.id, name=PUBLIC_CHANNEL_NAME, type=0, position=0))
        db.commit()

    member_ids = {
        m.user_id
        for m in db.query(models.ServerMember).filter(models.ServerMember.server_id == server.id).all()
    }
    missing = [u for u in db.query(models.User).all() if u.id not in member_ids]
    for user in missing:
        db.add(models.ServerMember(
            server_id=server.id,
            user_id=user.id,
            role="owner" if user.id == server.owner_id else "member",
        ))
    if missing:
        db.commit()

    return server
