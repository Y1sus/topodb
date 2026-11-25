# Autor: Jesús Montalvo | jmontalvo_m@outlook.com
# Servidor SOCKS5 falso en memoria (RFC 1928 y 1929) para probar la autenticación sin red.
from __future__ import annotations

REPLY_OK = bytes([5, 0, 0, 1, 0, 0, 0, 0, 0, 0])


class FakeSocksServer:
    """Hace de socket: lo que el cliente envía alimenta una máquina de estados con respuestas."""

    def __init__(
        self,
        users: dict[str, str] | None = None,
        *,
        noauth: bool = False,
        downgrade: bool = False,
        auth_ver: int = 1,
    ) -> None:
        self.users = users or {}
        self.noauth = noauth
        self.downgrade = downgrade
        self.auth_ver = auth_ver
        self.offered: tuple[int, ...] = ()
        self.credentials: tuple[bytes, bytes] | None = None
        self.connect_request: bytes | None = None
        self.sent = bytearray()
        self.closed = False
        self._in = bytearray()
        self._out = bytearray()
        self._stage = "greeting"

    def sendall(self, data: bytes, /) -> None:
        self.sent += data
        self._in += data
        while self._step():
            pass

    def recv(self, n: int, /) -> bytes:
        out, self._out = self._out[:n], self._out[n:]
        return bytes(out)

    def close(self) -> None:
        self.closed = True

    def shutdown(self, how: int, /) -> None:
        pass

    def _need(self, n: int) -> bool:
        return len(self._in) >= n

    def _take(self, n: int) -> bytes:
        out = bytes(self._in[:n])
        del self._in[:n]
        return out

    def _step(self) -> bool:
        if self._stage == "greeting" and self._need(2) and self._need(2 + self._in[1]):
            head = self._take(2)
            self.offered = tuple(self._take(head[1]))
            if self.downgrade:
                method = 0x00
            elif 0x02 in self.offered and self.users:
                method = 0x02
            elif 0x00 in self.offered and self.noauth:
                method = 0x00
            else:
                method = 0xFF
            self._out += bytes([5, method])
            self._stage = {0x02: "auth", 0x00: "connect"}.get(method, "done")
            return self._stage != "done"
        if self._stage == "auth" and self._need(2) and self._need(2 + self._in[1] + 1):
            ulen = self._in[1]
            if not self._need(2 + ulen + 1 + self._in[2 + ulen]):
                return False
            raw = self._take(2 + ulen + 1 + self._in[2 + ulen])
            user, pw = raw[2 : 2 + ulen], raw[3 + ulen :]
            self.credentials = (user, pw)
            good = self.users.get(user.decode("utf-8", "replace")) == pw.decode("utf-8", "replace")
            self._out += bytes([self.auth_ver, 0 if good else 1])
            self._stage = "connect"
            return True
        if self._stage == "connect" and self._need(5):
            size = {1: 10, 4: 22}.get(self._in[3], 7 + self._in[4])
            if not self._need(size):
                return False
            self.connect_request = self._take(size)
            self._out += REPLY_OK
            self._stage = "done"
        return False
