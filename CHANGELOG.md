# Changelog

All notable changes to ChatApp. Newest first.

## 2026-12-31 - Ownership-gated emoji tokens, server folders and more ChatApp+ perks

### Added

- **Draggable server folders** in the server rail. Dragging one server onto
  another creates a folder containing both; dropping onto a server already in a
  folder adds or moves the dragged server into it. Folders can be renamed,
  collapsed, expanded and removed (removal leaves the servers joined and
  ungrouped). A folder with fewer than two servers dissolves automatically.
- Folder state is stored per user in the existing `app_settings` table under
  `server_folders_<user_id>` as JSON, so **no schema migration** is required.
  Server membership is re-checked on every read and write; only servers the
  user has joined can be grouped.
- Endpoints: `GET /api/v1/users/me/server-folders`,
  `POST /api/v1/users/me/server-folders/group`,
  `PATCH /api/v1/users/me/server-folders/{folder_id}` and
  `DELETE /api/v1/users/me/server-folders/{folder_id}`.
- Folder settings dialog (`#folderModal`) with name editing, collapse state,
  dissolve action, and a colour section. Free accounts see a locked ChatApp+
  upgrade panel; ChatApp+ members get preset swatches, a custom colour picker
  and a "use default" action.
- **More ChatApp+ perks**: coloured server folders (presets + custom colours),
  up to **25 server folders** instead of 5, golden animated usernames and Plus
  badges/accessories in the **member list**, and a glowing **ChatApp+ profile
  card**. Folder colours are only applied while ChatApp+ is active; the saved
  colour returns if Plus is renewed.
- Server member payloads now include public `shop_cosmetics` using a batched
  lookup, so member lists can render Plus badges, accessories and golden names.

### Fixed

- Manually typed custom-emoji tokens such as `[[sticker:asticker-fire]]` no
  longer bypass ownership. Message rendering now requires the viewer to own the
  pack containing the emoji; otherwise the token is replaced by a compact
  `🔒 Sticker` placeholder whose tooltip names the pack needed to unlock it,
  rather than exposing raw `[[sticker:...]]` text. Free starter packs still
  render for everyone, and buying a pack or activating ChatApp+ rerenders
  visible messages immediately.

### Changed

- Service-worker cache bumped to `chatapp-shell-v57`; SRI pins and asset
  versions updated to `app.js?v=53` and `style.css?v=45`.
- New isolated tests in `tests/test_server_folders.py` cover drag grouping,
  folder limits, Plus colours, expiry, membership pruning, member cosmetics and
  frontend hooks; `tests/test_shop.py` checks the ownership-gated token path and
  new folder UI hooks.

### Verification

- Full isolated backend suite: **90 passed, 2 warnings** using temporary
  databases, temporary env files and synthetic accounts.
- Isolated headless-Chrome/CDP smoke test (throwaway database, synthetic
  accounts, fresh profile) verified: an unowned typed `[[sticker:asticker-fire]]`
  shows the locked `🔒 Sticker` placeholder with the pack hint instead of raw
  token text while free static/animated tokens render; buying the Blazing
  Animated Pack replaces the placeholder with the animated fire emoji;
  drag-and-drop creates a folder, a third server can be dragged into it, free
  accounts see the locked colour panel, and Plus can rename, preset-colour
  (`#ff5fa2`) and custom-colour (`#12ab34`) the folder; member list/profile
  Plus styling and owner golden identity were also confirmed. The earlier Vault
  and gifting smoke test still passes end-to-end.
- `node --check web/app.js` passed. The live backend was not restarted during
  verification and no live database, `.env`, uploads or credentials were
  modified.

## 2026-12-31 - More ChatApp+ perks, exclusive Vault and giftable shop items

### Added

- **Gifting** for every paid shop item (themes, animated themes, emoji packs,
  animated packs, animated profile pics and accessories) plus **ChatApp+**
  itself. The Shop has a Gift button on eligible cards and on the ChatApp+
  banner. A gift dialog searches users by username (friends are listed first),
  supports an optional 160-character note, and shows recent sent/received gifts.
