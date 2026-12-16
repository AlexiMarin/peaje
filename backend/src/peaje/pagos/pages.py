"""Minimal HTML for the page the QR opens. Only enough UI to drive the flow: fee, time and how to pay with CoDi."""

from datetime import UTC, datetime
from html import escape
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from peaje.common import config

STYLE = """
body{font-family:system-ui,-apple-system,sans-serif;max-width:28rem;margin:0 auto;padding:2rem 1.25rem;color:#111}
h1{font-size:1.1rem;font-weight:600;margin:0 0 1.5rem}
.amount{font-size:3rem;font-weight:700;margin:.25rem 0}
dl{display:grid;grid-template-columns:auto 1fr;gap:.4rem 1rem;margin:1.5rem 0}
dt{color:#666}dd{margin:0;text-align:right}
button{width:100%;padding:1rem;font-size:1.1rem;font-weight:600;border:0;border-radius:.75rem;background:#111;color:#fff}
button.other{background:#fff;color:#111;border:1px solid #111;margin-top:1rem}
.qr{display:block;width:100%;max-width:22rem;margin:1rem auto}
label{display:block;font-weight:600;margin:0 0 .4rem}
input{box-sizing:border-box;width:100%;padding:.9rem;font-size:1.2rem;border:1px solid #999;border-radius:.75rem;
margin:0 0 .8rem}
.note{color:#666;font-size:.9rem}.ok{color:#0a7d34}.error{color:#b00020}
"""


def _time(epoch: int) -> str:
    try:
        zone = ZoneInfo(config.timezone())
    except ZoneInfoNotFoundError:
        zone = UTC
    return datetime.fromtimestamp(epoch, zone).strftime("%H:%M")


def _layout(body: str, refresh_seconds: int = 0) -> str:
    refresh = f'<meta http-equiv="refresh" content="{refresh_seconds}">' if refresh_seconds else ""
    return (
        "<!DOCTYPE html><html lang=\"es\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"{refresh}<title>Peaje · Pago de estacionamiento</title><style>{STYLE}</style></head>"
        f"<body><h1>Pago de estacionamiento</h1>{body}</body></html>"
    )


def _details(entered_at: int, duration: str) -> str:
    return f"<dl><dt>Entrada</dt><dd>{_time(entered_at)}</dd><dt>Tiempo</dt><dd>{escape(duration)}</dd></dl>"


def pending(token: str, entered_at: int, duration: str, amount: str, demo_charge: str = "", error: str = "") -> str:
    """Page of an unpaid ticket: the fee now, the phone number that gets the CoDi request, and the QR option.

    ``demo_charge`` is what is really charged when a demo scales the fee down.
    """
    demo = f"<p>Es una demo: se cobran <strong>{escape(demo_charge)}</strong> reales.</p>" if demo_charge else ""
    problem = f"<p class=\"error\" role=\"alert\">{escape(error)}</p>" if error else ""
    return _layout(
        "<p class=\"note\">Total a pagar</p>"
        f"<p class=\"amount\">{escape(amount)}</p>{demo}{_details(entered_at, duration)}"
        f"<form method=\"post\" action=\"/t/{escape(token)}/pay\">{problem}"
        "<label for=\"phone\">Tu celular registrado en CoDi</label>"
        "<input id=\"phone\" name=\"phone\" type=\"tel\" inputmode=\"tel\" autocomplete=\"tel-national\" "
        "placeholder=\"10 dígitos\" maxlength=\"20\" required>"
        f"<button type=\"submit\">Pagar {escape(demo_charge or amount)} con CoDi</button></form>"
        "<p class=\"note\">Te llega el cobro a la app de tu banco y ahí lo aceptas. Sin comisión. "
        "No guardamos tu número.</p>"
        f"<form method=\"post\" action=\"/t/{escape(token)}/qr\">"
        "<button class=\"other\" type=\"submit\">Pagar con QR de CoDi</button></form>"
        "<p class=\"note\">Si no sabes qué número registraste en CoDi: escanea el QR con la app de un banco.</p>"
    )


def waiting(token: str, charge: str) -> str:
    """Page shown while the customer accepts the request in their bank app. Reloads itself until it is paid."""
    return _layout(
        f"<p class=\"amount\">{escape(charge)}</p>"
        "<p><strong>Abre la app de tu banco y acepta el cobro con CoDi.</strong></p>"
        "<p class=\"note\">Tienes 6 minutos. Al pagar, regresa aquí: esta página se actualiza sola.</p>"
        f"<p class=\"note\"><a href=\"/t/{escape(token)}?volver=1\">No me llegó o quiero usar otro número</a></p>",
        refresh_seconds=3,
    )


def qr(token: str, charge: str, image: str) -> str:
    """Page with the CoDi QR. Reloads itself until it is paid."""
    source = f"data:image/png;base64,{escape(image)}"
    return _layout(
        f"<p class=\"amount\">{escape(charge)}</p>"
        "<p><strong>Escanea este QR de CoDi con la app de tu banco.</strong></p>"
        f"<img class=\"qr\" src=\"{source}\" alt=\"QR de CoDi para pagar {escape(charge)}\">"
        "<p class=\"note\">Tienes 6 minutos. Al pagar, esta página se actualiza sola.</p>"
        "<p class=\"note\">¿Tu banco está en este mismo celular? "
        f"<a href=\"{source}\" download=\"peaje-codi.png\">Guarda la imagen</a> y ábrela desde la app de tu banco, "
        "si lo permite, o pide la solicitud a tu celular.</p>"
        f"<p class=\"note\"><a href=\"/t/{escape(token)}?volver=1\">Pagar de otra forma</a></p>",
        refresh_seconds=3,
    )


def free(entered_at: int, duration: str) -> str:
    """Page of a ticket still inside the free minutes."""
    return _layout(
        f"<p class=\"amount ok\">$0.00</p>{_details(entered_at, duration)}"
        "<p class=\"note\">Sin costo todavía: puedes salir sin pagar.</p>"
    )


def paid(entered_at: int, paid_at: int, amount: str, exit_until: int) -> str:
    """Page of a paid ticket."""
    return _layout(
        f"<p class=\"amount ok\">Pagado</p><dl><dt>Entrada</dt><dd>{_time(entered_at)}</dd>"
        f"<dt>Pago</dt><dd>{_time(paid_at)}</dd><dt>Monto</dt><dd>{escape(amount)}</dd></dl>"
        f"<p>Tienes hasta las <strong>{_time(exit_until)}</strong> para salir.</p>"
    )


def message(text: str, error: bool = False) -> str:
    """Return a page with a single message (ticket not found, pey unavailable...)."""
    css = "error" if error else "note"
    return _layout(f"<p class=\"{css}\">{escape(text)}</p>")
