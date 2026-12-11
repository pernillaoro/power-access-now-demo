"""Read members of a remote zip file with HTTP Range requests, without downloading it all."""
from __future__ import annotations

import io
import time
import urllib.error
import urllib.request

USER_AGENT = "natkollen/1.0 (research prototype)"


def http_get(url: str, headers: dict | None = None, timeout: int = 60, retries: int = 3) -> bytes:
    hdrs = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=hdrs), timeout=timeout) as resp:
                return resp.read()
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if attempt == retries - 1:
                raise
            time.sleep(2 * (attempt + 1))
    raise RuntimeError("unreachable")


def remote_size(url: str) -> int | None:
    """Content length of url, or None if it does not exist (404/403)."""
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return int(resp.headers["Content-Length"])
    except urllib.error.HTTPError as e:
        if e.code in (403, 404):
            return None
        raise


class HttpRangeFile(io.RawIOBase):
    """Seekable, read-only file over HTTP. Good enough for zipfile.ZipFile."""

    def __init__(self, url: str, size: int | None = None, block: int = 1 << 16):
        self.url = url
        self.size = size if size is not None else remote_size(url)
        if self.size is None:
            raise FileNotFoundError(url)
        self.pos = 0
        self.block = block
        self._buf_start = 0
        self._buf = b""

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        base = {0: 0, 1: self.pos, 2: self.size}[whence]
        self.pos = max(0, base + offset)
        return self.pos

    def read(self, n: int = -1) -> bytes:
        if n is None or n < 0:
            n = self.size - self.pos
        n = min(n, self.size - self.pos)
        if n <= 0:
            return b""
        end = self.pos + n
        buf_end = self._buf_start + len(self._buf)
        if not (self._buf_start <= self.pos and end <= buf_end):
            fetch_end = min(self.size, max(end, self.pos + self.block))
            self._buf = http_get(self.url, {"Range": f"bytes={self.pos}-{fetch_end - 1}"})
            self._buf_start = self.pos
        out = self._buf[self.pos - self._buf_start: end - self._buf_start]
        self.pos += len(out)
        return out

    def readinto(self, b) -> int:
        data = self.read(len(b))
        b[: len(data)] = data
        return len(data)
