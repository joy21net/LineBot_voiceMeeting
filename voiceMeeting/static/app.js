const joinView = document.querySelector("#joinView");
const roomView = document.querySelector("#roomView");
const joinForm = document.querySelector("#joinForm");
const joinError = document.querySelector("#joinError");
const nameInput = document.querySelector("#nameInput");
const roomName = document.querySelector("#roomName");
const memberCount = document.querySelector("#memberCount");
const peopleList = document.querySelector("#peopleList");
const activeSpeakers = document.querySelector("#activeSpeakers");
const leaveButton = document.querySelector("#leaveButton");
const talkButton = document.querySelector("#talkButton");
const talkButtonText = document.querySelector("#talkButtonText");
const statusText = document.querySelector("#statusText");
const petalLayer = document.querySelector("#petalLayer");
const volumeSlider = document.querySelector("#volumeSlider");
const volumeLabel = document.querySelector("#volumeLabel");

let baseVolume = 100;
let audioCtx = null;
const rtcConfig = { iceServers: [{ urls: "stun:stun.l.google.com:19302" }] };

let ws, myId;
let localStream = null;
let audioTrack = null;
const room = "jesus-church";
const roomTitle = "예수님 교회";
let participants = new Map();
// peerId -> { pc, makingOffer, ignoreOffer, isSettingRemoteAnswerPending, polite }
const peerMap = new Map();
let wantingToSpeak = false;

// ── 꽃잎 ─────────────────────────────────────────────────────────────────────
function createPetals() {
  if (!petalLayer || window.matchMedia("(prefers-reduced-motion: reduce)").matches) return;
  const frag = document.createDocumentFragment();
  for (let i = 0; i < 34; i++) {
    const p = document.createElement("span");
    p.className = "petal";
    p.style.setProperty("--x", `${Math.random() * 100}%`);
    p.style.setProperty("--size", `${8 + Math.random() * 12}px`);
    p.style.setProperty("--duration", `${7 + Math.random() * 8}s`);
    p.style.setProperty("--delay", `${Math.random() * -14}s`);
    p.style.setProperty("--sway", `${-60 + Math.random() * 120}px`);
    p.style.setProperty("--rotate", `${Math.random() * 360}deg`);
    p.style.setProperty("--opacity", `${0.46 + Math.random() * 0.42}`);
    frag.append(p);
  }
  petalLayer.append(frag);
}

function setStatus(text) { statusText.textContent = text; }

