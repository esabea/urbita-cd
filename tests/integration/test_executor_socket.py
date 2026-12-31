"""Disposable Linux container only. No Docker socket, network or credentials."""
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import dispatcher, restricted_executor


@unittest.skipUnless(os.getenv("CD_SOCKET_TEST") == "1", "Requires disposable root namespace")
class SocketIntegration(unittest.TestCase):
    def test_uid_boundary(self):
        with tempfile.TemporaryDirectory() as root, socket.socket(socket.AF_UNIX) as server:
            path = str(Path(root)/"executor.sock")
            os.chmod(root, 0o711)
            server.bind(path)
            os.chown(path, 0, 65534)
            os.chmod(path, 0o660)
            server.listen()
            server.settimeout(8)
            pid = os.fork()
            if pid == 0:
                try:
                    server.close()
                    os.setgroups([])
                    os.setgid(65534)
                    os.setuid(65534)
                    with patch.object(dispatcher, "SOCKET", path):
                        ok = dispatcher.notify(123)
                    os._exit(0 if ok else 1)
                except BaseException:
                    os._exit(2)
            with server.accept()[0] as client:
                self.assertEqual(restricted_executor.read_number(client, 65534), 123)
                client.sendall(b"done")
            self.assertEqual(os.waitpid(pid, 0)[1], 0)
