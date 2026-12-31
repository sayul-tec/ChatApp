/* ChatApp web calls — 1:1 WebRTC voice / video / screen share.
   Signaling rides the ordinary chat socket (types 800-806 relayed by the server).
   Built on the MDN "perfect negotiation" pattern; the callee is the polite peer. */
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const CA = () => window.ChatApp;
  const RING_TIMEOUT = 35000;
  const INC_TIMEOUT = 45000;
  const ICE = {
    iceServers: [
      { urls: ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"] },
      { urls: "stun:stun.cloudflare.com:3478" },
    ],
    iceCandidatePoolSize: 10,
  };

  let pc = null;
  let localStream = null;
  let camTrack = null;
  let screenTrack = null;
  let videoSender = null;

  let callId = "";
  let peer = null;
  let role = "";
  let polite = false;
  let wantVideo = false;
  let wantShare = false;
  let active = false;
  let connected = false;
  let pendingIce = [];
  let pendingRemoteSdp = null;
  let remoteSet = false;
  let makingOffer = false;
  let ignoreOffer = false;
  let isSettingRemoteAnswerPending = false;
  let calleeMayOffer = false;
  let offerPending = false;
  let ringTimer = null;
  let incTimer = null;
  let incInvite = null;
  let timerInt = null;
  let callStart = 0;
  let ringAudio = null;

  const flags = { mic: true, cam: false, screen: false };
  // Assume the peer's camera is on until their first state message arrives;
  // otherwise a healthy video call briefly claims the camera is off.
  let peerFlags = { mic: true, cam: true, screen: false };

  /* ---------- small UI helpers ---------- */

  function setText(t) { const el = $("callStateText"); if (el) el.textContent = t; }
  function showBar() { const el = $("callBar"); if (el) el.classList.remove("hidden"); }
  function hideBar() { const el = $("callBar"); if (el) el.classList.add("hidden"); }
  function peerName() { return peer ? peer.username : "…"; }

  function updateFlagsUI() {
    const m = $("callMute"), c = $("callCam"), s = $("callShare");
    if (m) m.classList.toggle("off", !flags.mic);
    if (c) c.classList.toggle("off", !flags.cam && !flags.screen);
    if (s) s.classList.toggle("off", !flags.screen);
    if (connected) {
      let t = "In call";
      if (peerFlags.mic === false) t += " · their mic is off";
      if (peerFlags.screen) t += " · they're sharing their screen";
      else if (peerFlags.cam === false && wantVideo) t += " · their camera is off";
      setText(t);
    }
  }

  function startTimer() {
    if (timerInt) return;
    callStart = Date.now();
    timerInt = setInterval(() => {
      const s = Math.floor((Date.now() - callStart) / 1000);
      const el = $("callTimer");
      if (el) el.textContent = String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
    }, 1000);
  }

  function resetFlags() {
    flags.mic = true; flags.cam = false; flags.screen = false;
    peerFlags = { mic: true, cam: true, screen: false };
  }

  function ringtone(on) {
    try {
      if (!on) {
        if (ringAudio) { clearInterval(ringAudio.int); try { ringAudio.ctx.close(); } catch { } ringAudio = null; }
        return;
      }
      if (ringAudio) return;
      const Ctx = window.AudioContext || window.webkitAudioContext;
      if (!Ctx) return;
      const ctx = new Ctx();
      const beep = () => {
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        o.frequency.value = 880;
        g.gain.value = 0.07;
        o.connect(g); g.connect(ctx.destination);
        o.start();
        setTimeout(() => { try { o.stop(); } catch { } }, 320);
      };
      beep();
      const int = setInterval(beep, 1600);
      ringAudio = { ctx, int };
    } catch { }
  }

  /* ---------- media ---------- */

  async function startMedia(video) {
    if (localStream) return;
    const wantCam = !!video;
    try {
      localStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: wantCam });
    } catch (e) {
      if (!wantCam) throw e;
      // A missing or busy camera must not stop a voice call.
      try {
        localStream = await navigator.mediaDevices.getUserMedia({ audio: true, video: false });
        CA().toast("Camera unavailable - continuing with audio");
      } catch {
        throw e;
      }
    }
    camTrack = localStream.getVideoTracks()[0] || null;
    flags.cam = !!camTrack;
    flags.mic = true;
    const lt = $("callLocal");
    if (lt && camTrack) {
      lt.srcObject = new MediaStream([camTrack]);
      lt.classList.add("live");
    }
  }

  async function sendOffer() {
    if (!pc || makingOffer) return;
    if (pc.signalingState !== "stable") { offerPending = true; return; }
    offerPending = false;
    try {
      makingOffer = true;
      await pc.setLocalDescription();
      if (peer && callId) {
        CA().wsSend(804, { to_user_id: peer.id, call_id: callId, description: pc.localDescription });
      }
    } catch (e) {
      console.warn("call offer error", e);
    } finally {
      makingOffer = false;
    }
  }

  function createPc() {
    if (pc) return;
    pc = new RTCPeerConnection(ICE);
    // The callee answers the caller's first offer. Letting it create its own
    // offer here causes glare, and some browsers (notably Safari) cannot
    // recover from that even with rollback. The callee can offer later when
    // it adds a camera or screen track.
    calleeMayOffer = role !== "callee";
    for (const track of localStream.getTracks()) {
      const sender = pc.addTrack(track, localStream);
      if (track.kind === "video") videoSender = sender;
    }
    pc.ontrack = (ev) => {
      const rt = $("callRemote");
      if (!rt) return;
      if (!rt.srcObject) rt.srcObject = new MediaStream();
      rt.srcObject.addTrack(ev.track);
      if (ev.track.kind === "video") rt.classList.add("live");
    };
    pc.onicecandidate = ({ candidate }) => {
      if (candidate && peer) CA().wsSend(805, { to_user_id: peer.id, call_id: callId, candidate });
    };
    pc.onicecandidateerror = (ev) => {
      // Restrictive networks often reject STUN/TURN while host candidates
      // still connect. Keep this diagnostic out of the user-facing UI.
      console.warn("ICE server error", ev.url || "", ev.errorText || ev.errorCode || "");
    };
    pc.onnegotiationneeded = () => {
      if (role === "callee" && !calleeMayOffer) return;
      sendOffer();
    };
    pc.onconnectionstatechange = () => {
      if (!pc) return;
      const s = pc.connectionState;
      if (s === "connected") {
        connected = true;
        if (ringTimer) { clearTimeout(ringTimer); ringTimer = null; }
        startTimer();
        updateFlagsUI();
        sendState();
        if (wantShare && !screenTrack) startShare().catch(() => { });
      } else if (s === "failed" || s === "closed") {
        endCall("Call failed - the network blocked the audio path", true);
      } else if (s === "disconnected") {
        setText("Reconnecting…");
        setTimeout(() => { if (pc && pc.connectionState === "disconnected") endCall("Connection lost", true); }, 8000);
      }
    };
    if (pendingRemoteSdp) {
      const description = pendingRemoteSdp;
      pendingRemoteSdp = null;
      setTimeout(() => onSdp({ description, from_user_id: peer && peer.id }), 0);
    }
  }

  async function onSdp(p) {
    if (!p.description) return;
    if (p.call_id && callId && p.call_id !== callId) return;
    if (!pc) { pendingRemoteSdp = p.description; return; }
    const description = p.description;
    const readyForOffer = !makingOffer && (pc.signalingState === "stable" || isSettingRemoteAnswerPending);
    const offerCollision = description.type === "offer" && !readyForOffer;
    ignoreOffer = !polite && offerCollision;
    if (ignoreOffer) return;
    if (offerCollision && polite) {
      try { await pc.setLocalDescription({ type: "rollback" }); } catch { }
    }
    isSettingRemoteAnswerPending = description.type === "answer";
    try {
      await pc.setRemoteDescription(description);
      remoteSet = true;
      isSettingRemoteAnswerPending = false;
      flushIce();
      if (description.type === "offer") {
        await pc.setLocalDescription();
        if (peer && callId) {
          CA().wsSend(804, { to_user_id: peer.id, call_id: callId, description: pc.localDescription });
        }
      }
      if (offerPending) {
        offerPending = false;
        setTimeout(sendOffer, 0);
      }
    } catch (e) {
      remoteSet = false;
      isSettingRemoteAnswerPending = false;
      CA().toast("Call setup problem: " + (e.message || e), "error");
    }
  }

  async function onIce(p) {
    if (p.call_id && callId && p.call_id !== callId) return;
    if (!p.candidate) return;
    if (!pc || !remoteSet) { pendingIce.push(p.candidate); return; }
    try { await pc.addIceCandidate(p.candidate); }
    catch (e) { if (!ignoreOffer) console.warn("ICE error", e); }
  }

  function flushIce() {
    if (!pc) return;
    for (const c of pendingIce.splice(0)) {
      try { pc.addIceCandidate(c); } catch { }
    }
  }

  /* ---------- call lifecycle ---------- */

  async function invite(video, share) {
    if (active) return;
    if (window.ChatAppVoice && typeof window.ChatAppVoice.inCall === "function" && window.ChatAppVoice.inCall()) {
      CA().toast("Leave the group call before starting a 1:1 call", "error");
      return;
    }
    const target = CA().currentDmPeer();
    if (!target) { CA().toast("Calls need an open 1:1 conversation", "error"); return; }
    peer = target;
    role = "caller";
    polite = false;
    wantVideo = !!video;
    wantShare = !!share;
    callId = "call-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 8);
    active = true; connected = false;
    resetFlags();
    $("callPeerName").textContent = peer.username;
    $("callTimer").textContent = "";
    setText(video ? "Video calling…" : "Ringing…");
    showBar();
    updateButtons();
    try {
      // A screen-share call starts with audio only; the screen track is added
      // before dialing so the first offer already contains it.
      await startMedia(share ? false : video);
    } catch {
      CA().toast(share ? "Microphone permission denied" : "Microphone/camera permission denied", "error");
      endCall("", true);
      return;
    }
    if (share) {
      try {
        await startShare(true);
      } catch (e) {
        const cancelled = e && e.name === "NotAllowedError";
        CA().toast(cancelled ? "Screen share canceled" : "Screen sharing is not available in this browser", "error");
        endCall("", true);
        return;
      }
    }
    CA().wsSend(800, { to_user_id: peer.id, call_id: callId, video: !!video, share: !!share });
    ringTimer = setTimeout(() => { if (!connected) endCall("No answer", true); }, RING_TIMEOUT);
  }

  function onIncoming(p) {
    const from = { id: p.from_user_id, username: p.from_username || "Someone" };
    if (active || (window.ChatAppVoice && typeof window.ChatAppVoice.inCall === "function" && window.ChatAppVoice.inCall())) {
      CA().wsSend(802, { to_user_id: from.id, call_id: p.call_id || "", reason: "busy" });
      return;
    }
    incInvite = { peer: from, callId: p.call_id || ("call-" + Date.now().toString(36)), video: !!p.video };
    $("callIncTitle").textContent = p.video ? "Incoming video call" : "Incoming voice call";
    $("callIncSub").textContent = from.username + " is calling you…";
    $("callIncoming").classList.remove("hidden");
    ringtone(true);
    incTimer = setTimeout(() => declineIncoming(false), INC_TIMEOUT);
  }

  async function acceptIncoming() {
    if (!incInvite) return;
    const inv = incInvite;
    incInvite = null;
    if (incTimer) { clearTimeout(incTimer); incTimer = null; }
    ringtone(false);
    $("callIncoming").classList.add("hidden");
    peer = inv.peer;
    callId = inv.callId;
    role = "callee";
    polite = true;
    wantVideo = inv.video;
    wantShare = false;
    active = true; connected = false;
    resetFlags();
    $("callPeerName").textContent = peer.username;
    $("callTimer").textContent = "";
    setText("Connecting…");
    showBar();
    updateButtons();
    try {
      await startMedia(wantVideo);
    } catch {
      CA().wsSend(802, { to_user_id: peer.id, call_id: callId, reason: "media_error" });
      CA().toast("Microphone/camera permission denied", "error");
      cleanup();
      return;
    }
    CA().wsSend(801, { to_user_id: peer.id, call_id: callId });
    createPc();
  }

  function declineIncoming(send) {
    if (!incInvite) return;
    const inv = incInvite;
    incInvite = null;
    if (incTimer) { clearTimeout(incTimer); incTimer = null; }
    ringtone(false);
    $("callIncoming").classList.add("hidden");
    if (send !== false) CA().wsSend(802, { to_user_id: inv.peer.id, call_id: inv.callId, reason: "declined" });
  }

  function onAccept(p) {
    if (!active || role !== "caller") return;
    if (p.call_id && callId && p.call_id !== callId) return;
    if (peer && p.from_user_id && p.from_user_id !== peer.id) return;
    if (ringTimer) { clearTimeout(ringTimer); ringTimer = null; }
    setText("Connecting…");
    createPc(); // adding tracks fires negotiationneeded -> offer goes out
  }

  function onDecline(p) {
    if (!active) return;
    if (p.call_id && p.call_id !== callId) return;
    if (peer && p.from_user_id && p.from_user_id !== peer.id) return;
    endCall((p.from_username || "They") + " declined the call", false);
  }

  function onEnd(p) {
    const activeId = callId || (incInvite && incInvite.callId) || "";
    if (p.call_id && activeId && p.call_id !== activeId) return;
    const fromId = p.from_user_id || "";
    if (incInvite && fromId === incInvite.peer.id) { // caller hung up while ringing
      declineIncoming(false);
      setText("");
      return;
    }
    if (peer && fromId === peer.id) endCall("Call ended", false);
  }

  function onState(p) {
    if (!active) return;
    if (p.call_id && p.call_id !== callId) return;
    if (peer && p.from_user_id && p.from_user_id !== peer.id) return;
    peerFlags = { mic: p.mic !== false, cam: p.cam !== false, screen: !!p.screen };
    updateFlagsUI();
  }

  function endCall(statusMsg, tellPeer) {
    if (tellPeer && peer && callId) CA().wsSend(803, { to_user_id: peer.id, call_id: callId });
    cleanup();
    if (statusMsg) CA().toast(statusMsg);
  }

  function cleanup() {
    if (ringTimer) { clearTimeout(ringTimer); ringTimer = null; }
    if (incTimer) { clearTimeout(incTimer); incTimer = null; }
    if (timerInt) { clearInterval(timerInt); timerInt = null; }
    ringtone(false);
    const inc = $("callIncoming");
    if (inc) inc.classList.add("hidden");
    if (pc) {
      try {
        pc.onicecandidate = null; pc.ontrack = null; pc.onnegotiationneeded = null; pc.onconnectionstatechange = null;
        pc.close();
      } catch { }
      pc = null;
    }
    if (localStream) for (const tr of localStream.getTracks()) { try { tr.stop(); } catch { } }
    localStream = null;
    camTrack = null;
    videoSender = null;
    if (screenTrack) { try { screenTrack.stop(); } catch { } }
    screenTrack = null;
    const rt = $("callRemote");
    if (rt) { rt.srcObject = null; rt.classList.remove("live"); }
    const lt = $("callLocal");
    if (lt) { lt.srcObject = null; lt.classList.remove("live"); }
    const tm = $("callTimer");
    if (tm) tm.textContent = "";
    active = false; connected = false;
    callId = ""; peer = null; role = ""; polite = false;
    wantVideo = false; wantShare = false;
    pendingIce = []; pendingRemoteSdp = null; remoteSet = false; makingOffer = false; ignoreOffer = false; isSettingRemoteAnswerPending = false;
    calleeMayOffer = false; offerPending = false;
    resetFlags();
    updateFlagsUI();
    hideBar();
    setText("Ringing…");
    updateButtons();
  }

  /* ---------- in-call toggles ---------- */

  function sendState() {
    if (peer && callId) {
      CA().wsSend(806, { to_user_id: peer.id, call_id: callId, mic: flags.mic, cam: flags.cam, screen: flags.screen });
    }
  }

  function toggleMic() {
    if (!localStream) return;
    const track = localStream.getAudioTracks()[0];
    if (!track) return;
    track.enabled = !track.enabled;
    flags.mic = track.enabled;
    updateFlagsUI();
    sendState();
  }

  async function toggleCam() {
    if (!active) return;
    if (screenTrack) {
      CA().toast("Stop sharing your screen before turning on the camera", "error");
      return;
    }
    if (!camTrack) {
      try {
        const s = await navigator.mediaDevices.getUserMedia({ video: true });
        camTrack = s.getVideoTracks()[0];
        localStream.addTrack(camTrack);
        if (pc) {
          calleeMayOffer = true;
          videoSender = pc.addTrack(camTrack, localStream);
          if (role === "callee") sendOffer();
        }
        const lt = $("callLocal");
        if (lt) { lt.srcObject = new MediaStream([camTrack]); lt.classList.add("live"); }
      } catch {
        CA().toast("Camera permission denied", "error");
        return;
      }
    } else {
      camTrack.enabled = !camTrack.enabled;
    }
    flags.cam = camTrack.enabled;
    updateFlagsUI();
    sendState();
  }

  async function startShare() {
    if (screenTrack) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      throw new Error("Screen sharing is not supported in this browser");
    }
    const s = await navigator.mediaDevices.getDisplayMedia({ video: true });
    const track = s.getVideoTracks()[0];
    if (!track) throw new Error("No screen track was selected");
    screenTrack = track;
    screenTrack.onended = () => endShare();
    if (pc) {
      if (videoSender) {
        try { await videoSender.replaceTrack(screenTrack); } catch { }
      } else {
        calleeMayOffer = true;
        videoSender = pc.addTrack(screenTrack, new MediaStream([screenTrack]));
        if (role === "callee") sendOffer();
      }
    } else if (localStream) {
      // Before the peer connection exists the track belongs to the local
      // stream, so createPc() puts it in the very first offer.
      localStream.addTrack(screenTrack);
    }
    const lt = $("callLocal");
    if (lt) { lt.srcObject = new MediaStream([screenTrack]); lt.classList.add("live"); }
    flags.screen = true;
    updateFlagsUI();
    sendState();
  }

  function endShare() {
    if (!screenTrack) return;
    const track = screenTrack;
    try { track.stop(); } catch { }
    if (!pc && localStream) { try { localStream.removeTrack(track); } catch { } }
    screenTrack = null;
    if (videoSender) {
      if (camTrack) {
        videoSender.replaceTrack(camTrack);
      } else if (pc) {
        try { pc.removeTrack(videoSender); } catch { }
        videoSender = null;
        calleeMayOffer = true;
        if (role === "callee") sendOffer();
      }
    }
    const lt = $("callLocal");
    if (lt) {
      if (camTrack) lt.srcObject = new MediaStream([camTrack]);
      else { lt.srcObject = null; lt.classList.remove("live"); }
    }
    flags.screen = false;
    updateFlagsUI();
    sendState();
  }

  function toggleScreen() {
    if (!active) return;
    if (screenTrack) endShare();
    else startShare().catch(() => CA().toast("Screen sharing is not available in this browser", "error"));
  }

  /* ---------- buttons + exports ---------- */

  function updateButtons() {
    let canCall = false;
    try {
      canCall = !!(CA() && typeof CA().currentDmPeer === "function" && CA().currentDmPeer());
    } catch { }
    const wrap = $("callButtons");
    const inVoice = !!(window.ChatAppVoice && typeof window.ChatAppVoice.inCall === "function" && window.ChatAppVoice.inCall());
    if (wrap) wrap.classList.toggle("hidden", !canCall || active || inVoice);
    // The same actions live in the mobile "more" menu. Hide them outside a
    // 1:1 DM so tapping them cannot lead to a dead end.
    for (const el of document.querySelectorAll('[data-mobile-action$="-call"]')) {
      el.classList.toggle("hidden", !canCall || active || inVoice);
    }
  }

  function handle(t, p) {
    try {
      if (t === 800) {
        if (p.from_user_id) { onIncoming(p); return; }
        if (!p.delivered && active && role === "caller") {
          if (p.call_id && callId && p.call_id !== callId) return;
          CA().toast(peerName() + " can't take the call (offline, or using the desktop app)", "error");
          endCall("", false);
        }
        return;
      }
      if (t === 801) { onAccept(p); return; }
      if (t === 802) { onDecline(p); return; }
      if (t === 803) { onEnd(p); return; }
      if (t === 804) { if (peer && p.from_user_id === peer.id) onSdp(p); return; }
      if (t === 805) { if (peer && p.from_user_id === peer.id) onIce(p); return; }
      if (t === 806) { onState(p); return; }
    } catch (e) {
      console.warn("call error", e);
    }
  }

  function wire() {
    const vb = $("callVoiceBtn"); if (vb) vb.onclick = () => invite(false, false);
    const cb = $("callVideoBtn"); if (cb) cb.onclick = () => invite(true, false);
    const sb = $("callScreenBtn"); if (sb) sb.onclick = () => invite(true, true);
    const ab = $("callAccept"); if (ab) ab.onclick = acceptIncoming;
    const db = $("callDecline"); if (db) db.onclick = () => declineIncoming(true);
    const hb = $("callHangup"); if (hb) hb.onclick = () => endCall("Call ended", true);
    const mb = $("callMute"); if (mb) mb.onclick = toggleMic;
    const cbb = $("callCam"); if (cbb) cbb.onclick = toggleCam;
    const sbb = $("callShare"); if (sbb) sbb.onclick = toggleScreen;
    updateButtons();
  }

  window.ChatAppCalls = { handle, updateButtons, invite, endCall, isActive: () => active };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire);
  else wire();
})();
