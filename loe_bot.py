#!/usr/bin/env python3
"""
Бот графика отключений Львівобленерго для одной группы.

Запускается по крону (GitHub Actions раз в 10 минут), за один запуск:
  1. тянет JSON с api.loe.lviv.ua (тот же, из которого рисуется poweron.loe.lviv.ua);
  2. вытаскивает строку своей группы из графиков на сегодня/завтра;
  3. сравнивает с прошлым запуском (state.json) и шлёт в Telegram только изменения;
  4. раз в день (после DAILY_HOUR по Киеву) шлёт сводку на сегодня (+ завтра, если уже есть).

Только стандартная библиотека Python 3.9+, никаких pip install.

Переменные окружения:
  TELEGRAM_BOT_TOKEN  — токен от @BotFather (обязательно)
  TELEGRAM_CHAT_ID    — куда слать (обязательно)
  LOE_GROUP           — группа, по умолчанию 6.1
  DAILY_HOUR          — час ежедневной сводки по Киеву, по умолчанию 7
  STATE_FILE          — путь к файлу состояния, по умолчанию state.json
  MODE                — "check" (по умолчанию) или "now" (прислать текущий график прямо сейчас)
"""

from __future__ import annotations

import html
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

API_URL = "https://api.loe.lviv.ua/api/menus?page=1&type=photo-grafic"
# Сегодня/Завтра отдельными маленькими запросами — в общем списке «Завтра» иногда не видно,
# а весь список весит ~2 МБ из-за архива. Общий список остаётся запасным вариантом.
ITEM_URLS = [
    "https://api.loe.lviv.ua/api/menu_items/238",  # Today
    "https://api.loe.lviv.ua/api/menu_items/256",  # Tomorrow
]
SITE_URL = "https://poweron.loe.lviv.ua/"
KYIV = ZoneInfo("Europe/Kyiv")
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
)

DATE_RE = re.compile(r"відключень\s+на\s+(\d{2}\.\d{2}\.\d{4})", re.I)
UPDATED_RE = re.compile(r"станом\s+на\s+(\d{1,2}:\d{2})\s+(\d{2}\.\d{2}\.\d{4})", re.I)
INTERVAL_RE = re.compile(r"з\s*(\d{1,2}:\d{2})\s*до\s*(\d{1,2}:\d{2})", re.I)


# ---------------------------------------------------------------- парсинг

def html_to_lines(raw: str) -> list[str]:
    """rawHtml -> список строк текста (по абзацам/переносам)."""
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", raw or "")
    text = re.sub(r"<[^>]+>", "", text)
    text = html.unescape(text).replace("\xa0", " ")
    return [re.sub(r"\s+", " ", ln).strip() for ln in text.splitlines() if ln.strip()]


def group_line(lines: list[str], group: str) -> str | None:
    """Текст после «Група 6.2.» — например «Електроенергії немає з 16:00 до 19:30.»"""
    pat = re.compile(r"Груп[аи]\s*" + re.escape(group) + r"(?!\d)\.?\s*(.*)", re.I)
    for ln in lines:
        m = pat.search(ln)
        if m:
            rest = m.group(1).strip()
            # на случай, если несколько групп слиплись в одну строку
            rest = re.split(r"\s*Груп[аи]\s*\d+\.\d+", rest)[0].strip()
            return rest or None
    return None


def extract_menu_items(payload) -> list[dict]:
    """Достаёт menuItems верхнего уровня (Today/Tomorrow). Архив лежит в children — его не трогаем."""
    if isinstance(payload, dict) and "rawHtml" in payload:  # одиночный menu_item
        return [payload]
    if isinstance(payload, dict):
        menus = payload.get("hydra:member") or payload.get("member") or [payload]
    elif isinstance(payload, list):
        menus = payload
    else:
        return []
    items = []
    for menu in menus:
        if isinstance(menu, dict):
            items.extend(i for i in (menu.get("menuItems") or []) if isinstance(i, dict))
    return items


