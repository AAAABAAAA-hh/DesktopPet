"""Single-instance local IPC bridge so double-clicking Deskling again wakes running pets."""

from __future__ import annotations

import logging
from typing import Callable

from PyQt6.QtCore import QObject
from PyQt6.QtNetwork import QLocalServer, QLocalSocket

log = logging.getLogger(__name__)

DEFAULT_SERVER_NAME = "DesklingDesktopPetSingleInstanceV1"
WAKE_COMMAND = b"WAKE"


def notify_running_instance(
    server_name: str = DEFAULT_SERVER_NAME,
    *,
    timeout_ms: int = 450,
) -> bool:
    """Attempt to wake an already-running Deskling instance via local IPC."""

    socket = QLocalSocket()
    try:
        socket.connectToServer(server_name)
        if not socket.waitForConnected(timeout_ms):
            return False
        socket.write(WAKE_COMMAND)
        socket.flush()
        socket.waitForBytesWritten(timeout_ms)
        socket.disconnectFromServer()
        return True
    except Exception as exc:
        log.debug("通知已运行实例失败：%s", exc)
        return False
    finally:
        socket.deleteLater()


class SingleInstanceServer(QObject):
    """Lightweight ``QLocalServer`` listening for second-launch wake signals."""

    def __init__(
        self,
        on_wake: Callable[[], None],
        *,
        server_name: str = DEFAULT_SERVER_NAME,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._on_wake = on_wake
        self._server_name = server_name
        self._server = QLocalServer(self)
        self._server.newConnection.connect(self._handle_connection)

    def start(self) -> bool:
        # Clean up any stale pipe left after an abrupt OS crash
        QLocalServer.removeServer(self._server_name)
        ok = self._server.listen(self._server_name)
        if not ok:
            log.debug("单实例唤醒监听启动失败：%s", self._server.errorString())
        return ok

    def close(self) -> None:
        try:
            self._server.close()
        except Exception:
            pass

    def _handle_connection(self) -> None:
        while self._server.hasPendingConnections():
            client = self._server.nextPendingConnection()
            if client is None:
                continue
            try:
                client.waitForReadyRead(250)
                data = bytes(client.readAll()).strip()
                if data == WAKE_COMMAND or not data:
                    self._on_wake()
            except Exception:
                log.debug("处理单实例唤醒请求失败", exc_info=True)
            finally:
                client.disconnectFromServer()
                client.deleteLater()
