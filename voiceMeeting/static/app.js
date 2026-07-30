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
const hymnForm = document.querySelector("#hymnForm");
const hymnInput = document.querySelector("#hymnInput");
const hymnStopButton = document.querySelector("#hymnStopButton");
const hymnStatus = document.querySelector("#hymnStatus");

let baseVolume = 100;
let ws, myId;
const room = "jesus-church";
const roomTitle = "예수님 교회";
let participants = new Map();
let wantingToSpeak = false;

// ── Web Audio API 기반 순수 PCM 스트리밍 ─────────────────────────────────────
// 음악 테스트에서 음정이 낮아지고 느려지는 현상을 막기 위해, 각 청크에
// 실제 캡처 샘플레이트를 함께 실어 수신자가 같은 속도로 재생하게 합니다.

const CAPTURE_SAMPLE_RATE = 48000;
const STREAM_SAMPLE_RATE = 32000;
const CAPTURE_BUFFER_SIZE = 4096;
const AUDIO_PACKET_HEADER_BYTES = 12;
const AUDIO_PACKET_MAGIC = [0x50, 0x43, 0x4d, 0x31]; // "PCM1"
const START_BUFFER_SECONDS = 0.18;
const MAX_BUFFER_SECONDS = 1.5;
const MAX_SEND_BUFFER_BYTES = 512 * 1024;
const OUTPUT_GAIN_BOOST = 12.0;
const SILENCE_RMS_THRESHOLD = 0.006;
const SILENCE_PEAK_THRESHOLD = 0.03;
const SILENCE_HOLD_FRAMES = 6;

// 송신측 변수
let recordCtx = null;
let localStream = null;
let micSource = null;
let processor = null;
let activeFrameCountdown = 0;

// 수신측 변수
let playCtx = null;
let masterGain = null;
let outputLimiter = null;
let nextPlayTime = 0;

function createAudioContext(options = {}) {
  const AudioCtor = window.AudioContext || window.webkitAudioContext;
  try {
    return new AudioCtor(options);
  } catch (e) {
    return new AudioCtor();
  }
}

// ── 수신: PCM 재생 ───────────────────────────────────────────────────────────
function initReceiver() {
  if (!playCtx) {
    playCtx = createAudioContext({ sampleRate: CAPTURE_SAMPLE_RATE, latencyHint: "interactive" });
    masterGain = playCtx.createGain();
    outputLimiter = playCtx.createDynamicsCompressor();

    outputLimiter.threshold.value = -8;
    outputLimiter.knee.value = 0;
    outputLimiter.ratio.value = 20;
    outputLimiter.attack.value = 0.003;
    outputLimiter.release.value = 0.18;

    masterGain.gain.value = getOutputGain();
    masterGain.connect(outputLimiter);
    outputLimiter.connect(playCtx.destination);
  }
  if (playCtx.state === "suspended") {
    playCtx.resume().catch((e) => console.error(e));
  }

  // ★ iOS Safari AudioContext 잠금 해제 꼼수: 아주 짧은 무음 즉시 재생
  try {
    const silentBuffer = playCtx.createBuffer(1, 1, playCtx.sampleRate);
    const dummySource = playCtx.createBufferSource();
    dummySource.buffer = silentBuffer;
    dummySource.connect(playCtx.destination);
    dummySource.start();
  } catch(e) {}
}

// 화면을 터치할 때마다 혹시라도 잠겨있는 오디오 엔진을 강제로 깨움
const unlockAudio = () => {
  if (playCtx && playCtx.state === 'suspended') {
    playCtx.resume().catch(()=>{});
  }
};
document.body.addEventListener('click', unlockAudio);
document.body.addEventListener('touchstart', unlockAudio);

function hasPacketHeader(view) {
  return (
    view.byteLength >= AUDIO_PACKET_HEADER_BYTES &&
    view.getUint8(0) === AUDIO_PACKET_MAGIC[0] &&
    view.getUint8(1) === AUDIO_PACKET_MAGIC[1] &&
    view.getUint8(2) === AUDIO_PACKET_MAGIC[2] &&
    view.getUint8(3) === AUDIO_PACKET_MAGIC[3]
  );
}