- Server-side `POST /api/v1/shop/gift` validates the recipient, blocks self-gifts,
  already-owned items and blocked accounts, calculates prices with the giver's
  ChatApp+ discount, deducts Coins from the giver and credits the recipient in
  one database commit. Gifted ChatApp+ extends the recipient's existing expiry
  by 30 days. Recipients get a `gift` notification (and live socket/push event)
  that refreshes their Shop state; clicking it opens the relevant Shop tab.
- **ChatApp+ Vault** tab with four exclusive items included free while Plus is
  active: **Plus Prime** animated theme, **Plus Golden Pack** (4 animated
  emojis), **Plus Crown Halo** animated profile frame and **Plus Crown**
  accessory. Vault items are not sold or giftable; they lock and unequip when
  Plus expires.
- Expanded **ChatApp+ benefits**: 25% off every paid shop item **and every gift
  you send** (including ChatApp+ gifts at 375 Coins instead of 500), 2× daily
  Coins (80 instead of 40), the ChatApp+ Vault, and a golden animated username
  alongside the existing badge and avatar glow. Plus members can gift ChatApp+
  at the discounted member price.

### Changed

- Gift history is stored inside the existing per-user `shop_user_<id>` JSON in
  `app_settings` (no schema migration). Logs are capped at 20 records and gift
  notes are whitespace-normalized and limited to 160 characters.
- Equipped Vault cosmetics are validated on load and cleared when ChatApp+
  expires; public profile cosmetics stop showing them immediately.
- Service-worker cache bumped to `chatapp-shell-v55`; SRI pins,
  `app.js?v=51` and `style.css?v=43` updated.

### Verification

- Full isolated backend suite: **85 passed, 2 warnings** using temporary
  databases, temporary env files and synthetic accounts.
- Isolated headless-Chrome/CDP smoke test (throwaway database, synthetic
  accounts, fresh profile) verified: seven Shop tabs; the Vault tab showing four
  locked items with new-plus perks in the banner; searching a user and gifting
  the Aurora Dusk theme (1,000 → 880 Coins; recipient ownership, gift log and
  notification confirmed through the API); activating ChatApp+ (380 Coins) and
  unlocking/equipping Plus Prime and Plus Crown; opening the Plus Golden Pack in
  the Animated emoji picker, inserting and sending a Vault emoji, and seeing the
  animated emoji plus golden `.shop-plus-name` author styling in chat; gifting
  ChatApp+ at the discounted 375-Coin price (balance 5 Coins) with recipient
  Plus activation, gift log and `plus_vault` gift notification confirmed.
- `node --check web/app.js` passed. The live backend was not restarted during
  verification and no live database, `.env` or uploads were modified.

## 2026-12-31 - Cosmetic shop, ChatApp+, safer daily rewards and 2FA fallback

### Added

- **Tabbed shop** with six categories: Themes, Animated Themes, Emoji Packs,
  Animated Emoji Packs, Animated Profile Pics and Accessories. It uses an in-app
  **Coins** currency (1,000 starting Coins); no real-money payment provider is
  configured and no payment details are collected.
- Custom emojis are sold as **multi-emoji packs**, not single items. Buying a
  pack unlocks all of its emojis; legacy single-emoji purchases map to the pack
  that now contains them.
- **ChatApp+** costs 500 Coins for 30 days and gives a server-enforced **25%
  discount on every paid item**, double daily Coins, an exclusive badge/glow
  and priority for future cosmetic drops.
- Shop state (wallet, inventory, equipped theme/frame/accessory, ChatApp+ and
  daily claim timing) is stored per user in existing `app_settings` JSON, so no
  database schema migration is required.
- The emoji picker now has **Emoji** and **Animated** tabs with owned emoji
  packs inside it, so pack emojis can be inserted directly from the composer
  without opening the shop. A free animated starter pack is owned by everyone,
  so animated emojis are usable immediately. Equipped profile frames,
  accessories and Plus status appear on profiles and message authors.
