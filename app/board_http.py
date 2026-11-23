"""Authenticated requests stay on a configured loopback board service."""

import urllib.request
from urllib.parse import urlsplit


def endpoint(base, path):
    try:
        parsed = urlsplit(base)
        valid = (
            parsed.scheme == "http"
            and parsed.hostname in {"127.0.0.1", "localhost"}
            and parsed.port is not None
            and 0 < parsed.port < 65536
            and parsed.username is None
            and parsed.password is None
            and parsed.path in {"", "/"}
            and not parsed.query
            and not parsed.fragment
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError("Board service URL must be an explicit loopback HTTP host and port")
    return base.rstrip("/") + path


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def open_board(request, timeout):
    # Avoid forwarding board credentials through redirects or environment HTTP proxies.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect()).open(
        request, timeout=timeout
    )
