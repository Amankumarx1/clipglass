import ipaddress
import os
from fastapi import Request
from app.config import settings


_TRUSTED_PROXY_NETWORKS = (
    ipaddress.ip_network("127.0.0.0/8"),
    ipaddress.ip_network("10.0.0.0/8"),
    ipaddress.ip_network("172.16.0.0/12"),
    ipaddress.ip_network("192.168.0.0/16"),
    ipaddress.ip_network("169.254.0.0/16"),
    ipaddress.ip_network("::1/128"),
    ipaddress.ip_network("fc00::/7"),
    ipaddress.ip_network("fe80::/10"),
)


def _is_internal_network_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
        return any(ip in net for net in _TRUSTED_PROXY_NETWORKS)
    except ValueError:
        return False


def _is_trusted_proxy_peer(host: str) -> bool:
    """Return True if the TCP peer is a trusted reverse proxy (loopback or RFC1918/ULA internal network)."""
    if settings.TRUST_PROXY_HEADERS or os.environ.get("VERCEL") or os.environ.get("VERCEL_ENV"):
        return True
    return _is_internal_network_ip(host)


def get_real_client_ip(request: Request) -> str:
    """
    Safely extract real client IP address across reverse proxies (Vercel, Cloudflare, Nginx, Caddy, Traefik, Docker).
    Only trusts forwarding headers when the direct socket peer is a trusted proxy (loopback/private network,
    Vercel edge runtime, or TRUST_PROXY_HEADERS=true) so external clients cannot spoof rate-limit IPs.
    """
    peer_host = request.client.host if (request.client and request.client.host) else ""
    if peer_host and _is_trusted_proxy_peer(peer_host):
        # 0. Vercel edge-verified client IP
        vercel_ip = request.headers.get("X-Vercel-Forwarded-For")
        if vercel_ip and is_valid_ip(vercel_ip.split(",")[0].strip()):
            return vercel_ip.split(",")[0].strip()

        # 1. Cloudflare header
        cf_ip = request.headers.get("CF-Connecting-IP")
        if cf_ip and is_valid_ip(cf_ip.strip()):
            return cf_ip.strip()

        # 2. True-Client-IP (Cloudflare Enterprise / Akamai)
        true_client_ip = request.headers.get("True-Client-IP")
        if true_client_ip and is_valid_ip(true_client_ip.strip()):
            return true_client_ip.strip()

        # 3. X-Forwarded-For header: prefer rightmost non-proxy IP so client-prepended spoof entries are ignored
        x_forwarded_for = request.headers.get("X-Forwarded-For")
        if x_forwarded_for:
            ips = [ip.strip() for ip in x_forwarded_for.split(",") if is_valid_ip(ip.strip())]
            for ip in reversed(ips):
                if not _is_internal_network_ip(ip):
                    return ip
            if ips:
                return ips[0]

        # 4. X-Real-IP
        x_real_ip = request.headers.get("X-Real-IP")
        if x_real_ip and is_valid_ip(x_real_ip.strip()):
            return x_real_ip.strip()

    # 5. Direct socket connection
    if peer_host:
        return peer_host

    return "127.0.0.1"

def is_valid_ip(ip_str: str) -> bool:
    """Validate IPv4 or IPv6 format."""
    try:
        ipaddress.ip_address(ip_str)
        return True
    except ValueError:
        return False