- When email 2FA delivery fails, the six-digit code is printed to the **local
  server console** (stderr) as a fallback. It is still never returned in the
  HTTP response except through the explicit test-only
  `CHATAPP_SHOW_2FA_CODES` opt-in. Keep the server console private.

### Changed

- Daily shop rewards now require a genuine 24-hour cooldown on both the UTC
  wall clock and the monotonic clock. Moving the computer date/time forward or
  backward is rejected, and the shop shows a locked cooldown state instead of
  granting extra Coins. A full OS reboot falls back to the wall-clock cooldown;
  offline local software cannot fully defend against an administrator who
  controls both the OS clock and local files.
- Fixed a shop preview rendering bug where the avatar initial variable shadowed
  itself and prevented the shop grid from rendering.
- Added a clearly labelled **Shop** button in the sidebar header and a **Shop**
  tab in the mobile bottom navigation (alongside the existing top-bar and
  profile Shop buttons).
- Service-worker cache bumped to `chatapp-shell-v54`; web asset SRI pins,
  `app.js?v=50` and `style.css?v=42` updated.

### Verification

- Backend test suite: **82 passed, 2 warnings** using temporary databases,
  synthetic credentials and isolated test clients.
- Isolated headless-Chrome/CDP smoke test on a throwaway database verified:
  the sidebar Shop button, all six tabs, pack cards with four-emoji previews,
  buying an emoji pack (balance 1,000 → 880 Coins), opening an owned pack
  directly in the emoji picker, all built-in emojis, the free animated pack in
  the Animated tab, inserting static and animated pack emojis without visiting
  the shop, sending them, and rendering the animated emoji in chat.

## 2026-11-18 - Community programs: badges, feedback, polls + weekly updates

### Added

- **Community hub** in the top bar and mobile menu with four tabs:
  **Feedback**, **Polls**, **Weekly updates** and **Badges**.
- **Feedback Program**: users can post improvement ideas, choose a category and
  upvote other suggestions. Admins review them, set a status (New, Reviewing,
  Planned, In progress, Shipped, Not planned), leave a note shown to the author,
  and delete spam.
- **Early Member** badge for the first 50 accounts. Existing accounts are
  backfilled on startup and new accounts are checked on registration.
- **Invite rewards**: accepted friend requests count as invites. Default reward
  badges unlock at 1, 5 and 10 accepted invites. Admins can still grant or
  revoke them manually.
- **Admin-created badges** with a generated 12x12 mirrored pixel-art emblem.
  Admins can create a badge, pick its colour and rarity, randomize its art,
  disable/enable it, and grant or revoke it for any user. Revoking an automatic
  badge now sticks across restarts until an admin grants it again.
- Badge pixel art appears on user profiles and in the **Badges** collection,
  with progress bars for locked invite rewards and an Early Access counter.
- **Community polls**: admins publish feature polls with 2-10 options; users
  vote, change their vote while the poll is open, and see live percentages.
- **Weekly updates**: admins write drafts, publish them with an optional week
  label, and publish/unpublish later. Publishing sends a notification to every
  active account and appears in the Community hub.
- New **Community** admin tab, gated by a new **community** admin permission
  (superadmins always have it).

### Changed

- User profiles can now be opened for yourself (tap your avatar) so you can see
  your own badges. Other profiles show their earned badges inline.
- Community notifications open the relevant hub tab (updates, badges or
  feedback) when clicked.
- Service-worker cache bumped to `chatapp-shell-v34` and `community.js` added
  to the offline shell.

## 2026-11-17 - Community layout + live IP presence

### Added

- The chat shell now follows the "Your Chat, Your Community" reference
  layout: server rail, a Communities column with every community and its
  channels, a Friends section, the active chat, and a mobile bottom navigation
  bar (Home, Chats, Notifications, Friends).
- Mobile gets an app top bar with the ChatApp brand, search and overflow menu.
  The Communities column stays visible beside the chat and can be collapsed
  from its header (or reopened from the top bar) when the chat needs more room.
