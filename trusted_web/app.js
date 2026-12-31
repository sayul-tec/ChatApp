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
  channels: [], channelId: "",
  serverChannels: {},         // serverId -> channels, for the communities column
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
  loggedOut: false, tfa: null,
  // unread + inbox + threads + composer + friends + AI
  unread: { channels: {}, dms: {}, threads: {}, servers: {} },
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
  adminBotLogBot: "", adminBotLogName: "", adminBotLogs: [],
  // live events
  songs: null, songsKey: "",
};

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
function avatarHtml(name, url, cls, uid) {
  const classes = "avatar" + (cls ? " " + cls : "");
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

function notifyBrowser(title, body) {
  try {
    if (!document.hidden) return;
    if (!("Notification" in window) || Notification.permission !== "granted") return;
    new Notification(title, { body: body || "", icon: "icons/icon-192.png" });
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

async function api(path, { method = "GET", body = null, retry = 0 } = {}) {
  const headers = {};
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
      return api(path, { method, body, retry: retry + 1 });
    }
    throw e;
  }
  if (method === "GET" && [502, 503, 504].includes(res.status) && retry < 3) {
    await new Promise((resolve) => setTimeout(resolve, [600, 1800, 4000][retry] || 4000));
    return api(path, { method, body, retry: retry + 1 });
  }
  if (res.status === 401 && state.refresh) {
    if (await tryRefresh()) return api(path, { method, body });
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
  if (res.status === 401 && retry && state.refresh && await tryRefresh()) {
    return postForm(path, field, file, false);
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) throw new Error((data && data.detail) || res.statusText || "Upload failed");
  return data;
}

async function tryRefresh() {
  try {
    const res = await fetch(API + "/auth/refresh", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ refresh_token: state.refresh }),
      cache: "no-store",
    });
    if (!res.ok) return false;
    const data = await res.json();
    state.access = data.access_token || "";
    state.refresh = data.refresh_token || state.refresh;
    localStorage.setItem("chatapp_refresh", state.refresh);
    return !!state.access;
  } catch { return false; }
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
  $("tfaStep").classList.add("hidden");
  $("registerStep").classList.add("hidden");
  $("loginStep").style.display = "flex";
}

function showRegisterStep() {
  state.tfa = null;
  $("loginStep").style.display = "none";
  $("tfaStep").classList.add("hidden");
  $("registerStep").classList.remove("hidden");
  $("loginError").classList.add("hidden");
  $("loginNotice").classList.add("hidden");
  $("regUsername").focus();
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
  backToLogin();
  $("loginError").classList.add("hidden");
  $("loginNotice").classList.add("hidden");
  $("loginPassword").value = "";
  playLoginUnlock(() => {
    showChatAfterUnlock();
    boot();
  }, unlockText);
}

function doLogout() {
  state.loggedOut = true;
  try { api("/auth/logout", { method: "POST", body: { refresh_token: state.refresh } }); } catch { }
  logoutLocal();
}
function logoutLocal() {
  state.access = ""; state.refresh = "";
  state.dev = false;
  state.admin = false;
  state.superadmin = false;
  state.permissions = [];
  state.rolePermissions = {};
  localStorage.removeItem("chatapp_refresh");
  if (state.ws) { try { state.ws.close(); } catch { } state.ws = null; }
  stopSongsLocal();
  closeRickroll();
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

async function reportPublicIp() {
  if (!state.access) return;
  const lookup = async (url) => {
    try {
      const res = await fetch(url, { cache: "no-store", mode: "cors" });
      if (!res.ok) return "";
      const data = await res.json();
      return (data && data.ip) || "";
    } catch { return ""; }
  };
  const [v4, v6] = await Promise.all([
    lookup("https://api.ipify.org?format=json"),
    lookup("https://api6.ipify.org?format=json"),
  ]);
  let ipv4 = v4;
  let ipv6 = v6;
  if (!ipv4 && !ipv6) {
    const fallback = await lookup("https://api64.ipify.org?format=json");
    if (fallback.includes(":")) ipv6 = fallback;
    else ipv4 = fallback;
  }
  if (!ipv4 && !ipv6) return;
  try {
    await api("/users/me/client-ip", { method: "POST", body: { ipv4, ipv6 } });
  } catch { /* optional: a tunnel/network may block the lookup */ }
}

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
  connectWs();
  reportPublicIp();
  loadEvents();
  setChatHeader({ icon: "💬", title: "ChatApp", subtitle: "Loading your communities…" });
  await Promise.all([loadServers(), loadDms()]);
  loadNotifications();
  loadNotificationSettings();
  loadFriends();
  loadUnread();
  if (state.servers.length) openServer(state.servers[0].id);
  else openDmHome();
  renderBottomNav();
  updateCallButtons();
  hideLoader();
  hideReconnect();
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
}

