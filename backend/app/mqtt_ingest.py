"""MQTT listener for the MOKO gateway. Each message is a JSON array of packets."""
import json
import threading
from datetime import datetime

import paho.mqtt.client as mqtt

from . import config
from .decoder import decode
from .monitor import monitor

status = {"connected": False, "error": ""}


def handle_payload(text: str) -> int:
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return 0
    packets = data if isinstance(data, list) else [data]
    monitor.messages += 1
    monitor.last_message_at = datetime.now()
    used = 0
    for p in packets:
        if isinstance(p, dict):
            r = decode(p)
            if r:
                monitor.handle(r)
                used += 1
    return used


def start() -> None:
    def on_connect(client, userdata, flags, rc, props=None):
        status.update(connected=rc == 0, error="" if rc == 0 else str(rc))
        if rc == 0:
            client.subscribe(config.MQTT_TOPIC)

    def on_disconnect(client, userdata, flags, rc, props=None):
        status["connected"] = False

    def on_message(client, userdata, msg):
        handle_payload(msg.payload.decode("utf-8", errors="replace"))

    def run():
        c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"coldchain-{datetime.now():%H%M%S}")
        c.on_connect, c.on_disconnect, c.on_message = on_connect, on_disconnect, on_message
        c.reconnect_delay_set(1, 30)
        while True:
            try:
                c.connect(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
                c.loop_forever(retry_first_connection=True)
            except Exception as e:
                status.update(connected=False, error=str(e))
                threading.Event().wait(5)

    threading.Thread(target=run, daemon=True, name="mqtt").start()
