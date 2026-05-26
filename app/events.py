"""Datadog events + service checks via DogStatsD.

DogStatsD is a small, fire-and-forget UDP protocol. When the DD Agent
sidecar is running (docker-compose --profile datadog), the agent listens
on UDP 8125 and forwards events / service checks to Datadog SaaS. When
it isn't running, the send becomes a UDP write to nowhere — silently
dropped, no impact on the orchestrator.

We use this to post a handful of high-value lifecycle moments:

  - Bootstrap complete / failed at boot
  - Datadog alert ingested (so DD's event stream shows the round-trip)
  - Devin run terminal (one event per finished/failed run)
  - Run blocked or `out_of_credits` (so on-call sees it without setting
    up a monitor for every detail)

Why not just rely on logs?
  - DD events are a first-class object in Datadog: searchable in the
    event stream, attachable to dashboard widgets, can drive monitors.
  - Lifecycle events are the right "story arc" hooks to overlay on top
    of metrics graphs.

Why not the datadog Python lib?
  - Adds a dependency for ~40 lines of code. The wire protocol is small
    and well-documented; we just write the UDP packet directly.
"""

from __future__ import annotations

import logging
import os
import socket
from typing import Iterable

log = logging.getLogger(__name__)


# DD Agent sidecar binds DogStatsD on UDP 8125 by default. The orchestrator
# container resolves `dd-agent` via Docker's embedded DNS.
_HOST = os.environ.get("DD_DOGSTATSD_HOST", "dd-agent")
_PORT = int(os.environ.get("DD_DOGSTATSD_PORT", "8125"))
_DEFAULT_TAGS = ("service:devin-orchestrator", "env:demo")

_sock: socket.socket | None = None


def _socket() -> socket.socket | None:
    """Lazily-created singleton UDP socket. None if DNS fails."""
    global _sock
    if _sock is not None:
        return _sock
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.setblocking(False)
        _sock = s
        return _sock
    except Exception:
        return None


def _send(packet: str) -> None:
    s = _socket()
    if s is None:
        return
    try:
        s.sendto(packet.encode(), (_HOST, _PORT))
    except (socket.gaierror, OSError):
        # Agent not reachable — drop silently. Logs still capture the event
        # and Prometheus metrics still reflect the underlying state.
        pass


def emit_event(
    title: str,
    text: str,
    *,
    alert_type: str = "info",  # info | success | warning | error
    aggregation_key: str | None = None,
    tags: Iterable[str] = (),
) -> None:
    """Send a DogStatsD `_e` event packet.

    Format: `_e{title.len,text.len}:title|text|d:timestamp|h:hostname|k:agg_key|t:alert_type|#tag:val`
    """
    title = title.replace("\n", " ").replace("|", "/")
    text = text.replace("\n", "\\n").replace("|", "/")
    parts = [f"_e{{{len(title)},{len(text)}}}:{title}|{text}"]
    if aggregation_key:
        parts.append(f"k:{aggregation_key}")
    parts.append(f"t:{alert_type}")
    all_tags = list(_DEFAULT_TAGS) + list(tags)
    parts.append("#" + ",".join(all_tags))
    _send("|".join(parts))


def emit_service_check(
    name: str,
    status: int,  # 0=OK 1=WARNING 2=CRITICAL 3=UNKNOWN
    *,
    message: str = "",
    tags: Iterable[str] = (),
) -> None:
    """Send a DogStatsD `_sc` service-check packet."""
    parts = [f"_sc|{name}|{status}"]
    all_tags = list(_DEFAULT_TAGS) + list(tags)
    parts.append("#" + ",".join(all_tags))
    if message:
        parts.append(f"m:{message.replace('|', '/').replace(chr(10),' ')}")
    _send("|".join(parts))