function wsUrl(name, r) {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}/ws?${new URLSearchParams({ name, room: r })}`;
}

function send(payload) {
  if (ws?.readyState === WebSocket.OPEN) ws.send(JSON.stringify(payload));
}

function initials(name) { return [...name.trim()].slice(0, 2).join("").toUpperCase() || "?"; }

// ── AudioContext (GainNode 증폭용) ──────────────────────────────────────────
function getAudioCtx() {
  if (!audioCtx) audioCtx = new (window.AudioContext || window.webkitAudioContext)();
  if (audioCtx.state === "suspended") audioCtx.resume().catch(() => {});
  return audioCtx;
}

// ── 볼륨 ─────────────────────────────────────────────────────────────────────
function applyVolume() {
  volumeSlider.value = baseVolume;
  volumeLabel.textContent = `${baseVolume}%`;
  document.querySelectorAll("audio[data-peer]").forEach((a) => {
    if (a._gainNode) {
      a._gainNode.gain.value = (baseVolume / 100) * 5;
    } else {
      a.volume = baseVolume / 100;
    }
  });
}

if (volumeSlider) {
  volumeSlider.addEventListener("input", (e) => {
    baseVolume = parseInt(e.target.value, 10);
    applyVolume();
  });
}

// ── 원격 오디오 ───────────────────────────────────────────────────────────────
function getOrCreateAudio(peerId) {
  let audio = document.querySelector(`audio[data-peer="${peerId}"]`);
  if (!audio) {
    audio = document.createElement("audio");
    audio.dataset.peer = peerId;
    audio.autoplay = true;
    audio.playsInline = true;
    document.body.append(audio);
  }
  return audio;
}

// GainNode로 스트림을 증폭하여 출력
function connectGain(peerId, stream) {
  const ctx = getAudioCtx();
  // 기존 gain 해제
  const existing = document.querySelector(`audio[data-peer="${peerId}"]`);
  if (existing?._gainNode) { try { existing._gainNode.disconnect(); } catch {} }

  const src = ctx.createMediaStreamSource(stream);
  const gain = ctx.createGain();
  gain.gain.value = (baseVolume / 100) * 5; // 최대 500% 증폭
  src.connect(gain);
  gain.connect(ctx.destination);

  const audio = getOrCreateAudio(peerId);
  audio._gainNode = gain;
  audio.srcObject = stream;
  audio.volume = 0; // GainNode로만 출력, audio 태그 직접 출력 차단
  audio.play().catch(() => {});
  return audio;
}

// ── MDN Perfect Negotiation 패턴으로 Peer 생성 ───────────────────────────────
// polite=true : 충돌 시 내 offer를 포기하고 상대 offer를 수용 (ID가 큰 쪽)
// polite=false: 충돌 시 내 offer를 고수 (ID가 작은 쪽, 항상 먼저 offer)
function createPeer(peerId, polite) {
  if (peerMap.has(peerId)) return peerMap.get(peerId);

  const pc = new RTCPeerConnection(rtcConfig);
  const state = { pc, polite, makingOffer: false, ignoreOffer: false, isSettingRemoteAnswerPending: false };
  peerMap.set(peerId, state);

  // 현재 보내고 있는 트랙이 있으면 추가
  if (localStream && audioTrack) {
    pc.addTrack(audioTrack, localStream);
  }

  // ── Perfect Negotiation: onnegotiationneeded ─────────────────────────────
  pc.onnegotiationneeded = async () => {
    try {
      state.makingOffer = true;
      await pc.setLocalDescription(); // 인수 없이 호출 → 자동으로 offer/answer 생성
      send({ type: "signal", to: peerId, data: { description: pc.localDescription } });
    } catch (e) {
      console.error("negotiationneeded error:", e);
    } finally {
      state.makingOffer = false;
    }
  };

  pc.onicecandidate = ({ candidate }) => {
    if (candidate) send({ type: "signal", to: peerId, data: { candidate } });
  };

  pc.ontrack = ({ track, streams }) => {
    track.onunmute = () => {
      const audio = getOrCreateAudio(peerId);
      if (audio._gainNode) return; // 이미 연결됨
      connectGain(peerId, streams[0]);
    };
  };

  pc.onconnectionstatechange = () => {
    if (["closed", "failed", "disconnected"].includes(pc.connectionState)) closePeer(peerId);
  };

  return state;
}

function closePeer(peerId) {
  const s = peerMap.get(peerId);
  if (s) { s.pc.close(); peerMap.delete(peerId); }
  document.querySelector(`audio[data-peer="${peerId}"]`)?.remove();
}

// ── Perfect Negotiation: 수신 신호 처리 ──────────────────────────────────────
async function handleSignal({ from: peerId, data }) {
  // 아직 peer가 없으면 만든다 (상대방이 먼저 들어온 경우 → 나는 polite)
  const polite = !peerMap.has(peerId) ? true : peerMap.get(peerId).polite;
  const state = createPeer(peerId, polite);
  const { pc } = state;

  try {
    if (data.description) {
      const desc = data.description;
      const readyForOffer =
        !state.makingOffer &&
        (pc.signalingState === "stable" || state.isSettingRemoteAnswerPending);
      const offerCollision = desc.type === "offer" && !readyForOffer;

      state.ignoreOffer = !state.polite && offerCollision;
      if (state.ignoreOffer) return;

      state.isSettingRemoteAnswerPending = desc.type === "answer";
      await pc.setRemoteDescription(desc); // 이것이 polite peer의 rollback을 자동 처리
      state.isSettingRemoteAnswerPending = false;

      if (desc.type === "offer") {
        await pc.setLocalDescription(); // 자동으로 answer 생성
        send({ type: "signal", to: peerId, data: { description: pc.localDescription } });
      }
    } else if (data.candidate) {
      try {
        await pc.addIceCandidate(data.candidate);
      } catch (e) {
        if (!state.ignoreOffer) console.error(e);
      }
    }
  } catch (e) {
    console.error("handleSignal error:", e);
  }
}

// ── 새 참가자 연결 ─────────────────────────────────────────────────────────────
async function reconcilePeers() {
  for (const id of peerMap.keys()) {
    if (!participants.has(id)) closePeer(id);
  }
  if (!myId) return;

  for (const { id } of participants.values()) {
    if (id === myId || peerMap.has(id)) continue;
    // ID 작은 쪽 = impolite (먼저 offer), 큰 쪽 = polite
    const polite = myId > id;
    const state = createPeer(id, polite);
    if (!polite) {
      // impolite(ID 작은) 쪽이 offer 시작
      // onnegotiationneeded가 자동으로 발동함 (addTrack 또는 트랜시버 추가 시)
      // 트랙이 없는 경우에도 offer를 보내기 위해 recvonly 트랜시버 추가
      if (!localStream) {
        state.pc.addTransceiver("audio", { direction: "recvonly" });
      }
    }
  }
}

// ── 마이크 ON/OFF ─────────────────────────────────────────────────────────────
async function updateMic(on) {
  if (on) {
    try {
      localStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: true },
        video: false,
      });
      audioTrack = localStream.getAudioTracks()[0];
      // 기존 모든 peer에 트랙 추가 → onnegotiationneeded 자동 발동 → 재협상
      for (const { pc } of peerMap.values()) {
        pc.addTrack(audioTrack, localStream);
      }
    } catch (e) {
      console.error(e);
      setStatus("마이크 권한을 허용해야 말할 수 있습니다.");
      return false;
    }
  } else {
    if (audioTrack) {
      for (const { pc } of peerMap.values()) {
        const sender = pc.getSenders().find((s) => s.track === audioTrack);
        if (sender) pc.removeTrack(sender); // → onnegotiationneeded 자동 발동
      }
      audioTrack.stop();
      audioTrack = null;
      localStream = null;
    }
  }
  return true;
}

// ── 렌더링 ────────────────────────────────────────────────────────────────────
function render() {
  const people = [...participants.values()].sort((a, b) => a.name.localeCompare(b.name, "ko"));
  memberCount.textContent = `${people.length}명 입장`;
  roomName.textContent = roomTitle;

  activeSpeakers.innerHTML = "";
  const live = people.filter((p) => p.speaking);
  if (live.length === 0) {
    activeSpeakers.textContent = "아직 말하는 사람이 없습니다.";
  } else {
    for (const p of live) {
      const pill = document.createElement("span");
      pill.className = "speaker-pill";
      pill.textContent = `${p.name}${p.id === myId ? " (나)" : ""}`;
      activeSpeakers.append(pill);
    }
  }

  peopleList.innerHTML = "";
  for (const p of people) {
    const item = document.createElement("li");
    item.className = `person${p.speaking ? " voice-active" : ""}`;
    const av = document.createElement("span");
    av.className = "avatar"; av.textContent = initials(p.name);
    const nm = document.createElement("div");
    nm.className = "person-name"; nm.textContent = `${p.name}${p.id === myId ? " (나)" : ""}`;
    const st = document.createElement("span");
    st.className = `person-state${p.speaking ? " speaking" : ""}`;
    st.textContent = p.speaking ? "ON" : "OFF";
    item.append(av, nm, st);
    peopleList.append(item);
  }

  const me = participants.get(myId);
  const isSpeaking = Boolean(me?.speaking);
  talkButton.classList.toggle("on", isSpeaking);
  talkButton.setAttribute("aria-pressed", String(isSpeaking));
  talkButtonText.textContent = isSpeaking ? "말하기 ON" : "말하기 OFF";
  if (!isSpeaking && wantingToSpeak) wantingToSpeak = false;
  applyVolume();
}

// ── 입장 ─────────────────────────────────────────────────────────────────────
async function join(name, roomNameValue) {
  joinError.textContent = "";
  ws = new WebSocket(wsUrl(name, roomNameValue));

  ws.addEventListener("message", async (ev) => {
    const msg = JSON.parse(ev.data);
    if (msg.type === "welcome") {
      myId = msg.id;
    } else if (msg.type === "room-state") {
      participants = new Map(msg.participants.map((p) => [p.id, p]));
      render();
      await reconcilePeers();
    } else if (msg.type === "signal") {
      await handleSignal(msg);
    } else if (msg.type === "speaking-denied" || msg.type === "speaking-forced-off") {
      wantingToSpeak = false;
      await updateMic(false);
      setStatus(msg.reason);
      render();
    }
  });

  ws.addEventListener("close", () => setStatus("서버 연결이 끊겼습니다."));
  joinView.hidden = true;
  roomView.hidden = false;
  setStatus("온라인 예배에 참석했습니다.");
}

// ── 나가기 ────────────────────────────────────────────────────────────────────
function leave() {
  send({ type: "speaking", on: false });
  for (const id of [...peerMap.keys()]) closePeer(id);
  localStream?.getTracks().forEach((t) => t.stop());
  ws?.close();
  ws = myId = undefined;
  localStream = audioTrack = null;
  participants = new Map();
  wantingToSpeak = false;
  roomView.hidden = true;
  joinView.hidden = false;
}

// ── 이벤트 ────────────────────────────────────────────────────────────────────
joinForm.addEventListener("submit", async (e) => {
  e.preventDefault();
  if (!window.isSecureContext) {
    joinError.textContent = "HTTPS 주소로 접속해 주세요.";
    return;
  }
  const name = nameInput.value.trim();
  if (!name) return;
  try { await join(name, room); }
  catch (err) { joinError.textContent = "입장 오류: " + err.message; console.error(err); }
});

talkButton.addEventListener("click", async () => {
  const me = participants.get(myId);
  const next = !me?.speaking;
  wantingToSpeak = next;
  if (next) setStatus("마이크 연결 중...");
  const ok = await updateMic(next);
  if (!ok) { wantingToSpeak = false; return; }
  send({ type: "speaking", on: next });
  setStatus(next ? "말하기 요청 중입니다." : "말하기를 껐습니다.");
});

leaveButton.addEventListener("click", leave);
window.addEventListener("beforeunload", () => { send({ type: "speaking", on: false }); ws?.close(); });

createPetals();
