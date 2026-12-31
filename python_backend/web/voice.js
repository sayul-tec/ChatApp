/* ChatApp group voice calls — drop-in server voice channels (WebRTC mesh).
   Signaling and room presence ride the chat WebSocket (types 840-847).
   1:1 calls remain in call.js; only one call type can be active per tab. */
"use strict";

(function () {
  const $ = (id) => document.getElementById(id);
  const CA = () => window.ChatApp;
  const ICE = {
    iceServers: [
      { urls: ["stun:stun.l.google.com:19302", "stun:stun1.l.google.com:19302"] },
      { urls: "stun:stun.cloudflare.com:3478" },
    ],
    iceCandidatePoolSize: 10,
  };
  const JOIN_TIMEOUT = 10000;

  let active = false;
  let joining = false;
  let roomReady = false;
  let channelId = "";
  let channelName = "";
  let callId = "";
  let localStream = null;
  let camTrack = null;
  let screenTrack = null;
  let localTile = null;
  let localVideoEl = null;
  let timerInt = null;
  let callStart = 0;
  let joinSeq = 0;
  let joinTimer = null;
  let pendingJoinRid = "";

  const flags = { mic: true, cam: false, screen: false };
  // Other people in this room: user_id -> participant info from the server.
  const participants = new Map();
  // One RTCPeerConnection per remote participant (mesh topology).
  const peers = new Map();

  const myId = () => (CA() && CA().state && CA().state.me && CA().state.me.id) || "";
  const activeVideoTrack = () => screenTrack || camTrack || null;

  /* ---------- small UI helpers ---------- */

  function setStatus(text) {
    const el = $("voiceStatusText");
    if (el) el.textContent = text;
  }

  function showBar() {
    const el = $("voiceBar");
    if (el) el.classList.remove("hidden");
  }

  function hideBar() {
    const el = $("voiceBar");
    if (el) el.classList.add("hidden");
  }

  function updateTimer() {
    const el = $("voiceTimer");
    if (!el || !callStart) return;
    const s = Math.max(0, Math.floor((Date.now() - callStart) / 1000));
    el.textContent = String(Math.floor(s / 60)).padStart(2, "0") + ":" + String(s % 60).padStart(2, "0");
  }

  function startTimer() {
    stopTimer();
    callStart = Date.now();
    updateTimer();
    timerInt = setInterval(updateTimer, 1000);
  }

  function stopTimer() {
    if (timerInt) { clearInterval(timerInt); timerInt = null; }
    callStart = 0;
    const el = $("voiceTimer");
    if (el) el.textContent = "00:00";
  }

  function updateControls() {
    const m = $("voiceMute"), c = $("voiceCam"), s = $("voiceShare");
    if (m) m.classList.toggle("off", !flags.mic);
    if (c) c.classList.toggle("off", !flags.cam && !flags.screen);
    if (s) s.classList.toggle("off", !flags.screen);
    const title = $("voiceChannelName");
    if (title) title.textContent = channelName || "Voice channel";
  }

  function updateStatus() {
    if (!active) return;
    if (!roomReady) { setStatus("Connecting…"); return; }
    const total = 1 + participants.size;
    setStatus(total + (total === 1 ? " person in call" : " people in call"));
  }

  function refreshChannelUi() {
    try {
      if (CA() && typeof CA().renderChannels === "function") CA().renderChannels();
      if (window.ChatAppCalls && typeof window.ChatAppCalls.updateButtons === "function") window.ChatAppCalls.updateButtons();
    } catch { }
  }

  function fillAvatar(el, name, url) {
    if (!el) return;
    el.textContent = "";
    if (url) {
      const img = document.createElement("img");
      img.alt = "";
      img.src = url;
      el.appendChild(img);
    } else {
      const initial = String(name || "?").trim().charAt(0) || "?";
      el.textContent = initial.toUpperCase();
    }
  }

  function toneFor(name) {
    let h = 0;
    for (const ch of String(name || "?")) h = (h * 31 + ch.charCodeAt(0)) % 360;
    return h;
  }

  function buildTile(name, avatarUrl, uid, isLocal) {
    const tile = document.createElement("div");
    tile.className = "voice-tile" + (isLocal ? " local" : "");
    if (uid) tile.dataset.uid = uid;

    const avatar = document.createElement("div");
    avatar.className = "voice-tile-avatar";
    avatar.style.background = `hsl(${toneFor(name)} 42% 24%)`;
    fillAvatar(avatar, name, avatarUrl);

    const video = document.createElement("video");
    video.autoplay = true;
    video.playsInline = true;
    video.muted = !!isLocal;
    video.setAttribute("playsinline", "");

    const nameEl = document.createElement("div");
    nameEl.className = "voice-name";
    nameEl.textContent = name || "Someone";

    const badges = document.createElement("div");
    badges.className = "voice-badges";

    tile.appendChild(avatar);
    tile.appendChild(video);
    tile.appendChild(nameEl);
    tile.appendChild(badges);
    return { tile, avatar, video, nameEl, badges };
  }

  function ensureLocalTile() {
    if (localTile) return;
    const grid = $("voiceGrid");
    if (!grid) return;
    const me = (CA() && CA().state && CA().state.me) || {};
    const built = buildTile((me.username || "You") + " (you)", me.avatar_url || "", myId(), true);
    localTile = built.tile;
    localVideoEl = built.video;
    localTile._nameEl = built.nameEl;
    localTile._badges = built.badges;
    grid.appendChild(localTile);
    updateLocalTile();
  }

  function updateLocalTile() {
    if (!localTile) return;
    const track = activeVideoTrack();
    const show = !!track && (flags.screen || flags.cam);
    if (show && localVideoEl) {
      const current = localVideoEl.srcObject && localVideoEl.srcObject.getVideoTracks &&
        localVideoEl.srcObject.getVideoTracks()[0];
      if (current !== track) localVideoEl.srcObject = new MediaStream([track]);
      try { localVideoEl.play().catch(() => { }); } catch { }
    } else if (localVideoEl) {
      localVideoEl.srcObject = null;
    }
    localTile.classList.toggle("video-on", show);
    localTile.classList.toggle("screen-on", !!(flags.screen && screenTrack));
    localTile.classList.toggle("mic-off", !flags.mic);
    const badges = localTile._badges;
    if (badges) {
      badges.textContent = (flags.mic ? "🎙" : "🔇") + (flags.cam ? " 📷" : "") + (flags.screen ? " 🖥" : "");
      badges.title = [
        flags.mic ? "Mic on" : "Mic muted",
        flags.cam ? "Camera on" : "Camera off",
        flags.screen ? "Sharing screen" : "",
      ].filter(Boolean).join(" · ");
    }
  }

  function updatePeerTile(peer) {
    if (!peer || peer.closed || !peer.tile) return;
    const info = participants.get(peer.id) || {};
    const show = !!peer.hasVideo && (!!info.screen || !!info.cam);
    peer.tile.classList.toggle("video-on", show);
    peer.tile.classList.toggle("screen-on", !!info.screen);
    peer.tile.classList.toggle("mic-off", info.mic === false);
    if (peer.nameEl) peer.nameEl.textContent = info.username || peer.username || "Someone";
    if (peer.avatarEl) fillAvatar(peer.avatarEl, info.username || peer.username, info.avatar_url || "");
    if (peer.badgesEl) {
      const badges = [info.mic === false ? "🔇" : "🎙"];
      if (info.cam) badges.push("📷");
      if (info.screen) badges.push("🖥");
      if (peer.status === "disconnected" || peer.status === "failed") badges.push("⚠");
      peer.badgesEl.textContent = badges.join(" ");
      peer.badgesEl.title = [
        info.mic === false ? "Mic muted" : "Mic on",
        info.cam ? "Camera on" : "",
        info.screen ? "Sharing screen" : "",
        peer.status === "disconnected" || peer.status === "failed" ? "Connection issue" : "",
      ].filter(Boolean).join(" · ");
    }
    if (peer.videoEl) {
      const current = peer.videoEl.srcObject;
      if (current !== peer.stream) peer.videoEl.srcObject = peer.stream;
    }
  }

  function renderTiles() {
    for (const peer of peers.values()) updatePeerTile(peer);
    updateLocalTile();
    updateStatus();
  }

  /* ---------- media ---------- */

  async function acquireAudio() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("Microphone is not available in this browser");
    }
    return navigator.mediaDevices.getUserMedia({ audio: true, video: false });
  }

  function stopLocalMedia() {
    if (screenTrack) {
      try { screenTrack.onended = null; screenTrack.stop(); } catch { }
      screenTrack = null;
    }
    camTrack = null;
    if (localStream) {
      for (const track of localStream.getTracks()) { try { track.stop(); } catch { } }
      localStream = null;
    }
    if (localVideoEl) { try { localVideoEl.srcObject = null; } catch { } }
  }

  /* ---------- signaling ---------- */

  function sendSignal(toUserId, signal) {
    if (!active || !channelId) return;
    CA().wsSend(846, {
      channel_id: channelId,
      call_id: callId,
      to_user_id: toUserId,
      signal,
    });
  }

  function sendState() {
    if (!active || !channelId) return;
    CA().wsSend(845, {
      channel_id: channelId,
      mic: flags.mic,
      cam: flags.cam,
      screen: flags.screen,
    });
  }

  async function negotiatePeer(peer) {
    if (!active || !peer || peer.closed || !peer.pc) return;
    if (peer.makingOffer || peer.pc.signalingState !== "stable") return;
    peer.makingOffer = true;
    try {
      await peer.pc.setLocalDescription();
      if (!peer.closed && peer.pc.localDescription) {
        sendSignal(peer.id, { type: "description", description: peer.pc.localDescription });
      }
    } catch (e) {
      console.warn("voice offer error", e);
    } finally {
      peer.makingOffer = false;
    }
  }

  function flushIce(peer) {
    if (!peer || !peer.pc) return;
    for (const candidate of peer.pendingIce.splice(0)) {
      try { peer.pc.addIceCandidate(candidate).catch(() => { }); } catch { }
    }
  }

  async function handleDescription(peer, description) {
    if (!peer || peer.closed || !description || !description.type) return;
    try {
      const readyForOffer = !peer.makingOffer &&
        (peer.pc.signalingState === "stable" || peer.isSettingRemoteAnswerPending);
      const offerCollision = description.type === "offer" && !readyForOffer;
      peer.ignoreOffer = !peer.polite && offerCollision;
      if (peer.ignoreOffer) return;
      if (offerCollision && peer.polite) {
        try { await peer.pc.setLocalDescription({ type: "rollback" }); } catch { }
      }
      peer.isSettingRemoteAnswerPending = description.type === "answer";
      await peer.pc.setRemoteDescription(description);
      peer.isSettingRemoteAnswerPending = false;
      peer.remoteSet = true;
      flushIce(peer);
      if (description.type === "offer") {
        await peer.pc.setLocalDescription();
        if (!peer.closed && peer.pc.localDescription) {
          sendSignal(peer.id, { type: "description", description: peer.pc.localDescription });
        }
      }
    } catch (e) {
      peer.isSettingRemoteAnswerPending = false;
      peer.remoteSet = !!(peer.pc && peer.pc.remoteDescription);
      console.warn("voice signal error", e);
    }
  }

  function handleCandidate(peer, candidate) {
    if (!peer || peer.closed || !candidate) return;
    if (peer.pc && peer.pc.remoteDescription && peer.pc.remoteDescription.type) {
      peer.pc.addIceCandidate(candidate).catch((e) => {
        if (!peer.ignoreOffer) console.warn("voice ICE error", e);
      });
    } else {
      peer.pendingIce.push(candidate);
    }
  }

  /* ---------- peers ---------- */

  function removePeer(id) {
    const peer = peers.get(id);
    if (!peer) return;
    peer.closed = true;
    try {
      if (peer.pc) {
        peer.pc.onicecandidate = null;
        peer.pc.ontrack = null;
        peer.pc.onnegotiationneeded = null;
        peer.pc.onconnectionstatechange = null;
        peer.pc.close();
      }
    } catch { }
    try { if (peer.videoEl) peer.videoEl.srcObject = null; } catch { }
    try { if (peer.tile) peer.tile.remove(); } catch { }
    peers.delete(id);
  }

  function makePeer(info, initiator) {
    const pc = new RTCPeerConnection(ICE);
    const peer = {
      id: info.user_id,
      username: info.username || "Someone",
      initiator: !!initiator,
      polite: !initiator,
      pc,
      makingOffer: false,
      ignoreOffer: false,
      isSettingRemoteAnswerPending: false,
      remoteSet: false,
      pendingIce: [],
      hasVideo: false,
      closed: false,
      status: "connecting",
      videoSender: null,
      stream: new MediaStream(),
    };

    const built = buildTile(peer.username, info.avatar_url || "", peer.id, false);
    peer.tile = built.tile;
    peer.avatarEl = built.avatar;
    peer.videoEl = built.video;
    peer.nameEl = built.nameEl;
    peer.badgesEl = built.badges;
    peer.videoEl.srcObject = peer.stream;

    if (localStream) {
      for (const track of localStream.getAudioTracks()) {
        pc.addTrack(track, localStream);
      }
      const vt = activeVideoTrack();
      if (vt) peer.videoSender = pc.addTrack(vt, localStream);
    }

    pc.onicecandidate = ({ candidate }) => {
      if (candidate && active && !peer.closed) {
        sendSignal(peer.id, { type: "candidate", candidate });
      }
    };
    pc.ontrack = (ev) => {
      if (peer.closed) return;
      peer.stream.addTrack(ev.track);
      if (ev.track.kind === "video") peer.hasVideo = true;
      try { peer.videoEl.play().catch(() => { }); } catch { }
      updatePeerTile(peer);
    };
    pc.onnegotiationneeded = () => {
      if (!peer.closed && (peer.initiator || peer.remoteSet)) negotiatePeer(peer);
    };
    pc.onconnectionstatechange = () => {
      if (peer.closed || !peer.pc) return;
      peer.status = pc.connectionState;
      if (pc.connectionState === "failed") {
        try { pc.restartIce(); } catch { }
      } else if (pc.connectionState === "disconnected") {
        setTimeout(() => {
          if (!peer.closed && peer.pc && peer.pc.connectionState === "disconnected") {
            try { peer.pc.restartIce(); } catch { }
          }
        }, 2500);
      }
      updatePeerTile(peer);
    };

    return peer;
  }

  function ensurePeer(info, initiator) {
    let peer = peers.get(info.user_id);
    if (peer) return peer;
    peer = makePeer(info, initiator);
    peers.set(info.user_id, peer);
    const grid = $("voiceGrid");
    if (grid) grid.appendChild(peer.tile);
    updatePeerTile(peer);
    if (initiator) setTimeout(() => negotiatePeer(peer), 0);
    return peer;
  }

  /* ---------- room events ---------- */

  function clearRoomState() {
    for (const id of Array.from(peers.keys())) removePeer(id);
    peers.clear();
    participants.clear();
    const grid = $("voiceGrid");
    if (grid) grid.innerHTML = "";
    localTile = null;
    localVideoEl = null;
  }

  function onRoom(p) {
    if (!active || p.channel_id !== channelId) return;
    if (joinTimer) { clearTimeout(joinTimer); joinTimer = null; }
    pendingJoinRid = "";
    roomReady = true;
    if (p.name) channelName = p.name;
    if (p.call_id) callId = p.call_id;

    // Rebuild from the authoritative snapshot (normally empty on first join).
    for (const id of Array.from(peers.keys())) removePeer(id);
    peers.clear();
    participants.clear();
    const grid = $("voiceGrid");
    if (grid) grid.innerHTML = "";
    localTile = null;
    localVideoEl = null;

    ensureLocalTile();
    const self = myId();
    for (const info of (p.participants || [])) {
      if (!info || !info.user_id || info.user_id === self) continue;
      participants.set(info.user_id, info);
      // Existing members will see our join and initiate an offer. We answer
      // as the polite peer; later track changes use perfect negotiation.
      ensurePeer(info, false);
    }
    updateControls();
    renderTiles();
    refreshChannelUi();
  }

  function onParticipantJoin(p) {
    if (!active || p.channel_id !== channelId) return;
    const info = p.participant;
    if (!info || !info.user_id || info.user_id === myId()) return;
    if (peers.has(info.user_id)) removePeer(info.user_id);
    participants.set(info.user_id, info);
    ensurePeer(info, true);
    renderTiles();
  }

  function onParticipantLeave(p) {
    if (!active || p.channel_id !== channelId) return;
    const userId = p.user_id || "";
    if (userId && userId === myId()) {
      leaveLocal("", false);
      return;
    }
    participants.delete(userId);
    removePeer(userId);
    renderTiles();
  }

  function onParticipantState(p) {
    if (!active || p.channel_id !== channelId) return;
    const info = participants.get(p.user_id);
    if (!info) return;
    info.mic = p.mic !== false;
    info.cam = !!p.cam;
    info.screen = !!p.screen;
    const peer = peers.get(p.user_id);
    if (peer) updatePeerTile(peer);
  }

  function onSignal(p) {
    if (!active || p.channel_id !== channelId) return;
    if (p.call_id && callId && p.call_id !== callId) return;
    const fromId = p.from_user_id || "";
    if (!fromId || fromId === myId()) return;
    let info = participants.get(fromId);
    if (!info) {
      info = {
        user_id: fromId,
        username: p.from_username || "Someone",
        avatar_url: "",
        mic: true,
        cam: false,
        screen: false,
      };
      participants.set(fromId, info);
    }
    let peer = peers.get(fromId);
    if (!peer) peer = ensurePeer(info, false);
    const signal = p.signal || {};
    if (signal.type === "description" && signal.description) {
      handleDescription(peer, signal.description);
    } else if (signal.type === "candidate" && signal.candidate) {
      handleCandidate(peer, signal.candidate);
    }
  }

  /* ---------- lifecycle ---------- */

  function cleanupCall() {
    if (joinTimer) { clearTimeout(joinTimer); joinTimer = null; }
    pendingJoinRid = "";
    stopTimer();
    clearRoomState();
    stopLocalMedia();
    stopScreenSilently();
    active = false;
    joining = false;
    roomReady = false;
    channelId = "";
    channelName = "";
    callId = "";
    flags.mic = true; flags.cam = false; flags.screen = false;
    hideBar();
    updateControls();
    setStatus("Connecting…");
    refreshChannelUi();
  }

  function stopScreenSilently() {
    if (screenTrack) {
      try { screenTrack.onended = null; screenTrack.stop(); } catch { }
      screenTrack = null;
    }
    flags.screen = false;
  }

  function leaveLocal(message, sendLeave) {
    const wasActive = active;
    const cid = channelId;
    if (joining) { joinSeq += 1; joining = false; }
    if (!wasActive && !localStream) {
      cleanupCall();
      return;
    }
    cleanupCall();
    if (sendLeave && wasActive && cid) {
      try { CA().wsSend(841, { channel_id: cid }); } catch { }
    }
    if (message) CA().toast(message);
  }

  function leave(message) {
    leaveLocal(message || "Left voice channel", true);
  }

  async function join(id) {
    if (!id) return;
    if (active && channelId === id) return;
    if (joining) return;
    if (window.ChatAppCalls && typeof window.ChatAppCalls.isActive === "function" && window.ChatAppCalls.isActive()) {
      CA().toast("Finish your current call before joining a voice channel", "error");
      return;
    }
    const appState = CA().state || {};
    if (!appState.ws || appState.ws.readyState !== 1) {
      CA().toast("Still connecting - try again in a moment", "error");
      return;
    }

    const findChannel = () => {
      if (appState.channels) {
        const direct = appState.channels.find((c) => c.id === id);
        if (direct) return direct;
      }
      for (const list of Object.values(appState.serverChannels || {})) {
        const found = (list || []).find((c) => c.id === id);
        if (found) return found;
      }
      return null;
    };
    const ch = findChannel();
    if (!ch) { CA().toast("Voice channel not found", "error"); return; }
    if (ch.type !== 1) { CA().toast("That is not a voice channel", "error"); return; }

    if (active) leaveLocal("", true);
    joining = true;
    const seq = ++joinSeq;

    let stream = null;
    try {
      stream = await acquireAudio();
    } catch (e) {
      if (seq === joinSeq) joining = false;
      CA().toast("Microphone permission denied", "error");
      return;
    }
    if (seq !== joinSeq) {
      for (const track of stream.getTracks()) { try { track.stop(); } catch { } }
      return;
    }

    localStream = stream;
    camTrack = null;
    screenTrack = null;
    flags.mic = true; flags.cam = false; flags.screen = false;
    active = true;
    joining = false;
    roomReady = false;
    channelId = id;
    channelName = ch.name || "Voice channel";
    callId = "voice:" + id;

    ensureLocalTile();
    showBar();
    startTimer();
    updateControls();
    renderTiles();
    refreshChannelUi();

    const rid = CA().wsSend(840, {
      channel_id: id,
      mic: true,
      cam: false,
      screen: false,
    });
    if (!rid) {
      leaveLocal("Could not join the voice channel - reconnecting", false);
      return;
    }
    pendingJoinRid = rid;
    if (joinTimer) clearTimeout(joinTimer);
    joinTimer = setTimeout(() => {
      if (active && channelId === id && !roomReady) {
        leaveLocal("Could not join the voice channel", false);
      }
    }, JOIN_TIMEOUT);
  }

  /* ---------- in-call toggles ---------- */

  function toggleMic() {
    if (!active || !localStream) return;
    const track = localStream.getAudioTracks()[0];
    if (!track) return;
    track.enabled = !track.enabled;
    flags.mic = track.enabled;
    updateLocalTile();
    updateControls();
    sendState();
  }

  async function publishVideoTrack(track) {
    const tasks = [];
    for (const peer of peers.values()) {
      if (peer.closed || !peer.pc) continue;
      if (peer.videoSender) {
        tasks.push(Promise.resolve(peer.videoSender.replaceTrack(track)).catch(() => { }));
      } else {
        try {
          peer.videoSender = peer.pc.addTrack(track, localStream);
          if (peer.initiator || peer.remoteSet) negotiatePeer(peer);
        } catch { }
      }
    }
    if (tasks.length) await Promise.all(tasks);
  }

  async function toggleCam() {
    if (!active) return;
    if (screenTrack) {
      CA().toast("Stop sharing your screen before turning on the camera", "error");
      return;
    }
    if (!camTrack) {
      try {
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) throw new Error("unsupported");
        const s = await navigator.mediaDevices.getUserMedia({ video: true });
        camTrack = s.getVideoTracks()[0] || null;
        if (!camTrack) return;
        localStream.addTrack(camTrack);
        flags.cam = true;
        await publishVideoTrack(camTrack);
      } catch {
        CA().toast("Camera permission denied", "error");
        return;
      }
    } else {
      camTrack.enabled = !camTrack.enabled;
      flags.cam = camTrack.enabled;
      // The track stays published while off so re-enabling needs no
      // renegotiation; peers hide it from the state flag we send.
    }
    updateLocalTile();
    updateControls();
    sendState();
  }

  function endShare() {
    if (!screenTrack) return;
    const track = screenTrack;
    screenTrack = null;
    try { track.onended = null; track.stop(); } catch { }
    flags.screen = false;
    for (const peer of peers.values()) {
      if (peer.closed || !peer.pc || !peer.videoSender) continue;
      if (camTrack) {
        try { peer.videoSender.replaceTrack(camTrack).catch(() => { }); } catch { }
      } else {
        try { peer.pc.removeTrack(peer.videoSender); } catch { }
        peer.videoSender = null;
        if (peer.initiator || peer.remoteSet) negotiatePeer(peer);
      }
    }
    updateLocalTile();
    updateControls();
    sendState();
  }

  async function startShare() {
    if (!active) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getDisplayMedia) {
      throw new Error("Screen sharing is not supported in this browser");
    }
    const s = await navigator.mediaDevices.getDisplayMedia({ video: true });
    const track = s.getVideoTracks()[0];
    if (!track) throw new Error("No screen track was selected");
    screenTrack = track;
    screenTrack.onended = () => endShare();
    flags.screen = true;
    await publishVideoTrack(screenTrack);
    updateLocalTile();
    updateControls();
    sendState();
  }

  function toggleScreen() {
    if (!active) return;
    if (screenTrack) { endShare(); return; }
    startShare().catch((e) => {
      const cancelled = e && (e.name === "NotAllowedError" || e.name === "AbortError");
      CA().toast(cancelled ? "Screen share canceled" : "Screen sharing is not available in this browser", "error");
    });
  }

  /* ---------- websocket bridge ---------- */

  function handle(t, p, requestId) {
    try {
      if (t === 842) { onRoom(p); return; }
      if (t === 843) { onParticipantJoin(p); return; }
      if (t === 844) { onParticipantLeave(p); return; }
      if (t === 845) { onParticipantState(p); return; }
      if (t === 846) { onSignal(p); return; }
    } catch (e) {
      console.warn("voice error", e);
    }
  }

  function handleError(p, requestId) {
    if (pendingJoinRid && requestId && requestId === pendingJoinRid) {
      leaveLocal("", false);
    }
  }

  function onSocketClose() {
    if (active || joining || localStream) leaveLocal("", false);
  }

  function wire() {
    const mb = $("voiceMute"); if (mb) mb.onclick = toggleMic;
    const cb = $("voiceCam"); if (cb) cb.onclick = toggleCam;
    const sb = $("voiceShare"); if (sb) sb.onclick = toggleScreen;
    const lb = $("voiceLeave"); if (lb) lb.onclick = () => leave("Left voice channel");
    updateControls();
  }

  window.ChatAppVoice = {
    handle,
    handleError,
    onSocketClose,
    onLogout: onSocketClose,
    join,
    leave: () => leave("Left voice channel"),
    inCall: () => active || joining,
    currentChannelId: () => (active ? channelId : ""),
    peerStates: () => Object.fromEntries(Array.from(peers.values()).map((p) => [
      p.id,
      {
        connection: p.pc ? p.pc.connectionState : "closed",
        signaling: p.pc ? p.pc.signalingState : "closed",
        hasVideo: !!p.hasVideo,
      },
    ])),
  };

  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", wire);
  else wire();
})();
