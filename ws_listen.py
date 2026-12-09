"""Prints live updates for a queue.   python scripts/ws_listen.py 1
Needs the `websockets` package (installed with uvicorn[standard])."""
import asyncio
import json
import sys

import websockets


async def main(queue_id: str):
    async with websockets.connect(f"ws://127.0.0.1:8000/ws/queues/{queue_id}") as ws:
        print(f"listening to queue {queue_id} ... (Ctrl+C to stop)")
        async for message in ws:
            data = json.loads(message)["data"]
            waiting = [f"{w['token']}({w['estimated_wait_minutes']}m)" for w in data["waiting"]]
            serving = [f"{s['token']}@{s['counter_name']}" for s in data["now_serving"]]
            print(f"serving={serving} waiting={waiting}")


asyncio.run(main(sys.argv[1] if len(sys.argv) > 1 else "1"))