- Chat headers show an avatar, the current channel/DM name and a subtitle with
  the community name and member count.
- Messages use the reference's bubble layout: other members on the left, your
  own messages on the right, colored author names, and a rounded composer with
  a circular send button. Reply quotes, reactions, threads, attachments, edits,
  deletes and role badges remain available inside the bubbles.

### Changed

- Communities are sorted by creation time and can be collapsed individually;
  clicking a channel in another community opens that community directly.
- The Communities column now appears only in server views. Home and direct
  messages show the DM list and Friends, while the Friends tab shows just
  friends and friend requests.
- The Friends section is shared by the community and direct-message views.
- The admin **IP** tab now displays live connection presence from
  `presence.effective_status` instead of the stored "chosen" status, so users
  who close the app show as offline while their last IP remains visible.
- Long display names and email usernames wrap inside message bubbles instead of
  pushing the message row past the chat edge on phones.
- The admin **IP** table becomes a stack of labelled cards on phones, so the
  username, IPv4/IPv6, source and live status stay readable without a wide
  horizontally clipped table.
- Service-worker cache bumped to `chatapp-shell-v31` so phones receive the new
  layout immediately.

## 2026-11-16 - Admin IP visibility

### Added

- Admin panel **IP** tab for superadmins and roles with the **Users**
  permission. It lists each username first, then the IPv4 and IPv6 addresses
  last observed by the server, plus the IP last-seen time and presence.
- User detail pages show the same IPv4/IPv6 values for admins.

### Changed

- Login, registration and app startup (`/users/me`) record the client address
  seen by the server, including common proxy headers (`CF-Connecting-IP`,
  `X-Real-IP`, `X-Forwarded-For`). IPv4-mapped IPv6 addresses are normalized to
  IPv4.
- Because the current srv.us SSH tunnel is raw TCP and cannot forward the real
  client address, the web client also looks up its public IPv4/IPv6 and reports
  it after login. Those values are marked **client-reported** in the IP tab;
  direct/LAN connections remain **server**-reported.
- Addresses are stored only for the admin view; they are not added to public
  user payloads.
- Service-worker cache bumped to `chatapp-shell-v25`.

## 2026-11-12 - Mobile layout fixes

### Fixed

- Mobile header no longer wraps the channel name or pushes action buttons off
  screen; less-used actions live in a compact "more" menu.
- The channel/DM sidebar and member drawer now open as proper mobile drawers
  with a tap-to-close backdrop, and they close automatically after choosing a
  conversation.
- Composer, message bubbles, attachment previews, voice notes and emoji picker
  fit narrow screens; message actions are reachable by tapping a message.
- Settings, search, inbox, thread, invite and admin modals use the full mobile
  viewport with scrollable tabs and tables.
- Safe-area padding for notched phones and a shorter composer placeholder.
- Mobile layout now applies to landscape phones and small tablets (up to
  1024px), not just portrait widths.
- App shell files are served with `Cache-Control: no-cache`, and the service
  worker is network-first, so phones receive layout updates immediately instead
  of staying on an old cached UI.
- Added **Refresh app** to the mobile "more" menu to clear the old app shell
  and reload if a phone is still stuck on a cached version.
- Added `/web/reset.html` as a one-visit escape hatch for phones stuck on an
  older service-worker cache; it now clears every Cache Storage entry for the
  origin, not only the known shell cache names. `/reset` serves the same page
  outside the `/web` service-worker scope, so an old worker cannot intercept it.
- Safe GET requests now retry through brief tunnel reconnects, and the boot,
  server and message loaders automatically retry with a "Reconnecting…" state
  instead of stopping on a half-loaded screen.
- Service-worker cache bumped to `chatapp-shell-v24`.

## 2026-10-28 - Notification controls

### Added

- **Notification settings** in Settings: choose all messages, mentions and
  keywords only, or nothing; add keyword alerts; set quiet hours; and turn
  browser push on or off.
- **Per-server and per-channel overrides**, so one busy server or channel can
  be muted without silencing everything else.
