"""Run core as an HTTP server in the local network: python -m peaje.core."""

from peaje.common.localserver import serve
from peaje.core.handler import router

serve(router)
