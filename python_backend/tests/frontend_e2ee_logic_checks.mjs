// Node-based regression checks for pure security logic in web/e2ee.js.
// Runs the real client source in an isolated Function scope; no browser data
// or live server is touched.
import fs from "node:fs";
import path from "node:path";
import assert from "node:assert/strict";
import { fileURLToPath } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const sourcePath = path.resolve(here, "..", "web", "e2ee.js");
let src = fs.readFileSync(sourcePath, "utf8");
assert.ok(src.includes("export default ChatAppE2EE;"), "unexpected e2ee.js export shape");
src = src.replace(/export default ChatAppE2EE;\s*$/, `
globalThis.__E2EE_TEST__ = {
  directorySigningPayload, envelopeSigningPayload, deviceSigningPayload,
  verifyEd25519, applySignedDirectory, securityFor, getPeerSecurity,
  pruneDecryptedCache, cacheMatchesEnvelope, verifyCachedMessage,
  withCrossTabLock, configure, checkIdleLock, lockVault, getSummary,
  initWasm,
  _setVault: (v) => { vault = v; },
  _getVault: () => vault,
  _isLocked: () => locked,
  _setUser: (u) => { user = u; },
  _setCacheTtl: (v) => { cacheTtlMs = v; },
  _setIdle: (v) => { idleLockMs = v; },
  _setLastActivity: (v) => { lastActivityAt = v; },
  _setReady: (v) => { ready = v; },
  _setLocked: (v) => { locked = v; },
  _setWasmReady: (v) => { wasmReady = v; },
};
`);
new Function(src)();
const T = globalThis.__E2EE_TEST__;

const b64 = (buf) => Buffer.from(buf).toString("base64");
const fromB64 = (s) => Buffer.from(s, "base64");
const randomBytes = (n) => crypto.getRandomValues(new Uint8Array(n));
const utf8 = (s) => new TextEncoder().encode(s);

async function genEd() {
  return crypto.subtle.generateKey({ name: "Ed25519" }, true, ["sign", "verify"]);
}
async function rawPub(pair) {
  return b64(await crypto.subtle.exportKey("raw", pair.publicKey));
}
async function signB64(privateKey, payload) {
  const sig = await crypto.subtle.sign("Ed25519", privateKey, utf8(payload));
  return b64(sig);
}

async function makeDevice(userId, id, keys) {
  const identity_key = b64(randomBytes(32));
  const signing_key = await rawPub(keys);
  const device_signature = await signB64(keys.privateKey,
    T.deviceSigningPayload(userId, id, identity_key, signing_key));
  return {
    device_id: id,
    identity_key,
    signing_key,
    device_signature,
    key_version: 1,
    device_name: id,
  };
}

async function makeDirectory(userId, revision, devices, revoked, serverKeys) {
  const payload = T.directorySigningPayload(userId, revision, devices, revoked);
  const directory_key = await rawPub(serverKeys);
  const directory_signature = await signB64(serverKeys.privateKey, payload);
  return {
    user_id: userId,
    revision,
    devices,
    revoked_device_ids: revoked,
    directory_key,
    directory_signature,
  };
}

function freshVault(selfId = "selfdev") {
  return {
    version: 1,
    user_id: "me",
    device_id: selfId,
    device_name: "Test browser",
    account_pickle: "",
    fallback: null,
    sessions: {},
    known: {},
    decrypted: {},
    directory_keys: {},
    directory_revisions: {},
    directory_fingerprints: {},
    directory_baselines: {},
    revoked_device_ids: {},
  };
}

async function expectReject(fn, pattern) {
  let failed = false;
  try {
    await fn();
  } catch (err) {
    failed = true;
    if (pattern) assert.match(String(err && err.message || err), pattern);
  }
  assert.ok(failed, "expected operation to reject");
}

// --- canonical signing payload (must match app/e2ee.py) -------------------
{
  const payload = T.directorySigningPayload(
    "u1", 7,
    [
      { device_id: "b", identity_key: "ib", signing_key: "sb", key_version: 2, device_name: "Bob", device_signature: "db" },
      { device_id: "A", identity_key: "iA", signing_key: "sA", key_version: 1, device_name: "Alice", device_signature: "dA" },
    ],
    ["z", "a"],
  );
  const expected = [
    "ChatApp-E2EE-Directory-v1", "u1", "7",
    ["device", "A", "iA", "sA", "1", "Alice", "dA"].join("\t"),
    ["device", "b", "ib", "sb", "2", "Bob", "db"].join("\t"),
    "revoked\ta", "revoked\tz",
  ].join("\n");
  assert.equal(payload, expected);
}

