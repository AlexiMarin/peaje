"""Run pagos as an HTTP server: python -m peaje.pagos."""

from peaje.common.localserver import serve
from peaje.pagos.handler import router

serve(router)
