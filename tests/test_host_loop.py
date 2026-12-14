"""The loop shared by the live piano and mixer processes: replies, report, shutdown, closed Pipe and dead parent."""
from __future__ import annotations

import multiprocessing
import os
import threading

from zapada.audio import host_loop


def start_loop(parent_pid: int, handle, report=None):
    app_end, host_end = multiprocessing.Pipe()
    thread = threading.Thread(target=host_loop.serve_connection, args=(host_end, parent_pid, handle),
                              kwargs={"process_name": "test", "poll_seconds": 0.01, "report": report}, daemon=True)
    thread.start()
    return app_end, thread


def test_replies_to_commands_and_stops_on_shutdown():
    app_end, thread = start_loop(os.getppid(), lambda command: ("echo", command[1]) if command[0] == "ping" else None)
    app_end.send(("ping", 7))
    assert app_end.recv() == ("echo", 7)
    app_end.send(("silent",))
    app_end.send(("shutdown",))
    thread.join(2)
    assert not thread.is_alive()


def test_sends_the_periodic_report_while_serving():
    app_end, thread = start_loop(os.getppid(), lambda command: None, report=lambda now: ("position", 1.0))
    assert app_end.recv() == ("position", 1.0)
    app_end.send(("shutdown",))
    thread.join(2)


def test_ends_when_the_app_closes_its_end_of_the_pipe():
    app_end, thread = start_loop(os.getppid(), lambda command: None)
    app_end.close()
    thread.join(2)
    assert not thread.is_alive()


def test_ends_when_the_parent_is_not_the_expected_process(monkeypatch):
    monkeypatch.setattr(host_loop, "PARENT_WATCH_SECONDS", 0.02)
    app_end, thread = start_loop(os.getppid() + 1, lambda command: None)
    thread.join(2)
    assert not thread.is_alive()
    app_end.close()