// --- H-02/H-03: signed directory, TOFU baseline, new-device approval, key change, rollback, revocation
{
  T.configure({ user: { id: "me", username: "me" } });
  T._setUser({ id: "me", username: "me" });
  T._setLocked(false);
  T._setVault(freshVault());
  const serverKeys = await genEd();
  const peer = "peer1";
  const ka = await genEd();
  const kb = await genEd();
  const devA = await makeDevice(peer, "dev-a", ka);
  const devB = await makeDevice(peer, "dev-b", kb);

  // First contact (TOFU baseline): all existing devices are sendable (unverified).
  const d1 = await makeDirectory(peer, 1, [devA], [], serverKeys);
  assert.equal(await T.applySignedDirectory(peer, d1), false);
  let sec = T.securityFor(peer);
  assert.equal(sec.status, "unverified");
  assert.equal(sec.devices.length, 1);
  assert.equal(sec.devices[0].approved, true);
  assert.equal(sec.devices[0].pending_approval, false);

  // A later new device must await explicit approval and blocks normal send status.
  const d2 = await makeDirectory(peer, 2, [devA, devB], [], serverKeys);
  assert.equal(await T.applySignedDirectory(peer, d2), true);
  sec = T.securityFor(peer);
  assert.equal(sec.status, "pending_approval");
  assert.equal(sec.pendingApproval, true);
  const bRow = sec.devices.find((d) => d.device_id === "dev-b");
  assert.equal(bRow.approved, false);
  assert.equal(bRow.pending_approval, true);

  // Same revision with conflicting signed contents is rejected.
  const conflict = await makeDirectory(peer, 2, [devA], [], serverKeys);
  await expectReject(() => T.applySignedDirectory(peer, conflict), /same revision|rollback/i);

  // Key change for a pinned device requires explicit acceptance.
  const ka2 = await genEd();
  const devA2 = await makeDevice(peer, "dev-a", ka2);
  const d3 = await makeDirectory(peer, 3, [devA2, devB], [], serverKeys);
  assert.equal(await T.applySignedDirectory(peer, d3), true);
  sec = T.securityFor(peer);
  assert.equal(sec.status, "changed");
  const changedRow = sec.devices.find((d) => d.device_id === "dev-a");
  assert.equal(changedRow.changed, true);
  assert.equal(changedRow.pending_approval, false);
  assert.equal(changedRow.approved, false);
  assert.equal(changedRow.identity_key, devA.identity_key);
  assert.equal(changedRow.pending_identity_key, devA2.identity_key);

  // Rollback to an older signed revision is rejected.
  await expectReject(() => T.applySignedDirectory(peer, d1), /backwards|rollback/i);

  // Revocation tombstones are permanent and cannot be resurrected.
  const d4 = await makeDirectory(peer, 4, [devA2], ["dev-b"], serverKeys);
  assert.equal(await T.applySignedDirectory(peer, d4), true);
  sec = T.securityFor(peer);
  assert.equal(sec.devices.some((d) => d.device_id === "dev-b"), false);
  const knownB = T._getVault().known[`${peer}|dev-b`];
  assert.equal(knownB.revoked, true);
  const d5 = await makeDirectory(peer, 5, [devA2, devB], [], serverKeys);
  await expectReject(() => T.applySignedDirectory(peer, d5), /revoked.*appeared|revoked.*return/i);
  const d6 = await makeDirectory(peer, 5, [devA2, devB], [], serverKeys);
  await expectReject(() => T.applySignedDirectory(peer, d6), /revoked/i);

  // Directory signed by a different server key is rejected after key pinning.
  const rogueKeys = await genEd();
  const rogue = await makeDirectory(peer, 6, [devA2], ["dev-b"], rogueKeys);
  await expectReject(() => T.applySignedDirectory(peer, rogue), /signing key changed/i);

  // Tampered signature / device signature / malformed directory fails closed.
  const badSig = { ...d4, revision: 7, directory_signature: d4.directory_signature };
  const d7 = await makeDirectory(peer, 7, [devA2], ["dev-b"], serverKeys);
  d7.directory_signature = badSig.directory_signature;
  await expectReject(() => T.applySignedDirectory(peer, d7), /signature is invalid/i);
  const badDev = { ...devA2, device_id: "dev-c", device_signature: devB.device_signature };
  const d8 = await makeDirectory(peer, 8, [badDev], ["dev-b"], serverKeys);
  await expectReject(() => T.applySignedDirectory(peer, d8), /Device identity signature/i);
  await expectReject(() => T.applySignedDirectory(peer, { ...d8, directory_key: "" }), /not signed/i);
}

