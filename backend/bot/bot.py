from __future__ import annotations

import os
from pathlib import Path
import sqlite3

import discord
from discord.ext import commands, tasks
from dotenv import load_dotenv

from calendar_manager import (
    HISTORY_RETENTION_WEEKS,
    init_calendar_tables,
    purge_expired_calendar_events,
)
from commands import (
    fetch_all_matches,
    get_matches_columns,
    insert_match,
    normalize_abreviation,
    register_calendar_commands,
    register_matches_commands,
    register_news_commands,
    register_teams_commands,
    team_exists,
    update_match,
)

env_path = Path(__file__).resolve().parents[1] / ".env"
load_dotenv(dotenv_path=env_path)

bot = commands.Bot(command_prefix="!", intents=discord.Intents.all())
db_path = Path(os.getenv("DB_PATH", str(Path(__file__).resolve().parents[1] / "teamsens.db")))


def init_database() -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    c = conn.cursor()
    c.execute("PRAGMA journal_mode=WAL;")
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS teams (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nom TEXT NOT NULL UNIQUE,
            abreviation TEXT NOT NULL UNIQUE,
            logo TEXT NOT NULL
        )
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS matches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            team_a TEXT NOT NULL,
            team_b TEXT NOT NULL,
            date_heure TEXT NOT NULL,
            jeu TEXT DEFAULT 'Inconnu',
            score TEXT DEFAULT '-'
        )
        """
    )
    c.execute(
        """
        CREATE TABLE IF NOT EXISTS news (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            titre TEXT NOT NULL,
            image TEXT NOT NULL,
            description TEXT NOT NULL
        )
        """
    )
    init_calendar_tables(conn)
    purge_expired_calendar_events(conn)
    conn.commit()
    conn.close()


register_news_commands(bot, db_path)
register_teams_commands(bot, db_path)
register_matches_commands(bot, db_path)
register_calendar_commands(bot, db_path, init_database)


@tasks.loop(hours=12)
async def cleanup_calendar_history_task():
    conn = sqlite3.connect(db_path)
    try:
        init_calendar_tables(conn)
        deleted = purge_expired_calendar_events(conn)
        if deleted > 0:
            print(
                f"[Calendar] {deleted} événement(s) expiré(s) "
                f"(> {HISTORY_RETENTION_WEEKS} semaines) supprimé(s)."
            )
    finally:
        conn.close()


@bot.event
async def on_ready():
    init_database()
    if not cleanup_calendar_history_task.is_running():
        cleanup_calendar_history_task.start()
    await bot.tree.sync()
    print(f"Bot connecté en tant que {bot.user}")


if __name__ == "__main__":
    token = os.getenv("token_discord")
    if not token:
        raise RuntimeError("token_discord manquant")
    bot.run(token)
