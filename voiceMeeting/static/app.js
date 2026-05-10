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

const rtcConfig = {
  iceServers: [{ urls: "stun:stun.l.google.com:19302" }],
};

let ws;
let myId;
let localStream;
let audioTrack;
const room = "jesus-church";
const roomTitle = "예수님 교회";
let participants = new Map();
let peers = new Map();
let wantingToSpeak = false;
let voiceActive = false;
let analyserTimer;

function createPetals() {
  if (!petalLayer || window.matchMedia("(prefers-reduced-motion: reduce)").matches) {
    return;
  }

  const fragment = document.createDocumentFragment();
  for (let i = 0; i < 34; i += 1) {
    const petal = document.createElement("span");
    petal.className = "petal";
    petal.style.setProperty("--x", `${Math.random() * 100}%`);
    petal.style.setProperty("--size", `${8 + Math.random() * 12}px`);
    petal.style.setProperty("--duration", `${7 + Math.random() * 8}s`);
    petal.style.setProperty("--delay", `${Math.random() * -14}s`);
    petal.style.setProperty("--sway", `${-60 + Math.random() * 120}px`);
    petal.style.setProperty("--rotate", `${Math.random() * 360}deg`);
    petal.style.setProperty("--opacity", `${0.46 + Math.random() * 0.42}`);
    fragment.append(petal);
  }
  petalLayer.append(fragment);
}

function setStatus(text) {
  statusText.textContent = text;
}

function wsUrl(name, roomNameValue) {
  const protocol = location.protocol === "https:" ? "wss:" : "ws:";
  const params = new URLSearchParams({ name, room: roomNameValue });
  return `${protocol}//${location.host}/ws?${params}`;
}

function send(payload) {
  if (ws?.readyState === WebSocket.OPEN) {
    ws.send(JSON.stringify(payload));
  }
}

function initials(name) {
  return [...name.trim()].slice(0, 2).join("").toUpperCase() || "?";
}

function render() {
  const people = [...participants.values()].sort((a, b) => a.name.localeCompare(b.name, "ko"));
  memberCount.textContent = `${people.length}명 입장`;
  roomName.textContent = roomTitle;

  const livePeople = people.filter((person) => person.voiceActive);
  activeSpeakers.innerHTML = "";
  if (livePeople.length === 0) {
    activeSpeakers.textContent = "아직 말하는 사람이 없습니다.";
  } else {
    for (const person of livePeople) {
      const pill = document.createElement("span");
      pill.className = "speaker-pill";
      pill.textContent = `${person.name}${person.id === myId ? " (나)" : ""}`;
      activeSpeakers.append(pill);
    }
  }

  peopleList.innerHTML = "";
  for (const person of people) {
    const item = document.createElement("li");
    item.className = `person${person.voiceActive ? " voice-active" : ""}`;

    const avatar = document.createElement("span");
    avatar.className = "avatar";
    avatar.textContent = initials(person.name);

    const text = document.createElement("div");
    const name = document.createElement("div");
    name.className = "person-name";
    name.textContent = `${person.name}${person.id === myId ? " (나)" : ""}`;
    text.append(name);

    const state = document.createElement("span");
    state.className = `person-state${person.voiceActive ? " live" : person.speaking ? " speaking" : ""}`;
    state.textContent = person.voiceActive ? "LIVE" : person.speaking ? "ON" : "OFF";

    item.append(avatar, text, state);
    peopleList.append(item);
  }

  const me = participants.get(myId);
  const isSpeaking = Boolean(me?.speaking);
  talkButton.classList.toggle("on", isSpeaking);
  talkButton.setAttribute("aria-pressed", String(isSpeaking));
  talkButtonText.textContent = isSpeaking ? "말하기 ON" : "말하기 OFF";
  if (!isSpeaking && wantingToSpeak) {
    wantingToSpeak = false;
  }
}

function createRemoteAudio(id) {
  let audio = document.querySelector(`audio[data-peer="${id}"]`);
  if (!audio) {
    audio = document.createElement("audio");
    audio.dataset.peer = id;
    audio.autoplay = true;
    audio.playsInline = true;
    document.body.append(audio);
  }
  return audio;
}

function createPeer(peerId) {
  if (peers.has(peerId)) {
    return peers.get(peerId);
  }

  const pc = new RTCPeerConnection(rtcConfig);
  peers.set(peerId, pc);

  if (localStream) {
    for (const track of localStream.getTracks()) {
      pc.addTrack(track, localStream);
    }
  }

  pc.onicecandidate = (event) => {
    if (event.candidate) {
      send({ type: "signal", to: peerId, data: { candidate: event.candidate } });
    }
  };

  pc.ontrack = (event) => {
    const audio = createRemoteAudio(peerId);
    audio.srcObject = event.streams[0];
    audio.play().catch(() => {});
  };

  pc.onconnectionstatechange = () => {
    if (["closed", "failed", "disconnected"].includes(pc.connectionState)) {
      closePeer(peerId);
    }
  };

  return pc;
}