// --- M-02/M-03: decrypted cache TTL and cached envelope verification --------
{
  T.configure({ user: { id: "me", username: "me" } });
  T._setUser({ id: "me", username: "me" });
  T._setLocked(false);
  const now = Date.now();
  T._setCacheTtl(1000);
  T._setVault({
    ...freshVault(),
    decrypted: {
      expired: { dm_id: "dm1", at: now - 5000, t: "old plaintext" },
      fresh: { dm_id: "dm1", at: now, t: "fresh plaintext" },
    },
  });
  T.pruneDecryptedCache();
  assert.equal(T._getVault().decrypted.expired, undefined);
  assert.ok(T._getVault().decrypted.fresh);

  const deviceKeys = await genEd();
  const signingKey = await rawPub(deviceKeys);
  const env = {
    recipient_user_id: "me",
    recipient_device_id: "selfdev",
    type: 0,
    body: "opaque-ciphertext",
  };
  const messageObj = {
    id: "m1",
    dm_id: "dm1",
    author_id: "peer1",
    e2ee: {
      message_id: "m1",
      sender_user_id: "peer1",
      sender_device_id: "dev-a",
      sent_at: "2026-12-28T00:00:00.000Z",
      envelopes: [env],
    },
  };
  env.signature = await signB64(deviceKeys.privateKey, T.envelopeSigningPayload({
    dm_id: "dm1", message_id: "m1", sender_user_id: "peer1", sender_device_id: "dev-a",
    recipient_user_id: "me", recipient_device_id: "selfdev", type: 0,
    sent_at: "2026-12-28T00:00:00.000Z", body: env.body,
  }));
  const cached = {
    dm_id: "dm1", author_id: "peer1", t: "hello", recipient_device_id: "selfdev",
    sender_user_id: "peer1", sender_device_id: "dev-a",
    sent_at: "2026-12-28T00:00:00.000Z",
    at: Date.now(), signer_key: signingKey,
    envelope_digest: `0|${env.body}|${env.signature}`,
  };
  assert.equal(T.cacheMatchesEnvelope(cached, messageObj), true);
  assert.equal(await T.verifyCachedMessage(messageObj, cached), true);

  // Metadata mismatch (forged author/device/envelope) rejects cache reuse.
  assert.equal(T.cacheMatchesEnvelope({ ...cached, sender_device_id: "dev-evil" }, messageObj), false);
  assert.equal(T.cacheMatchesEnvelope({ ...cached, envelope_digest: "0|other|sig" }, messageObj), false);
  assert.equal(T.cacheMatchesEnvelope({ ...cached, dm_id: "other" }, messageObj), false);
  assert.equal(await T.verifyCachedMessage(messageObj, { ...cached, signer_key: await rawPub(await genEd()) }), false);
  const tamperedEnvelope = {
    ...messageObj, e2ee: { ...messageObj.e2ee, envelopes: [{ ...env, body: "tampered" }] },
  };
  assert.equal(await T.verifyCachedMessage(tamperedEnvelope, cached), false);
}

// --- M-04: cross-tab lock + M-02 idle lock ----------------------------------
{
  let requestedName = "";
  let requestedMode = "";
  const prevNavigator = Object.getOwnPropertyDescriptor(globalThis, "navigator");
  try {
    Object.defineProperty(globalThis, "navigator", {
      configurable: true,
      value: {
        locks: {
          request: async (name, opts, task) => {
            requestedName = name;
            requestedMode = opts && opts.mode;
            return await task();
          },
        },
      },
    });
    const value = await T.withCrossTabLock(async () => 12345);
    assert.equal(value, 12345);
    assert.equal(requestedName, "chatapp-e2ee-vault-v1");
    assert.equal(requestedMode, "exclusive");
  } finally {
    if (prevNavigator) Object.defineProperty(globalThis, "navigator", prevNavigator);
  }

  T.configure({ user: { id: "idle-user", username: "idle-user" } });
  T._setUser({ id: "idle-user", username: "idle-user" });
  T._setVault(freshVault("selfdev2"));
  T._setLocked(false);
  T._setReady(true);
  T._setIdle(5000);
  T._setLastActivity(Date.now());
  assert.equal(T.checkIdleLock(), false);
  T._setLastActivity(Date.now() - 60000);
  assert.equal(T.checkIdleLock(), true);
  assert.equal(T._isLocked(), true);
  assert.equal(T.getSummary().ready, false);
  assert.equal(T._getVault(), null);
}

// --- H-07: tampered vendored engine bytes are rejected before execution -----
{
  T._setWasmReady(null);
  const originalFetch = globalThis.fetch;
  let calls = 0;
  try {
    globalThis.fetch = async () => {
      calls += 1;
      const tampered = new Uint8Array([1, 2, 3, 4, 5]);
      return new Response(tampered, { status: 200 });
    };
    await expectReject(() => T.initWasm(), /integrity|tamper|hash|encryption engine/i);
    assert.ok(calls >= 1, "initWasm did not fetch pinned vendor bytes");
  } finally {
    globalThis.fetch = originalFetch;
    T._setWasmReady(null);
  }
}

console.log("FRONTEND_E2EE_LOGIC_OK");