def parse_schedules(payload, group: str) -> dict[str, dict]:
    """-> {"08.12.2026": {"text": "...", "updated": "11:44 08.12.2026"}}"""
    result: dict[str, dict] = {}
    for item in extract_menu_items(payload):
        lines = html_to_lines(item.get("rawHtml") or "")
        full = " ".join(lines)
        dm = DATE_RE.search(full)
        if not dm:
            continue
        text = group_line(lines, group)
        if text is None:
            continue
        um = UPDATED_RE.search(full)
        result[dm.group(1)] = {
            "text": text,
            "updated": f"{um.group(1)} {um.group(2)}" if um else None,
        }
    return result


def intervals(text: str) -> list[tuple[str, str]]:
    return INTERVAL_RE.findall(text or "")


def _minutes(hhmm: str) -> int:
    h, m = hhmm.split(":")
    return int(h) * 60 + int(m)


def total_off(iv: list[tuple[str, str]]) -> str:
    mins = sum(max(0, _minutes(b) - _minutes(a)) for a, b in iv)
    h, m = divmod(mins, 60)
    return f"{h} ч" + (f" {m} мин" if m else "")


# ---------------------------------------------------------------- форматирование

def fmt_schedule(text: str) -> str:
    iv = intervals(text)
    if iv:
        rows = "\n".join(f"🔴 {a}–{b}" for a, b in iv)
        return f"{rows}\nБез света: {total_off(iv)}"
    low = text.lower()
    if "немає" not in low and "відключ" not in low:
        return f"🟢 Отключений нет\n<i>{html.escape(text)}</i>"
    return html.escape(text)


def fmt_day(date: str, info: dict, group: str, title: str) -> str:
    upd = f"\n<i>по данным на {info['updated']}</i>" if info.get("updated") else ""
    return f"<b>{title} {date}</b> · группа {group}\n{fmt_schedule(info['text'])}{upd}"


def fmt_change(date: str, old: str, new_info: dict, group: str) -> str:
    old_iv, new_iv = intervals(old), intervals(new_info["text"])
    old_s = ", ".join(f"{a}–{b}" for a, b in old_iv) or html.escape(old)
    new_s = ", ".join(f"{a}–{b}" for a, b in new_iv) or html.escape(new_info["text"])
    upd = f"\n<i>по данным на {new_info['updated']}</i>" if new_info.get("updated") else ""
    return (
        f"🔄 <b>График на {date} изменился</b> · группа {group}\n"
        f"Было: <s>{old_s}</s>\n"
        f"Стало: <b>{new_s}</b>"
        + (f"\nБез света: {total_off(new_iv)}" if new_iv else "")
        + upd
    )


# ---------------------------------------------------------------- сеть

def fetch_json(url: str, tries: int = 3):
    last = None
    for attempt in range(tries):
        req = urllib.request.Request(url, headers={
            "User-Agent": USER_AGENT,
            "Accept": "application/ld+json, application/json;q=0.9, */*;q=0.8",
            "Referer": SITE_URL,
            "Origin": SITE_URL.rstrip("/"),
        })
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as e:
            last = e
            if isinstance(e, urllib.error.HTTPError) and e.code in (401, 404):
                break
            time.sleep(3 * (attempt + 1))
    raise RuntimeError(f"Не удалось получить график: {last}")


def fetch_schedules(group: str) -> dict[str, dict]:
    """Сначала отдельные «Сегодня»/«Завтра», общий список — если что-то из них не ответило."""
    schedules: dict[str, dict] = {}
    failed = False
    for url in ITEM_URLS:
        try:
            schedules.update(parse_schedules(fetch_json(url, tries=2), group))
        except Exception as e:  # noqa: BLE001
            print(f"{url}: {e}", file=sys.stderr)
            failed = True
    if failed or not schedules:
        merged = parse_schedules(fetch_json(API_URL), group)
        merged.update(schedules)
        schedules = merged
    return schedules


def send_telegram(token: str, chat_id: str, text: str) -> None:
    data = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode()
    req = urllib.request.Request(f"https://api.telegram.org/bot{token}/sendMessage", data=data)
    with urllib.request.urlopen(req, timeout=30) as r:
        body = json.loads(r.read().decode())
        if not body.get("ok"):
            raise RuntimeError(f"Telegram ответил: {body}")


