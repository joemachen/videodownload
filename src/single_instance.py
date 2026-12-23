"""One running copy per user: a second start brings the first one forward."""

import hashlib
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from src.paths import data_dir


class SingleInstance(QObject):
    activated = Signal()

    def __init__(self) -> None:
        super().__init__()
        key = hashlib.sha256(str(Path(data_dir()).resolve()).encode()).hexdigest()[:16]
        self._name = f"VideoDownloader-{key}"
        self._server: QLocalServer | None = None

    def already_running(self) -> bool:
        """True if another copy answered (and has been asked to show itself)."""
        socket = QLocalSocket()
        socket.connectToServer(self._name)
        if socket.waitForConnected(500):
            socket.disconnectFromServer()
            return True
        # Nobody answered: clear a socket left by a crash, then listen.
        QLocalServer.removeServer(self._name)
        self._server = QLocalServer(self)
        self._server.setSocketOptions(QLocalServer.SocketOption.UserAccessOption)
        self._server.newConnection.connect(self._on_connection)
        self._server.listen(self._name)
        return False

    def _on_connection(self) -> None:
        connection = self._server.nextPendingConnection()
        if connection:
            connection.close()
            connection.deleteLater()
        self.activated.emit()
