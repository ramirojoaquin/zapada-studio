"""Orden de Ctrl+Z entre las manos y el mezclador: deshace lo último que se hizo, sea de la historia que sea."""
from zapada.app.work.undo_order import UndoOrder


class CountingHistory:
    """Una historia de pasos contados, como la del editor de manos o la del mezclador."""

    def __init__(self) -> None:
        self.done = 0
        self.undone = 0

    def edit(self) -> None:
        self.done += 1
        self.undone = 0

    def can_undo(self) -> bool:
        return self.done > 0

    def can_redo(self) -> bool:
        return self.undone > 0

    def undo(self) -> bool:
        if not self.can_undo():
            return False
        self.done, self.undone = self.done - 1, self.undone + 1
        return True

    def redo(self) -> bool:
        if not self.can_redo():
            return False
        self.done, self.undone = self.done + 1, self.undone - 1
        return True


def make_order() -> tuple[UndoOrder, CountingHistory, CountingHistory]:
    hands, mix = CountingHistory(), CountingHistory()
    return UndoOrder({"hands": hands, "mix": mix}), hands, mix


def edit(order: UndoOrder, history: CountingHistory, name: str) -> None:
    history.edit()
    order.note_edit(name)


def test_undo_follows_the_order_of_the_edits_across_histories_and_redo_walks_it_back():
    order, hands, mix = make_order()
    edit(order, hands, "hands")
    edit(order, mix, "mix")
    edit(order, hands, "hands")
    assert [order.undo(), order.undo(), order.undo(), order.undo()] == ["hands", "mix", "hands", None]
    assert [order.redo(), order.redo(), order.redo(), order.redo()] == ["hands", "mix", "hands", None]
    assert hands.done == 2 and mix.done == 1


def test_a_new_edit_drops_what_was_left_to_redo():
    order, hands, mix = make_order()
    edit(order, mix, "mix")
    assert order.undo() == "mix"
    edit(order, hands, "hands")
    assert order.redo() is None


def test_a_named_undo_only_touches_its_history_and_keeps_the_rest_in_order():
    order, hands, mix = make_order()
    edit(order, hands, "hands")
    edit(order, mix, "mix")
    edit(order, hands, "hands")
    assert order.undo("mix") == "mix" and mix.done == 0 and hands.done == 2
    assert order.undo() == "hands" and order.undo() == "hands" and order.undo() is None
    assert order.undo("mix") is None


def test_a_history_that_forgot_its_steps_is_skipped():
    order, hands, mix = make_order()
    edit(order, mix, "mix")
    edit(order, hands, "hands")
    hands.done = 0  # se cambió de fuente de notas: la historia de manos se vació
    assert order.undo() == "mix"
    order.clear()
    assert order.undo() is None and order.redo() is None