function decodePcmPacket(arrayBuffer) {
  const view = new DataView(arrayBuffer);
  let offset = 0;
  let sampleRate = STREAM_SAMPLE_RATE;

  if (hasPacketHeader(view)) {
    sampleRate = view.getUint32(4, true);
    const channelCount = view.getUint16(8, true);
    if (channelCount !== 1) return null;
    offset = AUDIO_PACKET_HEADER_BYTES;
  }

  if (!Number.isFinite(sampleRate) || sampleRate < 3000 || sampleRate > 192000) {
    sampleRate = STREAM_SAMPLE_RATE;
  }

  const pcmByteLength = arrayBuffer.byteLength - offset;
  if (pcmByteLength < 2) return null;

  const length = Math.floor(pcmByteLength / 2);
  const pcmView = new DataView(arrayBuffer, offset, length * 2);
  const floatArray = new Float32Array(length);

  for (let i = 0; i < length; i++) {
    const int16 = pcmView.getInt16(i * 2, true);
    floatArray[i] = int16 < 0 ? int16 / 0x8000 : int16 / 0x7FFF;
  }

  return { sampleRate, samples: floatArray };
}

function receiveAudioChunk(arrayBuffer) {
  if (!playCtx) return;

  const packet = decodePcmPacket(arrayBuffer);
  if (!packet) return;

  const audioBuffer = playCtx.createBuffer(1, packet.samples.length, packet.sampleRate);
  audioBuffer.getChannelData(0).set(packet.samples);

  const source = playCtx.createBufferSource();
  source.buffer = audioBuffer;
  source.connect(masterGain);

  const currentTime = playCtx.currentTime;
  
  if (nextPlayTime > currentTime + MAX_BUFFER_SECONDS) {
    nextPlayTime = currentTime + START_BUFFER_SECONDS;
  }

  if (nextPlayTime < currentTime) {
    nextPlayTime = currentTime + START_BUFFER_SECONDS;
  }

  if (Math.random() < 0.1) {
     statusText.textContent = "🔊 정상적으로 송수신 중입니다.";
  }

  source.start(nextPlayTime);
  nextPlayTime += audioBuffer.duration;
}

function teardownReceiver() {
  if (playCtx) {
    playCtx.close();
    playCtx = null;
  }
  masterGain = null;
  outputLimiter = null;
  nextPlayTime = 0;
}

// ── 송신: 마이크 PCM 캡처 및 전송 ────────────────────────────────────────────
function downsampleBuffer(buffer, inputRate, outputRate) {
  if (inputRate === outputRate) return buffer;

  const sampleRateRatio = inputRate / outputRate;
  const newLength = Math.round(buffer.length / sampleRateRatio);
  const result = new Float32Array(newLength);
  let offsetResult = 0;
  let offsetBuffer = 0;

  while (offsetResult < result.length) {
    const nextOffsetBuffer = Math.round((offsetResult + 1) * sampleRateRatio);
    let accum = 0;
    let count = 0;

    for (let i = offsetBuffer; i < nextOffsetBuffer && i < buffer.length; i++) {
      accum += buffer[i];
      count++;
    }

    result[offsetResult] = count > 0 ? accum / count : 0;
    offsetResult++;
    offsetBuffer = nextOffsetBuffer;
  }

  return result;
}

function shouldTransmitAudio(input) {
  let sumSquares = 0;
  let peak = 0;

  for (let i = 0; i < input.length; i++) {
    const sample = input[i];
    const abs = Math.abs(sample);
    sumSquares += sample * sample;
    if (abs > peak) peak = abs;
  }

  const rms = Math.sqrt(sumSquares / input.length);
  const audible = rms >= SILENCE_RMS_THRESHOLD || peak >= SILENCE_PEAK_THRESHOLD;

  if (audible) {
    activeFrameCountdown = SILENCE_HOLD_FRAMES;
    return true;
  }

  if (activeFrameCountdown > 0) {
    activeFrameCountdown--;
    return true;
  }

  return false;
}