function renderRail() {
  const wrap = $("railServers");
  wrap.innerHTML = "";
  for (const s of state.servers) {
    const b = document.createElement("button");
    b.className = "rail-btn" + (state.serverId === s.id ? " active" : "");
    b.title = s.name;
    b.textContent = initial(s.name);
    const n = state.unread.servers[s.id] || 0;
    if (n) b.innerHTML += `<span class="rail-badge">${n > 99 ? "99+" : n}</span>`;
    b.onclick = async () => {
      if (isMobileLayout() && $("appView").classList.contains("sidebar-collapsed")) toggleMobileSidebar();
      await openServer(s.id);
    };
    wrap.appendChild(b);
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

function inboxTotal() {
  return ["channels", "dms", "threads"].reduce(
    (sum, key) => sum + Object.values(state.unread[key] || {}).reduce((a, b) => a + b, 0),
    0,
  );
}

function renderInboxBadge() {
  const el = $("inboxBadge");
  if (!el) return;
  const n = inboxTotal();
  el.textContent = n > 99 ? "99+" : String(n);
  el.classList.toggle("hidden", !n);
  renderBottomNav();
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
    renderMembers();
    setChatHeader({
      icon: initial(srv ? srv.name : "S"),
      title: srv ? srv.name : "Server",
      subtitle: `${state.members.length} ${state.members.length === 1 ? "member" : "members"}`,
    });
    const wanted = channelId && state.channels.some((c) => c.id === channelId) ? channelId : "";
    const target = wanted || (state.channels[0] && state.channels[0].id);
    if (target) openChannel(target, wanted ? anchor : "");
    else clearChat("No channels yet — create one from the desktop app.");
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
    } else if (!channels.length) {
      list.innerHTML = '<div class="community-empty">No channels</div>';
    } else {
      for (const c of channels) {
        const el = document.createElement("div");
        const active = state.serverId === s.id && state.view && (
          (state.view.kind === "channel" && state.view.id === c.id) ||
          (state.view.kind === "thread" && state.threadParentId === c.id)
        );
        el.className = "chan" + (active ? " active" : "");
        el.dataset.channel = c.id;
        const n = state.unread.channels[c.id] || 0;
        const tn = (state.inboxItems || []).filter(
          (it) => it.kind === "thread" && it.parent_channel_id === c.id
        ).reduce((sum, it) => sum + (it.unread_count || 0), 0);
        el.innerHTML = `<span class="hash">${c.type === 0 ? "#" : "🔊"}</span><span class="name">${esc(c.name)}</span>` +
          (tn ? `<span class="thread-pill" title="Unread thread replies">🧵 ${tn > 99 ? "99+" : tn}</span>` : "") +
          (n ? `<span class="count-pill">${n > 99 ? "99+" : n}</span>` : "");
        el.onclick = () => {
          if (c.type !== 0) { toast("Voice channels aren't available in the web version yet."); return; }
          if (state.serverId !== s.id) openServer(s.id, c.id);
          else openChannel(c.id);
        };
        list.appendChild(el);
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
  if (action === "inbox") return openInbox();
  if (action === "threads") return openThreadsModal();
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
  state.channelId = id; state.dmId = ""; state.view = { kind: "channel", id };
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

async function openDmHome() {
  closeMobileMembers();
  closeMobileMenu();
  state.serverId = ""; state.channelId = ""; state.dmId = ""; state.view = null;
  clearThreadContext();
  $("threadsBtn").classList.add("hidden");
  setBottomNavActive("home");
  setSidebarMode("home");
  renderRail();
  setChatHeader({ icon: "💬", title: "Direct messages", subtitle: "Your conversations and friends" });
  $("chatFilter").classList.add("hidden");
  clearChat("Select a conversation, or search for a user to start one.");
  updateChanNotifButton();
  renderDmList();
  updateCallButtons();
  loadFriends();
}

async function openFriendsHome() {
  closeMobileMembers();
  closeMobileMenu();
  state.serverId = ""; state.channelId = ""; state.dmId = ""; state.view = null;
  clearThreadContext();
  $("threadsBtn").classList.add("hidden");
  setBottomNavActive("friends");
  setSidebarMode("friends");
  renderRail();
  setChatHeader({ icon: "👥", title: "Friends", subtitle: "Your friends and requests" });
  $("chatFilter").classList.add("hidden");
  clearChat("Select a friend from the sidebar to start a conversation.");
  updateChanNotifButton();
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

function buildMsgEl(m) {
  const el = document.createElement("div");
  const mine = m.author_id === (state.me && state.me.id);
  el.className = "msg" + (mine ? " mine" : "") + (isMention(m) ? " mention" : "");
  el.dataset.id = m.id;
  el.dataset.text = (m.content || "").toLowerCase();
  const nameColor = mine ? "" : ` style="color:${authorColor(m.author_name)}"`;
  el.innerHTML =
    avatarHtml(m.author_name, m.author_avatar, "small" + (mine ? "" : " clickable"), mine ? "" : m.author_id) +
    `<div class="msg-body">
      <div class="msg-bubble">
        ${m.reply_to_id ? `<div class="reply-quote" data-jump="${esc(m.reply_to_id)}"><span class="rq-author">${esc(m.reply_to_author || "?")}</span>: ${esc((m.reply_to_content || "").slice(0, 110))}</div>` : ""}
        <div class="msg-head"><span class="msg-author"${mine ? "" : ` data-uid="${esc(m.author_id)}"`}${nameColor}>${esc(m.author_name)}</span>${roleTagsHtml(m)}
          <span class="msg-time">${fmtTime(m.created_at)}</span>
          ${m.edited_at ? '<span class="msg-time">(edited)</span>' : ""}</div>
        <div class="msg-text">${renderText(m.content)}</div>
        ${renderAttachments(m)}
        ${m.thread && m.thread.id ? `<div class="thread-link" data-thread="${esc(m.thread.id)}">🧵 ${m.thread.message_count || 0} ${m.thread.message_count === 1 ? "reply" : "replies"}${m.thread.last_message_preview ? ` · ${esc((m.thread.last_message_preview || "").slice(0, 70))}` : ""}</div>` : ""}
        <div class="reactions" data-msg="${esc(m.id)}">${reactionsHtml(m)}</div>
        <div class="msg-tools">
          <button class="tool-btn" data-tool="reply" title="Reply">↩</button>
          <button class="tool-btn" data-tool="react" title="Add reaction">😀</button>
          ${(!state.view || state.view.kind !== "thread") ? `<button class="tool-btn" data-tool="thread" title="${m.thread && m.thread.id ? "Open thread" : "Start thread"}">🧵</button>` : ""}
          ${mine ? '<button class="tool-btn" data-tool="edit" title="Edit">✏️</button>' : ""}
          ${mine ? '<button class="tool-btn" data-tool="delete" title="Delete">🗑️</button>' : ""}
        </div>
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
  const box = $("messages");
  const empty = box.querySelector(".empty-hint");
  if (empty) empty.remove();
  box.appendChild(buildMsgEl(m));
  if (!bulk) box.scrollTop = box.scrollHeight;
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
  $("sendBtn").disabled = !state.view || !input || input.disabled || busy;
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
          await tryRefresh();
          resolve(await uploadAttachment(file, onProgress, duration, false));
        } catch (e) { reject(e); }
        return;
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

function sendMessage() {
  const input = $("composerInput");
  const content = input.value.trim();
  if (!state.view) return;
  if (state.attachments.some((a) => a.uploading)) {
    toast("Wait for uploads to finish.", "error");
    return;
  }
  const ready = state.attachments.filter((a) => a.url);
  if (!content && !ready.length) return;
  if (content.startsWith("/ai")) { handleAiCommand(content.slice(3).trim(), input); return; }
  if (!state.ws || state.ws.readyState !== 1) { toast("Not connected — retrying…", "error"); return; }
  const payload = { content };
  if (ready.length) payload.attachments = ready.map(attachmentMeta);
  if (state.replyTo) payload.reply_to = state.replyTo.id;
  if (state.view.kind === "channel" || state.view.kind === "thread") {
    wsSend(407, { channel_id: state.view.id, ...payload });
    wsSend(411, { channel_id: state.view.id });
  } else {
    wsSend(604, { dm_id: state.view.id, ...payload });
    wsSend(606, { dm_id: state.view.id });
  }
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
    return `<div class="member" data-uid="${esc(m.id)}"><span class="dot ${statusClass(status)}" title="${esc(statusLabel(status))}" aria-label="${esc(statusLabel(status))}"></span>
      <span style="flex:1;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">${esc(m.username)}</span>${tag}${muted}</div>`;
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
      await api(`/channels/${v.id}/read`, { method: "POST", body: {} });
      if (v.kind === "thread") {
        if (state.unread.threads[v.id]) { delete state.unread.threads[v.id]; loadUnread(); }
      } else if (state.unread.channels[v.id]) {
        delete state.unread.channels[v.id];
        loadUnread();
      }
      renderInboxBadge();
    } else {
      await api(`/dms/${v.id}/read`, { method: "POST", body: {} });
      if (state.unread.dms[v.id]) { delete state.unread.dms[v.id]; loadUnread(); }
      renderInboxBadge();
    }
  } catch { }
}

/* ---------------- websocket ---------------- */

function connectWs() {
  if (state.ws) { try { state.ws.close(); } catch { } state.ws = null; }
  if (!state.access || state.loggedOut) return;
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  const ws = new WebSocket(`${proto}//${location.host}/ws?token=${encodeURIComponent(state.access)}`);
  state.ws = ws;
  // The server restores the status the user last chose when the socket opens.
  ws.onopen = () => {
    wsLog("sys", "socket open · " + location.host);
    updateDevHud();
    hideReconnect();
    loadEvents();
  };
  ws.onmessage = (ev) => {
    wsLog("in", ev.data);
    try { handleWs(JSON.parse(ev.data)); } catch { }
  };
  ws.onerror = () => wsLog("sys", "socket error");
  ws.onclose = (ev) => {
    wsLog("sys", `socket closed · code ${ev.code}${ev.reason ? " · " + ev.reason : ""}`);
    state.ws = null;
    failPendingAi();
    updateDevHud();
    if (!state.loggedOut && state.access) {
      showReconnect("Looking for the server…");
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
    appendMessage(p, false);
    const mine = p.author_id === (state.me && state.me.id);
    const inView = state.view && (
      ((state.view.kind === "channel" || state.view.kind === "thread") && p.channel_id === state.view.id) ||
      (state.view.kind === "dm" && p.dm_id === state.view.id)
    );
    if (!mine && !inView) {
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
    return;
  }

  if (t === 502) {
    const el = document.querySelector(`.msg[data-id="${p.message_id}"]`);
    if (el) el.remove();
    state.seenIds.delete(p.message_id);
    delete state.msgs[p.message_id];
    return;
  }

  if (t === 505 || t === 506) { if (p.message_id) applyReaction(p); return; }
  if (t === 509) { renderSearchResults(p.messages || []); return; }
  if (t === 520 || t === 521) { applyThreadEvent(p); return; }
  if (t === 607) return; // seen receipts — not shown in web yet

  if (t >= 800 && t <= 806) {
    if (window.ChatAppCalls && window.ChatAppCalls.handle) window.ChatAppCalls.handle(t, p, m.request_id);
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

  if (t === 999) { toast(p.message || "Something went wrong", "error"); }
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
  if (inView && !document.hidden) {
    item.read = true;
    api("/users/me/notifications/" + item.id + "/read", { method: "POST", body: {} }).catch(() => { });
  }
  state.notifications.unshift(item);
  renderBell();
  if (!item.read) {
    if (notifPushAllowed(p)) notifyBrowser(item.title, item.body);
    if (["mention", "keyword", "friend_request", "friend_accept", "admin", "system",
      "badge", "weekly_update", "feedback_update"].includes(item.kind)) {
      toast(item.title + (item.body ? " - " + item.body : ""));
    }
  }
}

function renderBell() {
  const unread = state.notifications.filter((n) => !n.read).length;
  const badge = $("bellBadge");
  badge.textContent = String(unread);
  badge.classList.toggle("hidden", unread === 0);
  const panel = $("notifPanel");
  const items = state.notifications.slice(0, 30).map((n) =>
    `<div class="notif-item${n.read ? "" : " unread"}" data-nid="${esc(n.id)}">
       <div class="t">${esc(n.title)}</div>
       ${n.body ? `<div class="b">${esc(n.body)}</div>` : ""}
       <div class="muted tiny">${fmtDate(n.created_at)}</div>
     </div>`
  ).join("");
  panel.innerHTML =
    `<div class="notif-head"><b>Notifications</b>` +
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

/* ---------------- profile card ---------------- */

async function openProfile(userId) {
  if (!userId) return;
  $("profileModal").classList.remove("hidden");
  $("profileBody").innerHTML = '<div class="muted small" style="padding:10px">Loading…</div>';
  try {
    const u = await api("/users/" + userId);
    const isMe = !!(state.me && u.id === state.me.id);
    const status = state.statusById[u.id] || u.status || "offline";
    const badges = window.ChatAppCommunity?.badgesHtml(u.badges || []) || "";
    $("profileBody").innerHTML = `
      <div class="profile-head">
        ${avatarHtml(u.username, u.avatar_url, "")}
        <div class="profile-name">${esc(u.username)}</div>
        <div class="profile-sub"><span class="dot ${statusClass(status)}" title="${esc(statusLabel(status))}"></span> ${esc(statusLabel(status))}${u.custom_status ? " · " + esc(u.custom_status) : ""}</div>
        <div class="profile-actions">
          ${isMe
            ? '<button class="mini" id="pfCommunity">🏅 My badges</button>'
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
}

function settingsProfile() {
  const me = state.me || {};
  const av = me.avatar_url
    ? `<img src="${esc(me.avatar_url.startsWith("http") ? me.avatar_url : location.origin + me.avatar_url)}" alt="">`
    : esc(initial(me.username));
  $("settingsBody").innerHTML = `
    <div class="form-col">
      <div style="display:flex;gap:14px;align-items:center">
        <div class="avatar-preview" id="setAvatarPrev">${av}</div>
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
      $("meName").textContent = state.me.username;
      $("meStatus").textContent = state.me.custom_status || statusLabel(state.me.status);
      toast("Profile saved");
    } catch (e) { toast(friendly(e), "error"); }
  };
  $("setReset").onclick = async () => {
    if (!confirm("Reset your profile to default? This clears your avatar and custom status, and sets you online.")) return;
    try {
      state.me = await api("/users/me/profile/reset", { method: "POST", body: {} });
      $("meName").textContent = state.me.username;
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
      await api("/users/me/password", { method: "POST", body: { old_password: oldp, new_password: np } });
      toast("Password changed");
      $("pwOld").value = ""; $("pwNew").value = ""; $("pwNew2").value = "";
    } catch (e) { toast(friendly(e), "error"); }
  };
}

async function settingsDevices() {
  $("settingsBody").innerHTML = '<div class="muted small" style="padding:8px">Loading…</div>';
  try {
    const token = localStorage.getItem(trustedKey((state.me && state.me.username) || "")) || "";
    const r = await api("/auth/devices?current_token=" + encodeURIComponent(token));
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
    <p class="muted small" style="margin:0">Notifications appear in the bell menu. Browser push only appears while ChatApp is in the background.</p>
    <div class="set-device"><div class="fx">Browser permission: <b>${esc(perm)}</b></div>
      ${perm === "default" ? '<button class="mini" id="notifAsk">Enable</button>' : ""}
      ${perm === "granted" ? '<button class="mini" id="notifTest">Send test</button>' : ""}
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
  if (ask) ask.onclick = async () => { try { await Notification.requestPermission(); } catch { } settingsNotif(); };
  const test = $("notifTest") || $("notifTest2");
  if (test) test.onclick = () => {
    if (!("Notification" in window) || Notification.permission !== "granted") {
      toast("Enable browser notifications first.", "error");
      return;
    }
    try { new Notification("ChatApp", { body: "Notifications are working!", icon: "icons/icon-192.png" }); }
    catch { toast("Couldn't show a notification", "error"); }
  };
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
  adminLoading();
  try {
    const d = await api(`/admin/users/${userId}/detail`);
    const u = d.user;
    $("adminBody").innerHTML = `
      <div class="actions" style="margin-bottom:10px"><button class="mini" id="detailBack">← Back to users</button></div>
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
w("meAvatar", () => openProfile(state.me && state.me.id));
w("communityBtn", () => window.ChatAppCommunity?.open("feedback"));
w("settingsClose", () => $("settingsModal").classList.add("hidden"));
document.querySelectorAll("#settingsTabs .tab").forEach((b) => { b.onclick = () => loadSettingsTab(b.dataset.tab); });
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
  box.classList.toggle("hidden");
  if (!box.dataset.built) {
    box.dataset.built = "1";
    box.innerHTML = "";
    for (const emo of EMOJIS) {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = emo;
      b.onclick = () => {
        const inp = $("composerInput");
        const start = inp.selectionStart ?? inp.value.length;
        inp.value = inp.value.slice(0, start) + emo + inp.value.slice(inp.selectionEnd ?? start);
        inp.focus();
        inp.setSelectionRange(start + emo.length, start + emo.length);
      };
      box.appendChild(b);
    }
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

/* ---------------- start ---------------- */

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
      const reg = await navigator.serviceWorker.register("sw.js?v=34");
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
  const saved = localStorage.getItem("chatapp_refresh");
  if (saved) {
    state.refresh = saved;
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
