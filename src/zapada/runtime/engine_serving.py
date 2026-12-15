"""Engine side of a long-lived engine worker: the process loads its model once and takes requests in turn.

A note engine launched with `--serve` reads one request per line on stdin, a JSON list with the same arguments its
one-shot command line takes, runs it with the models it already holds and writes SERVED_LINE on stdout when the
request is done. Its progress goes out through the zapada.progress protocol, as in a one-shot run. An error ends the
worker, reported the usual way (`zapada.errors.run_cli`); whoever runs the workers starts a new one for the next
request. The pool that launches the workers is zapada.transcription.engine_workers.

This module stays light: it is imported inside the engine environments.
"""
from __future__ import annotations

import json
import sys
from collections.abc import Callable
from typing import TextIO

SERVE_OPTION = "--serve"
SERVED_LINE = "@@zapada-served"


def serve_requests(run_request: Callable[[list[str]], None], requests: TextIO | None = None,
                   output: TextIO | None = None) -> int:
    """Runs each request read from `requests` (stdin) until it closes; SERVED_LINE on `output` (stdout) after each."""
    requests = sys.stdin if requests is None else requests
    output = sys.stdout if output is None else output
    for line in requests:
        if not line.strip():
            continue
        run_request([str(argument) for argument in json.loads(line)])
        output.write(SERVED_LINE + "\n")
        output.flush()
    return 0
