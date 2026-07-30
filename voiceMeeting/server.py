import argparse
import asyncio
import contextlib
import json
import ssl
import struct
import uuid
import logging
from dataclasses import dataclass
from pathlib import Path

from aiohttp import WSMsgType, web

ROOT = Path(__file__).parent
STATIC_DIR = ROOT / "static"
HYMN_DIR = STATIC_DIR / "hymns"
HYMN_EXTENSIONS = (".mp3", ".m4a", ".ogg", ".wav")
STREAM_SAMPLE_RATE = 32000
STREAM_CHANNELS = 1
STREAM_SAMPLE_WIDTH = 2
STREAM_CHUNK_MS = 40
STREAM_CHUNK_BYTES = STREAM_SAMPLE_RATE * STREAM_SAMPLE_WIDTH * STREAM_CHUNK_MS // 1000
PCM_PACKET_MAGIC = b"PCM1"

logging.basicConfig(
    filename=str(ROOT / "server.log"),
    level=logging.DEBUG,
    format='%(asctime)s [%(levelname)s] %(message)s'
)
logger = logging.getLogger(__name__)

@dataclass
class Participant:
    id: str
    name: str
    room: str
    ws: web.WebSocketResponse
    speaking: bool = False

rooms: dict[str, dict[str, Participant]] = {}
hymn_tasks: dict[str, asyncio.Task] = {}


def find_hymn_file(hymn: int) -> Path | None:
    hymn_prefix = f"{hymn:03d}"
    matches = [
        path
        for path in HYMN_DIR.iterdir()
        if (
            path.is_file()
            and path.suffix.lower() in HYMN_EXTENSIONS
            and path.name[:3] == hymn_prefix
        )
    ]
    if matches:
        return sorted(matches, key=lambda path: path.name)[0]
    return None


def encode_pcm_packet(pcm_bytes: bytes) -> bytes:
    sample_count = len(pcm_bytes) // STREAM_SAMPLE_WIDTH
    header = struct.pack("<4sIHH", PCM_PACKET_MAGIC, STREAM_SAMPLE_RATE, STREAM_CHANNELS, sample_count)
    return header + pcm_bytes


def room_snapshot(room: str) -> dict:
    people = rooms.get(room, {})
    return {
        "type": "room-state",
        "room": room,
        "participants": [
            {
                "id": person.id,
                "name": person.name,
                "speaking": person.speaking,
            }
            for person in people.values()
        ],
    }


async def send_json(ws: web.WebSocketResponse, payload: dict) -> None:
    if not ws.closed:
        await ws.send_str(json.dumps(payload, ensure_ascii=False))


async def broadcast(room: str, payload: dict, skip_id: str | None = None) -> None:
    targets = [
        person
        for person in rooms.get(room, {}).values()
        if person.id != skip_id and not person.ws.closed
    ]
    if targets:
        await asyncio.gather(*(send_json(person.ws, payload) for person in targets))


async def broadcast_audio(room: str, audio_bytes: bytes, skip_id: str | None = None) -> None:
    """바이너리 오디오 청크를 같은 방의 다른 모든 참가자에게 전송"""
    targets = [
        person
        for person in rooms.get(room, {}).values()
        if person.id != skip_id and not person.ws.closed
    ]
    if targets:
        await asyncio.gather(*(person.ws.send_bytes(audio_bytes) for person in targets))


async def broadcast_state(room: str) -> None:
    await broadcast(room, room_snapshot(room))


async def stream_hymn(room: str, hymn: int, hymn_path: Path, requested_by: str) -> None:
    process = None
    await broadcast(
        room,
        {
            "type": "hymn-started",
            "hymn": hymn,
            "by": requested_by,
        },
    )

    try:
        process = await asyncio.create_subprocess_exec(
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-i",
            str(hymn_path),
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ac",
            str(STREAM_CHANNELS),
            "-ar",
            str(STREAM_SAMPLE_RATE),
            "pipe:1",
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )

        started_at = asyncio.get_running_loop().time()
        samples_sent = 0

        while rooms.get(room):
            chunk = await process.stdout.read(STREAM_CHUNK_BYTES)
            if not chunk:
                break
            if len(chunk) % STREAM_SAMPLE_WIDTH:
                chunk = chunk[:-1]
            if not chunk:
                continue

            await broadcast_audio(room, encode_pcm_packet(chunk))
            samples_sent += len(chunk) // STREAM_SAMPLE_WIDTH

            target_time = started_at + samples_sent / STREAM_SAMPLE_RATE
            sleep_for = target_time - asyncio.get_running_loop().time()
            if sleep_for > 0:
                await asyncio.sleep(sleep_for)

        if process.returncode is None:
            await process.wait()

        if hymn_tasks.get(room) is asyncio.current_task():
            await broadcast(room, {"type": "hymn-ended", "hymn": hymn})
    except asyncio.CancelledError:
        raise
    except FileNotFoundError:
        logger.exception("ffmpeg is required for hymn streaming")
        await broadcast(
            room,
            {
                "type": "hymn-error",
                "reason": "서버에 ffmpeg가 없어 찬송가를 재생할 수 없습니다.",
            },
        )
    except Exception:
        logger.exception("Hymn streaming failed")
        await broadcast(
            room,
            {
                "type": "hymn-error",
                "reason": f"찬송가 {hymn}장을 재생할 수 없습니다.",
            },
        )
    finally:
        if process and process.returncode is None:
            process.terminate()
            with contextlib.suppress(Exception):
                await asyncio.wait_for(process.wait(), timeout=2)
            if process.returncode is None:
                process.kill()
        if hymn_tasks.get(room) is asyncio.current_task():
            hymn_tasks.pop(room, None)


