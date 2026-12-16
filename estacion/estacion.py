# /// script
# requires-python = ">=3.13"
# dependencies = ["opencv-python>=4.10", "pyserial>=3.5", "segno>=1.6"]
# ///
"""Reference station: prints tickets, reads the QR with the camera and tells a barrier to open.

Any equipment can replace it: the decision comes from core (POST /exit), see INTEGRACION.md. Two barriers are included:
the sample ESP32 over USB, and any controller that opens with an HTTP request.

    estacion.py entrada [-n 10]     issue tickets and open a printable page with their QR codes
    estacion.py salida                read QR codes with the camera; barrier on the ESP32
    estacion.py salida --pluma-url U  same, opening the barrier with POST U
    estacion.py salida --sin-pluma    same, without a barrier

Needs CORE_URL and STATION_KEY in the environment (``make entrada`` and ``make salida`` set them).
"""

import argparse
import json
import os
import pathlib
import sys
import threading
import time
import urllib.error
import urllib.request
import webbrowser
from collections.abc import Callable
from html import escape
from typing import Protocol

BAUD = 115200
PORT_HINTS = ("usbserial", "usbmodem", "slab", "wchusb", "ttyusb", "ttyacm")
SAME_QR_SECONDS = 3  # a ticket must leave the camera this long before it is read again
BANNER_SECONDS = 4  # minimum time the answer stays on the exit screen
GREEN, RED = (60, 140, 20), (40, 30, 200)  # BGR
# Text for each reason of core. OpenCV fonts have no accents.
BANNERS = {
    "paid": ("ACEPTADO", "Pago confirmado. Buen viaje"),
    "free": ("ACEPTADO", "Sin costo. Buen viaje"),
    "not_paid": ("NO PAGADO", "Escanea el QR de tu boleto y paga con CoDi"),
    "grace_expired": ("NO ACEPTADO", "Se acabo el tiempo para salir"),
    "already_used": ("NO ACEPTADO", "Este boleto ya se uso"),
    "invalid_ticket": ("NO ACEPTADO", "No reconocemos este boleto"),
}
OUTPUT = pathlib.Path(__file__).parent / "boletos"


def call_core(path: str, body: dict) -> dict:
    """POST to core with the station key."""
    request = urllib.request.Request(  # noqa: S310 (URL comes from configuration)
        os.environ["CORE_URL"].rstrip("/") + path,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {os.environ['STATION_KEY']}", "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=15) as answer:  # noqa: S310
        return json.load(answer)


class Barrier(Protocol):
    """What a station needs from a barrier. Implement it to support other equipment."""

    def apply(self, result: dict) -> None:
        """Act on core's answer: ``{"open": bool, "reason": str, ...}``."""


class HttpBarrier:
    """A networked relay or a provider's controller: POST the answer of core to its URL, only when it must open."""

    def __init__(self, url: str):
        """Use the given URL."""
        if not url.startswith(("http://", "https://")):
            sys.exit("--pluma-url debe empezar con http:// o https://")
        self.url = url

    def apply(self, result: dict) -> None:
        """Open the barrier. A denied exit sends nothing, so a plain relay can never open by mistake."""
        if not result["open"]:
            return
        request = urllib.request.Request(  # noqa: S310 (scheme checked above)
            self.url, data=json.dumps(result).encode(), headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=5):  # noqa: S310
                pass
        except (urllib.error.URLError, TimeoutError) as error:
            print(f"Aviso: la pluma no respondió: {error}")


class SerialBarrier:
    """Sample hardware: the ESP32 running esp32-poc/pluma: takes OPEN and DENY, answers OPENED, CLOSED and DENIED."""

    def __init__(self, port: str | None = None):
        """Open the serial port and wait for READY (opening it restarts the board)."""
        import serial
        from serial.tools import list_ports

        if port is None:
            found = [p.device for p in list_ports.comports() if any(h in p.device.lower() for h in PORT_HINTS)]
            if not found:
                sys.exit("No encuentro el ESP32. Conéctalo por USB, o usa --sin-pluma.")
            port = found[0]
        self.serial = serial.Serial(port, BAUD, timeout=0.2)
        print(f"ESP32 en {port}")
        if not self.wait_for("READY", 5):
            print("Aviso: el ESP32 no respondió READY; ¿tiene cargado pluma.ino?")

    def wait_for(self, expected: str, seconds: float) -> bool:
        """Read lines until the expected one arrives."""
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if self.serial.readline().decode(errors="replace").strip("\0 \r\n") == expected:
                return True
        return False

    def apply(self, result: dict) -> None:
        """Open the barrier (and wait until it closes), or blink the red LED."""
        open_barrier = result["open"]
        self.serial.reset_input_buffer()
        self.serial.write(b"OPEN\n" if open_barrier else b"DENY\n")
        if not self.wait_for("CLOSED" if open_barrier else "DENIED", 12):
            print("Aviso: el ESP32 no confirmó la orden.")


def check_out(qr: str, barrier: Barrier | None, show: Callable[[dict], None]) -> None:
    """Ask core about a scanned QR, show the answer and move the barrier."""
    try:
        result = call_core("/exit", {"qr": qr, "stationId": "salida-1"})
    except (urllib.error.URLError, TimeoutError) as error:
        result = {"open": False, "reason": f"core no responde: {error}"}
    print(f"{time.strftime('%H:%M:%S')}  {'ABRE' if result['open'] else 'NO ABRE'}  {result['reason']}")
    show(result)
    if barrier:
        barrier.apply(result)


