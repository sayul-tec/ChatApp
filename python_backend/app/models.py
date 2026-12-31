import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Integer, Float, Boolean, DateTime, Text, ForeignKey, UniqueConstraint,
)
from sqlalchemy.orm import relationship

from .database import Base


def gen_id() -> str:
    return uuid.uuid4().hex


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class User(Base):
    __tablename__ = "users"

    id = Column(String(32), primary_key=True, default=gen_id)
    username = Column(String(64), unique=True, nullable=False, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    # Incremented when every existing session must stop working (password
    # change, deactivation). Access/refresh/2FA tokens embed this value.
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    avatar_url = Column(String(512), default="")
    # The status the user chose: online, idle, dnd, invisible (= appear offline).
    # Actual presence (online/offline) is computed from live sockets in presence.py.
    status = Column(String(16), default="offline")
    custom_status = Column(String(128), default="")
    last_seen = Column(DateTime, default=utcnow)
    # Last client addresses observed by the server (admin panel only).
    ipv4 = Column(String(64), default="")
    ipv6 = Column(String(128), default="")
    ip_last_seen = Column(DateTime, nullable=True)
    ip_source = Column(String(16), default="")
    is_bot = Column(Boolean, default=False)
    created_at = Column(DateTime, default=utcnow)

    # Two-factor authentication (TOTP)
    totp_secret = Column(String(64), default="")
    totp_enabled = Column(Boolean, default=False)
    backup_codes = Column(Text, default="[]")  # JSON list of hashed backup codes

    # Two-factor authentication (email codes)
    email_2fa_enabled = Column(Boolean, default=False)
    otp_hash = Column(String(255), default="")
    otp_expires_at = Column(DateTime, nullable=True)
    otp_sent_at = Column(DateTime, nullable=True)
    otp_attempts = Column(Integer, default=0)

    # Sensitive-action confirmation: 20-minute "already verified" window
    sudo_until = Column(DateTime, nullable=True)
    deactivated = Column(Boolean, default=False)

    # JSON notification settings (global mode, keywords, quiet hours, and
    # per-server/channel/DM overrides).  See app/notification_prefs.py.
    notification_prefs = Column(Text, default="{}")

    # Monotonic revision of this user's signed E2EE device directory.
    e2ee_directory_revision = Column(Integer, nullable=False, default=0, server_default="0")


class AuthSession(Base):
    """One browser/app login session. Access and refresh tokens carry its id."""
    __tablename__ = "auth_sessions"

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime, default=utcnow)
    last_used_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=False)
    revoked_at = Column(DateTime, nullable=True)
    revoked_reason = Column(String(64), default="", server_default="")