function floatTo16BitPCM(output, offset, input) {
  for (let i = 0; i < input.length; i++, offset += 2) {
    const s = Math.max(-1, Math.min(1, input[i]));
    output.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7FFF, true);
  }
}

function encodePcmPacket(input, sampleRate) {
  const buffer = new ArrayBuffer(AUDIO_PACKET_HEADER_BYTES + input.length * 2);
  const view = new DataView(buffer);

  view.setUint8(0, AUDIO_PACKET_MAGIC[0]);
  view.setUint8(1, AUDIO_PACKET_MAGIC[1]);
  view.setUint8(2, AUDIO_PACKET_MAGIC[2]);
  view.setUint8(3, AUDIO_PACKET_MAGIC[3]);
  view.setUint32(4, sampleRate, true);
  view.setUint16(8, 1, true);
  view.setUint16(10, input.length, true);
  floatTo16BitPCM(view, AUDIO_PACKET_HEADER_BYTES, input);

  return buffer;
}

let dummyAudio = null;

async function startMic() {
  try {
    activeFrameCountdown = 0;
    recordCtx = createAudioContext({ sampleRate: CAPTURE_SAMPLE_RATE, latencyHint: "interactive" });

    localStream = await navigator.mediaDevices.getUserMedia({
      audio: { 
        echoCancellation: false, 
        noiseSuppression: false, 
        autoGainControl: false,
        channelCount: 1,
        sampleRate: CAPTURE_SAMPLE_RATE,
        sampleSize: 16,
      },
      video: false,
    });

    // 마이크 스트림 활성화를 강제하기 위한 더미 오디오
    dummyAudio = new Audio();
    dummyAudio.srcObject = localStream;
    dummyAudio.muted = true;
    dummyAudio.play().catch(()=>{});

    if (recordCtx.state === "suspended") {
      await recordCtx.resume();
    }

    micSource = recordCtx.createMediaStreamSource(localStream);
    processor = recordCtx.createScriptProcessor(CAPTURE_BUFFER_SIZE, 1, 1);

    processor.onaudioprocess = (e) => {
      if (!ws || ws.readyState !== WebSocket.OPEN) return;
      if (ws.bufferedAmount > MAX_SEND_BUFFER_BYTES) return;

      const inputData = e.inputBuffer.getChannelData(0);
      if (!shouldTransmitAudio(inputData)) return;

      const inputRate = Math.round(e.inputBuffer.sampleRate || recordCtx.sampleRate || CAPTURE_SAMPLE_RATE);
      const streamData = downsampleBuffer(inputData, inputRate, STREAM_SAMPLE_RATE);
      const buffer = encodePcmPacket(streamData, STREAM_SAMPLE_RATE);

      ws.send(buffer);

      if (Math.random() < 0.1) {
        statusText.textContent = "🎙️ 정상적으로 송수신 중입니다.";
      }
    };

    const silentGain = recordCtx.createGain();
    silentGain.gain.value = 0; 

    micSource.connect(processor);
    processor.connect(silentGain);
    silentGain.connect(recordCtx.destination); // 연결 필수

    return true;
  } catch (e) {
    console.error(e);
    setStatus("마이크 권한을 허용해야 말할 수 있습니다.");
    return false;
  }
}

function stopMic() {
  if (processor) { processor.disconnect(); processor = null; }
  if (micSource) { micSource.disconnect(); micSource = null; }
  if (recordCtx) { recordCtx.close(); recordCtx = null; }
  if (dummyAudio) { dummyAudio.pause(); dummyAudio.srcObject = null; dummyAudio = null; }
  activeFrameCountdown = 0;
  if (localStream) {
    localStream.getTracks().forEach((t) => t.stop());
    localStream = null;
  }
}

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

function parseHymnNumber(value) {
  const match = String(value ?? "").match(/\d{1,3}/);
  return match ? Number(match[0]) : 0;
}

function setHymnStatus(text) {
  if (hymnStatus) hymnStatus.textContent = text;
}

// ── 볼륨 ─────────────────────────────────────────────────────────────────────
function getOutputGain() {
  return (baseVolume / 100) * OUTPUT_GAIN_BOOST;
}

