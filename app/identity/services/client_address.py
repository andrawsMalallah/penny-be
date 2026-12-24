"""Visitor address used only to separate request limits; never stored or treated as identity."""

import ipaddress

from django.conf import settings
from django.http import HttpRequest


def client_address(request: HttpRequest) -> str:
    connection_address = request.META.get("REMOTE_ADDR", "unknown")
    if not settings.CLIENT_ADDRESS_HEADER:
        return connection_address
    try:
        visitor = ipaddress.ip_address(request.META.get(settings.CLIENT_ADDRESS_HEADER, "").strip())
    except ValueError:
        return connection_address
    if visitor.version == 6 and visitor.ipv4_mapped:
        # Every IPv4 visitor written this way would otherwise fall in the same IPv6 network.
        return str(visitor.ipv4_mapped)
    if visitor.version == 6:
        # One subscriber controls a whole /64, so rotating inside it must not reset limits.
        return str(ipaddress.ip_network((visitor, 64), strict=False))
    return str(visitor)
