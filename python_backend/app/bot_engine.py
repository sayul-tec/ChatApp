"""Server bot execution, safety checks, and message delivery.

A bot is a piece of Python source stored on a server. This module runs one
short-lived subprocess per incoming message, then applies the actions the
script requested. It deliberately does not import the WebSocket handler module
(which imports this one) and it never lets a bot message trigger another bot.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from typing import Any

from . import models, moderation, serializers
from .bot_safety import validate_source
from .config import BASE_DIR
from .database import SessionLocal
from .module_loader import LOADED_MODULES
from .ws_manager import manager, ws_payload

MESSAGE_NEW = 500
MESSAGE_DELETE = 502
MESSAGE_REACTION_ADD = 505
THREAD_UPDATE = 521

BOT_EXEC_TIMEOUT = 3.0
MAX_ACTIONS = 12
MAX_TEXT = 2000
MAX_LAST_ERROR = 2000
MAX_RUNS_PER_MINUTE = 30
MIN_SECONDS_BETWEEN_RUNS = 0.6
MAX_PURGE = 100
MAX_LOG_RUNS = 200
MAX_TEST_RUNS_PER_MINUTE = 20
TEST_MESSAGE_MAX = 4000

_MENTION_RE = re.compile(r"@([A-Za-z0-9_.\-]{1,64})")
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_tasks: set[asyncio.Task] = set()
_rate: dict[tuple[str, str], list[float]] = {}
_recent: dict[str, float] = {}
_test_rate: dict[str, list[float]] = {}
_semaphore: asyncio.Semaphore | None = None


def schedule_message(message_id: str) -> None:
    """Queue bot dispatch for a newly created message.

    Safe to call from both the WebSocket and REST send paths. The second call
    for the same message is ignored.
    """
    if not message_id:
        return
    now = time.monotonic()
    for key, seen in list(_recent.items()):
        if now - seen > 300:
            _recent.pop(key, None)
    if message_id in _recent:
        return
    _recent[message_id] = now
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return
    task = loop.create_task(dispatch_message(message_id))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)


async def dispatch_message(message_id: str) -> None:
    """Run every enabled bot on the server that owns this message."""
    db = SessionLocal()
    try:
        msg = db.query(models.Message).filter(models.Message.id == message_id).first()
        if not msg or msg.bot_id or not msg.channel_id:
            return
        channel = db.query(models.Channel).filter(models.Channel.id == msg.channel_id).first()
        if not channel or channel.type not in (0, 4):
            return
        server = db.query(models.Server).filter(models.Server.id == channel.server_id).first()
        if not server:
            return
        author = db.query(models.User).filter(models.User.id == msg.author_id).first()
        if not author or getattr(author, "is_bot", False):
            return
        bots = db.query(models.Bot).filter(
            models.Bot.server_id == server.id,
            models.Bot.enabled == True,  # noqa: E712
            models.Bot.deleted == False,  # noqa: E712
        ).order_by(models.Bot.created_at.asc()).all()
        if not bots:
            return
        base_context = _build_context(msg, author, channel, server)
        allowed, _reason = _incoming_allowed(base_context)
        if not allowed:
            return

        runnable = [bot for bot in bots if _rate_allow(bot.id, channel.id)]
        if not runnable:
            return

        results = await _run_bots(runnable, base_context)
        # Actions may delete or expire the trigger message and channel. Keep a
        # primitive snapshot for the run log before anything is applied.
        log_snapshot = {
            "message_id": msg.id,
            "content": (msg.content or "")[:500],
            "channel_id": channel.id,
            "author_id": author.id,
            "author_username": (author.username or "")[:64],
        }
        sent_total = 0
        for result in results:
            bot = db.query(models.Bot).filter(models.Bot.id == result["bot_id"]).first()
            if not bot or bot.deleted:
                continue
            errors = [str(e) for e in (result.get("errors") or []) if str(e).strip()]
            if result.get("error"):
                errors.insert(0, str(result["error"]))
            sent = 0
            bot_context = dict(base_context)
            bot_context["bot"] = _bot_payload(bot)
            action_logs: list[dict[str, Any]] = []
            for action in (result.get("actions") or [])[:MAX_ACTIONS]:
                entry = _describe_action(db, server, channel, action, bot_context)
                try:
                    sent += await _apply_action(
                        db, bot, action, msg, channel, server, bot_context
                    )
                except Exception as exc:  # noqa: BLE001 - one bad action must not stop the bot
                    errors.append(f"action failed: {type(exc).__name__}: {exc}")
                    entry["failed"] = True
                action_logs.append(entry)
            sent_total += sent
            matched = [str(item)[:160] for item in (result.get("matched") or [])][:20]
            bot.last_run_at = models.utcnow()
            if sent:
                bot.trigger_count = int(bot.trigger_count or 0) + sent
            bot.last_error = "\n".join(errors)[:MAX_LAST_ERROR] if errors else ""
            if matched or action_logs or errors:
                try:
                    _record_bot_run(
                        db, bot, log_snapshot, result,
                        action_logs, matched, errors,
                    )
                except Exception as exc:  # noqa: BLE001 - logging must not break chat
                    errors.append(f"log failed: {type(exc).__name__}: {exc}")
                    bot.last_error = "\n".join(errors)[:MAX_LAST_ERROR]
            db.commit()
    except Exception:
        # A background dispatch must never propagate into the chat loop.
        db.rollback()
    finally:
        db.close()


def _build_context(msg: models.Message, author: models.User,
                   channel: models.Channel, server: models.Server) -> dict[str, Any]:
    return {
        "message": {
            "id": msg.id,
            "content": msg.content or "",
            "reply_to_id": msg.reply_to_id or "",
            "created_at": serializers.to_iso(msg.created_at),
        },
        "author": {
            "id": author.id,
            "username": author.username,
            "name": author.username,
            "avatar_url": author.avatar_url or "",
        },
        "channel": {
            "id": channel.id,
            "name": channel.name,
            "type": channel.type,
            "is_thread": channel.type == 4,
            "parent_channel_id": channel.parent_id or "",
        },
        "server": {
            "id": server.id,
            "name": server.name,
        },
        "content": msg.content or "",
    }


def _bot_payload(bot: models.Bot) -> dict[str, Any]:
    return {
        "id": bot.id,
        "name": bot.name,
        "description": bot.description or "",
        "color": bot.color or "#00e0ff",
    }


def _rate_allow(bot_id: str, channel_id: str) -> bool:
    now = time.monotonic()
    bucket = _rate.setdefault((bot_id, channel_id), [])
    bucket[:] = [stamp for stamp in bucket if now - stamp < 60]
    if len(bucket) >= MAX_RUNS_PER_MINUTE:
        return False
    if bucket and now - bucket[-1] < MIN_SECONDS_BETWEEN_RUNS:
        return False
    bucket.append(now)
    return True


async def _run_bots(bots: list[models.Bot], context: dict[str, Any]) -> list[dict[str, Any]]:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(4)

    async def one(bot: models.Bot) -> dict[str, Any]:
        async with _semaphore:
            bot_context = dict(context)
            bot_context["bot"] = _bot_payload(bot)
            return await _run_bot(bot, bot_context)

    return await asyncio.gather(*(one(bot) for bot in bots))


async def _run_bot(bot: models.Bot, context: dict[str, Any]) -> dict[str, Any]:
    payload = json.dumps(
        {"source": bot.source or "", "context": context},
        ensure_ascii=False,
    ).encode("utf-8")
    started = time.perf_counter()

    def elapsed() -> int:
        return max(0, int((time.perf_counter() - started) * 1000))

    def done(actions: list, errors: list, matched: list | None = None) -> dict[str, Any]:
        return {
            "bot_id": bot.id,
            "actions": actions,
            "errors": errors[:20],
            "matched": matched or [],
            "duration_ms": elapsed(),
        }

    def call() -> subprocess.CompletedProcess[bytes]:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(
            [sys.executable, "-m", "app.bot_runner"],
            input=payload,
            capture_output=True,
            timeout=BOT_EXEC_TIMEOUT,
            cwd=str(BASE_DIR),
            env=env,
            creationflags=_CREATE_NO_WINDOW,
        )

    try:
        proc = await asyncio.to_thread(call)
    except subprocess.TimeoutExpired:
        return done([], [f"Bot took longer than {BOT_EXEC_TIMEOUT:g}s and was stopped"])
    except Exception as exc:  # noqa: BLE001 - spawn/runtime failure
        return done([], [f"Could not run bot: {type(exc).__name__}: {exc}"])

    if proc.returncode != 0:
        stderr = (proc.stderr or b"").decode("utf-8", "replace")[-MAX_LAST_ERROR:]
        return done([], [f"Bot process exited with {proc.returncode}: {stderr}".strip()])
    raw = (proc.stdout or b"").decode("utf-8", "replace").strip()
    if not raw:
        stderr = (proc.stderr or b"").decode("utf-8", "replace")[-MAX_LAST_ERROR:]
        return done([], [f"Bot returned no result. {stderr}".strip()])
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return done([], [f"Bot returned invalid output: {raw[:400]}"])
    actions = data.get("actions") or []
    if not isinstance(actions, list):
        actions = []
    errors = data.get("errors") or []
    if not isinstance(errors, list):
        errors = [str(errors)]
    matched = data.get("matched") or []
    if not isinstance(matched, list):
        matched = [str(matched)]
    return done(actions, errors, [str(item) for item in matched][:20])


async def _apply_action(db, bot: models.Bot, action: Any, trigger_msg: models.Message,
                        trigger_channel: models.Channel, server: models.Server,
                        context: dict[str, Any]) -> int:
    if not isinstance(action, dict):
        return 0
    action = _filter_action(action, context)
    if not action:
        return 0
    # A previous action in this run may have deleted the trigger message, so
    # capture its id before any commit expires the ORM instance.
    trigger_id = trigger_msg.id
    kind = str(action.get("type") or "").lower()
    if kind == "react":
        return await _apply_reaction(db, bot, action, trigger_id, server)
    if kind == "log":
        return 0
    if kind == "delete_message":
        return await _apply_delete_message(db, bot, action, trigger_msg, server)
    if kind == "purge":
        return await _apply_purge(db, bot, action, trigger_channel, server)
    if kind in {"mute", "unmute", "kick", "ban", "unban"}:
        return await _apply_member_action(db, bot, kind, action, server)
    if kind not in {"say", "reply", "send", "mention"}:
        return 0

    text = action.get("text")
    if not isinstance(text, str):
        text = str(text or "")
    text = _outgoing_text(text, context)
    if not text:
        return 0

    reference = action.get("channel") or bot.default_channel_id
    target = _resolve_channel(db, server, reference, trigger_channel)
    if not target or target.type not in (0, 4):
        return 0
    reply_to = trigger_id if kind == "reply" else ""
    msg = models.Message(
        channel_id=target.id,
        author_id=bot.created_by,
        bot_id=bot.id,
        content=text,
        reply_to_id=reply_to,
    )
    db.add(msg)
    db.commit()
    db.refresh(msg)

    member_ids = [row[0] for row in db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server.id
    ).all()]
    channel_meta = {
        "is_thread": target.type == 4,
        "parent_channel_id": target.parent_id or "",
        "thread_root_id": target.thread_root_id or "",
    }
    msg_d = serializers.message_to_dict(
        msg, db, "", for_ws=True, channel_meta=channel_meta,
    )
    msg_d["mentions"] = _mentioned_names(db, text, server.id)
    msg_d["server_id"] = server.id
    await manager.send_to_users(member_ids, ws_payload(MESSAGE_NEW, msg_d))
    if target.type == 4:
        await manager.send_to_users(member_ids, ws_payload(THREAD_UPDATE, {
            "thread": serializers.thread_summary(target, db),
            "channel_id": target.parent_id or "",
            "message_id": target.thread_root_id or "",
        }))
    return 1


async def _apply_reaction(db, bot: models.Bot, action: dict[str, Any],
                          trigger_id: str, server: models.Server) -> int:
    emoji = str(action.get("emoji") or "").strip()[:32]
    if not emoji:
        return 0
    existing = db.query(models.Reaction).filter(
        models.Reaction.message_id == trigger_id,
        models.Reaction.user_id == bot.created_by,
        models.Reaction.emoji == emoji,
    ).first()
    if existing:
        return 0
    db.add(models.Reaction(
        message_id=trigger_id,
        user_id=bot.created_by,
        emoji=emoji,
    ))
    db.commit()
    rows = db.query(models.Reaction).filter(
        models.Reaction.message_id == trigger_id,
        models.Reaction.emoji == emoji,
    ).all()
    member_ids = [row[0] for row in db.query(models.ServerMember.user_id).filter(
        models.ServerMember.server_id == server.id
    ).all()]
    await manager.send_to_users(member_ids, ws_payload(MESSAGE_REACTION_ADD, {
        "message_id": trigger_id,
        "emoji": emoji,
        "reaction": {
            "emoji": emoji,
            "count": len(rows),
            "me": False,
            "user_ids": [r.user_id for r in rows],
        },
        "user_id": bot.created_by,
    }))
    return 1


def _message_in_server(db, msg: models.Message, server: models.Server) -> bool:
    if not msg or not msg.channel_id:
        return False
    channel = db.query(models.Channel).filter(
        models.Channel.id == msg.channel_id,
        models.Channel.server_id == server.id,
    ).first()
    return channel is not None


def _message_is_protected(db, msg: models.Message, server: models.Server) -> bool:
    # Bot messages are allowed to be cleaned up even though their author_id
    # points at the bot owner (an ordinary not-null user row is required).
    if getattr(msg, "bot_id", ""):
        return False
    return moderation.is_protected_member(db, server, msg.author_id)


def _delete_message_rows(db, message_ids: list[str]) -> None:
    if not message_ids:
        return
    db.query(models.Attachment).filter(
        models.Attachment.message_id.in_(message_ids)
    ).delete(synchronize_session=False)
    db.query(models.Reaction).filter(
        models.Reaction.message_id.in_(message_ids)
    ).delete(synchronize_session=False)
    db.query(models.Message).filter(
        models.Message.id.in_(message_ids)
    ).delete(synchronize_session=False)


async def _broadcast_message_deletes(db, server: models.Server,
                                     deleted: list[tuple[str, str]]) -> None:
    if not deleted:
        return
    member_ids = moderation.member_ids(db, server.id)
    if not member_ids:
        return
    for message_id, channel_id in deleted:
        await manager.send_to_users(member_ids, ws_payload(MESSAGE_DELETE, {
            "message_id": message_id,
            "channel_id": channel_id,
            "dm_id": "",
        }))


async def _apply_delete_message(db, bot: models.Bot, action: dict[str, Any],
                                trigger_msg: models.Message,
                                server: models.Server) -> int:
    target_id = str(action.get("message_id") or "").strip() or trigger_msg.id
    target = db.query(models.Message).filter(models.Message.id == target_id).first()
    if not target or not _message_in_server(db, target, server):
        return 0
    if _message_is_protected(db, target, server):
        return 0
    deleted_id = target.id
    channel_id = target.channel_id or ""
    _delete_message_rows(db, [deleted_id])
    db.commit()
    await _broadcast_message_deletes(db, server, [(deleted_id, channel_id)])
    return 1


async def _apply_purge(db, bot: models.Bot, action: dict[str, Any],
                       trigger_channel: models.Channel,
                       server: models.Server) -> int:
    try:
        count = int(action.get("count") or 1)
    except (TypeError, ValueError):
        return 0
    count = max(1, min(count, MAX_PURGE))
    candidates = db.query(models.Message).filter(
        models.Message.channel_id == trigger_channel.id,
    ).order_by(models.Message.created_at.desc()).limit(count * 4).all()
    protected: dict[str, bool] = {}
    chosen: list[models.Message] = []
    for msg in candidates:
        if len(chosen) >= count:
            break
        if msg.is_pinned:
            continue
        if not msg.bot_id:
            if msg.author_id not in protected:
                protected[msg.author_id] = moderation.is_protected_member(
                    db, server, msg.author_id
                )
            if protected[msg.author_id]:
                continue
        chosen.append(msg)
    if not chosen:
        return 0
    ids = [msg.id for msg in chosen]
    deleted = [(msg.id, msg.channel_id or "") for msg in chosen]
    _delete_message_rows(db, ids)
    db.commit()
    await _broadcast_message_deletes(db, server, deleted)
    return len(ids)


async def _apply_member_action(db, bot: models.Bot, kind: str,
                               action: dict[str, Any],
                               server: models.Server) -> int:
    reference = action.get("user")
    reason = str(action.get("reason") or "").strip()[:200]

    if kind == "unban":
        target_user = moderation.resolve_user_reference(db, reference)
        if not target_user or moderation.is_protected_member(db, server, target_user.id):
            return 0
        ban = db.query(models.ServerBan).filter(
            models.ServerBan.server_id == server.id,
            models.ServerBan.user_id == target_user.id,
        ).first()
        if not ban:
            return 0
        db.delete(ban)
        db.commit()
        return 1

    user, member = moderation.resolve_member_reference(db, server.id, reference)
    if not user or not member:
        return 0
    if moderation.is_protected_member(db, server, user.id):
        return 0

    if kind == "mute":
        try:
            minutes = int(action.get("minutes") or 10)
        except (TypeError, ValueError):
            return 0
        moderation.set_member_mute(
            member, minutes, reason, f"Bot {bot.name}"[:64]
        )
        db.commit()
        await moderation.announce_member_update(server.id, user.id, member, db)
        return 1

    if kind == "unmute":
        moderation.clear_member_mute(member)
        db.commit()
        await moderation.announce_member_update(server.id, user.id, member, db)
        return 1

    if kind == "kick":
        db.delete(member)
        db.commit()
        await moderation.announce_member_removed(
            server.id, user.id, db, reason="kick", server_name=server.name
        )
        return 1

    if kind == "ban":
        existing = db.query(models.ServerBan).filter(
            models.ServerBan.server_id == server.id,
            models.ServerBan.user_id == user.id,
        ).first()
        if not existing:
            db.add(models.ServerBan(
                server_id=server.id,
                user_id=user.id,
                banned_by=bot.created_by,
            ))
        db.delete(member)
        db.commit()
        await moderation.announce_member_removed(
            server.id, user.id, db, reason="ban", server_name=server.name
        )
        return 1

    return 0


def _test_rate_allow(user_id: str) -> bool:
    now = time.monotonic()
    bucket = _test_rate.setdefault(user_id, [])
    bucket[:] = [stamp for stamp in bucket if now - stamp < 60]
    if len(bucket) >= MAX_TEST_RUNS_PER_MINUTE:
        return False
    bucket.append(now)
    return True


def _describe_action(db, server: models.Server, channel: models.Channel,
                     action: Any, context: dict[str, Any]) -> dict[str, Any]:
    """A short, safe description used by the test console and run logs."""
    if not isinstance(action, dict):
        return {"type": "?", "summary": "Invalid action", "blocked": True}
    kind = str(action.get("type") or "").lower()
    filtered = _filter_action(dict(action), context)
    if not filtered:
        return {
            "type": kind or "?",
            "summary": "Blocked by the trusted safety filter",
            "blocked": True,
        }

    if kind in {"say", "reply", "send", "mention"}:
        text = _outgoing_text(str(filtered.get("text") or ""), context)
        label = {"say": "Say", "reply": "Reply", "send": "Send", "mention": "Mention"}.get(kind, kind)
        if not text:
            return {"type": kind, "summary": f"{label} blocked by the outgoing filter", "blocked": True}
        where = str(filtered.get("channel") or "").strip()
        suffix = f" in {where}" if where else ""
        return {"type": kind, "text": text[:MAX_TEXT], "summary": f"{label}{suffix}: {text[:500]}"}

    if kind == "react":
        emoji = str(filtered.get("emoji") or "")
        return {"type": kind, "emoji": emoji, "summary": f"React with {emoji}"}

    if kind == "log":
        text = str(filtered.get("text") or "")[:500]
        return {"type": kind, "summary": f"Log: {text}"}

    if kind == "delete_message":
        message_id = str(filtered.get("message_id") or "").strip()
        target = f"message {message_id}" if message_id else "the triggering message"
        return {"type": kind, "message_id": message_id, "summary": f"Delete {target}"}

    if kind == "purge":
        count = int(filtered.get("count") or 1)
        return {
            "type": kind,
            "count": count,
            "summary": f"Purge up to {count} recent messages in #{channel.name}",
        }

    if kind in {"mute", "unmute", "kick", "ban", "unban"}:
        reference = str(filtered.get("user") or "")
        user = moderation.resolve_user_reference(db, reference)
        if kind == "unban":
            member = None
        else:
            _, member = moderation.resolve_member_reference(db, server.id, reference)
        allowed = bool(user) and not moderation.is_protected_member(db, server, user.id)
        if kind == "unban" and user:
            allowed = allowed and db.query(models.ServerBan).filter(
                models.ServerBan.server_id == server.id,
                models.ServerBan.user_id == user.id,
            ).first() is not None
        target = f"@{user.username}" if user else reference or "unknown user"
        label = {"mute": "Mute", "unmute": "Unmute", "kick": "Kick", "ban": "Ban", "unban": "Unban"}[kind]
        if kind == "mute":
            try:
                minutes = int(filtered.get("minutes") or 10)
            except (TypeError, ValueError):
                minutes = 10
            summary = f"{label} {target} for {minutes} min"
        else:
            summary = f"{label} {target}"
        if user and not allowed:
            summary += " (protected target - skipped)"
        elif not user:
            summary += " (not found - skipped)"
        data: dict[str, Any] = {
            "type": kind,
            "user": reference,
            "target": user.username if user else "",
            "allowed": allowed,
            "summary": summary,
        }
        return data

    return {"type": kind or "?", "summary": "Unsupported action", "blocked": True}


def _record_bot_run(db, bot: models.Bot, snapshot: dict[str, str],
                    result: dict[str, Any], actions: list[dict[str, Any]],
                    matched: list[str], errors: list[str]) -> None:
    row = models.BotRunLog(
        bot_id=bot.id,
        server_id=bot.server_id,
        channel_id=snapshot["channel_id"],
        message_id=snapshot["message_id"],
        trigger_user_id=snapshot["author_id"],
        trigger_username=snapshot["author_username"],
        content=snapshot["content"],
        matched=json.dumps(matched, ensure_ascii=False),
        actions=json.dumps(actions, ensure_ascii=False),
        errors="\n".join(errors)[:4000],
        status="error" if errors else "ok",
        duration_ms=max(0, int(result.get("duration_ms") or 0)),
    )
    db.add(row)
    db.flush()
    old = db.query(models.BotRunLog.id).filter(
        models.BotRunLog.bot_id == bot.id
    ).order_by(models.BotRunLog.created_at.desc()).offset(MAX_LOG_RUNS).all()
    if old:
        db.query(models.BotRunLog).filter(
            models.BotRunLog.id.in_([item[0] for item in old])
        ).delete(synchronize_session=False)


async def run_bot_test(db, server: models.Server, user: models.User,
                       source: str, message: str = "hello",
                       channel_id: str = "", bot_name: str = "Test bot",
                       default_channel_id: str = "") -> dict[str, Any]:
    """Run a bot against a fake message without applying any action."""
    if not _test_rate_allow(user.id):
        return {
            "ok": False, "error": "Too many test runs; wait a minute.",
            "errors": ["Too many test runs; wait a minute."],
            "actions": [], "matched": [], "duration_ms": 0,
        }
    error = validate_source(source or "")
    if error:
        return {"ok": False, "error": error, "errors": [error],
                "actions": [], "matched": [], "duration_ms": 0}

    content = str(message or "").strip()
    if not content:
        return {"ok": False, "error": "Enter a test message.",
                "errors": ["Enter a test message."],
                "actions": [], "matched": [], "duration_ms": 0}
    if len(content) > TEST_MESSAGE_MAX:
        return {"ok": False, "error": "Test message is too long.",
                "errors": ["Test message is too long."],
                "actions": [], "matched": [], "duration_ms": 0}

    channel = None
    ref = str(channel_id or default_channel_id or "").strip()
    if ref:
        channel = db.query(models.Channel).filter(
            models.Channel.server_id == server.id,
            models.Channel.type.in_((0, 4)),
        ).filter(
            (models.Channel.id == ref) | (models.Channel.name == ref.lstrip("#"))
        ).first()
        if not channel:
            return {"ok": False, "error": "Test channel not found.",
                    "errors": ["Test channel not found."],
                    "actions": [], "matched": [], "duration_ms": 0}
    if not channel:
        channel = db.query(models.Channel).filter(
            models.Channel.server_id == server.id,
            models.Channel.type == 0,
        ).order_by(models.Channel.position.asc()).first()
    if not channel:
        return {"ok": False, "error": "This server has no text channel to test in.",
                "errors": ["This server has no text channel to test in."],
                "actions": [], "matched": [], "duration_ms": 0}

    fake_msg = models.Message(
        id="test-message",
        channel_id=channel.id,
        author_id=user.id,
        content=content,
        reply_to_id="",
        created_at=models.utcnow(),
    )
    context = _build_context(fake_msg, user, channel, server)
    context["test"] = True
    context["bot"] = {
        "id": "test",
        "name": bot_name or "Test bot",
        "description": "",
        "color": "#00e0ff",
    }
    allowed, reason = _incoming_allowed(context)
    if not allowed:
        return {"ok": False, "error": reason or "The trusted incoming filter blocked this message.",
                "errors": [reason or "The trusted incoming filter blocked this message."],
                "actions": [], "matched": [], "duration_ms": 0}

    bot = models.Bot(
        id="test",
        server_id=server.id,
        name=bot_name or "Test bot",
        description="",
        source=source,
        enabled=True,
        color="#00e0ff",
        default_channel_id=channel.id,
        created_by=user.id,
    )
    result = await _run_bot(bot, context)
    errors = [str(item) for item in (result.get("errors") or []) if str(item).strip()]
    action_logs = [
        _describe_action(db, server, channel, action, context)
        for action in (result.get("actions") or [])[:MAX_ACTIONS]
    ]
    matched = [str(item)[:160] for item in (result.get("matched") or [])][:20]
    data = {
        "ok": not errors,
        "errors": errors,
        "actions": action_logs,
        "matched": matched,
        "duration_ms": max(0, int(result.get("duration_ms") or 0)),
        "channel_id": channel.id,
        "channel_name": channel.name,
        "input": content,
    }
    if errors:
        data["error"] = errors[0]
    return data


def _resolve_channel(db, server: models.Server, reference: Any,
                     fallback: models.Channel) -> models.Channel | None:
    ref = str(reference or "").strip()
    if not ref:
        return fallback
    query = db.query(models.Channel).filter(models.Channel.server_id == server.id)
    channel = query.filter(models.Channel.id == ref).first()
    if channel:
        return channel
    name = ref.lstrip("#").strip().lower()
    return query.filter(models.Channel.name == name).first()


def _mentioned_names(db, content: str, server_id: str) -> list[str]:
    wanted = {name.casefold() for name in _MENTION_RE.findall(content or "")}
    if not wanted:
        return []
    rows = db.query(models.User.username).join(
        models.ServerMember, models.ServerMember.user_id == models.User.id
    ).filter(models.ServerMember.server_id == server_id).all()
    found = []
    for (username,) in rows:
        if username and username.casefold() in wanted:
            found.append(username)
    return found


# ---------------------------------------------------------------------------
# Trusted safety module bridge
# ---------------------------------------------------------------------------

def _safety_module():
    return LOADED_MODULES.get("safety_filter")


def _incoming_allowed(context: dict[str, Any]) -> tuple[bool, str]:
    content = str(context.get("content") or "")
    if len(content) > 4000:
        return False, "message too long"
    module = _safety_module()
    fn = getattr(module, "filter_incoming", None) if module else None
    if callable(fn):
        try:
            result = fn(context)
        except Exception:
            result = None
        if isinstance(result, tuple) and len(result) >= 2:
            return bool(result[0]), str(result[1])
        if result is not None:
            return bool(result), ""
    return True, ""


def _outgoing_text(text: str, context: dict[str, Any]) -> str:
    module = _safety_module()
    fn = getattr(module, "filter_outgoing", None) if module else None
    filtered: Any = text
    if callable(fn):
        try:
            filtered = fn(text, context)
        except Exception:
            filtered = text
    if filtered is None or filtered is False:
        return ""
    if isinstance(filtered, tuple):
        filtered = filtered[0] if filtered else ""
    if not isinstance(filtered, str):
        filtered = str(filtered or "")
    from chatapp_bot.filters import clean

    return clean(filtered, max_length=MAX_TEXT)


def _filter_action(action: dict[str, Any], context: dict[str, Any]) -> dict[str, Any] | None:
    module = _safety_module()
    fn = getattr(module, "filter_action", None) if module else None
    if callable(fn):
        try:
            result = fn(action, context)
        except Exception:
            result = action
        if result is None or result is False:
            return None
        if isinstance(result, tuple):
            result = result[0] if result else None
        if isinstance(result, dict):
            return result
    return action