function closePeer(peerId) {
  const pc = peers.get(peerId);
  if (pc) {
    pc.close();
    peers.delete(peerId);
  }
  document.querySelector(`audio[data-peer="${peerId}"]`)?.remove();
}

async function makeOffer(peerId) {
  const pc = createPeer(peerId);
  const offer = await pc.createOffer();
  await pc.setLocalDescription(offer);
  send({ type: "signal", to: peerId, data: pc.localDescription });
}

async function handleSignal(message) {
  const peerId = message.from;
  const data = message.data;
  const pc = createPeer(peerId);

  if (data?.type === "offer") {
    await pc.setRemoteDescription(data);
    const answer = await pc.createAnswer();
    await pc.setLocalDescription(answer);
    send({ type: "signal", to: peerId, data: pc.localDescription });
  } else if (data?.type === "answer") {
    await pc.setRemoteDescription(data);
  } else if (data?.candidate) {
    try {
      await pc.addIceCandidate(data.candidate);
    } catch {
      // The peer may have left while ICE was still arriving.
    }
  }
}

async function reconcilePeers() {
  for (const id of peers.keys()) {
    if (!participants.has(id)) {
      closePeer(id);
    }
  }

  if (!myId) return;

  for (const person of participants.values()) {
    if (person.id === myId || peers.has(person.id)) continue;
    createPeer(person.id);
    if (myId < person.id) {
      await makeOffer(person.id);
    }
  }
}

function startVoiceMeter() {
  const AudioContext = window.AudioContext || window.webkitAudioContext;
  if (!AudioContext || !localStream) return;

  const context = new AudioContext();
  const source = context.createMediaStreamSource(localStream);
  const analyser = context.createAnalyser();
  analyser.fftSize = 1024;
  source.connect(analyser);
  const samples = new Uint8Array(analyser.fftSize);

  analyserTimer = window.setInterval(() => {
    const me = participants.get(myId);
    if (!me?.speaking) {
      if (voiceActive) {
        voiceActive = false;
        send({ type: "voice-active", active: false });
      }
      return;
    }

    analyser.getByteTimeDomainData(samples);
    let sum = 0;
    for (const value of samples) {
      const centered = value - 128;
      sum += centered * centered;
    }
    const volume = Math.sqrt(sum / samples.length);
    const active = volume > 8;
    if (active !== voiceActive) {
      voiceActive = active;
      send({ type: "voice-active", active });
    }
  }, 160);
}

async function join(name, roomNameValue) {
  joinError.textContent = "";
  localStream = await navigator.mediaDevices.getUserMedia({
    audio: {
      echoCancellation: true,
      noiseSuppression: true,
      autoGainControl: true,
    },
    video: false,
  });
  audioTrack = localStream.getAudioTracks()[0];
  audioTrack.enabled = false;

  ws = new WebSocket(wsUrl(name, roomNameValue));

  ws.addEventListener("message", async (event) => {
    const message = JSON.parse(event.data);
    if (message.type === "welcome") {
      myId = message.id;
      startVoiceMeter();
    } else if (message.type === "room-state") {
      participants = new Map(message.participants.map((person) => [person.id, person]));
      render();
      await reconcilePeers();
    } else if (message.type === "signal") {
      await handleSignal(message);
    } else if (message.type === "speaking-denied") {
      wantingToSpeak = false;
      audioTrack.enabled = false;
      setStatus(message.reason);
    }
  });

  ws.addEventListener("close", () => {
    setStatus("서버 연결이 끊겼습니다.");
  });

  joinView.hidden = true;
  roomView.hidden = false;
  setStatus("온라인 예배에 참석했습니다. 말하기 버튼은 최대 두 명까지 켤 수 있습니다.");
}

function leave() {
  send({ type: "speaking", on: false });
  window.clearInterval(analyserTimer);
  for (const id of [...peers.keys()]) {
    closePeer(id);
  }
  localStream?.getTracks().forEach((track) => track.stop());
  ws?.close();
  ws = undefined;
  myId = undefined;
  localStream = undefined;
  audioTrack = undefined;
  participants = new Map();
  wantingToSpeak = false;
  voiceActive = false;
  roomView.hidden = true;
  joinView.hidden = false;
}

joinForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!window.isSecureContext) {
    joinError.textContent = "휴대폰 마이크 사용을 위해 HTTPS 주소로 접속해 주세요.";
    return;
  }
  const name = nameInput.value.trim();
  if (!name) return;

  try {
    await join(name, room);
  } catch (error) {
    joinError.textContent = "마이크 권한을 허용해야 입장할 수 있습니다.";
    console.error(error);
  }
});

talkButton.addEventListener("click", () => {
  const me = participants.get(myId);
  const next = !me?.speaking;
  wantingToSpeak = next;
  if (audioTrack) {
    audioTrack.enabled = next;
  }
  send({ type: "speaking", on: next });
  setStatus(next ? "말하기 요청 중입니다." : "말하기를 껐습니다.");
});

leaveButton.addEventListener("click", leave);

window.addEventListener("beforeunload", () => {
  send({ type: "speaking", on: false });
  ws?.close();
});

createPetals();
