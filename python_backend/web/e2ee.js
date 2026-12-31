/*
 * ChatApp end-to-end encryption (DM Olm / Double Ratchet).
 *
 * The Double Ratchet and all key agreement/signature/encryption primitives are
 * provided by the audited Rust `vodozemac` implementation compiled to WASM
 * (vendored under ./vendor/vodozemac). This file only handles device/account
 * storage, key-directory verification, envelope signing and UI-facing glue.
 *
 * Private keys never leave this browser:
 *   - the vodozemac account/session pickles and the local decrypted-message
 *     cache are encrypted with AES-GCM-256 under a non-extractable CryptoKey
 *     kept in IndexedDB;
 *   - only public identity keys, signed prekeys and opaque ciphertext are sent
 *     to the FastAPI server.
 *
 * Storage is per user + browser profile/device. Clearing site data creates a
 * new device identity (old history stays undecryptable on that browser), and
 * one active tab per browser profile is recommended while sending messages.
 */
// The WASM bindings and binary are fetched, SHA-256 pinned and verified before
// execution. Keep these digests in sync whenever the vendored engine changes.
const VENDOR_JS_SHA256 = "b090772de9301f819fc3f701a2ee64ba87dfe938d889ba73cab18383fd3770c8";
const VENDOR_WASM_SHA256 = "b05699476752705a95100a9c54874be89b636bd361497b524b798944b401ba12";
let Account = null;
let Session = null;

const API = "/api/v1";
const PROTOCOL = "olm_v1";
const VERSION = 1;
const DB_NAME = "chatapp-e2ee-v1";
const OTK_BATCH = 10;
const FALLBACK_ROTATE_MS = 7 * 24 * 60 * 60 * 1000;
const MAX_CACHE_ENTRIES = 4000;
const MAX_SESSIONS_PER_PEER = 4;
const MAX_PLAINTEXT_CHARS = 100000;
// Decrypted plaintext is kept only briefly in the encrypted local vault so
// history views survive reloads without retaining plaintext forever.
const DEFAULT_CACHE_TTL_MS = 15 * 60 * 1000;
const DEFAULT_IDLE_LOCK_MS = 20 * 60 * 1000;

let cacheTtlMs = DEFAULT_CACHE_TTL_MS;
let idleLockMs = DEFAULT_IDLE_LOCK_MS;
let lastActivityAt = Date.now();
let locked = false;
let wasmReady = null;
let dbPromise = null;
let db = null;
let user = null;             // {id, username}
let apiFn = null;            // app's api(path, opts) wrapper (handles refresh)
let wrappingKey = null;
let vault = null;
let account = null;
let ready = false;
let initError = "";
let ensurePromise = null;
let opChain = Promise.resolve();
let epoch = 0;

/* ------------------------------------------------------------------ */
/* small encoding / WebCrypto helpers                                  */
/* ------------------------------------------------------------------ */

const encoder = new TextEncoder();
const decoder = new TextDecoder();

function utf8(value) { return encoder.encode(String(value)); }
function b64FromBytes(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let out = "";
  for (let i = 0; i < arr.length; i += 0x8000) {
    out += String.fromCharCode.apply(null, arr.subarray(i, i + 0x8000));
  }
  return btoa(out);
}
function bytesFromB64(value) {
  if (typeof value !== "string" || !value) throw new Error("Invalid base64 value");
  const bin = atob(value);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}
function randomBytes(n) {
  const b = new Uint8Array(n);
  crypto.getRandomValues(b);
  return b;
}
function randomHex(nBytes) {
  return Array.from(randomBytes(nBytes), (b) => b.toString(16).padStart(2, "0")).join("");
}
function toHex(bytes) {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}
async function sha256HexOfBytes(bytes) {
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return toHex(new Uint8Array(digest));
}
function safeError(err, fallback = "Encryption operation failed") {
  if (!err) return fallback;
  const msg = String(err.message || err || "").replace(/\s+/g, " ").trim();
  return (msg || fallback).slice(0, 260);
}

