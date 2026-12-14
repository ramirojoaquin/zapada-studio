"""Texts that name a shortcut take its keys from the shortcut table, so a changed key changes every text."""
from __future__ import annotations

from dataclasses import replace

from zapada.app import shortcuts


def test_a_hint_names_the_keys_of_the_action_and_nothing_without_keys(qapp, monkeypatch):
    assert shortcuts.display_keys_hint("cycle_loop") == "(L)"
    assert shortcuts.with_keys_hint("Set an A-B loop {keys} and start.",
                                    "cycle_loop") == "Set an A-B loop (L) and start."
    unbound = replace(shortcuts.SHORTCUTS_BY_ID["cycle_loop"], keys=())
    monkeypatch.setitem(shortcuts.SHORTCUTS_BY_ID, "cycle_loop", unbound)
    assert shortcuts.display_keys_hint("cycle_loop") == ""
    assert shortcuts.with_keys_hint("Set an A-B loop {keys} and start.", "cycle_loop") == "Set an A-B loop and start."


def test_two_keys_are_one_translated_phrase_and_no_shortcut_has_more(qapp):
    redo = shortcuts.SHORTCUTS_BY_ID["redo"]
    assert shortcuts.display_keys(redo) == f"{redo.keys[0]} or {redo.keys[1]}"
    assert shortcuts.display_keys_hint("cycle_loop") == "(L)"
    assert all(len(spec.keys) <= 2 for spec in shortcuts.SHORTCUTS)