- **Quick mute** in the chat header cycles the current channel or DM between
  all messages, mentions/keywords, and muted.
- **Notification center** improvements: unread highlighting, click-to-jump to
  the message/channel/thread/DM, individual read state, and mark-all-read.
- Server-side notification delivery now honors preferences, keywords, mentions
  and per-scope mutes; quiet hours and push settings are applied on the device.
- Service-worker cache bumped to `chatapp-shell-v18`.

## 2026-10-27 — Rich attachments

### Added

- **Multiple attachments** per message in the web client, with per-file upload
  progress, remove buttons, and a 10-file limit.
- **Image previews** in chat plus a full-screen lightbox; click any image to
  zoom in.
- **Drag-and-drop and paste-to-upload** anywhere in the app/composer.
- **Voice notes**: record from the composer, see a live timer, then send the
  audio with its duration. Recordings are stored as normal attachments.
- **File cards** with type icons, sizes, download links, and inline video/audio
  players.
- Attachment `duration` is stored in the database and returned by both REST and
  WebSocket message payloads, so voice-note lengths survive reloads.
- WebSocket and REST message sends accept `attachments` lists (the legacy
  single `attachment` field still works).
- Service-worker cache bumped to `chatapp-shell-v17`.

## 2026-10-27 — Threads + inbox

### Added

- **Threads** in the web client: hover any message and press 🧵 to start a
  thread, or click the thread pill under a message to reopen it. Thread replies
  stay grouped and are backed by the existing channel/message APIs.
- **Threads drawer** in the chat header lists active threads for the current
  channel, with reply counts, last activity, mentions and unread badges.
- **Inbox** (📥) lists unread channels, threads and DMs across every server,
  with previews and mention badges. Click an item to jump straight there, or
  use **Mark all read**.
- Live WebSocket updates for thread creation/replies (`520`/`521`), and
  thread-aware unread counts in `/users/me/unread`.
- API requests bypass the browser cache (`cache: no-store`) so unread counts and
  thread histories never show stale data after a reconnect.
- Service-worker cache bumped to `chatapp-shell-v16`.

## 2026-10-27 — Role badges for everyone + invites return

### Added

- Global role badges are now visible to **all clients**, not just dev testing.
  A message author is shown as `net_fix` followed by each assigned role name in
  that role's color.
- Invite management is back in the web client. Open the 🔗 button in the chat
  header to create invite codes with optional expiry/use limits, copy them, and
  revoke them.
- The **＋** button in the server rail now offers both **Create a server** and
  **Join with an invite code**.
- The public link is back on the permanent srv.us tunnel:
  `https://2kgu4falq6bnehly336awymn64.srv.us`.
- Service-worker cache bumped to `chatapp-shell-v14`.

## 2026-10-27 — Dev-only role badges in chat

### Added

- Message authors now carry their global role badges. In chat, a name like
  `net_fix` is followed by the role name in that role's color.
- Role badges are intentionally **dev-testing only** for now: they render for
  the `dev_testing` account, in developer-mode LAN (`:8001`), or when
  `localStorage.chatapp_role_tags = "1"` is set for local testing. Normal
  localhost and public-tunnel clients do not show them.
- Message history, search, pinned messages, DMs and live WebSocket messages all
  include the role data.
- Service-worker cache bumped to `chatapp-shell-v13`.

## 2026-10-27 — Admin roles + profile reset

### Added

- **Admin panel → Roles** (visible to configured superadmins): create, edit,
  delete and color-code global roles, grant or revoke them per user, and choose
  which Admin-panel sections each role unlocks (users, servers, messages,
  devices, broadcast, events, audit, backup).
- Role assignments are additive. A user with a role can open the Admin panel
  and only sees the tabs their permissions allow; the API enforces the same
  permissions on every request.
- **Settings → Profile → Reset to default** clears the avatar, custom status and
  chosen presence, while leaving username and email untouched.
- Role create/update/delete/grant/revoke actions are recorded in the Admin audit
  log.

### Security