function deviceName() {
  try {
    const ua = navigator.userAgent || "";
    if (/Edg\//.test(ua)) return "Edge browser";
    if (/Chrome\//.test(ua)) return "Chrome browser";
    if (/Firefox\//.test(ua)) return "Firefox browser";
    if (/Safari\//.test(ua)) return "Safari browser";
  } catch { /* ignore */ }
  return "Web browser";
}

/* Canonical strings MUST match app/e2ee.py byte-for-byte. */
function deviceSigningPayload(userId, deviceId, identityKey, signingKey) {
  return ["ChatApp-E2EE-Device-v1", userId, deviceId, identityKey, signingKey].join("\n");
}
function keySigningPayload(userId, deviceId, kind, keyId, publicKey) {
  return ["ChatApp-E2EE-Key-v1", userId, deviceId, kind, keyId, publicKey].join("\n");
}
function envelopeSigningPayload(v) {
  return [
    "ChatApp-E2EE-Envelope-v1",
    PROTOCOL,
    v.dm_id,
    v.message_id,
    v.sender_user_id,
    v.sender_device_id,
    v.recipient_user_id,
    v.recipient_device_id,
    String(v.type),
    String(v.sent_at),
    v.body,
  ].join("\n");
}

function directorySigningPayload(userId, revision, devices, revokedIds) {
  const lines = ["ChatApp-E2EE-Directory-v1", String(userId), String(Number(revision || 0))];
  // Deterministic codepoint ordering (matches Python sorted(), not localeCompare).
  const active = (Array.isArray(devices) ? devices : []).slice().sort((a, b) => {
    const ai = String((a && a.device_id) || "");
    const bi = String((b && b.device_id) || "");
    return ai < bi ? -1 : ai > bi ? 1 : 0;
  });
  for (const d of active) {
    lines.push([
      "device",
      String((d && d.device_id) || ""),
      String((d && d.identity_key) || ""),
      String((d && d.signing_key) || ""),
      String(Number((d && d.key_version) || 1)),
      String((d && d.device_name) || ""),
      String((d && d.device_signature) || ""),
    ].join("\t"));
  }
  const revoked = (Array.isArray(revokedIds) ? revokedIds : []).map(String).sort();
  for (const id of revoked) lines.push("revoked\t" + id);
  return lines.join("\n");
}

async function verifyEd25519(publicKeyB64, signatureB64, payload) {
  if (!crypto || !crypto.subtle) throw new Error("WebCrypto is unavailable");
  const pk = bytesFromB64(publicKeyB64);
  const sig = bytesFromB64(signatureB64);
  if (pk.length !== 32 || sig.length !== 64) return false;
  try {
    const key = await crypto.subtle.importKey("raw", pk, { name: "Ed25519" }, false, ["verify"]);
    return await crypto.subtle.verify({ name: "Ed25519" }, key, sig, utf8(payload));
  } catch (e) {
    // Some older browsers expose WebCrypto but not Ed25519. Fail closed rather
    // than silently accepting unverifiable key material / envelopes.
    throw new Error("This browser cannot verify Ed25519 signatures; use an up-to-date browser.");
  }
}

async function fingerprintForDevice(device) {
  const text = [
    "ChatApp-E2EE-Fingerprint-v1",
    device.user_id || "",
    device.device_id || "",
    device.identity_key || "",
    device.signing_key || "",
  ].join("\n");
  const hash = new Uint8Array(await crypto.subtle.digest("SHA-256", utf8(text)));
  const hex = toHex(hash).slice(0, 32).toUpperCase();
  return (hex.match(/.{1,4}/g) || []).join(" ");
}

/* ------------------------------------------------------------------ */
/* IndexedDB encrypted vault                                           */
/* ------------------------------------------------------------------ */

function openDb() {
  if (db) return Promise.resolve(db);
  if (dbPromise) return dbPromise;
  dbPromise = new Promise((resolve, reject) => {
    if (!window.indexedDB) {
      reject(new Error("IndexedDB is unavailable; secure device key storage cannot be created."));
      return;
    }
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => {
      const d = req.result;
      if (!d.objectStoreNames.contains("keys")) d.createObjectStore("keys");
      if (!d.objectStoreNames.contains("vaults")) d.createObjectStore("vaults");
    };
    req.onsuccess = () => { db = req.result; resolve(db); };
    req.onerror = () => reject(new Error("Could not open secure local storage."));
    req.onblocked = () => reject(new Error("Secure local storage is blocked by another tab."));
  }).catch((e) => { dbPromise = null; throw e; });
  return dbPromise;
}

function idbGet(store, key) {
  return openDb().then((d) => new Promise((resolve, reject) => {
    const tx = d.transaction(store, "readonly");
    const req = tx.objectStore(store).get(key);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error || new Error("Local storage read failed"));
  }));
}
function idbPut(store, key, value) {
  return openDb().then((d) => new Promise((resolve, reject) => {
    const tx = d.transaction(store, "readwrite");
    tx.objectStore(store).put(value, key);
    tx.oncomplete = () => resolve(true);
    tx.onerror = () => reject(tx.error || new Error("Local storage write failed"));
    tx.onabort = () => reject(tx.error || new Error("Local storage write failed"));
  }));
}

async function getWrappingKey() {
  if (wrappingKey) return wrappingKey;
  let key = await idbGet("keys", "vault-wrap-key-v1");
  if (!key) {
    key = await crypto.subtle.generateKey(
      { name: "AES-GCM", length: 256 }, false, ["encrypt", "decrypt"]
    );
    await idbPut("keys", "vault-wrap-key-v1", key);
  }
  wrappingKey = key;
  return wrappingKey;
}

async function persist() {
  if (!vault || !wrappingKey || !user) return;
  pruneDecryptedCache();
  vault.updated_at = Date.now();
  const plain = utf8(JSON.stringify(vault));
  const iv = randomBytes(12);
  const cipher = await crypto.subtle.encrypt({ name: "AES-GCM", iv }, wrappingKey, plain);
  await idbPut("vaults", user.id, {
    version: 2,
    iv: b64FromBytes(iv),
    ciphertext: b64FromBytes(new Uint8Array(cipher)),
    updated_at: Date.now(),
  });
}

function touchVault() {
  lastActivityAt = Date.now();
}

function lockVault(reason = "locked") {
  if (!user) return;
  unloadMemory();
  locked = true;
  initError = "Local encryption vault is locked (" + reason + "). Reload ChatApp to unlock it.";
}

function checkIdleLock() {
  if (!vault || locked) return false;
  if (Date.now() - lastActivityAt > Math.max(5000, Number(idleLockMs) || DEFAULT_IDLE_LOCK_MS)) {
    lockVault("idle timeout");
    return true;
  }
  return false;
}

async function withCrossTabLock(task) {
  if (typeof navigator !== "undefined" && navigator.locks && navigator.locks.request) {
    return navigator.locks.request("chatapp-e2ee-vault-v1", { mode: "exclusive" }, task);
  }
  return task();
}

async function syncVaultFromStorage() {
  if (!user || !wrappingKey || !vault) return;
  let rec = null;
  try { rec = await loadEncryptedVault(); } catch { return; }
  if (!rec) return;
  if (Number(rec.updated_at || 0) <= Number(vault.updated_at || 0)) return;
  try {
    const nextAccount = Account.fromPickle(rec.account_pickle);
    if (account) { try { account.free(); } catch { /* ignore */ } }
    account = nextAccount;
    vault = rec;
    pruneDecryptedCache();
  } catch { /* keep current state if the other tab's vault cannot be opened */ }
}

async function loadEncryptedVault() {
  const rec = await idbGet("vaults", user.id);
  if (!rec) return null;
  let obj;
  try {
    const iv = bytesFromB64(rec.iv);
    const cipher = bytesFromB64(rec.ciphertext);
    const plain = await crypto.subtle.decrypt({ name: "AES-GCM", iv }, wrappingKey, cipher);
    obj = JSON.parse(decoder.decode(new Uint8Array(plain)));
  } catch {
    throw new Error("Could not unlock the local encryption vault. Site data may have changed; do not clear it if you still need old messages.");
  }
  if (!obj || obj.user_id !== user.id || !obj.device_id || !obj.account_pickle) {
    throw new Error("The local encryption vault is invalid.");
  }
  const rawSessions = obj.sessions && typeof obj.sessions === "object" ? obj.sessions : {};
  obj.sessions = {};
  for (const [peerKey, value] of Object.entries(rawSessions)) {
    if (typeof value === "string" && value) {
      // Legacy single-session format (pre multi-session support).
      obj.sessions[peerKey] = [{ p: value, i: "", c: 0 }];
    } else if (Array.isArray(value)) {
      obj.sessions[peerKey] = value
        .filter((entry) => entry && typeof entry.p === "string" && entry.p)
        .map((entry) => ({
          p: entry.p,
          i: typeof entry.i === "string" ? entry.i : "",
          c: Number(entry.c || 0),
        }));
    } else if (value && typeof value.p === "string" && value.p) {
      obj.sessions[peerKey] = [{
        p: value.p,
        i: typeof value.i === "string" ? value.i : "",
        c: Number(value.c || 0),
      }];
    }
  }
  obj.known = obj.known && typeof obj.known === "object" ? obj.known : {};
  obj.decrypted = obj.decrypted && typeof obj.decrypted === "object" ? obj.decrypted : {};
  obj.directory_keys = obj.directory_keys && typeof obj.directory_keys === "object" ? obj.directory_keys : {};
  obj.directory_revisions = obj.directory_revisions && typeof obj.directory_revisions === "object" ? obj.directory_revisions : {};
  obj.directory_fingerprints = obj.directory_fingerprints && typeof obj.directory_fingerprints === "object" ? obj.directory_fingerprints : {};
  obj.directory_baselines = obj.directory_baselines && typeof obj.directory_baselines === "object" ? obj.directory_baselines : {};
  return obj;
}

function pruneDecryptedCache() {
  if (!vault || !vault.decrypted) return;
  const now = Date.now();
  const ttl = Math.max(1000, Number(cacheTtlMs) || DEFAULT_CACHE_TTL_MS);
  for (const [id, entry] of Object.entries(vault.decrypted)) {
    if (!entry || (now - Number(entry.at || 0)) > ttl) delete vault.decrypted[id];
  }
  const ids = Object.keys(vault.decrypted);
  if (ids.length <= MAX_CACHE_ENTRIES) return;
  ids.sort((a, b) => Number(vault.decrypted[a].at || 0) - Number(vault.decrypted[b].at || 0));
  for (const old of ids.slice(0, ids.length - MAX_CACHE_ENTRIES)) {
    delete vault.decrypted[old];
  }
}

function cacheMatchesEnvelope(cached, messageObj) {
  const e = (messageObj && messageObj.e2ee) || {};
  const now = Date.now();
  if (!cached || !cached.dm_id || typeof cached.t !== "string") return false;
  if ((now - Number(cached.at || 0)) > Math.max(1000, Number(cacheTtlMs) || DEFAULT_CACHE_TTL_MS)) return false;
  if (cached.dm_id !== String(messageObj.dm_id || "")) return false;
  if (!cached.author_id || cached.author_id !== String(messageObj.author_id || "")) return false;
  if (!e.message_id || e.message_id !== messageObj.id) return false;
  if (!e.sender_user_id || !e.sender_device_id || !e.sent_at) return false;
  if (cached.sender_user_id && cached.sender_user_id !== e.sender_user_id) return false;
  if (cached.sender_device_id !== e.sender_device_id) return false;
  if (cached.sent_at !== String(e.sent_at)) return false;
  if (cached.recipient_device_id && cached.recipient_device_id !== (vault ? vault.device_id : "")) return false;
  if (cached.envelope_digest) {
    const envs = Array.isArray(e.envelopes) ? e.envelopes : [];
    const mine = envs.find((x) => x && x.recipient_user_id === user.id
      && x.recipient_device_id === (vault ? vault.device_id : ""));
    if (!mine) return false;
    const digest = [String(mine.type), String(mine.body || ""), String(mine.signature || "")].join("|");
    if (cached.envelope_digest !== digest) return false;
  }
  return true;
}

async function verifyCachedMessage(messageObj, cached) {
  const e = messageObj && messageObj.e2ee;
  if (!e || !Array.isArray(e.envelopes)) return false;
  const env = e.envelopes.find((x) => x && x.recipient_user_id === user.id
    && x.recipient_device_id === (vault ? vault.device_id : ""));
  if (!env || typeof env.body !== "string" || typeof env.signature !== "string") return false;
  const signerKey = cached.signer_key
    || (vault.known[keyFor(String(e.sender_user_id || ""), String(e.sender_device_id || ""))] || {}).signing_key;
  if (!signerKey) return false;
  try {
    return await verifyEd25519(
      signerKey,
      env.signature,
      envelopeSigningPayload({
        dm_id: messageObj.dm_id || "",
        message_id: messageObj.id,
        sender_user_id: e.sender_user_id,
        sender_device_id: e.sender_device_id,
        recipient_user_id: user.id,
        recipient_device_id: vault.device_id,
        type: env.type,
        sent_at: String(e.sent_at),
        body: env.body,
      }),
    );
  } catch {
    return false;
  }
}

function freshVault() {
  return {
    version: 1,
    user_id: user.id,
    device_id: randomHex(16),
    device_name: deviceName(),
    account_pickle: "",
    fallback: null,
    sessions: {},
    known: {},
    decrypted: {},
    directory_keys: {},
    directory_revisions: {},
    directory_fingerprints: {},
    directory_baselines: {},
    created_at: Date.now(),
    updated_at: Date.now(),
  };
}

/* ------------------------------------------------------------------ */
/* WASM / identity lifecycle                                           */
/* ------------------------------------------------------------------ */

async function initWasm() {
  if (!wasmReady) {
    wasmReady = (async () => {
      if (!crypto || !crypto.subtle) throw new Error("WebCrypto is unavailable");
      if (!/^[0-9a-f]{64}$/.test(VENDOR_JS_SHA256) || !/^[0-9a-f]{64}$/.test(VENDOR_WASM_SHA256)) {
        throw new Error("Encryption engine integrity pins are missing.");
      }
      const [jsRes, wasmRes] = await Promise.all([
        fetch("./vendor/vodozemac/kinsh_vodozemac_wasm.js", { cache: "no-cache", credentials: "same-origin" }),
        fetch("./vendor/vodozemac/kinsh_vodozemac_wasm_bg.wasm", { cache: "no-cache", credentials: "same-origin" }),
      ]);
      if (!jsRes.ok || !wasmRes.ok) throw new Error("Could not download the encryption engine.");
      const [jsBytes, wasmBytes] = await Promise.all([jsRes.arrayBuffer(), wasmRes.arrayBuffer()]);
      const [jsHash, wasmHash] = await Promise.all([
        sha256HexOfBytes(jsBytes), sha256HexOfBytes(wasmBytes),
      ]);
      if (jsHash !== VENDOR_JS_SHA256) {
        throw new Error("Encryption engine JS failed integrity verification.");
      }
      if (wasmHash !== VENDOR_WASM_SHA256) {
        throw new Error("Encryption engine WASM failed integrity verification.");
      }
      const blobUrl = URL.createObjectURL(new Blob([jsBytes], { type: "text/javascript" }));
      try {
        const mod = await import(blobUrl);
        Account = mod.Account;
        Session = mod.Session;
        if (!Account || !Session || typeof mod.default !== "function") {
          throw new Error("Encryption engine module is incomplete.");
        }
        const wasmResponse = new Response(wasmBytes, {
          status: 200,
          headers: { "Content-Type": "application/wasm" },
        });
        await mod.default({ module_or_path: wasmResponse });
      } finally {
        URL.revokeObjectURL(blobUrl);
      }
      return true;
    })().catch((e) => {
      wasmReady = null;
      throw new Error("Could not load the encryption engine: " + safeError(e));
    });
  }
  return wasmReady;
}

function identityKeys() {
  return JSON.parse(account.identityKeys());
}

function ownKeyRecord() {
  const ids = identityKeys();
  return {
    user_id: user.id,
    device_id: vault.device_id,
    identity_key: ids.curve25519,
    signing_key: ids.ed25519,
    identityKeys: ids,
  };
}

async function prepareKeysAndRegister() {
  const ids = identityKeys();
  // Rotate/generate fallback key when missing or older than a week.
  if (!vault.fallback || !vault.fallback.public_key
      || Date.now() - Number(vault.fallback.created_at || 0) > FALLBACK_ROTATE_MS) {
    account.generateFallbackKey();
    const fb = JSON.parse(account.fallbackKey());
    const entries = Object.entries((fb && fb.curve25519) || {});
    if (entries.length) {
      const [keyId, publicKey] = entries[0];
      vault.fallback = {
        key_id: keyId,
        public_key: publicKey,
        signature: account.sign(keySigningPayload(user.id, vault.device_id, "fallback", keyId, publicKey)),
        created_at: Date.now(),
      };
    }
  }
  // Upload a small fresh batch of signed one-time prekeys on every startup.
  let newOtk = [];
  try {
    const maxBatch = Math.max(1, Math.min(OTK_BATCH, Number(account.maxNumberOfOneTimeKeys()) || OTK_BATCH));
    account.generateOneTimeKeys(maxBatch);
    const otks = JSON.parse(account.oneTimeKeys());
    newOtk = Object.entries((otks && otks.curve25519) || {}).map(([keyId, publicKey]) => ({
      key_id: keyId,
      public_key: publicKey,
      signature: account.sign(keySigningPayload(user.id, vault.device_id, "otk", keyId, publicKey)),
    }));
  } catch {
    // A full pool is fine: existing published keys remain usable.
  }
  try { account.markKeysAsPublished(); } catch { /* ignore */ }
  vault.device_name = vault.device_name || deviceName();
  vault.account_pickle = account.pickle();

  const deviceSig = account.sign(deviceSigningPayload(
    user.id, vault.device_id, ids.curve25519, ids.ed25519
  ));
  const deviceKey = keyFor(user.id, vault.device_id);
  const previousOwn = vault.known[deviceKey];
  if (previousOwn && (previousOwn.identity_key !== ids.curve25519 || previousOwn.signing_key !== ids.ed25519)) {
    // Local account changed (e.g. vault restored from elsewhere). Treat as a
    // new local identity; sessions tied to the old local keys cannot continue.
    vault.sessions = {};
  }
  vault.known[deviceKey] = {
    user_id: user.id,
    device_id: vault.device_id,
    identity_key: ids.curve25519,
    signing_key: ids.ed25519,
    key_version: Number((previousOwn && previousOwn.key_version) || 1),
    verified: true,
    self: true,
    active: true,
    changed: false,
    first_seen_at: (previousOwn && previousOwn.first_seen_at) || Date.now(),
    last_seen_at: Date.now(),
  };
  await persist();

  const body = {
    device_id: vault.device_id,
    identity_key: ids.curve25519,
    signing_key: ids.ed25519,
    device_signature: deviceSig,
    device_name: vault.device_name,
    one_time_keys: newOtk,
  };
  if (vault.fallback && vault.fallback.public_key) {
    body.fallback_key = {
      key_id: vault.fallback.key_id,
      public_key: vault.fallback.public_key,
      signature: vault.fallback.signature,
    };
  }
  const resp = await apiFn("/e2ee/devices", { method: "POST", body });
  if (!resp || !resp.success || !resp.device) {
    throw new Error("The server did not accept this device's encryption keys.");
  }
  const own = vault.known[deviceKey];
  own.key_version = Number(resp.device.key_version || own.key_version || 1);
  if (resp.device.identity_key !== ids.curve25519 || resp.device.signing_key !== ids.ed25519) {
    throw new Error("The server returned different keys for this device.");
  }
  await persist();
}

async function loadAndInitialize() {
  await initWasm();
  if (!crypto || !crypto.subtle) throw new Error("WebCrypto is required for end-to-end encryption.");
  if (locked) throw new Error(initError || "Local encryption vault is locked. Reload ChatApp to unlock it.");
  await openDb();
  await getWrappingKey();
  await withCrossTabLock(async () => {
    vault = await loadEncryptedVault();
    pruneDecryptedCache();
    if (!vault) {
      vault = freshVault();
      account = new Account();
      vault.account_pickle = account.pickle();
    } else {
      try {
        account = Account.fromPickle(vault.account_pickle);
      } catch {
        throw new Error("Could not restore the local encryption identity.");
      }
    }
    await prepareKeysAndRegister();
  });
  touchVault();
}

async function ensure() {
  if (checkIdleLock()) throw new Error(initError || "Local encryption vault is locked.");
  if (ready && vault && account && user) { touchVault(); return getSummary(); }
  if (!user) throw new Error("Sign in before using encrypted messaging.");
  if (!apiFn) throw new Error("Encryption API is not configured.");
  if (locked) throw new Error(initError || "Local encryption vault is locked.");
  if (ensurePromise) return ensurePromise;
  const myEpoch = epoch;
  ensurePromise = (async () => {
    await loadAndInitialize();
    if (myEpoch !== epoch) throw new Error("Signed out during encryption setup.");
    ready = true;
    initError = "";
    return getSummary();
  })().catch((err) => {
    initError = safeError(err, "Encryption setup failed");
    ensurePromise = null;
    throw err;
  });
  return ensurePromise;
}

function unloadMemory() {
  if (account) {
    try { account.free(); } catch { /* ignore */ }
  }
  account = null;
  vault = null;
  wrappingKey = null;
  ready = false;
  ensurePromise = null;
  initError = "";
  opChain = Promise.resolve();
}

function logout() {
  epoch += 1;
  unloadMemory();
  locked = false;
  user = null;
  apiFn = null;
  if (db) {
    try { db.close(); } catch { /* ignore */ }
  }
  db = null;
  dbPromise = null;
}

/* ------------------------------------------------------------------ */
/* sequential operation queue + configuration                          */
/* ------------------------------------------------------------------ */

function enqueue(task) {
  const run = opChain.then(async () => {
    if (checkIdleLock()) throw new Error(initError || "Local encryption vault is locked.");
    return withCrossTabLock(async () => {
      await syncVaultFromStorage();
      if (checkIdleLock()) throw new Error(initError || "Local encryption vault is locked.");
      const result = await task();
      touchVault();
      return result;
    });
  }, async () => {
    return withCrossTabLock(async () => {
      await syncVaultFromStorage();
      const result = await task();
      touchVault();
      return result;
    });
  });
  opChain = run.then(() => undefined, () => undefined);
  return run;
}

function configure(opts = {}) {
  if (typeof opts.api === "function") apiFn = opts.api;
  if (Number(opts.cacheTtlMs) > 0) cacheTtlMs = Math.max(1000, Number(opts.cacheTtlMs));
  if (Number(opts.idleLockMs) > 0) idleLockMs = Math.max(5000, Number(opts.idleLockMs));
  if (opts.user && opts.user.id) {
    const u = { id: String(opts.user.id), username: String(opts.user.username || "") };
    if (!user || user.id !== u.id) {
      unloadMemory();
      locked = false;
      user = u;
      lastActivityAt = Date.now();
    } else {
      user = u;
    }
  }
}

function getSummary() {
  return {
    ready,
    userId: user ? user.id : "",
    deviceId: vault ? vault.device_id : "",
    initError,
  };
}

function keyFor(userId, deviceId) { return String(userId) + "|" + String(deviceId); }

function sessionListFor(peerKey) {
  if (!vault.sessions) vault.sessions = {};
  const current = vault.sessions[peerKey];
  if (Array.isArray(current)) return current;
  const migrated = [];
  if (typeof current === "string" && current) migrated.push({ p: current, i: "", c: 0 });
  else if (current && typeof current.p === "string" && current.p) {
    migrated.push({ p: current.p, i: String(current.i || ""), c: Number(current.c || 0) });
  }
  vault.sessions[peerKey] = migrated;
  return migrated;
}

// Both sides of a peer-device relationship may initiate an Olm session at the
// same time. When that happens we keep both sessions (so both first messages
// and any in-flight messages are decryptable) and deterministically send on the
// session initiated by the lexicographically lower device id. Both devices see
// the same initiator device ids, so they converge on the same session.
function chooseCanonicalSession(list) {
  if (!list || !list.length) return null;
  return list.slice().sort((a, b) => {
    const ai = String(a.i || "");
    const bi = String(b.i || "");
    if (ai !== bi) return ai < bi ? -1 : 1;
    return Number(a.c || 0) - Number(b.c || 0);
  })[0];
}

/* ------------------------------------------------------------------ */
/* identity directory / verification                                   */
/* ------------------------------------------------------------------ */

async function verifyDeviceRecord(device) {
  if (!device || typeof device !== "object") return false;
  const { device_id, identity_key, signing_key, device_signature } = device;
  if (typeof device_id !== "string" || typeof identity_key !== "string"
      || typeof signing_key !== "string" || typeof device_signature !== "string") {
    return false;
  }
  // Owner is passed separately in syncKnownDevice; verify here after fields.
  return true;
}

async function verifyDeviceSignature(userId, device) {
  const ok = await verifyEd25519(
    device.signing_key,
    device.device_signature,
    deviceSigningPayload(userId, device.device_id, device.identity_key, device.signing_key),
  );
  if (!ok) throw new Error("Device identity signature verification failed.");
}

async function verifyKeySignature(userId, device, key) {
  if (!key) return;
  const kind = key.is_fallback ? "fallback" : "otk";
  const ok = await verifyEd25519(
    device.signing_key,
    key.signature,
    keySigningPayload(userId, device.device_id, kind, key.key_id, key.public_key),
  );
  if (!ok) throw new Error("Prekey signature verification failed.");
}

function syncKnownDevice(userId, device, isSelf) {
  if (!vault.known) vault.known = {};
  const key = keyFor(userId, device.device_id);
  const now = Date.now();
  const existing = vault.known[key];
  if (existing && existing.revoked) return "revoked";
  if (!existing) {
    vault.known[key] = {
      user_id: userId,
      device_id: device.device_id,
      identity_key: device.identity_key,
      signing_key: device.signing_key,
      key_version: Number(device.key_version || 1),
      device_name: device.device_name || "",
      verified: !!isSelf,
      self: !!isSelf,
      active: true,
      approved: !!isSelf,
      pending_approval: !isSelf,
      revoked: false,
      changed: false,
      first_seen_at: now,
      last_seen_at: now,
    };
    return "new";
  }
  existing.device_name = device.device_name || existing.device_name || "";
  existing.last_seen_at = now;
  existing.active = true;
  if (existing.identity_key !== device.identity_key || existing.signing_key !== device.signing_key) {
    existing.changed = true;
    existing.verified = false;
    existing.approved = false;
    existing.pending_approval = false;
    existing.pending_identity_key = device.identity_key;
    existing.pending_signing_key = device.signing_key;
    existing.pending_key_version = Number(device.key_version || (Number(existing.key_version || 1) + 1));
    existing.pending_device_name = device.device_name || "";
    existing.changed_at = existing.changed_at || now;
    return "changed";
  }
  // Key matches the pinned one: if a previous pending mismatch reverted, clear it.
  if (existing.changed) {
    existing.changed = false;
    delete existing.pending_identity_key;
    delete existing.pending_signing_key;
    delete existing.pending_key_version;
    delete existing.pending_device_name;
    delete existing.changed_at;
  }
  existing.key_version = Number(device.key_version || existing.key_version || 1);
  if (isSelf) { existing.verified = true; existing.approved = true; existing.pending_approval = false; }
  return "same";
}

async function applySignedDirectory(userId, resp) {
  if (!resp || typeof resp !== "object") throw new Error("The key directory response is invalid.");
  const revision = Number(resp.revision);
  if (!Number.isInteger(revision) || revision < 0) throw new Error("The key directory revision is invalid.");
  const devices = Array.isArray(resp.devices) ? resp.devices : [];
  const revokedIds = Array.isArray(resp.revoked_device_ids) ? resp.revoked_device_ids.map(String) : [];
  const directoryKey = typeof resp.directory_key === "string" ? resp.directory_key : "";
  const signature = typeof resp.directory_signature === "string" ? resp.directory_signature : "";
  if (!directoryKey || !signature) throw new Error("The key directory is not signed by the server.");
  if (resp.config && resp.config.directory_key && resp.config.directory_key !== directoryKey) {
    throw new Error("The key directory signing key metadata does not match.");
  }
  const payload = directorySigningPayload(userId, revision, devices, revokedIds);
  let sigOk = false;
  try {
    sigOk = await verifyEd25519(directoryKey, signature, payload);
  } catch (e) {
    throw new Error(safeError(e, "Could not verify the key directory signature."));
  }
  if (!sigOk) throw new Error("The key directory signature is invalid.");

  if (!vault.directory_keys) vault.directory_keys = {};
  if (!vault.directory_revisions) vault.directory_revisions = {};
  if (!vault.directory_fingerprints) vault.directory_fingerprints = {};
  if (!vault.directory_baselines) vault.directory_baselines = {};
  if (!vault.revoked_device_ids) vault.revoked_device_ids = {};
  const pinnedKey = vault.directory_keys[userId];
  if (pinnedKey && pinnedKey !== directoryKey) {
    throw new Error("The server key-directory signing key changed unexpectedly. Refusing the untrusted directory.");
  }
  vault.directory_keys[userId] = directoryKey;
  const storedRev = Number(vault.directory_revisions[userId] ?? -1);
  if (revision < storedRev) throw new Error("The key directory revision went backwards (rollback rejected).");
  const digest = await crypto.subtle.digest("SHA-256", utf8(payload));
  const digestHex = toHex(new Uint8Array(digest));
  if (revision === storedRev && vault.directory_fingerprints[userId]
      && vault.directory_fingerprints[userId] !== digestHex) {
    throw new Error("Conflicting key directory data for the same revision (rollback rejected).");
  }
  vault.directory_revisions[userId] = revision;
  vault.directory_fingerprints[userId] = digestHex;

  const hadBaseline = !!vault.directory_baselines[userId];
  const priorRevoked = new Set(Array.isArray(vault.revoked_device_ids[userId]) ? vault.revoked_device_ids[userId] : []);
  for (const rid of revokedIds) {
    if (!rid) continue;
    priorRevoked.add(rid);
    const known = vault.known[keyFor(userId, rid)];
    if (known) {
      known.revoked = true;
      known.active = false;
      known.approved = false;
      known.pending_approval = false;
    }
  }
  vault.revoked_device_ids[userId] = Array.from(priorRevoked);

  const seen = new Set();
  let changed = false;
  for (const d of devices) {
    if (!(await verifyDeviceRecord(d))) throw new Error("A device in the key directory is malformed.");
    if (revokedIds.includes(d.device_id) || priorRevoked.has(d.device_id)) {
      throw new Error("A permanently revoked device appeared as active in the key directory.");
    }
    const key = keyFor(userId, d.device_id);
    if (seen.has(key)) throw new Error("The key directory returned a duplicate device.");
    seen.add(key);
    await verifyDeviceSignature(userId, d);
    const prior = vault.known[key];
    if (prior && prior.revoked) throw new Error("A permanently revoked device tried to return.");
    const state = syncKnownDevice(userId, d, userId === user.id);
    const known = vault.known[key];
    if (state === "new") {
      const needsApproval = !known.self && hadBaseline;
      known.approved = !needsApproval;
      known.pending_approval = needsApproval;
      known.verified = !!known.self;
      changed = changed || needsApproval;
    } else if (state === "changed") {
      changed = true;
    } else if (prior && prior.active === false) {
      changed = true;
    }
  }
  // Devices absent from the signed active directory are revoked/replaced.
  // Keep the pinned key so old messages can still be authenticated/decrypted,
  // but exclude them from current security status and future encryption.
  for (const [key, known] of Object.entries(vault.known || {})) {
    if (known && known.user_id === userId && !seen.has(key)) {
      if (known.active !== false) { known.active = false; changed = true; }
      if (known.changed) changed = true;
    }
  }
  vault.directory_baselines[userId] = true;
  return changed;
}

async function refreshPeerDirectoryInternal(userId) {
  const resp = await apiFn(`/e2ee/users/${encodeURIComponent(userId)}/devices`);
  return applySignedDirectory(userId, resp);
}

async function refreshPeerDirectory(userId) {
  if (!userId) return null;
  await ensure();
  return enqueue(async () => {
    await refreshPeerDirectoryInternal(userId);
    await persist();
    return securityFor(userId);
  });
}

function securityFor(userId) {
  const rows = Object.values((vault && vault.known) || {})
    .filter((k) => k.user_id === userId && k.active !== false)
    .map((k) => ({
      user_id: k.user_id,
      device_id: k.device_id,
      identity_key: k.identity_key,
      signing_key: k.signing_key,
      key_version: Number(k.key_version || 1),
      device_name: k.device_name || "",
      verified: !!k.verified,
      self: !!k.self,
      approved: k.approved !== false,
      pending_approval: !!k.pending_approval,
      revoked: !!k.revoked,
      changed: !!k.changed,
      pending_identity_key: k.pending_identity_key || "",
      pending_signing_key: k.pending_signing_key || "",
      pending_key_version: Number(k.pending_key_version || 0),
      first_seen_at: k.first_seen_at || 0,
      last_seen_at: k.last_seen_at || 0,
    }));
  const changed = rows.some((r) => r.changed);
  const pendingApproval = rows.some((r) => r.pending_approval || r.approved === false);
  const hasKeys = rows.length > 0;
  const allVerified = hasKeys && rows.every((r) => r.verified && !r.changed && r.approved !== false);
  const status = !hasKeys ? "no_keys" : changed ? "changed" : pendingApproval ? "pending_approval"
    : allVerified ? "verified" : "unverified";
  return { userId, hasKeys, changed, pendingApproval, verified: allVerified,
    unverified: hasKeys && !allVerified, status, devices: rows };
}

function getPeerSecurity(userId) {
  return securityFor(userId);
}

async function verifyDevice(userId, deviceId, verified = true) {
  await ensure();
  return enqueue(async () => {
    const key = keyFor(userId, deviceId);
    const k = vault.known[key];
    if (!k) throw new Error("Unknown device identity.");
    if (k.revoked) throw new Error("This device was permanently revoked.");
    if (k.changed && verified) throw new Error("Accept the new security key before marking this device verified.");
    k.verified = !!verified;
    if (verified && k.pending_approval) {
      k.approved = true;
      k.pending_approval = false;
    }
    await persist();
    return securityFor(userId);
  });
}

async function approveDevice(userId, deviceId) {
  await ensure();
  return enqueue(async () => {
    const key = keyFor(userId, deviceId);
    const k = vault.known[key];
    if (!k) throw new Error("Unknown device identity.");
    if (k.revoked) throw new Error("This device was permanently revoked.");
    if (k.changed) throw new Error("Accept the changed security key before approving this device.");
    k.approved = true;
    k.pending_approval = false;
    await persist();
    return securityFor(userId);
  });
}

async function acceptKeyChange(userId, deviceId) {
  await ensure();
  return enqueue(async () => {
    const key = keyFor(userId, deviceId);
    const k = vault.known[key];
    if (!k || !k.changed) return securityFor(userId);
    if (k.revoked) throw new Error("This device was permanently revoked.");
    k.identity_key = k.pending_identity_key;
    k.signing_key = k.pending_signing_key;
    k.key_version = Number(k.pending_key_version || Number(k.key_version || 1) + 1);
    k.device_name = k.pending_device_name || k.device_name || "";
    k.changed = false;
    k.approved = true;
    k.pending_approval = false;
    k.verified = false;
    delete k.pending_identity_key;
    delete k.pending_signing_key;
    delete k.pending_key_version;
    delete k.pending_device_name;
    delete k.changed_at;
    // Olm sessions are bound to the old identity key: discard only that
    // device's session so a fresh prekey exchange can establish a new one.
    delete vault.sessions[key];
    await persist();
    return securityFor(userId);
  });
}

function ownDeviceInfo() {
  if (!vault || !account || !user) return null;
  const ids = identityKeys();
  return {
    user_id: user.id,
    device_id: vault.device_id,
    identity_key: ids.curve25519,
    signing_key: ids.ed25519,
    key_version: Number((vault.known[keyFor(user.id, vault.device_id)] || {}).key_version || 1),
    verified: true,
    self: true,
    changed: false,
    device_name: vault.device_name || "",
  };
}

async function getOwnInfo() {
  await ensure();
  const info = ownDeviceInfo();
  return { ...info, fingerprint: await fingerprintForDevice(info) };
}

/* ------------------------------------------------------------------ */
/* encryption                                                          */
/* ------------------------------------------------------------------ */

function dmParticipantIds(dm) {
  if (!dm) return [];
  let ids = [];
  if (Array.isArray(dm.participant_ids)) ids = dm.participant_ids.slice();
  else if (Array.isArray(dm.participants)) ids = dm.participants.map((p) => p && p.id).filter(Boolean);
  if (user && !ids.includes(user.id)) ids.push(user.id);
  return Array.from(new Set(ids.filter((x) => typeof x === "string" && x)));
}

async function encryptDmMessage(dm, text, opts = {}) {
  await ensure();
  if (!dm || !dm.id) throw new Error("Direct message conversation is missing.");
  if (dm.is_group) {
    const err = new Error("Group DMs are not end-to-end encrypted yet. Group messaging will use MLS when enabled.");
    err.code = "GROUP_E2EE_UNSUPPORTED";
    throw err;
  }
  if (typeof text !== "string" || !text.trim()) throw new Error("Message content is empty.");
  if (text.length > MAX_PLAINTEXT_CHARS) throw new Error("Message is too long for encrypted messaging.");
  const ids = dmParticipantIds(dm);
  if (ids.length !== 2 || !ids.includes(user.id)) {
    throw new Error("Encrypted direct messages require exactly two participants.");
  }
  const otherId = ids.find((id) => id !== user.id);
  const replyTo = typeof opts.replyTo === "string" ? opts.replyTo : "";

  return enqueue(async () => {
    const messageId = randomHex(16);
    const sentAt = String(Date.now());
    const own = ownDeviceInfo();

    // Directory lookups are signed, revisioned and never claim prekeys.
    const targetDevices = [];
    const changedLabels = [];
    const pendingLabels = [];
    for (const uid of ids) {
      const resp = await apiFn(`/e2ee/users/${encodeURIComponent(uid)}/devices`);
      await applySignedDirectory(uid, resp);
      const devices = (resp && Array.isArray(resp.devices)) ? resp.devices : [];
      if (!devices.length) {
        const err = new Error(
          uid === user.id
            ? "This browser has no active encryption device. Reload ChatApp to register it."
            : "This person hasn't set up end-to-end encryption yet. Ask them to open ChatApp in a modern web browser first."
        );
        err.code = "NO_E2EE_DEVICES";
        throw err;
      }
      for (const dev of devices) {
        if (!(await verifyDeviceRecord(dev))) throw new Error("The key directory returned a malformed device.");
        await verifyDeviceSignature(uid, dev);
        const known = vault.known[keyFor(uid, dev.device_id)];
        if (!known || known.revoked || known.active === false) {
          throw new Error("The key directory returned a revoked or unknown device.");
        }
        if (known.changed) { changedLabels.push(dev.device_name || dev.device_id.slice(0, 8)); continue; }
        if (known.pending_approval || known.approved === false) {
          pendingLabels.push(dev.device_name || dev.device_id.slice(0, 8));
          continue;
        }
        if (uid === user.id && dev.device_id === vault.device_id) {
          if (dev.identity_key !== own.identity_key || dev.signing_key !== own.signing_key) {
            throw new Error("The server's key for this browser does not match its local identity. Reload to re-register.");
          }
        }
        targetDevices.push({ uid, dev, known });
      }
    }
    if (changedLabels.length) {
      await persist();
      const err = new Error("A security key changed. Open Security details and review it before sending.");
      err.code = "KEY_CHANGED";
      throw err;
    }
    if (pendingLabels.length) {
      await persist();
      const err = new Error("A new device appeared for this conversation. Approve it in Security details before sending.");
      err.code = "NEW_DEVICE_APPROVAL_REQUIRED";
      throw err;
    }
    if (!targetDevices.some((t) => t.uid === user.id && t.dev.device_id === vault.device_id)) {
      const err = new Error("This browser's encryption device was revoked or replaced. Reload ChatApp to register it again.");
      err.code = "UNKNOWN_SENDER_DEVICE";
      throw err;
    }
    if (!targetDevices.some((t) => t.uid === otherId)) {
      const err = new Error("This person has no active encryption device.");
      err.code = "NO_E2EE_DEVICES";
      throw err;
    }

    // Claim a one-time prekey only for a device with no usable Olm session.
    // Established sessions consume zero prekeys.
    for (const target of targetDevices) {
      const { uid, dev } = target;
      const peerKey = keyFor(uid, dev.device_id);
      const list = sessionListFor(peerKey);
      const chosen = chooseCanonicalSession(list);
      let usable = false;
      if (chosen && typeof chosen.p === "string" && chosen.p) {
        let probe = null;
        try { probe = Session.fromPickle(chosen.p); usable = true; }
        catch {
          const idx = list.indexOf(chosen);
          if (idx >= 0) list.splice(idx, 1);
        } finally {
          if (probe) { try { probe.free(); } catch { /* ignore */ } }
        }
      }
      if (usable) continue;
      const claim = await apiFn(
        `/e2ee/users/${encodeURIComponent(uid)}/bundle?device_id=${encodeURIComponent(vault.device_id)}` +
        `&target_device_id=${encodeURIComponent(dev.device_id)}`
      );
      // Verify the signed full directory carried with the claim response.
      const signed = {
        revision: claim && claim.revision,
        devices: (claim && (claim.directory_devices || claim.devices)) || [],
        revoked_device_ids: (claim && claim.revoked_device_ids) || [],
        directory_key: claim && claim.directory_key,
        directory_signature: claim && claim.directory_signature,
      };
      await applySignedDirectory(uid, signed);
      const claimedDev = ((claim && Array.isArray(claim.devices)) ? claim.devices : [])
        .find((d) => d && d.device_id === dev.device_id);
      if (!claimedDev || claimedDev.identity_key !== dev.identity_key
          || claimedDev.signing_key !== dev.signing_key
          || claimedDev.device_signature !== dev.device_signature) {
        throw new Error("The prekey response did not match the signed device directory.");
      }
      await verifyDeviceSignature(uid, claimedDev);
      if (!claimedDev.one_time_key || !claimedDev.one_time_key.public_key) {
        const err = new Error("An encryption device has no available prekeys. Ask that person to reopen ChatApp.");
        err.code = "NO_PREKEYS";
        throw err;
      }
      await verifyKeySignature(uid, claimedDev, claimedDev.one_time_key);
      target.dev = claimedDev;
    }

    const plaintext = JSON.stringify({ v: VERSION, k: "text", t: text, r: replyTo });
    const envelopes = [];
    for (const { uid, dev } of targetDevices) {
      const peerKey = keyFor(uid, dev.device_id);
      const list = sessionListFor(peerKey);
      const chosen = chooseCanonicalSession(list);
      let entry = chosen;
      let session = null;
      if (entry) {
        try { session = Session.fromPickle(entry.p); }
        catch {
          session = null;
          const idx = list.indexOf(entry);
          if (idx >= 0) list.splice(idx, 1);
          entry = null;
        }
      }
      if (!session) {
        if (!dev.one_time_key || !dev.one_time_key.public_key) {
          const err = new Error("An encryption device has no available prekeys. Ask that person to reopen ChatApp.");
          err.code = "NO_PREKEYS";
          throw err;
        }
        try {
          session = account.createOutboundSession(dev.identity_key, dev.one_time_key.public_key);
        } catch {
          throw new Error("Could not start a new encrypted session with one of the recipient's devices.");
        }
        entry = { p: "", i: vault.device_id, c: Date.now() };
        list.push(entry);
      }
      let enc;
      try {
        enc = JSON.parse(session.encrypt(plaintext));
      } catch {
        try { session.free(); } catch { /* ignore */ }
        throw new Error("Encryption failed while preparing the message.");
      }
      if (!enc || (enc.type !== 0 && enc.type !== 1) || typeof enc.body !== "string") {
        try { session.free(); } catch { /* ignore */ }
        throw new Error("The encryption engine returned an invalid envelope.");
      }
      entry.p = session.pickle();
      vault.sessions[peerKey] = list;
      try { session.free(); } catch { /* ignore */ }
      const env = {
        dm_id: dm.id,
        message_id: messageId,
        sender_user_id: user.id,
        sender_device_id: vault.device_id,
        recipient_user_id: uid,
        recipient_device_id: dev.device_id,
        type: enc.type,
        sent_at: sentAt,
        body: enc.body,
      };
      const signature = account.sign(envelopeSigningPayload(env));
      envelopes.push({
        recipient_user_id: uid,
        recipient_device_id: dev.device_id,
        type: enc.type,
        body: enc.body,
        signature,
      });
    }
    vault.account_pickle = account.pickle();
    // The sending device also receives its own ciphertext back over WebSocket,
    // but an Olm session cannot decrypt the messages it authored. Cache only
    // this device's own plaintext in the encrypted local vault so the live echo
    // and later history renders still work; other devices decrypt their own
    // envelopes normally. The entry stays bound to message metadata and is
    // validated again on cache hit.
    const ownEnvelope = envelopes.find((env) =>
      env && env.recipient_user_id === user.id && env.recipient_device_id === vault.device_id);
    vault.decrypted[messageId] = {
      t: text,
      r: replyTo || "",
      dm_id: dm.id,
      author_id: user.id,
      sender_user_id: user.id,
      sender_device_id: vault.device_id,
      recipient_device_id: vault.device_id,
      sent_at: sentAt,
      envelope_digest: ownEnvelope
        ? [String(ownEnvelope.type), String(ownEnvelope.body || ""), String(ownEnvelope.signature || "")].join("|")
        : "",
      signer_key: own.signing_key,
      at: Date.now(),
    };
    pruneDecryptedCache();
    await persist();
    return {
      dm_id: dm.id,
      protocol: PROTOCOL,
      message_id: messageId,
      sender_device_id: vault.device_id,
      sent_at: sentAt,
      reply_to: replyTo,
      envelopes,
    };
  });
}

/* ------------------------------------------------------------------ */
/* decryption                                                          */
/* ------------------------------------------------------------------ */

function markError(messageObj, code, message) {
  if (messageObj) {
    messageObj._e2ee_status = "error";
    messageObj._e2ee_code = code;
    messageObj._e2ee_error = message;
    messageObj._plaintext = "";
    messageObj._e2ee_reply_to = "";
  }
  return { status: "error", code, message };
}

function parsePlaintext(plaintext) {
  let obj;
  try { obj = JSON.parse(plaintext); } catch { throw new Error("Decrypted payload was malformed."); }
  if (!obj || obj.v !== VERSION || obj.k !== "text" || typeof obj.t !== "string") {
    throw new Error("Decrypted payload has an unsupported format.");
  }
  if (obj.t.length > MAX_PLAINTEXT_CHARS) throw new Error("Decrypted message exceeds the supported size.");
  return {
    text: obj.t,
    replyTo: typeof obj.r === "string" ? obj.r.slice(0, 64) : "",
  };
}

async function decryptMessage(messageObj) {
  if (!messageObj || !messageObj.id) return markError(messageObj, "INVALID_MESSAGE", "Invalid message.");
  await ensure();
  return enqueue(async () => {
    if (!vault || !account || !user) return markError(messageObj, "NOT_READY", "Encryption is not ready.");
    // Local decrypted cache lets reloads/history work: Olm forward-secret
    // message keys are intentionally deleted after first use.
    const cached = vault.decrypted[messageObj.id];
    if (cached && typeof cached.t === "string") {
      if (!cacheMatchesEnvelope(cached, messageObj)) {
        return markError(messageObj, "INVALID_ENVELOPE", "Encrypted message metadata does not match the local decrypted cache.");
      }
      if (!(await verifyCachedMessage(messageObj, cached))) {
        return markError(messageObj, "AUTH_FAILED", "Authentication failed: the cached message signature is invalid.");
      }
      messageObj._e2ee_status = "ok";
      messageObj._plaintext = cached.t;
      messageObj._e2ee_reply_to = cached.r || "";
      messageObj._e2ee_error = "";
      return { status: "ok", content: cached.t, cached: true, reply_to: cached.r || "" };
    }

    const e = messageObj.e2ee;
    if (!e || Number(e.version) !== VERSION || e.protocol !== PROTOCOL) {
      return markError(messageObj, "UNSUPPORTED_PROTOCOL", "This message uses an unsupported encryption format.");
    }
    if (e.message_id !== messageObj.id || typeof e.sender_user_id !== "string"
        || typeof e.sender_device_id !== "string" || typeof e.sent_at !== "string") {
      return markError(messageObj, "INVALID_ENVELOPE", "Encrypted metadata is invalid.");
    }
    const sender = e.sender_user_id;
    const senderDevice = e.sender_device_id;
    const peerKey = keyFor(sender, senderDevice);
    let known = vault.known[peerKey];

    if (!known) {
      try {
        await refreshPeerDirectoryInternal(sender);
      } catch {
        return markError(messageObj, "UNKNOWN_SENDER", "Could not verify the sender's encryption identity.");
      }
      known = vault.known[peerKey];
    }
    if (!known) {
      return markError(messageObj, "UNKNOWN_SENDER", "This sender device is not in your verified key directory.");
    }
    if (known.revoked || known.active === false) {
      return markError(messageObj, "DEVICE_REVOKED", "This sender device was revoked and cannot be trusted.");
    }
    if (known.changed) {
      await persist();
      return markError(messageObj, "KEY_CHANGED", "The sender's security key changed. Review and verify it before decrypting.");
    }
    if (known.pending_approval || known.approved === false) {
      return markError(messageObj, "NEW_DEVICE_APPROVAL_REQUIRED",
        "This message is from a new device that must be approved in Security details.");
    }

    const env = (Array.isArray(e.envelopes) ? e.envelopes : []).find((x) =>
      x && x.recipient_user_id === user.id && x.recipient_device_id === vault.device_id
    );
    if (!env) {
      return markError(messageObj, "NO_ENVELOPE", "This message was encrypted for a different device of your account.");
    }
    if (typeof env.body !== "string" || !env.body || typeof env.signature !== "string"
        || (env.type !== 0 && env.type !== 1)) {
      return markError(messageObj, "INVALID_ENVELOPE", "Encrypted envelope is malformed.");
    }
    let sigOk = false;
    try {
      sigOk = await verifyEd25519(
        known.signing_key,
        env.signature,
        envelopeSigningPayload({
          dm_id: messageObj.dm_id || "",
          message_id: messageObj.id,
          sender_user_id: sender,
          sender_device_id: senderDevice,
          recipient_user_id: user.id,
          recipient_device_id: vault.device_id,
          type: env.type,
          sent_at: e.sent_at,
          body: env.body,
        }),
      );
    } catch (err) {
      return markError(messageObj, "VERIFY_UNAVAILABLE", safeError(err, "Could not verify the message signature."));
    }
    if (!sigOk) {
      return markError(messageObj, "AUTH_FAILED", "Authentication failed: the message signature is invalid.");
    }

    let plaintext = null;
    let decryptFail = false;
    const list = sessionListFor(peerKey);
    // Try every session we hold for this peer device. This supports multiple
    // inbound/outbound sessions and out-of-order delivery within each session.
    for (const entry of list) {
      if (!entry || typeof entry.p !== "string" || !entry.p) continue;
      let session = null;
      try {
        session = Session.fromPickle(entry.p);
        const got = session.decrypt(env.type, env.body);
        entry.p = session.pickle();
        plaintext = got;
        try { session.free(); } catch { /* ignore */ }
        break;
      } catch {
        decryptFail = true;
        if (session) { try { session.free(); } catch { /* ignore */ } }
        plaintext = null;
      }
    }
    if (plaintext === null) {
      if (env.type !== 0) {
        return markError(messageObj, "DECRYPT_FAILED",
          decryptFail
            ? "Could not decrypt this message. It may be a replay, tampered, or from an unknown session."
            : "No encrypted session exists for this message.");
      }
      let res = null;
      let sess = null;
      let senderIdentityKey = "";
      let firstPlain = "";
      try {
        res = account.createInboundSession(env.body);
        senderIdentityKey = res.senderIdentityKey;
        firstPlain = res.plaintext;
        sess = res.takeSession();
      } catch {
        if (res) { try { res.free(); } catch { /* ignore */ } }
        return markError(messageObj, "DECRYPT_FAILED",
          "Could not decrypt this message. It may be a replay, tampered, or already used.");
      }
      vault.account_pickle = account.pickle();
      try { res.free(); } catch { /* ignore */ }
      if (senderIdentityKey !== known.identity_key) {
        if (sess) {
          try { sess.free(); } catch { /* ignore */ }
        }
        try { await refreshPeerDirectoryInternal(sender); } catch { /* ignore */ }
        await persist();
        return markError(messageObj, "KEY_CHANGED",
          "The sender's identity key does not match your verified key. Review the key change before decrypting.");
      }
      if (sess) {
        // A fresh prekey from the same peer device supersedes older sessions
        // that device initiated, while retaining a session this device started
        // in case both sides initiated simultaneously.
        const kept = list.filter((e) => e && e.i !== senderDevice).concat([{
          p: sess.pickle(),
          i: senderDevice,
          c: Date.now(),
        }]);
        kept.sort((a, b) => Number(a.c || 0) - Number(b.c || 0));
        while (kept.length > MAX_SESSIONS_PER_PEER) kept.shift();
        vault.sessions[peerKey] = kept;
        try { sess.free(); } catch { /* ignore */ }
      }
      plaintext = firstPlain;
    } else {
      vault.sessions[peerKey] = list;
    }

    let parsed;
    try {
      parsed = parsePlaintext(plaintext);
    } catch (err) {
      vault.account_pickle = account.pickle();
      await persist();
      return markError(messageObj, "MALFORMED", safeError(err, "Decrypted payload was malformed."));
    }
    vault.decrypted[messageObj.id] = {
      t: parsed.text,
      r: parsed.replyTo || "",
      dm_id: messageObj.dm_id || "",
      author_id: messageObj.author_id || sender,
      sender_user_id: sender,
      sender_device_id: senderDevice,
      recipient_device_id: vault.device_id,
      sent_at: String(e.sent_at),
      envelope_digest: [String(env.type), String(env.body || ""), String(env.signature || "")].join("|"),
      signer_key: known.signing_key,
      at: Date.now(),
    };
    pruneDecryptedCache();
    vault.account_pickle = account.pickle();
    await persist();
    messageObj._e2ee_status = "ok";
    messageObj._plaintext = parsed.text;
    messageObj._e2ee_reply_to = parsed.replyTo || "";
    messageObj._e2ee_error = "";
    return { status: "ok", content: parsed.text, cached: false, reply_to: parsed.replyTo || "" };
  });
}

async function forgetMessages(ids) {
  if (!ready || !vault || !Array.isArray(ids) || !ids.length) return;
  return enqueue(async () => {
    let changed = false;
    for (const id of ids) {
      if (id && Object.prototype.hasOwnProperty.call(vault.decrypted || {}, id)) {
        delete vault.decrypted[id];
        changed = true;
      }
    }
    if (changed) await persist();
  });
}

/* Public API exposed to app.js and tests. */
const ChatAppE2EE = {
  configure,
  ensure,
  logout,
  getSummary,
  getDeviceId: () => (vault ? vault.device_id : ""),
  getOwnInfo,
  getPeerSecurity,
  refreshPeerDirectory,
  verifyDevice,
  approveDevice,
  acceptKeyChange,
  lock: () => lockVault("manual lock"),
  fingerprintForDevice,
  encryptDmMessage,
  decryptMessage,
  forgetMessages,
  // diagnostics (never includes private keys or plaintext)
  diagnostics: () => {
    const ids = account ? identityKeys() : null;
    if (vault) pruneDecryptedCache();
    return {
      ready,
      locked,
      userId: user ? user.id : "",
      deviceId: vault ? vault.device_id : "",
      identityKey: ids ? ids.curve25519 : "",
      signingKey: ids ? ids.ed25519 : "",
      sessions: vault ? Object.values(vault.sessions || {}).reduce(
        (count, value) => count + (Array.isArray(value) ? value.length : (value ? 1 : 0)), 0) : 0,
      knownDevices: vault ? Object.keys(vault.known || {}).length : 0,
      cachedMessages: vault ? Object.keys(vault.decrypted || {}).length : 0,
      initError,
    };
  },
};

if (typeof window !== "undefined") {
  for (const evt of ["pointerdown", "keydown", "touchstart", "focus"]) {
    window.addEventListener(evt, () => { touchVault(); }, { passive: true });
  }
  setInterval(() => {
    if (!document.hidden) checkIdleLock();
  }, 30000);
}

export default ChatAppE2EE;
