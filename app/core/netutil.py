"""Utilidades de red: IPs locales y direcciones de broadcast."""

from __future__ import annotations

import ipaddress
import socket

import ifaddr  # dependencia de zeroconf


def local_ipv4_networks() -> list[ipaddress.IPv4Interface]:
    """Interfaces IPv4 no-loopback (ip + máscara)."""
    nets: list[ipaddress.IPv4Interface] = []
    for adapter in ifaddr.get_adapters():
        for ip in adapter.ips:
            if not isinstance(ip.ip, str):
                continue  # IPv6
            try:
                iface = ipaddress.IPv4Interface(f"{ip.ip}/{ip.network_prefix}")
            except ValueError:
                continue
            if iface.ip.is_loopback or iface.ip.is_link_local:
                continue
            nets.append(iface)
    return nets


def local_ipv4_addresses() -> list[str]:
    addrs = [str(n.ip) for n in local_ipv4_networks()]
    return addrs or ["127.0.0.1"]


def broadcast_addresses() -> list[str]:
    """Broadcast dirigido de cada interfaz + el global."""
    out = {"255.255.255.255"}
    for n in local_ipv4_networks():
        if n.network.prefixlen < 31:
            out.add(str(n.network.broadcast_address))
    return sorted(out)


def make_broadcast_socket(port: int) -> socket.socket:
    """Socket UDP que varias instancias pueden compartir (mismo puerto)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError:
            pass
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    sock.bind(("", port))
    sock.setblocking(False)
    return sock
