from __future__ import annotations

from pathlib import Path
import sqlite3

import discord
from discord.ext import commands


def register_news_commands(bot: commands.Bot, db_path: Path) -> None:
    @bot.tree.command(name="add_news", description="Ajouter une actualité")
    async def add_news(interaction: discord.Interaction, titre: str, image: str, desc: str):
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute(
            "INSERT INTO news (titre, image, description) VALUES (?, ?, ?)",
            (titre, image, desc),
        )
        conn.commit()
        conn.close()
        await interaction.response.send_message(f" Actualité '{titre}' ajoutée !")

    @bot.tree.command(name="supp_news", description="Retirer une actualité")
    async def supp_news(interaction: discord.Interaction, titre: str):
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute("DELETE FROM news WHERE titre = (?)", (titre,))
        conn.commit()
        conn.close()
        await interaction.response.send_message(f" Actualité '{titre}' retiré !")
