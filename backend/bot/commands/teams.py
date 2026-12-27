from __future__ import annotations

from pathlib import Path
import sqlite3

import discord
from discord.ext import commands


def normalize_abreviation(value: str) -> str:
    return value.strip().upper()


def team_exists(cursor: sqlite3.Cursor, abreviation: str) -> bool:
    cursor.execute(
        "SELECT 1 FROM teams WHERE UPPER(abreviation) = ? LIMIT 1",
        (abreviation.upper(),),
    )
    return cursor.fetchone() is not None


def register_teams_commands(bot: commands.Bot, db_path: Path) -> None:
    @bot.tree.command(name="add_team", description="Ajouter une équipe")
    async def add_team(
        interaction: discord.Interaction,
        nom: str,
        abreviation: str,
        logo: discord.Attachment,
    ):
        nom = nom.strip()
        abreviation = normalize_abreviation(abreviation)

        if not nom or not abreviation:
            await interaction.response.send_message(
                "Le nom complet et l'abréviation sont obligatoires.",
                ephemeral=True,
            )
            return

        if logo.content_type is None or not logo.content_type.startswith("image/"):
            await interaction.response.send_message(
                "Le logo doit être une image (png, jpg, webp...).",
                ephemeral=True,
            )
            return

        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        try:
            c.execute(
                "INSERT INTO teams (nom, abreviation, logo) VALUES (?, ?, ?)",
                (nom, abreviation, logo.url),
            )
            conn.commit()
        except sqlite3.IntegrityError:
            await interaction.response.send_message(
                "Une équipe avec ce nom ou cette abréviation existe déjà.",
                ephemeral=True,
            )
            return
        finally:
            conn.close()

        await interaction.response.send_message(
            f"Equipe '{nom}' ({abreviation}) ajoutée avec succès.",
        )

    @bot.tree.command(name="del_team", description="Retirer une équipe")
    async def del_team(interaction: discord.Interaction, abreviation: str):
        abreviation = normalize_abreviation(abreviation)

        if not abreviation:
            await interaction.response.send_message(
                "L'abréviation est obligatoire.",
                ephemeral=True,
            )
            return

        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute("DELETE FROM teams WHERE abreviation = ?", (abreviation,))
        conn.commit()
        deleted_rows = c.rowcount
        conn.close()

        if deleted_rows == 0:
            await interaction.response.send_message(
                f"Aucune équipe trouvée pour l'abréviation '{abreviation}'.",
                ephemeral=True,
            )
            return

        await interaction.response.send_message(f"Equipe '{abreviation}' retirée.")

    @bot.tree.command(name="show_teams", description="Afficher les équipes enregistrées")
    async def show_teams(interaction: discord.Interaction):
        conn = sqlite3.connect(db_path)
        c = conn.cursor()
        c.execute("SELECT nom, abreviation, logo FROM teams ORDER BY nom ASC")
        teams = c.fetchall()
        conn.close()

        if not teams:
            await interaction.response.send_message(
                "Aucune équipe enregistrée.",
                ephemeral=True,
            )
            return

        embed = discord.Embed(
            title="Equipes enregistrées",
            color=discord.Color.blue(),
        )

        for nom, abreviation, logo in teams:
            embed.add_field(
                name=f"{nom} ({abreviation})",
                value=f"Logo: {logo}",
                inline=False,
            )

        await interaction.response.send_message(embed=embed)
