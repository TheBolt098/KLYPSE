"""Read media granted to a workspace in the operator's source catalog."""
import http.client
import ipaddress
import json
import os
import socket
import ssl
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urljoin, urlsplit, urlunsplit

from fastapi import HTTPException


def platform(url):
    try:
        parsed = urlsplit(url)
        host = parsed.hostname
        if not host or parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
            raise ValueError
        for name, domains in {"YouTube": ("youtube.com", "youtu.be"), "Twitch": ("twitch.tv",),
                              "Kick": ("kick.com",)}.items():
            if any(host == d or host.endswith("." + d) for d in domains):
                return name
        return "Direct media"
    except ValueError as exc:
        raise HTTPException(422, "Enter an HTTP or HTTPS source link.") from exc


def source_for(url, wid):
    platform(url)
    filename = os.getenv("KLYPSE_SOURCE_CATALOG")
    if not filename:
        return {}
    try:
        entry = json.loads(Path(filename).read_text()).get(url, {})
        return entry if entry.get("workspace_id") == wid else {}
    except (OSError, AttributeError, ValueError) as exc:
        raise HTTPException(503, "Source catalog configuration is unavailable.") from exc


@contextmanager
def open_https(url):
    """Pin a public address while retaining TLS hostname verification. No redirects."""
    p = urlsplit(url)
    if p.scheme != "https" or not p.hostname or p.username or p.password or p.port not in (443, None):
        raise ValueError("An authorized HTTPS media endpoint is required.")
    addresses = socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global or ipaddress.ip_address(a[4][0]).is_multicast for a in addresses):
        raise ValueError("Media origin must resolve to public unicast addresses.")
    sock = socket.create_connection((addresses[0][4][0], 443), timeout=12)
    conn = http.client.HTTPSConnection(p.hostname, timeout=12)
    try:
        conn.sock = ssl.create_default_context().wrap_socket(sock, server_hostname=p.hostname)
        conn.request("GET", urlunsplit(("", "", p.path or "/", p.query, "")), headers={"Accept-Encoding": "identity"})
        response = conn.getresponse()
        if response.status != 200:
            raise ValueError("Authorized origin refused the media request.")
        yield response
    finally:
        conn.close()
        sock.close()


def transfer(url, dest, limit, deadline):
    total = 0
    with open_https(url) as response:
        while time.monotonic() < deadline:
            block = response.read1(65536)
            if not block:
                return total
            total += len(block)
            if total > limit:
                raise ValueError("Media exceeds the transfer size limit.")
            dest.write(block)
    raise TimeoutError("Media transfer deadline exceeded.")


def stream_bytes(url, output, stop):
    """Forward direct video or a same-origin MPEG-TS HLS rendition into FFmpeg's stdin."""
    if not urlsplit(url).path.lower().endswith(".m3u8"):
        with open_https(url) as response:
            while not stop.is_set():
                data = response.read1(65536)
                if not data:
                    return
                output.write(data)
        return
    origin = urlsplit(url).netloc

    def child(base, uri):
        resolved = urljoin(base, uri)
        if urlsplit(resolved).netloc != origin or urlsplit(resolved).scheme != "https":
            raise ValueError("Use an operator-approved same-origin rendition.")
        return resolved

    last = None
    for _ in range(2):
        with open_https(url) as response:
            raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError("Playlist exceeds size limit.")
        lines = raw.decode("utf-8-sig").splitlines()
        if not lines or lines[0].strip() != "#EXTM3U":
            raise ValueError("Invalid HLS playlist.")
        variants = [i for i, line in enumerate(lines) if line.startswith("#EXT-X-STREAM-INF:")]
        if not variants:
            break
        url = child(url, lines[variants[0] + 1].strip())
    else:
        raise ValueError("Nested master playlists are unsupported.")
    while not stop.is_set():
        # An encrypted, byterange or fragmented MP4 feed needs an approved direct rendition.
        if any(l.startswith(("#EXT-X-KEY", "#EXT-X-BYTERANGE", "#EXT-X-MAP")) for l in lines):
            raise ValueError("Select an unencrypted MPEG-TS HLS rendition.")
        seq = next((int(l.split(":")[1]) for l in lines if l.startswith("#EXT-X-MEDIA-SEQUENCE:")), 0)
        segments = [child(url, l.strip()) for l in lines if l.strip() and not l.startswith("#")]
        if last is None:
            last = seq + max(len(segments) - 3, 0) - 1
        for offset, segment in enumerate(segments):
            if stop.is_set():
                return
            if seq + offset > last:
                transfer(segment, output, 32 * 1024**2, time.monotonic() + 30)
                last = seq + offset
        if "#EXT-X-ENDLIST" in lines or stop.wait(1):
            return
        with open_https(url) as response:
            raw = response.read(262145)
        if len(raw) > 262144:
            raise ValueError("Playlist exceeds size limit.")
        lines = raw.decode("utf-8-sig").splitlines()