- Only configured superadmins (`CHATAPP_SUPERADMINS`, default `net_fix` and
  `dev_testing`) can create or edit roles, preventing role holders from
  escalating their own permissions. Dev Lab access remains limited to
  `dev_testing`.
- Service-worker cache bumped to `chatapp-shell-v12`.

### Audit note

- The `wv3admin` entries from 2026-10-24 are from a global admin account
  (`b5db3dc61a844457a961b3f3da32d02e`) that no longer exists in the users table
  (deleted or renamed). The actions were server kick/ban operations on the
  public **ChatApp** room.

## 2026-10-25 — 2FA codes stay private

### Security

- Normal email 2FA codes are no longer returned to the client, so they cannot
  appear on screen. Only the fixed `dev_testing` code (`424242`) is displayed;
  the web and Qt clients also require `code_never_expires` before rendering any
  code.
- If SMTP delivery fails, the API reports `delivery_failed` and a generic hint.
  The code is printed to the server console only, for an administrator to
  retrieve if needed.
- `CHATAPP_SHOW_2FA_CODES=1` is an explicit, off-by-default test-only opt-in
  that lets automated suites read codes from the API. Do not set it on a real
  server.

### Web / desktop

- The login, resend, account email-2FA setup, account reactivation and sudo
  confirmation flows all use the same rule: display a code only for the
  developer account.
- Service-worker cache bumped to `chatapp-shell-v11`.

## 2026-10-25 - dev_testing: admin panel + experimental Dev Lab

### Added

- `dev_testing` is now a global superadmin, so the account can open the **Admin
  panel** (Dashboard, Users, Servers, Messages, Devices, Audit, Backup,
  Broadcast and Events) just like `net_fix`.
- **Dev Lab** tab (visible only to the developer account) with:
  - server diagnostics: version, Python/platform, PID, uptime, online users,
    WebSocket socket count, database counts and live-event state
  - experimental client toggles: WebSocket inspector overlay, connection/event
    HUD, compact message density, extra cyan glow and low-latency mode
    (no CSS animations)
  - actions: reconnect WebSocket, clear service-worker cache and reload, copy
    diagnostics, send a test notification and reset every live event
- New developer-only API (`/api/v1/dev/*`, gated by `is_developer`):
  `GET /status`, `POST /events/reset`, `POST /notify`.
- `/users/me` and `/admin/me` expose `is_developer`; the web client shows a
  cyan **DEV** badge and a Dev Lab button for the account.
- Live events gained `events.reset_state()` and the connection manager gained a
  socket counter for the diagnostics panel.

### Developer account

- Username: `dev_testing`
- Password: `dev_testing`
- 2FA code: `424242` (fixed, never expires)
- The account is included in `SUPERADMIN_USERNAMES` by default. Remove it from
  `CHATAPP_SUPERADMINS` before exposing the server to untrusted users.
- Developer mode now points at `http://26.190.115.71:8001`, a small TCP proxy
  (`tunnels/lan_proxy.py`) that forwards to the backend on
  `127.0.0.1:8000`. Python 3.14's `pythonw.exe` already has a Public inbound
  firewall rule; the backend's Python 3.11 rule is Private-only.

### Web

- Service-worker cache bumped to `chatapp-shell-v10` so the new Dev Lab assets
  apply on the next load.
- Dev-only overlays are inert for every other account; the experimental flags
  live in `localStorage` and are applied only while `dev_testing` is signed in.

## 2026-10-25 — Live events: shared songs player + rickroll

### Added

- **Admin panel → Events** tab (superadmins only). Two live events:
  - **Songs** — paste a YouTube video or playlist link (or bare ID) and start it on
    every connected client. Choose **Repeat when it ends** or leave it off to play
    through once and stop. On clients the audio runs **in the background** (hidden
    YouTube embed), so it never covers the chat; the admin panel shows what is playing.
  - **Rickroll** — sends a one-shot, dismissible YouTube overlay with “Never Gonna
    Give You Up” to everyone online. The admin can stop it remotely.
