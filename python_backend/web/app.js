/* ChatApp web client - talks to the same FastAPI backend as the desktop app. */
"use strict";

const API = "/api/v1";
const $ = (id) => document.getElementById(id);

const QUICK_REACT = ["👍", "❤️", "😂", "🎉", "😮", "😢", "🔥", "✅"];
const EMOJIS = ("😀 😄 😁 😂 🤣 😊 😍 😘 😎 🤔 😴 😢 😭 😡 🤯 🥳 👍 👎 👏 🙌 🤝 🙏 💪 " +
  "❤️ 🧡 💛 💚 💙 💜 🖤 🤍 💔 ✨ ⭐ 🔥 🎉 🎊 🎁 💡 ✅ ❌ ⚠️ ❓ ❗ 📌 📎 🖥 🎥 🎙 📞 📵").split(" ");
const MAX_ATTACHMENTS = 10;
const MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024;

const BOT_TEMPLATE = `from chatapp_bot import listen, reply

@listen.keyword("hello")
def hello(ctx):
    reply("Hello " + ctx.author_name + "!")
`;

const BOT_TEMPLATES = {
  hello: {
    label: "Hello keyword",
    source: BOT_TEMPLATE,
  },
  ping: {
    label: "Ping command",
    source: `from chatapp_bot import listen, reply

@listen.command("ping")
def ping(ctx):
    reply("Pong! " + ctx.now.strftime("%H:%M:%S") + " UTC")
`,
  },
  help: {
    label: "Help menu",
    source: `from chatapp_bot import listen, reply

COMMANDS = [
    "!ping — check that I am awake",
    "!rules — show the rules",
]

@listen.command("help")
def help_menu(ctx):
    reply("Commands:\\n" + "\\n".join(COMMANDS))
`,
  },
  react: {
    label: "Auto-reaction",
    source: `from chatapp_bot import listen, react

@listen.keyword("nice")
def nice(ctx):
    react("🔥")
`,
  },
  clean: {
    label: "Delete + reply",
    source: `from chatapp_bot import delete_message, listen, reply

@listen.command("clean")
def clean(ctx):
    delete_message()
    reply("Removed that message.")
`,
  },
  moderation: {
    label: "Mute / kick / ban",
    source: `from chatapp_bot import ban_user, kick_user, listen, mute_user, reply

@listen.command("mute")
def mute(ctx):
    if not ctx.args:
        reply("Usage: !mute @name [minutes]")
        return
    minutes = 10
    if len(ctx.args) > 1:
        minutes = int(ctx.args[1])
    mute_user(ctx.args[0], minutes=minutes, reason="Requested in chat")
    reply("Muted " + ctx.args[0] + " for " + str(minutes) + " minutes.")

@listen.command("kick")
def kick(ctx):
    if not ctx.args:
        reply("Usage: !kick @name")
        return
    kick_user(ctx.args[0], reason="Requested in chat")
    reply("Kicked " + ctx.args[0] + ".")

@listen.command("ban")
def ban(ctx):
    if not ctx.args:
        reply("Usage: !ban @name")
        return
    ban_user(ctx.args[0], reason="Requested in chat")
    reply("Banned " + ctx.args[0] + ".")
`,
  },
  purge: {
    label: "Purge messages",
    source: `from chatapp_bot import listen, purge_messages, reply

@listen.command("purge")
def purge(ctx):
    count = 20
    if ctx.args:
        count = int(ctx.args[0])
    count = max(1, min(count, 100))
    purge_messages(count=count)
    reply("Purged up to " + str(count) + " recent messages.")
`,
  },
};

let lastReadAt = 0;

const state = {
  access: "", refresh: "",
  me: null, admin: false, dev: false, superadmin: false,
  permissions: [], rolePermissions: {}, adminEditRole: null,
  servers: [], serverId: "",
  serverFolders: [], foldersLoaded: false, serverDragId: "",
  folderMeta: { can_color: false, folder_limit: 5, free_folder_limit: 5, plus_folder_limit: 25, max_servers_per_folder: 100 },
  folderEditId: "", folderColorDraft: "",
  channels: [], channelId: "",
  serverChannels: {},         // serverId -> channels, for the communities column
  voiceRooms: {},             // channelId -> live participants in server voice channels
  serverLoadSeq: 0,
  collapsedCommunities: new Set(),
  bottomNav: "home",
  dms: [], dmId: "",
  view: null,                 // {kind:"channel"|"dm", id}
  ws: null, seq: 100,
  members: [], statusById: {},
  seenIds: new Set(), msgs: {},
  lastTypingSent: 0, typingClear: null,
  sudoRetry: null, sudoMethod: "",
  notifications: [], notifSettings: null, adminTab: "dash",
  credits: null, creditsEditing: false, creditsDraft: null,
  loggedOut: false, tfa: null, resetEmail: "",
  // unread + inbox + threads + composer + friends + AI
  unread: { channels: {}, dms: {}, threads: {}, servers: {} },
  dmReads: {}, channelReads: {}, latestId: "",
  savedMessages: [], savedIds: new Set(), forwardMessage: null,
  pushStatus: null, pushActive: false, pushSyncing: false, pushEnabling: null,
  appBadge: 0, faviconBase: null,
  theme: "system", compact: false,
  shop: null, shopTab: "themes", emojiTab: "emoji",
  giftDraft: null, giftResults: [], giftSearchSeq: 0, giftSearchTimer: null,
  inboxItems: [], thread: null, threadParentId: "", threadParentName: "",
  threadsList: [],
  replyTo: null, attachments: [],
  attachSeq: 0,
  recorder: null, recStream: null, recChunks: [], recStarted: 0,
  recTimer: null, recCancel: false,
  friends: [], friendReqs: { incoming: [], outgoing: [] },
  ai: {},                     // convKey -> [{id, q, a, err, pending, ts}]
  aiPending: {},              // ws request_id -> convKey
  oldestId: "", hasMore: true, loadingOlder: false,
  pendingAnchor: "", adminServerName: "",
  adminServerId: "", adminBots: [], adminBotChannels: [], adminEditingBot: "", adminBotDraft: null,
  adminBotLogBot: "", adminBotLogName: "", adminBotLogs: [], adminUserDetail: "",
  // live events
  songs: null, songsKey: "",
  // admin cutscenes
  cutsceneQueue: [], cutsceneActive: null, cutsceneIds: new Set(),
  cutsceneTemplates: [], cutsceneScenes: [], cutsceneUsers: [],
  cutsceneDraft: null, cutsceneTemplateDraft: null, cutsceneUserFilter: "",
  // interactive story moments (user experience + admin builder)
  storyQueue: [], storyActive: null, storyIds: new Set(), experienceSeq: 0,
  adminStories: [], storyTemplates: [], storyUsers: [], storyBadges: [],
  storyDefaultHtml: "", storyDraft: null, storyEditingId: "", storyStepId: "",
  storyDraftDirty: false, storySaving: false, storyUserFilter: "", storyAnalytics: null,
  // end-to-end encryption state
  e2eeReady: false, e2eeError: "", e2eeSending: false,
  incomingQueue: Promise.resolve(),
};

/* ---------------- end-to-end encryption integration ---------------- */

let e2eeModulePromise = null;
const E2EE_JS_SHA256 = "987614e6ede254f20b63a9f9312225804119238d7b3568179a5d68ded8032b27";

function hexOfBuffer(buf) {
  return Array.from(new Uint8Array(buf), (b) => b.toString(16).padStart(2, "0")).join("");
}

function getE2EE() {
  if (!e2eeModulePromise) {
    e2eeModulePromise = (async () => {
      if (!/^[0-9a-f]{64}$/.test(E2EE_JS_SHA256)) {
        throw new Error("E2EE module integrity pin is missing.");
      }
      const res = await fetch("./e2ee.js", { cache: "no-cache", credentials: "same-origin" });
      if (!res.ok) throw new Error("Could not download the end-to-end encryption module.");
      const bytes = await res.arrayBuffer();
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      if (hexOfBuffer(digest) !== E2EE_JS_SHA256) {
        throw new Error("The end-to-end encryption module failed integrity verification.");
      }
      const url = URL.createObjectURL(new Blob([bytes], { type: "text/javascript" }));
      try {
        const mod = await import(url);
        const E = mod.default || mod;
        window.ChatAppE2EE = E;
        return E;
      } finally {
        URL.revokeObjectURL(url);
      }
    })().catch((err) => {
      e2eeModulePromise = null;
      throw err;
    });
  }
  return e2eeModulePromise;
}

async function configureE2EE() {
  if (!state.me) return null;
  const E = await getE2EE();
  E.configure({
    user: { id: state.me.id, username: state.me.username },
    api: (path, opts) => api(path, opts),
  });
  return E;
}

async function ensureE2EE() {
  if (!state.me || !state.access) return false;
  try {
    const E = await configureE2EE();
    await E.ensure();
    const diag = E.diagnostics();
    state.e2eeReady = !!diag.ready && diag.userId === state.me.id;
    state.e2eeError = state.e2eeReady ? "" : (diag.initError || "Encryption setup failed.");
  } catch (e) {
    state.e2eeReady = false;
    state.e2eeError = (e && e.message) ? String(e.message) : "Encryption setup failed.";
  }
  updateE2eeUi();
  updateSendState();
  return state.e2eeReady;
}

function isEncryptedMessage(m) {
  return !!(m && Number(m.protocol_version || 0) >= 1);
}

function isLegacyDmMessage(m) {
  return !!(m && m.dm_id && Number(m.protocol_version || 0) === 0);
}

function currentDmPeer() {
  if (!state.view || state.view.kind !== "dm") return null;
  const d = state.dms.find((x) => x.id === state.view.id);
  if (!d || d.is_group) return null;
  return (d.participants || []).find((p) => p.id !== (state.me && state.me.id)) || null;
}

function updateDmComposerHint() {
  const input = $("composerInput");
  if (!input) return;
  if (state.view && state.view.kind === "dm") {
    const d = state.dms.find((x) => x.id === state.view.id);
    if (d && d.is_group) {
      input.placeholder = "Group direct messages are not end-to-end encrypted yet.";
      input.title = "Encrypted group messaging will use MLS when enabled";
    } else {
      input.placeholder = "Encrypted message…";
      input.title = "Messages are end-to-end encrypted with Olm Double Ratchet. Attachments are not supported yet.";
    }
  } else {
    input.placeholder = "Message.";
    input.title = "/ai <question> asks scion (only you see it)";
  }
}

/* ---------------- helpers ---------------- */

function esc(s) {
  return String(s ?? "").replace(/[&<>"']/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}
function initial(name) { return ((name || "?").trim().charAt(0) || "?").toUpperCase(); }
// Presence shown to others: "invisible" is a manual offline choice.
function statusText(s) {
  const v = String(s || "").toLowerCase();
  if (!v) return "online";
  return v === "invisible" ? "offline" : v;
}
function statusLabel(s) {
  const v = statusText(s);
  return v === "dnd" ? "Do not disturb" : v.charAt(0).toUpperCase() + v.slice(1);
}
function statusClass(s) {
  const v = statusText(s);
  return v === "online" || v === "idle" || v === "dnd" ? v : "";
}
function fmtTime(iso) {
  try { return new Date(iso).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }); }
  catch { return ""; }
}
function fmtDate(iso) {
  try { return iso ? new Date(iso).toLocaleString() : "—"; } catch { return "—"; }
}
function formatBytes(n) {
  const size = Number(n) || 0;
  if (!size) return "";
  if (size > 1024 * 1024) return (size / 1024 / 1024).toFixed(1) + " MB";
  return Math.max(1, Math.round(size / 1024)) + " KB";
}
function formatDuration(sec) {
  const total = Math.max(0, Math.round(Number(sec) || 0));
  return Math.floor(total / 60) + ":" + String(total % 60).padStart(2, "0");
}
function friendly(e) {
  const msg = (e && e.message) || "Something went wrong";
  if (/failed to fetch|networkerror|load failed/i.test(msg)) return "Can't reach the server - check your connection.";
  return msg;
}
function isTransientError(e) {
  if (e && [502, 503, 504].includes(e.status)) return true;
  return /failed to fetch|networkerror|load failed|connection (?:reset|refused)/i.test((e && e.message) || "");
}
function toast(text, kind) {
  const box = $("toasts");
  const el = document.createElement("div");
  el.className = "toast" + (kind === "error" ? " error" : "");
  el.textContent = text;
  box.appendChild(el);
  setTimeout(() => el.remove(), 4500);
}
function platformName() {
  const ua = navigator.userAgent || "";
  if (/Android/i.test(ua)) return "Android";
  if (/iPhone|iPad/i.test(ua)) return "iOS";
  if (/Mac/i.test(ua)) return "Mac";
  if (/Windows/i.test(ua)) return "Windows";
  if (/Linux/i.test(ua)) return "Linux";
  return "Browser";
}
function avatarHtml(name, url, cls, uid, frameId) {
  let frame = frameId || "";
  if (uid && state.me && uid === state.me.id) frame = ownShopCosmetics().frame || frame;
  const frameClass = frame ? " " + shopFrameClass(frame) : "";
  const classes = "avatar" + (cls ? " " + cls : "") + frameClass;
  const attr = uid ? ` data-uid="${esc(uid)}"` : "";
  if (url) {
    const u = url.startsWith("http") ? url : location.origin + url;
    return `<div class="${classes}"${attr}><img src="${esc(u)}" alt="${esc(name)}"></div>`;
  }
  return `<div class="${classes}"${attr}>${esc(initial(name))}</div>`;
}
/* ---------------- animated moments ---------------- */

let fxLoaderTimer = null;
let fxLoaderShownAt = 0;
let fxReconnectDelay = null;
let fxReconnectTimer = null;
let fxPunishTimer = null;

function fxMotionOff() {
  try {
    if (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches) return true;
    if (typeof devFlags === "function" && devFlags().low_latency) return true;
  } catch { }
  return false;
}

function showLoader(text) {
  const el = $("fxLoader");
  if (!el) return;
  const label = $("fxLoaderText");
  if (label) label.textContent = text || "Waking up your communities…";
  el.classList.remove("hidden", "fx-out");
  fxLoaderShownAt = Date.now();
  clearTimeout(fxLoaderTimer);
  fxLoaderTimer = setTimeout(hideLoader, 15000);
}

function hideLoader() {
  clearTimeout(fxLoaderTimer);
  const el = $("fxLoader");
  if (!el) return;
  const wait = Math.max(0, 450 - (Date.now() - fxLoaderShownAt));
  setTimeout(() => {
    if (el.classList.contains("hidden")) return;
    el.classList.add("fx-out");
    setTimeout(() => {
      el.classList.add("hidden");
      el.classList.remove("fx-out");
    }, 320);
  }, wait);
}

function showReconnect(text) {
  const el = $("fxReconnect");
  if (!el) return;
  const label = $("fxReconnectText");
  if (label) label.textContent = text || "Looking for the server…";
  clearTimeout(fxReconnectDelay);
  fxReconnectDelay = setTimeout(() => el.classList.remove("hidden"), 600);
  clearTimeout(fxReconnectTimer);
  fxReconnectTimer = setTimeout(hideReconnect, 30000);
}

function hideReconnect() {
  clearTimeout(fxReconnectDelay);
  clearTimeout(fxReconnectTimer);
  const el = $("fxReconnect");
  if (el) el.classList.add("hidden");
}

let fxLoginSeq = 0;

function playLoginUnlock(done, subtitle) {
  const view = $("loginView");
  const el = $("loginFx");
  const seq = ++fxLoginSeq;
  const sub = $("loginFxSub");
  if (sub && subtitle) sub.textContent = subtitle;
  if (!view || !el) {
    if (done) done();
    return;
  }
  if (fxMotionOff()) {
    if (done) done();
    return;
  }
  view.classList.remove("hidden");
  view.classList.add("unlocking");
  el.classList.remove("hidden", "playing");
  void el.offsetWidth;
  el.classList.add("playing");
  // Keep the unlocked lock on screen until the caller switches to the app.
  // That avoids a flash of the sign-in form while a session refresh finishes.
  setTimeout(() => {
    if (seq !== fxLoginSeq) return;
    if (done) done();
  }, 1650);
}

function cancelLoginUnlock() {
  fxLoginSeq++;
  const view = $("loginView");
  const el = $("loginFx");
  if (view) view.classList.remove("unlocking");
  if (el) {
    el.classList.add("hidden");
    el.classList.remove("playing");
  }
}

function showChatAfterUnlock() {
  const view = $("loginView");
  const app = $("appView");
  if (view) {
    view.classList.add("hidden");
    view.classList.remove("unlocking");
  }
  if (app) app.classList.remove("hidden");
}

function playJoinWelcome(name) {
  const el = $("fxJoin");
  if (!el) return;
  const clean = String(name || "").trim();
  $("fxJoinTitle").textContent = clean ? "Welcome to " + clean : "Welcome!";
  $("fxJoinSub").textContent = "The door is open — say hello.";
  if (fxMotionOff()) {
    if (clean) toast("Welcome to " + clean + "!");
    return;
  }
  el.classList.remove("hidden", "fx-out");
  el.querySelectorAll(".fx-door, .fx-door-light, .fx-door-welcome").forEach((node) => {
    node.style.animation = "none";
    void node.offsetWidth;
    node.style.animation = "";
  });
  setTimeout(() => {
    el.classList.add("fx-out");
    setTimeout(() => {
      el.classList.add("hidden");
      el.classList.remove("fx-out");
    }, 380);
  }, 2400);
}

function fxAvatarInner() {
  const me = (typeof state !== "undefined" && state.me) || {};
  if (me.avatar_url) {
    const url = me.avatar_url.startsWith("http") ? me.avatar_url : location.origin + me.avatar_url;
    return `<img src="${esc(url)}" alt="">`;
  }
  return `<span>${esc(initial(me.username || "?"))}</span>`;
}

function playPunish(kind, serverName) {
  const el = $("fxPunish");
  const card = $("fxPunishCard");
  if (!el || !card) return;
  const banned = kind === "ban";
  const where = serverName ? `“${serverName}”` : "the server";
  $("fxPunishAvatar").innerHTML = fxAvatarInner();
  $("fxPunishTitle").textContent = banned ? "Oops, seems like you got banned" : "You got kicked!";
  $("fxPunishSub").textContent = banned
    ? `A giant hammer came down on your profile in ${where}. The door is closed for now.`
    : `A giant shoe booted you right out of ${where}. No hard feelings?`;
  $("fxBonk").textContent = banned ? "BONK!" : "BAM!";
  card.classList.toggle("ban", banned);
  card.classList.toggle("kick", !banned);
  el.classList.remove("hidden", "fx-out");
  card.classList.remove("playing");
  void card.offsetWidth;
  if (!fxMotionOff()) card.classList.add("playing");
  clearTimeout(fxPunishTimer);
  fxPunishTimer = setTimeout(closePunish, banned ? 9500 : 7000);
}

function closePunish() {
  clearTimeout(fxPunishTimer);
  const el = $("fxPunish");
  if (!el || el.classList.contains("hidden")) return;
  el.classList.add("fx-out");
  setTimeout(() => {
    el.classList.add("hidden");
    el.classList.remove("fx-out");
    const card = $("fxPunishCard");
    if (card) card.classList.remove("playing");
  }, 380);
}

async function notifyBrowser(title, body, data = {}) {
  try {
    if (!document.hidden && document.hasFocus()) return;
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    // When this browser has a push subscription, the service worker receives
    // the same event and shows the OS notification. Avoid showing it twice.
    if (state.pushActive) return;
    const payload = {
      body: body || "",
      icon: "/web/icons/icon-192.png",
      badge: "/web/icons/icon-192.png",
      tag: String(data.message_id || data.dm_id || data.channel_id || "chatapp"),
      data: { ...data },
    };
    if ("serviceWorker" in navigator && navigator.serviceWorker.controller) {
      try {
        const reg = await navigator.serviceWorker.ready;
        if (reg && reg.showNotification) {
          await reg.showNotification(title, payload);
          return;
        }
      } catch { /* fall back to the Notification constructor */ }
    }
    const note = new Notification(title, payload);
    note.onclick = () => {
      try { window.focus(); } catch { }
      const qs = new URLSearchParams();
      if (data.thread_id && data.thread_parent_id) {
        qs.set("open", "thread");
        qs.set("id", data.thread_id);
        qs.set("parent", data.thread_parent_id);
      } else if (data.channel_id) {
        qs.set("open", "channel");
        qs.set("id", data.channel_id);
        if (data.server_id) qs.set("server", data.server_id);
      } else if (data.dm_id) {
        qs.set("open", "dm");
        qs.set("id", data.dm_id);
      }
      if ([...qs.keys()].length) location.href = "?" + qs.toString();
    };
  } catch { }
}
function convKey(v) { return v ? v.kind + ":" + v.id : ""; }

/* Layout helpers for the rail + communities + chat + bottom-nav shell. */
function setChatHeader({ icon = "#", title = "", subtitle = "", avatarUrl = "" } = {}) {
  const av = $("chatHeadAvatar");
  if (av) {
    av.innerHTML = avatarUrl
      ? `<img src="${esc(avatarUrl.startsWith("http") ? avatarUrl : location.origin + avatarUrl)}" alt="">`
      : esc(icon);
  }
  const t = $("chatTitle");
  if (t) t.textContent = title;
  const s = $("chatSubtitle");
  if (s) s.textContent = subtitle || "";
}

function setBottomNavActive(name) {
  state.bottomNav = name || "";
  document.querySelectorAll(".bottom-nav-btn").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.nav === state.bottomNav);
  });
}

function setSidebarMode(mode) {
  const sidebar = $("sidebar");
  const previous = sidebar ? sidebar.dataset.mode || "" : "";
  const serverMode = mode === "server";
  const dmMode = mode === "home" || mode === "dm";
  $("sidebarTitle").textContent =
    mode === "server" ? "Communities" : mode === "friends" ? "Friends" : "Direct messages";
  $("inviteBtn").classList.toggle("hidden", !serverMode);
  $("communitiesArea").classList.toggle("hidden", !serverMode);
  $("dmArea").classList.toggle("hidden", !dmMode);
  if (sidebar) sidebar.dataset.mode = mode;
  if (mode !== previous && !serverMode) {
    const scroller = document.querySelector(".sidebar-scroll");
    if (scroller) scroller.scrollTop = 0;
  }
}

function renderBottomNav() {
  const chats = inboxTotal();
  const notifs = (state.notifications || []).filter((n) => !n.read).length;
  const friends = ((state.friendReqs && state.friendReqs.incoming) || []).length;
  const setBadge = (id, n) => {
    const el = $(id);
    if (!el) return;
    el.textContent = n > 99 ? "99+" : String(n);
    el.classList.toggle("hidden", !n);
  };
  setBadge("navChatsBadge", chats);
  setBadge("navNotifBadge", notifs);
  setBadge("navFriendsBadge", friends);
}

function authorColor(name) {
  const palette = ["#8be9fd", "#79c9e8", "#aef1ff", "#7aa2ff", "#b39dff", "#6ee7b7", "#fbbf24", "#f472b6"];
  let h = 0;
  for (const ch of String(name || "")) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
  return palette[h % palette.length];
}

/* ---------------- appearance ---------------- */

const THEME_KEY = "chatapp_theme";
const COMPACT_KEY = "chatapp_compact";

function systemTheme() {
  return window.matchMedia && matchMedia("(prefers-color-scheme: light)").matches ? "light" : "dark";
}

function resolvedTheme() {
  return state.theme === "system" ? systemTheme() : state.theme;
}

function applyTheme(theme, persist = true) {
  state.theme = ["system", "light", "dark"].includes(theme) ? theme : "system";
  if (persist) {
    try { localStorage.setItem(THEME_KEY, state.theme); } catch { }
  }
  const actual = resolvedTheme();
  document.documentElement.dataset.theme = actual;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.content = actual === "light" ? "#eef4fb" : "#0b0f17";
}

function applyCompact(on, persist = true) {
  state.compact = !!on;
  document.documentElement.classList.toggle("compact-mode", state.compact);
  if (persist) {
    try { localStorage.setItem(COMPACT_KEY, state.compact ? "1" : "0"); } catch { }
  }
}

function initAppearance() {
  try { state.theme = localStorage.getItem(THEME_KEY) || "system"; } catch { state.theme = "system"; }
  try { state.compact = localStorage.getItem(COMPACT_KEY) === "1"; } catch { state.compact = false; }
  applyTheme(state.theme, false);
  applyCompact(state.compact, false);
  if (window.matchMedia) {
    const mq = matchMedia("(prefers-color-scheme: light)");
    const onChange = () => { if (state.theme === "system") applyTheme("system", false); };
    if (mq.addEventListener) mq.addEventListener("change", onChange);
    else if (mq.addListener) mq.addListener(onChange);
  }
}

async function api(path, { method = "GET", body = null, retry = 0, authRetry = false, headers: extraHeaders = null } = {}) {
  const headers = {};
  if (extraHeaders) {
    for (const [name, value] of Object.entries(extraHeaders)) {
      if (value !== undefined && value !== null) headers[name] = String(value);
    }
  }
  if (body !== null) headers["Content-Type"] = "application/json";
  if (state.access) headers["Authorization"] = "Bearer " + state.access;
  let res;
  try {
    res = await fetch(API + path, {
      method, headers, body: body !== null ? JSON.stringify(body) : undefined,
      cache: "no-store",
    });
  } catch (e) {
    // Public tunnels briefly drop during reconnects. Retry safe reads so a
    // phone does not land on a half-loaded "Welcome" screen.
    if (method === "GET" && retry < 3) {
      await new Promise((resolve) => setTimeout(resolve, [600, 1800, 4000][retry] || 4000));
      return api(path, { method, body, retry: retry + 1, headers: extraHeaders });
    }
    throw e;
  }
  if (method === "GET" && [502, 503, 504].includes(res.status) && retry < 3) {
    await new Promise((resolve) => setTimeout(resolve, [600, 1800, 4000][retry] || 4000));
    return api(path, { method, body, retry: retry + 1, headers: extraHeaders });
  }
  if (res.status === 401 && !authRetry && (state.access || state.refresh)) {
    if (state.refresh && await tryRefresh()) return api(path, { method, body, authRetry: true, headers: extraHeaders });
    endRevokedSession("Your session ended — please sign in again.");
  }
  let data = null;
  try { data = await res.json(); } catch { /* empty body */ }
  if (!res.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) {
      detail = detail.map((d) => (d && (d.msg || d.message)) || "Invalid value").join("; ");
    }
    const err = new Error(detail || res.statusText || ("HTTP " + res.status));
    err.status = res.status; err.data = data;
    throw err;
  }
  return data;
}

async function postForm(path, field, file, retry = true) {
  const fd = new FormData();
  fd.append(field, file);
  const headers = state.access ? { Authorization: "Bearer " + state.access } : {};
  const res = await fetch(API + path, { method: "POST", headers, body: fd, cache: "no-store" });
  if (res.status === 401 && retry && state.refresh) {
    if (await tryRefresh()) return postForm(path, field, file, false);
    endRevokedSession("Your session ended — please sign in again.");
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error((data && data.detail) || res.statusText || "Upload failed");
  return data;
}

let refreshInFlight = null;

async function performRefresh() {
  try {
    // Another tab may already have rotated the single-use refresh token.
    const latestRefresh = localStorage.getItem("chatapp_refresh") || "";
    if (latestRefresh && latestRefresh !== state.refresh) {
      state.refresh = latestRefresh;
      const latestAccess = localStorage.getItem("chatapp_access") || "";
      if (latestAccess) { state.access = latestAccess; return true; }
    }
    const usedRefresh = state.refresh;
    if (!usedRefresh) return false;
    const res = await fetch(API + "/auth/refresh", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: usedRefresh }),
      cache: "no-store",
    });
    if (!res.ok) {
      // If another tab rotated while our request was in flight, adopt its pair.
      const newerRefresh = localStorage.getItem("chatapp_refresh") || "";
      const newerAccess = localStorage.getItem("chatapp_access") || "";
      if (newerRefresh && newerRefresh !== usedRefresh && newerAccess) {
        state.refresh = newerRefresh;
        state.access = newerAccess;
        return true;
      }
      return false;
    }
    const data = await res.json();
    state.access = data.access_token || "";
    state.refresh = data.refresh_token || state.refresh;
    localStorage.setItem("chatapp_refresh", state.refresh);
    localStorage.setItem("chatapp_access", state.access);
    return !!state.access;
  } catch { return false; }
}

async function tryRefresh() {
  if (refreshInFlight) return refreshInFlight;
  const run = () => performRefresh();
  refreshInFlight = (navigator.locks && navigator.locks.request)
    ? navigator.locks.request("chatapp-auth-refresh", run)
    : run();
  try { return await refreshInFlight; }
  finally { refreshInFlight = null; }
}

/* ---------------- login ---------------- */

function loginError(msg) {
  const el = $("loginError");
  el.textContent = msg;
  el.classList.remove("hidden");
  $("loginNotice").classList.add("hidden");
}
function loginNotice(msg) {
  const el = $("loginNotice");
  el.textContent = msg;
  el.classList.remove("hidden");
  $("loginError").classList.add("hidden");
}
function trustedKey(username) { return "chatapp_trusted_" + username.toLowerCase(); }

async function doLogin() {
  const username = $("loginUsername").value.trim();
  const password = $("loginPassword").value;
  if (!username || !password) return loginError("Enter your username and password.");
  $("loginBtn").disabled = true;
  try {
    const trusted = localStorage.getItem(trustedKey(username)) || "";
    const resp = await api("/auth/login", {
      method: "POST", body: { username, password, trusted_token: trusted },
    });
    if (resp.requires_2fa) {
      // A remembered device that was rejected: drop the stale token.
      if (trusted) localStorage.removeItem(trustedKey(username));
      state.tfa = { username, temp: resp.temp_token, method: resp.method || "totp" };
      showTfaStep(resp);
      return;
    }
    authSuccess(resp);
  } catch (e) {
    loginError(friendly(e));
  } finally {
    $("loginBtn").disabled = false;
  }
}

function showTfaStep(resp) {
  $("loginStep").style.display = "none";
  $("tfaStep").classList.remove("hidden");
  ["codeStep", "registerStep", "forgotStep", "resetStep"].forEach((id) => {
    const el = $(id); if (el) el.classList.add("hidden");
  });
  $("loginError").classList.add("hidden");
  $("loginNotice").classList.add("hidden");
  const method = state.tfa.method;
  $("tfaResend").style.visibility = method === "email" ? "visible" : "hidden";
  if (resp.hint) {
    $("tfaHint").textContent = resp.hint;
  } else if (method === "email") {
    const masked = resp.masked_email ? " (" + resp.masked_email + ")" : "";
    $("tfaHint").textContent = "Enter the 6-digit code sent to your email" + masked + ".";
  } else {
    $("tfaHint").textContent = "Enter the code from your authenticator app.";
  }
  const dev = $("tfaDevCode");
  if (resp.dev_code && resp.code_never_expires) {
    dev.textContent = "Dev code: " + resp.dev_code + " (never expires)";
    dev.classList.remove("hidden");
  } else {
    dev.textContent = "";
    dev.classList.add("hidden");
  }
  const code = $("tfaCode");
  code.value = ""; code.focus();
}

function backToLogin() {
  state.tfa = null;
  ["tfaStep", "registerStep", "codeStep", "forgotStep", "resetStep"].forEach((id) => {
    const el = $(id); if (el) el.classList.add("hidden");
  });
  $("loginStep").style.display = "flex";
}

function showRegisterStep() {
  state.tfa = null;
  $("loginStep").style.display = "none";
  ["tfaStep", "codeStep", "forgotStep", "resetStep"].forEach((id) => {
    const el = $(id); if (el) el.classList.add("hidden");
  });
  $("registerStep").classList.remove("hidden");
  $("loginError").classList.add("hidden");
  $("loginNotice").classList.add("hidden");
  $("regUsername").focus();
}

function showCodeLoginStep() {
  state.tfa = null;
  $("loginStep").style.display = "none";
  ["tfaStep", "registerStep", "forgotStep", "resetStep"].forEach((id) => {
    const el = $(id); if (el) el.classList.add("hidden");
  });
  $("codeStep").classList.remove("hidden");
  $("loginError").classList.add("hidden");
  $("loginNotice").classList.add("hidden");
  $("loginCode").value = "";
  $("loginCodeBtn").disabled = false;
  $("loginCode").focus();
}

async function doLoginCode() {
  const code = $("loginCode").value.trim();
  if (!code) return loginError("Enter your one-time code.");
  $("loginCodeBtn").disabled = true;
  try {
    const resp = await api("/auth/login/code", { method: "POST", body: { code } });
    $("loginCode").value = "";
    toast("Signed in with a one-time code");
    authSuccess(resp);
  } catch (e) {
    loginError(friendly(e));
    $("loginCode").focus();
  } finally {
    $("loginCodeBtn").disabled = false;
  }
}

function showResetDevCode(resp) {
  const el = $("resetDevCode");
  if (!el) return;
  if (resp && resp.dev_mode && resp.dev_code) {
    el.textContent = "Dev code: " + resp.dev_code;
    el.classList.remove("hidden");
  } else {
    el.textContent = "";
    el.classList.add("hidden");
  }
}

function showForgotStep() {
  state.tfa = null;
  $("loginStep").style.display = "none";
  ["tfaStep", "registerStep", "codeStep", "resetStep"].forEach((id) => {
    const el = $(id); if (el) el.classList.add("hidden");
  });
  $("forgotStep").classList.remove("hidden");
  $("loginError").classList.add("hidden");
  $("loginNotice").classList.add("hidden");
  if (state.resetEmail) $("forgotEmail").value = state.resetEmail;
  $("forgotBtn").disabled = false;
  $("forgotEmail").focus();
}

function showResetStep(email, resp) {
  state.resetEmail = email;
  $("loginStep").style.display = "none";
  ["tfaStep", "registerStep", "codeStep", "forgotStep"].forEach((id) => {
    const el = $(id); if (el) el.classList.add("hidden");
  });
  $("resetStep").classList.remove("hidden");
  $("loginError").classList.add("hidden");
  $("loginNotice").classList.add("hidden");
  $("resetHint").textContent = "If " + email + " is registered, we sent a 6-digit reset code. Enter it below with a new password.";
  showResetDevCode(resp);
  $("resetCode").value = "";
  $("resetNewPassword").value = "";
  $("resetConfirm").value = "";
  $("resetBtn").disabled = false;
  $("resetResend").disabled = false;
  $("resetCode").focus();
}

async function doForgotPassword(resend = false) {
  const email = (resend ? state.resetEmail : $("forgotEmail").value).trim();
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return loginError("Enter a valid email address.");
  if (!resend) state.resetEmail = email;
  const btn = resend ? $("resetResend") : $("forgotBtn");
  if (btn) btn.disabled = true;
  try {
    const resp = await api("/auth/password/forgot", { method: "POST", body: { email } });
    if (resend) {
      showResetDevCode(resp);
      loginNotice("If that email is registered, a new reset code was sent. Check your inbox.");
    } else {
      showResetStep(email, resp);
    }
  } catch (e) {
    loginError(friendly(e));
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function doResetPassword() {
  const email = state.resetEmail;
  const code = $("resetCode").value.trim();
  const password = $("resetNewPassword").value;
  const confirm = $("resetConfirm").value;
  if (!email) return showForgotStep();
  if (!/^\d{6}$/.test(code.replace(/[\s-]/g, ""))) return loginError("Enter the 6-digit code from the email.");
  if (password.length < 6) return loginError("New password must be at least 6 characters.");
  if (password !== confirm) return loginError("Passwords don't match.");
  $("resetBtn").disabled = true;
  try {
    await api("/auth/password/reset", {
      method: "POST",
      body: { email, code, new_password: password },
    });
    $("resetCode").value = "";
    $("resetNewPassword").value = "";
    $("resetConfirm").value = "";
    $("forgotEmail").value = "";
    state.resetEmail = "";
    backToLogin();
    loginNotice("Password reset — sign in with your new password.");
    $("loginPassword").value = "";
    $("loginPassword").focus();
  } catch (e) {
    loginError(friendly(e));
    $("resetCode").focus();
  } finally {
    const b = $("resetBtn"); if (b) b.disabled = false;
  }
}

async function doRegister() {
  const username = $("regUsername").value.trim();
  const email = $("regEmail").value.trim();
  const password = $("regPassword").value;
  const confirm = $("regConfirm").value;
  if (username.length < 2 || username.length > 32) return loginError("Username must be 2-32 characters.");
  if (!/^[^@\s]+@[^@\s]+\.[^@\s]+$/.test(email)) return loginError("Enter a valid email address.");
  if (password.length < 6) return loginError("Password must be at least 6 characters.");
  if (password !== confirm) return loginError("Passwords don't match.");
  $("registerBtn").disabled = true;
  try {
    const resp = await api("/auth/register", { method: "POST", body: { username, email, password } });
    toast("Account created - welcome!");
    authSuccess(resp, "Welcome to ChatApp"); // registration signs you straight in
  } catch (e) {
    loginError(friendly(e));
  } finally {
    $("registerBtn").disabled = false;
  }
}

async function doTfa() {
  const code = $("tfaCode").value.trim();
  const t = state.tfa;
  if (!code || !t) return;
  const remember = $("loginRemember").checked;
  const path = t.method === "email" ? "/auth/login/email/verify" : "/auth/login/2fa";
  $("tfaBtn").disabled = true;
  try {
    const resp = await api(path, {
      method: "POST",
      body: { temp_token: t.temp, code, remember, device_name: "Web (" + platformName() + ")" },
    });
    if (resp.trusted_token) localStorage.setItem(trustedKey(t.username), resp.trusted_token);
    authSuccess(resp);
  } catch (e) {
    loginError(friendly(e));
    $("tfaCode").value = "";
    $("tfaCode").focus();
  } finally {
    $("tfaBtn").disabled = false;
  }
}

async function doResend() {
  const t = state.tfa;
  if (!t) return;
  try {
    const resp = await api("/auth/login/email/resend", { method: "POST", body: { temp_token: t.temp } });
    if (resp.hint) $("tfaHint").textContent = resp.hint;
    const dev = $("tfaDevCode");
    if (resp.dev_code && resp.code_never_expires) {
      dev.textContent = "Dev code: " + resp.dev_code + " (never expires)";
      dev.classList.remove("hidden");
    } else {
      dev.textContent = "";
      dev.classList.add("hidden");
    }
    loginNotice(resp.code_never_expires
      ? "The developer code never expires."
      : resp.delivery_failed
        ? (resp.hint || "We couldn't send a new code. Try again later.")
        : "A fresh code was sent.");
  } catch (e) {
    loginError(friendly(e));
  }
}

function authSuccess(resp, unlockText = "Welcome back") {
  state.access = resp.access_token || "";
  state.refresh = resp.refresh_token || "";
  state.loggedOut = false;
  localStorage.setItem("chatapp_refresh", state.refresh);
  localStorage.setItem("chatapp_access", state.access);
  maybeAskPushPermission();
  backToLogin();
  $("loginError").classList.add("hidden");
  $("loginNotice").classList.add("hidden");
  $("loginPassword").value = "";
  $("loginCode").value = "";
  playLoginUnlock(() => {
    showChatAfterUnlock();
    boot();
  }, unlockText);
}

function endRevokedSession(message) {
  const hadSession = !!(state.access || state.refresh);
  state.loggedOut = true;
  logoutLocal();
  if (hadSession) loginNotice(message || "Your session ended — please sign in again.");
}

async function doLogout() {
  state.loggedOut = true;
  const access = state.access;
  const refresh = state.refresh;
  if (access || refresh) {
    try {
      await fetch(API + "/auth/logout", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(access ? { "Authorization": "Bearer " + access } : {}),
        },
        body: JSON.stringify({ refresh_token: refresh || "" }),
        cache: "no-store",
        keepalive: true,
      });
    } catch { /* local logout still clears this browser */ }
  }
  logoutLocal();
}
function logoutLocal() {
  state.access = ""; state.refresh = "";
  state.dev = false;
  state.admin = false;
  state.superadmin = false;
  state.permissions = [];
  state.rolePermissions = {};
  state.shop = null;
  state.shopTab = "themes";
  state.emojiTab = "emoji";
  applyShopCosmetics();
  const shopModal = $("shopModal"); if (shopModal) shopModal.classList.add("hidden");
  const emojiPicker = $("emojiPicker"); if (emojiPicker) emojiPicker.classList.add("hidden");
  updateAppBadge(0);
  localStorage.removeItem("chatapp_refresh");
  localStorage.removeItem("chatapp_access");
  wsConnectSeq += 1;
  if (state.ws) { try { state.ws.close(); } catch { } state.ws = null; }
  if (window.ChatAppVoice && window.ChatAppVoice.onLogout) window.ChatAppVoice.onLogout();
  if (window.ChatAppE2EE && window.ChatAppE2EE.logout) {
    try { window.ChatAppE2EE.logout(); } catch { }
  }
  state.e2eeReady = false;
  state.e2eeError = "";
  state.e2eeSending = false;
  state.incomingQueue = Promise.resolve();
  const secModal = $("securityModal"); if (secModal) secModal.classList.add("hidden");
  state.voiceRooms = {};
  stopSongsLocal();
  closeRickroll();
  closeCutscene({ dismiss: false, skipNext: true });
  state.cutsceneQueue = [];
  state.cutsceneIds.clear();
  closeStory({ dismiss: false, skipNext: true });
  state.storyQueue = [];
  state.storyIds.clear();
  state.storyDraft = null;
  state.storyEditingId = "";
  state.storyStepId = "";
  state.storyDraftDirty = false;
  state.storySaving = false;
  state.storyAnalytics = null;
  state.adminUserDetail = "";
  const codeModal = $("adminCodeModal"); if (codeModal) codeModal.classList.add("hidden");
  const loginCodeEl = $("loginCode"); if (loginCodeEl) loginCodeEl.value = "";
  ["resetCode", "resetNewPassword", "resetConfirm", "forgotEmail"].forEach((id) => {
    const el = $(id); if (el) el.value = "";
  });
  state.resetEmail = "";
  closePunish();
  cancelLoginUnlock();
  hideReconnect();
  hideLoader();
  applyDevFlags();
  const devBtn = $("devBtn");
  const devTab = $("adminDevTab");
  if (devBtn) devBtn.classList.add("hidden");
  if (devTab) devTab.classList.add("hidden");
  const inviteBtn = $("inviteBtn");
  if (inviteBtn) inviteBtn.classList.add("hidden");
  backToLogin();
  $("appView").classList.add("hidden");
  $("membersPanel").classList.add("hidden");
  $("loginView").classList.remove("hidden");
  $("loginBtn").disabled = false;
}

/* ---------------- boot + rail/servers ---------------- */

async function boot() {
  showLoader("Waking up your communities…");
  try {
    state.me = await api("/users/me");
  } catch (e) {
    if (isTransientError(e)) {
      setChatHeader({ icon: "💬", title: "Reconnecting…", subtitle: "Trying to reach the server" });
      hideLoader();
      showReconnect("Trying to reach the server…");
      setTimeout(boot, 3000);
      return;
    }
    hideLoader();
    logoutLocal();
    return;
  }
  $("meName").textContent = state.me.username;
  $("meAvatar").innerHTML = state.me.avatar_url
    ? `<img src="${esc(state.me.avatar_url.startsWith("http") ? state.me.avatar_url : location.origin + state.me.avatar_url)}" alt="">`
    : esc(initial(state.me.username));
  $("meStatus").textContent = state.me.custom_status || statusLabel(state.me.status);
  let adminInfo = {};
  try { adminInfo = await api("/admin/me"); } catch { }
  state.admin = !!adminInfo.admin;
  state.superadmin = !!adminInfo.superadmin;
  state.permissions = Array.isArray(adminInfo.permissions) ? adminInfo.permissions : [];
  state.rolePermissions = adminInfo.role_permissions || {};
  state.dev = !!(adminInfo.developer || state.me.is_developer);
  $("adminBtn").classList.toggle("hidden", !state.admin);
  applyAdminTabVisibility();
  const devBtn = $("devBtn");
  const devTab = $("adminDevTab");
  if (devBtn) devBtn.classList.toggle("hidden", !state.dev);
  if (devTab) devTab.classList.toggle("hidden", !state.dev);
  if (state.dev) {
    $("meName").innerHTML = esc(state.me.username) +
      ' <span class="pill accent" title="Experimental developer account">DEV</span>';
    $("adminBtn").title = "Admin panel + Dev Lab";
  }
  applyDevFlags();
  await loadShopState({ silent: true });
  refreshMeIdentity();
  connectWs();
  showLoader("Preparing end-to-end encryption…");
  await ensureE2EE();
  loadEvents();
  loadCutscenes();
  loadStoryPending();
  setChatHeader({ icon: "💬", title: "ChatApp", subtitle: "Loading your communities…" });
  await Promise.all([loadServers(), loadDms()]);
  await loadServerFolders();
  await loadServerChannels();
  loadNotifications();
  loadNotificationSettings();
  syncPushOnBoot();
  loadFriends();
  loadUnread();
  await openInitialView();
  renderBottomNav();
  updateCallButtons();
  hideLoader();
  hideReconnect();
}

async function openInitialView() {
  const q = new URLSearchParams(location.search);
  const kind = q.get("open") || "";
  const id = q.get("id") || "";
  const server = q.get("server") || "";
  const anchor = q.get("message") || q.get("anchor") || "";
  try {
    if (kind === "dm" && id) {
      await openDm(id, anchor);
      return;
    }
    if (kind === "thread" && id) {
      let sid = server;
      if (!sid) {
        for (const [key, chans] of Object.entries(state.serverChannels)) {
          if ((chans || []).some((c) => c.id === id)) { sid = key; break; }
        }
      }
      if (sid) await openServer(sid);
      const thread = await api(`/channels/${id}/thread`);
      await openThread(thread);
      return;
    }
    if (kind === "channel" && id) {
      let sid = server;
      if (!sid) {
        for (const [key, chans] of Object.entries(state.serverChannels)) {
          if ((chans || []).some((c) => c.id === id)) { sid = key; break; }
        }
      }
      if (sid && sid !== state.serverId) await openServer(sid, id, anchor);
      else await openChannel(id, anchor);
      return;
    }
  } catch (e) {
    toast(friendly(e), "error");
  }
  if (state.servers.length) await openServer(state.servers[0].id);
  else await openDmHome();
}

async function loadServers() {
  try {
    const r = await api("/servers");
    state.servers = r.servers || [];
    sortServers();
    const ids = new Set(state.servers.map((s) => s.id));
    for (const id of Object.keys(state.serverChannels)) {
      if (!ids.has(id)) delete state.serverChannels[id];
    }
    renderRail();
    loadServerChannels();
    if (state.foldersLoaded) loadServerFolders();
  } catch (e) { toast(friendly(e), "error"); }
}

function sortServers() {
  state.servers.sort((a, b) => {
    const ca = String(a.created_at || "");
    const cb = String(b.created_at || "");
    return ca.localeCompare(cb) || String(a.name || "").localeCompare(String(b.name || ""));
  });
}

async function loadServerChannels() {
  if (!state.servers.length) { renderChannels(); return; }
  const missing = state.servers.filter((s) => !state.serverChannels[s.id]);
  await Promise.all(missing.map(async (s) => {
    try {
      const r = await api(`/servers/${s.id}/channels`);
      state.serverChannels[s.id] = r.channels || [];
    } catch {
      state.serverChannels[s.id] = state.serverChannels[s.id] || [];
    }
  }));
  renderChannels();
  for (const s of state.servers) loadVoiceRooms(s.id);
}

async function loadVoiceRooms(serverId) {
  if (!serverId) return;
  try {
    const r = await api(`/servers/${serverId}/voice-rooms`);
    const channels = state.serverChannels[serverId] ||
      (state.serverId === serverId ? state.channels : []) || [];
    for (const c of channels) {
      if (c.type === 1) delete state.voiceRooms[c.id];
    }
    for (const [cid, list] of Object.entries(r.rooms || {})) {
      state.voiceRooms[cid] = Array.isArray(list) ? list : [];
    }
    renderChannels();
  } catch { /* voice presence is optional; the sidebar still works */ }
}

function hasChatAppPlus() {
  if (state.shop && state.shop.plus) return !!(state.shop.plus.active);
  return !!(state.me && state.me.shop_cosmetics && state.me.shop_cosmetics.plus);
}

function hexToRgba(hex, alpha) {
  const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ""));
  if (!m) return `rgba(91, 107, 130, ${alpha})`;
  const n = parseInt(m[1], 16);
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}

function folderDisplayColor(folder) {
  if (!folder || !hasChatAppPlus()) return "";
  const color = String(folder.color || "").trim();
  return /^#[0-9a-f]{6}$/i.test(color) ? color.toLowerCase() : "";
}

async function loadServerFolders() {
  try {
    const r = await api("/users/me/server-folders");
    state.foldersLoaded = true;
    applyServerFolders(r);
  } catch (e) {
    state.foldersLoaded = true;
    renderRail();
  }
}

function applyServerFolders(payload) {
  if (!payload) return;
  state.serverFolders = Array.isArray(payload.folders) ? payload.folders : [];
  state.folderMeta = {
    can_color: !!payload.can_color,
    folder_limit: Number(payload.folder_limit || 0) || 5,
    free_folder_limit: Number(payload.free_folder_limit || 0) || 5,
    plus_folder_limit: Number(payload.plus_folder_limit || 0) || 25,
    max_servers_per_folder: Number(payload.max_servers_per_folder || 0) || 100,
  };
  renderRail();
  if (state.folderEditId && $("folderModal") && !$("folderModal").classList.contains("hidden")) {
    if (!state.serverFolders.some((f) => f.id === state.folderEditId)) closeFolderModal();
    else renderFolderModal();
  }
}

function clearRailDropHighlights() {
  for (const el of document.querySelectorAll(".rail-drop-target, .rail-folder-drop")) {
    el.classList.remove("rail-drop-target", "rail-folder-drop");
  }
}

function resetRailDrag() {
  state.serverDragId = "";
  document.body.classList.remove("rail-dragging");
  for (const el of document.querySelectorAll(".rail-btn.is-dragging")) el.classList.remove("is-dragging");
  clearRailDropHighlights();
}

function draggedRailServerId(event) {
  if (state.serverDragId) return state.serverDragId;
  if (!event || !event.dataTransfer) return "";
  try {
    return event.dataTransfer.getData("application/x-chatapp-server") || event.dataTransfer.getData("text/plain") || "";
  } catch { return ""; }
}

async function groupServers(sourceId, targetId) {
  if (!sourceId || !targetId || sourceId === targetId) return;
  try {
    const r = await api("/users/me/server-folders/group", {
      method: "POST",
      body: { server_id: sourceId, target_server_id: targetId },
    });
    applyServerFolders(r);
    if (r.message) toast(r.message);
  } catch (e) {
    toast(friendly(e), "error");
    loadServerFolders();
  }
}

async function toggleServerFolder(folderId) {
  const folder = (state.serverFolders || []).find((f) => f.id === folderId);
  if (!folder) return;
  folder.collapsed = !folder.collapsed;
  renderRail();
  try {
    const r = await api(`/users/me/server-folders/${encodeURIComponent(folder.id)}`, {
      method: "PATCH",
      body: { collapsed: folder.collapsed },
    });
    applyServerFolders(r);
  } catch (e) {
    toast(friendly(e), "error");
    loadServerFolders();
  }
}

function railServerButton(s) {
  const b = document.createElement("button");
  b.type = "button";
  b.className = "rail-btn" + (state.serverId === s.id ? " active" : "");
  b.title = s.name;
  b.setAttribute("aria-label", `${s.name} server — drag onto another server to make a folder`);
  b.dataset.serverId = s.id;
  b.draggable = true;
  b.textContent = initial(s.name);
  const n = state.unread.servers[s.id] || 0;
  if (n) b.innerHTML += `<span class="rail-badge">${n > 99 ? "99+" : n}</span>`;
  b.onclick = async () => {
    if (isMobileLayout() && $("appView").classList.contains("sidebar-collapsed")) toggleMobileSidebar();
    await openServer(s.id);
  };
  b.addEventListener("dragstart", (e) => {
    state.serverDragId = s.id;
    b.classList.add("is-dragging");
    document.body.classList.add("rail-dragging");
    if (e.dataTransfer) {
      e.dataTransfer.effectAllowed = "move";
      try {
        e.dataTransfer.setData("application/x-chatapp-server", s.id);
        e.dataTransfer.setData("text/plain", s.id);
      } catch { /* older browsers may restrict custom types */ }
    }
  });
  b.addEventListener("dragend", resetRailDrag);
  b.addEventListener("dragover", (e) => {
    const source = draggedRailServerId(e);
    if (!source || source === s.id) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
    b.classList.add("rail-drop-target");
  });
  b.addEventListener("dragleave", (e) => {
    if (e.relatedTarget && b.contains(e.relatedTarget)) return;
    b.classList.remove("rail-drop-target");
  });
  b.addEventListener("drop", (e) => {
    const source = draggedRailServerId(e);
    if (!source || source === s.id) return;
    e.preventDefault();
    e.stopPropagation();
    resetRailDrag();
    groupServers(source, s.id);
  });
  return b;
}

function railFolderEl(folder, byId) {
  const color = folderDisplayColor(folder);
  const wrap = document.createElement("div");
  wrap.className = "rail-folder" + (folder.collapsed ? " collapsed" : "") + (color ? " has-color" : "");
  wrap.dataset.folderId = folder.id;
  wrap.style.setProperty("--folder-color", color || "#5b6b82");
  if (color) {
    wrap.style.borderColor = hexToRgba(color, 0.55);
    wrap.style.backgroundColor = hexToRgba(color, 0.12);
  }
  const head = document.createElement("div");
  head.className = "rail-folder-head";
  const toggle = document.createElement("button");
  toggle.type = "button";
  toggle.className = "rail-folder-toggle";
  toggle.title = `${folder.name} — click to ${folder.collapsed ? "expand" : "collapse"}`;
  toggle.setAttribute("aria-label", `${folder.name}, ${folder.servers.length} servers, ${folder.collapsed ? "expand" : "collapse"} folder`);
  toggle.setAttribute("aria-expanded", folder.collapsed ? "false" : "true");
  toggle.innerHTML = `<span class="rail-folder-glyph" aria-hidden="true"></span><span class="rail-folder-count">${folder.servers.length}</span><span class="rail-folder-chev" aria-hidden="true">${folder.collapsed ? "›" : "⌄"}</span>`;
  toggle.onclick = (e) => { e.stopPropagation(); toggleServerFolder(folder.id); };
  const menu = document.createElement("button");
  menu.type = "button";
  menu.className = "rail-folder-menu";
  menu.title = "Folder settings";
  menu.setAttribute("aria-label", `Folder settings for ${folder.name}`);
  menu.textContent = "⋯";
  menu.onclick = (e) => { e.stopPropagation(); openFolderModal(folder.id); };
  head.append(toggle, menu);
  const serversEl = document.createElement("div");
  serversEl.className = "rail-folder-servers";
  for (const sid of folder.servers) {
    const srv = byId.get(sid);
    if (srv) serversEl.appendChild(railServerButton(srv));
  }
  wrap.append(head, serversEl);
  wrap.addEventListener("dragover", (e) => {
    const source = draggedRailServerId(e);
    if (!source || folder.servers.includes(source)) return;
    e.preventDefault();
    e.stopPropagation();
    if (e.dataTransfer) e.dataTransfer.dropEffect = "move";
    wrap.classList.add("rail-folder-drop");
  });
  wrap.addEventListener("dragleave", (e) => {
    if (e.relatedTarget && wrap.contains(e.relatedTarget)) return;
    wrap.classList.remove("rail-folder-drop");
  });
  wrap.addEventListener("drop", (e) => {
    const source = draggedRailServerId(e);
    if (!source || folder.servers.includes(source)) return;
    e.preventDefault();
    e.stopPropagation();
    const targetId = folder.servers.find((id) => byId.has(id));
    resetRailDrag();
    if (targetId) groupServers(source, targetId);
  });
  return wrap;
}

function renderRail() {
  const wrap = $("railServers");
  if (!wrap) return;
  wrap.innerHTML = "";
  const byId = new Map(state.servers.map((s) => [s.id, s]));
  const grouped = new Set();
  for (const folder of (state.serverFolders || [])) {
    const ids = (folder.servers || []).filter((id) => byId.has(id) && !grouped.has(id));
    if (!ids.length) continue;
    ids.forEach((id) => grouped.add(id));
    wrap.appendChild(railFolderEl({ ...folder, servers: ids }, byId));
  }
  for (const s of state.servers) {
    if (!grouped.has(s.id)) wrap.appendChild(railServerButton(s));
  }
  $("dmHomeBtn").classList.toggle(
    "active",
    !state.serverId && state.bottomNav !== "friends" && state.bottomNav !== "notifications"
  );
  const dmUnread = Object.values(state.unread.dms || {}).reduce((a, b) => a + b, 0);
  const hb = $("dmHomeBtn");
  hb.innerHTML = "💬" + (dmUnread ? `<span class="rail-badge">${dmUnread > 99 ? "99+" : dmUnread}</span>` : "");
  renderInboxBadge();
}

/* ---------------- server folder settings ---------------- */

const FOLDER_COLORS = [
  { value: "", label: "Default colour" },
  { value: "#5b8cff", label: "Ocean Blue" },
  { value: "#8b5cf6", label: "Royal Violet" },
  { value: "#ff5fa2", label: "Bubblegum Pink" },
  { value: "#ff8a3d", label: "Sunset Orange" },
  { value: "#ffd166", label: "Golden Yellow" },
  { value: "#3ddc97", label: "Mint Green" },
  { value: "#00d5ff", label: "Cyan Glow" },
  { value: "#ff4d5e", label: "Ruby Red" },
];

function closeFolderModal() {
  state.folderEditId = "";
  const modal = $("folderModal");
  if (modal) modal.classList.add("hidden");
}

function openFolderModal(folderId) {
  const folder = (state.serverFolders || []).find((f) => f.id === folderId);
  if (!folder) return toast("Folder not found", "error");
  state.folderEditId = folderId;
  state.folderColorDraft = /^#[0-9a-f]{6}$/i.test(String(folder.color || "")) ? String(folder.color).toLowerCase() : "";
  const modal = $("folderModal");
  if (!modal) return;
  modal.classList.remove("hidden");
  renderFolderModal();
}

function renderFolderModal() {
  const body = $("folderModalBody");
  const folder = (state.serverFolders || []).find((f) => f.id === state.folderEditId);
  if (!body || !folder) return;
  const canColor = hasChatAppPlus();
  const plusLimit = state.folderMeta.plus_folder_limit || 25;
  const freeLimit = state.folderMeta.free_folder_limit || 5;
  const currentColor = /^#[0-9a-f]{6}$/i.test(String(state.folderColorDraft || "")) ? state.folderColorDraft.toLowerCase() : "";
  const swatches = FOLDER_COLORS.map((c) => {
    const selected = currentColor === c.value;
    return `<button type="button" class="folder-swatch${selected ? " active" : ""}${c.value ? "" : " default"}" data-folder-swatch="${esc(c.value)}" title="${esc(c.label)}" aria-label="${esc(c.label)}" aria-pressed="${selected ? "true" : "false"}"${c.value ? ` style="background:${esc(c.value)}"` : ""}></button>`;
  }).join("");
  const colorControls = canColor
    ? `<div class="folder-swatches" role="group" aria-label="Folder colours">${swatches}</div>
       <div class="folder-custom-row">
         <label for="folderCustomColor">Custom colour</label>
         <input type="color" id="folderCustomColor" value="${esc(currentColor || "#5b8cff")}" aria-label="Pick a custom folder colour">
         <button type="button" class="mini" id="folderClearColor"${currentColor ? "" : " disabled"}>Use default</button>
       </div>`
    : `<div class="folder-color-locked">
         <div>🔒 <b>Folder colours are a ChatApp+ perk.</b><br><span class="muted tiny">ChatApp+ members can use preset colours or any custom colour, plus keep up to ${esc(plusLimit)} folders.</span></div>
         <button type="button" class="mini primary" id="folderUnlockPlus">Unlock with ChatApp+</button>
       </div>`;
  body.innerHTML = `
    <label>Folder name
      <input id="folderNameInput" maxlength="40" autocomplete="off" value="${esc(folder.name)}" placeholder="Folder name">
    </label>
    <div class="folder-color-section">
      <div class="folder-color-title"><b>Folder colour</b> ${canColor ? '<span class="shop-plus-badge">ChatApp+</span>' : '<span class="muted tiny">ChatApp+ perk</span>'}</div>
      ${colorControls}
      <div class="muted tiny">${canColor ? "Your folder colour shows in the server rail while ChatApp+ is active." : "Free accounts can organise servers into up to " + esc(freeLimit) + " folders."}</div>
    </div>
    <div class="muted tiny">${esc(folder.server_count || folder.servers.length)} servers in this folder. Drag any server icon onto another server or onto a folder to organise them.</div>
    <div class="folder-modal-actions">
      <button type="button" class="mini danger" id="folderDissolveBtn">Remove folder</button>
      <div class="folder-modal-buttons">
        <button type="button" class="link" id="folderCancelBtn">Cancel</button>
        <button type="button" class="mini primary" id="folderSaveBtn">Save folder</button>
      </div>
    </div>`;
  const custom = $("folderCustomColor");
  const clearBtn = $("folderClearColor");
  const syncColorUi = (fromCustom) => {
    const active = /^#[0-9a-f]{6}$/i.test(String(state.folderColorDraft || "")) ? String(state.folderColorDraft).toLowerCase() : "";
    body.querySelectorAll("[data-folder-swatch]").forEach((btn) => {
      const on = (btn.dataset.folderSwatch || "") === active;
      btn.classList.toggle("active", on);
      btn.setAttribute("aria-pressed", on ? "true" : "false");
    });
    if (custom && !fromCustom) custom.value = active || "#5b8cff";
    if (clearBtn) clearBtn.disabled = !active;
  };
  body.querySelectorAll("[data-folder-swatch]").forEach((btn) => {
    btn.onclick = () => {
      state.folderColorDraft = btn.dataset.folderSwatch || "";
      syncColorUi(false);
    };
  });
  if (custom) custom.oninput = () => {
    state.folderColorDraft = String(custom.value || "").toLowerCase();
    syncColorUi(true);
  };
  if (clearBtn) clearBtn.onclick = () => {
    state.folderColorDraft = "";
    syncColorUi(false);
  };
  const unlock = $("folderUnlockPlus");
  if (unlock) unlock.onclick = () => { closeFolderModal(); openShop(); };
  $("folderCancelBtn").onclick = closeFolderModal;
  $("folderSaveBtn").onclick = saveServerFolder;
  $("folderDissolveBtn").onclick = dissolveServerFolder;
}

async function saveServerFolder() {
  const folder = (state.serverFolders || []).find((f) => f.id === state.folderEditId);
  if (!folder) return;
  const nameInput = $("folderNameInput");
  const name = String(nameInput ? nameInput.value : "").trim();
  if (!name) { toast("Folder name cannot be empty", "error"); return; }
  const body = { name };
  const nextColor = /^#[0-9a-f]{6}$/i.test(String(state.folderColorDraft || "")) ? String(state.folderColorDraft).toLowerCase() : "";
  const existingColor = /^#[0-9a-f]{6}$/i.test(String(folder.color || "")) ? String(folder.color).toLowerCase() : "";
  if (hasChatAppPlus() && nextColor !== existingColor) body.color = nextColor;
  const btn = $("folderSaveBtn");
  if (btn) btn.disabled = true;
  try {
    const r = await api(`/users/me/server-folders/${encodeURIComponent(folder.id)}`, { method: "PATCH", body });
    applyServerFolders(r);
    toast("Folder saved");
    closeFolderModal();
  } catch (e) {
    if (btn) btn.disabled = false;
    toast(friendly(e), "error");
  }
}

async function dissolveServerFolder() {
  const folder = (state.serverFolders || []).find((f) => f.id === state.folderEditId);
  if (!folder) return;
  if (!confirm(`Remove "${folder.name}"? Its servers will stay joined and appear ungrouped.`)) return;
  const btn = $("folderDissolveBtn");
  if (btn) btn.disabled = true;
  try {
    const r = await api(`/users/me/server-folders/${encodeURIComponent(folder.id)}`, { method: "DELETE" });
    applyServerFolders(r);
    toast(r.message || "Folder removed");
    closeFolderModal();
  } catch (e) {
    if (btn) btn.disabled = false;
    toast(friendly(e), "error");
  }
}

function inboxTotal() {
  return ["channels", "dms", "threads"].reduce(
    (sum, key) => sum + Object.values(state.unread[key] || {}).reduce((a, b) => a + b, 0),
    0,
  );
}

function renderInboxBadge() {
  const el = $("inboxBadge");
  const n = inboxTotal();
  if (el) {
    el.textContent = n > 99 ? "99+" : String(n);
    el.classList.toggle("hidden", !n);
  }
  updateAppBadge(n);
  renderBottomNav();
}

/* App icon badge: 1-99 shows the number, >99 shows only a dot. The web
   Badging API updates installed PWA/taskbar icons; the title and favicon are
   fallbacks for a normal browser tab. */
function updateAppBadge(count) {
  const n = Number.isFinite(Number(count)) ? Math.max(0, Math.floor(Number(count))) : 0;
  const changed = state.appBadge !== n;
  state.appBadge = n;
  if (changed) {
    document.title = n <= 0 ? "ChatApp" : `(${n > 99 ? "99+" : n}) ChatApp`;
    try {
      if (n <= 0) {
        if (navigator.clearAppBadge) navigator.clearAppBadge();
      } else if (n > 99) {
        if (navigator.setAppBadge) navigator.setAppBadge();
      } else if (navigator.setAppBadge) {
        navigator.setAppBadge(n);
      }
    } catch { }
    updateFaviconBadge(n);
  }
}

function updateFaviconBadge(n) {
  const link = document.querySelector('link[rel~="icon"]');
  if (!link) return;
  if (n <= 0) {
    link.href = "icons/icon-192.png";
    return;
  }
  const seq = (state.faviconSeq || 0) + 1;
  state.faviconSeq = seq;
  const paint = (img) => {
    if (state.faviconSeq !== seq) return;
    try {
      const canvas = document.createElement("canvas");
      canvas.width = 64;
      canvas.height = 64;
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.drawImage(img, 0, 0, 64, 64);
      ctx.beginPath();
      ctx.arc(46, 46, 17, 0, Math.PI * 2);
      ctx.fillStyle = "#e11d48";
      ctx.fill();
      ctx.lineWidth = 3;
      ctx.strokeStyle = "rgba(8, 12, 19, .9)";
      ctx.stroke();
      if (n <= 99) {
        ctx.fillStyle = "#ffffff";
        ctx.font = `800 ${n > 9 ? 21 : 25}px "Segoe UI", sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "middle";
        ctx.fillText(String(n), 46, 48);
      }
      link.href = canvas.toDataURL("image/png");
    } catch { }
  };
  const base = state.faviconBase;
  if (base && base.complete && base.naturalWidth) {
    paint(base);
    return;
  }
  const img = new Image();
  img.onload = () => {
    state.faviconBase = img;
    paint(img);
  };
  img.src = "icons/icon-192.png";
}

function clearThreadContext() {
  state.thread = null;
  state.threadParentId = "";
  state.threadParentName = "";
  state.threadsList = [];
  $("threadBanner").classList.add("hidden");
  $("threadBackBtn").classList.add("hidden");
}

function showThreadContext(thread) {
  state.thread = thread;
  state.threadParentId = thread.parent_channel_id || thread.parent_id || "";
  const parent = state.channels.find((c) => c.id === state.threadParentId);
  state.threadParentName = parent ? parent.name : (thread.parent_channel_name || "");
  $("threadBanner").classList.remove("hidden");
  $("threadBannerName").textContent = thread.name || "Thread";
  $("threadBannerSub").textContent =
    `in #${state.threadParentName || "channel"}` +
    (thread.root_preview ? ` · ${thread.root_preview}` : "");
  $("threadBackBtn").classList.remove("hidden");
  $("threadsBtn").classList.remove("hidden");
}

async function openServer(id, channelId = "", anchor = "") {
  closeMobilePanels();
  const seq = ++state.serverLoadSeq;
  state.serverId = id; state.dmId = ""; state.channelId = ""; state.view = null;
  updateE2eeUi();
  state.collapsedCommunities.delete(id);
  state.channels = state.serverChannels[id] || [];
  clearThreadContext();
  const srv = state.servers.find((s) => s.id === id);
  setSidebarMode("server");
  state.members = []; renderMembers();
  renderRail();
  setChatHeader({
    icon: initial(srv ? srv.name : "S"),
    title: srv ? srv.name : "Server",
    subtitle: "Community",
  });
  setBottomNavActive("chats");
  clearChat("Loading…");
  $("chatFilter").classList.add("hidden");
  updateChanNotifButton();
  updateCallButtons();
  updateServerSettingsButton();
  renderChannels();
  try {
    const [chResp, memResp] = await Promise.all([
      api(`/servers/${id}/channels`),
      api(`/servers/${id}/members`).catch(() => ({ members: [] })),
    ]);
    if (state.serverId !== id || seq !== state.serverLoadSeq) return;
    state.channels = chResp.channels || [];
    state.serverChannels[id] = state.channels;
    state.members = memResp.members || [];
    for (const m of state.members) state.statusById[m.id] = m.status;
    renderChannels();
    loadVoiceRooms(id);
    renderMembers();
    updateServerSettingsButton();
    setChatHeader({
      icon: initial(srv ? srv.name : "S"),
      title: srv ? srv.name : "Server",
      subtitle: `${state.members.length} ${state.members.length === 1 ? "member" : "members"}`,
    });
    const firstText = state.channels.find((c) => c.type === 0);
    const wanted = channelId && state.channels.some((c) => c.id === channelId) ? channelId : "";
    const target = wanted || (firstText && firstText.id);
    if (target) openChannel(target, wanted ? anchor : "");
    else {
      clearChat("No text channels yet — use ＋ Voice channel to start a group call.");
      renderChannels();
    }
  } catch (e) {
    if (state.serverId !== id || seq !== state.serverLoadSeq) return;
    if (isTransientError(e)) {
      clearChat("Reconnecting…");
      setTimeout(() => {
        if (state.serverId === id && seq === state.serverLoadSeq) openServer(id, channelId, anchor);
      }, 3000);
    } else {
      clearChat(friendly(e));
    }
  }
}

async function createVoiceChannel(serverId) {
  if (!serverId) return;
  const raw = prompt("New voice channel name:", "Lounge");
  if (raw === null) return;
  const name = raw.trim();
  if (!name) { toast("Enter a channel name", "error"); return; }
  try {
    const ch = await api(`/servers/${serverId}/channels`, {
      method: "POST",
      body: { name, type: 1 },
    });
    const current = state.serverChannels[serverId] || [];
    if (!current.some((c) => c.id === ch.id)) current.push(ch);
    state.serverChannels[serverId] = current;
    if (state.serverId === serverId) state.channels = current;
    renderChannels();
    toast(`Voice channel 🔊 ${ch.name} created — click it to start a group call`);
  } catch (e) {
    toast(friendly(e), "error");
  }
}

function renderChannels() {
  const area = $("channelArea");
  if (!area) return;
  const scroller = area.closest(".sidebar-scroll");
  const keepScroll = scroller ? scroller.scrollTop : 0;
  area.innerHTML = "";
  if (!state.servers.length) {
    area.innerHTML = '<div class="community-empty">No communities yet. Use ＋ to create or join one.</div>';
    if (scroller) scroller.scrollTop = keepScroll;
    return;
  }
  for (const s of state.servers) {
    const group = document.createElement("div");
    const collapsed = state.collapsedCommunities.has(s.id);
    group.className = "community-group" + (collapsed ? " collapsed" : "");
    const head = document.createElement("div");
    head.className = "community-head" + (state.serverId === s.id ? " active" : "");
    head.dataset.server = s.id;
    const srvUnread = state.unread.servers[s.id] || 0;
    head.innerHTML =
      `<span class="community-avatar">${esc(initial(s.name))}</span>` +
      `<span class="community-name">${esc(s.name)}</span>` +
      (srvUnread ? `<span class="count-pill">${srvUnread > 99 ? "99+" : srvUnread}</span>` : "") +
      `<span class="community-chev">⌄</span>`;
    head.onclick = () => {
      if (state.serverId !== s.id) { openServer(s.id); return; }
      if (state.collapsedCommunities.has(s.id)) state.collapsedCommunities.delete(s.id);
      else state.collapsedCommunities.add(s.id);
      renderChannels();
    };
    group.appendChild(head);

    const list = document.createElement("div");
    list.className = "community-channels";
    const channels = state.serverChannels[s.id] || (s.id === state.serverId ? state.channels : null);
    if (channels === null || channels === undefined) {
      list.innerHTML = '<div class="community-empty">Loading…</div>';
    } else {
      if (!channels.length) {
        list.innerHTML = '<div class="community-empty">No channels</div>';
      }
      for (const c of channels) {
        const el = document.createElement("div");
        const isVoice = c.type === 1;
        const active = state.serverId === s.id && state.view && (
          (state.view.kind === "channel" && state.view.id === c.id) ||
          (state.view.kind === "thread" && state.threadParentId === c.id)
        );
        const voiceJoined = isVoice && window.ChatAppVoice &&
          typeof window.ChatAppVoice.currentChannelId === "function" &&
          window.ChatAppVoice.currentChannelId() === c.id;
        el.className = "chan" + (active ? " active" : "") + (voiceJoined ? " voice-active" : "");
        el.dataset.channel = c.id;
        const n = state.unread.channels[c.id] || 0;
        const tn = state.inboxItems.filter(
          (it) => it.kind === "thread" && it.parent_channel_id === c.id
        ).reduce((sum, it) => sum + (it.unread_count || 0), 0);
        const voiceList = isVoice ? (state.voiceRooms[c.id] || []) : [];
        const voiceCount = isVoice && voiceList.length
          ? `<span class="voice-count" title="${esc(voiceList.map((p) => p.username || "Someone").join(", "))}">${voiceList.length > 99 ? "99+" : voiceList.length}</span>`
          : "";
        el.innerHTML = `<span class="hash">${c.type === 0 ? "#" : "🔊"}</span><span class="name">${esc(c.name)}</span>` +
          voiceCount +
          (tn ? `<span class="thread-pill" title="Unread thread replies">🧵 ${tn > 99 ? "99+" : tn}</span>` : "") +
          (n ? `<span class="count-pill">${n > 99 ? "99+" : n}</span>` : "");
        el.onclick = () => {
          if (isVoice) {
            if (state.serverId !== s.id) {
              openServer(s.id).then(() => window.ChatAppVoice?.join(c.id));
            } else {
              window.ChatAppVoice?.join(c.id);
            }
            return;
          }
          if (c.type !== 0) { toast("That channel type isn't available in the web version yet."); return; }
          if (state.serverId !== s.id) openServer(s.id, c.id);
          else openChannel(c.id);
        };
        list.appendChild(el);
      }
      if (s.id === state.serverId) {
        const add = document.createElement("button");
        add.type = "button";
        add.className = "new-voice-btn";
        add.title = "Create a voice channel for group calls";
        add.textContent = "＋ Voice channel";
        add.onclick = (ev) => {
          ev.stopPropagation();
          createVoiceChannel(s.id);
        };
        list.appendChild(add);
      }
    }
    group.appendChild(list);
    area.appendChild(group);
  }
  if (scroller) scroller.scrollTop = keepScroll;
}

function revealActiveChannel() {
  requestAnimationFrame(() => {
    const el = document.querySelector("#channelArea .chan.active") ||
      document.querySelector("#channelArea .community-head.active");
    if (el) el.scrollIntoView({ block: "nearest", inline: "nearest" });
  });
}

/* ---------------- chat ---------------- */

function clearChat(text) {
  state.seenIds = new Set();
  state.oldestId = ""; state.hasMore = true;
  $("messages").innerHTML = `<div class="empty-hint">${esc(text)}</div>`;
  $("typing").textContent = "";
  $("composerInput").disabled = true;
  $("sendBtn").disabled = true;
}

function isMobileLayout() {
  return window.matchMedia("(max-width: 1024px)").matches;
}

function closeMobileMenu() {
  const menu = $("mobileMenu");
  if (menu) menu.classList.add("hidden");
}

function closeMobileSidebar() {
  const sidebar = $("sidebar");
  const backdrop = $("sidebarBackdrop");
  if (sidebar) sidebar.classList.remove("open");
  if (backdrop) backdrop.classList.remove("show");
}

function closeMobileMembers() {
  const panel = $("membersPanel");
  const backdrop = $("membersBackdrop");
  if (panel) panel.classList.add("hidden");
  if (backdrop) backdrop.classList.remove("show");
}

function closeMobilePanels() {
  if (!isMobileLayout()) return;
  closeMobileSidebar();
  closeMobileMembers();
  closeMobileMenu();
}

function toggleMobileSidebar() {
  const app = $("appView");
  if (!app) return;
  const collapsed = app.classList.toggle("sidebar-collapsed");
  if (!collapsed) closeMobileMembers();
  closeMobileMenu();
}

function toggleMembersPanel() {
  const panel = $("membersPanel");
  const backdrop = $("membersBackdrop");
  if (!panel) return;
  if (panel.classList.contains("hidden")) {
    if (isMobileLayout()) {
      closeMobileSidebar();
      backdrop.classList.add("show");
    }
    panel.classList.remove("hidden");
  } else {
    panel.classList.add("hidden");
    backdrop.classList.remove("show");
  }
}

async function mobileAction(action) {
  closeMobileMenu();
  if (action === "refresh-app") {
    try {
      const regs = await navigator.serviceWorker.getRegistrations();
      await Promise.all(regs.map((r) => r.unregister()));
      if (window.caches) {
        const keys = await caches.keys();
        await Promise.all(keys.map((k) => caches.delete(k)));
      }
    } catch { }
    location.reload();
    return;
  }
  if (action === "search") return openSearch();
  if (action === "shop") return openShop();
  if (action === "inbox") return openInbox();
  if (action === "threads") return openThreadsModal();
  if (action === "saved") return openSaved();
  if (action === "server-settings") return openServerSettings();
  if (action === "appearance") {
    openSettings();
    loadSettingsTab("appearance");
    return;
  }
  if (action === "invite") return openInvites();
  if (action === "members") return toggleMembersPanel();
  if (action === "notif") return cycleChanNotif();
  if (action === "notif-settings") {
    openSettings();
    loadSettingsTab("notif");
    return;
  }
  if (action === "community") return window.ChatAppCommunity?.open("feedback");
  if (action === "credits") return openCredits();
  if (action === "voice-call") return $("callVoiceBtn").click();
  if (action === "video-call") return $("callVideoBtn").click();
  if (action === "screen-call") return $("callScreenBtn").click();
}

async function handleBottomNav(name) {
  closeMobileMenu();
  if (name === "home") {
    await openDmHome();
    setBottomNavActive("home");
    return;
  }
  if (name === "chats") {
    setBottomNavActive("chats");
    await openInbox();
    return;
  }
  if (name === "notifications") {
    setBottomNavActive("notifications");
    const panel = $("notifPanel");
    panel.classList.toggle("hidden");
    if (!panel.classList.contains("hidden")) renderBell();
    return;
  }
  if (name === "friends") {
    await openFriendsHome();
    const area = $("friendsArea");
    if (area) {
      area.scrollIntoView({ behavior: "smooth", block: "start" });
      area.classList.add("nav-highlight");
      setTimeout(() => area.classList.remove("nav-highlight"), 1200);
    }
    return;
  }
  if (name === "shop") {
    openShop();
  }
}

async function openChannel(id, anchor) {
  closeMobilePanels();
  let ch = state.channels.find((c) => c.id === id);
  if (!ch) {
    let owner = "";
    for (const [sid, chs] of Object.entries(state.serverChannels)) {
      if ((chs || []).some((c) => c.id === id)) { owner = sid; break; }
    }
    if (owner && owner !== state.serverId) {
      await openServer(owner, id, anchor);
      return;
    }
    if (state.serverId) {
      await openServer(state.serverId, id, anchor);
      return;
    }
    toast("Channel not found.");
    return;
  }
  if (ch.type === 1) {
    window.ChatAppVoice?.join(id);
    return;
  }
  if (ch.type !== 0) {
    toast("That channel type isn't available in the web version yet.");
    return;
  }
  state.channelId = id; state.dmId = ""; state.view = { kind: "channel", id };
  updateE2eeUi();
  state.pendingAnchor = anchor || "";
  clearThreadContext();
  $("threadsBtn").classList.remove("hidden");
  const srv = state.servers.find((s) => s.id === state.serverId);
  setChatHeader({
    icon: ch && ch.type !== 0 ? "🔊" : "#",
    title: "# " + (ch ? ch.name : "channel"),
    subtitle: srv ? `${srv.name}${state.members.length ? ` · ${state.members.length} members` : ""}` : "Channel",
  });
  setBottomNavActive("chats");
  $("chatFilter").classList.remove("hidden");
  $("composerInput").disabled = false;
  updateSendState();
  updateChanNotifButton();
  updateServerSettingsButton();
  renderChannels();
  revealActiveChannel();
  updateCallButtons();
  await loadMessages();
  markRead(true);
}

async function openThread(thread) {
  if (!thread || !thread.id) return;
  closeMobilePanels();
  $("threadsModal").classList.add("hidden");
  $("inboxModal").classList.add("hidden");
  state.dmId = "";
  state.channelId = thread.parent_channel_id || state.channelId;
  state.view = { kind: "thread", id: thread.id };
  updateE2eeUi();
  state.pendingAnchor = "";
  showThreadContext(thread);
  setChatHeader({
    icon: "🧵",
    title: thread.name || "Thread",
    subtitle: `Thread in #${state.threadParentName || "channel"}`,
  });
  setBottomNavActive("chats");
  $("chatFilter").classList.remove("hidden");
  $("composerInput").disabled = false;
  updateSendState();
  updateChanNotifButton();
  renderChannels();
  revealActiveChannel();
  updateCallButtons();
  await loadMessages();
  markRead(true);
}

async function backToParentChannel() {
  const parent = state.threadParentId || state.channelId;
  if (parent) {
    await openChannel(parent);
    return;
  }
  if (state.serverId) openServer(state.serverId);
  else openDmHome();
}

async function openOrCreateThread(m) {
  if (!m || !m.id) return;
  if (m.thread && m.thread.id) { await openThread(m.thread); return; }
  if (state.view && state.view.kind === "thread") return;
  if (!m.channel_id) return;
  try {
    const t = await api(`/channels/${m.channel_id}/messages/${m.id}/thread`, {
      method: "POST",
      body: {},
    });
    m.thread = t;
    state.msgs[m.id] = m;
    refreshMessage(m.id);
    await openThread(t);
  } catch (e) {
    toast(friendly(e), "error");
  }
}

function applyThreadEvent(p) {
  const t = p.thread || {};
  if (!t.id) return;
  const rootId = t.root_message_id || p.message_id || "";
  if (rootId && state.msgs[rootId]) {
    state.msgs[rootId].thread = t;
    refreshMessage(rootId);
  }
  const idx = state.threadsList.findIndex((x) => x.id === t.id);
  if (idx >= 0) state.threadsList[idx] = { ...state.threadsList[idx], ...t };
  else state.threadsList.push(t);
  if (state.thread && state.thread.id === t.id) {
    state.thread = { ...state.thread, ...t };
    $("threadBannerName").textContent = state.thread.name || "Thread";
    if (state.thread.root_preview) {
      $("threadBannerSub").textContent =
        `in #${state.threadParentName || "channel"} · ${state.thread.root_preview}`;
    }
    if (state.view && state.view.kind === "thread" && state.view.id === t.id) {
      $("chatTitle").textContent = "🧵 " + (state.thread.name || "Thread");
    }
  }
  if (!$("threadsModal").classList.contains("hidden")) renderThreadsModal();
}

async function openThreadsModal() {
  const parentId = state.view && state.view.kind === "thread"
    ? state.threadParentId
    : state.channelId;
  if (!parentId) return;
  $("threadsModal").classList.remove("hidden");
  $("threadsList").innerHTML = '<div class="inbox-empty">Loading threads…</div>';
  try {
    const r = await api(`/channels/${parentId}/threads`);
    state.threadsList = r.threads || [];
    renderThreadsModal();
  } catch (e) {
    $("threadsList").innerHTML = `<div class="inbox-empty">${esc(friendly(e))}</div>`;
  }
}

function renderThreadsModal() {
  const box = $("threadsList");
  if (!box) return;
  if (!state.threadsList.length) {
    box.innerHTML = '<div class="threads-empty">No threads yet. Hover a message and press 🧵 to start one.</div>';
    return;
  }
  box.innerHTML = "";
  const sorted = [...state.threadsList].sort(
    (a, b) => (b.last_message_at || "").localeCompare(a.last_message_at || ""),
  );
  for (const t of sorted) {
    const el = document.createElement("div");
    el.className = "thread-row";
    el.innerHTML =
      `<div class="thread-row-icon">🧵</div>` +
      `<div class="thread-row-main"><div class="thread-row-title">${esc(t.name || "Thread")}</div>` +
      `<div class="thread-row-sub">${t.message_count || 0} ${t.message_count === 1 ? "message" : "messages"}` +
      (t.last_message_preview ? ` · ${esc((t.last_message_author || "") + ": " + t.last_message_preview)}` : "") +
      `</div></div>` +
      `<div class="thread-row-badges">` +
      (t.mention_count ? `<span class="mention-pill">${t.mention_count} mention${t.mention_count === 1 ? "" : "s"}</span>` : "") +
      (t.unread_count ? `<span class="count-pill">${t.unread_count > 99 ? "99+" : t.unread_count}</span>` : "") +
      `</div>`;
    el.onclick = () => openThread(t);
    box.appendChild(el);
  }
}

/* ---------------- E2EE status / verification UI ---------------- */

function e2eeViewStatus() {
  const d = state.view && state.view.kind === "dm" ? state.dms.find((x) => x.id === state.view.id) : null;
  const peer = currentDmPeer();
  if (!state.e2eeReady) {
    return { kind: "unavailable", label: "Locked", detail: state.e2eeError || "Encryption is not ready.", d, peer };
  }
  if (!d || d.is_group) {
    return { kind: "group", label: "Not encrypted", d, peer };
  }
  const E = window.ChatAppE2EE;
  const sec = peer && E ? E.getPeerSecurity(peer.id) : null;
  const st = sec ? sec.status : "no_keys";
  if (st === "changed") return { kind: "changed", label: "Key changed", d, peer, sec };
  if (st === "pending_approval") return { kind: "pending_approval", label: "New device", d, peer, sec };
  if (st === "verified") return { kind: "verified", label: "Verified", d, peer, sec };
  if (st === "unverified") return { kind: "unverified", label: "Unverified", d, peer, sec };
  return { kind: "no_keys", label: "Encrypted", d, peer, sec };
}

function updateE2eeUi() {
  const badge = $("e2eeBadge");
  const banner = $("e2eeBanner");
  const isDm = !!(state.view && state.view.kind === "dm");
  if (badge) badge.classList.toggle("hidden", !isDm);
  updateDmComposerHint();
  updateSendState();
  if (!isDm) {
    if (banner) { banner.classList.add("hidden"); banner.innerHTML = ""; }
    return;
  }
  const st = e2eeViewStatus();
  if (badge) {
    badge.textContent = "🔒 " + st.label;
    badge.className = "e2ee-badge " + st.kind;
    badge.title = "Encryption and identity details";
  }
  if (!banner) return;
  banner.className = "e2ee-banner";
  if (st.kind === "unavailable") {
    banner.classList.add("warn");
    banner.innerHTML = `<span>🔒 Encryption is unavailable in this browser. ${esc(st.detail)} Direct messages are locked.</span>` +
      `<button class="mini" id="e2eeRetryBtn">Retry</button>`;
    const retry = $("e2eeRetryBtn");
    if (retry) retry.onclick = async () => {
      showLoader("Preparing end-to-end encryption…");
      await ensureE2EE();
      hideLoader();
      if (state.e2eeReady && state.view && state.view.kind === "dm") await loadMessages();
      updateE2eeUi();
    };
  } else if (st.kind === "group") {
    banner.classList.add("warn");
    banner.innerHTML = "<span>👥 Group direct messages are not end-to-end encrypted yet. Until MLS group messaging is enabled, sending is disabled.</span>";
  } else if (st.kind === "changed") {
    banner.classList.add("warn");
    banner.innerHTML = `<span>⚠️ Security key changed for <b>${esc(st.peer.username)}</b>. Sending and decrypting new messages is blocked until you review the key.</span>` +
      `<button class="mini" id="securityOpenBtn">Review keys</button>`;
    const btn = $("securityOpenBtn"); if (btn) btn.onclick = openSecurityModal;
  } else if (st.kind === "pending_approval") {
    banner.classList.add("warn");
    banner.innerHTML = `<span>A new device appeared for <b>${esc(st.peer.username)}</b>. Sending is blocked until you approve it in Security details.</span>` +
      `<button class="mini" id="securityOpenBtn">Review device</button>`;
    const btn = $("securityOpenBtn"); if (btn) btn.onclick = openSecurityModal;
  } else if (st.kind === "unverified") {
    banner.innerHTML = `<span>🔐 Messages are end-to-end encrypted. Verify <b>${esc(st.peer.username)}</b>'s safety number to mark this conversation as verified.</span>` +
      `<button class="mini" id="securityOpenBtn">Verify</button>`;
    const btn = $("securityOpenBtn"); if (btn) btn.onclick = openSecurityModal;
  } else if (st.kind === "no_keys") {
    banner.innerHTML = `<span>🔐 Waiting for <b>${esc(st.peer.username)}</b> to set up encryption keys on a web browser.</span>` +
      `<button class="mini" id="securityOpenBtn">Details</button>`;
    const btn = $("securityOpenBtn"); if (btn) btn.onclick = openSecurityModal;
  } else {
    banner.classList.add("hidden");
    banner.innerHTML = "";
  }
  banner.classList.toggle("hidden", !banner.innerHTML);
}

function closeSecurityModal() {
  const modal = $("securityModal");
  if (modal) modal.classList.add("hidden");
}

function openSecurityModal() {
  if (!state.view || state.view.kind !== "dm") return;
  const modal = $("securityModal");
  if (!modal) return;
  modal.classList.remove("hidden");
  renderSecurityModal();
}

async function renderSecurityModal() {
  const body = $("securityBody");
  if (!body) return;
  if (!state.view || state.view.kind !== "dm") { closeSecurityModal(); return; }
  body.innerHTML = '<div class="muted small">Loading encryption details…</div>';
  const st = e2eeViewStatus();
  const peer = currentDmPeer();
  if (!st.d) {
    body.innerHTML = '<div class="e2ee-warning">This conversation is not available.</div>';
    return;
  }
  if (st.d.is_group) {
    body.innerHTML = '<div class="e2ee-warning">Group direct messages are not end-to-end encrypted yet. The future group design uses MLS (Message Layer Security) with per-member key packages; shared-password or server-readable group encryption is intentionally not used.</div>';
    return;
  }
  if (!state.e2eeReady) {
    body.innerHTML = `<div class="e2ee-warning">Encryption could not start on this browser:<br>${esc(state.e2eeError || "Unknown error")}</div>` +
      `<button class="primary" data-e2ee-action="retry">Retry encryption setup</button>`;
    return;
  }
  const E = window.ChatAppE2EE;
  if (!E) {
    body.innerHTML = '<div class="e2ee-warning">The encryption module is unavailable.</div>';
    return;
  }
  let refreshErr = "";
  let sec = peer ? E.getPeerSecurity(peer.id) : null;
  let own = null;
  let ownDevices = [];
  try { own = await E.getOwnInfo(); } catch { }
  try { ownDevices = (await api("/e2ee/devices")).devices || []; } catch { }
  if (peer) {
    try { sec = await E.refreshPeerDirectory(peer.id); }
    catch (e) { refreshErr = (e && e.message) || "Could not refresh the key directory."; sec = E.getPeerSecurity(peer.id); }
  }
  updateE2eeUi();
  const peerRows = [];
  if (peer && sec) {
    for (const dev of sec.devices) {
      const fp = await E.fingerprintForDevice({
        user_id: peer.id, device_id: dev.device_id,
        identity_key: dev.identity_key, signing_key: dev.signing_key,
      });
      const pendingFp = dev.changed ? await E.fingerprintForDevice({
        user_id: peer.id, device_id: dev.device_id,
        identity_key: dev.pending_identity_key, signing_key: dev.pending_signing_key,
      }) : "";
      const pendingNew = !!(dev.pending_approval || dev.approved === false);
      const cls = dev.changed ? "changed" : dev.verified ? "verified" : "unverified";
      const label = dev.changed ? "Key changed - review required"
        : pendingNew ? "New device - approval required" : dev.verified ? "Verified" : "Not verified";
      let actions = "";
      if (dev.changed) {
        actions = `<div class="e2ee-keychange">` +
          `<div class="muted tiny">Previous key fingerprint</div><code class="e2ee-fp">${esc(fp)}</code>` +
          `<div class="muted tiny" style="margin-top:6px">New key fingerprint</div><code class="e2ee-fp new">${esc(pendingFp)}</code>` +
          `<div class="actions" style="margin-top:8px">` +
          `<button class="mini danger" data-e2ee-action="accept" data-device="${esc(dev.device_id)}">Accept new key</button>` +
          `<button class="mini" data-e2ee-action="keepblocked" data-device="${esc(dev.device_id)}">Keep blocked</button>` +
          `</div><div class="muted tiny">Only accept after verifying the new fingerprint with ${esc(peer.username)} in person or over another trusted channel.</div></div>`;
      } else if (pendingNew) {
        actions = `<div class="e2ee-keychange">` +
          `<div class="muted tiny">This device was not present in the earlier signed directory. Approve it only if you expect this new device.</div>` +
          `<div class="actions" style="margin-top:8px">` +
          `<button class="mini primary" data-e2ee-action="approve" data-device="${esc(dev.device_id)}">Approve new device</button>` +
          `<button class="mini" data-e2ee-action="keepblocked" data-device="${esc(dev.device_id)}">Keep blocked</button>` +
          `</div></div>`;
      } else {
        actions = `<div class="actions" style="margin-top:8px">` +
          (dev.verified
            ? `<button class="mini" data-e2ee-action="unverify" data-device="${esc(dev.device_id)}">Mark unverified</button>`
            : `<button class="mini primary" data-e2ee-action="verify" data-device="${esc(dev.device_id)}">Mark verified</button>`) +
          `</div>`;
      }
      peerRows.push(
        `<div class="e2ee-device ${cls}">` +
        `<div class="e2ee-device-head"><b>${esc(dev.device_name || "Device")}</b> <span class="e2ee-device-state ${cls}">${esc(label)}</span></div>` +
        `<div class="muted tiny">Device ${esc(dev.device_id.slice(0, 12))}… · key version ${esc(String(dev.key_version || 1))}</div>` +
        `<div class="muted tiny" style="margin-top:6px">Safety number (fingerprint)</div><code class="e2ee-fp">${esc(fp)}</code>` +
        actions + `</div>`
      );
    }
  }
  const ownDevRows = ownDevices.map((d) => {
    const isCurrent = d.device_id === (own && own.device_id);
    return `<div class="e2ee-own-device"><div><b>${esc(d.device_name || "Device")}</b>${isCurrent ? ' <span class="e2ee-device-state verified">This browser</span>' : ""}</div>` +
      `<div class="muted tiny">Device ${esc((d.device_id || "").slice(0, 12))}… · key version ${esc(String(d.key_version || 1))} · ${esc(String(d.one_time_key_count ?? 0))} prekeys available</div>` +
      (!isCurrent ? `<button class="mini danger" data-e2ee-action="revoke-own" data-device="${esc(d.device_id)}">Revoke device</button>` : "") +
      `</div>`;
  }).join("");
  body.innerHTML =
    `<div class="e2ee-section">` +
      `<h3>This conversation</h3>` +
      `<p class="muted small">Messages between you and <b>${esc(peer ? peer.username : "this person")}</b> are encrypted in your browser with the Olm protocol using the audited vodozemac Double Ratchet implementation. The server receives only public keys and opaque per-device ciphertext envelopes.</p>` +
      `<div class="e2ee-tech">Protocol <b>olm_v1</b> · X25519 · Ed25519 · HKDF-SHA256 · Olm AEAD (AES-256-CBC + HMAC-SHA256)</div>` +
    `</div>` +
    `<div class="e2ee-section">` +
      `<h3>Your device</h3>` +
      (own ? `<div class="e2ee-device verified"><div class="e2ee-device-head"><b>${esc(own.device_name || "This browser")}</b> <span class="e2ee-device-state verified">Local identity</span></div>` +
        `<div class="muted tiny">Device ${esc(own.device_id.slice(0, 12))}… · key version ${esc(String(own.key_version || 1))}</div>` +
        `<div class="muted tiny" style="margin-top:6px">Your device fingerprint</div><code class="e2ee-fp">${esc(own.fingerprint)}</code></div>` : `<div class="muted small">Unavailable</div>`) +
      (ownDevRows ? `<div class="e2ee-own-list">${ownDevRows}</div>` : "") +
      `<p class="muted tiny">Private keys never leave this browser and are encrypted at rest in an IndexedDB vault. Clearing site data removes this device identity; old messages cannot be decrypted on this browser afterwards. Use one active tab per browser profile when sending.</p>` +
    `</div>` +
    `<div class="e2ee-section">` +
      `<h3>${esc(peer ? peer.username : "Recipient")}'s devices</h3>` +
      (refreshErr ? `<div class="e2ee-warning">Could not refresh keys: ${esc(refreshErr)}</div>` : "") +
      (peerRows.length ? peerRows.join("") :
        `<div class="e2ee-warning">No encryption keys have been published by this person yet. Ask them to sign in to ChatApp in a modern web browser before messaging.</div>`) +
    `</div>` +
    `<p class="muted tiny">Verification is local to this browser. Compare safety numbers in person or over a different trusted channel. Key changes are blocked until you explicitly accept them.</p>`;
}

async function handleSecurityModalClick(e) {
  const btn = e.target.closest("[data-e2ee-action]");
  if (!btn) return;
  const action = btn.dataset.e2eeAction;
  const deviceId = btn.dataset.device || "";
  const E = window.ChatAppE2EE;
  try {
    if (action === "retry") {
      showLoader("Preparing end-to-end encryption…");
      await ensureE2EE();
      hideLoader();
      if (state.e2eeReady && state.view && state.view.kind === "dm") await loadMessages();
      await renderSecurityModal();
      return;
    }
    if (action === "keepblocked") { closeSecurityModal(); return; }
    if (action === "revoke-own") {
      if (!confirm("Revoke this encryption device? Messages sent to it later cannot be decrypted on that device.")) return;
      await api(`/e2ee/devices/${encodeURIComponent(deviceId)}`, { method: "DELETE" });
      toast("Device revoked");
      await renderSecurityModal();
      return;
    }
    const peer = currentDmPeer();
    if (!peer || !E) return;
    if (action === "verify") await E.verifyDevice(peer.id, deviceId, true);
    else if (action === "unverify") await E.verifyDevice(peer.id, deviceId, false);
    else if (action === "approve") {
      if (!confirm("Approve this new device for encrypted messages? Only approve a device you recognize.")) return;
      await E.approveDevice(peer.id, deviceId);
      toast("New device approved");
      await loadMessages();
    }
    else if (action === "accept") {
      if (!confirm("Accept this new security key? Only do this if you verified the new fingerprint with the person.")) return;
      await E.acceptKeyChange(peer.id, deviceId);
      toast("New key accepted — verifying is still recommended");
      await loadMessages();
    }
    updateE2eeUi();
    await renderSecurityModal();
  } catch (err) {
    toast((err && err.message) || "Could not update verification.", "error");
  }
}

function fillEncryptedReplyQuotes(msgs) {
  for (const m of msgs) {
    if (!isEncryptedMessage(m)) continue;
    // The reply target is also inside the authenticated Olm plaintext, so a
    // server cannot silently change which message is quoted.
    if (typeof m._e2ee_reply_to === "string") m.reply_to_id = m._e2ee_reply_to || "";
    if (!m.reply_to_id) continue;
    const r = (state.msgs && state.msgs[m.reply_to_id]) || msgs.find((x) => x.id === m.reply_to_id);
    if (!r) { m.reply_to_content = "Encrypted message"; continue; }
    const text = isEncryptedMessage(r)
      ? (r._e2ee_status === "ok" ? (r._plaintext || "") : "")
      : (r.content || "");
    m.reply_to_content = text ? text.slice(0, 120) : "Encrypted message";
  }
}

async function prepareDmMessages(dmId, msgs) {
  const d = state.dms.find((x) => x.id === dmId);
  const isGroup = !!(d && d.is_group);
  for (const m of msgs) {
    if (!isEncryptedMessage(m)) {
      if (m.dm_id) m._legacy = true;
    } else if (isGroup) {
      m._e2ee_status = "error";
      m._e2ee_error = "Group direct messages are not end-to-end encrypted yet.";
    }
  }
  if (isGroup) { updateE2eeUi(); return; }
  if (!state.e2eeReady) await ensureE2EE();
  const E = window.ChatAppE2EE;
  const dm = state.dms.find((x) => x.id === dmId);
  const peer = dm && !dm.is_group ? (dm.participants || []).find((p) => p.id !== state.me.id) : null;
  if (state.e2eeReady && E && peer) {
    try { await E.refreshPeerDirectory(peer.id); } catch { /* pinned keys still verify incoming envelopes */ }
  }
  if (!msgs.some(isEncryptedMessage)) { updateE2eeUi(); return; }
  if (!state.e2eeReady || !E) {
    for (const m of msgs) {
      if (!isEncryptedMessage(m)) continue;
      m._e2ee_status = "error";
      m._e2ee_error = state.e2eeError || "Encryption is unavailable in this browser.";
    }
    updateE2eeUi();
    return;
  }
  for (const m of msgs) {
    if (!isEncryptedMessage(m) || m._e2ee_status === "ok") continue;
    if (!m.e2ee) {
      m._e2ee_status = "error";
      m._e2ee_error = "Encrypted envelope data is missing.";
      continue;
    }
    try {
      const res = await E.decryptMessage(m);
      if (res && res.status === "ok") m._e2ee_reply_to = res.reply_to || "";
    } catch (e) {
      m._e2ee_status = "error";
      m._e2ee_error = (e && e.message) || "Could not decrypt this message.";
    }
  }
  fillEncryptedReplyQuotes(msgs);
  updateE2eeUi();
}

async function receiveDmMessage(p) {
  if (!p || !p.id) return;
  if (!isEncryptedMessage(p)) {
    p._legacy = true;
  } else {
    if (!state.e2eeReady) await ensureE2EE();
    const E = window.ChatAppE2EE;
    if (!state.e2eeReady || !E) {
      p._e2ee_status = "error";
      p._e2ee_error = state.e2eeError || "Encryption is unavailable in this browser.";
    } else {
      try {
        const res = await E.decryptMessage(p);
        if (res && res.status === "ok") p._e2ee_reply_to = res.reply_to || "";
      } catch (e) {
        p._e2ee_status = "error";
        p._e2ee_error = (e && e.message) || "Could not decrypt this message.";
      }
    }
  }
  if (isEncryptedMessage(p)) fillEncryptedReplyQuotes([p]);
  appendMessage(p, false);
  const mine = p.author_id === (state.me && state.me.id);
  const inView = state.view && state.view.kind === "dm" && p.dm_id === state.view.id;
  const seeingNow = inView && !document.hidden && document.hasFocus();
  if (!mine && !seeingNow) {
    if (p.dm_id) state.unread.dms[p.dm_id] = (state.unread.dms[p.dm_id] || 0) + 1;
    renderDmList();
    renderInboxBadge();
    loadUnread();
  } else if (inView && !mine) {
    markRead();
  }
  if (inView) updateE2eeUi();
}

function rerenderLoadedMessages() {
  const box = $("messages");
  if (!box || !state.view) return;
  for (const m of Object.values(state.msgs || {})) {
    const inView = (state.view.kind === "dm" && m.dm_id === state.view.id) ||
      ((state.view.kind === "channel" || state.view.kind === "thread") && m.channel_id === state.view.id);
    if (!inView) continue;
    const el = box.querySelector(`.msg[data-id="${CSS.escape(m.id)}"]`);
    if (el) el.replaceWith(buildMsgEl(m));
  }
}

async function openDmHome() {
  closeMobileMembers();
  closeMobileMenu();
  state.serverId = ""; state.channelId = ""; state.dmId = ""; state.view = null;
  updateE2eeUi();
  clearThreadContext();
  $("threadsBtn").classList.add("hidden");
  setBottomNavActive("home");
  setSidebarMode("home");
  renderRail();
  setChatHeader({ icon: "💬", title: "Direct messages", subtitle: "Your conversations and friends" });
  $("chatFilter").classList.add("hidden");
  clearChat("Select a conversation, or search for a user to start one.");
  updateChanNotifButton();
  updateServerSettingsButton();
  renderDmList();
  updateCallButtons();
  loadFriends();
}

async function openFriendsHome() {
  closeMobileMembers();
  closeMobileMenu();
  state.serverId = ""; state.channelId = ""; state.dmId = ""; state.view = null;
  updateE2eeUi();
  clearThreadContext();
  $("threadsBtn").classList.add("hidden");
  setBottomNavActive("friends");
  setSidebarMode("friends");
  renderRail();
  setChatHeader({ icon: "👥", title: "Friends", subtitle: "Your friends and requests" });
  $("chatFilter").classList.add("hidden");
  clearChat("Select a friend from the sidebar to start a conversation.");
  updateChanNotifButton();
  updateServerSettingsButton();
  renderDmList();
  updateCallButtons();
  await loadFriends();
}

async function loadDms() {
  try {
    const r = await api("/dms");
    state.dms = r.dms || [];
    for (const d of state.dms) for (const p of (d.participants || [])) state.statusById[p.id] = p.status;
    renderDmList();
  } catch (e) { toast(friendly(e), "error"); }
}

function dmDisplayName(d) {
  const other = (d.participants || []).find((p) => p.id !== (state.me && state.me.id));
  return d.is_group ? (d.name || "Group") : (other ? other.username : "DM");
}

function renderDmList() {
  const wrap = $("dmList");
  if (!wrap) return;
  wrap.innerHTML = "";
  const sorted = [...state.dms].sort((a, b) => (b.last_message_at || "").localeCompare(a.last_message_at || ""));
  for (const d of sorted) {
    const other = (d.participants || []).find((p) => p.id !== (state.me && state.me.id));
    const name = dmDisplayName(d);
    const status = other ? (state.statusById[other.id] || other.status || "offline") : "";
    const n = state.unread.dms[d.id] || 0;
    const el = document.createElement("div");
    el.className = "dm-item" + (state.dmId === d.id ? " active" : "");
    el.innerHTML = avatarHtml(name, other ? other.avatar_url : "", "small") +
      (other ? `<span class="dot ${statusClass(status)}" title="${esc(statusLabel(status))}" aria-label="${esc(statusLabel(status))}"></span>` : "") +
      `<span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(name)}</span>` +
      (n ? `<span class="count-pill">${n > 99 ? "99+" : n}</span>` : "");
    el.onclick = () => openDm(d.id);
    wrap.appendChild(el);
  }
  renderRail();
}

async function openDm(id, anchor) {
  closeMobilePanels();
  state.serverId = "";
  state.dmId = id; state.channelId = ""; state.view = { kind: "dm", id };
  updateE2eeUi();
  state.pendingAnchor = anchor || "";
  clearThreadContext();
  $("threadsBtn").classList.add("hidden");
  const d = state.dms.find((x) => x.id === id);
  const name = d ? dmDisplayName(d) : "DM";
  const other = d && !d.is_group
    ? (d.participants || []).find((p) => p.id !== (state.me && state.me.id))
    : null;
  setChatHeader({
    icon: initial(name),
    title: "@ " + name,
    subtitle: d && d.is_group ? "Group conversation" : "Direct message",
    avatarUrl: other ? other.avatar_url : "",
  });
  setBottomNavActive("chats");
  setSidebarMode("dm");
  $("chatFilter").classList.remove("hidden");
  $("composerInput").disabled = false;
  updateSendState();
  updateChanNotifButton();
  updateServerSettingsButton();
  renderDmList();
  updateCallButtons();
  await loadMessages();
  markRead(true);
}

async function loadMessages({ older = false } = {}) {
  if (!state.view) return;
  const v = state.view;
  let qs = "?limit=50";
  if (older && state.oldestId) qs += "&before=" + encodeURIComponent(state.oldestId);
  else if (!older && state.pendingAnchor) qs = "?limit=50&anchor=" + encodeURIComponent(state.pendingAnchor);
  const path = (v.kind === "channel" || v.kind === "thread")
    ? `/channels/${v.id}/messages`
    : `/dms/${v.id}/messages`;
  const box = $("messages");
  try {
    const resp = await api(path + qs);
    const msgs = resp.messages || [];
    if (v.kind === "dm") {
      await prepareDmMessages(v.id, msgs);
      if (!state.view || state.view.kind !== "dm" || state.view.id !== v.id) return;
    }
    if (Array.isArray(resp.reads)) {
      if (v.kind === "channel" || v.kind === "thread") state.channelReads[v.id] = resp.reads;
      else state.dmReads[v.id] = resp.reads;
    }
    if (!older && msgs.length) state.latestId = msgs[msgs.length - 1].id;
    if (older) {
      const keepBottom = box.scrollHeight - box.scrollTop;
      for (const m of msgs) prependMessage(m);
      box.scrollTop = box.scrollHeight - keepBottom;
      if (msgs.length) state.oldestId = msgs[0].id;
      state.hasMore = msgs.length >= 50;
    } else {
      const anchor = state.pendingAnchor;
      renderMessages(msgs);
      state.pendingAnchor = "";
      if (msgs.length) state.oldestId = msgs[0].id;
      state.hasMore = msgs.length >= 50;
      if (anchor) flashAnchor(anchor);
    }
    $("composerInput").disabled = false;
    updateSendState();
  } catch (e) {
    if (e.status === 428) { promptSudo(() => loadMessages({ older })); return; }
    if (!older) {
      if (isTransientError(e)) {
        clearChat("Reconnecting…");
        setTimeout(() => {
          if (state.view && state.view.kind === v.kind && state.view.id === v.id) loadMessages();
        }, 3000);
      } else {
        clearChat(friendly(e));
      }
    }
  }
}

function flashAnchor(id) {
  setTimeout(() => {
    const el = document.querySelector(`.msg[data-id="${id}"]`);
    if (!el) return;
    el.scrollIntoView({ block: "center" });
    el.classList.add("flash");
    setTimeout(() => el.classList.remove("flash"), 1600);
  }, 80);
}

function renderMessages(msgs) {
  const box = $("messages");
  box.innerHTML = "";
  state.seenIds = new Set();
  if (!msgs.length) {
    box.innerHTML = '<div class="empty-hint">No messages yet — say hi!</div>';
    renderAiBlocks();
    return;
  }
  for (const m of msgs) appendMessage(m, true);
  box.scrollTop = box.scrollHeight;
  updateSeenIndicators();
  renderAiBlocks();
}

function isMention(m) {
  const me = state.me && state.me.username || "";
  return Array.isArray(m.mentions) && m.mentions.some((n) => n.toLowerCase() === me.toLowerCase());
}

function renderText(content) {
  let h = esc(content || "");
  h = h.replace(/(https?:\/\/[^\s<]+)/g, '<a href="$1" target="_blank" rel="noopener">$1</a>');
  const me = state.me && state.me.username || "";
  if (me) {
    h = h.replace(/@([A-Za-z0-9_]{2,32})/g, (full, name) =>
      name.toLowerCase() === me.toLowerCase() ? `<span class="mention-chip">@${name}</span>` : full);
  }
  h = h.replace(/\[\[sticker:([a-z0-9_-]+)\]\]/gi, (full, id) => shopStickerHtml(id, true) || shopStickerLockedHtml(id) || full);
  return h;
}

function attachmentUrl(a) {
  const url = (a && a.url) || "";
  return url.startsWith("http") ? url : location.origin + url;
}

function attachmentKind(a) {
  const ct = ((a && a.content_type) || "").toLowerCase();
  const name = ((a && a.filename) || "").toLowerCase();
  if (ct.startsWith("audio/")) return "audio";
  if (ct.startsWith("video/")) return "video";
  if (ct.startsWith("image/")) return "image";
  if (/\.(png|jpe?g|gif|webp|bmp|avif)$/.test(name)) return "image";
  if (/\.(mp4|webm|mov|m4v|ogv)$/.test(name)) return "video";
  if (/\.(mp3|wav|ogg|oga|m4a|aac|opus)$/.test(name)) return "audio";
  return "file";
}

function attachmentIcon(a) {
  const name = ((a && a.filename) || "").toLowerCase();
  if (/\.(pdf)$/.test(name)) return "📄";
  if (/\.(zip|rar|7z|gz|tar)$/.test(name)) return "🗜";
  if (/\.(docx?|odt|rtf)$/.test(name)) return "📝";
  if (/\.(xlsx?|csv)$/.test(name)) return "📊";
  if (/\.(pptx?|odp)$/.test(name)) return "📽";
  if (/\.(txt|md|log)$/.test(name)) return "📄";
  return "📎";
}

function renderAttachments(m) {
  const atts = (m.attachments || []).filter((a) => a && a.url);
  if (!atts.length) return "";
  const images = atts.filter((a) => attachmentKind(a) === "image");
  const rest = atts.filter((a) => attachmentKind(a) !== "image");
  let html = "";
  if (images.length) {
    html += `<div class="attach-grid${images.length === 1 ? " single" : ""}">` +
      images.map((a) => {
        const url = attachmentUrl(a);
        return `<button type="button" class="attach-thumb" data-lightbox="${esc(url)}" data-name="${esc(a.filename || "image")}" title="Open ${esc(a.filename || "image")}">` +
          `<img class="attach" src="${esc(url)}" alt="${esc(a.filename || "image")}" loading="lazy"></button>`;
      }).join("") + `</div>`;
  }
  for (const a of rest) {
    const url = attachmentUrl(a);
    const kind = attachmentKind(a);
    if (kind === "video") {
      html += `<video class="attach" controls preload="metadata" src="${esc(url)}"></video>`;
      continue;
    }
    if (kind === "audio") {
      const label = a.duration ? "Voice note · " + formatDuration(a.duration) : "Audio";
      html += `<div class="voice-note"><div class="voice-note-label">🎙 ${esc(label)}</div>` +
        `<audio class="attach" controls preload="metadata" src="${esc(url)}"></audio></div>`;
      continue;
    }
    html += `<a class="attach-file" href="${esc(url)}" download="${esc(a.filename || "file")}" target="_blank" rel="noopener">` +
      `<span class="attach-icon">${attachmentIcon(a)}</span>` +
      `<span class="attach-name">${esc(a.filename || "file")}</span>` +
      `<span class="muted tiny">${esc(formatBytes(a.size))}</span></a>`;
  }
  return html;
}

function openLightbox(url, name) {
  const box = $("lightbox");
  if (!box) return;
  $("lightboxImg").src = url;
  $("lightboxImg").alt = name || "attachment";
  $("lightboxName").textContent = name || "";
  box.classList.remove("hidden");
}

function closeLightbox() {
  const box = $("lightbox");
  if (!box || box.classList.contains("hidden")) return;
  box.classList.add("hidden");
  $("lightboxImg").removeAttribute("src");
}

function reactionsHtml(m) {
  const me = state.me && state.me.id;
  return (m.reactions || []).map((r) => {
    const mine = Array.isArray(r.user_ids) ? r.user_ids.includes(me) : !!r.me;
    return `<span class="react${mine ? " mine" : ""}" data-msg="${esc(m.id)}" data-emoji="${esc(r.emoji)}">${esc(r.emoji)} ${r.count}</span>`;
  }).join("");
}

function roleTagsEnabled() {
  // Role badges are now rolled out to every client. The local switch is kept
  // as an emergency opt-out for troubleshooting: chatapp_role_tags = "0".
  try { return localStorage.getItem("chatapp_role_tags") !== "0"; } catch { return true; }
}

function roleTagsHtml(m) {
  if (!roleTagsEnabled()) return "";
  return (m.author_roles || []).map((role) => {
    const color = /^#[0-9a-fA-F]{6}$/.test(role.color || "") ? role.color : "#00e0ff";
    return `<span class="msg-role" style="color:${esc(color)}" title="Global role">${esc(role.name)}</span>`;
  }).join("");
}

function e2eePillHtml(m) {
  if (!isEncryptedMessage(m)) return "";
  let label = "E2EE";
  let cls = "";
  const E = window.ChatAppE2EE;
  if (m.author_id !== (state.me && state.me.id) && E) {
    const sec = E.getPeerSecurity(m.author_id);
    if (sec) {
      const dev = (sec.devices || []).find((d) => d.device_id === m.sender_device_id);
      if ((dev && dev.changed) || sec.changed) { label = "E2EE · key changed"; cls = "changed"; }
      else if (dev && dev.verified) { label = "E2EE · verified"; cls = "verified"; }
      else { label = "E2EE · unverified"; cls = "unverified"; }
    }
  } else if (m.author_id === (state.me && state.me.id)) {
    cls = "verified";
  }
  return `<span class="e2ee-pill ${cls}" title="Decrypted locally with Olm (vodozemac Double Ratchet)">🔒 ${esc(label)}</span>`;
}

function legacyPillHtml(m) {
  if (!isLegacyDmMessage(m)) return "";
  return `<span class="legacy-pill" title="Sent before end-to-end encryption was enabled; stored as legacy plaintext">Legacy · not E2EE</span>`;
}

function buildMsgEl(m) {
  const el = document.createElement("div");
  const mine = m.author_id === (state.me && state.me.id);
  const authorShop = mine ? ownShopCosmetics() : { plus: !!m.author_plus, accessory: m.author_accessory || "" };
  const encrypted = isEncryptedMessage(m);
  const decrypted = encrypted && m._e2ee_status === "ok";
  const displayText = encrypted ? (decrypted ? (m._plaintext || "") : "") : (m.content || "");
  el.className = "msg" + (mine ? " mine" : "") + (isMention(m) ? " mention" : "") +
    (encrypted ? " e2ee-msg" : "") + (isLegacyDmMessage(m) ? " legacy-dm-msg" : "");
  el.dataset.id = m.id;
  el.dataset.text = (displayText + (encrypted && !decrypted ? " encrypted" : "")).toLowerCase();
  const nameColor = mine ? "" : ` style="color:${authorColor(m.author_name)}"`;
  let textHtml;
  if (!encrypted) {
    textHtml = renderText(m.content);
  } else if (decrypted) {
    textHtml = renderText(displayText);
  } else if (m._e2ee_status === "error") {
    textHtml = `<div class="e2ee-msg-error">⚠️ ${esc(m._e2ee_error || "Could not decrypt this message.")}` +
      (m._e2ee_code ? `<span class="e2ee-msg-code">${esc(m._e2ee_code)}</span>` : "") + `</div>`;
  } else {
    textHtml = `<div class="e2ee-msg-pending">🔒 Decrypting…</div>`;
  }
  const replyId = m.reply_to_id || "";
  const replyText = (m.reply_to_content || (encrypted ? "Encrypted message" : "")).slice(0, 110);
  const tools = encrypted
    ? `<button class="tool-btn" data-tool="reply" title="Reply">↩</button>
       <button class="tool-btn" data-tool="react" title="Add reaction">😀</button>
       ${mine ? '<button class="tool-btn" data-tool="delete" title="Delete">🗑</button>' : ""}`
    : `<button class="tool-btn" data-tool="reply" title="Reply">↩</button>
       <button class="tool-btn" data-tool="react" title="Add reaction">😀</button>
       <button class="tool-btn" data-tool="forward" title="Forward">➦</button>
       <button class="tool-btn" data-tool="save" title="Save for later">🔖</button>
       ${(!state.view || state.view.kind !== "thread") ? `<button class="tool-btn" data-tool="thread" title="${m.thread && m.thread.id ? "Open thread" : "Start thread"}">🧵</button>` : ""}
       ${mine ? '<button class="tool-btn" data-tool="edit" title="Edit">✏</button>' : ""}
       ${mine ? '<button class="tool-btn" data-tool="delete" title="Delete">🗑</button>' : ""}`;
  el.innerHTML =
    avatarHtml(m.author_name, m.author_avatar, "small" + (mine ? "" : " clickable"), m.author_id || "", m.author_frame || "") +
    `<div class="msg-body">
      <div class="msg-bubble">
        ${replyId ? `<div class="reply-quote" data-jump="${esc(replyId)}"><span class="rq-author">${esc(m.reply_to_author || "?")}</span>: ${esc(replyText)}</div>` : ""}
        ${m.forwarded_from ? `<div class="msg-forwarded">➦ Forwarded from ${esc(m.forwarded_from)}</div>` : ""}
        <div class="msg-head"><span class="msg-author${authorShop.plus ? " shop-plus-name" : ""}"${mine ? "" : ` data-uid="${esc(m.author_id)}"`}${nameColor}>${esc(m.author_name)}</span>${shopUserBadgesHtml(!!authorShop.plus, authorShop.accessory || "")}${roleTagsHtml(m)}
          <span class="msg-time">${fmtTime(m.created_at)}</span>
          ${legacyPillHtml(m)}
          ${e2eePillHtml(m)}
          ${m.edited_at ? '<span class="msg-time">(edited)</span>' : ""}
          ${mine ? `<span class="msg-seen" data-seen="${esc(m.id)}"></span>` : ""}</div>
        <div class="msg-text">${textHtml}</div>
        ${renderAttachments(m)}
        ${m.thread && m.thread.id ? `<div class="thread-link" data-thread="${esc(m.thread.id)}">🧵 ${m.thread.message_count || 0} ${m.thread.message_count === 1 ? "reply" : "replies"}${m.thread.last_message_preview ? ` · ${esc((m.thread.last_message_preview || "").slice(0, 70))}` : ""}</div>` : ""}
        <div class="reactions" data-msg="${esc(m.id)}">${reactionsHtml(m)}</div>
        <div class="msg-tools">${tools}</div>
      </div>
    </div>`;
  return el;
}

function appendMessage(m, bulk) {
  if (!state.view || state.seenIds.has(m.id)) return;
  const inView = ((state.view.kind === "channel" || state.view.kind === "thread") && m.channel_id === state.view.id) ||
    (state.view.kind === "dm" && m.dm_id === state.view.id);
  if (!inView) return;
  state.seenIds.add(m.id);
  state.msgs[m.id] = m;
  state.latestId = m.id;
  const box = $("messages");
  const empty = box.querySelector(".empty-hint");
  if (empty) empty.remove();
  box.appendChild(buildMsgEl(m));
  if (!bulk) box.scrollTop = box.scrollHeight;
  if (!bulk) updateSeenIndicators();
  applyFilter();
}

function prependMessage(m) {
  if (!state.view || state.seenIds.has(m.id)) return;
  const inView = ((state.view.kind === "channel" || state.view.kind === "thread") && m.channel_id === state.view.id) ||
    (state.view.kind === "dm" && m.dm_id === state.view.id);
  if (!inView) return;
  state.seenIds.add(m.id);
  state.msgs[m.id] = m;
  const box = $("messages");
  const empty = box.querySelector(".empty-hint");
  if (empty) empty.remove();
  box.insertBefore(buildMsgEl(m), box.firstChild);
}

function refreshMessage(id) {
  const m = state.msgs[id];
  if (!m) return;
  for (const el of document.querySelectorAll("#messages .msg")) {
    if (el.dataset.id === id) {
      el.replaceWith(buildMsgEl(m));
      break;
    }
  }
}

function messageTime(m) {
  const t = Date.parse((m && m.created_at) || "");
  return Number.isFinite(t) ? t : 0;
}

function dmSeenCount(m) {
  if (!state.view || state.view.kind !== "dm") return 0;
  const reads = state.dmReads[state.view.id] || [];
  const at = messageTime(m);
  const me = state.me && state.me.id;
  return reads.filter((r) => r.user_id !== me && (!at || (Date.parse(r.read_at) || 0) >= at)).length;
}

function updateSeenIndicators() {
  const v = state.view;
  if (!v) return;
  const me = state.me && state.me.id;
  document.querySelectorAll("#messages .msg.mine").forEach((el) => {
    const m = state.msgs[el.dataset.id];
    const span = el.querySelector(".msg-seen");
    if (!m || !span) return;
    let text = "";
    if (v.kind === "dm") {
      const n = dmSeenCount(m);
      if (n) text = n === 1 ? "Seen" : `Seen by ${n}`;
    } else if (m.author_id === me) {
      const n = Number(m.read_count || 0);
      if (n) text = `Seen by ${n}`;
    }
    span.textContent = text;
  });
}

function applyReadReceipt(p) {
  if (!p) return;
  const me = state.me && state.me.id;
  if (p.dm_id) {
    const rows = state.dmReads[p.dm_id] || [];
    const row = {
      user_id: p.user_id,
      last_message_id: p.message_id || "",
      read_at: p.read_at || "",
    };
    const idx = rows.findIndex((r) => r.user_id === p.user_id);
    if (idx >= 0) rows[idx] = row; else rows.push(row);
    state.dmReads[p.dm_id] = rows;
    if (state.view && state.view.kind === "dm" && state.view.id === p.dm_id) {
      updateSeenIndicators();
    }
    return;
  }
  if (p.channel_id) {
    const rows = state.channelReads[p.channel_id] || [];
    const old = rows.find((r) => r.user_id === p.user_id);
    const previous = p.previous_read_at || (old && old.read_at) || "";
    const row = {
      user_id: p.user_id,
      last_message_id: p.message_id || "",
      read_at: p.read_at || "",
    };
    const idx = rows.findIndex((r) => r.user_id === p.user_id);
    if (idx >= 0) rows[idx] = row; else rows.push(row);
    state.channelReads[p.channel_id] = rows;
    if (p.user_id !== me && state.view && state.view.id === p.channel_id) {
      const readAt = Date.parse(p.read_at || "") || 0;
      const prevAt = Date.parse(previous || "") || 0;
      for (const m of Object.values(state.msgs)) {
        if (m.channel_id !== p.channel_id || m.author_id !== me) continue;
        const at = messageTime(m);
        if (readAt && at && at <= readAt && (!prevAt || at > prevAt)) {
          m.read_count = Number(m.read_count || 0) + 1;
        }
      }
      updateSeenIndicators();
    }
  }
}

function applyFilter() {
  const q = ($("chatFilter").value || "").trim().toLowerCase();
  document.querySelectorAll("#messages .msg, #messages .ai-block").forEach((el) => {
    el.style.display = !q || (el.dataset.text || "").includes(q) ? "" : "none";
  });
}

/* ---------------- composer (send, reply, attach, emoji, /ai) ---------------- */

function setReply(m) {
  state.replyTo = m;
  $("replyBarText").textContent = m.author_name || "message";
  $("replyBar").classList.remove("hidden");
  $("composerInput").focus();
}
function clearReply() {
  state.replyTo = null;
  $("replyBar").classList.add("hidden");
}
function attachmentMeta(entry) {
  return {
    url: entry.url,
    filename: entry.filename || "file",
    size: Number(entry.size) || 0,
    content_type: entry.content_type || "application/octet-stream",
    duration: Number(entry.duration) || 0,
  };
}

function renderAttachTray() {
  const tray = $("attachTray");
  if (!tray) return;
  if (!state.attachments.length) {
    tray.classList.add("hidden");
    tray.innerHTML = "";
    return;
  }
  tray.classList.remove("hidden");
  tray.innerHTML = state.attachments.map((a) => {
    const kind = attachmentKind(a);
    const thumb = a.preview
      ? `<img src="${esc(a.preview)}" alt="">`
      : (kind === "audio" ? "🎙" : kind === "video" ? "🎬" : kind === "image" ? "🖼️" : "📎");
    const status = a.uploading
      ? "Uploading " + Math.round(a.progress || 0) + "%"
      : (a.duration ? formatDuration(a.duration) : formatBytes(a.size));
    const bar = a.uploading
      ? `<div class="attach-progress"><span style="width:${Math.max(2, Math.min(100, a.progress || 0))}%"></span></div>`
      : "";
    return `<div class="attach-item" data-attach-key="${esc(a.key)}">` +
      `<div class="attach-item-thumb">${thumb}</div>` +
      `<div class="attach-item-main"><div class="attach-item-name">${esc(a.filename || "file")}</div>` +
      `<div class="attach-item-meta">${esc(status)}</div>${bar}</div>` +
      `<button type="button" class="attach-item-x" data-attach-remove="${esc(a.key)}" title="Remove attachment">✕</button>` +
      `</div>`;
  }).join("");
}

function updateSendState() {
  const busy = state.attachments.some((a) => a.uploading);
  const input = $("composerInput");
  const v = state.view;
  const isDm = !!(v && v.kind === "dm");
  const d = isDm ? state.dms.find((x) => x.id === v.id) : null;
  const dmStatus = isDm ? e2eeViewStatus().kind : "";
  const dmBlocked = isDm && (!state.e2eeReady || state.e2eeSending || !!(d && d.is_group) ||
    ["changed", "pending_approval", "no_keys", "unavailable"].includes(dmStatus));
  $("sendBtn").disabled = !v || !input || input.disabled || busy || dmBlocked;
}

function removeAttachment(key) {
  const idx = state.attachments.findIndex((a) => a.key === key);
  if (idx < 0) return;
  const entry = state.attachments[idx];
  if (entry.preview) {
    try { URL.revokeObjectURL(entry.preview); } catch { }
  }
  state.attachments.splice(idx, 1);
  renderAttachTray();
  updateSendState();
}

function clearAttach() {
  for (const a of state.attachments) {
    if (a.preview) {
      try { URL.revokeObjectURL(a.preview); } catch { }
    }
  }
  state.attachments = [];
  renderAttachTray();
  updateSendState();
}

function uploadAttachment(file, onProgress, duration = 0, retry = true) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", API + "/uploads/attachment");
    if (state.access) xhr.setRequestHeader("Authorization", "Bearer " + state.access);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable && onProgress) onProgress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onerror = () => reject(new Error("Upload failed — check your connection."));
    xhr.onload = async () => {
      let data = null;
      try { data = JSON.parse(xhr.responseText || "{}"); } catch { }
      if (xhr.status === 401 && retry && state.refresh) {
        try {
          if (await tryRefresh()) {
            resolve(await uploadAttachment(file, onProgress, duration, false));
            return;
          }
          endRevokedSession("Your session ended — please sign in again.");
        } catch (e) { reject(e); return; }
      }
      if (xhr.status >= 200 && xhr.status < 300 && data) { resolve(data); return; }
      let detail = data && data.detail;
      if (Array.isArray(detail)) detail = detail.map((d) => (d && (d.msg || d.message)) || "Invalid value").join("; ");
      reject(new Error(detail || xhr.statusText || ("HTTP " + xhr.status)));
    };
    const fd = new FormData();
    fd.append("file", file);
    if (duration) fd.append("duration", String(duration));
    xhr.send(fd);
  });
}

function addAttachmentFile(file, duration = 0) {
  if (!file) return Promise.resolve(false);
  if (state.view && state.view.kind === "dm") {
    toast("Encrypted attachments aren't supported yet. Send text instead.", "error");
    return Promise.resolve(false);
  }
  if (file.size > MAX_ATTACHMENT_BYTES) {
    toast("File is too large (max 10 MB)", "error");
    return Promise.resolve(false);
  }
  if (state.attachments.length >= MAX_ATTACHMENTS) {
    toast("You can attach up to " + MAX_ATTACHMENTS + " files per message.", "error");
    return Promise.resolve(false);
  }
  const key = "a" + (++state.attachSeq);
  const entry = {
    key,
    filename: file.name || "file",
    size: file.size || 0,
    content_type: file.type || "",
    duration: Number(duration) || 0,
    url: "",
    uploading: true,
    progress: 0,
    preview: file.type && file.type.startsWith("image/") ? URL.createObjectURL(file) : "",
  };
  state.attachments.push(entry);
  renderAttachTray();
  updateSendState();
  return uploadAttachment(file, (pct) => {
    entry.progress = pct;
    renderAttachTray();
  }, entry.duration).then((meta) => {
    entry.url = meta.url || "";
    entry.filename = meta.filename || entry.filename;
    entry.size = meta.size ?? entry.size;
    entry.content_type = meta.content_type || entry.content_type;
    entry.duration = Number(meta.duration || entry.duration || 0);
    entry.uploading = false;
    entry.progress = 100;
    renderAttachTray();
    updateSendState();
    return true;
  }).catch((e) => {
    removeAttachment(key);
    toast(friendly(e), "error");
    return false;
  });
}

function addAttachmentFiles(files) {
  const list = Array.from(files || []);
  if (!list.length) return;
  if (!state.view) {
    toast("Open a chat first, then attach a file.", "error");
    return;
  }
  if (state.view.kind === "dm") {
    toast("Encrypted attachments aren't supported yet. Share files in a server channel for now.", "error");
    return;
  }
  const room = MAX_ATTACHMENTS - state.attachments.length;
  if (room <= 0) {
    toast("You can attach up to " + MAX_ATTACHMENTS + " files per message.", "error");
    return;
  }
  if (list.length > room) toast("Only the first " + room + " files were added.", "error");
  for (const file of list.slice(0, room)) addAttachmentFile(file);
}

/* ---- voice notes (MediaRecorder) ---- */

function voiceSupported() {
  return !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
}

function updateVoiceTimer() {
  const el = $("voiceTimer");
  if (!el || !state.recStarted) return;
  el.textContent = formatDuration(Math.floor((Date.now() - state.recStarted) / 1000));
}

function cleanupVoice() {
  if (state.recTimer) { clearInterval(state.recTimer); state.recTimer = null; }
  if (state.recStream) {
    try { state.recStream.getTracks().forEach((t) => t.stop()); } catch { }
  }
  state.recorder = null;
  state.recStream = null;
  state.recChunks = [];
  state.recStarted = 0;
  const bar = $("voiceBar");
  if (bar) bar.classList.add("hidden");
  const btn = $("voiceBtn");
  if (btn) btn.classList.remove("recording");
}

async function startVoiceRecording() {
  if (state.recorder) { stopVoiceRecording(false); return; }
  if (state.view && state.view.kind === "dm") {
    toast("Encrypted voice notes aren't supported yet. Send text instead.", "error");
    return;
  }
  if (!voiceSupported()) {
    toast("Voice notes need microphone support in this browser.", "error");
    return;
  }
  let stream = null;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const types = ["audio/webm;codecs=opus", "audio/webm", "audio/ogg;codecs=opus", "audio/mp4"];
    const mime = types.find((t) => MediaRecorder.isTypeSupported && MediaRecorder.isTypeSupported(t)) || "";
    const rec = mime ? new MediaRecorder(stream, { mimeType: mime }) : new MediaRecorder(stream);
    state.recorder = rec;
    state.recStream = stream;
    state.recChunks = [];
    state.recStarted = Date.now();
    state.recCancel = false;
    rec.ondataavailable = (e) => {
      if (e.data && e.data.size) state.recChunks.push(e.data);
    };
    rec.onstop = () => {
      const seconds = Math.max(1, Math.round((Date.now() - state.recStarted) / 1000));
      const chunks = state.recChunks.slice();
      const cancel = state.recCancel;
      const type = rec.mimeType || mime || "audio/webm";
      cleanupVoice();
      if (cancel || !chunks.length) return;
      const ext = type.includes("ogg") ? "ogg" : (type.includes("mp4") ? "m4a" : "webm");
      const file = new File(chunks, "voice-note-" + Date.now() + "." + ext, { type });
      addAttachmentFile(file, seconds);
    };
    rec.start();
    $("voiceBar").classList.remove("hidden");
    $("voiceBtn").classList.add("recording");
    state.recTimer = setInterval(updateVoiceTimer, 250);
    updateVoiceTimer();
  } catch (e) {
    if (stream) {
      try { stream.getTracks().forEach((t) => t.stop()); } catch { }
    }
    cleanupVoice();
    toast("Microphone permission denied or unavailable.", "error");
  }
}

function stopVoiceRecording(cancel = false) {
  if (!state.recorder) return;
  state.recCancel = !!cancel;
  try { state.recorder.stop(); } catch { cleanupVoice(); }
}

async function sendMessage() {
  const input = $("composerInput");
  const content = input.value.trim();
  if (!state.view) return;
  if (state.attachments.some((a) => a.uploading)) {
    toast("Wait for uploads to finish.", "error");
    return;
  }
  const ready = state.attachments.filter((a) => a.url);
  if (!content && !ready.length) return;

  if (state.view.kind === "dm") {
    const d = state.dms.find((x) => x.id === state.view.id);
    if (d && d.is_group) {
      toast("Group direct messages are not end-to-end encrypted yet.", "error");
      return;
    }
    if (state.e2eeSending) return;
    if (!state.e2eeReady) {
      toast(state.e2eeError || "Encryption is not ready yet. Reload or retry encryption setup.", "error");
      return;
    }
    if (ready.length) {
      toast("Encrypted attachments are not supported yet. Send text instead.", "error");
      return;
    }
    if (!content) return;
    if (content.startsWith("/ai")) {
      toast("scion (/ai) is not available in encrypted DMs. Use a server channel.", "error");
      return;
    }
    if (!state.ws || state.ws.readyState !== 1) { toast("Not connected - retrying...", "error"); return; }
    state.e2eeSending = true;
    updateSendState();
    try {
      const E = window.ChatAppE2EE || await configureE2EE();
      if (!E) throw new Error("Encryption is not ready yet.");
      const payload = await E.encryptDmMessage(d, content, { replyTo: state.replyTo ? state.replyTo.id : "" });
      if (!state.ws || state.ws.readyState !== 1) throw new Error("Not connected - retrying...");
      wsSend(604, payload);
      wsSend(606, { dm_id: state.view.id });
      input.value = "";
      clearReply();
      clearAttach();
      input.focus();
    } catch (e) {
      toast((e && e.message) || "Could not encrypt this message.", "error");
      updateE2eeUi();
    } finally {
      state.e2eeSending = false;
      updateSendState();
    }
    return;
  }

  if (content.startsWith("/ai")) { handleAiCommand(content.slice(3).trim(), input); return; }
  if (!state.ws || state.ws.readyState !== 1) { toast("Not connected - retrying...", "error"); return; }
  const payload = { content };
  if (ready.length) payload.attachments = ready.map(attachmentMeta);
  if (state.replyTo) payload.reply_to = state.replyTo.id;
  wsSend(407, { channel_id: state.view.id, ...payload });
  wsSend(411, { channel_id: state.view.id });
  input.value = "";
  clearReply();
  clearAttach();
  input.focus();
}

function onTyping() {
  if (!state.view) return;
  const now = Date.now();
  if (now - state.lastTypingSent < 2500) return;
  state.lastTypingSent = now;
  if (state.view.kind === "channel" || state.view.kind === "thread") wsSend(410, { channel_id: state.view.id });
  else wsSend(605, { dm_id: state.view.id });
}

/* ---- /ai → scion (answers are ephemeral, only the asker sees them) ---- */

function pushAiItem(item) {
  if (!state.view) { toast("Open a chat first, then type /ai <question>"); return; }
  const key = convKey(state.view);
  if (!state.ai[key]) state.ai[key] = [];
  state.ai[key].push(item);
  if (state.ai[key].length > 60) state.ai[key].splice(0, state.ai[key].length - 60);
  renderAiBlocks();
}

function handleAiCommand(question, input) {
  if (!question) {
    pushAiItem({ id: "local-" + Date.now(), q: "", a: "Usage: /ai <question> — I answer right here, visible only to you.", ts: Date.now() });
    input.value = "";
    return;
  }
  if (!state.ws || state.ws.readyState !== 1) { toast("Not connected — retrying…", "error"); return; }
  const rid = wsSend(810, { question });
  if (!rid) { toast("Not connected — retrying…", "error"); return; }
  const key = convKey(state.view);
  state.aiPending[rid] = key;
  pushAiItem({ id: rid, q: question, pending: true, ts: Date.now() });
  input.value = "";
}

function aiBlockEl(it) {
  const el = document.createElement("div");
  el.className = "ai-block" + (it.err ? " error" : "");
  el.dataset.ai = it.id;
  el.dataset.text = ((it.q || "") + " " + (it.a || "") + " " + (it.err || "")).toLowerCase();
  const body = it.pending
    ? '<span class="ai-dots">thinking…</span>'
    : (it.err ? esc(it.err) : esc(it.a || ""));
  el.innerHTML =
    `<div class="ai-tag">✦ scion <span class="ai-only">only you can see this</span></div>` +
    (it.q ? `<div class="ai-q">${esc(it.q)}</div>` : "") +
    `<div class="ai-a">${body}</div>`;
  return el;
}

function renderAiBlocks() {
  const box = $("messages");
  if (!box) return;
  box.querySelectorAll(".ai-block").forEach((el) => el.remove());
  const key = convKey(state.view);
  const items = state.ai[key] || [];
  const hint = box.querySelector(".empty-hint");
  if (hint) hint.style.display = items.length ? "none" : "";
  for (const it of items) box.appendChild(aiBlockEl(it));
  if (items.length) box.scrollTop = box.scrollHeight;
  applyFilter();
}

function aiAnswer(p, rid) {
  const key = state.aiPending[rid];
  if (!key) return;
  delete state.aiPending[rid];
  const list = state.ai[key] || [];
  const it = list.find((x) => x.id === rid);
  if (it) {
    it.pending = false;
    if (p.ok) { it.a = p.answer || ""; delete it.err; }
    else { it.err = p.error || "OpenCode could not answer right now."; }
  }
  if (convKey(state.view) === key) renderAiBlocks();
  else toast("scion answered in another chat");
}

function failPendingAi() {
  for (const rid of Object.keys(state.aiPending)) {
    const key = state.aiPending[rid];
    const it = (state.ai[key] || []).find((x) => x.id === rid);
    if (it && it.pending) { it.pending = false; it.err = "Connection lost before scion could answer."; }
    delete state.aiPending[rid];
  }
}

/* ---- message tools (reply / react / edit / delete) ---- */

function setReplyAndFocus(m) { setReply(m); }

function startEdit(el, m) {
  if (isEncryptedMessage(m)) {
    toast("End-to-end encrypted messages can't be edited on the server.", "error");
    return;
  }
  if (el.querySelector(".edit-box")) return;
  const txt = el.querySelector(".msg-text");
  if (!txt) return;
  const wrapEl = document.createElement("div");
  const ta = document.createElement("textarea");
  ta.className = "edit-box";
  ta.value = m.content || "";
  const hint = document.createElement("div");
  hint.className = "edit-hint";
  hint.textContent = "Enter to save · Esc to cancel";
  wrapEl.appendChild(ta);
  wrapEl.appendChild(hint);
  txt.style.display = "none";
  txt.after(wrapEl);
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
  const close = () => { wrapEl.remove(); txt.style.display = ""; };
  const save = () => {
    const val = ta.value.trim();
    if (!val || val === m.content) { close(); return; }
    wsSend(408, { message_id: m.id, content: val });
    close();
  };
  ta.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); save(); }
    else if (e.key === "Escape") { e.preventDefault(); close(); }
  });
}

function openQuickReact(anchorBtn, msgId) {
  document.querySelectorAll(".quick-react").forEach((el) => el.remove());
  const box = document.createElement("div");
  box.className = "quick-react";
  for (const emo of QUICK_REACT) {
    const b = document.createElement("button");
    b.textContent = emo;
    b.onclick = () => { wsSend(505, { message_id: msgId, emoji: emo }); box.remove(); };
    box.appendChild(b);
  }
  document.body.appendChild(box);
  const r = anchorBtn.getBoundingClientRect();
  box.style.left = Math.max(8, Math.min(r.left, window.innerWidth - 260)) + "px";
  box.style.top = Math.min(r.bottom + 6, window.innerHeight - 60) + "px";
  setTimeout(() => {
    const away = (ev) => {
      if (!box.contains(ev.target)) { box.remove(); document.removeEventListener("click", away); }
    };
    document.addEventListener("click", away);
  }, 0);
}

function toggleReaction(msgId, emoji, mine) {
  wsSend(mine ? 506 : 505, { message_id: msgId, emoji });
}

function applyReaction(p) {
  const m = state.msgs[p.message_id];
  if (!m) return;
  const list = m.reactions || (m.reactions = []);
  const idx = list.findIndex((r) => r.emoji === p.emoji);
  if (p.reaction && p.reaction.count > 0) {
    const grp = { emoji: p.emoji, count: p.reaction.count, user_ids: p.reaction.user_ids || [] };
    if (idx >= 0) list[idx] = grp; else list.push(grp);
  } else if (idx >= 0) {
    list.splice(idx, 1);
  }
  const box = document.querySelector(`.reactions[data-msg="${p.message_id}"]`);
  if (box) box.innerHTML = reactionsHtml(m);
}

function jumpToMessage(id) {
  const el = document.querySelector(`.msg[data-id="${id}"]`);
  if (el) {
    el.scrollIntoView({ block: "center" });
    el.classList.add("flash");
    setTimeout(() => el.classList.remove("flash"), 1600);
    return;
  }
  if (state.view) { state.pendingAnchor = id; loadMessages(); }
}

/* ---------------- members ---------------- */

/* ---------------- saved messages + forwarding ---------------- */

function savedPreview(m) {
  const text = (m.content || "").trim().replace(/\s+/g, " ");
  if (text) return text.slice(0, 180);
  const n = (m.attachments || []).length;
  return n ? `📎 ${n} attachment${n === 1 ? "" : "s"}` : "(empty message)";
}

async function openSaved() {
  $("savedModal").classList.remove("hidden");
  $("savedList").innerHTML = '<div class="muted small" style="padding:8px">Loading…</div>';
  try {
    const r = await api("/saved");
    state.savedMessages = r.messages || [];
    state.savedIds = new Set(state.savedMessages.map((m) => m.id));
    renderSaved();
  } catch (e) {
    $("savedList").innerHTML = `<div class="error">${esc(friendly(e))}</div>`;
  }
}

function renderSaved() {
  const box = $("savedList");
  if (!box) return;
  const rows = state.savedMessages || [];
  if (!rows.length) {
    box.innerHTML = '<div class="saved-empty">Nothing saved yet. Hover a message and press 🔖 to bookmark it.</div>';
    return;
  }
  box.innerHTML = "";
  for (const m of rows) {
    const el = document.createElement("div");
    el.className = "saved-row";
    el.innerHTML =
      `<div class="saved-row-main">
        <div class="saved-row-head"><b>${esc(m.author_name || "Unknown")}</b>
          <span class="saved-source">${esc(m.source_label || "chat")}</span>
          <span class="muted tiny">${esc(fmtDate(m.saved_at))}</span></div>
        <div class="saved-preview">${esc(savedPreview(m))}</div>
      </div>
      <div class="saved-actions">
        <button class="mini" data-saved-jump="${esc(m.id)}">Jump</button>
        <button class="mini danger" data-saved-remove="${esc(m.id)}">Remove</button>
      </div>`;
    box.appendChild(el);
  }
}

async function saveMessage(m) {
  if (!m || !m.id) return;
  if (isEncryptedMessage(m)) {
    toast("Encrypted messages can't be saved on the server.", "error");
    return;
  }
  try {
    await api(`/saved/${m.id}`, { method: "POST", body: {} });
    state.savedIds.add(m.id);
    toast("Saved for later");
  } catch (e) { toast(friendly(e), "error"); }
}

async function unsaveMessage(id) {
  try {
    await api(`/saved/${id}`, { method: "DELETE" });
    state.savedIds.delete(id);
    state.savedMessages = (state.savedMessages || []).filter((m) => m.id !== id);
    renderSaved();
    toast("Removed from saved");
  } catch (e) { toast(friendly(e), "error"); }
}

async function openForward(m) {
  if (!m || !m.id) return;
  if (isEncryptedMessage(m)) {
    toast("Encrypted messages can't be forwarded by the server.", "error");
    return;
  }
  state.forwardMessage = m;
  $("forwardError").classList.add("hidden");
  $("forwardPreview").innerHTML =
    `<div class="forward-preview-head"><b>${esc(m.author_name || "Message")}</b>
      <span class="muted tiny">${esc(fmtDate(m.created_at))}</span></div>
     <div class="forward-preview-text">${esc(savedPreview(m))}</div>`;
  $("forwardModal").classList.remove("hidden");
  try { await loadServerChannels(); } catch { }
  renderForwardTargets();
}

function renderForwardTargets() {
  const sel = $("forwardTarget");
  if (!sel) return;
  const groups = [];
  for (const s of state.servers || []) {
    const chans = (state.serverChannels[s.id] || []).filter((c) => c.type === 0);
    if (!chans.length) continue;
    groups.push(`<optgroup label="${esc(s.name)}">` +
      chans.map((c) => `<option value="channel:${esc(c.id)}"># ${esc(c.name)}</option>`).join("") +
      `</optgroup>`);
  }
  // Direct messages require client-side encryption; plaintext forwarding into
  // DMs is intentionally not offered.
  sel.innerHTML = groups.join("") || '<option value="">No destinations available</option>';
}

async function submitForward() {
  const m = state.forwardMessage;
  const value = $("forwardTarget").value || "";
  if (!m || !value) {
    $("forwardError").textContent = "Choose a destination first.";
    $("forwardError").classList.remove("hidden");
    return;
  }
  const [targetType, targetId] = value.split(":");
  if (targetType === "dm") {
    $("forwardError").textContent = "Direct messages require end-to-end encryption; forwarding into DMs is not supported.";
    $("forwardError").classList.remove("hidden");
    return;
  }
  try {
    await api(`/messages/${m.id}/forward`, {
      method: "POST",
      body: { target_type: targetType, target_id: targetId },
    });
    $("forwardModal").classList.add("hidden");
    toast("Message forwarded");
  } catch (e) {
    $("forwardError").textContent = friendly(e);
    $("forwardError").classList.remove("hidden");
  }
}

/* ---------------- server moderation settings ---------------- */

function currentServer() {
  return (state.servers || []).find((s) => s.id === state.serverId) || null;
}

function canManageCurrentServer() {
  const s = currentServer();
  if (!s || !state.me) return false;
  if (state.superadmin || s.owner_id === state.me.id) return true;
  const me = (state.members || []).find((m) => m.id === state.me.id);
  return !!(me && me.role === "admin");
}

function updateServerSettingsButton() {
  const show = !!state.serverId && canManageCurrentServer();
  const btn = $("serverSettingsBtn");
  const mbtn = $("mobileServerSettingsBtn");
  if (btn) btn.classList.toggle("hidden", !show);
  if (mbtn) mbtn.classList.toggle("hidden", !show);
}

function openServerSettings() {
  if (!canManageCurrentServer()) {
    toast("Only the server owner or a moderator can change these settings.", "error");
    return;
  }
  const s = currentServer();
  const chans = (state.channels || []).filter((c) => c.type === 0);
  const active = chans.find((c) => c.id === state.channelId) || chans[0];
  if (!active) { toast("Create a text channel first.", "error"); return; }
  const rules = s.automod || {};
  const slowOptions = [0, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600];
  $("serverSettingsBody").innerHTML = `
    <div class="form-col server-mod-form">
      <p class="muted small" style="margin:0">These rules apply to <b>${esc(s.name)}</b>. Moderators and the owner are exempt from slow mode.</p>
      <label>Channel
        <select id="modChannel">${chans.map((c) => `<option value="${esc(c.id)}"${c.id === active.id ? " selected" : ""}># ${esc(c.name)}</option>`).join("")}</select>
      </label>
      <label>Slow mode
        <select id="modSlow">${slowOptions.map((n) => `<option value="${n}"${Number(active.slowmode_seconds || 0) === n ? " selected" : ""}>${n ? n + " seconds" : "Off"}</option>`).join("")}</select>
      </label>
      <hr class="divider">
      <h3 style="margin:2px 0 0">Auto-mod</h3>
      <label class="check-row"><input type="checkbox" id="modEnabled"${rules.enabled ? " checked" : ""}> Enable auto-mod for this server</label>
      <label>Blocked words <textarea id="modWords" rows="3" placeholder="one word or phrase per line">${esc((rules.blocked_words || []).join("\n"))}</textarea></label>
      <label class="check-row"><input type="checkbox" id="modLinks"${rules.block_links ? " checked" : ""}> Block links</label>
      <div class="server-mod-grid">
        <label>Max mentions per message <input type="number" id="modMentions" min="0" max="50" value="${Number(rules.max_mentions || 0)}"></label>
        <label>Spam limit <input type="number" id="modSpam" min="0" max="60" value="${Number(rules.spam_limit || 0)}"></label>
        <label>Spam window (seconds) <input type="number" id="modWindow" min="1" max="300" value="${Number(rules.spam_window_seconds || 10)}"></label>
      </div>
      <div class="muted tiny">Spam limit 0 turns the message-rate check off. Join protection is enforced server-wide per client address (default 20 joins per minute).</div>
      <div class="actions">
        <button class="primary" id="serverSettingsSave">Save settings</button>
        <span id="serverSettingsStatus" class="muted tiny"></span>
      </div>
    </div>`;
  $("modChannel").onchange = () => {
    const c = chans.find((x) => x.id === $("modChannel").value);
    $("modSlow").value = String(Number((c && c.slowmode_seconds) || 0));
  };
  $("serverSettingsSave").onclick = saveServerSettings;
  $("serverSettingsModal").classList.remove("hidden");
}

async function saveServerSettings() {
  const s = currentServer();
  const channelId = $("modChannel") && $("modChannel").value;
  if (!s || !channelId) return;
  const status = $("serverSettingsStatus");
  if (status) status.textContent = "Saving…";
  try {
    const slow = Number($("modSlow").value || 0);
    const ch = await api(`/channels/${channelId}`, {
      method: "PATCH",
      body: { slowmode_seconds: slow },
    });
    const applyChannel = (c) => c.id === ch.id ? { ...c, ...ch } : c;
    state.channels = (state.channels || []).map(applyChannel);
    state.serverChannels[state.serverId] = (state.serverChannels[state.serverId] || []).map(applyChannel);
    const words = ($("modWords").value || "").split(/\r?\n/).map((x) => x.trim()).filter(Boolean);
    const result = await api(`/servers/${s.id}/automod`, {
      method: "PATCH",
      body: {
        enabled: $("modEnabled").checked,
        blocked_words: words,
        block_links: $("modLinks").checked,
        max_mentions: Number($("modMentions").value || 0),
        spam_limit: Number($("modSpam").value || 0),
        spam_window_seconds: Number($("modWindow").value || 10),
      },
    });
    s.automod = result.automod || {};
    renderChannels();
    if (status) status.textContent = "Saved";
    toast("Server settings saved");
  } catch (e) {
    if (status) status.textContent = "";
    toast(friendly(e), "error");
  }
}

async function refreshMembers() {
  if (!state.serverId) return;
  try {
    const r = await api(`/servers/${state.serverId}/members`);
    state.members = r.members || [];
    for (const m of state.members) state.statusById[m.id] = m.status;
    renderMembers();
  } catch { }
}

function renderMembers() {
  const list = $("memberList");
  $("memberCount").textContent = String(state.members.length);
  const rank = (m) => (m.role === "owner" ? 0 : m.role === "admin" ? 1 : 2);
  const sorted = [...state.members].sort((a, b) => rank(a) - rank(b) || a.username.localeCompare(b.username));
  list.innerHTML = sorted.map((m) => {
    const status = state.statusById[m.id] || m.status || "offline";
    const tag = m.role === "owner" ? '<span class="role-tag">owner</span>'
      : (m.role === "admin" || m.superadmin) ? '<span class="role-tag">admin</span>' : "";
    const muted = m.muted_until ? `<span class="role-tag muted-tag" title="${esc(m.mute_reason || "Muted")}">muted</span>` : "";
    const cos = m.shop_cosmetics || {};
    const nameClass = cos.plus ? " shop-plus-name" : "";
    const nameBadges = shopUserBadgesHtml(!!cos.plus, cos.accessory || "");
    return `<div class="member" data-uid="${esc(m.id)}"><span class="dot ${statusClass(status)}" title="${esc(statusLabel(status))}" aria-label="${esc(statusLabel(status))}"></span>
      <span class="member-name${nameClass}">${esc(m.username)}</span>${nameBadges}${tag}${muted}</div>`;
  }).join("") || '<div class="muted small" style="padding:8px 12px">No members.</div>';
  if (state.serverId && state.view && state.view.kind === "channel") {
    const srv = state.servers.find((s) => s.id === state.serverId);
    const sub = $("chatSubtitle");
    if (sub && srv) {
      sub.textContent = `${srv.name} · ${state.members.length} ${state.members.length === 1 ? "member" : "members"}`;
    }
  }
}

/* ---------------- invites ---------------- */

function canRevokeInvite(invite) {
  if (invite.permanent) return false;
  if (state.me && invite.created_by === state.me.id) return true;
  if (state.superadmin) return true;
  const meMember = state.members.find((m) => state.me && m.id === state.me.id);
  return !!meMember && (meMember.role === "owner" || meMember.role === "admin");
}

function inviteDescription(invite) {
  if (invite.permanent) {
    return "Permanent — always works, can't be revoked" +
      (invite.created_by_username ? " · by " + invite.created_by_username : "");
  }
  const parts = [];
  if (invite.expired) parts.push("Expired");
  else if (invite.used_up) parts.push("Used up");
  parts.push(invite.expires_at ? "Expires " + fmtDate(invite.expires_at) : "Never expires");
  parts.push(invite.max_uses
    ? `${invite.uses || 0} of ${invite.max_uses} uses`
    : `${invite.uses || 0} uses — no limit`);
  if (invite.created_by_username) parts.push("by " + invite.created_by_username);
  return parts.join(" · ");
}

function openInvites() {
  if (!state.serverId) return toast("Open a server first", "error");
  const srv = state.servers.find((s) => s.id === state.serverId);
  $("inviteServerName").textContent = srv ? srv.name : "this server";
  $("inviteStatus").classList.add("hidden");
  $("inviteStatus").textContent = "";
  $("inviteModal").classList.remove("hidden");
  loadInvites();
}

async function loadInvites() {
  const box = $("inviteList");
  box.innerHTML = '<div class="muted small" style="padding:8px">Loading…</div>';
  try {
    const r = await api(`/servers/${state.serverId}/invites`);
    renderInvites(r.invites || []);
  } catch (e) {
    box.innerHTML = `<div class="error">${esc(friendly(e))}</div>`;
  }
}

function renderInvites(invites) {
  const box = $("inviteList");
  box.innerHTML = invites.map((invite) => `
    <div class="invite-row">
      <div class="invite-code">${esc(invite.code)}</div>
      <div class="invite-meta">${esc(inviteDescription(invite))}</div>
      <div class="actions">
        <button class="mini" data-invite-copy="${esc(invite.code)}">Copy</button>
        ${canRevokeInvite(invite) ? `<button class="mini danger" data-invite-revoke="${esc(invite.code)}">Revoke</button>` : ""}
      </div>
    </div>`).join("") ||
    '<div class="muted small" style="padding:8px">No invites yet — create one above.</div>';
}

async function copyInvite(code) {
  try {
    await navigator.clipboard.writeText(code);
    toast("Invite code copied");
  } catch {
    prompt("Copy this invite code:", code);
  }
}

async function createInvite() {
  if (!state.serverId) return;
  const btn = $("inviteCreate");
  btn.disabled = true;
  try {
    const r = await api(`/servers/${state.serverId}/invites`, {
      method: "POST",
      body: {
        max_age_minutes: parseInt($("inviteExpiry").value, 10) || 0,
        max_uses: parseInt($("inviteUses").value, 10) || 0,
      },
    });
    const status = $("inviteStatus");
    status.textContent = "New invite code: " + r.code;
    status.classList.remove("hidden");
    await loadInvites();
  } catch (e) {
    toast(friendly(e), "error");
  } finally {
    btn.disabled = false;
  }
}

async function revokeInvite(code) {
  if (!confirm(`Revoke invite ${code}?`)) return;
  try {
    await api(`/servers/${state.serverId}/invites/${encodeURIComponent(code)}`, { method: "DELETE" });
    toast("Invite revoked");
    await loadInvites();
  } catch (e) {
    toast(friendly(e), "error");
  }
}

function serverModalError(message) {
  const box = $("serverModalError");
  box.textContent = message || "";
  box.classList.toggle("hidden", !message);
}

function openServerModal() {
  $("serverModal").classList.remove("hidden");
  serverModalError("");
  $("newServerName").value = "";
  $("joinInviteCode").value = "";
  setTimeout(() => $("newServerName").focus(), 40);
}

async function createServerFromModal() {
  const name = $("newServerName").value.trim();
  if (!name) return serverModalError("Enter a server name.");
  const btn = $("createServerSubmit");
  btn.disabled = true;
  try {
    const server = await api("/servers", { method: "POST", body: { name } });
    $("serverModal").classList.add("hidden");
    toast("Server created");
    await loadServers();
    await openServer(server.id);
  } catch (e) {
    serverModalError(friendly(e));
  } finally {
    btn.disabled = false;
  }
}

async function joinServerFromModal() {
  const code = $("joinInviteCode").value.trim();
  if (!code) return serverModalError("Paste an invite code.");
  const btn = $("joinServerSubmit");
  btn.disabled = true;
  try {
    const server = await api("/servers/join", { method: "POST", body: { invite_code: code } });
    $("serverModal").classList.add("hidden");
    toast("Joined " + server.name);
    await loadServers();
    playJoinWelcome(server.name);
    await openServer(server.id);
  } catch (e) {
    serverModalError(friendly(e));
  } finally {
    btn.disabled = false;
  }
}

/* ---------------- unread ---------------- */

async function loadUnread() {
  try {
    const r = await api("/users/me/unread");
    state.unread = {
      channels: r.channels || {},
      dms: r.dms || {},
      threads: r.threads || {},
      servers: r.servers || {},
    };
    state.inboxItems = r.items || [];
    renderRail();
    renderChannels();
    renderDmList();
    renderInboxBadge();
    if (!$("inboxModal").classList.contains("hidden")) renderInbox();
  } catch { }
}

function renderInbox() {
  const box = $("inboxList");
  if (!box) return;
  const items = state.inboxItems || [];
  if (!items.length) {
    box.innerHTML = '<div class="inbox-empty">You are all caught up.</div>';
    return;
  }
  box.innerHTML = "";
  for (const it of items) {
    const icon = it.kind === "dm" ? "@" : it.kind === "thread" ? "🧵" : "#";
    const title = it.kind === "dm" ? "@" + (it.name || "Direct message")
      : it.kind === "thread" ? (it.name || "Thread")
      : "#" + (it.name || "channel");
    const sub = it.kind === "thread"
      ? `in #${it.parent_channel_name || "channel"} · ${it.server_name || ""}`
      : it.kind === "channel" ? (it.server_name || "") : "Direct message";
    const preview = (it.last_message_author ? it.last_message_author + ": " : "") +
      (it.last_message || "New message");
    const el = document.createElement("div");
    el.className = "inbox-row";
    el.innerHTML =
      `<div class="inbox-row-icon">${esc(icon)}</div>` +
      `<div class="inbox-row-main"><div class="inbox-row-title">${esc(title)}</div>` +
      `<div class="inbox-row-sub">${esc(sub)}${sub ? " · " : ""}${esc(preview)}</div></div>` +
      `<div class="inbox-row-badges">` +
      (it.mention_count ? `<span class="mention-pill">${it.mention_count} mention${it.mention_count === 1 ? "" : "s"}</span>` : "") +
      (it.unread_count ? `<span class="count-pill">${it.unread_count > 99 ? "99+" : it.unread_count}</span>` : "") +
      `</div>`;
    el.onclick = async () => {
      $("inboxModal").classList.add("hidden");
      if (it.kind === "dm") {
        await openDmHome();
        await openDm(it.id);
        return;
      }
      await openServer(it.server_id);
      if (it.kind === "thread") await openThread(it);
      else await openChannel(it.id);
    };
    box.appendChild(el);
  }
}

async function openInbox() {
  $("inboxModal").classList.remove("hidden");
  await loadUnread();
  renderInbox();
}

async function markInboxRead() {
  try {
    await api("/users/me/inbox/read-all", { method: "POST", body: {} });
    await loadUnread();
    renderInbox();
    toast("Inbox marked read");
  } catch (e) {
    toast(friendly(e), "error");
  }
}

async function markRead(force) {
  if (!state.view) return;
  const v = state.view;
  const hasUnread = v.kind === "thread"
    ? state.unread.threads[v.id]
    : v.kind === "channel"
      ? state.unread.channels[v.id]
      : state.unread.dms[v.id];
  if (!hasUnread && !force) {
    // Still refresh occasionally so the badge list stays accurate.
    if (Date.now() - lastReadAt < 8000) return;
  }
  const now = Date.now();
  if (!force && now - lastReadAt < 2500) return;
  lastReadAt = now;
  try {
    if (v.kind === "channel" || v.kind === "thread") {
      await api(`/channels/${v.id}/read`, { method: "POST", body: { message_id: state.latestId || "" } });
      if (v.kind === "thread") {
        if (state.unread.threads[v.id]) { delete state.unread.threads[v.id]; loadUnread(); }
      } else if (state.unread.channels[v.id]) {
        delete state.unread.channels[v.id];
        loadUnread();
      }
      renderInboxBadge();
    } else {
      await api(`/dms/${v.id}/read`, { method: "POST", body: { message_id: state.latestId || "" } });
      if (state.unread.dms[v.id]) { delete state.unread.dms[v.id]; loadUnread(); }
      renderInboxBadge();
    }
  } catch { }
}

/* ---------------- websocket ---------------- */

let wsConnectSeq = 0;

async function connectWs() {
  const seq = ++wsConnectSeq;
  if (state.ws) { try { state.ws.close(); } catch { } state.ws = null; }
  if (!state.access || state.loggedOut) return;
  let ticket = "";
  try {
    const resp = await api("/auth/ws-ticket", { method: "POST" });
    ticket = (resp && resp.ticket) || "";
  } catch { ticket = ""; }
  if (seq !== wsConnectSeq || !state.access || state.loggedOut) return;
  if (!ticket) {
    if (!state.loggedOut && state.access) {
      showReconnect("Looking for the server...");
      setTimeout(() => { if (seq === wsConnectSeq) connectWs(); }, 3000);
    }
    return;
  }
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws`, ["chatapp.v1." + ticket]);
  state.ws = ws;
  // The server restores the status the user last chose when the socket opens.
  ws.onopen = () => {
    wsLog("sys", "socket open - " + location.host);
    updateDevHud();
    hideReconnect();
    loadEvents();
    loadCutscenes();
    loadStoryPending();
    if (state.serverId) loadVoiceRooms(state.serverId);
  };
  ws.onmessage = (ev) => {
    wsLog("in", ev.data);
    try { handleWs(JSON.parse(ev.data)); } catch { }
  };
  ws.onerror = () => wsLog("sys", "socket error");
  ws.onclose = (ev) => {
    wsLog("sys", `socket closed - code ${ev.code}${ev.reason ? " - " + ev.reason : ""}`);
    state.ws = null;
    if (window.ChatAppVoice && window.ChatAppVoice.onSocketClose) window.ChatAppVoice.onSocketClose();
    failPendingAi();
    updateDevHud();
    if (ev.code === 4401 || ev.code === 4403) {
      endRevokedSession(ev.reason || "Your session ended - please sign in again.");
      return;
    }
    if (!state.loggedOut && state.access) {
      showReconnect("Looking for the server...");
      setTimeout(connectWs, 3000);
    } else {
      hideReconnect();
    }
  };
}

function wsSend(type, payload, requestId) {
  if (!state.ws || state.ws.readyState !== 1) return "";
  const rid = requestId || String(++state.seq);
  const raw = JSON.stringify({ type, request_id: rid, payload });
  wsLog("out", raw);
  state.ws.send(raw);
  return rid;
}

/* ---------------- developer lab ---------------- */

const DEV_FLAG_DEFAULTS = {
  ws_log: false,
  hud: false,
  compact: false,
  glow: false,
  low_latency: false,
};

function devFlags() {
  try {
    const saved = JSON.parse(localStorage.getItem("chatapp_dev_flags") || "{}");
    return { ...DEV_FLAG_DEFAULTS, ...(saved && typeof saved === "object" ? saved : {}) };
  } catch {
    return { ...DEV_FLAG_DEFAULTS };
  }
}

function setDevFlag(name, value) {
  if (!(name in DEV_FLAG_DEFAULTS)) return;
  const flags = devFlags();
  flags[name] = !!value;
  localStorage.setItem("chatapp_dev_flags", JSON.stringify(flags));
  applyDevFlags();
}

function applyDevFlags() {
  const flags = devFlags();
  const on = !!state.dev;
  document.body.classList.toggle("dev-compact", on && !!flags.compact);
  document.body.classList.toggle("dev-glow", on && !!flags.glow);
  document.body.classList.toggle("dev-low-latency", on && !!flags.low_latency);
  const hud = $("devHud");
  const log = $("devWsLog");
  if (hud) hud.classList.toggle("hidden", !(on && flags.hud));
  if (log) log.classList.toggle("hidden", !(on && flags.ws_log));
  if (on && flags.hud) updateDevHud();
}

function updateDevHud() {
  const el = $("devHud");
  if (!el || el.classList.contains("hidden")) return;
  const names = ["connecting", "open", "closing", "closed"];
  const wsState = state.ws ? (names[state.ws.readyState] || "unknown") : "offline";
  const wsClass = wsState === "open" ? "dev-ok" : "dev-bad";
  const view = state.view ? state.view.kind + ":" + state.view.id : "none";
  const songs = state.songs && state.songs.enabled
    ? (state.songs.kind || "song") + ":" + (state.songs.id || "?")
    : "off";
  el.innerHTML =
    `<div><b>DEV</b> ${esc((state.me && state.me.username) || "?")}</div>` +
    `<div>WS <span class="${wsClass}">${wsState}</span></div>` +
    `<div>origin ${esc(location.origin)}</div>` +
    `<div>view ${esc(view)}</div>` +
    `<div>songs ${esc(songs)}</div>` +
    `<div>${new Date().toLocaleTimeString()}</div>`;
}

function wsLog(dir, data) {
  if (!state.dev || !devFlags().ws_log) return;
  const box = $("devWsEntries");
  if (!box) return;
  const entry = document.createElement("div");
  entry.className = "dev-ws-entry";
  const label = dir === "in" ? "IN " : dir === "out" ? "OUT" : "SYS";
  const text = String(data ?? "");
  entry.innerHTML = `<span class="dir-${dir}">${label}</span> ` +
    esc(text.length > 4000 ? text.slice(0, 4000) + "…" : text);
  box.appendChild(entry);
  while (box.children.length > 120) box.firstChild.remove();
  box.scrollTop = box.scrollHeight;
}

function clearWsLog() {
  const box = $("devWsEntries");
  if (box) box.innerHTML = "";
}

function closeWsLog() {
  setDevFlag("ws_log", false);
  if (state.adminTab === "dev") adminDev();
}

async function adminDev() {
  adminLoading();
  try {
    const status = await api("/dev/status");
    if (state.adminTab !== "dev") return;
    const flags = devFlags();
    const server = status.server || {};
    const counts = status.counts || {};
    const online = status.online || {};
    const ws = status.websocket || {};
    const events = status.events || {};
    const featureNames = Object.keys(status.experimental_features || {}).join(", ");
    $("adminBody").innerHTML = `
      <div class="dev-grid">
        <div class="dev-card">
          <h3>🧪 Experimental features <span class="pill accent">dev_testing</span></h3>
          <p class="muted small" style="margin:0">Stored in this browser and applied only while the developer account is signed in.</p>
          <label class="event-check"><input type="checkbox" id="devFlagWsLog" ${flags.ws_log ? "checked" : ""}> WebSocket inspector overlay</label>
          <label class="event-check"><input type="checkbox" id="devFlagHud" ${flags.hud ? "checked" : ""}> Connection / event debug HUD</label>
          <label class="event-check"><input type="checkbox" id="devFlagCompact" ${flags.compact ? "checked" : ""}> Compact message density</label>
          <label class="event-check"><input type="checkbox" id="devFlagGlow" ${flags.glow ? "checked" : ""}> Extra cyan glow</label>
          <label class="event-check"><input type="checkbox" id="devFlagLowLatency" ${flags.low_latency ? "checked" : ""}> Low-latency mode (no CSS animations)</label>
          <div class="muted tiny">${featureNames ? "Registered experiments: " + esc(featureNames) : ""}</div>
        </div>
        <div class="dev-card">
          <h3>🩺 Server diagnostics</h3>
          <dl class="dev-kv">
            <dt>Server</dt><dd>${esc(server.name || "ChatApp")} ${esc(server.version || "")}</dd>
            <dt>Python</dt><dd>${esc(server.python || "?")}</dd>
            <dt>Platform</dt><dd>${esc(server.platform || "?")}</dd>
            <dt>PID</dt><dd>${esc(String(server.pid ?? "?"))}</dd>
            <dt>Uptime</dt><dd>${esc(String(server.uptime_seconds ?? 0))}s</dd>
            <dt>Server time</dt><dd>${esc(server.server_time || "?")}</dd>
            <dt>Online</dt><dd>${esc(String(online.count ?? 0))} users</dd>
            <dt>WebSockets</dt><dd>${esc(String(ws.connections ?? 0))} sockets</dd>
            <dt>Users</dt><dd>${esc(String(counts.users ?? 0))} (${esc(String(counts.active_users ?? 0))} active)</dd>
            <dt>Messages</dt><dd>${esc(String(counts.messages ?? 0))}</dd>
            <dt>Servers</dt><dd>${esc(String(counts.servers ?? 0))}</dd>
            <dt>Channels</dt><dd>${esc(String(counts.channels ?? 0))}</dd>
            <dt>DMs</dt><dd>${esc(String(counts.dms ?? 0))}</dd>
            <dt>Devices</dt><dd>${esc(String(counts.remembered_devices ?? 0))}</dd>
          </dl>
          <div class="actions">
            <button class="mini" id="devRefresh">Refresh</button>
            <button class="mini" id="devCopy">Copy diagnostics</button>
          </div>
        </div>
      </div>
      <div class="dev-card" style="margin-top:12px">
        <h3>⚡ Developer actions</h3>
        <div class="actions">
          <button class="mini" id="devReconnect">Reconnect WebSocket</button>
          <button class="mini" id="devClearCache">Clear cache &amp; reload</button>
          <button class="mini" id="devTestNotify">Send test notification</button>
          <button class="mini danger" id="devResetEvents">Reset live events</button>
          <button class="mini danger" id="devReload">Reload app</button>
        </div>
        <div class="muted tiny">Reset live events stops songs and closes any rickroll for every connected client.</div>
      </div>
      <div class="dev-card" style="margin-top:12px">
        <h3>📡 Live event state</h3>
        <pre class="dev-json">${esc(JSON.stringify(events, null, 2))}</pre>
      </div>`;

    const bind = (id, key) => {
      const el = $(id);
      if (el) el.onchange = () => setDevFlag(key, el.checked);
    };
    bind("devFlagWsLog", "ws_log");
    bind("devFlagHud", "hud");
    bind("devFlagCompact", "compact");
    bind("devFlagGlow", "glow");
    bind("devFlagLowLatency", "low_latency");

    $("devRefresh").onclick = () => adminDev();
    $("devCopy").onclick = async () => {
      const text = JSON.stringify(status, null, 2);
      try {
        await navigator.clipboard.writeText(text);
        toast("Diagnostics copied");
      } catch {
        toast("Clipboard unavailable — select the JSON below", "error");
      }
    };
    $("devReconnect").onclick = () => {
      connectWs();
      toast("WebSocket reconnecting…");
    };
    $("devClearCache").onclick = async () => {
      if (!confirm("Clear the service-worker cache and reload the app?")) return;
      try {
        if ("caches" in window) {
          const keys = await caches.keys();
          await Promise.all(keys.map((k) => caches.delete(k)));
        }
        if ("serviceWorker" in navigator) {
          const regs = await navigator.serviceWorker.getRegistrations();
          await Promise.all(regs.map((r) => r.unregister()));
        }
      } catch { }
      location.reload();
    };
    $("devTestNotify").onclick = async () => {
      $("devTestNotify").disabled = true;
      try {
        await api("/dev/notify", {
          method: "POST",
          body: { title: "Dev Lab test", body: "Notification delivered over WebSocket type 900." },
        });
        toast("Test notification sent");
        loadNotifications();
      } catch (e) { toast(friendly(e), "error"); }
      finally { const b = $("devTestNotify"); if (b) b.disabled = false; }
    };
    $("devResetEvents").onclick = async () => {
      if (!confirm("Reset songs and close the rickroll for everyone?")) return;
      $("devResetEvents").disabled = true;
      try {
        await api("/dev/events/reset", { method: "POST", body: {} });
        toast("Live events reset");
        await adminDev();
      } catch (e) { toast(friendly(e), "error"); }
      finally { const b = $("devResetEvents"); if (b) b.disabled = false; }
    };
    $("devReload").onclick = () => location.reload();
  } catch (e) {
    if (state.adminTab === "dev") adminFail(e);
  }
}

function handleWs(m) {
  const t = m.type, p = m.payload || {};
  if (t === 104) return;

  if (t === 500) {
    if (p.dm_id) {
      // DM history/live delivery is queued so decryption stays in arrival
      // order and never blocks channel WebSocket events.
      state.incomingQueue = (state.incomingQueue || Promise.resolve())
        .then(() => receiveDmMessage(p))
        .catch(() => { });
      return;
    }
    appendMessage(p, false);
    const mine = p.author_id === (state.me && state.me.id);
    const inView = state.view && (
      ((state.view.kind === "channel" || state.view.kind === "thread") && p.channel_id === state.view.id) ||
      (state.view.kind === "dm" && p.dm_id === state.view.id)
    );
    const seeingNow = inView && !document.hidden && document.hasFocus();
    if (!mine && !seeingNow) {
      if (p.is_thread && p.channel_id) {
        state.unread.threads[p.channel_id] = (state.unread.threads[p.channel_id] || 0) + 1;
      } else if (p.channel_id) {
        state.unread.channels[p.channel_id] = (state.unread.channels[p.channel_id] || 0) + 1;
      }
      if (p.dm_id) state.unread.dms[p.dm_id] = (state.unread.dms[p.dm_id] || 0) + 1;
      renderChannels();
      renderDmList();
      renderInboxBadge();
      loadUnread();
    } else if (inView && !mine) {
      markRead();
    }
    return;
  }

  if (t === 501) {
    state.msgs[p.id] = p;
    const el = document.querySelector(`.msg[data-id="${p.id}"]`);
    if (el) el.replaceWith(buildMsgEl(p));
    updateSeenIndicators();
    return;
  }

  if (t === 502) {
    const el = document.querySelector(`.msg[data-id="${p.message_id}"]`);
    if (el) el.remove();
    state.seenIds.delete(p.message_id);
    delete state.msgs[p.message_id];
    if (window.ChatAppE2EE && window.ChatAppE2EE.forgetMessages) {
      window.ChatAppE2EE.forgetMessages([p.message_id]).catch(() => { });
    }
    return;
  }

  if (t === 505 || t === 506) { if (p.message_id) applyReaction(p); return; }
  if (t === 509) { renderSearchResults(p.messages || []); return; }
  if (t === 520 || t === 521) { applyThreadEvent(p); return; }
  if (t === 607) { applyReadReceipt(p); return; } // seen receipts

  if (t >= 800 && t <= 806) {
    if (window.ChatAppCalls && window.ChatAppCalls.handle) window.ChatAppCalls.handle(t, p, m.request_id);
    return;
  }

  if (t >= 840 && t <= 846) {
    if (window.ChatAppVoice && window.ChatAppVoice.handle) window.ChatAppVoice.handle(t, p, m.request_id);
    return;
  }

  if (t === 811) { aiAnswer(p, m.request_id); return; }

  if (t === 820) { // live event state (shared songs player)
    applySongsEvent(p.songs);
    return;
  }

  if (t === 821) { // one-shot rickroll command
    if (p.action === "stop") closeRickroll();
    else playRickroll(p);
    return;
  }

  if (t === 847) { // live participants in a server voice channel
    state.voiceRooms[p.channel_id] = Array.isArray(p.participants) ? p.participants : [];
    renderChannels();
    return;
  }

  if (t === 830) { // admin CSS cutscene
    queueCutscene(p);
    return;
  }

  if (t === 831) { // cutscene stopped/deleted by an admin
    stopCutscene(p.id || "");
    return;
  }

  if (t === 832) { // interactive story moment (published / branch delivery)
    queueStory(p);
    return;
  }

  if (t === 833) { // story stopped/deleted by an admin
    stopStory(p.id || "");
    return;
  }

  if (t === 822) { // credits page updated by the owner
    state.credits = p;
    if (creditsModalOpen() && !state.creditsEditing) renderCredits();
    return;
  }

  if (t === 301) { // server created (reply)
    const s = p;
    if (s && s.id && !state.servers.some((x) => x.id === s.id)) {
      state.servers.push(s);
      sortServers();
      renderRail();
      loadServerChannels();
      openServer(s.id);
    }
    return;
  }

  if (t === 401) { // channel created
    if (p.server_id === state.serverId && !state.channels.some((c) => c.id === p.id)) {
      state.channels.push(p);
      state.serverChannels[state.serverId] = state.channels;
      renderChannels();
    } else if (p.server_id) {
      if (!state.serverChannels[p.server_id]) state.serverChannels[p.server_id] = [];
      if (!state.serverChannels[p.server_id].some((c) => c.id === p.id)) {
        state.serverChannels[p.server_id].push(p);
        renderChannels();
      }
    }
    return;
  }

  if (t === 403) { // channel deleted
    const cid = p.channel_id || p.id;
    state.channels = state.channels.filter((c) => c.id !== cid);
    if (state.serverId) state.serverChannels[state.serverId] = state.channels;
    if (p.server_id && state.serverChannels[p.server_id]) {
      state.serverChannels[p.server_id] = state.serverChannels[p.server_id].filter((c) => c.id !== cid);
    }
    renderChannels();
    if (state.view && (state.view.kind === "channel" || state.view.kind === "thread") && state.view.id === cid) {
      state.view = null;
      clearThreadContext();
      clearChat("This channel was deleted.");
    }
    return;
  }

  if (t === 307) { // member added
    if (p.server_id === state.serverId) refreshMembers();
    return;
  }

  if (t === 308) { // member removed / server deleted
    if (p.user_id === (state.me && state.me.id)) {
      state.servers = state.servers.filter((s) => s.id !== p.server_id);
      delete state.serverChannels[p.server_id];
      renderRail();
      renderChannels();
      if (state.serverId === p.server_id) openDmHome();
      if (p.reason === "ban" || p.reason === "kick") {
        playPunish(p.reason, p.server_name || "");
      } else if (p.reason === "server_deleted") {
        toast("That server was deleted", "error");
      }
    } else if (p.server_id === state.serverId) {
      refreshMembers();
    }
    return;
  }

  if (t === 309) { // member mute changed
    if (p.server_id === state.serverId) refreshMembers();
    if (state.me && p.user_id === state.me.id) {
      toast(p.muted
        ? `You are muted until ${fmtDate(p.muted_until)}${p.mute_reason ? " — " + p.mute_reason : ""}`
        : "You are unmuted");
    }
    return;
  }

  if (t === 601) { // DM created
    const dm = p;
    if (dm && dm.id) {
      state.dms = state.dms.filter((d) => d.id !== dm.id);
      state.dms.push(dm);
      renderDmList();
      if (m.request_id) openDm(dm.id);
      else {
        const other = (dm.participants || []).find((x) => x.id !== (state.me && state.me.id));
        toast("New conversation with " + (other ? other.username : "someone"));
      }
    }
    return;
  }

  if (t === 703) { // presence
    const u = p.user;
    if (u && u.id) {
      state.statusById[u.id] = u.status;
      renderMembers();
      renderDmList();
      renderFriends();
    }
    return;
  }

  if (t === 900) {
    pushNotification(p);
    if (p.kind === "friend_request" || p.kind === "friend_accept") loadFriends();
    return;
  }

  if (t === 410 || t === 411) { // typing
    if (p.user_id === (state.me && state.me.id)) return;
    const id = p.channel_id || p.dm_id || "";
    if (!state.view || id !== state.view.id) return;
    if (t === 410) {
      $("typing").textContent = (p.username || "Someone") + " is typing…";
      clearTimeout(state.typingClear);
      state.typingClear = setTimeout(() => { $("typing").textContent = ""; }, 3500);
    } else {
      $("typing").textContent = "";
    }
    return;
  }

  if (t === 999) {
    if (window.ChatAppVoice && window.ChatAppVoice.handleError) window.ChatAppVoice.handleError(p, m.request_id);
    toast(p.message || "Something went wrong", "error");
  }
}

/* ---------------- notifications ---------------- */

async function loadNotifications() {
  try {
    const r = await api("/users/me/notifications");
    state.notifications = (r.notifications || []).map((n) => ({
      ...n,
      data: notifData(n),
    }));
    renderBell();
  } catch { }
}

async function loadNotificationSettings() {
  try {
    state.notifSettings = await api("/users/me/notification-settings");
    updateChanNotifButton();
  } catch { }
}

function notifData(n) {
  if (!n) return {};
  if (n.data && typeof n.data === "object") return n.data;
  try { return JSON.parse(n.data || "{}"); } catch { return {}; }
}

function notifQuietNow() {
  const s = state.notifSettings && state.notifSettings.settings;
  if (!s || !s.quiet_start || !s.quiet_end) return false;
  const parse = (value) => {
    const [h, m] = String(value || "").split(":").map(Number);
    return Number.isFinite(h) && Number.isFinite(m) ? h * 60 + m : NaN;
  };
  const start = parse(s.quiet_start), end = parse(s.quiet_end);
  if (!Number.isFinite(start) || !Number.isFinite(end) || start === end) return false;
  const now = new Date();
  const cur = now.getHours() * 60 + now.getMinutes();
  return start < end ? (cur >= start && cur < end) : (cur >= start || cur < end);
}

function notifPushAllowed(p) {
  if (p && p.push === false) return false;
  const s = state.notifSettings && state.notifSettings.settings;
  if (s && s.push === false) return false;
  return !notifQuietNow();
}

function pushNotification(p) {
  const item = {
    id: p.notification_id || String(Date.now()),
    kind: p.kind || "notification",
    title: p.title || "Notification",
    body: p.body || "",
    read: false,
    created_at: p.created_at || new Date().toISOString(),
    data: { ...p },
  };
  const inView = state.view && (
    (p.channel_id && (state.view.kind === "channel" || state.view.kind === "thread") && state.view.id === p.channel_id) ||
    (p.dm_id && state.view.kind === "dm" && state.view.id === p.dm_id)
  );
  if (inView && !document.hidden && document.hasFocus()) {
    item.read = true;
    api("/users/me/notifications/" + item.id + "/read", { method: "POST", body: {} }).catch(() => { });
  }
  state.notifications.unshift(item);
  renderBell();
  if (!item.read) {
    if (notifPushAllowed(p)) notifyBrowser(item.title, item.body, item.data);
    if (["mention", "keyword", "friend_request", "friend_accept", "admin", "system",
      "badge", "weekly_update", "feedback_update", "gift"].includes(item.kind)) {
      toast(item.title + (item.body ? " - " + item.body : ""));
    }
  }
  if (item.kind === "gift" || p.gift) {
    loadShopState({ silent: true }).then(() => { rerenderMessagesForShop(); });
  }
}

function renderBell() {
  const unread = state.notifications.filter((n) => !n.read).length;
  const badge = $("bellBadge");
  badge.textContent = String(unread);
  badge.classList.toggle("hidden", unread === 0);
  const panel = $("notifPanel");
  const canAsk = ("Notification" in window) && Notification.permission === "default";
  const items = state.notifications.slice(0, 30).map((n) =>
    `<div class="notif-item${n.read ? "" : " unread"}" data-nid="${esc(n.id)}">
       <div class="t">${esc(n.title)}</div>
       ${n.body ? `<div class="b">${esc(n.body)}</div>` : ""}
       <div class="muted tiny">${fmtDate(n.created_at)}</div>
     </div>`
  ).join("");
  panel.innerHTML =
    `<div class="notif-head"><b>Notifications</b>` +
    (canAsk ? `<button class="mini" data-notif-enable>Enable alerts</button>` : "") +
    `<button class="mini" data-notif-read-all${unread ? "" : " disabled"}>Mark all read</button></div>` +
    (items || '<div class="muted small" style="padding:10px">No notifications.</div>');
  renderBottomNav();
}

async function markAllNotificationsRead() {
  try { await api("/users/me/notifications/read", { method: "POST", body: {} }); } catch { }
  state.notifications = state.notifications.map((n) => ({ ...n, read: true }));
  renderBell();
}

async function markNotificationRead(n) {
  if (!n || n.read) return;
  n.read = true;
  renderBell();
  try {
    await api("/users/me/notifications/" + n.id + "/read", { method: "POST", body: {} });
  } catch { }
}

async function openNotification(n) {
  const data = n.data || notifData(n);
  await markNotificationRead(n);
  $("notifPanel").classList.add("hidden");
  if (data.thread_id && data.thread_parent_id) {
    if (data.server_id && data.server_id !== state.serverId) {
      if (!state.servers.some((s) => s.id === data.server_id)) await loadServers();
      await openServer(data.server_id);
    }
    await openThread({
      id: data.thread_id,
      name: data.thread_name || "Thread",
      parent_channel_id: data.thread_parent_id,
      root_message_id: data.thread_root_id || "",
    });
  } else if (data.channel_id) {
    if (data.server_id && data.server_id !== state.serverId) {
      if (!state.servers.some((s) => s.id === data.server_id)) await loadServers();
      await openServer(data.server_id);
    }
    await openChannel(data.channel_id);
  } else if (data.dm_id) {
    if (!state.dms.some((d) => d.id === data.dm_id)) await loadDms();
    await openDm(data.dm_id);
  } else if (data.update_id || n.kind === "weekly_update") {
    window.ChatAppCommunity?.open("updates");
  } else if (data.badge_id || n.kind === "badge") {
    window.ChatAppCommunity?.open("badges");
  } else if (data.feedback_id || n.kind === "feedback_update") {
    window.ChatAppCommunity?.open("feedback");
  } else if (data.gift || n.kind === "gift") {
    openShop(data.gift_tab || "plus_vault");
  }
  if (data.message_id) setTimeout(() => jumpToMessage(data.message_id), 400);
}

function notifEffectiveFor(serverId, channelId, dmId) {
  const cfg = state.notifSettings;
  if (!cfg) return { mode: "all", source: "global" };
  const settings = cfg.settings || {};
  let mode = settings.mode || "all";
  let source = "global";
  if (dmId) {
    const ov = (cfg.dms || []).find((x) => x.id === dmId);
    if (ov && ov.mode) { mode = ov.mode; source = "dm"; }
    else if (mode !== "none") mode = "all";
  } else {
    const sov = (cfg.servers || []).find((x) => x.id === serverId);
    if (sov && sov.mode) { mode = sov.mode; source = "server"; }
    const cov = (cfg.channels || []).find((x) => x.id === channelId);
    if (cov && cov.mode) { mode = cov.mode; source = "channel"; }
  }
  return { mode, source };
}

function updateChanNotifButton() {
  const btn = $("chanNotifBtn");
  if (!btn) return;
  const view = state.view;
  if (!view || (view.kind !== "channel" && view.kind !== "thread" && view.kind !== "dm")) {
    btn.classList.add("hidden");
    return;
  }
  const effective = view.kind === "dm"
    ? notifEffectiveFor("", "", view.id)
    : notifEffectiveFor(state.serverId, view.id, "");
  btn.classList.remove("hidden");
  btn.textContent = effective.mode === "none" ? "🔕" : "🔔";
  btn.classList.toggle("mentions-only", effective.mode === "mentions");
  btn.title = "Notifications: " + (
    effective.mode === "none" ? "Muted" :
    effective.mode === "mentions" ? "Mentions & keywords" : "All messages"
  );
}

function notifSettingsPayloadFromState() {
  const cfg = state.notifSettings || {};
  const settings = cfg.settings || {};
  const servers = {};
  for (const s of cfg.servers || []) {
    const ov = {};
    if (s.mode) ov.mode = s.mode;
    if (s.keywords && s.keywords.length) ov.keywords = s.keywords;
    if (Object.keys(ov).length) servers[s.id] = ov;
  }
  const channels = {};
  for (const c of cfg.channels || []) {
    const ov = {};
    if (c.mode) ov.mode = c.mode;
    if (c.keywords && c.keywords.length) ov.keywords = c.keywords;
    if (Object.keys(ov).length) channels[c.id] = ov;
  }
  const dms = {};
  for (const d of cfg.dms || []) {
    const ov = {};
    if (d.mode) ov.mode = d.mode;
    if (d.keywords && d.keywords.length) ov.keywords = d.keywords;
    if (Object.keys(ov).length) dms[d.id] = ov;
  }
  return {
    mode: settings.mode || "all",
    keywords: settings.keywords || [],
    quiet_start: settings.quiet_start || "",
    quiet_end: settings.quiet_end || "",
    push: settings.push !== false,
    servers, channels, dms,
  };
}

async function cycleChanNotif() {
  const view = state.view;
  if (!view) return;
  if (!state.notifSettings) await loadNotificationSettings();
  const effective = view.kind === "dm"
    ? notifEffectiveFor("", "", view.id)
    : notifEffectiveFor(state.serverId, view.id, "");
  const next = effective.mode === "all" ? "mentions"
    : effective.mode === "mentions" ? "none" : "all";
  const payload = notifSettingsPayloadFromState();
  if (view.kind === "dm") {
    payload.dms = payload.dms || {};
    payload.dms[view.id] = { ...(payload.dms[view.id] || {}), mode: next };
  } else {
    payload.channels = payload.channels || {};
    payload.channels[view.id] = { ...(payload.channels[view.id] || {}), mode: next };
  }
  try {
    state.notifSettings = await api("/users/me/notification-settings", {
      method: "PUT", body: payload,
    });
    updateChanNotifButton();
    toast("Notifications: " + (next === "all" ? "All messages" : next === "mentions" ? "Mentions & keywords" : "Muted"));
  } catch (e) { toast(friendly(e), "error"); }
}

/* ---------------- friends ---------------- */

async function loadFriends() {
  try {
    const [fr, fq] = await Promise.all([
      api("/users/me/friends"),
      api("/users/me/friend-requests"),
    ]);
    state.friends = fr.friends || [];
    state.friendReqs = { incoming: fq.incoming || [], outgoing: fq.outgoing || [] };
    renderFriends();
  } catch { }
}

function renderFriends() {
  const badge = $("friendReqBadge");
  if (!badge) return;
  const n = state.friendReqs.incoming.length;
  badge.textContent = String(n);
  badge.classList.toggle("hidden", n === 0);

  const reqBox = $("friendReqs");
  reqBox.innerHTML = "";
  for (const r of state.friendReqs.incoming) {
    const u = r.user || { username: "?" };
    const el = document.createElement("div");
    el.className = "req-row";
    el.innerHTML = `<span class="fx">@ ${esc(u.username)}</span>
      <button class="mini" title="Accept">✓</button>
      <button class="mini danger" title="Reject">✕</button>`;
    const [yes, no] = el.querySelectorAll("button");
    yes.onclick = async () => {
      try {
        await api(`/users/${r.user_id}/friend-request/accept`, { method: "POST", body: {} });
        toast("You are now friends with " + u.username);
        loadFriends();
      } catch (e) { toast(friendly(e), "error"); }
    };
    no.onclick = async () => {
      try { await api(`/users/${r.user_id}/friend-request/reject`, { method: "POST", body: {} }); loadFriends(); }
      catch (e) { toast(friendly(e), "error"); }
    };
    reqBox.appendChild(el);
  }
  for (const r of state.friendReqs.outgoing) {
    const u = r.user || { username: "?" };
    const el = document.createElement("div");
    el.className = "req-row";
    el.innerHTML = `<span class="fx muted">@ ${esc(u.username)} — request sent</span>`;
    reqBox.appendChild(el);
  }

  const list = $("friendList");
  list.innerHTML = "";
  for (const u of state.friends) {
    const status = state.statusById[u.id] || u.status || "offline";
    const el = document.createElement("div");
    el.className = "friend-row";
    el.innerHTML = avatarHtml(u.username, u.avatar_url, "small") +
      `<span class="dot ${statusClass(status)}" title="${esc(statusLabel(status))}" aria-label="${esc(statusLabel(status))}"></span>` +
      `<span class="friend-main"><span class="friend-name fx">${esc(u.username)}</span>` +
      `<span class="friend-status">${esc(statusLabel(status))}</span></span>` +
      `<button class="mini" title="Message">💬</button>`;
    el.querySelector(".fx").onclick = () => openProfile(u.id);
    el.querySelector("button").onclick = () => wsSend(601, { user_id: u.id });
    list.appendChild(el);
  }
  if (!state.friends.length && !state.friendReqs.incoming.length && !state.friendReqs.outgoing.length) {
    list.innerHTML = '<div class="muted small" style="padding:4px 10px">No friends yet — open Direct messages to find someone.</div>';
  }
  renderBottomNav();
}

/* ---------------- ChatApp Shop ---------------- */

let shopLoadSeq = 0;

function shopItem(id) {
  return ((state.shop && state.shop.items) || []).find((item) => item.id === id) || null;
}

function isEmojiPack(item) {
  return !!item && (item.kind === "emoji_pack" || item.kind === "animated_emoji_pack");
}

function emojiPackTab(item) {
  return item && item.kind === "animated_emoji_pack" ? "animated" : "emoji";
}

function shopEmojiLookup(id) {
  const key = String(id || "").toLowerCase();
  if (!key) return null;
  for (const item of ((state.shop && state.shop.items) || [])) {
    if (!isEmojiPack(item)) continue;
    for (const emoji of (item.emojis || [])) {
      if (String(emoji.id || "").toLowerCase() === key) return { emoji, pack: item };
    }
  }
  return null;
}

function shopEmojiById(id) {
  const found = shopEmojiLookup(id);
  return found ? found.emoji : null;
}

function ownsShopEmoji(id) {
  const found = shopEmojiLookup(id);
  return !!(found && found.pack && found.pack.owned);
}

function shopMotionClass(motion, prefix) {
  const safe = String(motion || "").replace(/[^a-z0-9_-]/gi, "");
  return safe ? ` ${prefix}${safe}` : "";
}

function shopFrameClass(frameId) {
  const safe = String(frameId || "").replace(/[^a-zA-Z0-9_-]/g, "");
  return safe ? "shop-frame-" + safe : "";
}

function ownShopCosmetics() {
  const shop = state.shop;
  if (shop) {
    return {
      plus: !!(shop.plus && shop.plus.active),
      frame: (shop.equipped && shop.equipped.animated_pic) || "",
      accessory: (shop.equipped && shop.equipped.accessory) || "",
    };
  }
  return (state.me && state.me.shop_cosmetics) || { plus: false, frame: "", accessory: "" };
}

function shopUserBadgesHtml(plus, accessoryId) {
  let html = "";
  if (plus) html += ' <span class="shop-plus-badge" title="ChatApp+ member">ChatApp+</span>';
  const item = accessoryId ? shopItem(accessoryId) : null;
  if (item && item.kind === "accessory") {
    const motion = item.motion ? " shop-motion-" + String(item.motion).replace(/[^a-z0-9_-]/gi, "") : "";
    html += ` <span class="shop-acc shop-acc-${esc(item.style)}${motion}" title="${esc(item.name)}" aria-label="${esc(item.name)}">${esc(item.icon)}</span>`;
  }
  return html;
}

function shopStickerHtml(id, requireOwned = false) {
  const found = shopEmojiLookup(id);
  if (!found) return "";
  // Typed tokens in messages only render when the viewer owns the pack that
  // contains the emoji.  Shop previews of locked packs pass requireOwned=false.
  if (requireOwned && !ownsShopEmoji(id)) return "";
  const emoji = found.emoji;
  const motion = shopMotionClass(emoji.motion, "st-");
  const anim = emoji.animated ? " is-animated" : "";
  return `<span class="shop-sticker-render${anim}${motion}" role="img" aria-label="${esc(emoji.name)}" title="${esc(emoji.name)}">${esc(emoji.icon)}</span>`;
}

function shopStickerLockedHtml(id) {
  const found = shopEmojiLookup(id);
  if (!found || ownsShopEmoji(id)) return "";
  const packName = (found.pack && found.pack.name) || "a Shop pack";
  const hint = `Unlock the ${packName} in the Shop to view this sticker`;
  return `<span class="shop-sticker-locked" role="img" aria-label="Locked sticker" title="${esc(hint)}">🔒 Sticker</span>`;
}

function removeShopFrameClasses(el) {
  if (!el) return;
  for (const cls of Array.from(el.classList)) {
    if (cls.startsWith("shop-frame-")) el.classList.remove(cls);
  }
}

function refreshMeIdentity() {
  const el = $("meName");
  if (!el || !state.me) return;
  const cos = ownShopCosmetics();
  el.innerHTML = `<span class="me-username${cos.plus ? " shop-plus-name" : ""}">${esc(state.me.username)}</span>` +
    shopUserBadgesHtml(!!cos.plus, cos.accessory || "") +
    (state.dev ? ' <span class="pill accent" title="Experimental developer account">DEV</span>' : "");
}

function applyShopCosmetics() {
  const root = document.documentElement;
  const shop = state.shop;
  const cos = shop ? {
    plus: !!(shop.plus && shop.plus.active),
    frame: (shop.equipped && shop.equipped.animated_pic) || "",
    accessory: (shop.equipped && shop.equipped.accessory) || "",
    theme: (shop.equipped && shop.equipped.theme) || "",
    animatedTheme: (shop.equipped && shop.equipped.animated_theme) || "",
  } : { plus: false, frame: "", accessory: "", theme: "", animatedTheme: "" };
  const themeActive = !!(cos.theme && cos.theme !== "theme-classic");
  if (themeActive) root.dataset.shopTheme = cos.theme; else root.removeAttribute("data-shop-theme");
  if (cos.animatedTheme) root.dataset.shopAnimatedTheme = cos.animatedTheme; else root.removeAttribute("data-shop-animated-theme");
  root.classList.toggle("shop-theme-active", !!(themeActive || cos.animatedTheme));
  root.classList.toggle("shop-plus-active", !!cos.plus);
  const frameClass = shopFrameClass(cos.frame);
  for (const el of [$("meAvatar"), $("setAvatarPrev")]) {
    if (!el) continue;
    removeShopFrameClasses(el);
    if (frameClass) el.classList.add(frameClass);
  }
  refreshMeIdentity();
  const picker = $("emojiPicker");
  if (picker && !picker.classList.contains("hidden")) renderEmojiPicker();
  if (state.foldersLoaded) renderRail();
  if (state.folderEditId && $("folderModal") && !$("folderModal").classList.contains("hidden")) renderFolderModal();
}

function rerenderMessagesForShop() {
  if (!state.view) return;
  for (const el of document.querySelectorAll("#messages .msg")) {
    const m = state.msgs && state.msgs[el.dataset.id];
    if (m) el.replaceWith(buildMsgEl(m));
  }
  applyFilter();
}

async function loadShopState(opts = {}) {
  const seq = ++shopLoadSeq;
  try {
    const data = await api("/shop");
    if (seq !== shopLoadSeq) return null;
    const firstLoad = !state.shop;
    state.shop = data;
    const tabs = data.tabs || [];
    if (!tabs.some((t) => t.id === state.shopTab)) state.shopTab = (tabs[0] && tabs[0].id) || "themes";
    applyShopCosmetics();
    if (firstLoad && state.view) rerenderMessagesForShop();
    if (!$("shopModal").classList.contains("hidden")) renderShop();
    return data;
  } catch (e) {
    if (!opts.silent) toast(friendly(e), "error");
    return null;
  }
}

function renderShopLoading() {
  const wallet = $("shopWallet"); if (wallet) wallet.innerHTML = "Loading…";
  const banner = $("shopPlusBanner"); if (banner) banner.innerHTML = "";
  const tabs = $("shopTabs"); if (tabs) tabs.innerHTML = "";
  const body = $("shopBody"); if (body) body.innerHTML = '<div class="muted small shop-loading">Opening the shop…</div>';
}

function shopPreviewHtml(item) {
  const avatarInitial = esc(initial((state.me && state.me.username) || "A"));
  if (item.kind === "theme" || item.kind === "animated_theme") {
    const anim = item.animated ? " is-animated" : "";
    return `<div class="shop-preview shop-preview-theme"><div class="shop-mini-window shop-theme-${esc(item.style)}${anim}">
      <span class="shop-mini-rail"></span><span class="shop-mini-side"></span>
      <span class="shop-mini-chat"><i></i><i></i><i></i></span></div></div>`;
  }
  if (isEmojiPack(item)) {
    const emojis = (item.emojis || []).slice(0, 4);
    const preview = emojis.length
      ? emojis.map((emoji) => shopStickerHtml(emoji.id)).join("")
      : `<span class="shop-sticker-render">${esc(item.icon)}</span>`;
    return `<div class="shop-preview shop-preview-pack">${preview}</div>`;
  }
  if (item.kind === "animated_pic") {
    return `<div class="shop-preview shop-preview-frame"><div class="avatar shop-avatar-demo ${shopFrameClass(item.id)}">${avatarInitial}</div></div>`;
  }
  if (item.kind === "accessory") {
    const motion = item.motion ? " shop-motion-" + String(item.motion).replace(/[^a-z0-9_-]/gi, "") : "";
    return `<div class="shop-preview shop-preview-acc"><div class="shop-acc-demo"><span class="avatar shop-acc-avatar">${avatarInitial}</span><span class="shop-acc shop-acc-${esc(item.style)}${motion}">${esc(item.icon)}</span><b>${avatarInitial}</b></div></div>`;
  }
  return `<div class="shop-preview">${esc(item.icon || "✨")}</div>`;
}

function shopCardHtml(item, shop) {
  const rarity = esc(item.rarity || "common");
  const isVault = !!item.plus_only;
  const giftBtn = item.giftable
    ? `<button type="button" class="mini shop-gift-btn" data-shop-action="gift" data-item-id="${esc(item.id)}" title="Send ${esc(item.name)} as a gift">🎁 Gift</button>`
    : "";
  const priceRank = isVault
    ? `<span class="shop-vault-chip">👑 ChatApp+ Vault</span>`
    : (() => {
      const hasDiscount = item.discount_percent > 0 && item.price > item.final_price;
      return hasDiscount
        ? `<span class="shop-old-price">${esc(item.price)}</span><span class="shop-price">${esc(item.final_price)} ${esc(shop.currency.icon)}</span><span class="shop-discount">-${esc(item.discount_percent)}%</span>`
        : `<span class="shop-price">${esc(item.price)} ${esc(shop.currency.icon)}</span>`;
    })();
  let actions = "";
  if (isVault && !item.owned) {
    actions += `<button type="button" class="mini primary" data-shop-action="plus">Unlock with ChatApp+ · ${esc(shop.plus.price)} ${esc(shop.currency.icon)}</button>`;
  } else if (item.owned) {
    if (item.slot) {
      if (item.equipped) {
        actions += `<button type="button" class="mini shop-equipped-btn" disabled>Equipped ✓</button>`;
        if (item.slot === "animated_theme" || item.slot === "animated_pic" || item.slot === "accessory") {
          actions += `<button type="button" class="link shop-remove-btn" data-shop-action="unequip" data-slot="${esc(item.slot)}">Remove</button>`;
        }
      } else {
        actions += `<button type="button" class="mini primary" data-shop-action="equip" data-slot="${esc(item.slot)}" data-item-id="${esc(item.id)}">Equip</button>`;
      }
    } else if (isEmojiPack(item)) {
      actions += `<button type="button" class="mini primary" data-shop-action="open-pack" data-item-id="${esc(item.id)}">Open in Emoji</button>`;
    } else {
      actions += `<button type="button" class="mini primary" data-shop-action="use-sticker" data-item-id="${esc(item.id)}">Send in chat</button>`;
    }
    actions += giftBtn;
  } else {
    actions += `<button type="button" class="mini primary" data-shop-action="buy" data-item-id="${esc(item.id)}">Buy · ${esc(item.final_price)} ${esc(shop.currency.icon)}</button>`;
    actions += giftBtn;
  }
  const packCount = isEmojiPack(item)
    ? `<span class="shop-pack-count">${esc(item.emoji_count || (item.emojis || []).length)} emojis</span>`
    : "";
  const ownedChip = isVault ? "Included with Plus" : (item.price === 0 ? "Free" : "Owned");
  return `<article class="shop-item rarity-${rarity}${item.owned ? " owned" : ""}${item.equipped ? " equipped" : ""}${isVault ? " plus-vault-item" : ""}">
    <div class="shop-item-top">
      ${shopPreviewHtml(item)}
      <span class="shop-rarity">${isVault ? "Vault" : rarity}</span>
    </div>
    <div class="shop-item-body">
      <div class="shop-item-name">${esc(item.icon)} ${esc(item.name)}</div>
      <div class="shop-item-desc">${esc(item.description)}</div>
      <div class="shop-item-foot">
        <div class="shop-price-row">${item.owned ? `<span class="shop-owned-chip">${ownedChip}</span>` : priceRank}${packCount}</div>
        <div class="shop-item-actions">${actions}</div>
      </div>
    </div>
  </article>`;
}

function renderShop() {
  const shop = state.shop;
  const body = $("shopBody");
  if (!shop || !body) return;
  const tabs = shop.tabs || [];
  if (!tabs.some((t) => t.id === state.shopTab)) state.shopTab = (tabs[0] && tabs[0].id) || "themes";
  const wallet = $("shopWallet");
  if (wallet) {
    wallet.innerHTML = `<span class="shop-coin">${esc(shop.currency.icon)}</span><b>${Number(shop.currency.balance || 0).toLocaleString()}</b><span class="muted tiny">${esc(shop.currency.name)}</span>`;
  }
  const plus = shop.plus || {};
  const daily = shop.daily || {};
  const dailyLabel = daily.available
    ? `Claim ${esc(daily.reward)} ${esc(shop.currency.icon)} daily`
    : (daily.status === "claimed" || !daily.status ? "Daily reward claimed" : "Daily reward locked");
  const dailyTitle = daily.next_available_at
    ? ` title="Next reward available ${esc(fmtDate(daily.next_available_at))}"`
    : "";
  const banner = $("shopPlusBanner");
  if (banner) {
    const active = !!plus.active;
    const until = plus.expires_at ? ` · active until ${esc(fmtDate(plus.expires_at))}` : "";
    const benefits = (plus.benefits || []).map((b) => `<span>✓ ${esc(b)}</span>`).join("");
    const plusGiftPrice = Number(plus.gift_price != null ? plus.gift_price : plus.price || 0);
    banner.innerHTML = `<div class="shop-plus-main">
      <div class="shop-plus-mark">ChatApp<span>+</span></div>
      <div class="shop-plus-copy">
        <b>${active ? "ChatApp+ is active" : "Unlock ChatApp+"}</b>
        <div class="muted tiny">${active ? `All paid items and gifts are ${esc(plus.discount_percent)}% off${until}` : `${esc(plus.discount_percent)}% off paid items and gifts, 2× daily Coins, exclusive Vault rewards and more.`}</div>
        <div class="shop-plus-benefits">${benefits}</div>
      </div>
    </div>
    <div class="shop-plus-actions">
      <button type="button" class="mini" data-shop-action="daily"${daily.available ? "" : " disabled"}${dailyTitle}>${dailyLabel}</button>
      <button type="button" class="mini" data-shop-action="gift" data-item-id="plus" title="Send ChatApp+ to another member">🎁 Gift ChatApp+ · ${esc(plusGiftPrice)} ${esc(shop.currency.icon)}</button>
      <button type="button" class="mini primary" data-shop-action="plus">${active ? `Extend · ${esc(plus.price)} ${esc(shop.currency.icon)}` : `Get ChatApp+ · ${esc(plus.price)} ${esc(shop.currency.icon)}`}</button>
    </div>`;
  }
  const tabsEl = $("shopTabs");
  if (tabsEl) {
    tabsEl.innerHTML = tabs.map((tab) =>
      `<button type="button" class="tab${tab.id === state.shopTab ? " active" : ""}" role="tab" aria-selected="${tab.id === state.shopTab ? "true" : "false"}" data-shop-tab="${esc(tab.id)}"><span aria-hidden="true">${esc(tab.icon)}</span> ${esc(tab.label)}</button>`
    ).join("");
  }
  const tab = tabs.find((t) => t.id === state.shopTab) || tabs[0] || { label: "Shop", subtitle: "", icon: "🛍" };
  const items = (shop.items || []).filter((item) => item.tab === state.shopTab);
  const ownedCount = items.filter((item) => item.owned).length;
  body.innerHTML = `<div class="shop-section-head">
    <div><div class="shop-section-title">${esc(tab.icon)} ${esc(tab.label)}</div><div class="muted tiny">${esc(tab.subtitle || "")}</div></div>
    <div class="shop-owned-count muted tiny">${ownedCount}/${items.length} collected</div>
  </div>
  <div class="shop-grid">${items.map((item) => shopCardHtml(item, shop)).join("")}</div>`;
}

function openShop(tab) {
  const modal = $("shopModal");
  if (!modal) return;
  if (tab) state.shopTab = tab;
  modal.classList.remove("hidden");
  if (state.shop) {
    renderShop();
    loadShopState({ silent: true });
  } else {
    renderShopLoading();
    loadShopState().then((data) => { if (data && !modal.classList.contains("hidden")) renderShop(); });
  }
}

function closeShop() {
  closeGiftModal();
  const modal = $("shopModal");
  if (modal) modal.classList.add("hidden");
}

function insertIntoComposer(text) {
  const value = String(text || "");
  if (!value) return false;
  const inp = $("composerInput");
  if (!inp || inp.disabled) {
    toast("Open a chat first, then use your emoji.", "error");
    return false;
  }
  const start = inp.selectionStart ?? inp.value.length;
  const end = inp.selectionEnd ?? start;
  inp.value = inp.value.slice(0, start) + value + inp.value.slice(end);
  inp.focus();
  const caret = start + value.length;
  inp.setSelectionRange(caret, caret);
  return true;
}

function renderEmojiPicker() {
  const box = $("emojiPicker");
  if (!box) return;
  const tab = state.emojiTab === "animated" ? "animated" : "emoji";
  state.emojiTab = tab;
  const packs = ((state.shop && state.shop.items) || []).filter(isEmojiPack);
  const ownedPacks = packs.filter((pack) => pack.owned && emojiPackTab(pack) === tab);
  const lockedCount = packs.filter((pack) => !pack.owned && emojiPackTab(pack) === tab).length;
  const tabs = [
    ["emoji", "😊 Emoji"],
    ["animated", "✨ Animated"],
  ].map(([id, label]) =>
    `<button type="button" class="emoji-picker-tab${id === tab ? " active" : ""}" role="tab" aria-selected="${id === tab ? "true" : "false"}" data-emoji-tab="${id}">${label}</button>`
  ).join("");
  let body = "";
  if (tab === "emoji") {
    body += `<div class="emoji-picker-section">
      <div class="emoji-picker-label">Emoji</div>
      <div class="emoji-picker-grid">${EMOJIS.map((emo) =>
        `<button type="button" class="emoji-opt" data-emoji-insert="${esc(emo)}" aria-label="Insert ${esc(emo)}">${esc(emo)}</button>`
      ).join("")}</div>
    </div>`;
  }
  for (const pack of ownedPacks) {
    const emojis = pack.emojis || [];
    body += `<div class="emoji-picker-section emoji-picker-pack" data-pack-id="${esc(pack.id)}">
      <div class="emoji-picker-pack-head">
        <span class="emoji-picker-label">${esc(pack.icon)} ${esc(pack.name)}</span>
        <span class="emoji-picker-count">${emojis.length} emojis</span>
      </div>
      <div class="emoji-picker-grid">${emojis.map((emoji) => {
        const motion = shopMotionClass(emoji.motion, "st-");
        const anim = emoji.animated ? " is-animated" : "";
        const token = emoji.token || `[[sticker:${emoji.id}]]`;
        return `<button type="button" class="emoji-opt emoji-sticker-opt" data-emoji-insert="${esc(token)}" title="${esc(emoji.name)} — ${esc(pack.name)}" aria-label="${esc(emoji.name)} from ${esc(pack.name)}"><span class="shop-sticker-render${anim}${motion}" aria-hidden="true">${esc(emoji.icon)}</span></button>`;
      }).join("")}</div>
    </div>`;
  }
  if (!ownedPacks.length) {
    body += `<div class="emoji-picker-empty muted small">${state.shop ? "No packs unlocked in this tab yet." : "Loading your emoji packs…"}</div>`;
  }
  const shopTab = tab === "animated" ? "animated_stickers" : "stickers";
  body += `<div class="emoji-picker-foot">
    <button type="button" class="emoji-picker-shop" data-emoji-shop="${shopTab}">🛍️ Emoji Packs${lockedCount ? ` · ${lockedCount} to unlock` : ""}</button>
  </div>`;
  box.innerHTML = `<div class="emoji-picker-tabs" role="tablist" aria-label="Emoji categories">${tabs}</div>
    <div class="emoji-picker-body">${body}</div>`;
}

function openEmojiPicker(tab) {
  const box = $("emojiPicker");
  if (!box) return;
  if (tab === "emoji" || tab === "animated") state.emojiTab = tab;
  box.classList.remove("hidden");
  renderEmojiPicker();
  if (!state.shop) {
    loadShopState({ silent: true }).then(() => {
      if (!box.classList.contains("hidden")) renderEmojiPicker();
    });
  }
}

async function onShopClick(event) {
  const tabBtn = event.target.closest("[data-shop-tab]");
  if (tabBtn) {
    state.shopTab = tabBtn.dataset.shopTab;
    renderShop();
    $("shopBody").scrollTop = 0;
    return;
  }
  const btn = event.target.closest("[data-shop-action]");
  if (!btn || btn.disabled) return;
  const action = btn.dataset.shopAction;
  const itemId = btn.dataset.itemId || "";
  const slot = btn.dataset.slot || "";
  if (action === "open-pack") {
    const item = shopItem(itemId);
    if (!item) return;
    event.stopPropagation();
    closeShop();
    openEmojiPicker(emojiPackTab(item));
    return;
  }
  if (action === "gift") {
    openGiftModal(itemId);
    return;
  }
  shopLoadSeq += 1;
  btn.disabled = true;
  try {
    if (action === "buy") {
      const bought = await api("/shop/purchase", { method: "POST", body: { item_id: itemId } });
      state.shop = bought;
      const item = shopItem(itemId);
      if (item && item.slot) {
        const equipped = await api("/shop/equip", { method: "POST", body: { slot: item.slot, item_id: itemId } });
        state.shop = equipped;
        toast(`${item.name} purchased and equipped!`);
      } else {
        toast(bought.message || "Purchased!");
      }
      applyShopCosmetics();
      rerenderMessagesForShop();
      renderShop();
      return;
    }
    if (action === "equip" || action === "unequip") {
      const res = await api("/shop/equip", { method: "POST", body: { slot, item_id: action === "unequip" ? "" : itemId } });
      state.shop = res;
      applyShopCosmetics();
      rerenderMessagesForShop();
      toast(res.message || "Saved");
      renderShop();
      return;
    }
    if (action === "plus") {
      const res = await api("/shop/plus", { method: "POST", body: {} });
      state.shop = res;
      applyShopCosmetics();
      rerenderMessagesForShop();
      toast(res.message || "ChatApp+ activated");
      renderShop();
      return;
    }
    if (action === "daily") {
      const res = await api("/shop/daily", { method: "POST", body: {} });
      state.shop = res;
      applyShopCosmetics();
      toast(res.message || "Daily reward claimed");
      renderShop();
      return;
    }
    if (action === "use-sticker") {
      const item = shopItem(itemId);
      const input = $("composerInput");
      if (!item) return;
      if (!input || input.disabled) {
        toast("Open a chat first, then send your sticker.", "error");
        btn.disabled = false;
        return;
      }
      const token = item.token || `[[sticker:${item.id}]]`;
      const start = input.selectionStart ?? input.value.length;
      const end = input.selectionEnd ?? start;
      input.value = input.value.slice(0, start) + token + input.value.slice(end);
      input.focus();
      input.setSelectionRange(start + token.length, start + token.length);
      closeShop();
      toast(`${item.name} ready — press Enter to send`);
      return;
    }
  } catch (e) {
    btn.disabled = false;
    toast(friendly(e), "error");
  }
}

/* ---------------- Shop gifting ---------------- */

function giftTargetInfo(itemId) {
  if (itemId === "plus") {
    const plus = (state.shop && state.shop.plus) || {};
    const base = Number(plus.price != null ? plus.price : 0);
    const cost = Number(plus.gift_price != null ? plus.gift_price : base);
    return {
      id: "plus",
      kind: "plus",
      name: "ChatApp+ (30 days)",
      icon: "👑",
      description: "30 days of ChatApp+: 25% off paid items and gifts, 2× daily Coins, exclusive Vault rewards and more.",
      price: base,
      gift_price: cost,
      giftable: true,
      tab: "plus_vault",
    };
  }
  const item = shopItem(itemId);
  if (!item || !item.giftable) return null;
  return {
    ...item,
    gift_price: Number(item.gift_price != null ? item.gift_price : (item.final_price || item.price || 0)),
  };
}

function giftPriceHtml(info) {
  const coin = esc(((state.shop && state.shop.currency) || {}).icon || "🪙");
  const base = Number(info.price || info.gift_price || 0);
  const cost = Number(info.gift_price || 0);
  const discount = Number(((state.shop && state.shop.plus) || {}).discount_percent || 25);
  const oldPrice = base > cost ? `<span class="shop-old-price">${esc(base)}</span>` : "";
  const off = base > cost ? `<span class="shop-discount">-${esc(discount)}%</span>` : "";
  return `${oldPrice}<span class="shop-price">${esc(cost)} ${coin}</span>${off}`;
}

function giftHistoryHtml() {
  const gifts = (state.shop && state.shop.gifts) || {};
  const sent = (gifts.sent || []).slice(-3).reverse();
  const received = (gifts.received || []).slice(-3).reverse();
  if (!sent.length && !received.length) return "";
  const sentRows = sent.map((g) =>
    `<div class="gift-history-row"><span>🎁 You → <b>${esc(g.other_username || "?")}</b></span><span class="muted tiny">${esc(g.item_name || "")}</span></div>`
  ).join("");
  const receivedRows = received.map((g) =>
    `<div class="gift-history-row"><span>🎁 <b>${esc(g.other_username || "?")}</b> → You</span><span class="muted tiny">${esc(g.item_name || "")}</span></div>`
  ).join("");
  return `<div class="gift-history">
    <div class="gift-history-title">Recent gifts</div>
    ${sentRows}${receivedRows}
  </div>`;
}

function renderGiftResults() {
  const box = $("giftResults");
  const draft = state.giftDraft;
  if (!box || !draft) return;
  const results = state.giftResults || [];
  const hasQuery = !!(draft.query || "").trim();
  if (!results.length) {
    box.innerHTML = `<div class="gift-result-empty muted small">${hasQuery ? "No accounts matched that search." : "No friends to show yet — search by username to find someone."}</div>`;
    return;
  }
  box.innerHTML = results.map((u) => {
    const picked = draft.recipient && draft.recipient.id === u.id;
    return `<button type="button" class="gift-result${picked ? " selected" : ""}" role="option" aria-selected="${picked ? "true" : "false"}" data-gift-pick="${esc(u.id)}" data-gift-name="${esc(u.username)}">
      <span class="gift-avatar" aria-hidden="true">${esc(initial(u.username || "?"))}</span>
      <span class="gift-result-name">${esc(u.username)}</span>
      <span class="gift-result-check">${picked ? "✓ Selected" : "Choose"}</span>
    </button>`;
  }).join("");
}

function renderGiftSelected() {
  const draft = state.giftDraft;
  const el = $("giftSelected");
  const btn = $("giftConfirm");
  if (!draft || !el || !btn) return;
  const coin = ((state.shop && state.shop.currency) || {}).icon || "🪙";
  if (draft.recipient) {
    el.innerHTML = `<span class="gift-selected-chip">Gifting to <b>${esc(draft.recipient.username)}</b>
      <button type="button" class="link" data-gift-clear>Change</button></span>`;
    btn.disabled = !!draft.busy;
    btn.textContent = draft.busy ? "Sending…" : `Send gift · ${draft.info.gift_price} ${coin}`;
  } else {
    el.textContent = "Choose a recipient above, or search for any member.";
    btn.disabled = true;
    btn.textContent = "Choose a recipient";
  }
}

function openGiftModal(itemId) {
  const info = giftTargetInfo(itemId);
  const modal = $("shopGiftModal");
  if (!info || !modal || !state.shop) return;
  const friends = (state.friends || [])
    .filter((u) => u && u.id && (!state.me || u.id !== state.me.id))
    .map((u) => ({ id: u.id, username: u.username }));
  state.giftDraft = { itemId, info, recipient: null, query: "", busy: false };
  state.giftResults = friends;
  state.giftSearchSeq += 1;
  if (state.giftSearchTimer) { clearTimeout(state.giftSearchTimer); state.giftSearchTimer = null; }
  $("giftSub").textContent = `Send ${info.name} to another member.`;
  $("shopGiftBody").innerHTML = `<div class="gift-summary">
      <div class="gift-summary-icon" aria-hidden="true">${esc(info.icon || "🎁")}</div>
      <div class="gift-summary-copy"><b>${esc(info.name)}</b><div class="muted tiny">${esc(info.description || "")}</div></div>
      <div class="gift-summary-price">${giftPriceHtml(info)}</div>
    </div>
    <label class="gift-field"><span>Send to</span>
      <input id="giftSearch" class="dm-search" type="search" autocomplete="off" placeholder="Search by username…" aria-label="Search gift recipients">
    </label>
    <div id="giftResults" class="gift-results" role="listbox" aria-label="Gift recipients"></div>
    <div id="giftSelected" class="gift-selected muted tiny"></div>
    <label class="gift-field"><span>Gift message <span class="muted tiny">(optional)</span></span>
      <input id="giftMessage" class="dm-search" type="text" maxlength="160" autocomplete="off" placeholder="Add a short note…">
    </label>
    <div class="gift-foot">
      <div class="muted tiny">Gifts are delivered instantly and all sales are final. The server calculates the final price and applies your ChatApp+ discount when active.</div>
      <button type="button" class="mini primary" id="giftConfirm" data-gift-confirm disabled>Choose a recipient</button>
    </div>
    ${giftHistoryHtml()}`;
  modal.classList.remove("hidden");
  renderGiftResults();
  renderGiftSelected();
  const search = $("giftSearch");
  if (search) search.focus();
}

function closeGiftModal() {
  const modal = $("shopGiftModal");
  if (modal) modal.classList.add("hidden");
  if (state.giftSearchTimer) { clearTimeout(state.giftSearchTimer); state.giftSearchTimer = null; }
  state.giftSearchSeq += 1;
  state.giftDraft = null;
  state.giftResults = [];
}

function onGiftInput(value) {
  const draft = state.giftDraft;
  if (!draft) return;
  draft.query = String(value || "");
  if (state.giftSearchTimer) { clearTimeout(state.giftSearchTimer); state.giftSearchTimer = null; }
  const q = draft.query.trim();
  if (!q) {
    state.giftSearchSeq += 1;
    state.giftResults = (state.friends || [])
      .filter((u) => u && u.id && (!state.me || u.id !== state.me.id))
      .map((u) => ({ id: u.id, username: u.username }));
    renderGiftResults();
    return;
  }
  state.giftSearchTimer = setTimeout(async () => {
    const seq = ++state.giftSearchSeq;
    try {
      const res = await api("/users/search?q=" + encodeURIComponent(q));
      if (!state.giftDraft || seq !== state.giftSearchSeq) return;
      state.giftResults = (res.users || []).filter((u) => u && u.id && (!state.me || u.id !== state.me.id));
      renderGiftResults();
    } catch (e) {
      if (state.giftDraft && seq === state.giftSearchSeq) toast(friendly(e), "error");
    }
  }, 240);
}

function pickGiftRecipient(id, username) {
  const draft = state.giftDraft;
  if (!draft || !id) return;
  draft.recipient = { id, username: username || "Member" };
  renderGiftResults();
  renderGiftSelected();
}

async function sendGift() {
  const draft = state.giftDraft;
  if (!draft || !draft.recipient || draft.busy) return;
  draft.busy = true;
  renderGiftSelected();
  const msgEl = $("giftMessage");
  const note = msgEl ? String(msgEl.value || "").slice(0, 160) : "";
  try {
    const res = await api("/shop/gift", {
      method: "POST",
      body: { item_id: draft.itemId, recipient_id: draft.recipient.id, message: note },
    });
    state.shop = res;
    applyShopCosmetics();
    rerenderMessagesForShop();
    closeGiftModal();
    toast(res.message || "Gift sent!");
    renderShop();
  } catch (e) {
    draft.busy = false;
    renderGiftSelected();
    toast(friendly(e), "error");
  }
}

/* ---------------- profile card ---------------- */

async function openProfile(userId) {
  if (!userId) return;
  $("profileModal").classList.remove("hidden");
  $("profileBody").classList.remove("profile-plus");
  $("profileBody").innerHTML = '<div class="muted small" style="padding:10px">Loading…</div>';
  try {
    const u = await api("/users/" + userId);
    const isMe = !!(state.me && u.id === state.me.id);
    const status = state.statusById[u.id] || u.status || "offline";
    const badges = window.ChatAppCommunity?.badgesHtml(u.badges || []) || "";
    const cosmetics = u.shop_cosmetics || {};
    $("profileBody").classList.toggle("profile-plus", !!cosmetics.plus);
    $("profileBody").innerHTML = `
      <div class="profile-head">
        ${avatarHtml(u.username, u.avatar_url, "", u.id, cosmetics.frame || "")}
        <div class="profile-name"><span class="profile-username${cosmetics.plus ? " shop-plus-name" : ""}">${esc(u.username)}</span>${shopUserBadgesHtml(!!cosmetics.plus, cosmetics.accessory || "")}</div>
        <div class="profile-sub"><span class="dot ${statusClass(status)}" title="${esc(statusLabel(status))}"></span> ${esc(statusLabel(status))}${u.custom_status ? " · " + esc(u.custom_status) : ""}</div>
        <div class="profile-actions">
          ${isMe
            ? '<button class="mini" id="pfCommunity">🏅 My badges</button><button class="mini" id="pfShop">🛍 Open shop</button>'
            : `<button class="mini" id="pfMessage">💬 Message</button>` +
              (u.is_blocked
                ? '<button class="mini" id="pfBlock">Unblock</button>'
                : (u.is_friend
                  ? '<button class="mini danger" id="pfUnfriend">Remove friend</button>'
                  : '<button class="mini" id="pfFriend">Add friend</button>') +
                '<button class="mini danger" id="pfBlock">Block</button>')}
        </div>
        ${badges}
        <div class="profile-meta">
          <span>Joined ${fmtDate(u.created_at)}</span>
          <span>Last seen ${fmtDate(u.last_seen)}</span>
        </div>
      </div>`;
    const pm = $("pfMessage");
    if (pm) pm.onclick = () => { closeProfile(); wsSend(601, { user_id: u.id }); };
    const pc = $("pfCommunity");
    if (pc) pc.onclick = () => { closeProfile(); window.ChatAppCommunity?.open("badges"); };
    const pshop = $("pfShop");
    if (pshop) pshop.onclick = () => { closeProfile(); openShop(); };
    const pf = $("pfFriend");
    if (pf) pf.onclick = async () => {
      try { await api(`/users/${u.id}/friend-request`, { method: "POST", body: {} }); toast("Friend request sent to " + u.username); closeProfile(); }
      catch (e) { toast(friendly(e), "error"); }
    };
    const pu = $("pfUnfriend");
    if (pu) pu.onclick = async () => {
      if (!confirm("Remove " + u.username + " from your friends?")) return;
      try { await api(`/users/${u.id}/friend`, { method: "DELETE" }); toast("Friend removed"); closeProfile(); loadFriends(); }
      catch (e) { toast(friendly(e), "error"); }
    };
    const pb = $("pfBlock");
    if (pb) pb.onclick = async () => {
      const blocked = !!u.is_blocked;
      if (!confirm(blocked ? "Unblock " + u.username + "?" : "Block " + u.username + "?")) return;
      try {
        await api(`/users/${u.id}/block`, { method: blocked ? "DELETE" : "POST", body: blocked ? null : {} });
        toast(blocked ? "Unblocked" : "Blocked"); closeProfile();
      } catch (e) { toast(friendly(e), "error"); }
    };
  } catch (e) {
    $("profileBody").innerHTML = `<div class="error">${esc(friendly(e))}</div>`;
  }
}
function closeProfile() { $("profileModal").classList.add("hidden"); }

/* ---------------- search ---------------- */

let searchTimer = null;
function openSearch() {
  $("searchModal").classList.remove("hidden");
  $("searchInput").value = "";
  $("searchResults").innerHTML = "";
  $("searchInput").focus();
}
function renderSearchResults(msgs) {
  const box = $("searchResults");
  if (!msgs.length) { box.innerHTML = '<div class="muted small" style="padding:8px">No matches.</div>'; return; }
  box.innerHTML = "";
  for (const m of msgs.slice(0, 50)) {
    let place = "?";
    if (m.dm_id) {
      const d = state.dms.find((x) => x.id === m.dm_id);
      place = d ? "@ " + dmDisplayName(d) : "@ DM";
    } else if (m.channel_id) {
      const c = state.channels.find((x) => x.id === m.channel_id);
      const srv = state.servers.find((s) => s.id === m.server_id);
      place = (srv ? srv.name + " " : "") + "#" + (c ? c.name : "channel");
    }
    const el = document.createElement("div");
    el.className = "search-item";
    el.innerHTML = `<div class="sic">${renderText(m.content || "(attachment)")}</div>
      <div class="sim"><span>${esc(m.author_name)}</span><span>${esc(place)}</span><span>${fmtTime(m.created_at)}</span></div>`;
    el.onclick = () => { $("searchModal").classList.add("hidden"); gotoMessage(m); };
    box.appendChild(el);
  }
}

async function gotoMessage(m) {
  if (m.dm_id) {
    if (!state.dms.some((d) => d.id === m.dm_id)) await loadDms();
    if (!state.dms.some((d) => d.id === m.dm_id)) { toast("That conversation isn't in your list", "error"); return; }
    await openDm(m.dm_id, m.id);
  } else if (m.channel_id) {
    if (m.server_id && m.server_id !== state.serverId) {
      if (!state.servers.some((s) => s.id === m.server_id)) await loadServers();
      await openServer(m.server_id);
    }
    await openChannel(m.channel_id, m.id);
  }
}

/* ---------------- settings ---------------- */

function openSettings() {
  $("settingsModal").classList.remove("hidden");
  loadSettingsTab("profile");
}
function loadSettingsTab(tab) {
  document.querySelectorAll("#settingsTabs .tab").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === tab));
  if (tab === "profile") return settingsProfile();
  if (tab === "password") return settingsPassword();
  if (tab === "devices") return settingsDevices();
  if (tab === "notif") return settingsNotif();
  if (tab === "appearance") return settingsAppearance();
  if (tab === "account") return settingsAccount();
}

function settingsAppearance() {
  const choices = [
    ["system", "System", "Follow this device's light/dark preference"],
    ["dark", "Dark", "The original deep-space ChatApp look"],
    ["light", "Light", "Bright background with dark text"],
  ];
  $("settingsBody").innerHTML = `
    <div class="form-col appearance-settings">
      <p class="muted small" style="margin:0">Choose how ChatApp looks on this browser. The setting is stored locally and does not change other devices.</p>
      <div class="theme-grid">
        ${choices.map(([value, label, hint]) => `
          <button type="button" class="theme-choice${state.theme === value ? " active" : ""}" data-theme-choice="${value}">
            <span class="theme-swatch ${value}"></span>
            <span><b>${label}</b><span class="muted tiny">${hint}</span></span>
          </button>`).join("")}
      </div>
      <label class="check-row"><input type="checkbox" id="compactToggle"${state.compact ? " checked" : ""}> Compact mode — tighter message spacing</label>
      <div class="muted tiny">Compact mode fits more messages on screen and is useful on phones and small laptops.</div>
    </div>`;
  $("settingsBody").querySelectorAll("[data-theme-choice]").forEach((b) => {
    b.onclick = () => {
      applyTheme(b.dataset.themeChoice);
      settingsAppearance();
    };
  });
  const compact = $("compactToggle");
  if (compact) compact.onchange = () => {
    applyCompact(compact.checked);
    toast(compact.checked ? "Compact mode on" : "Compact mode off");
  };
}

function settingsAccount() {
  $("settingsBody").innerHTML = `
    <div class="form-col account-settings">
      <h3>Your data</h3>
      <p class="muted small" style="margin:0">Download a JSON copy of your profile, messages, saved items and preferences. Password hashes and security secrets are never included.</p>
      <div><button class="mini" id="exportDataBtn">Download my data</button></div>
      <hr class="divider">
      <h3>Delete account</h3>
      <p class="muted small" style="margin:0">This permanently removes your account, messages, memberships, saved items and push subscriptions. It cannot be undone. Server owners must transfer or delete their public servers first.</p>
      <label>Password <input type="password" id="deletePassword" autocomplete="current-password"></label>
      <label>Type DELETE to confirm <input id="deleteConfirm" autocomplete="off" placeholder="DELETE"></label>
      <div><button class="mini danger" id="deleteAccountBtn">Delete my account</button></div>
      <div id="accountStatus" class="muted tiny"></div>
    </div>`;
  $("exportDataBtn").onclick = downloadMyData;
  $("deleteAccountBtn").onclick = async () => {
    const password = $("deletePassword").value;
    const confirmText = $("deleteConfirm").value.trim();
    const status = $("accountStatus");
    if (confirmText.toUpperCase() !== "DELETE") {
      status.textContent = "Type DELETE in the confirmation box first.";
      return;
    }
    if (!confirm("Permanently delete your ChatApp account and all of its data?")) return;
    $("deleteAccountBtn").disabled = true;
    status.textContent = "Deleting…";
    try {
      await api("/users/me", { method: "DELETE", body: { password, confirm: confirmText } });
      toast("Your account has been deleted");
      logoutLocal();
    } catch (e) {
      $("deleteAccountBtn").disabled = false;
      status.textContent = friendly(e);
      toast(friendly(e), "error");
    }
  };
}

async function downloadMyData() {
  try {
    const res = await fetch(API + "/users/me/export", {
      headers: { Authorization: "Bearer " + state.access },
      cache: "no-store",
    });
    if (!res.ok) throw new Error("Export failed (" + res.status + ")");
    const blob = await res.blob();
    const cd = res.headers.get("Content-Disposition") || "";
    const match = /filename=\"?([^\";]+)\"?/i.exec(cd);
    const filename = match ? match[1] : "chatapp-export.json";
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    toast("Export downloaded");
  } catch (e) {
    toast(friendly(e), "error");
  }
}

function settingsProfile() {
  const me = state.me || {};
  const av = me.avatar_url
    ? `<img src="${esc(me.avatar_url.startsWith("http") ? me.avatar_url : location.origin + me.avatar_url)}" alt="">`
    : esc(initial(me.username));
  $("settingsBody").innerHTML = `
    <div class="form-col">
      <div style="display:flex;gap:14px;align-items:center">
        <div class="avatar-preview ${shopFrameClass(ownShopCosmetics().frame)}" id="setAvatarPrev">${av}</div>
        <div style="display:flex;flex-direction:column;gap:6px">
          <button class="mini" id="setAvatarBtn">Upload avatar</button>
          <input type="file" id="setAvatarFile" class="hidden" accept="image/*">
          <span class="muted tiny">PNG / JPG / GIF, up to 10 MB</span>
        </div>
      </div>
      <label>Username <input id="setUsername" value="${esc(me.username || "")}"></label>
      <label>Email <input id="setEmail" value="${esc(me.email || "")}"></label>
      <label>Custom status <input id="setCustomStatus" value="${esc(me.custom_status || "")}" placeholder="e.g. Building something cool"></label>
      <label>Status
        <select id="setStatus" class="mini" style="padding:9px 10px">
          ${[["online", "Online"], ["idle", "Idle"], ["dnd", "Do not disturb"], ["offline", "Offline (appear offline)"]].map(([value, label]) => {
            const current = me.status === "invisible" ? "offline" : me.status;
            return `<option value="${value}"${current === value ? " selected" : ""}>${label}</option>`;
          }).join("")}
        </select>
      </label>
      <div class="actions">
        <button class="primary" id="setSave">Save profile</button>
        <button class="mini danger" id="setReset" title="Clear avatar and custom status, and set presence to online">Reset to default</button>
      </div>
      <div class="muted tiny">Reset clears your avatar, custom status and chosen presence. Username and email stay the same.</div>
    </div>`;
  $("setAvatarBtn").onclick = () => $("setAvatarFile").click();
  $("setAvatarFile").addEventListener("change", async () => {
    const f = $("setAvatarFile").files[0];
    if (!f) return;
    try {
      const data = await postForm("/users/me/avatar", "avatar", f);
      state.me.avatar_url = data.avatar_url;
      const u = data.avatar_url.startsWith("http") ? data.avatar_url : location.origin + data.avatar_url;
      $("setAvatarPrev").innerHTML = `<img src="${esc(u)}" alt="">`;
      $("meAvatar").innerHTML = `<img src="${esc(u)}" alt="">`;
      toast("Avatar updated");
    } catch (e) { toast(friendly(e), "error"); }
  });
  $("setSave").onclick = async () => {
    const body = {
      username: $("setUsername").value.trim(),
      email: $("setEmail").value.trim(),
      custom_status: $("setCustomStatus").value.trim(),
      status: $("setStatus").value,
    };
    try {
      state.me = await api("/users/me", { method: "PATCH", body });
      refreshMeIdentity();
      $("meStatus").textContent = state.me.custom_status || statusLabel(state.me.status);
      toast("Profile saved");
    } catch (e) { toast(friendly(e), "error"); }
  };
  $("setReset").onclick = async () => {
    if (!confirm("Reset your profile to default? This clears your avatar and custom status, and sets you online.")) return;
    try {
      state.me = await api("/users/me/profile/reset", { method: "POST", body: {} });
      refreshMeIdentity();
      $("meAvatar").innerHTML = state.me.avatar_url
        ? `<img src="${esc(state.me.avatar_url.startsWith("http") ? state.me.avatar_url : location.origin + state.me.avatar_url)}" alt="">`
        : esc(initial(state.me.username));
      $("meStatus").textContent = statusLabel(state.me.status);
      toast("Profile reset to default");
      settingsProfile();
    } catch (e) { toast(friendly(e), "error"); }
  };
}

function settingsPassword() {
  $("settingsBody").innerHTML = `
    <div class="form-col">
      <label>Current password <input type="password" id="pwOld" autocomplete="current-password"></label>
      <label>New password <input type="password" id="pwNew" autocomplete="new-password"></label>
      <label>Confirm new password <input type="password" id="pwNew2" autocomplete="new-password"></label>
      <div><button class="primary" id="pwSave">Change password</button></div>
    </div>`;
  $("pwSave").onclick = async () => {
    const oldp = $("pwOld").value, np = $("pwNew").value, np2 = $("pwNew2").value;
    if (np.length < 6) return toast("New password must be at least 6 characters", "error");
    if (np !== np2) return toast("New passwords don't match", "error");
    try {
      const uname = (state.me && state.me.username) || "";
      await api("/users/me/password", { method: "POST", body: { old_password: oldp, new_password: np } });
      if (uname) localStorage.removeItem(trustedKey(uname));
      endRevokedSession("Password changed — every device was signed out. Please sign in again.");
    } catch (e) { toast(friendly(e), "error"); }
  };
}

async function settingsDevices() {
  $("settingsBody").innerHTML = '<div class="muted small" style="padding:8px">Loading…</div>';
  try {
    const token = localStorage.getItem(trustedKey((state.me && state.me.username) || "")) || "";
    const r = await api("/auth/devices", {
      headers: token ? { "X-ChatApp-Device-Token": token } : null,
    });
    const rows = (r.devices || []).map((d) => `<div class="set-device">
      <div class="fx"><b>${esc(d.name || "unnamed device")}</b>${d.is_current ? ' <span class="pill accent">this browser</span>' : ""}
        <div class="muted tiny">added ${fmtDate(d.created_at)} · last used ${fmtDate(d.last_used_at)} · expires ${fmtDate(d.expires_at)}</div></div>
      ${d.is_current ? "" : `<button class="mini danger" data-dev="${esc(d.id)}">Revoke</button>`}
    </div>`).join("");
    $("settingsBody").innerHTML = `<div class="form-col" style="max-width:640px">
      <p class="muted small" style="margin:0">Remembered browsers skip the e-mail/TOTP step at sign-in. Revoke any you don't recognize.</p>
      ${rows || '<div class="muted small">No remembered devices.</div>'}
      <div><button class="mini danger" id="revokeAll">Revoke all other devices</button></div>
    </div>`;
    $("settingsBody").querySelectorAll("button[data-dev]").forEach((b) => {
      b.onclick = async () => {
        try { await api("/auth/devices/" + b.dataset.dev, { method: "DELETE" }); toast("Device revoked"); settingsDevices(); }
        catch (e) { toast(friendly(e), "error"); }
      };
    });
    const ra = $("revokeAll");
    if (ra) ra.onclick = async () => {
      if (!confirm("Forget every other remembered device?")) return;
      try {
        const rr = await api("/auth/devices/revoke-all", { method: "POST", body: { keep_current: true, current_token: token } });
        toast("Revoked " + (rr.revoked ?? 0) + " device(s)");
        settingsDevices();
      } catch (e) { toast(friendly(e), "error"); }
    };
  } catch (e) {
    $("settingsBody").innerHTML = `<div class="error">${esc(friendly(e))}</div>`;
  }
}

async function settingsNotif() {
  const perm = ("Notification" in window) ? Notification.permission : "unsupported";
  $("settingsBody").innerHTML = '<div class="muted small" style="padding:8px">Loading notification settings…</div>';
  if (!state.notifSettings) await loadNotificationSettings();
  if (!state.pushStatus) await loadPushStatus();
  const cfg = state.notifSettings || {};
  const settings = cfg.settings || {};
  const keywords = (settings.keywords || []).join(", ");
  const modeSelect = (scope, id, value) => {
    const options = [
      ["", "Use global"],
      ["all", "All messages"],
      ["mentions", "Mentions & keywords"],
      ["none", "Muted"],
    ];
    return `<select class="mini notif-scope-mode" data-scope="${scope}" data-id="${esc(id)}">` +
      options.map(([val, label]) => `<option value="${val}"${value === val ? " selected" : ""}>${label}</option>`).join("") +
      `</select>`;
  };
  const serverRows = (cfg.servers || []).map((s) => `
    <div class="notif-scope">
      <div class="fx"><b>${esc(s.name)}</b><div class="muted tiny">server override</div></div>
      ${modeSelect("server", s.id, s.mode || "")}
      <input class="notif-scope-keywords" data-scope-keywords="server" data-id="${esc(s.id)}"
        value="${esc((s.keywords || []).join(", "))}" placeholder="extra keywords">
    </div>`).join("");
  const channels = (cfg.channels || []).filter((c) => !state.serverId || c.server_id === state.serverId);
  const channelRows = channels.map((c) => `
    <div class="notif-scope">
      <div class="fx"><b>#${esc(c.name)}</b><div class="muted tiny">${esc(c.server_name || "")}</div></div>
      ${modeSelect("channel", c.id, c.mode || "")}
      <input class="notif-scope-keywords" data-scope-keywords="channel" data-id="${esc(c.id)}"
        value="${esc((c.keywords || []).join(", "))}" placeholder="extra keywords">
    </div>`).join("");

  $("settingsBody").innerHTML = `<div class="form-col notif-settings">
    <p class="muted small" style="margin:0">Notifications appear in the bell menu. Push notifications appear when ChatApp is minimized or closed; the bell keeps the full history.</p>
    <div class="set-device"><div class="fx">Browser permission: <b>${esc(perm)}</b></div>
      ${perm === "default" ? '<button class="mini" id="notifAsk">Enable</button>' : ""}
      ${perm === "granted" ? '<button class="mini" id="notifTest">Send local test</button>' : ""}
    </div>
    <div class="set-device"><div class="fx">Background push: <b>${state.pushStatus ? `${state.pushStatus.subscriptions || 0} device(s)` : "unavailable"}</b>
      <div class="muted tiny">Works when ChatApp is closed, using the service worker. Quiet hours and the push preference below still apply.</div></div>
      <div class="push-actions">
        <button class="mini" id="pushEnable">Enable on this browser</button>
        <button class="mini" id="pushTestBtn">Send push test</button>
        <button class="mini danger" id="pushDisable">Disable</button>
      </div>
    </div>
    <label>Notify me for
      <select id="notifMode" class="mini">
        <option value="all"${(settings.mode || "all") === "all" ? " selected" : ""}>All messages</option>
        <option value="mentions"${settings.mode === "mentions" ? " selected" : ""}>Mentions & keywords only</option>
        <option value="none"${settings.mode === "none" ? " selected" : ""}>Nothing</option>
      </select>
    </label>
    <label>Keyword alerts <input id="notifKeywords" value="${esc(keywords)}" placeholder="deploy, urgent, release"></label>
    <div class="notif-quiet">
      <label>Quiet hours <input type="time" id="notifQuietStart" value="${esc(settings.quiet_start || "")}"></label>
      <span class="muted">to</span>
      <label><span class="muted tiny">until</span><input type="time" id="notifQuietEnd" value="${esc(settings.quiet_end || "")}"></label>
    </div>
    <label class="check-row"><input type="checkbox" id="notifPush"${settings.push !== false ? " checked" : ""}> Show browser push notifications</label>
    <div class="actions">
      <button class="primary" id="notifSave">Save notification settings</button>
      <button class="mini" id="notifTest2">Send test</button>
    </div>
    <div class="muted tiny">Quiet hours use this device's local time. The bell menu still records alerts during quiet hours.</div>
    <h3>Per-server overrides</h3>
    <div class="notif-scope-list">${serverRows || '<div class="muted small">No servers.</div>'}</div>
    <h3>Channel overrides ${state.serverId ? "" : "(open a server to edit its channels)"}</h3>
    <div class="notif-scope-list">${channelRows || '<div class="muted small">No channels.</div>'}</div>
  </div>`;

  const ask = $("notifAsk");
  if (ask) ask.onclick = () => enablePush();
  const test = $("notifTest") || $("notifTest2");
  if (test) test.onclick = () => {
    if (!("Notification" in window) || Notification.permission !== "granted") {
      toast("Enable browser notifications first.", "error");
      return;
    }
    try { new Notification("ChatApp", { body: "Notifications are working!", icon: "icons/icon-192.png" }); }
    catch { toast("Couldn't show a notification", "error"); }
  };
  const pushEnable = $("pushEnable");
  if (pushEnable) pushEnable.onclick = () => enablePush();
  const pushDisable = $("pushDisable");
  if (pushDisable) pushDisable.onclick = disablePush;
  const pushTestBtn = $("pushTestBtn");
  if (pushTestBtn) pushTestBtn.onclick = sendPushTest;
  $("notifSave").onclick = async () => {
    const payload = notifSettingsPayloadFromState();
    payload.mode = $("notifMode").value;
    payload.keywords = $("notifKeywords").value.split(",").map((x) => x.trim()).filter(Boolean);
    payload.quiet_start = $("notifQuietStart").value || "";
    payload.quiet_end = $("notifQuietEnd").value || "";
    payload.push = $("notifPush").checked;
    const readScope = (scope) => {
      const out = {};
      $("settingsBody").querySelectorAll(`[data-scope="${scope}"]`).forEach((sel) => {
        const id = sel.dataset.id;
        const mode = sel.value;
        const kw = $("settingsBody").querySelector(`[data-scope-keywords="${scope}"][data-id="${id}"]`);
        const keywords = kw ? kw.value.split(",").map((x) => x.trim()).filter(Boolean) : [];
        const ov = {};
        if (mode) ov.mode = mode;
        if (keywords.length) ov.keywords = keywords;
        if (Object.keys(ov).length) out[id] = ov;
        else delete payload[scope === "server" ? "servers" : "channels"][id];
      });
      return out;
    };
    const servers = readScope("server");
    const channelOverrides = readScope("channel");
    payload.servers = { ...payload.servers, ...servers };
    payload.channels = { ...payload.channels, ...channelOverrides };
    try {
      state.notifSettings = await api("/users/me/notification-settings", { method: "PUT", body: payload });
      updateChanNotifButton();
      toast("Notification settings saved");
      settingsNotif();
    } catch (e) { toast(friendly(e), "error"); }
  };
}

/* ---------------- web push ---------------- */

function urlBase64ToUint8Array(base64String) {
  const padding = "=".repeat((4 - (base64String.length % 4)) % 4);
  const base64 = (base64String + padding).replace(/-/g, "+").replace(/_/g, "/");
  const raw = atob(base64);
  const out = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i);
  return out;
}

async function loadPushStatus() {
  try {
    state.pushStatus = await api("/push/status");
  } catch {
    state.pushStatus = null;
  }
  return state.pushStatus;
}

async function getServiceWorkerRegistration(waitMs = 4000) {
  if (!("serviceWorker" in navigator)) return null;
  try {
    const reg = await navigator.serviceWorker.getRegistration();
    if (reg && reg.active) return reg;
  } catch { }
  try {
    return await Promise.race([
      navigator.serviceWorker.ready,
      new Promise((resolve) => setTimeout(() => resolve(null), waitMs)),
    ]);
  } catch {
    return null;
  }
}

async function refreshPushSubscription() {
  state.pushActive = false;
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) return false;
  try {
    const reg = await getServiceWorkerRegistration();
    if (!reg) return false;
    const sub = await reg.pushManager.getSubscription();
    state.pushActive = !!sub;
  } catch { }
  return state.pushActive;
}

async function syncPushOnBoot() {
  if (state.pushSyncing || !state.access) return;
  state.pushSyncing = true;
  try {
    await refreshPushSubscription();
    // If permission was already granted, silently connect this device again.
    // This also re-binds a shared browser subscription to the logged-in user.
    if (("Notification" in window) && Notification.permission === "granted") {
      await enablePush({ silent: true });
    }
  } finally {
    state.pushSyncing = false;
  }
}

function maybeAskPushPermission() {
  if (!("Notification" in window) || Notification.permission !== "default") return;
  if (localStorage.getItem("chatapp_push_prompted") === "1") return;
  localStorage.setItem("chatapp_push_prompted", "1");
  try {
    Notification.requestPermission().then((permission) => {
      if (permission === "granted") enablePush({ silent: true });
      else renderBell();
    }).catch(() => { });
  } catch { }
}

async function enablePush(opts = {}) {
  if (state.pushEnabling) return state.pushEnabling;
  const task = enablePushNow(opts);
  state.pushEnabling = task;
  try {
    return await task;
  } finally {
    state.pushEnabling = null;
  }
}

async function enablePushNow(opts = {}) {
  const silent = !!(opts && opts.silent === true);
  if (!("serviceWorker" in navigator) || !("PushManager" in window)) {
    if (!silent) toast("Background push is not supported in this browser.", "error");
    return false;
  }
  if (!("Notification" in window)) {
    if (!silent) toast("Notifications are not available in this browser.", "error");
    return false;
  }
  try {
    const permission = Notification.permission === "granted"
      ? "granted"
      : await Notification.requestPermission();
    if (permission !== "granted") {
      if (!silent) toast("Notifications were blocked. Allow them in the browser's site settings.", "error");
      return false;
    }
    const reg = await getServiceWorkerRegistration(8000);
    if (!reg) throw new Error("The notification worker is not ready yet. Reload and try again.");
    const key = await api("/push/vapid-public-key");
    if (!key.public_key) throw new Error("Push is not configured on the server yet.");
    const applicationServerKey = urlBase64ToUint8Array(key.public_key);
    let sub = await reg.pushManager.getSubscription();
    // Recreate a subscription made with an older VAPID key. Otherwise the push
    // service accepts the request and then rejects every message with 403.
    if (sub && sub.options && sub.options.applicationServerKey) {
      const oldKey = new Uint8Array(sub.options.applicationServerKey);
      const same = oldKey.length === applicationServerKey.length &&
        oldKey.every((byte, i) => byte === applicationServerKey[i]);
      if (!same) {
        await sub.unsubscribe().catch(() => { });
        sub = null;
      }
    }
    if (!sub) {
      sub = await reg.pushManager.subscribe({
        userVisibleOnly: true,
        applicationServerKey,
      });
    }
    const json = sub.toJSON();
    await api("/push/subscribe", {
      method: "POST",
      body: {
        endpoint: sub.endpoint,
        keys: json.keys || {},
        user_agent: navigator.userAgent,
      },
    });
    state.pushActive = true;
    await loadPushStatus();
    renderBell();
    if (!silent) toast("Background push enabled on this browser");
    if (!silent) settingsNotif();
    return true;
  } catch (e) {
    state.pushActive = false;
    if (!silent) toast(friendly(e), "error");
    return false;
  }
}

async function disablePush() {
  if (state.pushEnabling) await state.pushEnabling.catch(() => { });
  try {
    if ("serviceWorker" in navigator) {
      const reg = await getServiceWorkerRegistration();
      const sub = reg ? await reg.pushManager.getSubscription() : null;
      if (sub) {
        await api("/push/subscribe", {
          method: "DELETE",
          body: { endpoint: sub.endpoint },
        }).catch(() => { });
        await sub.unsubscribe().catch(() => { });
      }
    }
    state.pushActive = false;
    await loadPushStatus();
    toast("Background push disabled on this browser");
    settingsNotif();
  } catch (e) {
    toast(friendly(e), "error");
  }
}

async function sendPushTest() {
  try {
    const r = await api("/push/test", { method: "POST", body: {} });
    toast(`Push sent (${r.delivered ?? 0} delivered)`);
  } catch (e) {
    toast(friendly(e), "error");
  }
}

/* ---------------- credits ---------------- */

function creditsModalOpen() {
  return !$("creditsModal").classList.contains("hidden");
}

async function openCredits() {
  $("creditsModal").classList.remove("hidden");
  $("creditsEditBtn").classList.toggle("hidden", !state.superadmin);
  state.creditsEditing = false;
  state.creditsDraft = null;
  if (state.credits) renderCredits();
  else await loadCredits();
}

async function loadCredits() {
  $("creditsBody").innerHTML = '<div class="muted small" style="padding:12px">Loading credits.</div>';
  try {
    state.credits = await api("/credits");
    renderCredits();
  } catch (e) {
    $("creditsBody").innerHTML = `<div class="error">${esc(friendly(e))}</div>`;
  }
}

function renderCredits() {
  const c = state.credits || {};
  const title = c.title || "ChatApp Credits";
  const subtitle = c.subtitle || "The people behind the app.";
  const members = Array.isArray(c.members) ? c.members : [];
  $("creditsEditBtn").classList.toggle("hidden", !state.superadmin);
  $("creditsBody").innerHTML = `
    <div class="credits-hero">
      <div class="credits-mark" aria-hidden="true">&#10022;</div>
      <h3>${esc(title)}</h3>
      <p>${esc(subtitle)}</p>
    </div>
    ${members.length ? `<div class="credits-grid">${members.map((m) => `
      <div class="credit-profile">
        <div class="credit-avatar" aria-hidden="true">${esc(initial(m.name))}</div>
        <div>
          <div class="credit-name">${esc(m.name)}</div>
          <div class="credit-role">${esc(m.role || "Contributor")}</div>
        </div>
      </div>`).join("")}</div>` : `<div class="credits-empty">No credit profiles yet.${state.superadmin ? " Use Edit credits to add one." : ""}</div>`}
    <div class="credits-foot">ChatApp &middot; Built with care</div>`;
}

function startCreditsEdit() {
  if (!state.superadmin) return;
  const c = state.credits || {};
  state.creditsDraft = {
    title: c.title || "ChatApp Credits",
    subtitle: c.subtitle || "The people behind the app.",
    members: (Array.isArray(c.members) ? c.members : []).map((m) => ({
      name: m.name || "",
      role: m.role || "",
    })),
  };
  state.creditsEditing = true;
  renderCreditsEditor();
}

function renderCreditsEditor() {
  const d = state.creditsDraft;
  if (!d) return;
  $("creditsEditBtn").classList.add("hidden");
  $("creditsBody").innerHTML = `
    <div class="credits-editor">
      <div class="muted small">Changes are visible to everyone after saving. Only the owner account can edit this page.</div>
      <label>Page title <input data-credit-field="title" maxlength="80" value="${esc(d.title)}"></label>
      <label>Subtitle <input data-credit-field="subtitle" maxlength="160" value="${esc(d.subtitle)}"></label>
      <div class="credits-editor-head"><b>Credit profiles</b><span class="muted tiny">${d.members.length}/50</span></div>
      ${d.members.map((m, i) => `
        <div class="credit-row">
          <label>Name <input data-credit-field="name" data-credit-index="${i}" maxlength="64" value="${esc(m.name)}" placeholder="Display name"></label>
          <label>Role <input data-credit-field="role" data-credit-index="${i}" maxlength="80" value="${esc(m.role)}" placeholder="Owner / CEO"></label>
          <div class="credit-row-actions">
            <button class="mini" data-credit-action="up" data-credit-index="${i}" ${i === 0 ? "disabled" : ""} title="Move up">&#8593;</button>
            <button class="mini" data-credit-action="down" data-credit-index="${i}" ${i === d.members.length - 1 ? "disabled" : ""} title="Move down">&#8595;</button>
            <button class="mini danger" data-credit-action="remove" data-credit-index="${i}" title="Remove this profile">Remove</button>
          </div>
        </div>`).join("")}
      ${d.members.length === 0 ? '<div class="credits-empty">No profiles. Add one below.</div>' : ""}
      <div class="credits-editor-actions">
        <button class="mini" data-credit-action="add" ${d.members.length >= 50 ? "disabled" : ""}>+ Add profile</button>
        <span class="grow"></span>
        <button class="mini" data-credit-action="cancel">Cancel</button>
        <button class="primary" data-credit-action="save">Save credits</button>
      </div>
      <div class="muted tiny">Use the arrow buttons to reorder. Removing a profile only removes it from this page.</div>
    </div>`;
}

function closeCredits() {
  if (state.creditsEditing && !confirm("Discard unsaved credit changes?")) return;
  $("creditsModal").classList.add("hidden");
  state.creditsEditing = false;
  state.creditsDraft = null;
}

function updateCreditsDraftFromInput(input) {
  if (!state.creditsDraft) return;
  const field = input.dataset.creditField;
  if (!field) return;
  if (field === "title") { state.creditsDraft.title = input.value; return; }
  if (field === "subtitle") { state.creditsDraft.subtitle = input.value; return; }
  const idx = Number(input.dataset.creditIndex);
  const member = state.creditsDraft.members[idx];
  if (!member) return;
  if (field === "name" || field === "role") member[field] = input.value;
}

function handleCreditsAction(action, index) {
  const d = state.creditsDraft;
  if (!d) return;
  if (action === "add") {
    if (d.members.length >= 50) return toast("You can add up to 50 profiles", "error");
    d.members.push({ name: "", role: "" });
    renderCreditsEditor();
    const inputs = $("creditsBody").querySelectorAll('[data-credit-field="name"]');
    if (inputs.length) inputs[inputs.length - 1].focus();
    return;
  }
  if (action === "cancel") {
    state.creditsEditing = false;
    state.creditsDraft = null;
    renderCredits();
    return;
  }
  if (action === "save") { saveCredits(); return; }
  const i = Number(index);
  if (!Number.isInteger(i) || !d.members[i]) return;
  if (action === "remove") {
    d.members.splice(i, 1);
    renderCreditsEditor();
    return;
  }
  if (action === "up" && i > 0) {
    [d.members[i - 1], d.members[i]] = [d.members[i], d.members[i - 1]];
    renderCreditsEditor();
    return;
  }
  if (action === "down" && i < d.members.length - 1) {
    [d.members[i + 1], d.members[i]] = [d.members[i], d.members[i + 1]];
    renderCreditsEditor();
  }
}

async function saveCredits() {
  const d = state.creditsDraft;
  if (!d) return;
  const members = d.members
    .map((m) => ({ name: String(m.name || "").trim(), role: String(m.role || "").trim() }))
    .filter((m) => m.name);
  if (members.length !== d.members.length) return toast("Every profile needs a name", "error");
  const seen = new Set();
  for (const m of members) {
    const key = m.name.toLowerCase();
    if (seen.has(key)) return toast(`Duplicate credit name: ${m.name}`, "error");
    seen.add(key);
  }
  const saveBtn = $("creditsBody").querySelector('[data-credit-action="save"]');
  if (saveBtn) saveBtn.disabled = true;
  try {
    state.credits = await api("/credits", {
      method: "PUT",
      body: { title: d.title, subtitle: d.subtitle, members },
    });
    state.creditsEditing = false;
    state.creditsDraft = null;
    renderCredits();
    toast("Credits updated");
  } catch (e) {
    toast(friendly(e), "error");
    if (saveBtn) saveBtn.disabled = false;
  }
}

/* ---------------- sudo (2FA confirm) ---------------- */

async function promptSudo(retry) {
  state.sudoRetry = retry || null;
  $("sudoError").classList.add("hidden");
  $("sudoCode").value = "";
  $("sudoDevCode").classList.add("hidden");
  $("sudoModal").classList.remove("hidden");
  try {
    const resp = await api("/auth/sudo/start", { method: "POST", body: {} });
    if (resp.method === "open") {
      $("sudoModal").classList.add("hidden");
      const r = state.sudoRetry; state.sudoRetry = null;
      if (r) await r();
      return;
    }
    state.sudoMethod = resp.method;
    $("sudoHint").textContent = resp.method === "email"
      ? resp.delivery_failed
        ? (resp.hint || "We couldn't send the email code. Try again later.")
        : `Enter the code sent to ${resp.masked_email || "your email"}.`
      : resp.method === "totp"
        ? "Enter the code from your authenticator app."
        : "Enter your account password.";
    const dev = $("sudoDevCode");
    if (resp.dev_code && resp.code_never_expires) {
      dev.textContent = "Dev code: " + resp.dev_code;
      dev.classList.remove("hidden");
    } else {
      dev.textContent = "";
      dev.classList.add("hidden");
    }
    $("sudoCode").focus();
  } catch (e) {
    $("sudoError").textContent = friendly(e);
    $("sudoError").classList.remove("hidden");
  }
}

async function doSudo() {
  const code = $("sudoCode").value.trim();
  if (!code) return;
  $("sudoBtn").disabled = true;
  try {
    await api("/auth/sudo/verify", { method: "POST", body: { code } });
    $("sudoModal").classList.add("hidden");
    toast("Unlocked for 20 minutes");
    const retry = state.sudoRetry; state.sudoRetry = null;
    if (retry) await retry();
  } catch (e) {
    $("sudoError").textContent = friendly(e);
    $("sudoError").classList.remove("hidden");
  } finally {
    $("sudoBtn").disabled = false;
  }
}

/* ---------------- live events (songs + rickroll) ---------------- */

const RICKROLL_FALLBACK_ID = "dQw4w9WgXcQ";

function youtubeUrl(kind, id) {
  return kind === "playlist"
    ? "https://www.youtube.com/playlist?list=" + encodeURIComponent(id)
    : "https://www.youtube.com/watch?v=" + encodeURIComponent(id);
}

function youtubeEmbedUrl(songs) {
  const id = encodeURIComponent(songs.id || "");
  if (songs.kind === "playlist") {
    return `https://www.youtube.com/embed/videoseries?list=${id}&autoplay=1&rel=0&playsinline=1` +
      (songs.repeat ? "&loop=1" : "");
  }
  return `https://www.youtube.com/embed/${id}?autoplay=1&rel=0&playsinline=1` +
    (songs.repeat ? `&loop=1&playlist=${id}` : "");
}

function songsKey(songs) {
  return [songs.kind, songs.id, songs.repeat ? "1" : "0", songs.started_at || ""].join(":");
}

async function loadEvents() {
  try {
    const ev = await api("/events");
    if (ev && ev.songs) applySongsEvent(ev.songs);
  } catch { /* live events are optional */ }
}

function applySongsEvent(songs) {
  if (!songs || !songs.enabled || !songs.id) {
    stopSongsLocal();
    return;
  }
  const key = songsKey(songs);
  const same = key === state.songsKey;
  state.songs = songs;
  updateAdminEventStatus(songs);
  if (same) return;
  state.songsKey = key;
  startSongsPlayback(songs);
}

// Songs are audio-only: the YouTube embed lives off-screen so the video never
// covers the chat. Only the rickroll overlay is shown to users.
function startSongsPlayback(songs) {
  $("songsFrame").innerHTML =
    `<iframe src="${esc(youtubeEmbedUrl(songs))}" title="ChatApp background music" ` +
    `allow="autoplay; encrypted-media" referrerpolicy="strict-origin-when-cross-origin"></iframe>`;
}

function stopSongsLocal() {
  state.songs = null;
  state.songsKey = "";
  $("songsFrame").innerHTML = "";
  updateAdminEventStatus(null);
}

function songsStatusHtml(songs) {
  if (!songs || !songs.enabled) return "Nothing playing right now.";
  const kind = songs.kind === "playlist" ? "Playlist" : "Video";
  return "Playing " + kind + " <b>" + esc(songs.id) + "</b> · " +
    (songs.repeat ? "repeating" : "plays once") +
    (songs.started_by ? " · started by " + esc(songs.started_by) : "");
}

function updateAdminEventStatus(songs) {
  const el = $("evStatus");
  if (el) el.innerHTML = songsStatusHtml(songs);
  const stop = $("evStop");
  if (stop) stop.disabled = !(songs && songs.enabled);
  const start = $("evStart");
  if (start) start.textContent = songs && songs.enabled ? "Update / restart" : "Start on everyone";
}

function playRickroll(p) {
  const id = (p && p.video_id) || RICKROLL_FALLBACK_ID;
  $("rickrollBy").textContent = (p && p.by) || "an admin";
  $("rickrollOpen").href = youtubeUrl("video", id);
  $("rickrollFrame").innerHTML =
    `<iframe src="${esc(youtubeEmbedUrl({ kind: "video", id, repeat: false }))}" ` +
    `title="Rickroll" allow="autoplay; encrypted-media; picture-in-picture; fullscreen" ` +
    `allowfullscreen referrerpolicy="strict-origin-when-cross-origin"></iframe>`;
  $("rickrollModal").classList.remove("hidden");
}

function closeRickroll() {
  $("rickrollModal").classList.add("hidden");
  $("rickrollFrame").innerHTML = "";
}

/* ---------------- admin cutscenes (full-screen CSS moments) ---------------- */

const CUTSCENE_FALLBACK_HTML =
  '<div class="cutscene-stage"><section class="cutscene-card">' +
  '<div class="cutscene-kicker">ANNOUNCEMENT</div>' +
  '<h1 class="cutscene-title">{{title}}</h1>' +
  '<div class="cutscene-body">{{message}}</div>' +
  '<div class="cutscene-countdown" data-cutscene-countdown hidden></div>' +
  '<button class="cutscene-btn" data-cutscene-close>Continue</button>' +
  '</section></div>';

const CUTSCENE_BASE_CSS = `
* { box-sizing: border-box; }
.cs-content { position: absolute; inset: 0; }
.cutscene-stage {
  position: fixed; inset: 0; z-index: 1; display: grid; place-items: center;
  padding: clamp(18px, 5vw, 56px); overflow: auto; color: #eef7ff;
  background: radial-gradient(circle at 50% 20%, #12314d, #050911 72%);
  font-family: Inter, "Segoe UI", system-ui, -apple-system, sans-serif;
  animation: csFade .35s ease both;
}
.cutscene-card {
  position: relative; z-index: 2; width: min(760px, 94vw);
  padding: clamp(26px, 5vw, 56px); text-align: center; border-radius: 26px;
  border: 1px solid rgba(130, 225, 255, .32);
  background: linear-gradient(155deg, rgba(15, 31, 52, .94), rgba(6, 13, 25, .96));
  box-shadow: 0 30px 90px rgba(0, 0, 0, .62), 0 0 70px rgba(0, 224, 255, .10);
  animation: csCardIn .6s cubic-bezier(.2, .9, .25, 1.15) both;
}
.cutscene-kicker {
  margin-bottom: 14px; color: #6cecff; font-size: 12px; font-weight: 800;
  letter-spacing: .24em; text-transform: uppercase;
}
.cutscene-title {
  margin: 0; font-size: clamp(30px, 6vw, 64px); line-height: 1.02;
  letter-spacing: -.04em; font-weight: 850;
  background: linear-gradient(120deg, #fff 15%, #8cf2ff 55%, #b7a8ff 95%);
  -webkit-background-clip: text; background-clip: text; color: transparent;
}
.cutscene-body {
  margin: 20px auto 0; max-width: 58ch; color: #c8d6e6;
  font-size: clamp(15px, 2vw, 19px); line-height: 1.65; white-space: normal;
}
.cutscene-countdown {
  margin: 22px auto 0; color: #8cf4ff; font: 700 13px/1.3 ui-monospace, SFMono-Regular, Consolas, monospace;
  letter-spacing: .16em; text-transform: uppercase;
}
.cutscene-clock { font-variant-numeric: tabular-nums; }
.cutscene-btn {
  margin-top: 26px; padding: 13px 28px; border: 1px solid rgba(0, 224, 255, .55);
  border-radius: 999px; cursor: pointer; font: inherit; font-weight: 750;
  background: #00cfff; color: #03111d; transition: transform .18s ease, filter .18s ease;
}
.cutscene-btn:hover { transform: translateY(-2px); filter: brightness(1.08); }
.cutscene-stage [data-cutscene-close], .cutscene-stage button { cursor: pointer; }
.cs-x {
  position: fixed !important; top: 18px; right: 18px; z-index: 10;
  width: 44px; height: 44px; border-radius: 50%; border: 1px solid rgba(160, 220, 255, .35);
  background: rgba(5, 12, 22, .72); color: #d9f1ff; font-size: 25px; line-height: 1;
  cursor: pointer; backdrop-filter: blur(8px);
}
.cs-x:hover { background: rgba(0, 224, 255, .18); }
.cs-x[hidden] { display: none !important; }
@keyframes csFade { from { opacity: 0; } to { opacity: 1; } }
@keyframes csCardIn { from { opacity: 0; transform: translateY(22px) scale(.97); } to { opacity: 1; transform: none; } }
@media (prefers-reduced-motion: reduce) {
  .cutscene-stage, .cutscene-card, .cutscene-stage * { animation: none !important; }
}
`;

function formatCutsceneTime(seconds) {
  const total = Math.max(0, Math.ceil(Number(seconds) || 0));
  const m = Math.floor(total / 60);
  const s = String(total % 60).padStart(2, "0");
  return m + ":" + s;
}

function sanitizeCutsceneCss(css) {
  let text = String(css ?? "").slice(0, 100000);
  for (let i = 0; i < 8; i++) {
    const prev = text;
    text = text
      .replace(/\/\*[\s\S]*?\*\//g, "")
      .replace(/\\/g, "")
      .replace(/[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/g, "")
      .replace(/[<>]/g, "")
      .replace(/@(?:import|namespace|charset|-moz-document|document)\b[^;]*(?:;|$)/gi, "")
      .replace(/url\s*\([^)]*\)/gi, "")
      .replace(/url\s*\(/gi, "")
      .replace(/expression\s*\([^)]*\)/gi, "")
      .replace(/-(?:moz|webkit)-binding\s*:[^;}]*/gi, "")
      .replace(/(?:javascript|vbscript|data)\s*:|-moz-binding\b|behavior\s*:|expression\s*\(|(?:-webkit-)?image-set\s*\(|cross-fade\s*\(|element\s*\(|<\/style|<!--|-->/gi, "");
    if (text === prev) break;
  }
  return text.trim();
}

function sanitizeCutsceneHtml(html) {
  const ALLOWED_TAGS = new Set([
    "div", "span", "section", "article", "header", "footer", "main", "aside",
    "h1", "h2", "h3", "h4", "h5", "h6", "p", "br", "hr", "strong", "b", "em",
    "i", "u", "s", "small", "mark", "code", "pre", "blockquote", "ul", "ol",
    "li", "dl", "dt", "dd", "figure", "figcaption", "details", "summary",
    "button", "time", "label", "table", "thead", "tbody", "tfoot", "tr", "th",
    "td", "a",
  ]);
  const ALLOWED_ATTRS = new Set([
    "class", "id", "hidden", "role", "title", "tabindex", "disabled", "type",
    "name", "value", "for", "aria-label", "aria-hidden", "aria-live",
    "aria-describedby", "aria-labelledby", "colspan", "rowspan", "scope",
    "href", "target", "rel", "datetime", "open",
  ]);
  function safeHref(value) {
    const raw = String(value || "").trim();
    if (!raw || /[\u0000-\u001f\u007f]/.test(raw)) return null;
    const compact = raw.replace(/[\s\u00a0]+/g, "");
    try {
      const u = new URL(compact, location.href);
      if (!["http:", "https:", "mailto:"].includes(u.protocol)) return null;
      if (u.protocol !== "mailto:" && !u.hostname) return null;
      return raw;
    } catch { return null; }
  }
  function cleanInto(source, target) {
    for (const node of Array.from(source.childNodes)) {
      if (node.nodeType === Node.TEXT_NODE) {
        target.appendChild(document.createTextNode(node.nodeValue || ""));
        continue;
      }
      if (node.nodeType !== Node.ELEMENT_NODE) continue;
      const tag = String(node.tagName || "").toLowerCase();
      if (!ALLOWED_TAGS.has(tag)) continue;
      const el = document.createElement(tag);
      for (const attr of Array.from(node.attributes || [])) {
        const name = String(attr.name || "").toLowerCase();
        if (!name || name.startsWith("on") || name === "style" || name === "srcdoc"
            || name === "formaction" || name === "src" || name === "srcset") continue;
        const allowed = ALLOWED_ATTRS.has(name)
          || /^aria-[a-z-]{1,40}$/.test(name)
          || /^data-[a-z0-9_-]{1,48}$/.test(name);
        if (!allowed) continue;
        let value = String(attr.value ?? "");
        if (name === "href") {
          const safe = safeHref(value);
          if (safe === null) continue;
          value = safe;
        }
        if (name === "target" && (tag !== "a" || value.toLowerCase() !== "_blank")) continue;
        if (name === "rel" && tag !== "a") continue;
        el.setAttribute(name, value.slice(0, 4096));
      }
      if (tag === "a" && el.getAttribute("target") === "_blank") {
        el.setAttribute("rel", "noopener noreferrer");
      }
      cleanInto(node, el);
      target.appendChild(el);
    }
  }
  const template = document.createElement("template");
  template.innerHTML = String(html ?? "").slice(0, 200000);
  const out = document.createElement("div");
  cleanInto(template.content, out);
  return out.innerHTML;
}

function cutsceneFilledHtml(payload) {
  const duration = Math.max(0, Number(payload.duration_seconds) || 0);
  let html = sanitizeCutsceneHtml((payload.html || "").trim() || CUTSCENE_FALLBACK_HTML);
  const title = esc(payload.title || "");
  const message = esc(payload.message || "").replace(/\n/g, "<br>");
  const username = esc((state.me && state.me.username) || "");
  const time = formatCutsceneTime(duration);
  html = html.replace(/\{\{\s*title\s*\}\}/g, () => title);
  html = html.replace(/\{\{\s*message\s*\}\}/g, () => message);
  html = html.replace(/\{\{\s*username\s*\}\}/g, () => username);
  html = html.replace(/\{\{\s*time\s*\}\}/g, () => time);
  return html;
}

async function loadCutscenes() {
  try {
    const r = await api("/cutscenes/pending");
    (r.cutscenes || []).forEach((scene) => queueCutscene(scene));
  } catch { /* cutscenes are optional */ }
}

function queueCutscene(payload, opts = {}) {
  if (!payload) return;
  if (opts.preview) {
    previewCutscene(payload);
    return;
  }
  if (!payload.id || state.cutsceneIds.has(payload.id)) return;
  state.cutsceneIds.add(payload.id);
  payload.__expSeq = ++state.experienceSeq;
  state.cutsceneQueue.push(payload);
  pumpExperiences();
}

function showNextCutscene() {
  pumpExperiences();
}

function previewCutscene(payload) {
  let prior = null;
  if (state.cutsceneActive && !state.cutsceneActive.preview) {
    prior = { kind: "cutscene", payload: state.cutsceneActive.payload };
  } else if (state.storyActive && !state.storyActive.preview) {
    prior = { kind: "story", payload: state.storyActive.payload };
  }
  if (state.cutsceneActive) closeCutscene({ dismiss: false, skipNext: true });
  if (state.storyActive) closeStory({ dismiss: false, skipNext: true });
  if (prior) {
    prior.payload.__expSeq = -1;
    if (prior.kind === "cutscene") {
      state.cutsceneQueue.unshift(prior.payload);
      state.cutsceneIds.add(prior.payload.id);
    } else {
      state.storyQueue.unshift(prior.payload);
    }
  }
  showCutscene(payload, { preview: true });
}

function showCutscene(payload, opts = {}) {
  const root = $("cutsceneRoot");
  if (!root) return;
  if (state.cutsceneActive) closeCutscene({ dismiss: false, skipNext: true });
  root.hidden = false;
  root.style.display = "block";
  document.body.classList.add("cutscene-open");
  const shadow = root.shadowRoot || root.attachShadow({ mode: "open" });
  shadow.innerHTML =
    `<style class="cs-base">${CUTSCENE_BASE_CSS}</style>` +
    `<style class="cs-custom"></style>` +
    `<div class="cs-content"></div>` +
    `<button class="cs-x" type="button" aria-label="Close cutscene" data-cutscene-close>×</button>`;
  shadow.querySelector(".cs-custom").textContent = sanitizeCutsceneCss(payload.css || "");
  shadow.querySelector(".cs-content").innerHTML = cutsceneFilledHtml(payload);

  if (!root.dataset.cutsceneBound) {
    root.dataset.cutsceneBound = "1";
    shadow.addEventListener("click", (e) => {
      const active = state.cutsceneActive;
      if (!active) return;
      if (!e.target.closest("[data-cutscene-close]")) return;
      if (!active.preview && active.payload.dismissible === false) return;
      closeCutscene(active.preview ? { dismiss: false } : {});
    });
  }

  const dismissible = opts.preview || payload.dismissible !== false;
  const xBtn = shadow.querySelector(".cs-x");
  if (xBtn && !dismissible) xBtn.hidden = true;

  const duration = Math.max(0, Number(payload.duration_seconds) || 0);
  const clocks = Array.from(shadow.querySelectorAll("[data-cutscene-countdown]"));
  clocks.forEach((el) => {
    if (duration > 0) {
      el.removeAttribute("hidden");
      el.textContent = formatCutsceneTime(duration);
    } else if (payload.dismissible !== false) {
      el.setAttribute("hidden", "");
    }
  });

  const active = {
    payload,
    preview: !!opts.preview,
    timer: null,
    keyHandler: null,
  };
  state.cutsceneActive = active;

  if (dismissible) {
    active.keyHandler = (e) => {
      if (e.key === "Escape" && state.cutsceneActive === active) {
        closeCutscene(active.preview ? { dismiss: false } : {});
      }
    };
    document.addEventListener("keydown", active.keyHandler);
  }

  if (duration > 0) {
    const deadline = Date.now() + duration * 1000;
    const tick = () => {
      const remaining = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
      clocks.forEach((el) => { el.textContent = formatCutsceneTime(remaining); });
      if (remaining <= 0) closeCutscene(active.preview ? { dismiss: false } : {});
    };
    active.timer = setInterval(tick, 250);
    tick();
  }

  if (!opts.preview && payload.id) {
    api(`/cutscenes/${encodeURIComponent(payload.id)}/seen`, {
      method: "POST", body: {},
    }).catch(() => {});
  }
}

function closeCutscene(opts = {}) {
  const active = state.cutsceneActive;
  if (!active) return;
  state.cutsceneActive = null;
  if (active.timer) clearInterval(active.timer);
  if (active.keyHandler) document.removeEventListener("keydown", active.keyHandler);
  const root = $("cutsceneRoot");
  if (root) {
    root.hidden = true;
    if (root.shadowRoot) root.shadowRoot.innerHTML = "";
  }
  if (!state.storyActive) document.body.classList.remove("cutscene-open");
  const p = active.payload || {};
  if (!active.preview && opts.dismiss !== false && p.id) {
    api(`/cutscenes/${encodeURIComponent(p.id)}/dismiss`, {
      method: "POST", body: {},
    }).catch(() => {});
  }
  if (p.id) state.cutsceneIds.delete(p.id);
  if (!opts.skipNext) pumpExperiences();
}

function stopCutscene(id) {
  if (!id) return;
  state.cutsceneQueue = state.cutsceneQueue.filter((p) => p.id !== id);
  state.cutsceneIds.delete(id);
  if (state.cutsceneActive && !state.cutsceneActive.preview &&
      state.cutsceneActive.payload.id === id) {
    closeCutscene({ dismiss: false });
  }
}

/* ---------------- interactive Story Moments (branching full-screen stories) ---------------- */

const STORY_END = "__end__";
const STORY_FALLBACK_HTML =
  '<div class="cutscene-stage story-stage"><section class="cutscene-card story-card">' +
  '<div class="cutscene-kicker">STORY MOMENT</div>' +
  '<h1 class="cutscene-title">{{title}}</h1>' +
  '<div class="cutscene-body">{{message}}</div>' +
  '</section></div>';

const STORY_BASE_CSS = `
.story-shell { position: absolute; inset: 0; }
.story-content .cutscene-stage { padding-bottom: clamp(205px, 31vh, 300px); }
.story-shell.story-rewarding .story-content .cutscene-stage { padding-bottom: clamp(250px, 38vh, 360px); }
.story-content [data-cutscene-close], .story-content [data-cutscene-countdown] { display: none !important; }
.story-x { z-index: 30 !important; }
.story-dock {
  position: fixed; left: 0; right: 0; bottom: 0; z-index: 25;
  display: flex; flex-direction: column; align-items: center; gap: 11px;
  width: 100%; max-height: 74vh; overflow-y: auto;
  padding: 30px clamp(14px, 4vw, 40px) calc(18px + env(safe-area-inset-bottom));
  color: #eef7ff; font-family: Inter, "Segoe UI", system-ui, -apple-system, sans-serif;
  background: linear-gradient(to top, rgba(3, 8, 16, .98) 28%, rgba(3, 8, 16, .86) 64%, rgba(3, 8, 16, 0));
  pointer-events: none; animation: csFade .3s ease both;
}
.story-dock[hidden] { display: none !important; }
.story-dock > * { pointer-events: auto; }
.story-dock-head { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 6px 10px; text-align: center; }
.story-dock .story-kicker { color: #6cecff; font-size: 11px; font-weight: 800; letter-spacing: .2em; text-transform: uppercase; }
.story-dock-title { font-weight: 750; font-size: 15px; color: #f4fbff; }
.story-choice-list { display: flex; flex-wrap: wrap; justify-content: center; gap: 10px; width: min(860px, 100%); }
.story-choice-btn {
  display: inline-flex; align-items: center; gap: 9px; max-width: 100%;
  padding: 12px 18px; border-radius: 999px; cursor: pointer;
  border: 1px solid rgba(0, 224, 255, .48); background: rgba(10, 29, 46, .92);
  color: #e9f8ff; font: inherit; font-size: 14px; font-weight: 700; line-height: 1.25;
  text-align: left; box-shadow: 0 12px 34px rgba(0, 0, 0, .32);
  transition: transform .16s ease, background .16s ease, border-color .16s ease;
}
.story-choice-btn:hover:not(:disabled) { transform: translateY(-2px); background: rgba(0, 224, 255, .2); border-color: #7df2ff; }
.story-choice-btn:disabled { opacity: .55; cursor: default; }
.story-choice-index {
  display: inline-grid; place-items: center; flex: 0 0 auto; width: 22px; height: 22px;
  border-radius: 50%; background: rgba(0, 224, 255, .16); color: #8cf4ff;
  font: 800 11px/1 ui-monospace, SFMono-Regular, Consolas, monospace;
}
.story-dismiss-row { display: flex; flex-wrap: wrap; align-items: center; justify-content: center; gap: 8px 14px; }
.story-later-btn, .story-never-btn {
  padding: 8px 13px; border-radius: 999px; border: 1px solid rgba(150, 190, 220, .28);
  background: rgba(7, 14, 24, .72); color: #bfd3e8; cursor: pointer; font: inherit; font-size: 12px; font-weight: 650;
}
.story-later-btn:hover { border-color: rgba(0, 224, 255, .55); color: #effbff; }
.story-never-btn { border-color: rgba(255, 120, 130, .28); color: #ffb3b8; }
.story-never-btn:hover { border-color: rgba(255, 105, 115, .55); background: rgba(120, 22, 30, .38); color: #ffe4e6; }
.story-preview-note { color: #9bb0c6; font-size: 12px; }
.story-loading { color: #bfeaff; font-size: 13px; letter-spacing: .06em; padding: 12px 0; }
.story-reward-panel { display: flex; flex-direction: column; align-items: center; gap: 11px; width: min(640px, 100%); text-align: center; }
.story-reward-badge {
  display: flex; align-items: center; gap: 12px; width: min(430px, 100%); text-align: left;
  padding: 12px 16px; border: 1px solid var(--reward-color, #00e0ff);
  border-radius: 16px; background: rgba(9, 22, 38, .92);
  box-shadow: 0 12px 40px rgba(0, 0, 0, .35);
}
.story-reward-emblem {
  display: grid; place-items: center; flex: 0 0 auto; width: 46px; height: 46px;
  border-radius: 14px; color: #041019; font-size: 22px; font-weight: 900;
  background: var(--reward-color, #00e0ff);
}
.story-reward-badge b { display: block; font-size: 15px; color: #f6fcff; }
.story-reward-badge small { display: block; margin-top: 2px; color: #a8bed5; font-size: 12px; line-height: 1.35; }
.story-reward-tag { display: block; color: #8cf4ff; font-size: 10px; font-weight: 800; letter-spacing: .16em; text-transform: uppercase; margin-bottom: 2px; }
.story-reward-text { margin: 0; color: #dbeaf7; font-size: 15px; line-height: 1.5; max-width: 56ch; white-space: pre-line; }
.story-reward-link {
  display: inline-flex; align-items: center; gap: 6px; color: #03131f; background: #7df2ff;
  padding: 10px 18px; border-radius: 999px; text-decoration: none; font-size: 13px; font-weight: 800;
}
.story-reward-link:hover { filter: brightness(1.08); }
.story-continue-btn {
  padding: 11px 26px; border-radius: 999px; border: 1px solid rgba(0, 224, 255, .55);
  background: #00cfff; color: #03111d; cursor: pointer; font: inherit; font-weight: 800; font-size: 14px;
}
.story-continue-btn:hover { filter: brightness(1.08); }
@media (max-width: 560px) {
  .story-choice-list { flex-direction: column; align-items: stretch; }
  .story-choice-btn { width: 100%; justify-content: flex-start; }
}
@media (prefers-reduced-motion: reduce) {
  .story-dock, .story-dock * { animation: none !important; transition: none !important; }
}
`;

function storyRandomHex(length) {
  const alphabet = "0123456789abcdef";
  let out = "";
  if (window.crypto && window.crypto.getRandomValues) {
    const bytes = new Uint8Array(Math.ceil(length / 2));
    window.crypto.getRandomValues(bytes);
    for (let i = 0; i < length; i++) {
      out += alphabet[(bytes[i >> 1] >> ((i & 1) ? 4 : 0)) & 15];
    }
  } else {
    while (out.length < length) out += Math.floor(Math.random() * 16).toString(16);
  }
  return out.slice(0, length);
}
function storyGenId() { return storyRandomHex(32); }
function storyGenChoiceId() { return storyRandomHex(16); }

function storyStepChoices(step) {
  const raw = Array.isArray(step && step.choices) ? step.choices : [];
  const out = [];
  raw.forEach((choice, index) => {
    if (!choice || typeof choice !== "object") return;
    const label = String(choice.label || "").trim();
    if (!label) return;
    out.push({
      id: String(choice.id || `choice-${index + 1}`),
      label,
      next_step_id: String(choice.next_step_id || STORY_END),
    });
  });
  return out;
}

function storyFilledHtml(step) {
  const html = sanitizeCutsceneHtml(((step && step.html) || "").trim() || STORY_FALLBACK_HTML);
  const title = esc((step && step.title) || "");
  const message = esc((step && step.message) || "").replace(/\n/g, "<br>");
  const username = esc((state.me && state.me.username) || "");
  return html
    .replace(/\{\{\s*title\s*\}\}/g, () => title)
    .replace(/\{\{\s*message\s*\}\}/g, () => message)
    .replace(/\{\{\s*username\s*\}\}/g, () => username)
    .replace(/\{\{\s*time\s*\}\}/g, () => "");
}

function pumpExperiences() {
  if (state.cutsceneActive || state.storyActive) return;
  const cutscene = state.cutsceneQueue[0];
  const story = state.storyQueue[0];
  if (!cutscene && !story) return;
  const cseq = cutscene ? (Number.isFinite(cutscene.__expSeq) ? cutscene.__expSeq : 0) : Infinity;
  const sseq = story ? (Number.isFinite(story.__expSeq) ? story.__expSeq : 0) : Infinity;
  if (story && (!cutscene || sseq <= cseq)) {
    state.storyQueue.shift();
    showStory(story);
  } else {
    state.cutsceneQueue.shift();
    showCutscene(cutscene);
  }
}

async function loadStoryPending() {
  try {
    const r = await api("/stories/pending");
    (r.stories || []).forEach((story) => queueStory(story));
  } catch { /* story moments are optional */ }
}

function queueStory(payload, opts = {}) {
  if (!payload) return;
  if (opts.preview) {
    previewStory(payload);
    return;
  }
  const id = payload.story && payload.story.id;
  if (!id || !payload.step || state.storyIds.has(id)) return;
  state.storyIds.add(id);
  payload.__expSeq = ++state.experienceSeq;
  state.storyQueue.push(payload);
  pumpExperiences();
}

function showNextStory() {
  pumpExperiences();
}

function previewStory(payload) {
  let prior = null;
  if (state.cutsceneActive && !state.cutsceneActive.preview) {
    prior = { kind: "cutscene", payload: state.cutsceneActive.payload };
  } else if (state.storyActive && !state.storyActive.preview) {
    prior = { kind: "story", payload: state.storyActive.payload };
  }
  if (state.cutsceneActive) closeCutscene({ dismiss: false, skipNext: true });
  if (state.storyActive) closeStory({ dismiss: false, skipNext: true });
  if (prior) {
    prior.payload.__expSeq = -1;
    if (prior.kind === "cutscene") {
      state.cutsceneQueue.unshift(prior.payload);
      state.cutsceneIds.add(prior.payload.id);
    } else {
      state.storyQueue.unshift(prior.payload);
    }
  }
  showStory(payload, { preview: true });
}

function showStory(payload, opts = {}) {
  const root = $("storyRoot");
  if (!root || !payload || !payload.step) return;
  if (state.cutsceneActive) closeCutscene({ dismiss: false, skipNext: true });
  if (state.storyActive) closeStory({ dismiss: false, skipNext: true });
  root.hidden = false;
  root.style.display = "block";
  document.body.classList.add("cutscene-open");
  const shadow = root.shadowRoot || root.attachShadow({ mode: "open" });
  shadow.innerHTML =
    `<style class="cs-base">${CUTSCENE_BASE_CSS}${STORY_BASE_CSS}</style>` +
    `<style class="cs-custom"></style>` +
    `<div class="story-shell">` +
      `<div class="cs-content story-content"></div>` +
      `<div class="story-dock" hidden></div>` +
      `<button class="cs-x story-x" type="button" aria-label="Close story" data-story-close>&times;</button>` +
    `</div>`;
  if (!root.dataset.storyBound) {
    root.dataset.storyBound = "1";
    shadow.addEventListener("click", storyOverlayClick);
  }

  const preview = !!opts.preview;
  const story = payload.story || {};
  const active = {
    preview,
    payload,
    story,
    step: payload.step,
    steps: [],
    completed: false,
    rewards: null,
    newBadge: false,
    previewRewards: payload.rewards || null,
    busy: !preview,
    started: preview,
    visited: [payload.step.id],
    keyHandler: null,
  };
  if (preview) {
    const steps = Array.isArray(payload.steps) ? payload.steps : [];
    active.steps = steps.map((step) => ({
      ...step,
      choices: storyStepChoices(step),
    }));
    const start = active.steps.find((step) => step.id === payload.start_step_id) ||
      active.steps[0] || { ...payload.step, choices: storyStepChoices(payload.step) };
    active.step = start;
    active.completed = !(start.choices || []).length;
    active.rewards = active.completed ? active.previewRewards : null;
    active.newBadge = active.completed;
    active.visited = [start.id];
  }
  state.storyActive = active;
  active.keyHandler = (event) => {
    if (event.key !== "Escape" || state.storyActive !== active || active.busy) return;
    closeStory(active.preview ? { preview: true } : {});
  };
  document.addEventListener("keydown", active.keyHandler);
  renderStoryActive();
  if (!preview) beginStoryStart(active);
}

async function beginStoryStart(active) {
  const storyId = active.story && active.story.id;
  if (!storyId) { closeStory({}); return; }
  try {
    const res = await api(`/stories/${encodeURIComponent(storyId)}/start`, {
      method: "POST", body: {},
    });
    if (state.storyActive !== active) return;
    applyStoryResult(active, res);
    active.started = true;
    active.busy = false;
    renderStoryActive();
  } catch (e) {
    if (state.storyActive !== active) return;
    active.busy = false;
    const code = e && e.status;
    if (code !== 404 && code !== 409) toast(friendly(e), "error");
    closeStory({});
  }
}

function applyStoryResult(active, res) {
  if (!res) return;
  active.story = res.story || active.story;
  active.step = res.step || active.step;
  active.run = res.run || active.run;
  active.completed = !!res.completed;
  active.rewards = res.rewards || null;
  active.newBadge = !!res.new_badge;
  if (res.run && Array.isArray(res.run.visited)) active.visited = res.run.visited;
}

function renderStoryActive() {
  const active = state.storyActive;
  const root = $("storyRoot");
  const shadow = root && root.shadowRoot;
  if (!active || !shadow) return;
  const shell = shadow.querySelector(".story-shell");
  const content = shadow.querySelector(".story-content");
  const dock = shadow.querySelector(".story-dock");
  const custom = shadow.querySelector(".cs-custom");
  const step = active.step || {};
  if (custom) custom.textContent = sanitizeCutsceneCss(step.css || "");
  if (content) content.innerHTML = storyFilledHtml(step);
  if (shell) shell.classList.toggle("story-rewarding", !!active.completed);
  if (!dock) return;
  let html = "";
  if (active.preview) {
    html = active.completed ? renderStoryRewardDock(active) : renderStoryPreviewDock(active);
  } else if (!active.started) {
    html = renderStoryLoadingDock(active);
  } else if (active.completed) {
    html = renderStoryRewardDock(active);
  } else {
    html = renderStoryChoiceDock(active);
  }
  dock.innerHTML = html;
  dock.hidden = !html.trim();
  dock.classList.toggle("story-busy", !!active.busy);
}

function storyDockHead(kicker, active) {
  const title = (active.story && active.story.title) || "Story Moment";
  return `<div class="story-dock-head"><span class="story-kicker">${esc(kicker)}</span>` +
    `<span class="story-dock-title">${esc(title)}</span></div>`;
}

function renderStoryLoadingDock(active) {
  return storyDockHead("Story moment", active) +
    '<div class="story-loading">Opening your story&hellip;</div>';
}

function renderStoryChoiceDock(active) {
  const choices = storyStepChoices(active.step);
  const buttons = choices.map((choice, index) =>
    `<button type="button" class="story-choice-btn" data-story-choice="${esc(choice.id)}"${active.busy ? " disabled" : ""}>` +
      `<span class="story-choice-index">${index + 1}</span><span>${esc(choice.label)}</span></button>`
  ).join("");
  return storyDockHead("Choose your path", active) +
    `<div class="story-choice-list">${buttons}</div>` +
    '<div class="story-dismiss-row">' +
      '<button type="button" class="story-later-btn" data-story-later>Close and continue later</button>' +
      '<button type="button" class="story-never-btn" data-story-dismiss>Don\'t show again</button>' +
    '</div>';
}

function renderStoryPreviewDock(active) {
  const choices = storyStepChoices(active.step);
  const buttons = choices.map((choice, index) =>
    `<button type="button" class="story-choice-btn" data-story-choice="${esc(choice.id)}">` +
      `<span class="story-choice-index">${index + 1}</span><span>${esc(choice.label)}</span></button>`
  ).join("");
  return storyDockHead("Preview mode", active) +
    `<div class="story-choice-list">${buttons}</div>` +
    '<div class="story-dismiss-row">' +
      '<span class="story-preview-note">Preview choices route locally &mdash; nothing is saved or sent.</span>' +
      '<button type="button" class="story-later-btn" data-story-continue>Exit preview</button>' +
    '</div>';
}

function renderStoryRewardDock(active) {
  const rewards = active.rewards || {};
  const badge = rewards.badge || null;
  const color = badge && /^#[0-9a-f]{3,8}$/i.test(badge.color || "") ? badge.color : "#00e0ff";
  const url = rewards.link_url && /^https?:\/\//i.test(rewards.link_url) ? rewards.link_url : "";
  const label = rewards.link_label || "Open link";
  let text = String(rewards.text || "").trim();
  let badgeHtml = "";
  if (badge && badge.name) {
    const tag = active.preview ? "Badge reward" : (active.newBadge ? "Badge unlocked" : "Badge reward");
    badgeHtml =
      `<div class="story-reward-badge" style="--reward-color:${esc(color)}">` +
        `<span class="story-reward-emblem">${esc(initial(badge.name))}</span>` +
        `<div><span class="story-reward-tag">${esc(tag)}</span><b>${esc(badge.name)}</b>` +
        `${badge.description ? `<small>${esc(badge.description)}</small>` : ""}</div>` +
      `</div>`;
  }
  if (!badgeHtml && !text && !url) {
    text = active.preview ? "This ending will show the completion screen." : "You reached the end of this story.";
  }
  return storyDockHead(active.preview ? "Reward preview" : "Story complete", active) +
    '<div class="story-reward-panel">' +
      badgeHtml +
      (text ? `<p class="story-reward-text">${esc(text)}</p>` : "") +
      (url ? `<a class="story-reward-link" href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(label)} &rarr;</a>` : "") +
      `<button type="button" class="story-continue-btn" data-story-continue>${active.preview ? "Exit preview" : "Continue"}</button>` +
    '</div>';
}

function setStoryBusy(busy) {
  const root = $("storyRoot");
  const shadow = root && root.shadowRoot;
  if (!shadow) return;
  shadow.querySelectorAll("[data-story-choice]").forEach((btn) => { btn.disabled = !!busy; });
  const dock = shadow.querySelector(".story-dock");
  if (dock) dock.classList.toggle("story-busy", !!busy);
}

function storyOverlayClick(event) {
  const active = state.storyActive;
  if (!active) return;
  if (event.target.closest("[data-story-close]") || event.target.closest("[data-story-later]")) {
    if (!active.busy) closeStory(active.preview ? { preview: true } : {});
    return;
  }
  const choiceBtn = event.target.closest("[data-story-choice]");
  if (choiceBtn) {
    if (active.busy) return;
    const choiceId = choiceBtn.dataset.storyChoice || "";
    if (active.preview) previewStoryChoose(choiceId);
    else chooseStoryChoice(choiceId);
    return;
  }
  if (event.target.closest("[data-story-continue]")) {
    if (!active.busy) closeStory(active.preview ? { preview: true } : {});
    return;
  }
  if (event.target.closest("[data-story-dismiss]")) {
    if (!active.busy && !active.preview) dismissActiveStory();
  }
}

async function chooseStoryChoice(choiceId) {
  const active = state.storyActive;
  if (!active || active.preview || active.busy) return;
  const storyId = active.story && active.story.id;
  if (!storyId || !choiceId) return;
  active.busy = true;
  setStoryBusy(true);
  try {
    const res = await api(`/stories/${encodeURIComponent(storyId)}/choose`, {
      method: "POST", body: { choice_id: choiceId },
    });
    if (state.storyActive !== active) return;
    applyStoryResult(active, res);
    active.busy = false;
    renderStoryActive();
  } catch (e) {
    if (state.storyActive !== active) return;
    active.busy = false;
    setStoryBusy(false);
    const code = e && e.status;
    if (code === 404 || code === 409) {
      toast(friendly(e), "error");
      closeStory({});
    } else {
      toast(friendly(e), "error");
    }
  }
}

function previewStoryChoose(choiceId) {
  const active = state.storyActive;
  if (!active || !active.preview) return;
  const choice = (active.step.choices || []).find((item) => item.id === choiceId);
  if (!choice) return;
  const nextId = choice.next_step_id || STORY_END;
  if (nextId === STORY_END) {
    active.completed = true;
    active.rewards = active.previewRewards || {};
    active.newBadge = true;
    renderStoryActive();
    return;
  }
  const next = (active.steps || []).find((step) => step.id === nextId);
  if (!next) { toast("That branch is not part of this draft", "error"); return; }
  active.step = next;
  active.visited.push(next.id);
  if (!(next.choices || []).length) {
    active.completed = true;
    active.rewards = active.previewRewards || {};
    active.newBadge = true;
  }
  renderStoryActive();
}

async function dismissActiveStory() {
  const active = state.storyActive;
  if (!active || active.preview || active.busy) return;
  const storyId = active.story && active.story.id;
  if (!storyId) return;
  if (!confirm("Don't show this story again? It will not appear for you on future logins.")) return;
  active.busy = true;
  setStoryBusy(true);
  try {
    await api(`/stories/${encodeURIComponent(storyId)}/dismiss`, { method: "POST", body: {} });
    if (state.storyActive !== active) return;
    active.busy = false;
    toast("Story hidden");
    closeStory({ dismiss: false });
  } catch (e) {
    if (state.storyActive !== active) return;
    active.busy = false;
    setStoryBusy(false);
    const code = e && e.status;
    if (code === 404 || code === 409) closeStory({});
    else toast(friendly(e), "error");
  }
}

function closeStory(opts = {}) {
  const active = state.storyActive;
  if (!active) return;
  state.storyActive = null;
  if (active.keyHandler) document.removeEventListener("keydown", active.keyHandler);
  const root = $("storyRoot");
  if (root) {
    root.hidden = true;
    if (root.shadowRoot) root.shadowRoot.innerHTML = "";
  }
  if (!state.cutsceneActive) document.body.classList.remove("cutscene-open");
  if (!opts.skipNext) pumpExperiences();
}

function stopStory(id) {
  if (!id) return;
  state.storyQueue = state.storyQueue.filter((payload) =>
    !(payload && payload.story && payload.story.id === id));
  state.storyIds.delete(id);
  const active = state.storyActive;
  if (active && !active.preview && active.story && active.story.id === id) {
    active.busy = false;
    closeStory({ dismiss: false });
  }
}

/* ---------------- admin panel ---------------- */

const ADMIN_TAB_PERMISSIONS = {
  users: "users",
  ips: "users",
  servers: "servers",
  bots: "servers",
  messages: "messages",
  devices: "devices",
  roles: "__superadmin__",
  audit: "audit",
  backup: "backup",
  broadcast: "broadcast",
  cutscenes: "broadcast",
  stories: "broadcast",
  events: "events",
  community: "community",
  dev: "__developer__",
};

function canUseAdminTab(tab) {
  const needed = ADMIN_TAB_PERMISSIONS[tab];
  if (!needed) return true; // dashboard
  if (needed === "__superadmin__") return state.superadmin;
  if (needed === "__developer__") return state.dev;
  return state.superadmin || state.permissions.includes(needed);
}

function applyAdminTabVisibility() {
  document.querySelectorAll("#adminTabs .tab").forEach((b) => {
    const tab = b.dataset.tab;
    if (!tab) return;
    const visible = tab === "dash" ? state.admin : canUseAdminTab(tab);
    b.classList.toggle("hidden", !visible);
  });
  if (state.adminTab && state.adminTab !== "dash" && !canUseAdminTab(state.adminTab)) {
    state.adminTab = "dash";
  }
}

function openAdmin() {
  applyAdminTabVisibility();
  $("adminPanel").classList.remove("hidden");
  loadAdminTab(state.adminTab || "dash");
}

function loadAdminTab(tab) {
  if (tab !== "dash" && !canUseAdminTab(tab)) tab = "dash";
  state.adminTab = tab;
  document.querySelectorAll("#adminTabs .tab").forEach((b) =>
    b.classList.toggle("active", b.dataset.tab === tab));
  if (tab === "dash") return adminDash();
  if (tab === "users") return adminUsers("");
  if (tab === "ips") return adminIps("");
  if (tab === "servers") return adminServers();
  if (tab === "bots") return adminBotsTab();
  if (tab === "messages") return adminMessages("");
  if (tab === "devices") return adminDevices();
  if (tab === "roles") return adminRoles();
  if (tab === "community") return window.ChatAppCommunity?.admin();
  if (tab === "audit") return adminAudit();
  if (tab === "backup") return adminBackupTab();
  if (tab === "broadcast") return adminBroadcastForm();
  if (tab === "cutscenes") return adminCutscenes();
  if (tab === "stories") return adminStories();
  if (tab === "events") return adminEvents();
  if (tab === "dev") return adminDev();
}

function adminLoading() {
  $("adminBody").innerHTML = '<div class="muted small" style="padding:12px">Loading…</div>';
}
function adminFail(e) {
  $("adminBody").innerHTML = `<div class="error">${esc(friendly(e))}</div>`;
}

async function adminDash() {
  adminLoading();
  try {
    const s = await api("/admin/stats");
    if (state.adminTab !== "dash") return;
    const items = [
      ["users", "Users"], ["online", "Online now"], ["deactivated", "Deactivated"],
      ["servers", "Servers"], ["public_servers", "Public rooms"], ["channels", "Channels"],
      ["messages", "Messages"], ["dms", "Direct messages"], ["devices", "Remembered devices"],
    ];
    $("adminBody").innerHTML = '<div class="stat-grid">' + items.map(([k, l]) =>
      `<div class="stat"><div class="num">${s[k] ?? 0}</div><div class="lbl">${l}</div></div>`).join("") + "</div>";
  } catch (e) { if (state.adminTab === "dash") adminFail(e); }
}

async function adminUsers(q) {
  state.adminUserDetail = "";
  adminLoading();
  try {
    const r = await api("/admin/users" + (q ? "?q=" + encodeURIComponent(q) : ""));
    const rows = (r.users || []).map((u) => `<tr>
      <td><b>${esc(u.username)}</b>${u.superadmin ? ' <span class="pill accent">admin</span>' : ""}
        ${(u.roles || []).map((role) => `<span class="pill" style="border-color:${esc(role.color || "#00e0ff")}">${esc(role.name)}</span>`).join("")}
        <div class="muted tiny">${esc(u.email)}</div></td>
      <td>${u.deactivated ? '<span class="pill danger">deactivated</span>' : '<span class="pill ok">active</span>'}
        ${u.email_2fa_enabled ? '<span class="pill">email 2FA</span>' : ""}
        ${u.totp_enabled ? '<span class="pill">TOTP</span>' : ""}</td>
      <td>${u.servers} servers<br>${u.messages} messages</td>
      <td class="muted tiny">joined ${fmtDate(u.created_at)}<br>last seen ${fmtDate(u.last_seen)}</td>
      <td><div class="actions">
        <button class="mini" data-action="user-detail" data-id="${u.id}" data-name="${encodeURIComponent(u.username)}">Details</button>
        ${state.superadmin && !u.deactivated && !u.is_bot
          ? `<button class="mini" data-action="user-login-code" data-id="${u.id}" data-name="${encodeURIComponent(u.username)}">Login code</button>`
          : ""}
        <button class="mini" data-action="user-revoke-sessions" data-id="${u.id}" data-name="${encodeURIComponent(u.username)}">Revoke sessions</button>
        ${u.deactivated
          ? `<button class="mini" data-action="user-reactivate" data-id="${u.id}" data-name="${encodeURIComponent(u.username)}">Reactivate</button>`
          : (u.superadmin ? "" : `<button class="mini" data-action="user-deactivate" data-id="${u.id}" data-name="${encodeURIComponent(u.username)}">Deactivate</button>`)}
        ${u.superadmin ? "" : `<button class="mini danger" data-action="user-delete" data-id="${u.id}" data-name="${encodeURIComponent(u.username)}">Delete</button>`}
      </div></td></tr>`).join("");
    $("adminBody").innerHTML =
      `<div style="margin-bottom:10px;display:flex;gap:8px">
         <input class="admin-search" id="adminUserSearch" placeholder="Search username or email…" value="${esc(q)}">
         <button class="mini" id="adminUserSearchBtn">Search</button></div>
       <table class="table"><thead><tr><th>User</th><th>State</th><th>Stats</th><th>Timeline</th><th>Actions</th></tr></thead>
       <tbody>${rows || '<tr><td colspan="5" class="muted">No users.</td></tr>'}</tbody></table>`;
    const inp = $("adminUserSearch");
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") adminUsers(inp.value.trim()); });
    $("adminUserSearchBtn").onclick = () => adminUsers(inp.value.trim());
  } catch (e) { adminFail(e); }
}

async function adminIps(q) {
  adminLoading();
  try {
    const r = await api("/admin/users" + (q ? "?q=" + encodeURIComponent(q) : ""));
    const rows = (r.users || []).map((u) => `<tr>
      <td data-label="Username"><span class="ip-user"><b>${esc(u.username)}</b>${u.superadmin ? ' <span class="pill accent">admin</span>' : ""}</span></td>
      <td data-label="IPv4" class="mono"><span>${esc(u.ipv4 || "—")}</span></td>
      <td data-label="IPv6" class="mono"><span>${esc(u.ipv6 || "—")}</span></td>
      <td data-label="Last IP seen" class="muted tiny"><span>${u.ip_last_seen ? fmtDate(u.ip_last_seen) : "—"}</span></td>
      <td data-label="Source" class="muted tiny"><span>${u.ip_source === "client" ? '<span class="pill">client-reported</span>' : u.ip_source === "server" ? '<span class="pill">server</span>' : "—"}</span></td>
      <td data-label="Status"><span class="ip-status"><span class="pill ${(u.presence || u.status) === "online" ? "ok" : ""}">${esc(u.presence || u.status || "offline")}</span>
        <span class="muted tiny">seen ${fmtDate(u.last_seen)}</span></span></td>
    </tr>`).join("");
    $("adminBody").innerHTML =
      `<div style="margin-bottom:10px;display:flex;gap:8px;flex-wrap:wrap">
         <input class="admin-search" id="adminIpSearch" placeholder="Search username or email…" value="${esc(q)}">
         <button class="mini" id="adminIpSearchBtn">Search</button>
         <button class="mini" id="adminIpRefresh">Refresh</button></div>
       <p class="muted tiny" style="margin:0 0 10px">Addresses are recorded when a user signs in or opens the app. Raw tunnels such as srv.us hide the real client address from the server, so the web client also reports its public IP; those rows are marked <b>client-reported</b>. — means not seen yet.</p>
       <table class="table ip-table"><thead><tr><th>Username</th><th>IPv4</th><th>IPv6</th><th>Last IP seen</th><th>Source</th><th>Status</th></tr></thead>
       <tbody>${rows || '<tr><td colspan="6" class="muted">No users.</td></tr>'}</tbody></table>`;
    const inp = $("adminIpSearch");
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") adminIps(inp.value.trim()); });
    $("adminIpSearchBtn").onclick = () => adminIps(inp.value.trim());
    $("adminIpRefresh").onclick = () => adminIps(inp.value.trim());
  } catch (e) { adminFail(e); }
}

async function adminUserDetail(userId) {
  state.adminUserDetail = userId;
  adminLoading();
  try {
    const d = await api(`/admin/users/${userId}/detail`);
    const u = d.user;
    const canLoginCode = state.superadmin && !u.deactivated && !u.is_bot;
    $("adminBody").innerHTML = `
      <div class="actions" style="margin-bottom:10px"><button class="mini" id="detailBack">← Back to users</button>
        <button class="mini" data-action="user-revoke-sessions" data-id="${u.id}" data-name="${encodeURIComponent(u.username)}">Revoke sessions</button>
        ${canLoginCode ? `<button class="mini" data-action="user-login-code" data-id="${u.id}" data-name="${encodeURIComponent(u.username)}">Generate login code</button>` : ""}
      </div>
      <div class="stat-grid">
        <div class="stat"><div class="num">${d.message_count}</div><div class="lbl">Messages sent</div></div>
        <div class="stat"><div class="num">${d.dm_count}</div><div class="lbl">DM conversations</div></div>
        <div class="stat"><div class="num">${d.servers.length}</div><div class="lbl">Servers</div></div>
        <div class="stat"><div class="num">${d.devices.length}</div><div class="lbl">Remembered devices</div></div>
      </div>
      <div class="profile-meta" style="margin:12px 0">
        <span><b>${esc(u.username)}</b> ${u.deactivated ? '<span class="pill danger">deactivated</span>' : '<span class="pill ok">active</span>'}${u.superadmin ? ' <span class="pill accent">admin</span>' : ""}</span>
        <span>${esc(u.email)}</span>
        <span>Joined ${fmtDate(u.created_at)} · last seen ${fmtDate(u.last_seen)}</span>
        <span>IPv4: <span class="mono">${esc(u.ipv4 || "—")}</span> · IPv6: <span class="mono">${esc(u.ipv6 || "—")}</span> · IP last seen ${u.ip_last_seen ? fmtDate(u.ip_last_seen) : "—"}${u.ip_source ? ` · <span class="pill">${esc(u.ip_source)}-reported</span>` : ""}</span>
        <span>Presence: ${esc(u.presence || u.status)} · chosen status: ${esc(u.status)}${u.custom_status ? " · " + esc(u.custom_status) : ""}${u.totp_enabled ? ' · <span class="pill">TOTP</span>' : ""}${u.email_2fa_enabled ? ' · <span class="pill">email 2FA</span>' : ""}</span>
        <span>Global roles: ${(u.roles || []).map((r) => `<span class="pill" style="border-color:${esc(r.color || "#00e0ff")}">${esc(r.name)}</span>`).join("") || '<span class="muted">none</span>'}</span>
        <span>Admin permissions: ${(u.permissions || []).map((p) => `<span class="pill">${esc(p)}</span>`).join("") || '<span class="muted">none</span>'}</span>
      </div>
      <div class="side-section">Servers</div>
      <table class="table"><thead><tr><th>Server</th><th>Role</th></tr></thead><tbody>
        ${(d.servers || []).map((s) => `<tr><td>${esc(s.name)}${s.is_public ? ' <span class="pill accent">public</span>' : ""}</td><td>${esc(s.role)}</td></tr>`).join("") || '<tr><td colspan="2" class="muted">None.</td></tr>'}
      </tbody></table>
      <div class="side-section">Remembered devices</div>
      <table class="table"><thead><tr><th>Device</th><th>Added</th><th>Expires</th></tr></thead><tbody>
        ${(d.devices || []).map((dv) => `<tr><td>${esc(dv.name || "unnamed")}</td><td class="muted tiny">${fmtDate(dv.created_at)}</td><td class="muted tiny">${fmtDate(dv.expires_at)}</td></tr>`).join("") || '<tr><td colspan="3" class="muted">None.</td></tr>'}
      </tbody></table>`;
    $("detailBack").onclick = () => adminUsers("");
  } catch (e) { adminFail(e); }
}

function showAdminCodeModal(r) {
  $("adminCodeFor").textContent = "Sign in as @" + (r.username || "");
  $("adminCodeValue").textContent = r.code || "";
  $("adminCodeExpiry").textContent =
    "Expires " + fmtDate(r.expires_at) + " (" + (r.expires_minutes || 15) + " min). Works once.";
  $("adminCodeModal").classList.remove("hidden");
}

async function copyAdminCode() {
  const text = $("adminCodeValue").textContent || "";
  if (!text) return;
  try {
    await navigator.clipboard.writeText(text);
    toast("Login code copied");
  } catch {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.style.position = "fixed";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    try {
      document.execCommand("copy");
      toast("Login code copied");
    } catch {
      toast("Could not copy - select the code manually", "error");
    }
    ta.remove();
  }
}

async function adminServers() {
  adminLoading();
  try {
    const r = await api("/admin/servers");
    const rows = (r.servers || []).map((s) => {
      const canBots = state.superadmin || (state.me && s.owner_id === state.me.id);
      return `<tr>
      <td><b>${esc(s.name)}</b>${s.is_public ? ' <span class="pill accent">public</span>' : ""}
        <div class="muted tiny">${esc(s.description || "")}</div></td>
      <td>${esc(s.owner)}</td>
      <td>${s.members} members<br>${s.channels} channels<br>${s.messages} messages</td>
      <td class="muted tiny">${esc(s.invite_code || "")}<br>${fmtDate(s.created_at)}</td>
      <td><div class="actions">
        ${canBots ? `<button class="mini" data-action="server-bots" data-id="${s.id}" data-name="${encodeURIComponent(s.name)}">Bots</button>` : ""}
        <button class="mini" data-action="server-members" data-id="${s.id}" data-name="${encodeURIComponent(s.name)}">Members</button>
        <button class="mini" data-action="server-rename" data-id="${s.id}" data-name="${encodeURIComponent(s.name)}">Rename</button>
        <button class="mini danger" data-action="server-delete" data-id="${s.id}" data-name="${encodeURIComponent(s.name)}" data-public="${s.is_public ? "1" : "0"}">Delete</button>
      </div></td></tr>`;
    }).join("");
    $("adminBody").innerHTML =
      `<table class="table"><thead><tr><th>Server</th><th>Owner</th><th>Content</th><th>Invite / created</th><th>Actions</th></tr></thead>
       <tbody>${rows || '<tr><td colspan="5" class="muted">No servers.</td></tr>'}</tbody></table>`;
  } catch (e) { adminFail(e); }
}

async function adminBotsTab() {
  adminLoading();
  try {
    const r = await api("/admin/servers");
    const servers = (r.servers || []).filter(
      (s) => state.superadmin || (state.me && s.owner_id === state.me.id));
    const rows = servers.map((s) => `<tr>
      <td><b>${esc(s.name)}</b>${s.is_public ? ' <span class="pill accent">public</span>' : ""}
        <div class="muted tiny">${esc(s.description || "")}</div></td>
      <td>${s.members} members<br>${s.channels} channels<br>${s.messages} messages</td>
      <td><div class="actions">
        <button class="mini" data-action="server-bots" data-id="${s.id}" data-name="${encodeURIComponent(s.name)}">Manage bots</button>
      </div></td></tr>`).join("");
    $("adminBody").innerHTML = `
      <h3 style="margin:4px 0">Bots</h3>
      <p class="muted small" style="margin:0 0 10px">Choose a server to create, edit, enable, or delete its bots.</p>
      <table class="table"><thead><tr><th>Server</th><th>Content</th><th></th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3" class="muted">No servers you can manage.</td></tr>'}</tbody></table>`;
  } catch (e) { adminFail(e); }
}

function botDraft(bot) {
  return bot ? { ...bot } : {
    id: "",
    name: "",
    description: "",
    source: BOT_TEMPLATE,
    enabled: true,
    color: "#00e0ff",
    default_channel_id: "",
  };
}

async function adminBots(serverId, name) {
  if (name) state.adminServerName = name;
  state.adminServerId = serverId;
  state.adminEditingBot = "";
  state.adminBotDraft = null;
  adminLoading();
  try {
    const [b, c] = await Promise.all([
      api(`/servers/${serverId}/bots`),
      api(`/servers/${serverId}/channels`),
    ]);
    if (state.adminServerId !== serverId) return;
    state.adminBots = b.bots || [];
    state.adminBotChannels = (c.channels || []).filter((ch) => ch.type === 0);
    renderAdminBots();
  } catch (e) { adminFail(e); }
}

function renderAdminBots() {
  const editing = state.adminEditingBot;
  const top = `<div class="actions" style="margin-bottom:10px">
    <button class="mini" data-action="bot-back">← Back to servers</button>
    ${editing ? "" : '<button class="mini bot-new" data-action="bot-new">+ New bot</button>'}
  </div>`;
  if (editing) {
    $("adminBody").innerHTML = top + renderBotEditor();
    return;
  }
  const rows = state.adminBots.map((bot) => `<div class="bot-admin-row">
    <div class="bot-admin-head">
      <div>
        <b style="color:${esc(bot.color || "#00e0ff")}">${esc(bot.name)}</b>
        <span class="pill ${bot.enabled ? "ok" : "danger"}">${bot.enabled ? "enabled" : "disabled"}</span>
        ${bot.default_channel_name ? `<span class="pill">#${esc(bot.default_channel_name)}</span>` : ""}
      </div>
      <div class="actions">
        <button class="mini" data-action="bot-edit" data-id="${bot.id}">Edit</button>
        <button class="mini" data-action="bot-logs" data-id="${bot.id}" data-name="${encodeURIComponent(bot.name)}">Logs</button>
        <button class="mini" data-action="bot-toggle" data-id="${bot.id}" data-enabled="${bot.enabled ? "1" : "0"}">${bot.enabled ? "Disable" : "Enable"}</button>
        <button class="mini danger" data-action="bot-delete" data-id="${bot.id}" data-name="${encodeURIComponent(bot.name)}">Delete</button>
      </div>
    </div>
    <div class="muted tiny" style="margin-top:5px">${esc(bot.description || "No description")} · ${bot.trigger_count || 0} runs · created ${fmtDate(bot.created_at)}</div>
    ${bot.last_error ? `<div class="bot-error">Last error: ${esc(bot.last_error)}</div>` : ""}
  </div>`).join("");
  $("adminBody").innerHTML = top + `
    <h3 style="margin:4px 0">${esc(state.adminServerName || "Server")} — bots</h3>
    <p class="muted small" style="margin:0 0 10px">Bots respond to messages in this server. Create one with “+ New bot”, paste Python code, then save.</p>
    <div class="bot-admin-list">${rows || '<div class="muted small" style="padding:14px">No bots yet. Click “+ New bot” to create the first one.</div>'}</div>`;
}

async function adminBotLogs(botId, name) {
  state.adminBotLogBot = botId;
  state.adminBotLogName = name || "";
  adminLoading();
  try {
    const r = await api(`/servers/${state.adminServerId}/bots/${botId}/logs?limit=100`);
    if (state.adminBotLogBot !== botId) return;
    state.adminBotLogs = r.logs || [];
    renderAdminBotLogs();
  } catch (e) { adminFail(e); }
}

function renderAdminBotLogs() {
  const logs = state.adminBotLogs || [];
  const rows = logs.map((log) => {
    const matched = (log.matched || []).map((m) => `<span class="pill">${esc(m)}</span>`).join(" ");
    const actions = (log.actions || []).map((a) => `<span class="bot-log-action${a.blocked ? " blocked" : ""}">${esc(a.summary || a.type || "action")}</span>`).join("");
    return `<div class="bot-log-row ${log.status === "error" ? "error" : ""}">
      <div class="bot-log-head">
        <span class="pill ${log.status === "error" ? "danger" : "ok"}">${esc(log.status || "ok")}</span>
        <b>${esc(log.trigger_username || "unknown")}</b>
        <span class="muted tiny">${fmtDate(log.created_at)}</span>
        <span class="muted tiny">${log.duration_ms || 0}ms</span>
        ${(log.channel_name || log.channel_id) ? `<span class="muted tiny">#${esc(log.channel_name || log.channel_id)}</span>` : ""}
      </div>
      <div class="bot-log-trigger">${esc(log.content || "(no message text)")}</div>
      ${matched ? `<div class="bot-log-matched muted tiny">Matched: ${matched}</div>` : ""}
      <div class="bot-log-actions">${actions || '<span class="muted tiny">No actions</span>'}</div>
      ${log.errors ? `<div class="bot-error">${esc(log.errors)}</div>` : ""}
    </div>`;
  }).join("");
  $("adminBody").innerHTML = `
    <div class="actions" style="margin-bottom:10px">
      <button class="mini" data-action="bot-logs-back">← Back to bots</button>
      <button class="mini" data-action="bot-logs-refresh">Refresh</button>
      <button class="mini danger" data-action="bot-logs-clear">Clear logs</button>
    </div>
    <h3 style="margin:4px 0">${esc(state.adminBotLogName || "Bot")} — run logs</h3>
    <p class="muted small" style="margin:0 0 10px">The most recent runs are kept. Dry-run tests do not appear here.</p>
    <div class="bot-log-list">${rows || '<div class="muted small" style="padding:14px">No runs logged yet. Send a message that matches a trigger, or try the test console.</div>'}</div>`;
}

async function adminBotClearLogs() {
  if (!state.adminBotLogBot) return;
  if (!confirm("Clear all recorded run logs for this bot?")) return;
  try {
    await api(`/servers/${state.adminServerId}/bots/${state.adminBotLogBot}/logs`, { method: "DELETE" });
    toast("Bot logs cleared");
    await adminBotLogs(state.adminBotLogBot, state.adminBotLogName);
  } catch (e) { toast(friendly(e), "error"); }
}

function renderBotEditor() {
  const d = state.adminBotDraft || botDraft();
  const isNew = state.adminEditingBot === "new";
  const chanOpts = state.adminBotChannels.map((ch) =>
    `<option value="${ch.id}" ${ch.id === d.default_channel_id ? "selected" : ""}>#${esc(ch.name)}</option>`).join("");
  const missingChan = d.default_channel_id &&
    !state.adminBotChannels.some((ch) => ch.id === d.default_channel_id);
  const templateOpts = Object.entries(BOT_TEMPLATES).map(([key, tpl]) =>
    `<option value="${esc(key)}">${esc(tpl.label)}</option>`).join("");
  return `<div class="bot-editor">
    <h3 style="margin:4px 0">${isNew ? "New bot" : "Edit " + esc(d.name || "bot")}</h3>
    <div class="bot-editor-grid">
      <label>Name<input id="adminBotName" maxlength="64" value="${esc(d.name || "")}" placeholder="Helper"></label>
      <label>Color<input id="adminBotColor" type="color" value="${esc(d.color || "#00e0ff")}"></label>
      <label>Description<input id="adminBotDesc" maxlength="255" value="${esc(d.description || "")}" placeholder="What this bot does"></label>
      <label>Default channel<select id="adminBotChannel">
        <option value="">Same channel as trigger</option>
        ${missingChan ? `<option value="${esc(d.default_channel_id)}" selected>#${esc(d.default_channel_name || d.default_channel_id)}</option>` : ""}
        ${chanOpts}
      </select></label>
      <label>Template<select id="adminBotTemplate">${templateOpts}</select></label>
      <label class="bot-enabled"><input type="checkbox" id="adminBotEnabled" ${d.enabled !== false ? "checked" : ""}> Enabled</label>
    </div>
    <label class="bot-source-label">Python source
      <textarea id="adminBotSource" class="bot-source" spellcheck="false">${esc(d.source == null ? BOT_TEMPLATE : d.source)}</textarea>
    </label>
    <div class="bot-test-console">
      <div class="bot-test-head"><b>Test console</b><span class="muted tiny">Dry run — nothing is posted and no moderation action is applied.</span></div>
      <div class="bot-test-row">
        <input id="adminBotTestInput" maxlength="4000" value="hello" placeholder="Try a message, e.g. hello">
        <button class="mini bot-test-btn" data-action="bot-test">Run test</button>
      </div>
      <div id="adminBotTestResult" class="bot-test-result muted small">Run a message through this bot to see which triggers match and what it would do.</div>
    </div>
    <div id="adminBotStatus" class="bot-status">Use “Validate code” before saving if you want to check syntax.</div>
    <div class="actions">
      <button class="mini bot-save" data-action="bot-save">${isNew ? "Create bot" : "Save changes"}</button>
      <button class="mini" data-action="bot-validate">Validate code</button>
      <button class="mini" data-action="bot-template">Load template</button>
      <button class="mini" data-action="bot-cancel">Cancel</button>
    </div>
  </div>`;
}

function adminBotPayload() {
  return {
    name: $("adminBotName").value.trim(),
    description: $("adminBotDesc").value.trim(),
    color: $("adminBotColor").value || "#00e0ff",
    default_channel_id: $("adminBotChannel").value,
    enabled: $("adminBotEnabled").checked,
    source: $("adminBotSource").value,
  };
}

function adminBotStatus(text, kind) {
  const box = $("adminBotStatus");
  if (!box) return;
  box.className = "bot-status" + (kind ? " " + kind : "");
  box.textContent = text;
}

async function adminBotValidate() {
  adminBotStatus("Validating…");
  try {
    const r = await api(`/servers/${state.adminServerId}/bots/validate`, {
      method: "POST", body: { source: $("adminBotSource").value },
    });
    adminBotStatus(r.ok ? "Code is valid." : (r.error || "Code is not valid."), r.ok ? "ok" : "error");
  } catch (e) {
    adminBotStatus(friendly(e), "error");
  }
}

function adminBotLoadTemplate() {
  const select = $("adminBotTemplate");
  const source = $("adminBotSource");
  if (!select || !source) return;
  const tpl = BOT_TEMPLATES[select.value];
  if (!tpl) return;
  if (source.value.trim() && !confirm("Replace the current Python source with this template?")) return;
  source.value = tpl.source;
  adminBotStatus("Loaded template: " + tpl.label, "ok");
}

function renderBotTestResult(r) {
  const box = $("adminBotTestResult");
  if (!box) return;
  box.className = "bot-test-result";
  const matched = (r.matched || []).map((m) => `<span class="pill accent">${esc(m)}</span>`).join(" ");
  const actions = (r.actions || []).map((a) => `<div class="bot-test-action${a.blocked ? " blocked" : ""}">
    <span class="bot-test-type">${esc(a.type || "action")}</span>
    <span>${esc(a.summary || "")}</span>
  </div>`).join("");
  const errors = (r.errors || []).map((e) => `<div class="bot-error">${esc(e)}</div>`).join("");
  box.innerHTML = `
    <div class="bot-test-meta">
      ${r.ok ? '<span class="pill ok">ran</span>' : '<span class="pill danger">error</span>'}
      <span class="muted tiny">${r.duration_ms || 0}ms${r.channel_name ? " · #" + esc(r.channel_name) : ""}</span>
    </div>
    <div class="muted tiny" style="margin:5px 0">${matched ? "Matched: " + matched : "No trigger matched this message."}</div>
    ${actions || '<div class="muted small">No actions were produced.</div>'}
    ${errors}`;
}

async function adminBotTest() {
  const box = $("adminBotTestResult");
  const source = $("adminBotSource");
  const input = $("adminBotTestInput");
  if (!box || !source) return;
  const message = (input ? input.value : "").trim() || "hello";
  box.className = "bot-test-result";
  box.innerHTML = '<div class="muted small">Running in a restricted subprocess…</div>';
  try {
    const editing = state.adminEditingBot;
    const r = await api(`/servers/${state.adminServerId}/bots/test`, {
      method: "POST",
      body: {
        source: source.value,
        message,
        bot_id: editing && editing !== "new" ? editing : "",
      },
    });
    renderBotTestResult(r);
  } catch (e) {
    box.innerHTML = `<div class="bot-error">${esc(friendly(e))}</div>`;
  }
}

async function adminBotSave() {
  const body = adminBotPayload();
  if (body.name.length < 2) {
    adminBotStatus("Bot name must be at least 2 characters.", "error");
    return;
  }
  const editing = state.adminEditingBot;
  adminBotStatus("Saving…");
  try {
    if (editing === "new") {
      await api(`/servers/${state.adminServerId}/bots`, { method: "POST", body });
    } else {
      await api(`/servers/${state.adminServerId}/bots/${editing}`, { method: "PATCH", body });
    }
    toast(editing === "new" ? "Bot created" : "Bot saved");
    await adminBots(state.adminServerId, state.adminServerName);
  } catch (e) {
    adminBotStatus(friendly(e), "error");
    toast(friendly(e), "error");
  }
}

async function adminServerMembers(serverId, name) {
  if (name) state.adminServerName = name;
  adminLoading();
  try {
    const [m, b] = await Promise.all([
      api(`/admin/servers/${serverId}/members`),
      api(`/admin/servers/${serverId}/bans`),
    ]);
    const rows = (m.members || []).map((mm) => `<tr>
      <td><b>${esc(mm.username)}</b> ${mm.role === "owner" ? '<span class="pill accent">owner</span>' : mm.role === "admin" ? '<span class="pill">admin</span>' : ""}
        ${mm.muted_until ? `<span class="pill danger" title="${esc(mm.mute_reason || "")}">muted</span>` : ""}</td>
      <td class="muted tiny"><span class="dot ${mm.status === "online" ? "online" : ""}"></span> ${esc(mm.status)}
        ${mm.muted_until ? `<div>until ${esc(fmtDate(mm.muted_until))}</div>` : ""}</td>
      <td><div class="actions">
        ${mm.role === "owner" ? "" : `
          ${mm.muted_until
            ? `<button class="mini" data-action="srv-unmute" data-server="${serverId}" data-id="${mm.user_id}" data-name="${encodeURIComponent(mm.username)}">Unmute</button>`
            : `<button class="mini" data-action="srv-mute" data-server="${serverId}" data-id="${mm.user_id}" data-name="${encodeURIComponent(mm.username)}">Mute</button>`}
          <button class="mini" data-action="srv-kick" data-server="${serverId}" data-id="${mm.user_id}" data-name="${encodeURIComponent(mm.username)}">Kick</button>
          <button class="mini danger" data-action="srv-ban" data-server="${serverId}" data-id="${mm.user_id}" data-name="${encodeURIComponent(mm.username)}">Ban</button>`}
      </div></td></tr>`).join("");
    const bans = (b.bans || []).map((bb) => `<tr><td>${esc(bb.username)}</td>
      <td class="muted tiny">${fmtDate(bb.created_at)}</td>
      <td><button class="mini" data-action="srv-unban" data-server="${serverId}" data-id="${bb.user_id}" data-name="${encodeURIComponent(bb.username)}">Unban</button></td></tr>`).join("");
    $("adminBody").innerHTML = `
      <div class="actions" style="margin-bottom:10px"><button class="mini" id="srvMembersBack">← Back to servers</button></div>
      <h3 style="margin:4px 0">${esc(state.adminServerName || "Server")} — members</h3>
      <table class="table"><thead><tr><th>Member</th><th>Status</th><th></th></tr></thead>
      <tbody>${rows || '<tr><td colspan="3" class="muted">No members.</td></tr>'}</tbody></table>
      ${bans ? `<div class="side-section">Banned (${(b.bans || []).length})</div>
      <table class="table"><thead><tr><th>User</th><th>Banned</th><th></th></tr></thead><tbody>${bans}</tbody></table>` : ""}`;
    $("srvMembersBack").onclick = () => adminServers();
  } catch (e) { adminFail(e); }
}

async function adminMessages(q) {
  adminLoading();
  try {
    const r = await api("/admin/messages" + (q ? "?q=" + encodeURIComponent(q) : ""));
    const rows = (r.messages || []).map((m) => `<tr>
      <td><b>${esc(m.author_name)}</b><div class="muted tiny">${esc(m.place)}</div></td>
      <td>${esc(m.content)}</td>
      <td class="muted tiny">${fmtDate(m.created_at)}</td>
      <td><div class="actions"><button class="mini danger" data-action="msg-delete" data-id="${m.id}">Delete</button></div></td>
    </tr>`).join("");
    $("adminBody").innerHTML =
      `<div style="margin-bottom:10px;display:flex;gap:8px">
         <input class="admin-search" id="adminMsgSearch" placeholder="Search every message…" value="${esc(q)}">
         <button class="mini" id="adminMsgSearchBtn">Search</button></div>
       <table class="table"><thead><tr><th>Author</th><th>Message</th><th>Sent</th><th></th></tr></thead>
       <tbody>${rows || '<tr><td colspan="4" class="muted">No messages found.</td></tr>'}</tbody></table>`;
    const inp = $("adminMsgSearch");
    inp.addEventListener("keydown", (e) => { if (e.key === "Enter") adminMessages(inp.value.trim()); });
    $("adminMsgSearchBtn").onclick = () => adminMessages(inp.value.trim());
  } catch (e) { adminFail(e); }
}

async function adminDevices() {
  adminLoading();
  try {
    const r = await api("/admin/devices");
    const rows = (r.devices || []).map((d) => `<tr>
      <td><b>${esc(d.username)}</b></td>
      <td>${esc(d.name || "unnamed device")}</td>
      <td class="muted tiny">added ${fmtDate(d.created_at)}<br>expires ${fmtDate(d.expires_at)}<br>last used ${fmtDate(d.last_used_at)}</td>
      <td><div class="actions"><button class="mini danger" data-action="dev-revoke" data-id="${d.id}">Revoke</button></div></td>
    </tr>`).join("");
    $("adminBody").innerHTML =
      `<table class="table"><thead><tr><th>User</th><th>Device</th><th>Timeline</th><th></th></tr></thead>
       <tbody>${rows || '<tr><td colspan="4" class="muted">No remembered devices.</td></tr>'}</tbody></table>`;
  } catch (e) { adminFail(e); }
}

async function adminRoles() {
  adminLoading();
  try {
    const [data, usersData] = await Promise.all([
      api("/admin/roles"),
      api("/admin/users"),
    ]);
    if (state.adminTab !== "roles") return;
    const roles = data.roles || [];
    const users = usersData.users || [];
    const perms = data.permissions || state.rolePermissions || {};
    const edit = state.adminEditRole
      ? roles.find((role) => role.id === state.adminEditRole)
      : null;
    if (state.adminEditRole && !edit) state.adminEditRole = null;

    const permChecks = Object.entries(perms).map(([key, label]) => `
      <label class="event-check"><input type="checkbox" class="rolePerm" value="${esc(key)}"
        ${edit && (edit.permissions || []).includes(key) ? "checked" : ""}> ${esc(label)}</label>`).join("");

    const roleCards = roles.map((role) => {
      const assigned = (role.users || []).map((u) => `
        <span class="pill" style="border-color:${esc(role.color || "#00e0ff")}">
          ${esc(u.username)}
          <button class="link" data-action="role-revoke" data-role="${role.id}"
            data-user="${u.id}" data-name="${encodeURIComponent(u.username)}"
            title="Revoke this role">✕</button>
        </span>`).join("") || '<span class="muted tiny">Not assigned to anyone</span>';
      const permPills = (role.permissions || []).map((key) =>
        `<span class="pill">${esc(perms[key] || key)}</span>`).join("")
        || '<span class="muted tiny">No Admin panel permissions (cosmetic role)</span>';
      const assignedIds = new Set((role.users || []).map((u) => u.id));
      const available = users.filter((u) => !assignedIds.has(u.id));
      const options = available.map((u) =>
        `<option value="${u.id}">${esc(u.username)}</option>`).join("");
      return `<div class="dev-card" style="margin-bottom:12px">
        <div class="row-between">
          <h3 style="margin:0"><span class="dot" style="background:${esc(role.color || "#00e0ff")}"></span> ${esc(role.name)}</h3>
          <div class="actions">
            <button class="mini" data-action="role-edit" data-id="${role.id}">Edit</button>
            <button class="mini danger" data-action="role-delete" data-id="${role.id}"
              data-name="${encodeURIComponent(role.name)}">Delete</button>
          </div>
        </div>
        <div style="margin:8px 0">${permPills}</div>
        <div class="muted tiny">Assigned (${role.user_count || 0})</div>
        <div style="margin:6px 0;display:flex;gap:6px;flex-wrap:wrap">${assigned}</div>
        <div style="display:flex;gap:8px;margin-top:8px">
          <select class="mini" data-role-grant="${role.id}" style="flex:1">
            ${options || '<option value="">Everyone already has this role</option>'}
          </select>
          <button class="mini" data-action="role-grant" data-id="${role.id}"
            ${options ? "" : "disabled"}>Grant role</button>
        </div>
      </div>`;
    }).join("");

    $("adminBody").innerHTML = `
      <div class="dev-grid">
        <div class="dev-card">
          <h3>${edit ? "Edit role" : "Create a role"}</h3>
          <div class="form-col">
            <label>Role name <input id="roleName" value="${esc(edit ? edit.name : "")}" placeholder="e.g. Moderator"></label>
            <label>Color <input id="roleColor" type="color" value="${esc(edit ? edit.color : "#00e0ff")}"></label>
            <div class="side-section" style="margin:4px 0">Admin panel permissions</div>
            ${permChecks}
            <div class="actions">
              <button class="primary" id="roleSave">${edit ? "Save role" : "Create role"}</button>
              ${edit ? '<button class="mini" id="roleCancel">Cancel</button>' : ""}
            </div>
          </div>
        </div>
        <div class="dev-card">
          <h3>Roles (${roles.length})</h3>
          <p class="muted small" style="margin:0">Grant a role to give someone access to specific Admin panel sections. Roles do not make someone a global server owner; configured superadmins always have every permission. Role badges next to names in chat use each role's color and are now visible to all clients.</p>
        </div>
      </div>
      <div style="margin-top:12px">${roleCards || '<div class="muted small">No roles yet. Create one on the left.</div>'}</div>`;

    $("roleSave").onclick = async () => {
      const name = $("roleName").value.trim();
      const color = $("roleColor").value;
      const permissions = [...document.querySelectorAll(".rolePerm:checked")].map((x) => x.value);
      if (name.length < 2) return toast("Role name must be at least 2 characters", "error");
      try {
        if (state.adminEditRole) {
          await api(`/admin/roles/${state.adminEditRole}`, {
            method: "PATCH", body: { name, color, permissions },
          });
        } else {
          await api("/admin/roles", {
            method: "POST", body: { name, color, permissions },
          });
        }
        state.adminEditRole = null;
        toast("Role saved");
        adminRoles();
      } catch (e) { toast(friendly(e), "error"); }
    };
    const cancel = $("roleCancel");
    if (cancel) cancel.onclick = () => { state.adminEditRole = null; adminRoles(); };
  } catch (e) {
    if (state.adminTab === "roles") adminFail(e);
  }
}

async function adminAudit() {
  adminLoading();
  try {
    const r = await api("/admin/audit");
    const rows = (r.actions || []).map((a) => `<tr>
      <td class="muted tiny">${fmtDate(a.created_at)}</td>
      <td><b>${esc(a.admin)}</b></td>
      <td><span class="pill accent">${esc(a.action)}</span></td>
      <td>${esc(a.target || "")}</td>
      <td class="muted tiny">${esc(a.detail || "")}</td></tr>`).join("");
    $("adminBody").innerHTML =
      `<table class="table"><thead><tr><th>When</th><th>Admin</th><th>Action</th><th>Target</th><th>Detail</th></tr></thead>
       <tbody>${rows || '<tr><td colspan="5" class="muted">No admin actions logged yet.</td></tr>'}</tbody></table>`;
  } catch (e) { adminFail(e); }
}

function adminBackupTab() {
  $("adminBody").innerHTML = `<div class="backup-box">
    <p class="muted small" style="margin:0">Download a snapshot of the whole database (chat.db) plus every uploaded file as a ZIP.
    The server keeps running — the copy is made with SQLite's online backup API.</p>
    <div><button class="primary" id="backupBtn">Download backup (.zip)</button></div>
    <div id="backupNote" class="muted tiny"></div></div>`;
  $("backupBtn").onclick = downloadBackup;
}

async function downloadBackup() {
  const btn = $("backupBtn");
  const note = $("backupNote");
  if (btn) btn.disabled = true;
  if (note) note.textContent = "Preparing backup…";
  try {
    const hdr = state.access ? { Authorization: "Bearer " + state.access } : {};
    let res = await fetch(API + "/admin/backup", { headers: hdr });
    if (res.status === 401 && state.refresh && await tryRefresh()) {
      res = await fetch(API + "/admin/backup", { headers: { Authorization: "Bearer " + state.access } });
    }
    if (!res.ok) throw new Error("HTTP " + res.status);
    const blob = await res.blob();
    const cd = res.headers.get("content-disposition") || "";
    const m = /filename="?([^";]+)"?/.exec(cd);
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = m ? m[1] : "chatapp-backup.zip";
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
    if (note) note.textContent = "Downloaded (" + Math.max(1, Math.round(blob.size / 1024)) + " KB).";
  } catch (e) {
    if (note) note.textContent = "Backup failed: " + friendly(e);
  } finally {
    if (btn) btn.disabled = false;
  }
}

function adminBroadcastForm() {
  $("adminBody").innerHTML =
    `<div class="bcast-form">
       <p class="muted small" style="margin:0">Sends a notification to every account (live to anyone online).</p>
       <input id="bcastTitle" placeholder="Title, e.g. 'Server maintenance at 20:00'">
       <textarea id="bcastBody" placeholder="Message body (optional)"></textarea>
       <div><button class="primary" id="bcastSend">Send to everyone</button></div>
     </div>`;
  $("bcastSend").onclick = async () => {
    const title = $("bcastTitle").value.trim();
    const body = $("bcastBody").value.trim();
    if (!title) { toast("Title is required", "error"); return; }
    if (!confirm("Send this notification to every account?")) return;
    $("bcastSend").disabled = true;
    try {
      const r = await api("/admin/broadcast", { method: "POST", body: { title, body } });
      toast("Broadcast sent to " + r.sent + " accounts");
      $("bcastTitle").value = ""; $("bcastBody").value = "";
    } catch (e) { toast(friendly(e), "error"); }
    finally { $("bcastSend").disabled = false; }
  };
}

/* ---------------- admin: cutscenes tab ---------------- */

function cutsceneDefaultDraft() {
  const t = (state.cutsceneTemplates || [])[0];
  return {
    template_id: t ? t.id : "",
    template_name: t ? t.name : "Custom",
    title: "",
    message: "",
    html: t ? t.html : CUTSCENE_FALLBACK_HTML,
    css: t ? t.css : "",
    audience: "all",
    user_ids: [],
    duration_seconds: 0,
    dismissible: true,
  };
}

function cutsceneDraftFromDom() {
  const d = state.cutsceneDraft;
  if (!d) return null;
  const val = (id) => { const el = $(id); return el ? el.value : ""; };
  if ($("csTitle")) d.title = val("csTitle");
  if ($("csMessage")) d.message = val("csMessage");
  if ($("csAudience")) d.audience = val("csAudience") || "all";
  if ($("csDuration")) {
    const n = parseInt(val("csDuration"), 10);
    d.duration_seconds = Math.max(0, Math.min(3600, Number.isFinite(n) ? n : 0));
  }
  if ($("csDismissible")) d.dismissible = !!$("csDismissible").checked;
  if ($("csHtml")) d.html = val("csHtml");
  if ($("csCss")) d.css = val("csCss");
  if ($("csTemplate")) {
    const tid = val("csTemplate");
    if (tid) d.template_id = tid;
    const t = (state.cutsceneTemplates || []).find((x) => x.id === d.template_id);
    d.template_name = t ? t.name : "Custom";
  }
  if (d.audience === "users") {
    d.user_ids = Array.from(
      document.querySelectorAll("#csUserList input[type=checkbox]:checked")
    ).map((el) => el.value);
  } else {
    d.user_ids = [];
  }
  return d;
}

function cutsceneDraftPayload() {
  const d = state.cutsceneDraft || cutsceneDefaultDraft();
  return {
    id: "",
    title: d.title || "",
    message: d.message || "",
    html: d.html || "",
    css: d.css || "",
    duration_seconds: Number(d.duration_seconds) || 0,
    dismissible: d.dismissible !== false,
  };
}

function switchCutsceneTemplate(templateId) {
  cutsceneDraftFromDom();
  const d = state.cutsceneDraft;
  if (!d) return;
  const t = (state.cutsceneTemplates || []).find((x) => x.id === templateId);
  d.template_id = templateId || "";
  if (t) {
    d.template_name = t.name;
    d.html = t.html || "";
    d.css = t.css || "";
    if (!(d.title || "").trim()) d.title = t.name === "Welcome" ? "Welcome to ChatApp" : t.name;
  } else {
    d.template_name = "Custom";
  }
  renderCutsceneAdmin();
}

async function adminCutscenes() {
  adminLoading();
  try {
    const r = await api("/admin/cutscenes");
    if (state.adminTab !== "cutscenes") return;
    state.cutsceneTemplates = r.templates || [];
    state.cutsceneScenes = r.scenes || [];
    state.cutsceneUsers = r.users || [];
    if (!state.cutsceneDraft) state.cutsceneDraft = cutsceneDefaultDraft();
    const d = state.cutsceneDraft;
    if (!state.cutsceneTemplates.some((t) => t.id === d.template_id)) {
      const t = state.cutsceneTemplates[0];
      d.template_id = t ? t.id : "";
      d.template_name = t ? t.name : "Custom";
      d.html = t ? t.html : CUTSCENE_FALLBACK_HTML;
      d.css = t ? t.css : "";
    }
    renderCutsceneAdmin();
  } catch (e) { if (state.adminTab === "cutscenes") adminFail(e); }
}

function renderCutsceneAdmin() {
  const d = state.cutsceneDraft || cutsceneDefaultDraft();
  const q = state.cutsceneUserFilter || "";
  const tplOptions = (state.cutsceneTemplates || []).map((t) =>
    `<option value="${esc(t.id)}" ${t.id === d.template_id ? "selected" : ""}>${esc(t.name)}${t.builtin ? "" : " (custom)"}</option>`
  ).join("");
  const tplRows = (state.cutsceneTemplates || []).map((t) => `
    <div class="cs-template-item">
      <div class="cs-template-copy">
        <b>${esc(t.name)}</b>
        <span class="pill ${t.builtin ? "accent" : ""}">${t.builtin ? "built-in" : "custom"}</span>
        <div class="muted tiny">${esc(t.description || "No description")}</div>
      </div>
      <div class="actions">
        <button class="mini" data-action="cs-template-use" data-id="${esc(t.id)}">Use</button>
        <button class="mini" data-action="cs-template-duplicate" data-id="${esc(t.id)}">Duplicate</button>
        ${t.builtin ? "" : `
          <button class="mini" data-action="cs-template-edit" data-id="${esc(t.id)}">Edit</button>
          <button class="mini danger" data-action="cs-template-delete" data-id="${esc(t.id)}" data-name="${encodeURIComponent(t.name)}">Delete</button>`}
      </div>
    </div>`).join("");
  const userRows = (state.cutsceneUsers || []).map((u) => {
    const checked = (d.user_ids || []).includes(u.id) ? "checked" : "";
    return `<label class="cs-user-pick" data-cs-user-search="${esc((u.username || "").toLowerCase())}">
      <input type="checkbox" value="${esc(u.id)}" ${checked}>
      <span>${esc(u.username)}</span>
    </label>`;
  }).join("") || '<div class="muted tiny">No active accounts.</div>';

  const ct = state.cutsceneTemplateDraft;
  const editor = ct ? `
    <div class="cs-template-editor">
      <h4>${ct.id ? "Edit custom template" : "New custom template"}</h4>
      <label>Name
        <input id="ctName" type="text" maxlength="64" value="${esc(ct.name || "")}" placeholder="e.g. Spooky launch">
      </label>
      <label>Description
        <input id="ctDescription" type="text" maxlength="255" value="${esc(ct.description || "")}" placeholder="What is this template for?">
      </label>
      <label>HTML <span class="muted tiny">placeholders: {{title}}, {{message}}, {{username}}, {{time}}</span>
        <textarea id="ctHtml" class="cs-code" spellcheck="false">${esc(ct.html || "")}</textarea>
      </label>
      <label>Custom CSS
        <textarea id="ctCss" class="cs-code" spellcheck="false">${esc(ct.css || "")}</textarea>
      </label>
      <div class="actions">
        <button class="primary" id="ctSave">Save template</button>
        <button class="mini" id="ctCancel">Cancel</button>
      </div>
    </div>` : "";

  const sceneRows = (state.cutsceneScenes || []).map((s) => {
    const isActive = s.status === "active";
    const status = isActive
      ? '<span class="pill ok">active</span>'
      : s.status === "stopped"
        ? '<span class="pill danger">stopped</span>'
        : '<span class="pill">expired</span>';
    const audience = s.audience === "users"
      ? `${s.target_count} selected ${s.target_count === 1 ? "person" : "people"}`
      : "Everyone";
    const duration = s.duration_seconds ? formatCutsceneTime(s.duration_seconds) : "until closed";
    return `<tr>
      <td><b>${esc(s.title)}</b>
        <div class="muted tiny">${esc(s.template_name || "Custom")} · ${esc(audience)}</div></td>
      <td>${status}${s.dismissible ? "" : ' <span class="pill">locked</span>'}</td>
      <td>${s.seen_count}/${s.target_count} seen
        <div class="muted tiny">${s.dismissed_count} dismissed</div></td>
      <td>${esc(duration)}</td>
      <td class="muted tiny">${esc(fmtDate(s.sent_at || s.created_at))}</td>
      <td><div class="actions">
        <button class="mini" data-action="cs-scene-preview" data-id="${esc(s.id)}">Preview</button>
        ${isActive ? `<button class="mini" data-action="cs-scene-stop" data-id="${esc(s.id)}">Stop</button>` : ""}
        <button class="mini danger" data-action="cs-scene-delete" data-id="${esc(s.id)}" data-name="${encodeURIComponent(s.title || "")}">Delete</button>
      </div></td>
    </tr>`;
  }).join("") || '<tr><td colspan="6" class="muted">No cutscenes sent yet.</td></tr>';

  $("adminBody").innerHTML = `
    <div class="cutscene-admin">
      <div class="event-grid">
        <div class="event-card">
          <h3>🎬 Send a cutscene</h3>
          <p class="muted small" style="margin:0">A full-screen moment styled with CSS. Send it to everyone or
            just a few people; offline users see it on their next login.</p>
          <label>Template
            <select id="csTemplate">${tplOptions}</select>
          </label>
          <label>Title
            <input id="csTitle" type="text" maxlength="160" value="${esc(d.title || "")}" placeholder="e.g. ChatApp 2.0 is live">
          </label>
          <label>Message
            <textarea id="csMessage" placeholder="Write the message people will see…">${esc(d.message || "")}</textarea>
          </label>
          <label>Audience
            <select id="csAudience">
              <option value="all" ${d.audience !== "users" ? "selected" : ""}>Everyone</option>
              <option value="users" ${d.audience === "users" ? "selected" : ""}>Specific people</option>
            </select>
          </label>
          <div id="csUsersBox" class="cs-users-box ${d.audience === "users" ? "" : "hidden"}">
            <input id="csUserSearch" type="text" placeholder="Filter people…" value="${esc(q)}">
            <div id="csUserList" class="cs-user-list">${userRows}</div>
            <div class="muted tiny">Only checked people can see this cutscene.</div>
          </div>
          <div class="cs-field-row">
            <label>Duration (seconds, 0 = until closed)
              <input id="csDuration" type="number" min="0" max="3600" value="${Number(d.duration_seconds) || 0}">
            </label>
            <label class="event-check cs-check-inline">
              <input type="checkbox" id="csDismissible" ${d.dismissible !== false ? "checked" : ""}>
              Allow people to close it
            </label>
          </div>
          <details class="cs-advanced">
            <summary>Advanced HTML &amp; CSS</summary>
            <label>HTML <span class="muted tiny">placeholders: {{title}}, {{message}}, {{username}}, {{time}}</span>
              <textarea id="csHtml" class="cs-code" spellcheck="false">${esc(d.html || "")}</textarea>
            </label>
            <label>Custom CSS
              <textarea id="csCss" class="cs-code" spellcheck="false">${esc(d.css || "")}</textarea>
            </label>
          </details>
          <div class="actions">
            <button class="primary" id="csPreview">Preview</button>
            <button class="primary" id="csSend">Send cutscene</button>
          </div>
        </div>

        <div class="event-card">
          <h3>🧩 Templates</h3>
          <p class="muted small" style="margin:0">Built-ins are ready to use. Duplicate one or add a new template
            with your own HTML and custom CSS.</p>
          <div class="cs-template-list">${tplRows}</div>
          <div class="actions">
            <button class="mini" id="csNewTemplate">+ New custom template</button>
          </div>
          ${editor}
          <div class="muted tiny">In CSS, style <code>.cutscene-stage</code>, <code>.cutscene-card</code>,
            <code>.cutscene-title</code>, <code>.cutscene-body</code>, <code>.cutscene-btn</code> and any classes in your HTML.
            Custom CSS is isolated inside the overlay.</div>
        </div>
      </div>

      <div class="event-card cs-sent-card">
        <div class="row-between">
          <h3>📤 Sent cutscenes</h3>
          <button class="mini" id="csRefresh">Refresh views</button>
        </div>
        <table class="table cs-sent-table">
          <thead><tr><th>Cutscene</th><th>Status</th><th>Views</th><th>Auto-close</th><th>Sent</th><th>Actions</th></tr></thead>
          <tbody>${sceneRows}</tbody>
        </table>
      </div>
    </div>`;

  $("csTemplate").onchange = () => switchCutsceneTemplate($("csTemplate").value);
  $("csAudience").onchange = () => {
    cutsceneDraftFromDom();
    state.cutsceneDraft.audience = $("csAudience").value === "users" ? "users" : "all";
    $("csUsersBox").classList.toggle("hidden", state.cutsceneDraft.audience !== "users");
  };
  $("csUserSearch").oninput = () => {
    state.cutsceneUserFilter = $("csUserSearch").value || "";
    const needle = state.cutsceneUserFilter.trim().toLowerCase();
    document.querySelectorAll("#csUserList .cs-user-pick").forEach((el) => {
      el.classList.toggle("hidden", !!needle && !(el.dataset.csUserSearch || "").includes(needle));
    });
  };
  $("csPreview").onclick = () => {
    cutsceneDraftFromDom();
    const p = cutsceneDraftPayload();
    if (!String(p.title || "").trim()) { toast("Title is required", "error"); return; }
    previewCutscene(p);
  };
  $("csSend").onclick = async () => {
    cutsceneDraftFromDom();
    const draft = state.cutsceneDraft;
    const title = String(draft.title || "").trim();
    if (!title) { toast("Title is required", "error"); return; }
    if (draft.audience === "users" && !draft.user_ids.length) {
      toast("Pick at least one person", "error"); return;
    }
    const label = draft.audience === "users"
      ? `${draft.user_ids.length} selected ${draft.user_ids.length === 1 ? "person" : "people"}`
      : "everyone";
    if (!confirm(`Send this cutscene to ${label}?`)) return;
    $("csSend").disabled = true;
    try {
      const r = await api("/admin/cutscenes", {
        method: "POST",
        body: {
          template_id: draft.template_id || "",
          title,
          message: draft.message || "",
          html: draft.html || "",
          css: draft.css || "",
          audience: draft.audience,
          user_ids: draft.user_ids,
          duration_seconds: Number(draft.duration_seconds) || 0,
          dismissible: draft.dismissible !== false,
        },
      });
      toast(`Cutscene sent to ${r.sent || 0} accounts (${r.online || 0} online now)`);
      state.cutsceneDraft = cutsceneDefaultDraft();
      state.cutsceneUserFilter = "";
      await adminCutscenes();
    } catch (e) { toast(friendly(e), "error"); }
    finally { const b = $("csSend"); if (b) b.disabled = false; }
  };
  $("csRefresh").onclick = () => adminCutscenes();
  $("csNewTemplate").onclick = () => {
    cutsceneDraftFromDom();
    state.cutsceneTemplateDraft = {
      id: "", name: "", description: "",
      html: CUTSCENE_FALLBACK_HTML, css: "",
    };
    renderCutsceneAdmin();
  };
  if ($("ctCancel")) {
    $("ctCancel").onclick = () => {
      cutsceneDraftFromDom();
      state.cutsceneTemplateDraft = null;
      renderCutsceneAdmin();
    };
  }
  if ($("ctSave")) {
    $("ctSave").onclick = async () => {
      cutsceneDraftFromDom();
      const draft = state.cutsceneTemplateDraft;
      if (!draft) return;
      draft.name = $("ctName").value.trim();
      draft.description = $("ctDescription").value;
      draft.html = $("ctHtml").value;
      draft.css = $("ctCss").value;
      if (!draft.name) { toast("Template name is required", "error"); return; }
      $("ctSave").disabled = true;
      try {
        const body = {
          name: draft.name, description: draft.description,
          html: draft.html, css: draft.css,
        };
        if (draft.id) {
          await api(`/admin/cutscenes/templates/${encodeURIComponent(draft.id)}`, { method: "PATCH", body });
          toast("Template updated");
        } else {
          await api("/admin/cutscenes/templates", { method: "POST", body });
          toast("Template created");
        }
        state.cutsceneTemplateDraft = null;
        await adminCutscenes();
      } catch (e) { toast(friendly(e), "error"); }
      finally { const b = $("ctSave"); if (b) b.disabled = false; }
    };
  }
}

/* ---------------- admin: interactive stories tab ---------------- */

function storyDisplayTitle(story) {
  return (story && story.title || "").trim() || "Untitled story";
}

function storyDraftFromStory(story) {
  const defaultHtml = state.storyDefaultHtml || STORY_FALLBACK_HTML;
  const steps = (story.steps || []).map((step, index) => ({
    id: step.id,
    name: step.name || `Step ${index + 1}`,
    title: step.title || "",
    message: step.message || "",
    html: step.html || defaultHtml,
    css: step.css || "",
    template_id: step.template_id || "",
    template_name: step.template_name || "Custom",
    choices: (step.choices || []).map((choice) => ({
      id: choice.id || storyGenChoiceId(),
      label: choice.label || "",
      next_step_id: choice.next_step_id || STORY_END,
    })),
  }));
  const targets = Array.isArray(story.target_user_ids) ? story.target_user_ids
    : (Array.isArray(story.user_ids) ? story.user_ids : []);
  return {
    id: story.id || "",
    title: story.title || "",
    description: story.description || "",
    audience: story.audience === "users" ? "users" : "all",
    user_ids: [...targets],
    reward_badge_id: story.reward_badge_id || "",
    reward_text: story.reward_text || "",
    reward_link_label: story.reward_link_label || "",
    reward_link_url: story.reward_link_url || "",
    steps,
  };
}

function storyNewStep(index) {
  return {
    id: storyGenId(),
    name: `Step ${index || 1}`,
    title: "",
    message: "",
    html: state.storyDefaultHtml || STORY_FALLBACK_HTML,
    css: "",
    template_id: "",
    template_name: "Custom",
    choices: [],
  };
}

function storyNewDraft() {
  const step = storyNewStep(1);
  return {
    id: "", title: "", description: "", audience: "all", user_ids: [],
    reward_badge_id: "", reward_text: "", reward_link_label: "", reward_link_url: "",
    steps: [step],
  };
}

function storyDraftFromDom() {
  const draft = state.storyDraft;
  if (!draft || !$("stTitle")) return;
  draft.title = $("stTitle").value;
  draft.description = $("stDescription") ? $("stDescription").value : "";
  draft.audience = $("stAudience") && $("stAudience").value === "users" ? "users" : "all";
  draft.user_ids = Array.from(document.querySelectorAll('#stUserList input[name="stUser"]:checked'))
    .map((el) => el.value);
  if ($("stRewardBadge")) draft.reward_badge_id = $("stRewardBadge").value || "";
  if ($("stRewardText")) draft.reward_text = $("stRewardText").value;
  if ($("stRewardLinkLabel")) draft.reward_link_label = $("stRewardLinkLabel").value;
  if ($("stRewardLinkUrl")) draft.reward_link_url = $("stRewardLinkUrl").value;
  const step = (draft.steps || []).find((item) => item.id === state.storyStepId);
  if (step && $("stStepName")) {
    step.name = $("stStepName").value;
    step.title = $("stStepTitle") ? $("stStepTitle").value : "";
    step.message = $("stStepMessage") ? $("stStepMessage").value : "";
    step.html = $("stStepHtml") ? $("stStepHtml").value : "";
    step.css = $("stStepCss") ? $("stStepCss").value : "";
    const rows = Array.from(document.querySelectorAll("#storyChoiceList .story-choice-row"));
    step.choices = rows.map((row) => ({
      id: row.dataset.choiceId || storyGenChoiceId(),
      label: row.querySelector(".story-choice-label") ? row.querySelector(".story-choice-label").value : "",
      next_step_id: row.querySelector(".story-choice-next") ? row.querySelector(".story-choice-next").value : STORY_END,
    })).map((choice) => ({ ...choice, next_step_id: choice.next_step_id || STORY_END }));
  }
}

function storySaveBody(draft) {
  return {
    story_id: draft.id || "",
    title: draft.title || "",
    description: draft.description || "",
    audience: draft.audience === "users" ? "users" : "all",
    user_ids: draft.audience === "users" ? (draft.user_ids || []) : [],
    reward_badge_id: draft.reward_badge_id || "",
    reward_text: draft.reward_text || "",
    reward_link_label: draft.reward_link_label || "",
    reward_link_url: draft.reward_link_url || "",
    steps: (draft.steps || []).map((step) => ({
      id: step.id,
      name: step.name || "",
      title: step.title || "",
      message: step.message || "",
      html: step.html || "",
      css: step.css || "",
      template_id: step.template_id || "",
      template_name: step.template_name || "",
      choices: (step.choices || []).map((choice) => ({
        id: choice.id || "",
        label: String(choice.label || "").trim(),
        next_step_id: choice.next_step_id || STORY_END,
      })),
    })),
  };
}

function storyValidateDraftForSave(draft) {
  if (!Array.isArray(draft.steps) || !draft.steps.length) {
    throw new Error("Add at least one story step");
  }
  draft.steps.forEach((step, stepIndex) => {
    const name = (step.name || "").trim() || `Step ${stepIndex + 1}`;
    (step.choices || []).forEach((choice, choiceIndex) => {
      if (!String(choice.label || "").trim()) {
        throw new Error(`Choice ${choiceIndex + 1} on ${name} needs a label`);
      }
    });
  });
}

function storyPreviewPayload(draft, startStepId) {
  if (!draft || !draft.steps || !draft.steps.length) return null;
  const defaultHtml = state.storyDefaultHtml || STORY_FALLBACK_HTML;
  const steps = draft.steps.map((step, index) => ({
    id: step.id,
    name: step.name || `Step ${index + 1}`,
    title: step.title || "",
    message: step.message || "",
    html: step.html || defaultHtml,
    css: step.css || "",
    template_name: step.template_name || "Custom",
    choices: (step.choices || []).map((choice) => ({
      id: choice.id,
      label: String(choice.label || "").trim(),
      next_step_id: choice.next_step_id || STORY_END,
    })),
  }));
  const start = steps.find((step) => step.id === startStepId) || steps[0];
  const badge = (state.storyBadges || []).find((item) => item.id === draft.reward_badge_id) || null;
  return {
    preview: true,
    story: { id: "", title: draft.title || "Untitled story", description: draft.description || "" },
    steps,
    start_step_id: start.id,
    step: start,
    rewards: {
      badge: badge ? {
        id: badge.id, name: badge.name, description: badge.description || "",
        color: badge.color || "#00e0ff", rarity: badge.rarity || "common",
      } : null,
      text: draft.reward_text || "",
      link_label: draft.reward_link_label || "",
      link_url: draft.reward_link_url || "",
    },
  };
}

function previewStoryDraft(startStepId) {
  const payload = storyPreviewPayload(state.storyDraft, startStepId);
  if (!payload) { toast("Add a story step before previewing", "error"); return; }
  previewStory(payload);
}

async function openStoryDraft(storyId) {
  const r = await api(`/admin/stories/${encodeURIComponent(storyId)}`);
  state.storyDraft = storyDraftFromStory(r.story);
  state.storyEditingId = r.story.id;
  state.storyStepId = state.storyDraft.steps[0] ? state.storyDraft.steps[0].id : "";
  state.storyDraftDirty = false;
  renderStoryBuilder();
}

function storyDraftForCopy(story) {
  const source = storyDraftFromStory(story);
  const map = {};
  source.steps.forEach((step) => { map[step.id] = storyGenId(); });
  const activeIds = new Set((state.storyUsers || []).map((user) => user.id));
  const badgeKnown = (state.storyBadges || []).some((badge) => badge.id === source.reward_badge_id);
  return {
    title: ((source.title || "Untitled story") + " (copy)").slice(0, 160),
    description: source.description,
    audience: source.audience,
    user_ids: (source.user_ids || []).filter((uid) => activeIds.has(uid)),
    reward_badge_id: badgeKnown ? source.reward_badge_id : "",
    reward_text: source.reward_text,
    reward_link_label: source.reward_link_label,
    reward_link_url: source.reward_link_url,
    steps: source.steps.map((step) => ({
      ...step,
      id: map[step.id],
      choices: (step.choices || []).map((choice) => ({
        id: storyGenChoiceId(),
        label: choice.label,
        next_step_id: choice.next_step_id === STORY_END ? STORY_END : (map[choice.next_step_id] || STORY_END),
      })),
    })),
  };
}

async function duplicateStory(storyId) {
  const r = await api(`/admin/stories/${encodeURIComponent(storyId)}`);
  const copy = storyDraftForCopy(r.story);
  const res = await api("/admin/stories", {
    method: "POST",
    body: { story_id: "", ...copy },
  });
  state.storyDraft = storyDraftFromStory(res.story);
  state.storyEditingId = res.story.id;
  state.storyStepId = state.storyDraft.steps[0] ? state.storyDraft.steps[0].id : "";
  state.storyDraftDirty = false;
  toast("Duplicated as a new draft");
  renderStoryBuilder();
}

async function previewSavedStory(storyId) {
  const r = await api(`/admin/stories/${encodeURIComponent(storyId)}`);
  const draft = storyDraftFromStory(r.story);
  if (!draft.steps.length) { toast("This story has no steps to preview", "error"); return; }
  const payload = storyPreviewPayload(draft, draft.steps[0].id);
  if (payload) previewStory(payload);
}

async function saveStoryDraft(opts = {}) {
  const draft = state.storyDraft;
  if (!draft) return null;
  if (state.storySaving && !opts.skipLock) throw new Error("A save is already in progress");
  const ownsLock = !opts.skipLock;
  if (ownsLock) state.storySaving = true;
  try {
    storyDraftFromDom();
    storyValidateDraftForSave(draft);
    const r = await api("/admin/stories", { method: "POST", body: storySaveBody(draft) });
    const saved = r.story;
    state.storyDraft = storyDraftFromStory(saved);
    state.storyEditingId = saved.id;
    if (!state.storyDraft.steps.some((step) => step.id === state.storyStepId)) {
      state.storyStepId = state.storyDraft.steps[0] ? state.storyDraft.steps[0].id : "";
    }
    state.storyDraftDirty = false;
    if (!opts.silent) toast("Draft saved");
    return saved;
  } finally {
    if (ownsLock) state.storySaving = false;
  }
}

async function publishStoryDraft() {
  if (state.storySaving) return;
  state.storySaving = true;
  try {
    const saved = await saveStoryDraft({ silent: true, skipLock: true });
    const r = await api(`/admin/stories/${encodeURIComponent(saved.id)}/publish`, {
      method: "POST", body: {},
    });
    toast(`Story published to ${r.sent || 0} accounts (${r.online || 0} online now)`);
    state.storyEditingId = "";
    state.storyDraft = null;
    state.storyStepId = "";
    state.storyDraftDirty = false;
    await adminStories();
  } catch (e) {
    if (state.adminTab === "stories" && state.storyDraft) renderStoryBuilder();
    throw e;
  } finally {
    state.storySaving = false;
  }
}

async function showStoryAnalytics(storyId) {
  const r = await api(`/admin/stories/${encodeURIComponent(storyId)}/analytics`);
  state.storyAnalytics = r;
  renderStoryList();
  requestAnimationFrame(() => {
    const card = document.querySelector(".story-analytics-card");
    if (card && card.scrollIntoView) card.scrollIntoView({ block: "nearest" });
  });
}

async function adminStories() {
  adminLoading();
  try {
    const r = await api("/admin/stories");
    if (state.adminTab !== "stories") return;
    state.storyTemplates = r.templates || [];
    state.storyUsers = r.users || [];
    state.storyBadges = r.badges || [];
    state.storyDefaultHtml = r.default_html || STORY_FALLBACK_HTML;
    state.storyLimits = r.limits || { steps: 30, choices: 4 };
    state.adminStories = r.stories || [];
    if (state.storyEditingId) {
      if (state.storyDraft && state.storyDraft.id === state.storyEditingId) {
        renderStoryBuilder();
        return;
      }
      const detail = await api(`/admin/stories/${encodeURIComponent(state.storyEditingId)}`);
      if (state.adminTab !== "stories") return;
      state.storyDraft = storyDraftFromStory(detail.story);
      if (!state.storyDraft.steps.some((step) => step.id === state.storyStepId)) {
        state.storyStepId = state.storyDraft.steps[0] ? state.storyDraft.steps[0].id : "";
      }
      state.storyDraftDirty = false;
      renderStoryBuilder();
      return;
    }
    if (state.storyDraft && !state.storyDraft.id && state.storyDraftDirty) {
      renderStoryBuilder();
      return;
    }
    if (state.storyAnalytics) {
      const stillThere = state.adminStories.some((story) => story.id === state.storyAnalytics.story_id);
      if (stillThere) {
        try {
          state.storyAnalytics = await api(`/admin/stories/${encodeURIComponent(state.storyAnalytics.story_id)}/analytics`);
        } catch { state.storyAnalytics = null; }
      } else {
        state.storyAnalytics = null;
      }
    }
    if (state.adminTab !== "stories") return;
    renderStoryList();
  } catch (e) { if (state.adminTab === "stories") adminFail(e); }
}

function storyStatusPill(status) {
  if (status === "published") return '<span class="pill ok">published</span>';
  if (status === "stopped") return '<span class="pill danger">stopped</span>';
  return '<span class="pill">draft</span>';
}

function storyRateText(rate) {
  const pct = Math.max(0, Math.min(1, Number(rate) || 0)) * 100;
  return (Math.round(pct * 10) / 10) + "%";
}

function renderStoryAnalytics(analytics, title) {
  const counts = analytics.counts || {};
  const rows = (analytics.steps || []).map((step) => {
    const choices = (step.choices || []).map((choice) =>
      `<span class="pill">${esc(choice.label)}: ${Number(choice.count) || 0}</span>`
    ).join(" ");
    return `<tr>
      <td><b>${Number(step.position) + 1}. ${esc(step.name || step.title || "Step")}</b>
        ${step.title ? `<div class="muted tiny">${esc(step.title)}</div>` : ""}</td>
      <td>${Number(step.reached) || 0}</td>
      <td>${Number(step.currently_here) || 0}</td>
      <td>${choices || '<span class="muted tiny">Ending step</span>'}</td>
    </tr>`;
  }).join("") || '<tr><td colspan="4" class="muted">No steps.</td></tr>';
  return `<div class="event-card story-analytics-card">
    <div class="row-between">
      <div><h3>Analytics <span class="muted">&middot; ${esc(title || "Story")}</span></h3>
        <p class="muted small" style="margin:0">A snapshot of progress and branch choices across
          ${Number(analytics.target_count) || 0} eligible ${Number(analytics.target_count) === 1 ? "account" : "accounts"}.</p></div>
      <button type="button" class="mini" data-action="story-analytics-close">Close analytics</button>
    </div>
    <div class="stat-grid story-stat-grid">
      <div class="stat"><div class="num">${Number(counts.started) || 0}</div><div class="lbl">Started</div></div>
      <div class="stat"><div class="num">${Number(counts.in_progress) || 0}</div><div class="lbl">In progress</div></div>
      <div class="stat"><div class="num">${Number(counts.completed) || 0}</div><div class="lbl">Completed</div></div>
      <div class="stat"><div class="num">${storyRateText(analytics.completion_rate)}</div><div class="lbl">Completion rate</div></div>
      <div class="stat"><div class="num">${Number(counts.dismissed) || 0}</div><div class="lbl">Dismissed</div></div>
      <div class="stat"><div class="num">${Number(counts.dismissed_before_start) || 0}</div><div class="lbl">Dismissed before start</div></div>
    </div>
    <div class="story-analytics-table-wrap">
      <table class="table story-analytics-table">
        <thead><tr><th>Step</th><th>Reached</th><th>Currently here</th><th>Choice picks</th></tr></thead>
        <tbody>${rows}</tbody>
      </table>
    </div>
  </div>`;
}

function renderStoryList() {
  const stories = state.adminStories || [];
  let analyticsHtml = "";
  if (state.storyAnalytics) {
    const match = stories.find((story) => story.id === state.storyAnalytics.story_id);
    if (match) analyticsHtml = renderStoryAnalytics(state.storyAnalytics, storyDisplayTitle(match));
    else state.storyAnalytics = null;
  }
  const rows = stories.map((story) => {
    const title = storyDisplayTitle(story);
    const encodedTitle = encodeURIComponent(title);
    const status = story.status || "draft";
    const counts = story.counts || {};
    const audience = story.audience === "users"
      ? `${Number(story.target_count) || 0} selected ${Number(story.target_count) === 1 ? "person" : "people"}`
      : "Everyone";
    const actions = [];
    actions.push(`<button type="button" class="mini" data-action="story-preview-row" data-id="${esc(story.id)}">Preview</button>`);
    if (status === "draft") {
      actions.push(`<button type="button" class="mini" data-action="story-edit" data-id="${esc(story.id)}">Edit</button>`);
      actions.push(`<button type="button" class="mini" data-action="story-publish-row" data-id="${esc(story.id)}" data-name="${encodedTitle}">Publish</button>`);
    } else {
      actions.push(`<button type="button" class="mini" data-action="story-analytics" data-id="${esc(story.id)}">Analytics</button>`);
      if (status === "published") {
        actions.push(`<button type="button" class="mini" data-action="story-stop" data-id="${esc(story.id)}" data-name="${encodedTitle}">Stop</button>`);
      }
    }
    actions.push(`<button type="button" class="mini" data-action="story-duplicate" data-id="${esc(story.id)}">Duplicate</button>`);
    actions.push(`<button type="button" class="mini danger" data-action="story-delete" data-id="${esc(story.id)}" data-name="${encodedTitle}">Delete</button>`);
    const description = (story.description || "").trim();
    return `<tr>
      <td><b>${esc(title)}</b>
        ${description ? `<div class="muted tiny story-list-desc">${esc(description)}</div>` : ""}
        <div class="muted tiny">${esc(audience)}</div></td>
      <td>${storyStatusPill(status)}</td>
      <td>${Number(story.step_count) || 0}</td>
      <td>${Number(counts.completed) || 0}/${Number(counts.started) || 0} completed
        <div class="muted tiny">${Number(counts.in_progress) || 0} in progress &middot; ${Number(counts.dismissed) || 0} dismissed</div></td>
      <td class="muted tiny">${esc(fmtDate(story.updated_at || story.created_at))}</td>
      <td><div class="actions story-row-actions">${actions.join("")}</div></td>
    </tr>`;
  }).join("") || '<tr><td colspan="6" class="muted">No stories yet. Create your first branching story moment.</td></tr>';

  $("adminBody").innerHTML = `
    <div class="story-admin">
      <div class="event-card story-intro-card">
        <div class="row-between story-intro-row">
          <div>
            <h3>Interactive Story Moments</h3>
            <p class="muted small" style="margin:0">Build branching full-screen stories with choices, multiple
              endings, badge rewards and live progress analytics. Drafts stay private until you publish.</p>
          </div>
          <div class="actions">
            <button type="button" class="mini" data-action="story-refresh">Refresh</button>
            <button type="button" class="primary" data-action="story-new">+ New story</button>
          </div>
        </div>
      </div>
      ${analyticsHtml}
      <div class="event-card story-library-card">
        <h3>Your stories</h3>
        <div class="story-table-wrap">
          <table class="table story-list-table">
            <thead><tr><th>Story</th><th>Status</th><th>Steps</th><th>Progress</th><th>Updated</th><th>Actions</th></tr></thead>
            <tbody>${rows}</tbody>
          </table>
        </div>
      </div>
    </div>`;
}

function storyUserPickerHtml(draft) {
  const selected = new Set(draft.user_ids || []);
  const filter = state.storyUserFilter || "";
  const rows = (state.storyUsers || []).map((user) => {
    const checked = selected.has(user.id) ? "checked" : "";
    return `<label class="cs-user-pick" data-cs-user-search="${esc((user.username || "").toLowerCase())}">
      <input type="checkbox" name="stUser" value="${esc(user.id)}" ${checked}>
      <span>${esc(user.username)}</span>
    </label>`;
  }).join("") || '<div class="muted tiny">No active accounts.</div>';
  return `<div id="stUsersBox" class="cs-users-box ${draft.audience === "users" ? "" : "hidden"}">
    <input id="stUserSearch" type="text" placeholder="Filter people&hellip;" value="${esc(filter)}">
    <div id="stUserList" class="cs-user-list">${rows}</div>
    <div class="muted tiny">Only checked people can receive this story.</div>
  </div>`;
}

function renderStoryBuilder() {
  const draft = state.storyDraft;
  if (!draft) { renderStoryList(); return; }
  if (!Array.isArray(draft.steps) || !draft.steps.length) draft.steps = [storyNewStep(1)];
  let step = draft.steps.find((item) => item.id === state.storyStepId);
  if (!step) { step = draft.steps[0]; state.storyStepId = step.id; }
  const stepIndex = draft.steps.indexOf(step);
  const limits = state.storyLimits || { steps: 30, choices: 4 };
  const maxSteps = Number(limits.steps) || 30;
  const maxChoices = Number(limits.choices) || 4;
  const templates = state.storyTemplates || [];
  const badges = state.storyBadges || [];

  if (step.template_id && !templates.some((template) => template.id === step.template_id)) {
    step.template_id = "";
    step.template_name = "Custom";
  }
  const templateOptions =
    `<option value="__custom" ${!step.template_id ? "selected" : ""}>Custom HTML &amp; CSS</option>` +
    templates.map((template) =>
      `<option value="${esc(template.id)}" ${step.template_id === template.id ? "selected" : ""}>` +
      `${esc(template.name)}${template.builtin ? "" : " (custom)"}</option>`
    ).join("");
  const badgeKnown = !draft.reward_badge_id || badges.some((badge) => badge.id === draft.reward_badge_id);
  const badgeOptions =
    `<option value="">No badge</option>` +
    badges.map((badge) =>
      `<option value="${esc(badge.id)}" ${draft.reward_badge_id === badge.id ? "selected" : ""}>` +
      `${esc(badge.name)}${badge.active ? "" : " (inactive)"}</option>`
    ).join("") +
    (badgeKnown ? "" : `<option value="${esc(draft.reward_badge_id)}" selected>Missing reward badge</option>`);

  const stepItems = draft.steps.map((item, index) => {
    const active = item.id === step.id;
    const choiceCount = (item.choices || []).filter((choice) => String(choice.label || "").trim()).length;
    const summary = choiceCount
      ? `${choiceCount} ${choiceCount === 1 ? "choice" : "choices"}`
      : "Ending";
    return `<div class="story-step-item${active ? " active" : ""}">
      <button type="button" class="story-step-tab" data-action="story-step-select" data-id="${esc(item.id)}">
        <span class="story-step-num">${index + 1}</span>
        <span class="story-step-copy"><b>${esc(item.name || `Step ${index + 1}`)}</b>
          <small>${summary}${item.title ? " &middot; " + esc(item.title) : ""}</small></span>
      </button>
      <div class="actions story-step-tools">
        <button type="button" class="mini" data-action="story-step-up" data-id="${esc(item.id)}" ${index === 0 ? "disabled" : ""}>Up</button>
        <button type="button" class="mini" data-action="story-step-down" data-id="${esc(item.id)}" ${index === draft.steps.length - 1 ? "disabled" : ""}>Down</button>
        <button type="button" class="mini danger" data-action="story-step-delete" data-id="${esc(item.id)}" ${draft.steps.length <= 1 ? "disabled" : ""}>Del</button>
      </div>
    </div>`;
  }).join("");

  const choices = Array.isArray(step.choices) ? step.choices : [];
  const choiceOptions = (nextId) => {
    const ending = !nextId || nextId === STORY_END;
    return `<option value="${STORY_END}" ${ending ? "selected" : ""}>End story &amp; show reward</option>` +
      draft.steps.map((item, index) =>
        `<option value="${esc(item.id)}" ${nextId === item.id ? "selected" : ""}>` +
        `Step ${index + 1}: ${esc(item.name || "Untitled")}</option>`
      ).join("");
  };
  const choiceRows = choices.map((choice, index) => `<div class="story-choice-row" data-choice-id="${esc(choice.id)}">
    <input class="story-choice-label" type="text" maxlength="80" value="${esc(choice.label || "")}"
      placeholder="Choice ${index + 1} label, e.g. Open the door">
    <select class="story-choice-next">${choiceOptions(choice.next_step_id)}</select>
    <button type="button" class="mini danger" data-action="story-choice-remove" data-id="${esc(choice.id)}">Remove</button>
  </div>`).join("");

  const usersHtml = storyUserPickerHtml(draft);
  const actionButtons = `
    <button type="button" class="primary" data-action="story-save">Save draft</button>
    <button type="button" class="primary" data-action="story-publish">Save &amp; publish</button>
    <button type="button" class="mini" data-action="story-preview-full">Preview story</button>`;

  $("adminBody").innerHTML = `
    <div class="story-admin" id="storyBuilderRoot">
      <div class="event-card story-builder-actions">
        <div class="row-between story-builder-top">
          <div>
            <h3>${draft.id ? "Edit draft story" : "New story draft"}</h3>
            <p class="muted small" style="margin:0">Build each scene, add up to ${maxChoices} choices per step, and connect
              them to other steps or an ending. Only drafts can be edited; duplicate a published story to revise it.</p>
          </div>
          <div class="actions"><button type="button" class="mini" data-action="story-back">Back to stories</button></div>
        </div>
        <div class="actions story-builder-buttons">${actionButtons}</div>
      </div>

      <div class="event-grid story-builder-grid">
        <div class="event-card story-meta-card">
          <h3>Story details</h3>
          <label>Title
            <input id="stTitle" type="text" maxlength="160" value="${esc(draft.title || "")}"
              placeholder="e.g. The Lantern Vault">
          </label>
          <label>Description <span class="muted tiny">shown in the admin list</span>
            <textarea id="stDescription" maxlength="1000" placeholder="A short summary of this story&hellip;">${esc(draft.description || "")}</textarea>
          </label>
          <label>Audience
            <select id="stAudience">
              <option value="all" ${draft.audience !== "users" ? "selected" : ""}>Everyone</option>
              <option value="users" ${draft.audience === "users" ? "selected" : ""}>Specific people</option>
            </select>
          </label>
          ${usersHtml}

          <h4 class="story-section-title">Completion reward</h4>
          <label>Reward badge <span class="muted tiny">optional existing badge</span>
            <select id="stRewardBadge">${badgeOptions}</select>
          </label>
          <label>Reward message <span class="muted tiny">optional</span>
            <input id="stRewardText" type="text" maxlength="255" value="${esc(draft.reward_text || "")}"
              placeholder="e.g. You found the hidden treasure!">
          </label>
          <div class="story-field-row">
            <label>CTA label <span class="muted tiny">optional</span>
              <input id="stRewardLinkLabel" type="text" maxlength="64" value="${esc(draft.reward_link_label || "")}"
                placeholder="e.g. View the update">
            </label>
            <label>CTA URL <span class="muted tiny">http(s)://</span>
              <input id="stRewardLinkUrl" type="text" maxlength="500" value="${esc(draft.reward_link_url || "")}"
                placeholder="https://example.com/reward">
            </label>
          </div>
          <p class="muted tiny" style="margin:0">Badges are granted once per completed story. A CTA label defaults to
            &ldquo;Open link&rdquo; when a URL is set.</p>
        </div>

        <div class="event-card story-steps-card">
          <div class="row-between">
            <div><h3>Steps</h3>
              <p class="muted small" style="margin:0">${draft.steps.length}/${maxSteps} steps. A step with no choices is an ending.</p></div>
            <div class="actions">
              <button type="button" class="mini" data-action="story-step-add" ${draft.steps.length >= maxSteps ? "disabled" : ""}>+ Add step</button>
            </div>
          </div>
          <div class="story-step-list">${stepItems}</div>

          <div class="story-step-editor">
            <div class="row-between story-step-editor-head">
              <h4>Step ${stepIndex + 1}${step.name ? " &middot; " + esc(step.name) : ""}</h4>
              <div class="actions">
                <button type="button" class="mini" data-action="story-step-preview"
                  data-id="${esc(step.id)}">Preview this step</button>
              </div>
            </div>
            <div class="story-field-row">
              <label>Step name <span class="muted tiny">for your builder list</span>
                <input id="stStepName" type="text" maxlength="64" value="${esc(step.name || "")}" placeholder="Opening">
              </label>
              <label>Scene template
                <select id="stStepTemplate">${templateOptions}</select>
              </label>
            </div>
            <label>Scene title
              <input id="stStepTitle" type="text" maxlength="160" value="${esc(step.title || "")}" placeholder="Scene heading">
            </label>
            <label>Message
              <textarea id="stStepMessage" maxlength="8000" placeholder="What the reader sees in this scene&hellip;">${esc(step.message || "")}</textarea>
            </label>
            <details class="cs-advanced story-step-advanced">
              <summary>Scene HTML &amp; custom CSS</summary>
              <label>HTML <span class="muted tiny">placeholders: {{title}}, {{message}}, {{username}}</span>
                <textarea id="stStepHtml" class="cs-code" spellcheck="false">${esc(step.html || "")}</textarea>
              </label>
              <label>Custom CSS <span class="muted tiny">isolated to this full-screen scene</span>
                <textarea id="stStepCss" class="cs-code" spellcheck="false">${esc(step.css || "")}</textarea>
              </label>
              <p class="muted tiny" style="margin:6px 0 0">Choices appear in an automatic bar below the scene. Use
                <code>.cutscene-stage</code>, <code>.cutscene-card</code>, <code>.cutscene-title</code> and
                <code>.cutscene-body</code> for built-in styling.</p>
            </details>

            <div class="story-choices-editor">
              <div class="row-between">
                <div><h4>Choices</h4>
                  <p class="muted tiny" style="margin:0">Leave this step with no choices to make it an ending.
                    Up to ${maxChoices} choices, each routing to a step or ending the story with its reward.</p></div>
                <button type="button" class="mini" data-action="story-choice-add" ${choices.length >= maxChoices ? "disabled" : ""}>+ Add choice</button>
              </div>
              <div id="storyChoiceList" class="story-choice-list">
                ${choiceRows || '<div class="muted tiny story-no-choices">No choices &mdash; this is an ending step.</div>'}
              </div>
            </div>
          </div>
        </div>
      </div>

      <div class="event-card story-builder-footer">
        <div class="actions story-builder-buttons">${actionButtons}</div>
        <p class="muted tiny" style="margin:0">Preview runs locally inside the overlay; it does not create runs, send
          anything, or grant badges. &ldquo;Save &amp; publish&rdquo; saves the draft first, then sends it to the audience.</p>
      </div>
    </div>`;

  const audience = $("stAudience");
  if (audience) {
    audience.onchange = () => {
      const box = $("stUsersBox");
      if (box) box.classList.toggle("hidden", audience.value !== "users");
    };
  }
  const search = $("stUserSearch");
  if (search) {
    search.oninput = () => {
      state.storyUserFilter = search.value || "";
      const needle = state.storyUserFilter.trim().toLowerCase();
      document.querySelectorAll("#stUserList .cs-user-pick").forEach((el) => {
        el.classList.toggle("hidden", !!needle && !(el.dataset.csUserSearch || "").includes(needle));
      });
    };
  }
  const templateSelect = $("stStepTemplate");
  if (templateSelect) {
    templateSelect.onchange = () => {
      storyDraftFromDom();
      const current = (state.storyDraft.steps || []).find((item) => item.id === state.storyStepId);
      if (!current) return;
      const value = templateSelect.value;
      if (value === "__custom") {
        current.template_id = "";
        current.template_name = "Custom";
      } else {
        const template = (state.storyTemplates || []).find((item) => item.id === value);
        if (template) {
          current.template_id = template.id;
          current.template_name = template.name;
          current.html = template.html || state.storyDefaultHtml || STORY_FALLBACK_HTML;
          current.css = template.css || "";
        }
      }
      state.storyDraftDirty = true;
      renderStoryBuilder();
    };
  }
  const root = $("storyBuilderRoot");
  if (root) {
    const sync = (event) => {
      const target = event.target;
      if (!target || target.id === "stUserSearch" || target.id === "stStepTemplate") return;
      state.storyDraftDirty = true;
      storyDraftFromDom();
    };
    root.addEventListener("input", sync);
    root.addEventListener("change", sync);
  }
}

/* ---------------- admin: live events tab ---------------- */

async function adminEvents() {
  adminLoading();
  try {
    const ev = await api("/events");
    if (state.adminTab !== "events") return;
    const s = ev.songs || {};
    const source = s.id
      ? (s.kind === "playlist"
        ? "https://www.youtube.com/playlist?list=" + s.id
        : "https://youtu.be/" + s.id)
      : "";
    $("adminBody").innerHTML = `
      <div class="event-grid">
        <div class="event-card">
          <h3>🎵 Songs</h3>
          <p class="muted small" style="margin:0">Plays a YouTube video or playlist on every client. Leave
            “Repeat” off to play it through once and stop.</p>
          <label>YouTube video or playlist
            <input id="evSource" type="text" placeholder="https://youtu.be/… or youtube.com/playlist?list=…"
              value="${esc(source)}">
          </label>
          <label class="event-check"><input type="checkbox" id="evRepeat" ${s.repeat ? "checked" : ""}>
            Repeat when it ends</label>
          <div class="actions">
            <button class="primary" id="evStart">${s.enabled ? "Update / restart" : "Start on everyone"}</button>
            <button class="mini danger" id="evStop" ${s.enabled ? "" : "disabled"}>Stop</button>
          </div>
          <div id="evStatus" class="event-status muted small">${songsStatusHtml(s)}</div>
        </div>
        <div class="event-card">
          <h3>😈 Rickroll</h3>
          <p class="muted small" style="margin:0">Opens YouTube and plays “Never Gonna Give You Up” on every
            client. Each person can close the overlay.</p>
          <div class="actions">
            <button class="primary" id="evRickroll">Rickroll everyone</button>
            <button class="mini" id="evRickrollStop">Stop rickroll</button>
          </div>
          <div class="muted tiny">One-shot event — people who log in later won't see it.</div>
        </div>
      </div>`;

    $("evStart").onclick = async () => {
      const src = $("evSource").value.trim();
      if (!src) { toast("Paste a YouTube link or ID", "error"); return; }
      $("evStart").disabled = true;
      try {
        await api("/admin/events/songs", {
          method: "POST", body: { source: src, repeat: $("evRepeat").checked },
        });
        toast("Songs event started");
        await adminEvents();
      } catch (e) { toast(friendly(e), "error"); }
      finally { const b = $("evStart"); if (b) b.disabled = false; }
    };

    $("evStop").onclick = async () => {
      $("evStop").disabled = true;
      try {
        await api("/admin/events/songs/stop", { method: "POST", body: {} });
        toast("Songs event stopped");
        await adminEvents();
      } catch (e) { toast(friendly(e), "error"); }
      finally { const b = $("evStop"); if (b) b.disabled = false; }
    };

    $("evRickroll").onclick = async () => {
      if (!confirm("Rickroll everyone who is online right now?")) return;
      $("evRickroll").disabled = true;
      try {
        await api("/admin/events/rickroll", { method: "POST", body: {} });
        toast("Rickroll sent 😈");
      } catch (e) { toast(friendly(e), "error"); }
      finally { const b = $("evRickroll"); if (b) b.disabled = false; }
    };

    $("evRickrollStop").onclick = async () => {
      try {
        await api("/admin/events/rickroll/stop", { method: "POST", body: {} });
        toast("Rickroll stopped");
      } catch (e) { toast(friendly(e), "error"); }
    };
  } catch (e) { if (state.adminTab === "events") adminFail(e); }
}

/* ---------------- calls bridge + bridge export ---------------- */

function updateCallButtons() {
  if (window.ChatAppCalls && window.ChatAppCalls.updateButtons) window.ChatAppCalls.updateButtons();
}

window.ChatApp = {
  state, api, wsSend, toast, esc, initial, $, fmtTime, fmtDate, avatarHtml, renderText, openProfile, friendly,
  renderChannels,
  currentDmPeer: () => {
    if (!state.view || state.view.kind !== "dm") return null;
    const d = state.dms.find((x) => x.id === state.view.id);
    if (!d || d.is_group) return null;
    const other = (d.participants || []).find((p) => p.id !== (state.me && state.me.id));
    return other ? { id: other.id, username: other.username } : null;
  },
};

/* ---------------- wire everything up ---------------- */

function w(id, fn) { const el = $(id); if (el) el.onclick = fn; }
function on(id, ev, fn) { const el = $(id); if (el) el.addEventListener(ev, fn); }

w("loginBtn", doLogin);
w("fxPunishClose", closePunish);
on("loginUsername", "keydown", (e) => { if (e.key === "Enter") $("loginPassword").focus(); });
on("loginPassword", "keydown", (e) => { if (e.key === "Enter") doLogin(); });
w("showRegister", showRegisterStep);
w("registerBack", backToLogin);
w("registerBtn", doRegister);
w("showCodeLogin", showCodeLoginStep);
w("codeBack", backToLogin);
w("loginCodeBtn", doLoginCode);
on("loginCode", "keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doLoginCode(); } });
w("showForgotPassword", showForgotStep);
w("forgotBack", backToLogin);
w("forgotBtn", () => doForgotPassword(false));
w("resetBtn", doResetPassword);
w("resetBack", backToLogin);
w("resetResend", () => doForgotPassword(true));
on("forgotEmail", "keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doForgotPassword(false); } });
on("resetCode", "keydown", (e) => { if (e.key === "Enter") $("resetNewPassword").focus(); });
on("resetNewPassword", "keydown", (e) => { if (e.key === "Enter") $("resetConfirm").focus(); });
on("resetConfirm", "keydown", (e) => { if (e.key === "Enter") { e.preventDefault(); doResetPassword(); } });
w("adminCodeClose", () => { $("adminCodeModal").classList.add("hidden"); });
w("adminCodeCopy", copyAdminCode);
on("regUsername", "keydown", (e) => { if (e.key === "Enter") $("regEmail").focus(); });
on("regEmail", "keydown", (e) => { if (e.key === "Enter") $("regPassword").focus(); });
on("regPassword", "keydown", (e) => { if (e.key === "Enter") $("regConfirm").focus(); });
on("regConfirm", "keydown", (e) => { if (e.key === "Enter") doRegister(); });
w("tfaBtn", doTfa);
on("tfaCode", "keydown", (e) => { if (e.key === "Enter") doTfa(); });
w("tfaResend", doResend);
w("tfaBack", backToLogin);

w("sendBtn", sendMessage);
on("composerInput", "keydown", (e) => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendMessage(); }
});
on("composerInput", "input", onTyping);
on("chatFilter", "input", applyFilter);
on("messages", "scroll", () => {
  const box = $("messages");
  if (box.scrollTop < 40 && state.hasMore && !state.loadingOlder && state.view && state.oldestId) {
    state.loadingOlder = true;
    loadMessages({ older: true }).finally(() => { state.loadingOlder = false; });
  }
});

w("dmHomeBtn", async () => {
  if (isMobileLayout() && $("appView").classList.contains("sidebar-collapsed")) toggleMobileSidebar();
  await openDmHome();
});
w("logoutBtn", doLogout);
w("settingsBtn", openSettings);
w("shopBtn", () => openShop());
w("shopTopBtn", () => openShop());
w("sidebarShopBtn", () => openShop());
w("shopClose", closeShop);
on("shopModal", "click", (e) => {
  if (e.target === $("shopModal")) closeShop();
  else onShopClick(e);
});
w("folderModalClose", closeFolderModal);
on("folderModal", "click", (e) => { if (e.target === $("folderModal")) closeFolderModal(); });
w("shopGiftClose", closeGiftModal);
on("shopGiftModal", "click", (e) => {
  if (e.target === $("shopGiftModal")) { closeGiftModal(); return; }
  const pick = e.target.closest("[data-gift-pick]");
  if (pick) { pickGiftRecipient(pick.dataset.giftPick || "", pick.dataset.giftName || ""); return; }
  if (e.target.closest("[data-gift-clear]")) {
    if (state.giftDraft) {
      state.giftDraft.recipient = null;
      renderGiftResults();
      renderGiftSelected();
    }
    return;
  }
  if (e.target.closest("[data-gift-confirm]")) sendGift();
});
on("shopGiftModal", "input", (e) => {
  if (e.target && e.target.id === "giftSearch") onGiftInput(e.target.value || "");
});
w("meAvatar", () => openProfile(state.me && state.me.id));
w("communityBtn", () => window.ChatAppCommunity?.open("feedback"));
w("settingsClose", () => $("settingsModal").classList.add("hidden"));
document.querySelectorAll("#settingsTabs .tab").forEach((b) => { b.onclick = () => loadSettingsTab(b.dataset.tab); });
w("serverSettingsBtn", openServerSettings);
w("serverSettingsClose", () => $("serverSettingsModal").classList.add("hidden"));
on("serverSettingsModal", "click", (e) => { if (e.target === $("serverSettingsModal")) $("serverSettingsModal").classList.add("hidden"); });
w("creditsBtn", openCredits);
w("creditsClose", closeCredits);
w("creditsEditBtn", startCreditsEdit);
on("creditsModal", "click", (e) => { if (e.target === $("creditsModal")) closeCredits(); });
on("creditsBody", "input", (e) => {
  const input = e.target.closest("[data-credit-field]");
  if (input) updateCreditsDraftFromInput(input);
});
on("creditsBody", "click", (e) => {
  const btn = e.target.closest("[data-credit-action]");
  if (btn) handleCreditsAction(btn.dataset.creditAction, btn.dataset.creditIndex);
});
w("membersToggle", toggleMembersPanel);
w("membersClose", closeMobileMembers);
w("membersBackdrop", closeMobileMembers);
w("inviteBtn", openInvites);
w("inviteClose", () => $("inviteModal").classList.add("hidden"));
w("inviteCreate", createInvite);
on("inviteList", "click", (e) => {
  const copy = e.target.closest("[data-invite-copy]");
  if (copy) return copyInvite(copy.dataset.inviteCopy);
  const revoke = e.target.closest("[data-invite-revoke]");
  if (revoke) revokeInvite(revoke.dataset.inviteRevoke);
});
on("inviteModal", "click", (e) => { if (e.target === $("inviteModal")) $("inviteModal").classList.add("hidden"); });
w("serverModalClose", () => $("serverModal").classList.add("hidden"));
w("createServerSubmit", createServerFromModal);
w("joinServerSubmit", joinServerFromModal);
on("newServerName", "keydown", (e) => { if (e.key === "Enter") createServerFromModal(); });
on("joinInviteCode", "keydown", (e) => { if (e.key === "Enter") joinServerFromModal(); });
on("serverModal", "click", (e) => { if (e.target === $("serverModal")) $("serverModal").classList.add("hidden"); });
on("inboxModal", "click", (e) => { if (e.target === $("inboxModal")) $("inboxModal").classList.add("hidden"); });
on("threadsModal", "click", (e) => { if (e.target === $("threadsModal")) $("threadsModal").classList.add("hidden"); });
w("adminBtn", openAdmin);
w("devBtn", () => { state.adminTab = "dev"; openAdmin(); });
w("adminClose", () => $("adminPanel").classList.add("hidden"));
w("devWsClear", clearWsLog);
w("devWsClose", closeWsLog);
document.querySelectorAll("#adminTabs .tab").forEach((b) => { b.onclick = () => loadAdminTab(b.dataset.tab); });

w("rickrollClose", closeRickroll);
on("rickrollModal", "click", (e) => { if (e.target === $("rickrollModal")) closeRickroll(); });
w("sidebarToggle", toggleMobileSidebar);
w("sidebarCollapseBtn", toggleMobileSidebar);
w("topbarSidebarBtn", toggleMobileSidebar);
w("sidebarBackdrop", closeMobileSidebar);
w("topbarSearchBtn", openSearch);
on("topbarMoreBtn", "click", (e) => {
  e.stopPropagation();
  $("mobileMenu").classList.toggle("hidden");
});
document.querySelectorAll(".bottom-nav-btn").forEach((btn) => {
  btn.onclick = () => handleBottomNav(btn.dataset.nav);
});
document.querySelectorAll(".side-section.collapsible").forEach((hdr) => {
  hdr.onclick = () => {
    const section = hdr.parentElement;
    if (section) section.classList.toggle("collapsed-section");
  };
});
on("mobileMoreBtn", "click", (e) => {
  e.stopPropagation();
  $("mobileMenu").classList.toggle("hidden");
});
on("mobileMenu", "click", (e) => {
  const btn = e.target.closest("[data-mobile-action]");
  if (btn) mobileAction(btn.dataset.mobileAction);
});
document.addEventListener("click", (e) => {
  const menu = $("mobileMenu");
  if (!menu || menu.classList.contains("hidden")) return;
  if (e.target.closest("#mobileMenu") || e.target.closest("#mobileMoreBtn") || e.target.closest("#topbarMoreBtn")) return;
  closeMobileMenu();
});
window.addEventListener("resize", () => {
  if (!isMobileLayout()) {
    $("appView").classList.remove("sidebar-collapsed");
    closeMobileSidebar();
    closeMobileMembers();
    closeMobileMenu();
  }
});
w("searchBtn", openSearch);
w("searchClose", () => $("searchModal").classList.add("hidden"));
on("searchInput", "input", () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    const q = $("searchInput").value.trim();
    if (!q) { $("searchResults").innerHTML = ""; return; }
    $("searchResults").innerHTML = '<div class="muted small" style="padding:8px">Searching…</div>';
    wsSend(509, { query: q });
  }, 300);
});
on("searchInput", "keydown", (e) => { if (e.key === "Escape") $("searchModal").classList.add("hidden"); });

on("profileModal", "click", (e) => { if (e.target === $("profileModal")) closeProfile(); });

w("replyCancel", clearReply);
w("attachBtn", () => $("fileInput").click());
on("fileInput", "change", () => {
  const files = $("fileInput").files;
  $("fileInput").value = "";
  addAttachmentFiles(files);
});
on("attachTray", "click", (e) => {
  const x = e.target.closest("[data-attach-remove]");
  if (x) removeAttachment(x.dataset.attachRemove);
});
on("composerInput", "paste", (e) => {
  const files = Array.from((e.clipboardData && e.clipboardData.files) || []);
  if (files.length) {
    e.preventDefault();
    addAttachmentFiles(files);
  }
});
w("voiceBtn", () => { if (state.recorder) stopVoiceRecording(false); else startVoiceRecording(); });
w("voiceStop", () => stopVoiceRecording(false));
w("voiceCancel", () => stopVoiceRecording(true));
w("lightboxClose", closeLightbox);
on("lightbox", "click", (e) => { if (e.target === $("lightbox")) closeLightbox(); });
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape" && !$("lightbox").classList.contains("hidden")) closeLightbox();
  if (e.key === "Escape" && $("shopGiftModal") && !$("shopGiftModal").classList.contains("hidden")) { closeGiftModal(); return; }
  if (e.key === "Escape" && $("folderModal") && !$("folderModal").classList.contains("hidden")) { closeFolderModal(); return; }
  if (e.key === "Escape" && !$("shopModal").classList.contains("hidden")) closeShop();
});

/* Drag files anywhere onto the app to attach them. */
let dragDepth = 0;
function hasFileDrag(e) {
  return !!(e.dataTransfer && Array.from(e.dataTransfer.types || []).includes("Files"));
}
function hideDropOverlay() {
  dragDepth = 0;
  $("dropOverlay").classList.add("hidden");
}
document.addEventListener("dragenter", (e) => {
  if (!hasFileDrag(e) || $("appView").classList.contains("hidden")) return;
  e.preventDefault();
  dragDepth += 1;
  $("dropOverlay").classList.remove("hidden");
});
document.addEventListener("dragover", (e) => {
  if (!hasFileDrag(e)) return;
  e.preventDefault();
  if (e.dataTransfer) e.dataTransfer.dropEffect = "copy";
});
document.addEventListener("dragleave", (e) => {
  if (!hasFileDrag(e)) return;
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) $("dropOverlay").classList.add("hidden");
});
document.addEventListener("drop", (e) => {
  if (!hasFileDrag(e)) return;
  e.preventDefault();
  const files = e.dataTransfer.files;
  hideDropOverlay();
  addAttachmentFiles(files);
});
window.addEventListener("blur", hideDropOverlay);

w("emojiBtn", () => {
  const box = $("emojiPicker");
  if (box.classList.contains("hidden")) openEmojiPicker();
  else box.classList.add("hidden");
});
on("emojiPicker", "click", (e) => {
  const tabBtn = e.target.closest("[data-emoji-tab]");
  if (tabBtn) {
    state.emojiTab = tabBtn.dataset.emojiTab === "animated" ? "animated" : "emoji";
    renderEmojiPicker();
    return;
  }
  const insertBtn = e.target.closest("[data-emoji-insert]");
  if (insertBtn) {
    insertIntoComposer(insertBtn.dataset.emojiInsert || "");
    return;
  }
  const shopBtn = e.target.closest("[data-emoji-shop]");
  if (shopBtn) {
    $("emojiPicker").classList.add("hidden");
    openShop(shopBtn.dataset.emojiShop || "stickers");
  }
});
document.addEventListener("click", (e) => {
  const box = $("emojiPicker");
  if (!box || box.classList.contains("hidden")) return;
  if (!box.contains(e.target) && e.target !== $("emojiBtn")) box.classList.add("hidden");
});

on("memberList", "click", (e) => {
  const m = e.target.closest(".member");
  if (m && m.dataset.uid) openProfile(m.dataset.uid);
});
on("messages", "click", (e) => {
  const lb = e.target.closest("[data-lightbox]");
  if (lb) { e.preventDefault(); openLightbox(lb.dataset.lightbox, lb.dataset.name); return; }
  const rq = e.target.closest(".reply-quote");
  if (rq) { jumpToMessage(rq.dataset.jump); return; }
  const chip = e.target.closest(".react");
  if (chip) { toggleReaction(chip.dataset.msg, chip.dataset.emoji, chip.classList.contains("mine")); return; }
  const threadLink = e.target.closest(".thread-link");
  if (threadLink) {
    const el = threadLink.closest(".msg");
    const m = el && state.msgs[el.dataset.id];
    if (m) openOrCreateThread(m);
    return;
  }
  const tool = e.target.closest(".tool-btn");
  if (tool) {
    const el = tool.closest(".msg");
    const m = el && state.msgs[el.dataset.id];
    if (!m) return;
    if (tool.dataset.tool === "reply") setReplyAndFocus(m);
    else if (tool.dataset.tool === "delete") { if (confirm("Delete this message?")) wsSend(409, { message_id: m.id }); }
    else if (tool.dataset.tool === "edit") startEdit(el, m);
    else if (tool.dataset.tool === "react") openQuickReact(tool, m.id);
    else if (tool.dataset.tool === "thread") openOrCreateThread(m);
    else if (tool.dataset.tool === "forward") openForward(m);
    else if (tool.dataset.tool === "save") saveMessage(m);
    return;
  }
  const av = e.target.closest(".avatar.clickable");
  if (av && av.dataset.uid) { openProfile(av.dataset.uid); return; }
  const au = e.target.closest(".msg-author");
  if (au && au.dataset.uid) { openProfile(au.dataset.uid); return; }
  if (isMobileLayout()) {
    const msgEl = e.target.closest(".msg");
    if (!msgEl) {
      document.querySelectorAll(".msg.touch-open").forEach((x) => x.classList.remove("touch-open"));
      return;
    }
    if (e.target.closest("button, a, input, textarea, .attach-thumb, .react, .reply-quote, .thread-link")) return;
    const wasOpen = msgEl.classList.contains("touch-open");
    document.querySelectorAll(".msg.touch-open").forEach((x) => x.classList.remove("touch-open"));
    if (!wasOpen) msgEl.classList.add("touch-open");
  }
});

w("savedBtn", openSaved);
w("savedClose", () => $("savedModal").classList.add("hidden"));
w("e2eeBadge", openSecurityModal);
w("securityClose", closeSecurityModal);
on("securityBody", "click", handleSecurityModalClick);
on("securityModal", "click", (e) => { if (e.target === $("securityModal")) closeSecurityModal(); });
on("savedList", "click", (e) => {
  const jump = e.target.closest("[data-saved-jump]");
  if (jump) {
    const m = (state.savedMessages || []).find((x) => x.id === jump.dataset.savedJump);
    if (m) { $("savedModal").classList.add("hidden"); gotoMessage(m); }
    return;
  }
  const remove = e.target.closest("[data-saved-remove]");
  if (remove) unsaveMessage(remove.dataset.savedRemove);
});
w("forwardClose", () => $("forwardModal").classList.add("hidden"));
w("forwardCancel", () => $("forwardModal").classList.add("hidden"));
w("forwardSubmit", submitForward);
w("inboxBtn", openInbox);
w("inboxClose", () => $("inboxModal").classList.add("hidden"));
w("inboxReadAll", markInboxRead);
w("threadsBtn", openThreadsModal);
w("threadsClose", () => $("threadsModal").classList.add("hidden"));
w("threadBackBtn", backToParentChannel);

w("bellBtn", () => {
  const panel = $("notifPanel");
  panel.classList.toggle("hidden");
  if (!panel.classList.contains("hidden")) renderBell();
});
on("notifPanel", "click", (e) => {
  if (e.target.closest("[data-notif-enable]")) { enablePush(); return; }
  if (e.target.closest("[data-notif-read-all]")) { markAllNotificationsRead(); return; }
  const row = e.target.closest("[data-nid]");
  if (!row) return;
  const n = state.notifications.find((x) => x.id === row.dataset.nid);
  if (n) openNotification(n);
});
w("chanNotifBtn", cycleChanNotif);

w("addServerBtn", openServerModal);

let dmSearchTimer = null;
on("dmSearch", "input", () => {
  clearTimeout(dmSearchTimer);
  dmSearchTimer = setTimeout(async () => {
    const q = $("dmSearch").value.trim();
    const box = $("dmSearchResults");
    if (!q) { box.innerHTML = ""; return; }
    try {
      const resp = await api("/users/search?q=" + encodeURIComponent(q));
      box.innerHTML = "";
      for (const u of (resp.users || []).slice(0, 8)) {
        const el = document.createElement("div");
        el.className = "dm-result";
        el.innerHTML = avatarHtml(u.username, u.avatar_url, "small") + `<span>@ ${esc(u.username)}</span>`;
        el.onclick = () => {
          $("dmSearch").value = "";
          box.innerHTML = "";
          wsSend(601, { user_id: u.id });
        };
        el.oncontextmenu = (e) => { e.preventDefault(); openProfile(u.id); };
        box.appendChild(el);
      }
    } catch { }
  }, 250);
});

w("sudoBtn", doSudo);
on("sudoCode", "keydown", (e) => { if (e.key === "Enter") doSudo(); });
w("sudoCancel", () => { $("sudoModal").classList.add("hidden"); state.sudoRetry = null; });

on("adminBody", "click", async (e) => {
  const btn = e.target.closest("button[data-action]");
  if (!btn) return;
  const action = btn.dataset.action;
  const id = btn.dataset.id;
  const name = btn.dataset.name ? decodeURIComponent(btn.dataset.name) : "";
  try {
    if (action === "user-detail") {
      adminUserDetail(id);
    } else if (action === "user-revoke-sessions") {
      if (!confirm(`Revoke all sessions for ${name}? They will be signed out everywhere and remembered devices cleared.`)) return;
      const r = await api(`/admin/users/${id}/revoke-sessions`, { method: "POST", body: {} });
      toast(`${name}: sessions revoked (${r.devices_revoked || 0} remembered device(s) cleared)`);
      if (state.adminUserDetail === id) await adminUserDetail(id);
      else await adminUsers($("adminUserSearch") ? $("adminUserSearch").value.trim() : "");
    } else if (action === "user-login-code") {
      const r = await api(`/admin/users/${id}/login-code`, { method: "POST", body: {} });
      showAdminCodeModal(r);
    } else if (action === "user-deactivate") {
      if (!confirm(`Deactivate ${name}? They will be signed out everywhere.`)) return;
      await api(`/admin/users/${id}/deactivate`, { method: "POST", body: {} });
      toast(name + " deactivated");
      adminUsers($("adminUserSearch") ? $("adminUserSearch").value.trim() : "");
    } else if (action === "user-reactivate") {
      await api(`/admin/users/${id}/reactivate`, { method: "POST", body: {} });
      toast(name + " reactivated");
      adminUsers($("adminUserSearch") ? $("adminUserSearch").value.trim() : "");
    } else if (action === "user-delete") {
      if (!confirm(`DELETE ${name} forever? This also removes their messages, DMs and owned servers.`)) return;
      await api(`/admin/users/${id}`, { method: "DELETE" });
      toast(name + " deleted");
      adminUsers($("adminUserSearch") ? $("adminUserSearch").value.trim() : "");
      loadServers(); loadDms();
    } else if (action === "server-bots") {
      adminBots(id, name);
    } else if (action === "bot-back") {
      state.adminEditingBot = "";
      state.adminBotDraft = null;
      if (state.adminTab === "bots") adminBotsTab(); else adminServers();
    } else if (action === "bot-new") {
      state.adminEditingBot = "new";
      state.adminBotDraft = botDraft();
      renderAdminBots();
    } else if (action === "bot-edit") {
      const bot = state.adminBots.find((b) => b.id === id);
      if (!bot) return;
      state.adminEditingBot = id;
      state.adminBotDraft = botDraft(bot);
      renderAdminBots();
    } else if (action === "bot-cancel") {
      state.adminEditingBot = "";
      state.adminBotDraft = null;
      renderAdminBots();
    } else if (action === "bot-save") {
      await adminBotSave();
    } else if (action === "bot-validate") {
      await adminBotValidate();
    } else if (action === "bot-template") {
      adminBotLoadTemplate();
    } else if (action === "bot-test") {
      await adminBotTest();
    } else if (action === "bot-logs") {
      await adminBotLogs(id, name);
    } else if (action === "bot-logs-back") {
      state.adminBotLogBot = "";
      state.adminBotLogName = "";
      state.adminBotLogs = [];
      await adminBots(state.adminServerId, state.adminServerName);
    } else if (action === "bot-logs-refresh") {
      await adminBotLogs(state.adminBotLogBot, state.adminBotLogName);
    } else if (action === "bot-logs-clear") {
      await adminBotClearLogs();
    } else if (action === "bot-toggle") {
      const turnOn = btn.dataset.enabled !== "1";
      await api(`/servers/${state.adminServerId}/bots/${id}`, {
        method: "PATCH", body: { enabled: turnOn },
      });
      toast("Bot " + (turnOn ? "enabled" : "disabled"));
      await adminBots(state.adminServerId, state.adminServerName);
    } else if (action === "bot-delete") {
      if (!confirm(`Delete the bot "${name}"?`)) return;
      await api(`/servers/${state.adminServerId}/bots/${id}`, { method: "DELETE" });
      toast("Bot deleted");
      await adminBots(state.adminServerId, state.adminServerName);
    } else if (action === "server-members") {
      adminServerMembers(id, name);
    } else if (action === "server-rename") {
      const cur = btn.dataset.name ? decodeURIComponent(btn.dataset.name) : "";
      const nn = prompt("New server name:", cur);
      if (!nn || !nn.trim()) return;
      await api(`/admin/servers/${id}`, { method: "PATCH", body: { name: nn.trim() } });
      toast("Server renamed");
      adminServers(); loadServers();
    } else if (action === "server-delete") {
      const isPublic = btn.dataset.public === "1";
      if (!confirm(`Delete server "${name}" and everything inside it?`)) return;
      if (isPublic && !confirm("This is the PUBLIC room that every account auto-joins! Really delete it?")) return;
      await api(`/admin/servers/${id}${isPublic ? "?force=1" : ""}`, { method: "DELETE" });
      toast("Server deleted");
      await loadServers();
      if (state.serverId === id) openDmHome();
      adminServers();
    } else if (action === "srv-kick") {
      if (!confirm(`Kick ${name} from this server?`)) return;
      const srv = btn.dataset.server;
      await api(`/admin/servers/${srv}/members/${id}`, { method: "DELETE" });
      toast(name + " kicked");
      adminServerMembers(srv, state.adminServerName);
    } else if (action === "srv-mute") {
      const srv = btn.dataset.server;
      const raw = prompt(`Mute ${name} for how many minutes? (1–10080)`, "10");
      if (raw === null) return;
      const minutes = Math.max(1, Math.min(parseInt(raw, 10) || 10, 10080));
      const reason = prompt("Reason (optional):", "") || "";
      await api(`/admin/servers/${srv}/mute/${id}`, {
        method: "POST", body: { minutes, reason },
      });
      toast(`${name} muted for ${minutes} min`);
      adminServerMembers(srv, state.adminServerName);
    } else if (action === "srv-unmute") {
      const srv = btn.dataset.server;
      await api(`/admin/servers/${srv}/mute/${id}`, { method: "DELETE" });
      toast(name + " unmuted");
      adminServerMembers(srv, state.adminServerName);
    } else if (action === "srv-ban") {
      if (!confirm(`Ban ${name} from this server? They can't rejoin while banned.`)) return;
      const srv = btn.dataset.server;
      await api(`/admin/servers/${srv}/ban/${id}`, { method: "POST", body: {} });
      toast(name + " banned");
      adminServerMembers(srv, state.adminServerName);
    } else if (action === "srv-unban") {
      const srv = btn.dataset.server;
      await api(`/admin/servers/${srv}/ban/${id}`, { method: "DELETE" });
      toast(name + " unbanned");
      adminServerMembers(srv, state.adminServerName);
    } else if (action === "role-edit") {
      state.adminEditRole = id;
      adminRoles();
    } else if (action === "role-delete") {
      if (!confirm(`Delete the role "${name}"? It will be removed from everyone who has it.`)) return;
      await api(`/admin/roles/${id}`, { method: "DELETE" });
      if (state.adminEditRole === id) state.adminEditRole = null;
      toast("Role deleted");
      adminRoles();
    } else if (action === "role-grant") {
      const select = document.querySelector(`select[data-role-grant="${id}"]`);
      const userId = select ? select.value : "";
      if (!userId) return;
      await api(`/admin/roles/${id}/grant/${userId}`, { method: "POST", body: {} });
      toast("Role granted");
      adminRoles();
    } else if (action === "role-revoke") {
      const roleId = btn.dataset.role;
      const userId = btn.dataset.user;
      if (!confirm(`Remove this role from ${name}?`)) return;
      await api(`/admin/roles/${roleId}/grant/${userId}`, { method: "DELETE" });
      toast("Role removed");
      adminRoles();
    } else if (action === "cs-template-use") {
      cutsceneDraftFromDom();
      const t = (state.cutsceneTemplates || []).find((x) => x.id === id);
      if (!t) return;
      const d = state.cutsceneDraft || cutsceneDefaultDraft();
      d.template_id = t.id;
      d.template_name = t.name;
      d.html = t.html || "";
      d.css = t.css || "";
      if (!(d.title || "").trim()) d.title = t.name === "Welcome" ? "Welcome to ChatApp" : t.name;
      state.cutsceneDraft = d;
      renderCutsceneAdmin();
    } else if (action === "cs-template-duplicate") {
      cutsceneDraftFromDom();
      const t = (state.cutsceneTemplates || []).find((x) => x.id === id);
      if (!t) return;
      state.cutsceneTemplateDraft = {
        id: "",
        name: (t.name + " copy").slice(0, 64),
        description: t.description || "",
        html: t.html || "",
        css: t.css || "",
      };
      renderCutsceneAdmin();
    } else if (action === "cs-template-edit") {
      cutsceneDraftFromDom();
      const t = (state.cutsceneTemplates || []).find((x) => x.id === id);
      if (!t || t.builtin) return;
      state.cutsceneTemplateDraft = {
        id: t.id, name: t.name, description: t.description || "",
        html: t.html || "", css: t.css || "",
      };
      renderCutsceneAdmin();
    } else if (action === "cs-template-delete") {
      if (!confirm(`Delete the template "${name}"? Already-sent cutscenes keep their copy.`)) return;
      cutsceneDraftFromDom();
      await api(`/admin/cutscenes/templates/${id}`, { method: "DELETE" });
      if (state.cutsceneTemplateDraft && state.cutsceneTemplateDraft.id === id) {
        state.cutsceneTemplateDraft = null;
      }
      toast("Template deleted");
      await adminCutscenes();
    } else if (action === "cs-scene-preview") {
      const scene = (state.cutsceneScenes || []).find((x) => x.id === id);
      if (!scene) return;
      cutsceneDraftFromDom();
      previewCutscene({ ...scene, id: "" });
    } else if (action === "cs-scene-stop") {
      await api(`/admin/cutscenes/${id}/stop`, { method: "POST", body: {} });
      toast("Cutscene stopped");
      await adminCutscenes();
    } else if (action === "cs-scene-delete") {
      if (!confirm(`Delete cutscene "${name}"? Anyone currently seeing it will be closed.`)) return;
      await api(`/admin/cutscenes/${id}`, { method: "DELETE" });
      toast("Cutscene deleted");
      await adminCutscenes();
    } else if (action === "story-refresh") {
      await adminStories();
    } else if (action === "story-new") {
      state.storyDraft = storyNewDraft();
      state.storyEditingId = "";
      state.storyStepId = state.storyDraft.steps[0].id;
      state.storyDraftDirty = false;
      state.storyUserFilter = "";
      state.storyAnalytics = null;
      renderStoryBuilder();
    } else if (action === "story-edit") {
      await openStoryDraft(id);
    } else if (action === "story-preview-row") {
      await previewSavedStory(id);
    } else if (action === "story-analytics") {
      await showStoryAnalytics(id);
    } else if (action === "story-analytics-close") {
      state.storyAnalytics = null;
      renderStoryList();
    } else if (action === "story-publish-row") {
      if (!confirm(`Publish "${name}" to its audience? Published stories can be stopped or duplicated, but not edited.`)) return;
      const r = await api(`/admin/stories/${encodeURIComponent(id)}/publish`, { method: "POST", body: {} });
      toast(`Story published to ${r.sent || 0} accounts (${r.online || 0} online now)`);
      await adminStories();
    } else if (action === "story-stop") {
      if (!confirm(`Stop "${name}"? Anyone currently reading it will be closed and it will not be shown on future logins.`)) return;
      await api(`/admin/stories/${encodeURIComponent(id)}/stop`, { method: "POST", body: {} });
      if (state.storyAnalytics && state.storyAnalytics.story_id === id) state.storyAnalytics = null;
      toast("Story stopped");
      await adminStories();
    } else if (action === "story-delete") {
      if (!confirm(`Delete "${name}" and all of its progress records? This cannot be undone.`)) return;
      await api(`/admin/stories/${encodeURIComponent(id)}`, { method: "DELETE" });
      if (state.storyEditingId === id) {
        state.storyEditingId = "";
        state.storyDraft = null;
        state.storyStepId = "";
        state.storyDraftDirty = false;
      }
      if (state.storyAnalytics && state.storyAnalytics.story_id === id) state.storyAnalytics = null;
      toast("Story deleted");
      await adminStories();
    } else if (action === "story-duplicate") {
      await duplicateStory(id);
    } else if (action === "story-back") {
      if (state.storySaving) return;
      if (state.storyDraftDirty && !confirm("Discard unsaved changes to this story?")) return;
      state.storyEditingId = "";
      state.storyDraft = null;
      state.storyStepId = "";
      state.storyDraftDirty = false;
      state.storyUserFilter = "";
      await adminStories();
    } else if (action === "story-save") {
      if (state.storySaving) return;
      await saveStoryDraft();
      renderStoryBuilder();
    } else if (action === "story-publish") {
      if (state.storySaving) return;
      await publishStoryDraft();
    } else if (action === "story-preview-full") {
      storyDraftFromDom();
      previewStoryDraft((state.storyDraft.steps[0] || {}).id || "");
    } else if (action === "story-step-preview") {
      storyDraftFromDom();
      previewStoryDraft(id);
    } else if (action === "story-step-select") {
      storyDraftFromDom();
      state.storyStepId = id;
      state.storyDraftDirty = true;
      renderStoryBuilder();
    } else if (action === "story-step-add") {
      storyDraftFromDom();
      const draft = state.storyDraft;
      const maxSteps = Number((state.storyLimits || {}).steps) || 30;
      if (!draft || draft.steps.length >= maxSteps) return;
      const nextStep = storyNewStep(draft.steps.length + 1);
      draft.steps.push(nextStep);
      state.storyStepId = nextStep.id;
      state.storyDraftDirty = true;
      renderStoryBuilder();
      requestAnimationFrame(() => {
        const input = $("stStepName");
        if (input) { input.focus(); input.select(); }
      });
    } else if (action === "story-step-up" || action === "story-step-down") {
      storyDraftFromDom();
      const steps = state.storyDraft.steps;
      const index = steps.findIndex((item) => item.id === id);
      const swapIndex = action === "story-step-up" ? index - 1 : index + 1;
      if (index < 0 || swapIndex < 0 || swapIndex >= steps.length) return;
      [steps[index], steps[swapIndex]] = [steps[swapIndex], steps[index]];
      state.storyDraftDirty = true;
      renderStoryBuilder();
    } else if (action === "story-step-delete") {
      storyDraftFromDom();
      const steps = state.storyDraft.steps;
      if (steps.length <= 1) return;
      const index = steps.findIndex((item) => item.id === id);
      if (index < 0) return;
      if (!confirm("Delete this step? Choices in other steps that point to it will end the story instead.")) return;
      steps.splice(index, 1);
      steps.forEach((item) => {
        (item.choices || []).forEach((choice) => {
          if (choice.next_step_id === id) choice.next_step_id = STORY_END;
        });
      });
      if (state.storyStepId === id) {
        state.storyStepId = steps[Math.min(index, steps.length - 1)].id;
      }
      state.storyDraftDirty = true;
      renderStoryBuilder();
      toast("Step deleted; choices pointing to it now end the story");
    } else if (action === "story-choice-add") {
      storyDraftFromDom();
      const step = (state.storyDraft.steps || []).find((item) => item.id === state.storyStepId);
      if (!step) return;
      const maxChoices = Number((state.storyLimits || {}).choices) || 4;
      step.choices = step.choices || [];
      if (step.choices.length >= maxChoices) return;
      step.choices.push({ id: storyGenChoiceId(), label: "", next_step_id: STORY_END });
      state.storyDraftDirty = true;
      renderStoryBuilder();
      requestAnimationFrame(() => {
        const labels = document.querySelectorAll("#storyChoiceList .story-choice-label");
        const last = labels[labels.length - 1];
        if (last) last.focus();
      });
    } else if (action === "story-choice-remove") {
      storyDraftFromDom();
      const step = (state.storyDraft.steps || []).find((item) => item.id === state.storyStepId);
      if (!step) return;
      step.choices = (step.choices || []).filter((choice) => choice.id !== id);
      state.storyDraftDirty = true;
      renderStoryBuilder();
    } else if (action === "msg-delete") {
      if (!confirm("Delete this message everywhere?")) return;
      await api(`/admin/messages/${id}`, { method: "DELETE" });
      toast("Message deleted");
      adminMessages($("adminMsgSearch") ? $("adminMsgSearch").value.trim() : "");
    } else if (action === "dev-revoke") {
      if (!confirm("Revoke this remembered device? The user will need a 2FA code there next time.")) return;
      await api(`/admin/devices/${id}`, { method: "DELETE" });
      toast("Device revoked");
      adminDevices();
    }
  } catch (err) {
    toast(friendly(err), "error");
  }
});

setInterval(() => wsSend(103, {}), 25000);
setInterval(() => { if (state.dev) updateDevHud(); }, 1000);

document.addEventListener("visibilitychange", () => {
  if (document.hidden) return;
  updateAppBadge();
  if (state.view && document.hasFocus()) markRead();
});
window.addEventListener("focus", () => {
  updateAppBadge();
  if (state.view) markRead();
});

/* ---------------- start ---------------- */

initAppearance();

(async function init() {
  if ("serviceWorker" in navigator) {
    try {
      const hadController = !!navigator.serviceWorker.controller;
      navigator.serviceWorker.addEventListener("controllerchange", () => {
        // An existing controller means this was an update, not the first install.
        if (!hadController || window.__chatappSwReloading) return;
        window.__chatappSwReloading = true;
        location.reload();
      });
      const reg = await navigator.serviceWorker.register("sw.js?v=48");
      const checkForUpdate = () => reg.update().catch(() => { });
      checkForUpdate();
      window.addEventListener("online", checkForUpdate);
      document.addEventListener("visibilitychange", () => {
        if (!document.hidden) checkForUpdate();
      });
      reg.addEventListener("updatefound", () => {
        const worker = reg.installing;
        if (!worker) return;
        worker.addEventListener("statechange", () => {
          if (worker.state === "installed" && navigator.serviceWorker.controller) {
            worker.postMessage({ type: "SKIP_WAITING" });
          }
        });
      });
      if (reg.waiting) reg.waiting.postMessage({ type: "SKIP_WAITING" });
    } catch { }
  }
  refreshPushSubscription();
  const saved = localStorage.getItem("chatapp_refresh");
  if (saved) {
    state.refresh = saved;
    state.access = localStorage.getItem("chatapp_access") || "";
    const unlocked = new Promise((resolve) => playLoginUnlock(resolve, "Welcome back"));
    if (await tryRefresh()) {
      await unlocked;
      showChatAfterUnlock();
      boot();
    } else {
      cancelLoginUnlock();
      backToLogin();
    }
  }
  window.addEventListener("offline", () => showReconnect("You are offline — waiting for Wi-Fi…"));
  window.addEventListener("online", () => hideReconnect());
})();
