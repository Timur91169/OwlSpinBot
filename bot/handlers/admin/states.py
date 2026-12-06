"""FSM-состояния админ-панели."""

from aiogram.fsm.state import State, StatesGroup


class AdminFlow(StatesGroup):
    """Единый сценарий: цель → сумма → подтверждение."""

    user = State()
    amount = State()
    text = State()
    confirm = State()
