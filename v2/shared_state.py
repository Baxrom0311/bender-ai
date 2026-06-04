"""Bender v2 — bender_v2.py va web_ui.py o'rtasida umumiy holat."""
import asyncio
import json
import threading

# ── Joriy holat ───────────────────────────────────────────────────────────────
state: dict = {
    "status":        "idle",   # idle | recording | thinking | playing | error
    "last_stt":      "",
    "last_response": "",
    "music_playing": False,
    "music_query":   "",
}

# ── Web dan kelgan buyruqlar (asyncio.Queue, main() da yaratiladi) ─────────────
action_queue: asyncio.Queue | None = None

# ── Web dan yozishni to'xtatish signali ───────────────────────────────────────
stop_recording = threading.Event()

# ── WebSocket clientlar to'plami ──────────────────────────────────────────────
_ws_clients: set = set()


def add_ws(ws):
    _ws_clients.add(ws)


def remove_ws(ws):
    _ws_clients.discard(ws)


async def broadcast(update: dict | None = None):
    """Holat yangilanishini barcha WebSocket clientlarga yuborish."""
    if update:
        state.update(update)
    if not _ws_clients:
        return
    msg = json.dumps(state)
    dead = set()
    for ws in list(_ws_clients):
        try:
            await ws.send_str(msg)
        except Exception:
            dead.add(ws)
    _ws_clients.difference_update(dead)   # in-place, local var muammosi yo'q
