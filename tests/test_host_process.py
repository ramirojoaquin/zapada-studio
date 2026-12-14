"""The app end of a helper process: shutting it down ends its reader cleanly, also when the host is a thread."""
from __future__ import annotations

import multiprocessing
import os
import threading

from zapada.app.player.host_process import HostProcess
from zapada.audio import host_loop


def start_thread_host():
    app_end, host_end = multiprocessing.Pipe()
    thread = threading.Thread(target=host_loop.serve_connection,
                              args=(host_end, os.getpid(), lambda command: None), kwargs={"process_name": "test"},
                              daemon=True)
    thread.start()
    return app_end, thread.join


def test_shutdown_ends_the_reader_with_ended_and_no_error(monkeypatch):
    errors: list = []
    monkeypatch.setattr(threading, "excepthook", lambda hook_arguments: errors.append(hook_arguments.exc_value))
    replies: list = []
    host = HostProcess("test", start_thread_host, replies.append)
    host.start()
    reader = next(thread for thread in threading.enumerate() if thread.name == "test-replies")
    host.shutdown()
    reader.join(2)
    assert not reader.is_alive()
    assert errors == [] and replies == [("ended",)]
    assert not host.is_running


def test_the_host_loop_closes_its_end_of_the_pipe_when_it_returns():
    app_end, host_end = multiprocessing.Pipe()
    app_end.send(("shutdown",))
    host_loop.serve_connection(host_end, os.getpid(), lambda command: None, process_name="test")
    assert host_end.closed
