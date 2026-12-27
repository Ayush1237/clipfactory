"""Internet awareness: is the laptop online, is an error just a network blip, offline/online notices."""
from __future__ import annotations

import socket
import time

_CACHE = {"t": 0.0, "ok": True}
NET_MARKERS = ("max retries exceeded", "failed to resolve", "getaddrinfo", "nameresolutionerror", "name or service",
               "connection aborted", "connection reset", "connectionreseterror", "remotedisconnected", "timed out",
               "timeout", "no route to host", "network is unreachable", "errno 11001", "errno 11004", "10054",
               "10060", "10065", "connection refused", "temporary failure in name resolution", "ssl: ",
               "eof occurred in violation", "connectionerror", "chunkedencodingerror", "incompleteread",
               "proxyerror", "httpsconnectionpool", "unable to connect", "network error")


def online(timeout: float = 4.0, cache_s: float = 30.0) -> bool:
    """True if we can open a TCP connection to the outside world (cached for `cache_s`)."""
    now = time.time()
    if now - _CACHE["t"] < cache_s:
        return bool(_CACHE["ok"])
    ok = False
    for host, port in (("graph.facebook.com", 443), ("www.google.com", 443), ("1.1.1.1", 443)):
        try:
            with socket.create_connection((host, port), timeout=timeout):
                ok = True
                break
        except OSError:
            continue
    _CACHE.update(t=now, ok=ok)
    return ok


def is_network_error(exc: BaseException | str) -> bool:
    try:
        import requests
        if isinstance(exc, (requests.ConnectionError, requests.Timeout)):
            return True
    except ImportError:
        pass
    if isinstance(exc, (socket.gaierror, socket.timeout, ConnectionError, TimeoutError)):
        return True
    msg = str(exc).lower()
    return any(m in msg for m in NET_MARKERS)


def note(ctx, is_online: bool) -> None:
    """Remember when the internet went down; announce once when it comes back."""
    from . import db
    from .services import telegram
    from .util import iso, parse_iso, utcnow
    since = db.kv_get(ctx.db, "offline_since")
    if not is_online and not since:
        db.kv_set(ctx.db, "offline_since", iso(utcnow()))
        ctx.log.warning("internet looks down - posting waits")
    elif is_online and since:
        db.kv_set(ctx.db, "offline_since", "")
        t0 = parse_iso(since)
        mins = int((utcnow() - t0).total_seconds() // 60) if t0 else 0
        if mins >= 3:
            telegram.send(f"📶 Internet back after {mins} min. Missed posts are re-planned automatically.")