- `GET /api/v1/events` returns the current songs state so clients that reload or log in
  re-join automatically. Admin controls live under `POST /api/v1/admin/events/*` and
  are recorded in the audit log.
- New additive WebSocket messages: `820` (songs state) and `821` (rickroll play/stop).
  Older desktop clients ignore them.

### Changed

- Service-worker cache bumped to `chatapp-shell-v8`; the web client now calls
  `registration.update()` on load and a newly deployed worker reloads open clients, so
  shell updates apply without a manual hard refresh.

### Networking

- The backend now listens on **0.0.0.0:8000**, so LAN clients and developer mode can
  reach it directly. Normal desktop traffic still uses `http://127.0.0.1:8000`; developer
  mode reads the LAN origin from `build/server.lan.txt`.
- Remote users use the public tunnel documented in `build/server.public.txt`. The old
  `https://2kgu4falq6bnehly336awymn64.srv.us` URL is stale while the tunnel is being
  replaced.

## 2026-10-25 — Presence: last status restored, 15 s grace, manual offline

### Changed

- Users keep the status they chose (`online`, `idle`, `dnd`, `invisible`) when they
  reconnect; the server no longer resets everybody to "online" on connect.
- Disconnects now have a **15-second grace period**: reloads, network blips and app
  restarts no longer flash the user offline for everyone. If they reconnect inside the
  window nothing is announced; after 15 seconds without a socket they show as offline.
- **Offline** is now an explicit choice in the web client's status menu (stored as
  `invisible`), so a user can appear offline while still connected. The choice survives
  reconnects.
- The web client no longer forces `online` when its socket opens — presence is decided
  by the server.
- Fixed the WebSocket presence handler (op 703) writing to a detached SQLAlchemy user,
  which meant status changes over the socket were never saved.
- Member / DM / friend dots are now colour-coded (online green, idle yellow, dnd red)
  and carry a status tooltip.

### Desktop

- The embedded web client now uses a persistent Qt WebEngine profile
  (`ChatAppShell`) instead of Qt's off-the-record default, so the login session,
  localStorage and service worker survive app restarts. The first launch after this
  change asks for the password once.

### Notes

- Service-worker cache bumped to `chatapp-shell-v5`; reload the web client (F5) to pick
  up the new JavaScript.

## 2026-10-24 — Desktop app now opens the web client

### Changed

- The Windows desktop app (`ChatAppClient.exe`) now opens the **same interface as the web
  version**: it embeds the real web client (`<server>/web/`) in a native window (Qt WebEngine),
  so the desktop app and the browser client look and behave identically.
- The classic native interface is still included and one shortcut away:
  **Interface → Classic desktop interface** (`Ctrl+Shift+C`), or start with `--classic`.
  From the classic interface, **Interface → Web interface** (`Ctrl+Shift+W`) goes back.
  The last choice is remembered (`ui_mode` in settings).
- `--web` forces the web shell on startup.

### Added (desktop web shell)

- Native menu bar: Reload (`F5`), Open in browser, Quit (`Ctrl+Q`), zoom
  (`Ctrl+=` / `Ctrl+-` / `Ctrl+0`), Fullscreen (`F11`), Always on top, About, and
  Developer tools (developer mode only).
- Microphone, camera, clipboard and notification permissions are granted automatically
  for the app's own origin only (needed for 1:1 calls and copy/paste in the web client).
- HTML5 notifications from the web client appear as native Windows tray notifications;
  clicking one focuses the window.
- If the server can't be reached (e.g. the srv.us tunnel is reconnecting), a friendly
  retry page appears with **Retry now**, **Open in browser** and **Use the classic
  interface**; it retries automatically every 8 seconds.
- External links in chat open in the system browser instead of replacing the app.
- Window geometry is saved and restored, like the classic interface.

### Packaging

- CMake now links `Qt6::WebEngineWidgets`; windeployqt ships Qt WebEngine
  (`QtWebEngineProcess.exe`, resources, `qtwebengine_locales`).
- MSVC builds with `/utf-8`, so strings with em dashes/ellipses render correctly.