function applyVolume() {
  if (volumeSlider) volumeSlider.value = baseVolume;
  if (volumeLabel) volumeLabel.textContent = `${baseVolume}%`;
  if (masterGain) masterGain.gain.value = getOutputGain();
}

if (volumeSlider) {
  volumeSlider.addEventListener("input", (e) => {
    baseVolume = parseInt(e.target.value, 10);
    applyVolume();
  });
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

  // ★ 입장 직후 (사용자 제스처 시점) 수신 준비 완료
  initReceiver();

  ws = new WebSocket(wsUrl(name, roomNameValue));
  ws.binaryType = "arraybuffer"; // ArrayBuffer로 수신

  ws.addEventListener("message", async (ev) => {
    // ── 바이너리: 순수 PCM 오디오 청크 ──────────────────────────────────────
    if (ev.data instanceof ArrayBuffer || ev.data instanceof Blob) {
      const arrayBuffer = ev.data instanceof Blob ? await ev.data.arrayBuffer() : ev.data;
      receiveAudioChunk(arrayBuffer);
      return;
    }

    // ── JSON ─────────────────────────────────────────────────────────────────
    const msg = JSON.parse(ev.data);
    if (msg.type === "welcome") {
      myId = msg.id;
    } else if (msg.type === "room-state") {
      participants = new Map(msg.participants.map((p) => [p.id, p]));
      render();
    } else if (msg.type === "hymn-loading") {
      setHymnStatus(`찬송가 ${msg.hymn}장을 준비하고 있습니다.`);
    } else if (msg.type === "hymn-started") {
      setHymnStatus(`찬송가 ${msg.hymn}장 재생 중${msg.by ? ` (${msg.by})` : ""}`);
    } else if (msg.type === "hymn-ended") {
      setHymnStatus(`찬송가 ${msg.hymn}장 재생이 끝났습니다.`);
    } else if (msg.type === "hymn-stop") {
      setHymnStatus(msg.by ? `${msg.by}님이 찬송가를 정지했습니다.` : "찬송가 재생을 중지했습니다.");
    } else if (msg.type === "hymn-error") {
      setHymnStatus(msg.reason ?? "찬송가 요청을 처리할 수 없습니다.");
    } else if (msg.type === "speaking-denied" || msg.type === "speaking-forced-off") {
      wantingToSpeak = false;
      stopMic();
      send({ type: "speaking", on: false });
      setStatus(msg.reason ?? "말하기가 종료되었습니다.");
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
  stopMic();
  send({ type: "speaking", on: false });
  teardownReceiver();
  ws?.close();
  ws = myId = undefined;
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
  // ★ 매우 중요: 버튼 클릭 즉시 AudioContext 활성화 (수신용)
  if (playCtx && playCtx.state === "suspended") {
    playCtx.resume().catch(e => console.error(e));
  }

  const me = participants.get(myId);
  const next = !me?.speaking;
  wantingToSpeak = next;

  if (next) {
    setStatus("마이크 연결 중...");
    const ok = await startMic();
    if (!ok) { wantingToSpeak = false; return; }
  } else {
    stopMic();
  }

  send({ type: "speaking", on: next });
  setStatus(next ? "🎙️ 말하고 있습니다..." : "마이크 꺼짐");
});

hymnForm?.addEventListener("submit", (e) => {
  e.preventDefault();
  const hymnNumber = parseHymnNumber(hymnInput?.value);
  if (!hymnNumber) {
    setHymnStatus("찬송가 번호를 입력해 주세요.");
    return;
  }
  send({ type: "hymn-play", hymn: hymnNumber });
  setHymnStatus(`찬송가 ${hymnNumber}장을 요청했습니다.`);
});

hymnStopButton?.addEventListener("click", () => {
  send({ type: "hymn-stop" });
  setHymnStatus("찬송가 정지를 요청했습니다.");
});

leaveButton.addEventListener("click", leave);
window.addEventListener("beforeunload", () => { send({ type: "speaking", on: false }); ws?.close(); });

createPetals();
