"""The Telegram layer, with fake Telegram objects and a fake agent: no network, no model."""

import asyncio
import itertools
from types import SimpleNamespace

from agent.agent import SEND_A_PHOTO, Reply
from interfaces.telegram_bot import MAX_DOWNLOAD_BYTES, NO_RECEIPTS, OUT_OF_DATE, ReceiptBot
from storage.expenses import ExpenseStore

QUESTION = Reply("Is the total 12.50 EUR?", ["Yes", "Edit"])
MESSAGE_IDS = itertools.count(100)  # like Telegram, every message gets its own id


class FakeAgent:
    """Records what the bot passed on, and answers with the scripted replies."""

    def __init__(self, store, *replies):
        self.store = store
        self.replies = list(replies)
        self.calls = []

    def handle_message(self, chat_id, text=None, image=None):
        self.calls.append((chat_id, text, image))
        return self.replies.pop(0)


class FakeAttachment:
    """A photo size or a document: something with a size that can be downloaded."""

    def __init__(self, data=b"jpeg bytes", size=None):
        self.data = data
        self.file_size = len(data) if size is None else size
        self.downloaded = False

    async def get_file(self):
        attachment = self

        class File:
            async def download_as_bytearray(self):
                attachment.downloaded = True
                return bytearray(attachment.data)

        return File()


class FakeMessage:
    def __init__(self, chat_id=1, message_id=1, text=None, caption=None, photo=None, document=None):
        self.chat = SimpleNamespace(id=chat_id)
        self.message_id = message_id
        self.text, self.caption, self.photo, self.document = text, caption, photo, document
        self.reply_markup = None
        self.sent = []  # what the bot sent in reply

    async def reply_text(self, text, reply_markup=None):
        sent = FakeMessage(self.chat.id, message_id=next(MESSAGE_IDS), text=text)
        sent.reply_markup = reply_markup
        self.sent.append(sent)
        return sent

    async def reply_document(self, document, filename, caption=None):
        self.sent.append(SimpleNamespace(document=document, filename=filename, caption=caption))


class FakeQuery:
    def __init__(self, message, data):
        self.message, self.data = message, data
        self.answers, self.edited_text, self.buttons_removed = [], None, False

    async def answer(self, text=None):
        self.answers.append(text)

    async def edit_message_text(self, text):
        self.edited_text = text

    async def edit_message_reply_markup(self, reply_markup=None):
        self.buttons_removed = True


class FakeBot:
    def __init__(self):
        self.actions = []

    async def send_chat_action(self, chat_id, action):
        self.actions.append(action)


def update_for(message):
    return SimpleNamespace(effective_message=message, effective_chat=message.chat, callback_query=None)


def press(query):
    return SimpleNamespace(callback_query=query, effective_message=None)


def context():
    return SimpleNamespace(bot=FakeBot())


def run(coroutine):
    return asyncio.run(coroutine)


def button_texts(markup):
    return [button.text for row in markup.inline_keyboard for button in row]


def test_a_photo_goes_to_the_agent_and_the_reply_gets_buttons(tmp_path):
    agent = FakeAgent(ExpenseStore(tmp_path), QUESTION)
    bot = ReceiptBot(agent)
    message = FakeMessage(photo=[FakeAttachment(b"small"), FakeAttachment(b"big")], caption="lunch")
    ctx = context()
    run(bot.on_photo(update_for(message), ctx))

    assert agent.calls == [(1, "lunch", b"big")]  # the biggest size, with the caption
    question = message.sent[0]
    assert question.text == "Is the total 12.50 EUR?"
    assert button_texts(question.reply_markup) == ["Yes", "Edit"]
    assert ctx.bot.actions  # "typing…" was shown while the agent worked