def cancel_hymn(room: str) -> bool:
    task = hymn_tasks.pop(room, None)
    if task:
        task.cancel()
        return True
    return False


async def index(_: web.Request) -> web.FileResponse:
    return web.FileResponse(STATIC_DIR / "index.html")


async def websocket(request: web.Request) -> web.WebSocketResponse:
    ws = web.WebSocketResponse(heartbeat=20)
    await ws.prepare(request)

    room = request.query.get("room", "main").strip()[:40] or "main"
    name = request.query.get("name", "손님").strip()[:24] or "손님"
    participant_id = uuid.uuid4().hex
    person = Participant(id=participant_id, name=name, room=room, ws=ws)

    rooms.setdefault(room, {})[participant_id] = person
    logger.info(f"User joined: {name} (ID: {participant_id}) in room {room}")

    await send_json(ws, {"type": "welcome", "id": participant_id, "room": room})
    await broadcast_state(room)

    try:
        async for msg in ws:
            # ── 바이너리: 오디오 청크를 다른 참가자에게 중계 ─────────────────────
            if msg.type == WSMsgType.BINARY:
                logger.debug(f"Received {len(msg.data)} binary bytes from {name}")
                await broadcast_audio(room, msg.data, skip_id=participant_id)
                continue

            if msg.type != WSMsgType.TEXT:
                logger.warning(f"Received unknown msg type from {name}: {msg.type}")
                continue

            try:
                data = json.loads(msg.data)
            except json.JSONDecodeError:
                logger.warning(f"Invalid JSON from {name}")
                continue

            msg_type = data.get("type")
            logger.info(f"Received JSON type '{msg_type}' from {name}")

            if msg_type == "speaking":
                want_on = bool(data.get("on"))
                person.speaking = want_on
                logger.info(f"User {name} speaking state changed to: {want_on}")
                await broadcast_state(room)
            elif msg_type == "hymn-play":
                try:
                    hymn = int(data.get("hymn", 0))
                except (TypeError, ValueError):
                    hymn = 0

                if 1 <= hymn <= 999:
                    hymn_file = find_hymn_file(hymn)
                    if not hymn_file:
                        await send_json(
                            ws,
                            {
                                "type": "hymn-error",
                                "reason": f"찬송가 {hymn}장 파일을 찾을 수 없습니다.",
                            },
                        )
                        continue

                    await broadcast(
                        room,
                        {
                            "type": "hymn-loading",
                            "hymn": hymn,
                            "by": name,
                        },
                    )
                    cancel_hymn(room)
                    hymn_tasks[room] = asyncio.create_task(stream_hymn(room, hymn, hymn_file, name))
                    logger.info(f"User {name} requested hymn {hymn}")
                else:
                    await send_json(
                        ws,
                        {
                            "type": "hymn-error",
                            "reason": "찬송가 번호는 1~999 사이로 입력해 주세요.",
                        },
                    )
            elif msg_type == "hymn-stop":
                cancel_hymn(room)
                await broadcast(
                    room,
                    {
                        "type": "hymn-stop",
                        "by": name,
                    },
                )
                logger.info(f"User {name} stopped hymn playback")

    finally:
        logger.info(f"User left: {name} (ID: {participant_id})")
        people = rooms.get(room, {})
        people.pop(participant_id, None)
        if not people:
            rooms.pop(room, None)
        else:
            await broadcast_state(room)

    return ws


def make_app() -> web.Application:
    app = web.Application()
    app.router.add_get("/", index)
    app.router.add_get("/ws", websocket)
    app.router.add_static("/static", STATIC_DIR)
    return app


def ssl_context(cert: str | None, key: str | None) -> ssl.SSLContext | None:
    if not cert or not key:
        return None
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(cert, key)
    return context


def main() -> None:
    parser = argparse.ArgumentParser(description="Voice meeting server (WebSocket audio streaming)")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--cert", default=None)
    parser.add_argument("--key", default=None)
    args = parser.parse_args()

    scheme = "https" if args.cert and args.key else "http"
    print(f"Jesus Church server listening on {scheme}://{args.host}:{args.port}")
    web.run_app(
        make_app(),
        host=args.host,
        port=args.port,
        ssl_context=ssl_context(args.cert, args.key),
    )


if __name__ == "__main__":
    main()
