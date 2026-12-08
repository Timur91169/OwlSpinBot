"""Содержимое рассылки: текст, медиа и inline-кнопки.

Кнопки задаются в конце текста после строки `---`, по одной на строку:

    Заходи в наш чат!
    ---
    Открыть чат | https://t.me/owlspin_chat
    Правила | https://t.me/owlspin_rules

Так админу не нужно помнить callback-разметку: строки после маркера
превращаются в URL-кнопки под сообщением.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from aiogram import Bot
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from bot.utils.text import escape

MAX_BUTTONS = 8
MAX_CAPTION = 1024
MAX_TEXT = 4096
# Маркер, после которого начинаются кнопки (регистр не важен).
_BUTTONS_MARKERS = {"---", "кнопки:", "buttons:"}
_MEDIA_TITLES = {"photo": "фото", "video": "видео", "animation": "GIF"}


@dataclass(slots=True)
class BroadcastContent:
    """Готовое сообщение рассылки: текст/подпись, медиа и кнопки."""

    text: str = ""
    media_type: str | None = None  # photo | video | animation
    file_id: str | None = None
    buttons: list[tuple[str, str]] = field(default_factory=list)

    @property
    def has_media(self) -> bool:
        return self.media_type is not None and self.file_id is not None

    @property
    def limit(self) -> int:
        return MAX_CAPTION if self.has_media else MAX_TEXT

    @property
    def media_title(self) -> str:
        if not self.has_media:
            return "текст"
        return _MEDIA_TITLES.get(self.media_type or "", "медиа")

    def to_dict(self) -> dict[str, object]:
        return {
            "text": self.text,
            "media_type": self.media_type,
            "file_id": self.file_id,
            "buttons": [[label, url] for label, url in self.buttons],
        }

    @classmethod
    def from_dict(cls, data: dict[str, object]) -> "BroadcastContent":
        raw_buttons = data.get("buttons") or []
        buttons: list[tuple[str, str]] = []
        if isinstance(raw_buttons, list):
            for item in raw_buttons:
                if isinstance(item, (list, tuple)) and len(item) == 2:
                    buttons.append((str(item[0]), str(item[1])))
        media_type = data.get("media_type")
        file_id = data.get("file_id")
        return cls(
            text=str(data.get("text") or ""),
            media_type=str(media_type) if media_type else None,
            file_id=str(file_id) if file_id else None,
            buttons=buttons,
        )


def parse_buttons(raw: str) -> tuple[str, list[tuple[str, str]], str | None]:
    """Отделяет текст от блока кнопок.

    Возвращает (текст без блока, кнопки, текст ошибки). При ошибке кнопки
    пустые, а текст остаётся очищенным — админу проще исправить.
    """
    lines = raw.splitlines()
    marker: int | None = None
    for index, line in enumerate(lines):
        if line.strip().casefold() in _BUTTONS_MARKERS:
            marker = index
    if marker is None:
        return raw.strip(), [], None

    text = "\n".join(lines[:marker]).strip()
    buttons: list[tuple[str, str]] = []
    for line in lines[marker + 1 :]:
        value = line.strip()
        if not value:
            continue
        if "|" not in value:
            return text, [], (
                f"Кнопка «{escape(value)}» без ссылки. "
                "Формат: <code>Текст кнопки | https://ссылка</code>"
            )
        label, url = (part.strip() for part in value.split("|", 1))
        if not label:
            return text, [], "У кнопки нет текста."
        if len(label) > 64:
            return text, [], f"Текст кнопки «{escape(label[:20])}…» длиннее 64 символов."
        if not url.lower().startswith(("https://", "http://", "tg://")):
            return text, [], (
                f"Ссылка «{escape(url)}» должна начинаться с https://, http:// или tg://"
            )
        buttons.append((label, url))

    if not buttons:
        return text, [], "После строки <code>---</code> нет кнопок."
    if len(buttons) > MAX_BUTTONS:
        return text, [], f"Максимум {MAX_BUTTONS} кнопок на рассылку."
    return text, buttons, None


def build_buttons_keyboard(
    buttons: list[tuple[str, str]],
) -> InlineKeyboardMarkup | None:
    if not buttons:
        return None
    rows = [[InlineKeyboardButton(text=label, url=url)] for label, url in buttons]
    return InlineKeyboardMarkup(inline_keyboard=rows)


async def send_content(bot: Bot, chat_id: int, content: BroadcastContent) -> None:
    """Отправляет готовое сообщение: медиа с подписью или обычный текст."""
    if not content.text and not content.has_media:
        # Telegram не принимает пустой текст: такую рассылку лучше не начинать.
        raise ValueError("Пустое сообщение рассылки: нет ни текста, ни медиа")
    markup = build_buttons_keyboard(content.buttons)
    caption = content.text or None
    if content.media_type == "photo" and content.file_id:
        await bot.send_photo(
            chat_id, content.file_id, caption=caption, reply_markup=markup
        )
        return
    if content.media_type == "video" and content.file_id:
        await bot.send_video(
            chat_id, content.file_id, caption=caption, reply_markup=markup
        )
        return
    if content.media_type == "animation" and content.file_id:
        await bot.send_animation(
            chat_id, content.file_id, caption=caption, reply_markup=markup
        )
        return
    await bot.send_message(
        chat_id,
        content.text,
        reply_markup=markup,
        disable_web_page_preview=True,
    )