def test_a_button_works_once(tmp_path):
    agent = FakeAgent(ExpenseStore(tmp_path), QUESTION, Reply("Saved: Coffee House, 12.50 EUR, Food"))
    bot = ReceiptBot(agent)
    message = FakeMessage(photo=[FakeAttachment()])
    run(bot.on_photo(update_for(message), context()))
    question = message.sent[0]

    query = FakeQuery(question, "Yes")
    run(bot.on_button(press(query), context()))
    assert agent.calls[-1] == (1, "Yes", None)
    assert query.edited_text == "Is the total 12.50 EUR?\n\n→ Yes"  # buttons gone, choice shown
    assert question.sent[0].text == "Saved: Coffee House, 12.50 EUR, Food"

    again = FakeQuery(question, "Yes")
    run(bot.on_button(press(again), context()))
    assert again.answers == [OUT_OF_DATE]
    assert len(agent.calls) == 2  # the second press never reached the agent


def test_buttons_under_an_older_question_are_out_of_date(tmp_path):
    agent = FakeAgent(ExpenseStore(tmp_path), QUESTION, QUESTION)
    bot = ReceiptBot(agent)
    first, second = FakeMessage(photo=[FakeAttachment()]), FakeMessage(photo=[FakeAttachment()])
    run(bot.on_photo(update_for(first), context()))
    run(bot.on_photo(update_for(second), context()))

    old = FakeQuery(first.sent[0], "Yes")
    run(bot.on_button(press(old), context()))
    assert old.answers == [OUT_OF_DATE]
    assert old.buttons_removed
    assert len(agent.calls) == 2


def test_typed_text_goes_to_the_agent(tmp_path):
    agent = FakeAgent(ExpenseStore(tmp_path), Reply("Saved: Coffee House, 21.50 EUR, Food"))
    message = FakeMessage(text="21.50")
    run(ReceiptBot(agent).on_text(update_for(message), context()))
    assert agent.calls == [(1, "21.50", None)]
    assert message.sent[0].reply_markup is None


def test_an_image_sent_as_a_file_is_read_too(tmp_path):
    agent = FakeAgent(ExpenseStore(tmp_path), Reply("Saved: Coffee House, 12.50 EUR, Food"))
    message = FakeMessage(document=FakeAttachment(b"full size"))
    run(ReceiptBot(agent).on_image_file(update_for(message), context()))
    assert agent.calls == [(1, None, b"full size")]


def test_a_file_too_big_to_download(tmp_path):
    agent = FakeAgent(ExpenseStore(tmp_path))
    attachment = FakeAttachment(size=MAX_DOWNLOAD_BYTES + 1)
    message = FakeMessage(document=attachment)
    run(ReceiptBot(agent).on_image_file(update_for(message), context()))
    assert message.sent[0].text == SEND_A_PHOTO
    assert not attachment.downloaded and agent.calls == []


def test_stickers_and_other_messages(tmp_path):
    message = FakeMessage()
    run(ReceiptBot(FakeAgent(ExpenseStore(tmp_path))).on_anything_else(update_for(message), context()))
    assert message.sent[0].text == SEND_A_PHOTO


def test_export_with_no_receipts(tmp_path):
    message = FakeMessage()
    run(ReceiptBot(FakeAgent(ExpenseStore(tmp_path))).on_export(update_for(message), context()))
    assert message.sent[0].text == NO_RECEIPTS


def test_export_sends_the_chats_csv_file(tmp_path):
    from datetime import date, datetime
    from decimal import Decimal

    store = ExpenseStore(tmp_path)
    for total in ("12.50", "8.20"):
        store.add(1, day=date(2026, 12, 15), merchant="Coffee House", total=Decimal(total), tax=None,
                  currency="EUR", category="Food", confirmed_by_user=False, saved_at=datetime(2026, 12, 16))
    message = FakeMessage()
    run(ReceiptBot(FakeAgent(store)).on_export(update_for(message), context()))
    sent = message.sent[0]
    assert sent.filename == "expenses.csv"
    assert sent.caption == "Your expenses: 2 receipts."
    assert sent.document == store.file_for(1).read_bytes()
