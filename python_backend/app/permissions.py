
"""Permission helpers shared by routers and websocket handlers."""
import json

from . import config

# Global admin-panel capabilities. A role can contain any subset of these.
# Configured superadmins (CHATAPP_SUPERADMINS) always have every capability.
ROLE_PERMISSIONS = {
    "users": "Manage users",
    "servers": "Manage servers and members",
    "messages": "Moderate messages",
    "devices": "Manage remembered devices",
    "broadcast": "Send broadcasts",
    "events": "Run live events",
    "community": "Manage badges, feedback, polls and updates",
    "audit": "View the audit log",
    "backup": "Download backups",
}


def is_superadmin(user) -> bool:
    """True for explicitly configured global admins.

    Global admins act as the owner on every server and can open the
    admin panel (`/api/v1/admin/*`, and the Admin tab in the web client).
    Configured with CHATAPP_SUPERADMINS (comma-separated usernames); there
    are no built-in default superadmin accounts.
    """
    return bool(user) and getattr(user, "username", "") in config.SUPERADMIN_USERNAMES


def is_developer(user) -> bool:
    """Always false: the fixed developer account and bypass were retired."""
    return False


def is_undeletable_account(user) -> bool:
    """Dev/testing account that can be deactivated but never deleted."""
    return bool(user) and config.UNDELETABLE_USERNAME and \
        getattr(user, "username", "") == config.UNDELETABLE_USERNAME


def _role_permission_set(role) -> set[str]:
    """Parse a role's JSON permission list, ignoring unknown/legacy keys."""
    try:
        raw = json.loads(getattr(role, "permissions", "") or "[]")
    except (TypeError, ValueError):
        return set()
    if not isinstance(raw, list):
        return set()
    return {str(p) for p in raw if str(p) in ROLE_PERMISSIONS}


def user_roles(db, user) -> list:
    """All global Role rows assigned to this user (alphabetically by name)."""
    if not user or not getattr(user, "id", ""):
        return []
    from . import models  # local import avoids a models <-> permissions cycle
    return (
        db.query(models.Role)
        .join(models.UserRole, models.UserRole.role_id == models.Role.id)
        .filter(models.UserRole.user_id == user.id)
        .order_by(models.Role.name.asc())
        .all()
    )


def user_permissions(db, user) -> set[str]:
    """Effective admin-panel permissions for a user.

    Configured superadmins get every permission. Everyone else gets the union
    of the permissions on their assigned roles. Roles never grant the developer
    account's Dev Lab access and never make someone a server owner.
    """
    if is_superadmin(user):
        return set(ROLE_PERMISSIONS)
    permissions: set[str] = set()
    for role in user_roles(db, user):
        permissions |= _role_permission_set(role)
    return permissions


def is_admin_user(db, user) -> bool:
    """True when the user may open the Admin panel at all."""
    return is_superadmin(user) or bool(user_permissions(db, user))


def has_permission(db, user, permission: str) -> bool:
    """True when the user may use one Admin-panel section."""
    return is_superadmin(user) or permission in user_permissions(db, user)
