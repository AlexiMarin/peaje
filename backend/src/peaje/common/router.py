"""Route table shared by the Lambda entry point and the local HTTP server.

Handlers receive API Gateway HTTP API (payload 2.0) events. In AWS the event comes from API Gateway; in the local
network the HTTP server builds the same event, so the business code is identical in both deployments.
"""

from collections.abc import Callable

from peaje.common import apigw, log
from peaje.common.errors import ApiError

Handler = Callable[[dict], dict]


class Router:
    """Dispatches events by route key, such as ``GET /t/{token}``."""

    def __init__(self, routes: dict[str, Handler], on_error: Callable[[dict], dict] | None = None):
        """Create a router. ``on_error`` builds the answer for unexpected errors (JSON 500 by default)."""
        self.routes = routes
        self.on_error = on_error
        self._patterns = [(key, key.split(" ", 1)[0], key.split(" ", 1)[1].strip("/").split("/"))
                          for key in routes]

    def __call__(self, event: dict, context=None) -> dict:
        """Lambda entry point."""
        route = event.get("routeKey", "")
        handler = self.routes.get(route)
        try:
            if handler is None:
                raise ApiError(404, "NOT_FOUND", "Not found.")
            return handler(event)
        except ApiError as error:
            return apigw.error_response(error)
        except Exception:
            log.error("unhandled error", route=route, exc_info=True)
            if self.on_error:
                return self.on_error(event)
            return apigw.error_response(ApiError(500, "INTERNAL_ERROR", "Unexpected error."))

    def match(self, method: str, path: str) -> tuple[str, dict] | None:
        """Return the route key and path parameters of a request, or None."""
        segments = path.strip("/").split("/")
        for key, route_method, pattern in self._patterns:
            if route_method != method or len(pattern) != len(segments):
                continue
            params = {}
            for expected, actual in zip(pattern, segments, strict=True):
                if expected.startswith("{") and expected.endswith("}"):
                    if not actual:
                        break
                    params[expected[1:-1]] = actual
                elif expected != actual:
                    break
            else:
                return key, params
        return None
