import argparse
import asyncio
import json
import ssl
import uuid
from dataclasses import dataclass
from pathlib import Path

from aiohttp import WSMsgType, web


ROOT = Path(__file__).parent
STATIC_DIR = ROOT / "static"


@dataclass
class Participant:
    id: str
    name: str
    room: str
    ws: web.WebSocketResponse
    speaking: bool = False
    voice_active: bool = False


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
                "voiceActive": person.voice_active,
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
    await send_json(ws, {"type": "welcome", "id": participant_id, "room": room})
    await broadcast_state(room)

    try:
        async for msg in ws:
            if msg.type != WSMsgType.TEXT:
                continue

            try:
                data = json.loads(msg.data)
            except json.JSONDecodeError:
                continue

            msg_type = data.get("type")

            if msg_type == "signal":
                target_id = data.get("to")
                target = rooms.get(room, {}).get(target_id)
                if target:
                    await send_json(
                        target.ws,
                        {
                            "type": "signal",
                            "from": participant_id,
                            "data": data.get("data"),
                        },
                    )

            elif msg_type == "speaking":
                want_on = bool(data.get("on"))
                current_speakers = [
                    p for p in rooms.get(room, {}).values() if p.speaking and p.id != participant_id
                ]
                if want_on and len(current_speakers) >= 2:
                    await send_json(
                        ws,
                        {
                            "type": "speaking-denied",
                            "reason": "이미 두 명이 말하고 있습니다.",
                        },
                    )
                    continue

                person.speaking = want_on
                if not want_on:
                    person.voice_active = False
                await broadcast_state(room)

            elif msg_type == "voice-active":
                active = bool(data.get("active")) and person.speaking
                if person.voice_active != active:
                    person.voice_active = active
                    await broadcast_state(room)

    finally:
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
    parser = argparse.ArgumentParser(description="Mobile WebRTC voice meeting server")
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