class RefreshToken(Base):
    """Single-use refresh token record for rotation and reuse detection."""
    __tablename__ = "refresh_tokens"

    id = Column(String(64), primary_key=True)  # JWT jti
    session_id = Column(String(32), ForeignKey("auth_sessions.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    revoked_at = Column(DateTime, nullable=True)
    replaced_by = Column(String(64), default="", server_default="")


class WebSocketTicket(Base):
    """Short-lived, single-use WebSocket authentication ticket."""
    __tablename__ = "ws_tickets"

    id = Column(String(32), primary_key=True, default=gen_id)
    ticket_hash = Column(String(64), unique=True, nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    session_id = Column(String(32), ForeignKey("auth_sessions.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)


class Server(Base):
    __tablename__ = "servers"

    id = Column(String(32), primary_key=True, default=gen_id)
    name = Column(String(128), nullable=False)
    description = Column(Text, default="")
    icon_url = Column(String(512), default="")
    owner_id = Column(String(32), ForeignKey("users.id"), nullable=False)
    invite_code = Column(String(16), unique=True, default=lambda: uuid.uuid4().hex[:8])
    created_at = Column(DateTime, default=utcnow)
    # The shared room: every user is automatically a member of this server.
    is_public = Column(Boolean, default=False)
    # JSON moderation rules for this server (blocked words, links, spam).
    automod = Column(Text, default="{}")

    members = relationship("ServerMember", back_populates="server", cascade="all, delete-orphan")
    channels = relationship("Channel", back_populates="server", cascade="all, delete-orphan")
    bots = relationship("Bot", back_populates="server", cascade="all, delete-orphan")


class ServerMember(Base):
    __tablename__ = "server_members"
    __table_args__ = (UniqueConstraint("server_id", "user_id", name="uq_server_member"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    server_id = Column(String(32), ForeignKey("servers.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    role = Column(String(16), default="member")  # owner, admin, member
    joined_at = Column(DateTime, default=utcnow)
    # Slow-mode style moderation. A mute only blocks new messages/edits; the
    # member can still read and react.
    muted_until = Column(DateTime, nullable=True)
    mute_reason = Column(String(255), default="")
    muted_by = Column(String(64), default="")

    server = relationship("Server", back_populates="members")
    user = relationship("User")


class Channel(Base):
    __tablename__ = "channels"

    id = Column(String(32), primary_key=True, default=gen_id)
    server_id = Column(String(32), ForeignKey("servers.id"), nullable=False, index=True)
    name = Column(String(128), nullable=False)
    topic = Column(Text, default="")
    type = Column(Integer, default=0)  # 0=text, 1=voice, 2=category, 3=announcement, 4=thread
    position = Column(Integer, default=0)
    parent_id = Column(String(32), default="")
    # Threads are channels of type 4. They point at the channel they belong to
    # (parent_id) and at the message that started them.
    thread_root_id = Column(String(32), default="", index=True)
    thread_archived = Column(Boolean, default=False)
    thread_locked = Column(Boolean, default=False)
    # Minimum number of seconds between messages from one member.
    slowmode_seconds = Column(Integer, default=0)
    created_at = Column(DateTime, default=utcnow)

    server = relationship("Server", back_populates="channels")


class Message(Base):
    __tablename__ = "messages"

    id = Column(String(32), primary_key=True, default=gen_id)
    channel_id = Column(String(32), ForeignKey("channels.id"), nullable=True, index=True)
    dm_id = Column(String(32), ForeignKey("dms.id"), nullable=True, index=True)
    author_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    # When set, the message was posted by a server bot. The author_id is kept
    # as the bot owner so the row still satisfies the user foreign key, while
    # serializers display the bot identity instead.
    bot_id = Column(String(32), ForeignKey("bots.id"), nullable=True, index=True)
    content = Column(Text, default="")
    reply_to_id = Column(String(32), default="")
    type = Column(String(32), default="default")
    is_pinned = Column(Boolean, default=False)
    # When set, this message was forwarded from another chat.
    forwarded_from = Column(String(255), default="")
    forwarded_from_id = Column(String(32), default="")
    # 0 = legacy server-visible plaintext row (kept read-only for history).
    # 1 = end-to-end encrypted DM: content is empty in the database and the
    #     opaque Olm envelopes live in e2ee_envelopes.
    protocol_version = Column(Integer, nullable=False, default=0, server_default="0")
    sender_device_id = Column(String(64), nullable=False, default="", server_default="")
    e2ee_sent_at = Column(String(64), nullable=False, default="", server_default="")
    created_at = Column(DateTime, default=utcnow, index=True)
    updated_at = Column(DateTime, nullable=True)
    edited_at = Column(DateTime, nullable=True)

    author = relationship("User")
    bot = relationship("Bot")
    reactions = relationship("Reaction", cascade="all, delete-orphan")
    attachments = relationship("Attachment", cascade="all, delete-orphan")
    e2ee_envelopes = relationship("E2EEMessageEnvelope", cascade="all, delete-orphan")


class E2EEDevice(Base):
    """A browser/device's public Olm identity and signing keys.

    Private keys never reach the server. One user may have several active
    devices; messages are encrypted once per recipient device.
    """
    __tablename__ = "e2ee_devices"
    __table_args__ = (UniqueConstraint("user_id", "device_id", name="uq_e2ee_device"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    device_id = Column(String(64), nullable=False)
    identity_key = Column(String(128), nullable=False)   # Curve25519 public key
    signing_key = Column(String(128), nullable=False)    # Ed25519 public key
    device_signature = Column(String(256), nullable=False, default="")
    device_name = Column(String(128), nullable=False, default="")
    key_version = Column(Integer, nullable=False, default=1, server_default="1")
    fallback_key_id = Column(String(64), nullable=False, default="", server_default="")
    fallback_key = Column(String(128), nullable=False, default="", server_default="")
    fallback_signature = Column(String(256), nullable=False, default="", server_default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow)
    last_seen_at = Column(DateTime, default=utcnow)
    revoked_at = Column(DateTime, nullable=True)
    # Login session that registered this device; revoked with the device.
    auth_session_id = Column(String(32), nullable=False, default="", server_default="")


class E2EEDeviceSession(Base):
    """Login sessions linked to a registered E2EE device (revoked with it)."""
    __tablename__ = "e2ee_device_sessions"
    __table_args__ = (UniqueConstraint("device_pk", "session_id", name="uq_e2ee_device_session"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    device_pk = Column(String(32), ForeignKey("e2ee_devices.id"), nullable=False, index=True)
    session_id = Column(String(32), ForeignKey("auth_sessions.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow)


class E2EEOneTimeKey(Base):
    """Public one-time Curve25519 prekeys, claimed atomically by senders."""
    __tablename__ = "e2ee_one_time_keys"
    __table_args__ = (UniqueConstraint("device_pk", "key_id", name="uq_e2ee_otk"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    device_pk = Column(String(32), ForeignKey("e2ee_devices.id"), nullable=False, index=True)
    key_id = Column(String(64), nullable=False)
    public_key = Column(String(128), nullable=False)
    signature = Column(String(256), nullable=False)
    created_at = Column(DateTime, default=utcnow)
    claimed_at = Column(DateTime, nullable=True)
    claimed_by = Column(String(64), nullable=False, default="", server_default="")


class E2EEMessageEnvelope(Base):
    """Opaque per-device Olm ciphertext for an encrypted DM message."""
    __tablename__ = "e2ee_envelopes"
    __table_args__ = (
        UniqueConstraint("message_id", "recipient_user_id", "recipient_device_id",
                         name="uq_e2ee_envelope_recipient"),
    )

    id = Column(String(32), primary_key=True, default=gen_id)
    message_id = Column(String(32), ForeignKey("messages.id"), nullable=False, index=True)
    recipient_user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    recipient_device_id = Column(String(64), nullable=False)
    sender_user_id = Column(String(32), nullable=False)
    sender_device_id = Column(String(64), nullable=False)
    protocol = Column(String(32), nullable=False, default="olm_v1")
    envelope_type = Column(Integer, nullable=False, default=0)
    ciphertext = Column(Text, nullable=False)
    signature = Column(String(256), nullable=False)
    created_at = Column(DateTime, default=utcnow)


class Reaction(Base):
    __tablename__ = "reactions"
    __table_args__ = (UniqueConstraint("message_id", "user_id", "emoji", name="uq_reaction"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    message_id = Column(String(32), ForeignKey("messages.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False)
    emoji = Column(String(32), nullable=False)
    created_at = Column(DateTime, default=utcnow)


class Attachment(Base):
    __tablename__ = "attachments"

    id = Column(String(32), primary_key=True, default=gen_id)
    message_id = Column(String(32), ForeignKey("messages.id"), nullable=False, index=True)
    filename = Column(String(255), nullable=False)
    url = Column(String(512), nullable=False)
    size = Column(Integer, default=0)
    content_type = Column(String(128), default="")
    # Voice notes (and future video/audio previews) can carry a duration.
    duration = Column(Float, default=0.0)
    created_at = Column(DateTime, default=utcnow)


class DM(Base):
    __tablename__ = "dms"

    id = Column(String(32), primary_key=True, default=gen_id)
    is_group = Column(Boolean, default=False)
    name = Column(String(128), default="")
    icon_url = Column(String(512), default="")
    created_at = Column(DateTime, default=utcnow)

    participants = relationship("DMParticipant", back_populates="dm", cascade="all, delete-orphan")


class DMParticipant(Base):
    __tablename__ = "dm_participants"
    __table_args__ = (UniqueConstraint("dm_id", "user_id", name="uq_dm_participant"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    dm_id = Column(String(32), ForeignKey("dms.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    joined_at = Column(DateTime, default=utcnow)

    dm = relationship("DM", back_populates="participants")
    user = relationship("User")


class FriendRequest(Base):
    __tablename__ = "friend_requests"
    __table_args__ = (UniqueConstraint("from_user_id", "to_user_id", name="uq_friend_request"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    from_user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    to_user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    status = Column(String(16), default="pending")  # pending, accepted, rejected
    created_at = Column(DateTime, default=utcnow)


class Friendship(Base):
    __tablename__ = "friendships"
    __table_args__ = (UniqueConstraint("user_a_id", "user_b_id", name="uq_friendship"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_a_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    user_b_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow)


class Block(Base):
    __tablename__ = "blocks"
    __table_args__ = (UniqueConstraint("user_id", "blocked_user_id", name="uq_block"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    blocked_user_id = Column(String(32), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=utcnow)


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    type = Column(String(32), default="info")
    title = Column(String(255), default="")
    body = Column(Text, default="")
    read = Column(Boolean, default=False)
    # JSON blob with extra context (chat ids so the client can jump there)
    data = Column(Text, default="{}")
    created_at = Column(DateTime, default=utcnow)


class ServerBan(Base):
    __tablename__ = "server_bans"
    __table_args__ = (UniqueConstraint("server_id", "user_id", name="uq_server_ban"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    server_id = Column(String(32), ForeignKey("servers.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    banned_by = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow)


class TrustedDevice(Base):
    """A device the user chose to "remember" so it can skip 2FA on login."""
    __tablename__ = "trusted_devices"

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    token_hash = Column(String(64), unique=True, nullable=False)
    name = Column(String(64), default="")  # friendly label, e.g. "DESKTOP-PC (Windows 11)"
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=False)
    last_used_at = Column(DateTime, nullable=True)


class ServerInvite(Base):
    """A shareable invite for a server, with optional expiry and use limit.

    The server's permanent ``invite_code`` still works; these are extra codes
    that can expire or run out of uses.
    """
    __tablename__ = "server_invites"

    id = Column(String(32), primary_key=True, default=gen_id)
    server_id = Column(String(32), ForeignKey("servers.id"), nullable=False, index=True)
    code = Column(String(16), unique=True, nullable=False, index=True)
    created_by = Column(String(32), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=True)  # None = never expires
    max_uses = Column(Integer, default=0)         # 0 = unlimited
    uses = Column(Integer, default=0)


class Bot(Base):
    """A server-scoped Python bot.

    Server owners write a small script using the ``chatapp_bot`` package. The
    script is executed in an isolated subprocess for each matching message and
    can post messages back through the normal chat protocol.
    """

    __tablename__ = "bots"

    id = Column(String(32), primary_key=True, default=gen_id)
    server_id = Column(String(32), ForeignKey("servers.id"), nullable=False, index=True)
    name = Column(String(64), nullable=False)
    description = Column(String(255), default="")
    source = Column(Text, default="")
    enabled = Column(Boolean, default=True)
    deleted = Column(Boolean, default=False, index=True)
    color = Column(String(16), default="#00e0ff")
    avatar_url = Column(String(512), default="")
    # Optional channel used by say() when the script does not name a channel.
    default_channel_id = Column(String(32), default="")
    created_by = Column(String(32), ForeignKey("users.id"), nullable=False)
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow)
    last_run_at = Column(DateTime, nullable=True)
    last_error = Column(Text, default="")
    trigger_count = Column(Integer, default=0)

    server = relationship("Server", back_populates="bots")


class BotRunLog(Base):
    """One executed bot run, kept for the owner's Logs panel.

    Only the most recent runs are retained; the bot engine prunes old rows so a
    busy bot cannot grow the database without bound.
    """

    __tablename__ = "bot_run_logs"

    id = Column(String(32), primary_key=True, default=gen_id)
    bot_id = Column(String(32), ForeignKey("bots.id"), nullable=False, index=True)
    server_id = Column(String(32), ForeignKey("servers.id"), nullable=False, index=True)
    channel_id = Column(String(32), default="")
    message_id = Column(String(32), default="")
    trigger_user_id = Column(String(32), default="")
    trigger_username = Column(String(64), default="")
    content = Column(Text, default="")
    matched = Column(Text, default="[]")   # JSON list of matching triggers
    actions = Column(Text, default="[]")   # JSON list of action summaries
    errors = Column(Text, default="")
    status = Column(String(16), default="ok")  # ok, error
    duration_ms = Column(Integer, default=0)
    created_at = Column(DateTime, default=utcnow, index=True)


class ChatLock(Base):
    """Per-user lock: opening this chat asks for 2FA (unless the window is open)."""
    __tablename__ = "chat_locks"
    __table_args__ = (UniqueConstraint("user_id", "chat_key", name="uq_chat_lock"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    chat_key = Column(String(64), nullable=False)  # "ch:<channel_id>" or "dm:<dm_id>"
    created_at = Column(DateTime, default=utcnow)


class ChatClear(Base):
    """Per-user "cleared history" marker: messages before this time are hidden."""
    __tablename__ = "chat_clears"
    __table_args__ = (UniqueConstraint("user_id", "chat_key", name="uq_chat_clear"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    chat_key = Column(String(64), nullable=False)
    cleared_at = Column(DateTime, default=utcnow)


class DMRead(Base):
    """How far each participant has read a DM; drives the "Seen" receipt."""
    __tablename__ = "dm_reads"
    __table_args__ = (UniqueConstraint("dm_id", "user_id", name="uq_dm_read"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    dm_id = Column(String(32), ForeignKey("dms.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    last_message_id = Column(String(32), default="")
    read_at = Column(DateTime, default=utcnow)


class ChannelRead(Base):
    """How far each user has read a channel; drives unread badges."""
    __tablename__ = "channel_reads"
    __table_args__ = (UniqueConstraint("channel_id", "user_id", name="uq_channel_read"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    channel_id = Column(String(32), ForeignKey("channels.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    last_message_id = Column(String(32), default="")
    read_at = Column(DateTime, default=utcnow)


class PushSubscription(Base):
    """A browser/device push endpoint for Web Push notifications."""
    __tablename__ = "push_subscriptions"
    __table_args__ = (UniqueConstraint("endpoint", name="uq_push_endpoint"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    endpoint = Column(String(1024), nullable=False)
    p256dh = Column(String(512), default="")
    auth = Column(String(512), default="")
    user_agent = Column(String(255), default="")
    created_at = Column(DateTime, default=utcnow)
    last_used_at = Column(DateTime, nullable=True)
    failed_count = Column(Integer, default=0)


class SavedMessage(Base):
    """A message a user bookmarked for later."""
    __tablename__ = "saved_messages"
    __table_args__ = (UniqueConstraint("user_id", "message_id", name="uq_saved_message"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    message_id = Column(String(32), ForeignKey("messages.id"), nullable=False, index=True)
    saved_at = Column(DateTime, default=utcnow)


class Role(Base):
    """A global admin-panel role.

    Roles are deliberately separate from per-server member roles (owner /
    admin / member). They grant access to sections of the global Admin panel,
    not ownership of every server. Configured superadmins always have every
    permission and are the only accounts that can edit roles.
    """
    __tablename__ = "roles"

    id = Column(String(32), primary_key=True, default=gen_id)
    name = Column(String(64), unique=True, nullable=False, index=True)
    color = Column(String(16), default="#00e0ff")
    permissions = Column(Text, default="[]")  # JSON list of permission keys
    created_by = Column(String(32), ForeignKey("users.id"), default="")
    created_at = Column(DateTime, default=utcnow)


class UserRole(Base):
    """Which global roles are granted to a user."""
    __tablename__ = "user_roles"
    __table_args__ = (UniqueConstraint("user_id", "role_id", name="uq_user_role"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    role_id = Column(String(32), ForeignKey("roles.id"), nullable=False, index=True)
    granted_by = Column(String(32), ForeignKey("users.id"), default="")
    created_at = Column(DateTime, default=utcnow)


class AdminAction(Base):
    """Audit log: what global admins did in the admin panel."""
    __tablename__ = "admin_actions"

    id = Column(String(32), primary_key=True, default=gen_id)
    admin_id = Column(String(32), default="")
    admin_username = Column(String(32), default="")
    action = Column(String(64), default="", index=True)
    target = Column(String(160), default="")
    detail = Column(String(512), default="")
    created_at = Column(DateTime, default=utcnow, index=True)


class AppSetting(Base):
    """Small JSON-backed app settings that are not tied to one user.

    The credits page uses the ``credits`` key. Keeping this generic means
    future site-wide text can be added without another migration.
    """
    __tablename__ = "app_settings"

    key = Column(String(64), primary_key=True)
    value = Column(Text, default="")
    updated_at = Column(DateTime, default=utcnow)


class CutsceneTemplate(Base):
    """A reusable full-screen CSS moment for the admin panel.

    Built-in templates are seeded once.  Admins can duplicate them or create
    their own HTML/CSS templates; sent cutscenes keep a snapshot so later
    template edits never rewrite history.
    """
    __tablename__ = "cutscene_templates"

    id = Column(String(32), primary_key=True, default=gen_id)
    name = Column(String(64), unique=True, nullable=False, index=True)
    description = Column(String(255), default="")
    html = Column(Text, default="")
    css = Column(Text, default="")
    builtin = Column(Boolean, default=False)
    created_by = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow)


class Cutscene(Base):
    """One sent cutscene, with its audience and delivery window."""
    __tablename__ = "cutscenes"

    id = Column(String(32), primary_key=True, default=gen_id)
    template_id = Column(String(32), default="")
    template_name = Column(String(64), default="")
    title = Column(String(160), nullable=False)
    message = Column(Text, default="")
    html = Column(Text, default="")
    css = Column(Text, default="")
    audience = Column(String(16), default="all")  # all, users
    target_user_ids = Column(Text, default="[]")  # JSON list for audience=users
    duration_seconds = Column(Integer, default=0)  # 0 = until dismissed
    dismissible = Column(Boolean, default=True)
    status = Column(String(16), default="active", index=True)  # active, stopped
    created_by = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow, index=True)
    sent_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=True)


class CutsceneView(Base):
    """Per-user seen/dismissed state for a cutscene."""
    __tablename__ = "cutscene_views"
    __table_args__ = (UniqueConstraint("cutscene_id", "user_id", name="uq_cutscene_view"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    cutscene_id = Column(String(32), ForeignKey("cutscenes.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    seen_at = Column(DateTime, nullable=True)
    dismissed_at = Column(DateTime, nullable=True)


class Story(Base):
    """An admin-authored interactive story moment with branching choices.

    Drafts can be edited freely. Published stories are immutable snapshots so
    in-progress runs keep pointing at valid steps; admins duplicate a story to
    create a new variant. Completion can award a badge and show reward copy.
    """
    __tablename__ = "stories"

    id = Column(String(32), primary_key=True, default=gen_id)
    title = Column(String(160), nullable=False, default="")
    description = Column(Text, default="")
    status = Column(String(16), default="draft", index=True)  # draft, published, stopped
    audience = Column(String(16), default="all")  # all, users
    target_user_ids = Column(Text, default="[]")  # JSON list for audience=users
    reward_badge_id = Column(String(32), default="")
    reward_text = Column(String(255), default="")
    reward_link_label = Column(String(64), default="")
    reward_link_url = Column(String(500), default="")
    created_by = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow)
    published_at = Column(DateTime, nullable=True)
    stopped_at = Column(DateTime, nullable=True)


class StoryStep(Base):
    """One scene in a story. Choices are a JSON list of branch descriptors."""
    __tablename__ = "story_steps"

    id = Column(String(32), primary_key=True)  # generated on save; 32 hex chars
    story_id = Column(String(32), ForeignKey("stories.id"), nullable=False, index=True)
    position = Column(Integer, default=0)
    name = Column(String(64), default="")
    title = Column(String(160), default="")
    message = Column(Text, default="")
    html = Column(Text, default="")
    css = Column(Text, default="")
    template_id = Column(String(32), default="")
    template_name = Column(String(64), default="")
    choices = Column(Text, default="[]")  # JSON [{id,label,next_step_id}]
    created_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow)


class StoryRun(Base):
    """One user's progress through one published story."""
    __tablename__ = "story_runs"
    __table_args__ = (UniqueConstraint("story_id", "user_id", name="uq_story_run"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    story_id = Column(String(32), ForeignKey("stories.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    # in_progress, completed, dismissed
    status = Column(String(16), default="in_progress", index=True)
    current_step_id = Column(String(32), default="")
    visited_steps = Column(Text, default="[]")  # JSON list of entered step ids
    choices = Column(Text, default="[]")  # JSON log of picked choices
    reward_summary = Column(Text, default="{}")  # JSON snapshot of granted reward
    started_at = Column(DateTime, default=utcnow)
    updated_at = Column(DateTime, default=utcnow)
    completed_at = Column(DateTime, nullable=True)
    dismissed_at = Column(DateTime, nullable=True)


class Badge(Base):
    """A profile badge, including its generated pixel-art artwork.

    ``kind`` is ``early_member`` or ``invite`` for automatically awarded
    program badges, and ``manual`` for badges an admin creates and grants.
    """
    __tablename__ = "badges"

    id = Column(String(32), primary_key=True, default=gen_id)
    name = Column(String(64), unique=True, nullable=False, index=True)
    description = Column(String(255), default="")
    color = Column(String(16), default="#00e0ff")
    rarity = Column(String(16), default="common")  # common, rare, epic, legendary
    kind = Column(String(24), default="manual")     # manual, early_member, invite
    threshold = Column(Integer, default=0)          # accepted invites for invite badges
    auto_award = Column(Boolean, default=False)
    active = Column(Boolean, default=True)
    art_seed = Column(String(64), default="")
    pixels = Column(Text, default="[]")             # JSON 12x12 colour grid
    created_by = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow)


class UserBadge(Base):
    """Which badges a user has earned or been granted."""
    __tablename__ = "user_badges"
    __table_args__ = (UniqueConstraint("user_id", "badge_id", name="uq_user_badge"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    badge_id = Column(String(32), ForeignKey("badges.id"), nullable=False, index=True)
    source = Column(String(24), default="manual")  # manual, early_member, invite
    granted_by = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow)

    badge = relationship("Badge")


class BadgeExclusion(Base):
    """Admin revocation marker for an automatic badge.

    Without this, startup backfills would immediately re-award a badge an admin
    deliberately removed. Granting the badge again clears the marker.
    """
    __tablename__ = "badge_exclusions"
    __table_args__ = (UniqueConstraint("user_id", "badge_id", name="uq_badge_exclusion"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    badge_id = Column(String(32), ForeignKey("badges.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow)


class FeedbackSuggestion(Base):
    """A community improvement suggestion from a user."""
    __tablename__ = "feedback_suggestions"

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    title = Column(String(160), nullable=False)
    body = Column(Text, default="")
    category = Column(String(24), default="feature")
    status = Column(String(24), default="new", index=True)
    admin_note = Column(Text, default="")
    created_at = Column(DateTime, default=utcnow, index=True)
    updated_at = Column(DateTime, default=utcnow)


class FeedbackVote(Base):
    """One upvote per user per suggestion."""
    __tablename__ = "feedback_votes"
    __table_args__ = (UniqueConstraint("feedback_id", "user_id", name="uq_feedback_vote"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    feedback_id = Column(String(32), ForeignKey("feedback_suggestions.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    created_at = Column(DateTime, default=utcnow)


class Poll(Base):
    """A community feature poll."""
    __tablename__ = "polls"

    id = Column(String(32), primary_key=True, default=gen_id)
    question = Column(String(255), nullable=False)
    description = Column(Text, default="")
    options = Column(Text, default="[]")  # JSON list of {id, text}
    active = Column(Boolean, default=True)
    created_by = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow)
    closes_at = Column(DateTime, nullable=True)


class PollVote(Base):
    """One choice per user per poll; users can change their vote."""
    __tablename__ = "poll_votes"
    __table_args__ = (UniqueConstraint("poll_id", "user_id", name="uq_poll_vote"),)

    id = Column(String(32), primary_key=True, default=gen_id)
    poll_id = Column(String(32), ForeignKey("polls.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    option_id = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow)


class WeeklyUpdate(Base):
    """A weekly product update written and published from the admin panel."""
    __tablename__ = "weekly_updates"

    id = Column(String(32), primary_key=True, default=gen_id)
    title = Column(String(160), nullable=False)
    body = Column(Text, default="")
    week_of = Column(String(32), default="")
    published = Column(Boolean, default=False, index=True)
    published_at = Column(DateTime, nullable=True)
    created_by = Column(String(32), default="")
    created_at = Column(DateTime, default=utcnow)


class LoginCode(Base):
    """Single-use code generated by a superadmin to sign in as an account."""
    __tablename__ = "login_codes"

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    code_hash = Column(String(64), unique=True, nullable=False, index=True)
    # Snapshot of the target's token_version; session/password revocation
    # invalidates any code issued before it.
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    created_by = Column(String(32), default="")
    created_by_username = Column(String(64), default="")
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    used_ip = Column(String(64), default="")
    revoked_at = Column(DateTime, nullable=True)
    revoked_by = Column(String(64), default="")


class PasswordResetCode(Base):
    """Single-use code emailed to reset a forgotten password."""
    __tablename__ = "password_reset_codes"

    id = Column(String(32), primary_key=True, default=gen_id)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False, index=True)
    code_hash = Column(String(255), nullable=False)
    # Snapshot of the account's token_version; session/password revocation
    # invalidates any reset code issued before it.
    token_version = Column(Integer, nullable=False, default=0, server_default="0")
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime, nullable=True)
    attempts = Column(Integer, default=0)
    requested_ip = Column(String(64), default="")


class AuthRateLimit(Base):
    """Shared authentication-abuse counter/cooldown bucket.

    Rows store only HMAC bucket ids, never raw emails, usernames, codes or IPs.
    The authoritative limiter logic uses short SQLite ``BEGIN IMMEDIATE``
    transactions in ``app.auth_abuse``; this model exists so the table is
    created/verified by the normal schema tooling.
    """

    __tablename__ = "auth_rate_limits"

    id = Column(String(64), primary_key=True)
    action = Column(String(48), nullable=False, index=True)
    scope = Column(String(16), nullable=False)
    hits = Column(Integer, nullable=False, default=0, server_default="0")
    window_started_at = Column(Float, nullable=False, default=0, server_default="0")
    blocked_until = Column(Float, nullable=False, default=0, server_default="0")
    strike = Column(Integer, nullable=False, default=0, server_default="0")
    last_attempt_at = Column(Float, nullable=False, default=0, server_default="0")
    expires_at = Column(Float, nullable=False, default=0, server_default="0", index=True)
