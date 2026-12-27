from __future__ import annotations

from pathlib import Path
import sqlite3
from typing import Callable, Optional

import discord
from discord import app_commands
from discord.ext import commands

from calendar_manager import (
    HISTORY_RETENTION_WEEKS,
    CalendarWeekView,
    ManageRostersView,
    RosterSelectView,
    add_calendar_event,
    add_calendar_roster,
    build_rosters_embed,
    build_week_calendar_embed,
    fetch_week_events,
    get_retention_cutoff_date,
    get_roster_by_name,
    get_week_bounds,
    init_calendar_tables,
    list_calendar_rosters,
    parse_event_date,
    parse_event_time,
    purge_expired_calendar_events,
)


def register_calendar_commands(
    bot: commands.Bot,
    db_path: Path,
    init_database: Callable[[], None],
) -> None:
    async def roster_autocomplete(
        interaction: discord.Interaction,
        current: str,
    ) -> list[app_commands.Choice[str]]:
        conn = sqlite3.connect(db_path)
        try:
            init_calendar_tables(conn)
            rosters = list_calendar_rosters(conn)
        finally:
            conn.close()

        query = current.strip().lower()
        choices = [
            app_commands.Choice(name=nom, value=nom)
            for _, nom, _ in rosters
            if query in nom.lower()
        ]
        return choices[:25]

    @bot.tree.command(
        name="calendar-show",
        description="Afficher le calendrier de la semaine après sélection du roster",
    )
    async def calendar_show(interaction: discord.Interaction):
        init_database()
        view = RosterSelectView(db_path, mode="show")
        await interaction.response.send_message(
            "Sélectionnez le roster dont vous souhaitez afficher le calendrier (ou ajoutez-en un nouveau) :",
            view=view,
        )

    @bot.tree.command(
        name="calendar-add",
        description="Ajouter un événement au calendrier d'un roster",
    )
    @app_commands.describe(
        roster="Nom du roster (laissez vide pour choisir ou créer un roster via le menu)",
        titre="Titre de l'événement (ex: Scrim, Entraînement)",
        date="Date de l'événement (JJ/MM/AAAA, JJ/MM ou AAAA-MM-JJ)",
        heure="Heure de l'événement (ex: 21:00 ou 21h30)",
        description="Description complémentaire (optionnel)",
    )
    @app_commands.autocomplete(roster=roster_autocomplete)
    async def calendar_add(
        interaction: discord.Interaction,
        roster: Optional[str] = None,
        titre: Optional[str] = None,
        date: Optional[str] = None,
        heure: Optional[str] = None,
        description: Optional[str] = None,
    ):
        init_database()

        if not roster or not titre or not date or not heure:
            view = RosterSelectView(db_path, mode="add")
            await interaction.response.send_message(
                "Sélectionnez le roster pour lequel ajouter un événement (ou ajoutez-en un nouveau) :",
                view=view,
            )
            return

        try:
            parsed_date = parse_event_date(date)
            parsed_time = parse_event_time(heure)
        except ValueError as err:
            await interaction.response.send_message(str(err), ephemeral=True)
            return

        cutoff = get_retention_cutoff_date()
        if parsed_date < cutoff:
            await interaction.response.send_message(
                f"Impossible d'ajouter un événement antérieur au {cutoff.strftime('%d/%m/%Y')} "
                f"(les semaines passées de plus de {HISTORY_RETENTION_WEEKS} semaines sont supprimées).",
                ephemeral=True,
            )
            return

        conn = sqlite3.connect(db_path)
        try:
            init_calendar_tables(conn)
            existing = get_roster_by_name(conn, roster)
            if existing is None:
                roster_id, roster_name = add_calendar_roster(conn, roster)
            else:
                roster_id, roster_name = existing

            add_calendar_event(
                conn,
                roster_id=roster_id,
                titre=titre,
                event_date=parsed_date,
                event_time=parsed_time,
                description=description or "",
                created_by=str(interaction.user),
            )
            week_start, _ = get_week_bounds(parsed_date)
            events = fetch_week_events(conn, roster_id, week_start)
        except ValueError as err:
            await interaction.response.send_message(str(err), ephemeral=True)
            return
        finally:
            conn.close()

        embed = build_week_calendar_embed(roster_name, week_start, events)
        view = CalendarWeekView(db_path, roster_id, roster_name, week_start)
        await interaction.response.send_message(
            content=(
                f"Événement **{titre.strip()}** ajouté au calendrier **{roster_name}** "
                f"le **{parsed_date.strftime('%d/%m/%Y')}** à **{parsed_time}**."
            ),
            embed=embed,
            view=view,
        )

    @bot.tree.command(
        name="calendar-rosters",
        description="Afficher les rosters ayant un calendrier avec possibilité d'en ajouter ou supprimer",
    )
    async def calendar_rosters(interaction: discord.Interaction):
        init_database()
        conn = sqlite3.connect(db_path)
        try:
            init_calendar_tables(conn)
            purge_expired_calendar_events(conn)
            rosters = list_calendar_rosters(conn)
        finally:
            conn.close()

        embed = build_rosters_embed(rosters)
        view = ManageRostersView(db_path, rosters)
        await interaction.response.send_message(embed=embed, view=view)

    @bot.tree.command(
        name="calendar-history",
        description="Afficher les semaines passées (4 dernières semaines) et sélectionner celle à consulter",
    )
    async def calendar_history(interaction: discord.Interaction):
        init_database()
        view = RosterSelectView(db_path, mode="history")
        await interaction.response.send_message(
            "Sélectionnez le roster dont vous souhaitez consulter l'historique des semaines passées :",
            view=view,
        )