### Notes

- Voice/video calls work through the embedded browser like on the web. Screen sharing
  (`getDisplayMedia`) may not be available inside the embedded browser — use the web
  client in a normal browser for screen share.
- The classic native interface still ignores call signaling, as before.

## 2026-10-24 — Full web client, WebRTC calls, PWA, and the "scion" `/ai` command

### Added

**Web chat client — complete feature set** (`web/`)
- Unread badges on the server rail, channel list and DM list (kept in sync with the server)
- Browser notifications when the tab is in the background (enable/test in Settings → Notifications)
- Message tools on hover: reply, edit, delete, and quick reactions
- Reply quotes — click one to jump to the original message (works across search too)
- Emoji reactions with chips (click to toggle) plus a full emoji picker in the composer
- Attachments: upload images, video, audio and files (up to 10 MB) with inline previews
- Message search across all servers and DMs; click a result to jump straight to that message
- Load older history: scroll to the top of a channel/DM to pull in earlier messages
- Friends: friend list, incoming/outgoing requests with accept/reject, request badge,
  and profile cards (message, add/remove friend, block/unblock) from any username or avatar
- Settings: profile (username, email, custom status, status, avatar upload), password change,
  trusted/remembered devices (revoke one or all others), notification permissions
- Admin panel additions: Audit tab (admin action log), Backup tab (download the database +
  all uploads as a ZIP), user detail view, and per-server member management (kick/ban/unban)

**Calls — 1:1 voice, video and screen share between web users**
- Call buttons in any 1:1 DM: voice call, video call, or call while sharing your screen
- Incoming call modal with accept/decline, ringtone, ring timeout and busy handling
- In-call bar with mute, camera on/off, screen-share toggle and a call timer
- WebRTC "perfect negotiation" over the existing chat socket; Google STUN used for NAT traversal

**PWA**
- Installable app (manifest + service worker + icons); the app shell is cached so it still
  opens offline, while the API, uploads and websockets always go to the network

**"scion" — the `/ai` command**
- Type `/ai <question>` in any chat: it is sent as a **command**, not a chat message
- The question **and** the answer are visible only to the person who asked —
  never broadcast to others, never stored for anyone else
- The question runs on OpenCode (the local CLI) and the answer is shown as assistant
  **scion** with an "only you can see this" tag
- Rate-limited (10 s per user), 1500-character question cap, 5-minute answer timeout,
  at most 2 questions running at once
- Optional environment overrides: `CHATAPP_OPENCODE_CMD`, `CHATAPP_AI_TIMEOUT`

### Changed

- WebSocket protocol grew additively (desktop clients ignore the new types):
  - `800–806` — call signaling relay (invite / accept / decline / end / SDP / ICE / state)
  - `810` AI_ASK, `811` AI_ANSWER — the scion bridge
- New/updated HTTP endpoints: unread counts (`GET /users/me/unread`), mark-read
  (`POST /channels/{id}/read`, `POST /dms/{id}/read`), anchored history (`?anchor=`, `?before=`),
  admin audit (`GET /admin/audit`), backup (`GET /admin/backup`), user detail
  (`GET /admin/users/{id}/detail`), server moderation (members / kick / ban / unban / bans)
- `app/ai_bot.py`: new OpenCode CLI bridge (subprocess, clean output parsing, concurrency cap)
- `web/index.html` + `web/style.css`: full new web UI (dark theme + cyan accent, responsive
  under 900 px), composer hint for `/ai`, scion ephemeral-block styling

### Known limits

- Calls are **web-to-web only and 1:1** — the desktop app cannot answer calls (it ignores the
  signaling types), and there is no TURN server, so extremely strict NATs may fail to connect.
  Screen share uses the browser's `getDisplayMedia` (Chrome/Edge/Firefox work best).
- "scion" is not a registered account — it never shows up in user or online lists, and the
  `/ai` command currently exists in the web client only.
- `/ai` answers are ephemeral by design: they live in the tab's memory (per conversation)
  and disappear when the page is reloaded.
