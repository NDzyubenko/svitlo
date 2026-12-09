"""python3 -m unittest -v   — без сети, на фейковом ответе API."""
import unittest
from datetime import datetime

from loe_bot import KYIV, decide, parse_schedules


def item(name, date, upd, groups):
    lines = [f"<p><b>Графік погодинних відключень на {date}</b></p>",
             f"<p>Інформація станом на {upd} {date}</p>"]
    lines += [f"<p>Група {g}. {t}</p>" for g, t in groups.items()]
    return {"name": name, "rawHtml": "<div>" + "".join(lines) + "</div>", "children": []}


def payload(*items):
    archive = {"name": "Arhiv", "rawHtml": "", "children": [
        item("old", "01.12.2026", "10:00", {"6.2": "Електроенергії немає з 00:00 до 24:00."})]}
    return {"hydra:member": [{"name": "photo-grafic", "menuItems": list(items) + [archive]}]}


TODAY = "08.12.2026"
TOMORROW = "09.12.2026"


def at(h, m=0):
    return datetime(2026, 12, 8, h, m, tzinfo=KYIV)


class ParseTest(unittest.TestCase):
    def test_only_my_group_and_not_archive(self):
        p = payload(item("Today", TODAY, "11:44", {
            "6.1": "Електроенергії немає з 08:00 до 10:00.",
            "6.2": "Електроенергії немає з 16:00 до 19:30.",
            "6.21": "фейк"}))
        s = parse_schedules(p, "6.2")
        self.assertEqual(list(s), [TODAY])
        self.assertEqual(s[TODAY]["text"], "Електроенергії немає з 16:00 до 19:30.")
        self.assertEqual(s[TODAY]["updated"], "11:44 08.12.2026")

    def test_plain_list_payload(self):
        p = [{"menuItems": [item("Today", TODAY, "11:44", {"6.2": "Електроенергія є."})]}]
        self.assertEqual(parse_schedules(p, "6.2")[TODAY]["text"], "Електроенергія є.")


class FetchTest(unittest.TestCase):
    def test_tomorrow_from_direct_item_even_if_missing_in_list(self):
        import loe_bot
        today = item("Today", TODAY, "11:44", {"6.1": "Електроенергії немає з 13:00 до 17:30."})
        tomorrow = item("Tomorrow", TOMORROW, "22:50", {"6.1": "Електроенергії немає з 09:00 до 12:00."})
        urls = {loe_bot.ITEM_URLS[0]: today, loe_bot.ITEM_URLS[1]: tomorrow, loe_bot.API_URL: payload(today)}
        orig = loe_bot.fetch_json
        loe_bot.fetch_json = lambda u, tries=3: urls[u]
        try:
            self.assertEqual(sorted(loe_bot.fetch_schedules("6.1")), [TODAY, TOMORROW])
        finally:
            loe_bot.fetch_json = orig

    def test_fallback_to_list_when_item_fails(self):
        import loe_bot
        today = item("Today", TODAY, "11:44", {"6.1": "Електроенергії немає з 13:00 до 17:30."})
        def fake(u, tries=3):
            if u == loe_bot.API_URL:
                return payload(today)
            raise RuntimeError("HTTP Error 404")
        orig = loe_bot.fetch_json
        loe_bot.fetch_json = fake
        try:
            self.assertEqual(list(loe_bot.fetch_schedules("6.1")), [TODAY])
        finally:
            loe_bot.fetch_json = orig

    def test_empty_tomorrow_item_is_ignored(self):
        import loe_bot
        self.assertEqual(loe_bot.parse_schedules({"id": 256, "name": "Tomorrow", "rawHtml": ""}, "6.1"), {})


class DecideTest(unittest.TestCase):
    def sched(self, today=None, tomorrow=None):
        s = {}
        if today:
            s[TODAY] = {"text": today, "updated": "11:44 08.12.2026"}
        if tomorrow:
            s[TOMORROW] = {"text": tomorrow, "updated": "20:00 08.12.2026"}
        return s

    def test_daily_once(self):
        s = self.sched("Електроенергії немає з 16:00 до 19:30.")
        msgs, st = decide({}, s, at(7, 5), "6.2", 7)
        self.assertEqual(len(msgs), 1)
        self.assertIn("16:00–19:30", msgs[0])
        self.assertIn("3 ч 30 мин", msgs[0])
        msgs2, _ = decide(st, s, at(7, 15), "6.2", 7)
        self.assertEqual(msgs2, [])

    def test_before_daily_hour_today_is_silent(self):
        msgs, st = decide({}, self.sched("Електроенергії немає з 16:00 до 19:30."), at(5), "6.2", 7)
        self.assertEqual(msgs, [])
        self.assertNotIn("daily_sent", st)

    def test_change_only_my_group(self):
        s1 = self.sched("Електроенергії немає з 16:00 до 19:30.")
        _, st = decide({}, s1, at(8), "6.2", 7)
        # обновилось время «станом на», но моя строка та же -> молчим
        s1b = {TODAY: {"text": s1[TODAY]["text"], "updated": "13:00 08.12.2026"}}
        self.assertEqual(decide(st, s1b, at(13), "6.2", 7)[0], [])
        s2 = self.sched("Електроенергії немає з 14:00 до 17:00, з 21:00 до 23:00.")
        msgs, _ = decide(st, s2, at(13, 10), "6.2", 7)
        self.assertEqual(len(msgs), 1)
        self.assertIn("изменился", msgs[0])
        self.assertIn("<s>16:00–19:30</s>", msgs[0])
        self.assertIn("14:00–17:00, 21:00–23:00", msgs[0])
        self.assertIn("5 ч", msgs[0])

    def test_tomorrow_appears(self):
        _, st = decide({}, self.sched("Електроенергії немає з 16:00 до 19:30."), at(8), "6.2", 7)
        msgs, st = decide(st, self.sched("Електроенергії немає з 16:00 до 19:30.",
                                         "Електроенергії немає з 10:00 до 12:00."), at(20), "6.2", 7)
        self.assertEqual(len(msgs), 1)
        self.assertIn("Новый график на 09.12.2026", msgs[0])

    def test_midnight_rollover_no_false_alarm(self):
        _, st = decide({}, self.sched("Електроенергії немає з 16:00 до 19:30.",
                                      "Електроенергії немає з 10:00 до 12:00."), at(20), "6.2", 7)
        next_day = datetime(2026, 12, 9, 0, 10, tzinfo=KYIV)
        msgs, st = decide(st, {TOMORROW: {"text": "Електроенергії немає з 10:00 до 12:00.", "updated": None}},
                          next_day, "6.2", 7)
        self.assertEqual(msgs, [])
        self.assertNotIn(TODAY, st["dates"])

    def test_today_appears_late(self):
        msgs, st = decide({}, {}, at(7, 1), "6.2", 7)
        self.assertIn("пока нет", msgs[0])
        msgs, _ = decide(st, self.sched("Електроенергії немає з 18:00 до 20:00."), at(9), "6.2", 7)
        self.assertEqual(len(msgs), 1)
        self.assertIn("Появился график", msgs[0])

    def test_no_outages(self):
        msgs, _ = decide({}, self.sched("Електроенергія є."), at(7, 5), "6.2", 7)
        self.assertIn("Отключений нет", msgs[0])


if __name__ == "__main__":
    unittest.main()
