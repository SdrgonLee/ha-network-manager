"""Validate Supervisor identity and registered LAN destinations."""

from dataclasses import dataclass
from ipaddress import IPv4Address, IPv6Address, ip_address, ip_network
import re
from urllib.parse import urlsplit, urlunsplit


LAN_NETWORKS = tuple(map(ip_network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "fd00::/8")))
HA_NETWORKS = tuple(map(ip_network, ("172.30.32.0/23", "fd0c:ac1e:2100::/48")))


@dataclass(frozen=True)
class Device:
    name: str
    url: str
    address: IPv4Address | IPv6Address
    port: int
    icon: str
    verify_ssl: bool
    mode: str = "browser"
    proxy_cert_sha256: bytes | None = None


def supervisor_owner(peer, headers) -> str | None:
    if not peer or peer[0] != "172.30.32.2":
        return None
    identities = headers.getall("X-Remote-User-Id", [])
    groups = headers.getall("X-Remote-User-Groups", [])
    if (
        len(identities) == 1 and re.fullmatch("[0-9a-f]{32}", identities[0])
        and len(groups) == 1 and "system-admin" in groups[0].split(",")
    ):
        return identities[0]
    return None


def parse_address(value: str) -> IPv4Address | IPv6Address:
    if not isinstance(value, str) or "%" in value:
        raise ValueError("invalid IP literal")
    return ip_address(value)


def load_devices(options: dict) -> tuple[Device, ...]:
    if not isinstance(options, dict):
        raise ValueError("invalid configuration")
    entries = options.get("devices", [])
    blocked = options.get("ha_host_ips", [])
    if not isinstance(entries, list) or not isinstance(blocked, list) or (entries and not blocked):
        raise ValueError("ha_host_ips is required when devices are configured")
    blocked_addresses = {parse_address(value) for value in blocked}

    devices = []
    for index, entry in enumerate(entries, 1):
        try:
            if not isinstance(entry, dict):
                raise ValueError
            name = entry["name"].strip()
            url = entry["url"]
            icon = entry.get("icon", "mdi:lan")
            verify_ssl = entry.get("verify_ssl", True)
            mode = entry.get("mode", "browser")
            fingerprint = entry.get("proxy_cert_sha256")
            if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 or c == "\\" for c in url):
                raise ValueError
            location = urlsplit(url)
            address = parse_address(location.hostname)
            if (
                not name or len(name) > 120 or type(verify_ssl) is not bool
                or mode not in ("browser", "proxy")
                or not isinstance(icon, str) or not re.fullmatch("mdi:[a-z0-9-]{1,64}", icon)
                or location.scheme not in ("http", "https") or "@" in location.netloc
                or location.port == 0 or location.netloc.endswith(":")
                or not any(address in network for network in LAN_NETWORKS)
                or address in blocked_addresses or any(address in network for network in HA_NETWORKS)
            ):
                raise ValueError
            if fingerprint is not None and (
                location.scheme != "https" or not verify_ssl
                or not isinstance(fingerprint, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", fingerprint)
            ):
                raise ValueError
            port = location.port or (443 if location.scheme == "https" else 80)
            host = str(address) if address.version == 4 else f"[{address}]"
            if location.port is not None:
                host = f"{host}:{port}"
            url = urlunsplit((location.scheme, host, location.path or "/", location.query, location.fragment))
        except (AttributeError, KeyError, ValueError) as error:
            raise ValueError(f"invalid device configuration at row {index}") from error
        devices.append(Device(name, url, address, port, icon, verify_ssl, mode,
                              bytes.fromhex(fingerprint) if fingerprint else None))
    return tuple(devices)
