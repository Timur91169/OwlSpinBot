"""FSM-состояния админ-панели."""

from aiogram.fsm.state import State, StatesGroup


class AdminFlow(StatesGroup):
    """Единый сценарий: цель → сумма → подтверждение."""

    user = State()
    amount = State()
    text = State()
    chat = State()
    confirm = State()


class PromoFlow(StatesGroup):
    """Создание промокода: код → награда → лимит → фото (необязательно)."""

    code = State()
    amount = State()
    uses = State()
    photo = State()