def draw_banner(frame, result: dict) -> None:
    """Write core's answer over the camera picture: green if it opens, red if not."""
    import cv2

    title, detail = BANNERS.get(result["reason"], ("NO DISPONIBLE", "Intenta de nuevo"))
    height, width = frame.shape[:2]
    cv2.rectangle(frame, (0, 0), (width, int(height * 0.3)), GREEN if result["open"] else RED, cv2.FILLED)
    for text, share, baseline in ((title, 0.6, 0.15), (detail, 0.8, 0.26)):
        thickness = max(2, round(width / (250 if text == title else 640)))
        unit = cv2.getTextSize(text, cv2.FONT_HERSHEY_DUPLEX, 1, thickness)[0]
        scale = min(width * share / unit[0], height * (0.1 if text == title else 0.05) / unit[1])
        left = int((width - unit[0] * scale) / 2)
        cv2.putText(frame, text, (left, int(height * baseline)), cv2.FONT_HERSHEY_DUPLEX, scale, (255, 255, 255),
                    thickness, cv2.LINE_AA)


def entrance(count: int) -> None:
    """Issue tickets, print their links and open a printable page."""
    import segno

    cards = []
    for _ in range(count):
        ticket = call_core("/tickets", {"stationId": "entrada-1"})
        print(ticket["qr"])
        entered = time.strftime("%d/%m/%Y %H:%M", time.localtime(ticket["enteredAt"]))
        svg = segno.make(ticket["qr"], error="m", micro=False).svg_inline(scale=5)
        cards.append(f"<section><h1>PEAJE</h1><p>Entrada {escape(entered)}</p>{svg}"
                     f"<p>Escanea para pagar con CoDi</p><small>{escape(ticket['ticketId'][:8])}</small></section>")
    OUTPUT.mkdir(exist_ok=True)
    page = OUTPUT / f"boletos-{time.strftime('%Y%m%d-%H%M%S')}.html"
    page.write_text(
        "<!DOCTYPE html><html lang=\"es\"><meta charset=\"utf-8\"><title>Boletos</title><style>"
        "body{font-family:system-ui;margin:0}section{width:72mm;padding:4mm;text-align:center;break-after:page}"
        "h1{margin:0}p{margin:2mm}svg{width:60mm;height:60mm}</style>" + "".join(cards) + "</html>",
        encoding="utf-8",
    )
    webbrowser.open(page.as_uri())


def exit_lane(barrier: Barrier | None, camera_index: int) -> None:
    """Read QR codes with the camera until q is pressed."""
    import cv2

    camera = cv2.VideoCapture(camera_index)
    if not camera.isOpened():
        sys.exit("No pude abrir la cámara. Da permiso a la terminal en Ajustes > Privacidad y seguridad > Cámara.")
    detector = cv2.QRCodeDetector()
    last_qr, last_seen = "", 0.0
    answer: dict | None = None
    answered = 0.0
    worker: threading.Thread | None = None

    def show(result: dict) -> None:
        nonlocal answer, answered
        answer, answered = result, time.monotonic()

    print("Muestra el boleto a la cámara. Tecla q en la ventana para salir.")
    while True:
        ok, frame = camera.read()
        if not ok:
            sys.exit("La cámara dejó de responder.")
        busy = worker is not None and worker.is_alive()
        screen = frame.copy()
        if answer and (busy or time.monotonic() - answered < BANNER_SECONDS):
            draw_banner(screen, answer)
        cv2.imshow("Salida", screen)
        if cv2.waitKey(1) & 0xFF == ord("q"):
            return
        if busy:  # one car at a time: nothing is read until the barrier finishes
            last_seen = time.monotonic()
            continue
        try:
            qr = detector.detectAndDecode(frame)[0]
        except cv2.error:  # some partial codes make the decoder fail
            continue
        if not qr:
            continue
        if qr != last_qr or time.monotonic() - last_seen > SAME_QR_SECONDS:
            answer = None
            worker = threading.Thread(target=check_out, args=(qr, barrier, show), daemon=True)
            worker.start()
        last_qr, last_seen = qr, time.monotonic()


def main() -> None:
    """Parse the command line."""
    parser = argparse.ArgumentParser()
    commands = parser.add_subparsers(dest="command", required=True)
    entry = commands.add_parser("entrada")
    entry.add_argument("-n", type=int, default=1)
    leave = commands.add_parser("salida")
    leave.add_argument("--sin-pluma", action="store_true")
    leave.add_argument("--pluma-url")
    leave.add_argument("--puerto")
    leave.add_argument("--camara", type=int, default=0)
    args = parser.parse_args()
    for name in ("CORE_URL", "STATION_KEY"):
        if not os.environ.get(name):
            sys.exit(f"Falta {name}. Usa make entrada o make salida.")
    if args.command == "entrada":
        entrance(args.n)
    else:
        if args.sin_pluma:
            barrier = None
        elif args.pluma_url:
            barrier = HttpBarrier(args.pluma_url)
        else:
            barrier = SerialBarrier(args.puerto)
        exit_lane(barrier, args.camara)


if __name__ == "__main__":
    main()
