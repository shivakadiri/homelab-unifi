from __future__ import annotations

import platform
import re
import socket
import subprocess


def primary_lan_ip() -> str | None:
    """Return this machine's primary LAN IPv4 (non-loopback)."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(0.5)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        if ip and not ip.startswith("127."):
            return ip
    except OSError:
        pass
    return None


def default_gateway_ip() -> str | None:
    """Return the default gateway IP (often the UniFi console / UDM)."""
    system = platform.system()
    try:
        if system == "Darwin":
            out = subprocess.check_output(
                ["route", "-n", "get", "default"],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            for line in out.splitlines():
                if "gateway:" in line.lower():
                    return line.split(":", 1)[1].strip() or None
        elif system == "Linux":
            out = subprocess.check_output(
                ["ip", "route", "show", "default"],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            match = re.search(r"default via (\d+\.\d+\.\d+\.\d+)", out)
            if match:
                return match.group(1)
        elif system == "Windows":
            out = subprocess.check_output(
                ["route", "print", "0.0.0.0"],
                text=True,
                stderr=subprocess.DEVNULL,
            )
            for line in out.splitlines():
                parts = line.split()
                if parts and parts[0] == "0.0.0.0" and len(parts) >= 3:
                    cand = parts[2]
                    if re.match(r"\d+\.\d+\.\d+\.\d+", cand):
                        return cand
    except (OSError, subprocess.CalledProcessError):
        return None
    return None


def resolve_unifi_host() -> str | None:
    """
    Pick UniFi controller host on the local network.
    Prefer gateway (UDM/UDR/USG), then unifi.local, then this machine.
    """
    gateway = default_gateway_ip()
    if gateway:
        return gateway
    for name in ("unifi.local", "unifi"):
        try:
            return socket.gethostbyname(name)
        except OSError:
            continue
    return primary_lan_ip()


def default_unifi_url(*, scheme: str = "https") -> str | None:
    host = resolve_unifi_host()
    if not host:
        return None
    return f"{scheme}://{host}"
