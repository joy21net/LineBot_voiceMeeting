import argparse
import asyncio
import json
import ssl
import uuid
import logging
from dataclasses import dataclass
from pathlib import Path

from aiohttp import WSMsgType, web

ROOT = Path(__file__).parent
STATIC_DIR = ROOT / "static"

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


async def broadcast_audio(room: str, audio_bytes: bytes, skip_id: str) -> None:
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

                if want_on:
                    current_speakers = [
                        p for p in rooms.get(room, {}).values()
                        if p.speaking and p.id != participant_id
                    ]
                    for p in current_speakers:
                        p.speaking = False
                        await send_json(
                            p.ws,
                            {
                                "type": "speaking-forced-off",
                                "reason": "다른 사람이 마이크를 켰습니다.",
                            },
                        )

                person.speaking = want_on
                logger.info(f"User {name} speaking state changed to: {want_on}")
                await broadcast_state(room)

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