# ---------------------------------------------------------------- логика

def load_state(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_state(path: str, state: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2, sort_keys=True)
        f.write("\n")


def _date_key(d: str) -> tuple:
    dd, mm, yy = d.split(".")
    return (int(yy), int(mm), int(dd))


def decide(state: dict, schedules: dict[str, dict], now: datetime,
           group: str, daily_hour: int, mode: str = "check") -> tuple[list[str], dict]:
    """Чистая функция: что отправить и каким станет состояние. Удобно тестировать."""
    state = json.loads(json.dumps(state))  # глубокая копия
    known: dict[str, str] = state.setdefault("dates", {})
    today = now.strftime("%d.%m.%Y")
    today_iso = now.date().isoformat()
    messages: list[str] = []

    daily_due = mode == "now" or (now.hour >= daily_hour and state.get("daily_sent") != today_iso)

    # 1) изменения и новые графики
    for date in sorted(schedules, key=_date_key):
        info = schedules[date]
        old = known.get(date)
        if old is None:
            is_today = date == today
            # сегодняшний график войдёт в ежедневную сводку, если она ещё впереди
            if not (is_today and (daily_due or state.get("daily_sent") != today_iso)):
                title = "📅 Новый график на" if not is_today else "📅 Появился график на"
                messages.append(fmt_day(date, info, group, title))
        elif old != info["text"]:
            messages.append(fmt_change(date, old, info, group))
        known[date] = info["text"]

    # 2) ежедневная сводка
    if daily_due:
        parts = []
        if today in schedules:
            parts.append(fmt_day(today, schedules[today], group, "☀️ Сегодня,"))
        else:
            parts.append(f"☀️ <b>Сегодня, {today}</b> · группа {group}\n"
                         f"Графика на сегодня пока нет. Как появится — пришлю.")
        for date in sorted(schedules, key=_date_key):
            if _date_key(date) > _date_key(today):
                parts.append(fmt_day(date, schedules[date], group, "🌙 Завтра,"))
        messages.insert(0, "\n\n".join(parts))
        if mode != "now":
            state["daily_sent"] = today_iso

    # 3) чистим старьё: храним только сегодня и будущее
    for d in list(known):
        if _date_key(d) < _date_key(today):
            del known[d]

    return messages, state


def main() -> int:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("Нужны TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID", file=sys.stderr)
        return 2
    group = os.environ.get("LOE_GROUP", "6.1").strip()
    daily_hour = int(os.environ.get("DAILY_HOUR", "7"))
    state_file = os.environ.get("STATE_FILE", "state.json")
    mode = os.environ.get("MODE", "check").strip() or "check"

    state = load_state(state_file)
    now = datetime.now(KYIV)

    try:
        schedules = fetch_schedules(group)
    except Exception as e:  # noqa: BLE001
        print(f"ОШИБКА: {e}", file=sys.stderr)
        # предупреждаем один раз за серию ошибок, а не каждые 10 минут
        if not state.get("error_since"):
            state["error_since"] = now.isoformat(timespec="minutes")
            try:
                send_telegram(token, chat_id,
                              f"⚠️ Не могу достучаться до графика ЛОЕ:\n<code>{html.escape(str(e))[:500]}</code>\n"
                              f"Как починится — напишу.")
            except Exception as te:  # noqa: BLE001
                print(f"И в Telegram не отправилось: {te}", file=sys.stderr)
            save_state(state_file, state)
        # 0, а не 1: иначе GitHub будет слать письмо о падении каждые 10 минут
        return 0

    if state.pop("error_since", None):
        send_telegram(token, chat_id, "✅ График ЛОЕ снова доступен.")

    if not schedules:
        print(f"В ответе нет строк для группы {group} — возможно, ЛОЕ поменяли формат.", file=sys.stderr)

    messages, new_state = decide(state, schedules, now, group, daily_hour, mode)
    for msg in messages:
        send_telegram(token, chat_id, msg)
        print("Отправлено:\n" + msg + "\n")

    save_state(state_file, new_state)
    if not messages:
        print("Изменений нет.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
