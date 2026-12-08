"""Static capability and role answers for meta-questions."""

from __future__ import annotations

import re

CAPABILITIES_RU = (
    "Я AI-ассистент Регины, не человек и не Регина. Помогаю с арендой и покупкой "
    "недвижимости в Дубае и Кейптауне: собираю город, тип сделки, тип объекта, "
    "бюджет, срок и цель; отвечаю по проверенной базе знаний; сложные вопросы "
    "передаю Регине."
)
CAPABILITIES_EN = (
    "I am Regina's AI assistant, not a human and not Regina. I help with renting "
    "and buying property in Dubai and Cape Town: I collect the city, deal type, "
    "property type, budget, timeline and purpose; I answer from verified agency "
    "knowledge and pass complex questions to Regina."
)

_CAPABILITY_MARKERS = (
    "что ты умеешь",
    "что умеешь",
    "кто ты",
    "чем ты можешь помочь",
    "чем помочь",
    "твои возможности",
    "what can you do",
    "who are you",
    "how can you help",
    "what do you do",
    "your capabilities",
)


def is_capability_question(text: str) -> bool:
    value = (text or "").lower()
    return any(marker in value for marker in _CAPABILITY_MARKERS)


AGENT_HELP_RU = (
    "Здравствуйте! Я помогу подобрать недвижимость в Дубае и Кейптауне.\n\n"
    "Напишите, что нужно. Например:\n"
    "«Дубай, аренда, вилла, 4 спальни, до 200 000 AED»\n"
    "«Кейптаун, покупка, дом, 5 спален, до 19 млн ZAR»\n\n"
    "Я найду подходящие и похожие варианты, покажу фото и ссылки. "
    "Чего не хватает — уточню. /reset — начать новый поиск."
)
AGENT_HELP_EN = (
    "Hello! I can help you find property in Dubai and Cape Town.\n\n"
    "Tell me what you need. For example:\n"
    "\"Dubai, rent, villa, 4 bedrooms, up to 200,000 AED\"\n"
    "\"Cape Town, buy, house, 5 bedrooms, up to 19m ZAR\"\n\n"
    "I will find matching and similar options, show photos and links. "
    "I will ask for anything missing. /reset starts a new search."
)
AGENT_SEARCHING_RU = "Секунду, ищу…"
AGENT_SEARCHING_EN = "One moment, searching…"
