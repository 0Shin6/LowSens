from datetime import date
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).parent))

import bot
import calendar_manager as cm


class CalendarManagerTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = TemporaryDirectory()
        self.db_file = Path(self.temp_dir.name) / "calendar_test.db"
        self.conn = sqlite3.connect(self.db_file)
        cm.init_calendar_tables(self.conn)

    def tearDown(self) -> None:
        self.conn.close()
        self.temp_dir.cleanup()

    def test_add_list_and_delete_roster_cascades_events(self) -> None:
        roster_id, roster_name = cm.add_calendar_roster(self.conn, "  Valorant   Main ")
        self.assertEqual(roster_name, "Valorant Main")

        cm.add_calendar_event(
            self.conn,
            roster_id=roster_id,
            titre="Scrim vs Team A",
            event_date=date(2026, 12, 23),
            event_time="21h",
            description="BO3",
        )

        rosters = cm.list_calendar_rosters(self.conn)
        self.assertEqual(rosters, [(roster_id, "Valorant Main", 1)])

        # Doublon insensible à la casse
        with self.assertRaises(sqlite3.IntegrityError):
            cm.add_calendar_roster(self.conn, "valorant main")

        deleted = cm.delete_calendar_roster(self.conn, roster_id)
        self.assertEqual(deleted, 1)
        self.assertEqual(cm.list_calendar_rosters(self.conn), [])

        # Vérifie la suppression en cascade des événements liés
        remaining_events = self.conn.execute("SELECT COUNT(*) FROM calendar_events").fetchone()[0]
        self.assertEqual(remaining_events, 0)

    def test_parse_event_date_and_time(self) -> None:
        ref = date(2026, 12, 23)
        self.assertEqual(cm.parse_event_date("25/12/2026", ref), date(2026, 12, 25))
        self.assertEqual(cm.parse_event_date("2026-12-25", ref), date(2026, 12, 25))
        self.assertEqual(cm.parse_event_date("25/12", ref), date(2026, 12, 25))
        with self.assertRaises(ValueError):
            cm.parse_event_date("32/13/2026", ref)

        self.assertEqual(cm.parse_event_time("21h"), "21:00")
        self.assertEqual(cm.parse_event_time("9h05"), "09:05")
        self.assertEqual(cm.parse_event_time("20:30"), "20:30")
        with self.assertRaises(ValueError):
            cm.parse_event_time("25:00")

    def test_week_bounds_and_fetch_week_events(self) -> None:
        # Mercredi 23 décembre 2026 -> Lundi 21 au Dimanche 27 décembre 2026
        monday, sunday = cm.get_week_bounds(date(2026, 12, 23))
        self.assertEqual(monday, date(2026, 12, 21))
        self.assertEqual(sunday, date(2026, 12, 27))

        roster_id, roster_name = cm.add_calendar_roster(self.conn, "Rocket League")
        cm.add_calendar_event(self.conn, roster_id, "Entraînement", date(2026, 12, 23), "21:00")
        cm.add_calendar_event(self.conn, roster_id, "Warmup", date(2026, 12, 23), "19:30")
        cm.add_calendar_event(self.conn, roster_id, "Semaine suivante", date(2026, 12, 28), "20:00")

        events = cm.fetch_week_events(self.conn, roster_id, monday)
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0][1], "Warmup")
        self.assertEqual(events[0][4], "19:30")
        self.assertEqual(events[1][1], "Entraînement")
        self.assertEqual(events[1][4], "21:00")

        embed = cm.build_week_calendar_embed(roster_name, monday, events)
        self.assertEqual(len(embed.fields), 7)
        self.assertIn("Warmup", embed.fields[2].value or "")
        self.assertIn("Entraînement", embed.fields[2].value or "")
        self.assertEqual(embed.fields[0].value, "*Aucun événement*")

    def test_purge_past_weeks_after_four_weeks(self) -> None:
        # Référence : mercredi 23/12/2026 (lundi courant = 21/12/2026)
        # 4 semaines avant : lundi 23/11/2026 -> tout ce qui est < 23/11/2026 est supprimé
        ref = date(2026, 12, 23)
        cutoff = cm.get_retention_cutoff_date(ref)
        self.assertEqual(cutoff, date(2026, 11, 23))

        roster_id, _ = cm.add_calendar_roster(self.conn, "Valorant")
        # S-5 (dimanche 22/11/2026) -> doit être supprimé
        cm.add_calendar_event(self.conn, roster_id, "Trop ancien", date(2026, 11, 22), "20:00")
        # S-4 (lundi 23/11/2026) -> doit être conservé
        cm.add_calendar_event(self.conn, roster_id, "Limite conservée", date(2026, 11, 23), "20:00")
        # Semaine courante -> conservé
        cm.add_calendar_event(self.conn, roster_id, "Cette semaine", date(2026, 12, 23), "21:00")

        deleted_count = cm.purge_expired_calendar_events(self.conn, reference_date=ref)
        self.assertEqual(deleted_count, 1)

        remaining_titles = [
            row[0]
            for row in self.conn.execute(
                "SELECT titre FROM calendar_events ORDER BY event_date ASC"
            ).fetchall()
        ]
        self.assertEqual(remaining_titles, ["Limite conservée", "Cette semaine"])

    def test_past_weeks_list_contains_four_weeks(self) -> None:
        ref = date(2026, 12, 23)
        past_weeks = cm.get_past_weeks(ref)
        self.assertEqual(len(past_weeks), 4)
        self.assertEqual(past_weeks[0], (date(2026, 12, 14), date(2026, 12, 20)))
        self.assertEqual(past_weeks[3], (date(2026, 11, 23), date(2026, 11, 29)))

    def test_slash_commands_registered_on_bot(self) -> None:
        command_names = {cmd.name for cmd in bot.bot.tree.get_commands()}
        self.assertTrue(
            {"calendar-show", "calendar-add", "calendar-rosters", "calendar-history"}.issubset(
                command_names
            )
        )


if __name__ == "__main__":
    unittest.main()
