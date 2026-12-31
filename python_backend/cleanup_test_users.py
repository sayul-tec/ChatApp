"""Remove auto-generated test accounts and everything they left behind.

The test suites register real accounts against the production DB, and the
"ChatApp" public room adds every registration to its member list - so junk
test accounts pile up in the app. Run this after any test batch:

    venv\\Scripts\\python.exe cleanup_test_users.py

It keeps every account with a normal email (gmail etc.) and deletes the rest
plus their messages, DMs, friendships, invites and test servers. If a test
account owns the public room, ownership moves to the oldest real account.
It also sweeps DMs left with fewer than 2 real participants.
"""
import sqlite3

DB = "chat.db"
# Every test suite uses one of these email domains.
JUNK_EMAILS = ("%@test.com", "%@example.com", "%@t.com", "%@no-such-mail-domain-%")


def main():
    con = sqlite3.connect(DB, timeout=30)
    con.row_factory = sqlite3.Row
    cur = con.cursor()

    tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'")}

    def has(*names):
        return all(n in tables for n in names)

    def qm(items):
        return ",".join("?" for _ in items)

    def run(sql, params=()):
        cur.execute(sql, params)
        return cur.rowcount

    def delete_in(table, col, items):
        """DELETE FROM table WHERE col IN items - no-op on empty lists."""
        if items and has(table):
            run(f"DELETE FROM {table} WHERE {col} IN ({qm(items)})", items)

    where = " OR ".join("email LIKE ?" for _ in JUNK_EMAILS)
    junk = [r[0] for r in cur.execute(f"SELECT id FROM users WHERE {where}", JUNK_EMAILS)]
    real = [r[0] for r in cur.execute(
        f"SELECT id FROM users WHERE NOT ({where}) ORDER BY created_at", JUNK_EMAILS)]

    if junk:
        print(f"Deleting {len(junk)} test accounts, keeping {len(real)} real ones...")
    else:
        print(f"No test accounts found (keeping {len(real)} real ones).")

    # 1. Servers owned by test accounts (never the public room).
    junk_servers = []
    if junk:
        junk_servers = [r[0] for r in cur.execute(
            f"SELECT id FROM servers WHERE owner_id IN ({qm(junk)}) AND COALESCE(is_public, 0) = 0", junk)]

    # 2. If a test account owns the public room, hand it to the oldest real account.
    if junk and real:
        pub = cur.execute(
            f"SELECT id FROM servers WHERE is_public = 1 AND owner_id IN ({qm(junk)})", junk).fetchone()
        if pub:
            new_owner = real[0]
            run("UPDATE servers SET owner_id = ? WHERE id = ?", (new_owner, pub[0]))
            if has("server_members"):
                run("UPDATE server_members SET role = 'owner' WHERE server_id = ? AND user_id = ?",
                    (pub[0], new_owner))
            print(f"  public room ownership -> real account {new_owner[:8]}...")

    # 3. Broken DMs: fewer than 2 real participants (test-only or emptied out).
    dms = [r[0] for r in cur.execute("SELECT id FROM dms")]
    doomed_dms = []
    if dms and has("dm_participants"):
        for dm in dms:
            if junk:
                alive = cur.execute(
                    f"SELECT COUNT(*) FROM dm_participants WHERE dm_id = ? AND user_id NOT IN ({qm(junk)})",
                    [dm] + junk).fetchone()[0]
            else:
                alive = cur.execute(
                    "SELECT COUNT(*) FROM dm_participants WHERE dm_id = ?", (dm,)).fetchone()[0]
            if alive < 2:
                doomed_dms.append(dm)

    # 4. Message ids to delete: by test authors, in test-server channels, in doomed DMs.
    msgs = set()
    if junk:
        msgs |= {r[0] for r in cur.execute(
            f"SELECT id FROM messages WHERE author_id IN ({qm(junk)})", junk)}
    if junk_servers and has("channels"):
        chan_ids = [r[0] for r in cur.execute(
            f"SELECT id FROM channels WHERE server_id IN ({qm(junk_servers)})", junk_servers)]
        if chan_ids:
            msgs |= {r[0] for r in cur.execute(
                f"SELECT id FROM messages WHERE channel_id IN ({qm(chan_ids)})", chan_ids)}
    if doomed_dms:
        msgs |= {r[0] for r in cur.execute(
            f"SELECT id FROM messages WHERE dm_id IN ({qm(doomed_dms)})", doomed_dms)}
    msgs = list(msgs)

    # Safety report: messages written by a REAL account that will be removed
    # (expected only inside chats with test accounts / test servers).
    if msgs and junk:
        keep_out = cur.execute(
            f"SELECT COUNT(*) FROM messages WHERE id IN ({qm(msgs)}) AND author_id NOT IN ({qm(junk)})",
            msgs + junk).fetchone()[0]
        if keep_out:
            print(f"  note: {keep_out} real-authored message(s) inside test chats will go too")

    # 5. Dependents first, then the messages.
    n_msgs = 0
    if msgs:
        delete_in("attachments", "message_id", msgs)
        delete_in("reactions", "message_id", msgs)
        if has("messages"):
            n_msgs = run(f"DELETE FROM messages WHERE id IN ({qm(msgs)})", msgs)
    if junk:
        delete_in("reactions", "user_id", junk)

        # 6. Rows tied directly to test user ids.
        for table, col in (
            ("dm_reads", "user_id"), ("dm_participants", "user_id"),
            ("friend_requests", "from_user_id"), ("friend_requests", "to_user_id"),
            ("friendships", "user_a_id"), ("friendships", "user_b_id"),
            ("blocks", "user_id"), ("blocks", "blocked_user_id"),
            ("notifications", "user_id"), ("server_bans", "user_id"), ("server_bans", "banned_by"),
            ("trusted_devices", "user_id"), ("chat_locks", "user_id"), ("chat_clears", "user_id"),
            ("server_invites", "created_by"), ("server_members", "user_id"),
        ):
            delete_in(table, col, junk)

    # 7. Finish off broken DMs, then the test servers.
    if doomed_dms:
        delete_in("dm_participants", "dm_id", doomed_dms)
        delete_in("dm_reads", "dm_id", doomed_dms)
        delete_in("dms", "id", doomed_dms)

    if junk_servers:
        for table in ("server_invites", "server_bans", "server_members", "channels"):
            delete_in(table, "server_id", junk_servers)
        delete_in("servers", "id", junk_servers)

    # 8. The accounts themselves.
    n_users = 0
    if junk:
        n_users = run(f"DELETE FROM users WHERE id IN ({qm(junk)})", junk)
    con.commit()

    # Report.
    left = cur.execute("SELECT COUNT(*) FROM users").fetchone()[0]
    print(f"  deleted: {n_users} accounts, {len(junk_servers)} test servers, "
          f"{n_msgs} messages, {len(doomed_dms)} broken DMs")
    print(f"  accounts left: {left}")
    pub = cur.execute("SELECT id, name FROM servers WHERE is_public = 1").fetchone()
    if pub:
        members = [r[0] for r in cur.execute(
            "SELECT u.username FROM server_members m JOIN users u ON u.id = m.user_id "
            "WHERE m.server_id = ? ORDER BY u.username", (pub[0],))]
        print(f"  public room '{pub[1]}' members: {', '.join(members)}")


if __name__ == "__main__":
    main()
