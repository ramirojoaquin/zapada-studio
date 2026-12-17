"""One app per user: a second launch hands its files to the running instance, and a dead one does not block the
next start. Every test uses its own socket name, never the user's."""
from __future__ import annotations

import os
import subprocess
import sys
import uuid
from collections.abc import Callable

import pytest
from PySide6.QtNetwork import QLocalSocket

from zapada.app import single_instance
from zapada.app.single_instance import InstanceServer, claim_single_instance, send_to_running_instance

# A client is a fresh Python that imports Qt: on a loaded Windows runner that alone can take over 10 s.
CLIENT_EXIT_TIMEOUT_MILLISECONDS = 30000


@pytest.fixture

def name() -> str:
    return f"zapada-test-{uuid.uuid4().hex}"


CLIENT = """
import sys
from PySide6.QtCore import QCoreApplication
from zapada.app.single_instance import claim_single_instance, send_to_running_instance
application = QCoreApplication([])
name, mode, *paths = sys.argv[1:]
if mode == "send":
    sys.exit(0 if send_to_running_instance(paths, name) else 1)
sys.exit(0 if claim_single_instance(paths, name) is None else 1)
"""


def launch_client(mode: str, name: str, *paths: str) -> subprocess.Popen:
    """A second launch is another process, and its client blocks waiting for the answer while the test's event loop
    serves the first instance."""
    return subprocess.Popen([sys.executable, "-c", CLIENT, name, mode, *paths],
                            env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})


def has_exited_with(process: subprocess.Popen, code: int) -> Callable[[], bool]:
    """Fails at once with the real exit code when the client ends with another one, instead of waiting for a timeout."""
    def has_exited() -> bool:
        exit_code = process.poll()
        assert exit_code in (None, code), f"the client exited with {exit_code}, expected {code}"
        return exit_code == code
    return has_exited


def test_the_name_is_stable_and_carries_the_prefix():
    assert single_instance.server_name() == single_instance.server_name()
    assert single_instance.server_name().startswith(single_instance.SERVER_PREFIX)


def test_the_arguments_become_absolute_paths_of_existing_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.mid").write_bytes(b"x")
    paths = single_instance.paths_from_arguments(["a.mid", "--flag", "missing.mid"])
    assert paths == [str(tmp_path / "a.mid")]


def test_without_a_running_instance_nobody_answers(name):
    assert send_to_running_instance(["/x"], name) is False


def test_a_second_launch_gives_its_paths_to_the_first_and_is_acknowledged(qtbot, name):
    server = InstanceServer(name)
    assert server.listen()
    try:
        with qtbot.waitSignal(server.activation_requested, timeout=15000) as blocker:
            client = launch_client("send", name, "/a.mid", "/b.mid")
        assert blocker.args == [["/a.mid", "/b.mid"]]
        qtbot.waitUntil(has_exited_with(client, 0), timeout=CLIENT_EXIT_TIMEOUT_MILLISECONDS)
    finally:
        server.close()


def test_the_server_leaves_the_closing_to_the_client_so_the_acknowledgement_is_never_lost(qtbot, name):
    server = InstanceServer(name)
    assert server.listen()
    client = QLocalSocket()
    try:
        client.connectToServer(name)
        assert client.waitForConnected(5000)
        client.write(b'{"paths": ["/a.mid"]}\n')
        qtbot.waitUntil(lambda: client.bytesAvailable() > 0, timeout=5000)
        assert bytes(client.readLine().data()) == single_instance.ACKNOWLEDGEMENT
        assert client.state() == QLocalSocket.LocalSocketState.ConnectedState
        client.disconnectFromServer()
        qtbot.waitUntil(lambda: not server.findChildren(QLocalSocket), timeout=5000)
    finally:
        server.close()


def test_claim_returns_none_when_another_instance_answers(qtbot, name):
    first = claim_single_instance([], name)
    assert first is not None
    try:
        client = launch_client("claim", name, "/c.mid")
        qtbot.waitUntil(has_exited_with(client, 0), timeout=CLIENT_EXIT_TIMEOUT_MILLISECONDS)
    finally:
        first.close()


def test_a_socket_left_by_a_dead_instance_does_not_block_the_next_start(qtbot, name):
    dead = InstanceServer(name)
    assert dead.listen()
    dead._server.close()
    fresh = claim_single_instance([], name)
    try:
        assert fresh is not None
    finally:
        fresh.close()


def test_a_malformed_message_counts_as_a_request_to_come_to_the_front():
    assert InstanceServer.paths_in("not json") == []
    assert InstanceServer.paths_in('{"paths": "x"}') == []
    assert InstanceServer.paths_in('{"paths": ["/a", 3]}') == ["/a"]


def test_a_launch_with_its_own_configuration_folder_is_another_instance(monkeypatch):
    monkeypatch.delenv("ZAPADA_CONFIG_DIR", raising=False)
    shared = single_instance.server_name()
    monkeypatch.setenv("ZAPADA_CONFIG_DIR", "/somewhere/else")
    assert single_instance.server_name() != shared
