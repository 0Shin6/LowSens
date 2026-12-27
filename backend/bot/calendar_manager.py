from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
import re
import sqlite3
from typing import Awaitable, Callable, Optional

import discord

HISTORY_RETENTION_WEEKS = 4
ADD_ROSTER_VALUE = "__add_roster__"

FRENCH_DAYS = [
    "Lundi",
    "Mardi",
    "Mercredi",
    "Jeudi",
    "Vendredi",
    "Samedi",
    "Dimanche",
]


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_calendar_tables(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS calendar_rosters (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nom TEXT NOT NULL UNIQUE COLLATE NOCASE,
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS calendar_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            roster_id INTEGER NOT NULL,
            titre TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            event_date TEXT NOT NULL,
            event_time TEXT NOT NULL,
            created_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (roster_id) REFERENCES calendar_rosters(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_calendar_events_roster_date
        ON calendar_events (roster_id, event_date, event_time)
        """
    )
    conn.commit()


def normalize_roster_name(name: str) -> str:
    return " ".join(name.strip().split())


def get_week_bounds(target_date: date) -> tuple[date, date]:
    monday = target_date - timedelta(days=target_date.weekday())
    sunday = monday + timedelta(days=6)
    return monday, sunday


def get_retention_cutoff_date(reference_date: Optional[date] = None) -> date:
    today = reference_date or date.today()
    current_monday, _ = get_week_bounds(today)
    return current_monday - timedelta(weeks=HISTORY_RETENTION_WEEKS)


def get_past_weeks(
    reference_date: Optional[date] = None,
    count: int = HISTORY_RETENTION_WEEKS,
) -> list[tuple[date, date]]:
    today = reference_date or date.today()
    current_monday, _ = get_week_bounds(today)
    weeks: list[tuple[date, date]] = []
    for offset in range(1, count + 1):
        week_start = current_monday - timedelta(weeks=offset)
        week_end = week_start + timedelta(days=6)
        weeks.append((week_start, week_end))
    return weeks


def parse_event_date(raw: str, reference_date: Optional[date] = None) -> date:
    cleaned = raw.strip()
    today = reference_date or date.today()

    for fmt in ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).date()
        except ValueError:
            continue

    match_short = re.fullmatch(r"(\d{1,2})[/-](\d{1,2})", cleaned)
    if match_short:
        day_val = int(match_short.group(1))
        month_val = int(match_short.group(2))
        try:
            return date(today.year, month_val, day_val)
        except ValueError as err:
            raise ValueError("Date invalide (exemples : 25/12/2026 ou 25/12).") from err

    raise ValueError("Format de date invalide. Utilisez JJ/MM/AAAA, JJ/MM ou AAAA-MM-JJ.")


def parse_event_time(raw: str) -> str:
    cleaned = raw.strip().lower().replace(" ", "")
    match = re.fullmatch(r"(\d{1,2})(?:[:h](\d{1,2})?)?", cleaned)
    if not match:
        raise ValueError("Format d'heure invalide. Utilisez HH:MM ou 21h / 21h30.")

    hour = int(match.group(1))
    minute = int(match.group(2)) if match.group(2) is not None else 0

    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError("Heure invalide : l'heure doit être entre 00:00 et 23:59.")

    return f"{hour:02d}:{minute:02d}"


def purge_expired_calendar_events(
    conn: sqlite3.Connection,
    reference_date: Optional[date] = None,
) -> int:
    cutoff = get_retention_cutoff_date(reference_date)
    cursor = conn.execute(
        "DELETE FROM calendar_events WHERE event_date < ?",
        (cutoff.isoformat(),),
    )
    conn.commit()
    return cursor.rowcount


def add_calendar_roster(conn: sqlite3.Connection, nom: str) -> tuple[int, str]:
    cleaned = normalize_roster_name(nom)
    if not cleaned:
        raise ValueError("Le nom du roster est obligatoire.")
    if len(cleaned) > 80:
        raise ValueError("Le nom du roster ne doit pas dépasser 80 caractères.")

    cursor = conn.cursor()
    cursor.execute("INSERT INTO calendar_rosters (nom) VALUES (?)", (cleaned,))
    conn.commit()
    return int(cursor.lastrowid), cleaned


def delete_calendar_roster(conn: sqlite3.Connection, roster_id: int) -> int:
    conn.execute("PRAGMA foreign_keys = ON;")
    cursor = conn.execute("DELETE FROM calendar_rosters WHERE id = ?", (roster_id,))
    conn.commit()
    return cursor.rowcount


def list_calendar_rosters(conn: sqlite3.Connection) -> list[tuple[int, str, int]]:
    cursor = conn.execute(
        """
        SELECT r.id, r.nom, COUNT(e.id) AS event_count
        FROM calendar_rosters r
        LEFT JOIN calendar_events e ON e.roster_id = r.id
        GROUP BY r.id, r.nom
        ORDER BY r.nom COLLATE NOCASE ASC
        """
    )
    return [(int(row[0]), str(row[1]), int(row[2])) for row in cursor.fetchall()]


def get_roster_by_id(conn: sqlite3.Connection, roster_id: int) -> Optional[tuple[int, str]]:
    cursor = conn.execute(
        "SELECT id, nom FROM calendar_rosters WHERE id = ?",
        (roster_id,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return int(row[0]), str(row[1])


def get_roster_by_name(conn: sqlite3.Connection, nom: str) -> Optional[tuple[int, str]]:
    cleaned = normalize_roster_name(nom)
    cursor = conn.execute(
        "SELECT id, nom FROM calendar_rosters WHERE nom = ? COLLATE NOCASE",
        (cleaned,),
    )
    row = cursor.fetchone()
    if row is None:
        return None
    return int(row[0]), str(row[1])


def add_calendar_event(
    conn: sqlite3.Connection,
    roster_id: int,
    titre: str,
    event_date: date,
    event_time: str,
    description: str = "",
    created_by: str = "",
) -> int:
    cleaned_title = titre.strip()
    if not cleaned_title:
        raise ValueError("Le titre de l'événement est obligatoire.")

    cleaned_desc = description.strip()
    normalized_time = parse_event_time(event_time)

    cursor = conn.cursor()
    cursor.execute(
        """
        INSERT INTO calendar_events (roster_id, titre, description, event_date, event_time, created_by)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (
            roster_id,
            cleaned_title,
            cleaned_desc,
            event_date.isoformat(),
            normalized_time,
            created_by,
        ),
    )
    conn.commit()
    return int(cursor.lastrowid)


def fetch_week_events(
    conn: sqlite3.Connection,
    roster_id: int,
    week_start: date,
) -> list[tuple[int, str, str, str, str, str]]:
    week_end = week_start + timedelta(days=6)
    cursor = conn.execute(
        """
        SELECT id, titre, description, event_date, event_time, created_by
        FROM calendar_events
        WHERE roster_id = ?
          AND event_date >= ?
          AND event_date <= ?
        ORDER BY event_date ASC, event_time ASC, id ASC
        """,
        (roster_id, week_start.isoformat(), week_end.isoformat()),
    )
    return [
        (int(row[0]), str(row[1]), str(row[2]), str(row[3]), str(row[4]), str(row[5]))
        for row in cursor.fetchall()
    ]


def count_week_events(conn: sqlite3.Connection, roster_id: int, week_start: date) -> int:
    week_end = week_start + timedelta(days=6)
    cursor = conn.execute(
        """
        SELECT COUNT(*)
        FROM calendar_events
        WHERE roster_id = ?
          AND event_date >= ?
          AND event_date <= ?
        """,
        (roster_id, week_start.isoformat(), week_end.isoformat()),
    )
    row = cursor.fetchone()
    return int(row[0]) if row else 0


def build_week_calendar_embed(
    roster_name: str,
    week_start: date,
    events: list[tuple[int, str, str, str, str, str]],
    *,
    is_history: bool = False,
) -> discord.Embed:
    week_end = week_start + timedelta(days=6)
    color = discord.Color.dark_purple() if is_history else discord.Color.purple()
    prefix = "Historique" if is_history else "Calendrier"

    embed = discord.Embed(
        title=f"📅 {prefix} — {roster_name}",
        description=(
            f"Semaine du **{week_start.strftime('%d/%m/%Y')}** au **{week_end.strftime('%d/%m/%Y')}**"
        ),
        color=color,
    )

    events_by_day: dict[str, list[tuple[int, str, str, str, str, str]]] = {}
    for event in events:
        events_by_day.setdefault(event[3], []).append(event)

    for day_offset in range(7):
        current_day = week_start + timedelta(days=day_offset)
        day_iso = current_day.isoformat()
        day_label = f"{FRENCH_DAYS[day_offset]} {current_day.strftime('%d/%m')}"
        day_events = events_by_day.get(day_iso, [])

        if not day_events:
            value = "*Aucun événement*"
        else:
            lines: list[str] = []
            for event_id, titre, description, _, event_time, _ in day_events:
                line = f"• **{event_time}** — {titre}"
                if description:
                    line += f" *({description})*"
                lines.append(line)
            value = "\n".join(lines)[:1024]

        embed.add_field(name=day_label, value=value, inline=False)

    embed.set_footer(
        text=f"Total : {len(events)} événement(s) • Les semaines passées sont supprimées après {HISTORY_RETENTION_WEEKS} semaines."
    )
    return embed


def build_rosters_embed(rosters: list[tuple[int, str, int]]) -> discord.Embed:
    embed = discord.Embed(
        title="📋 Rosters avec un calendrier",
        color=discord.Color.blue(),
    )

    if not rosters:
        embed.description = "Aucun roster enregistré pour le moment. Utilisez le bouton ci-dessous pour en ajouter un."
        return embed

    lines = [
        f"• **{nom}** — {event_count} événement(s) enregistré(s)"
        for _, nom, event_count in rosters
    ]
    embed.description = "\n".join(lines)
    embed.set_footer(text="Sélectionnez un roster dans le menu pour le supprimer ou ajoutez-en un nouveau.")
    return embed


def _load_rosters_with_purge(db_path: Path) -> list[tuple[int, str, int]]:
    conn = _connect(db_path)
    try:
        init_calendar_tables(conn)
        purge_expired_calendar_events(conn)
        return list_calendar_rosters(conn)
    finally:
        conn.close()


class AddRosterModal(discord.ui.Modal, title="Ajouter un roster"):
    roster_name = discord.ui.TextInput(
        label="Nom du roster",
        placeholder="Ex: Valorant Main, Rocket League, LoL Academy...",
        required=True,
        max_length=80,
    )

    def __init__(
        self,
        db_path: Path,
        on_created: Optional[Callable[[discord.Interaction, int, str], Awaitable[None]]] = None,
    ) -> None:
        super().__init__()
        self.db_path = db_path
        self.on_created = on_created

    async def on_submit(self, interaction: discord.Interaction) -> None:
        conn = _connect(self.db_path)
        try:
            init_calendar_tables(conn)
            roster_id, roster_name = add_calendar_roster(conn, str(self.roster_name.value))
        except ValueError as err:
            await interaction.response.send_message(str(err), ephemeral=True)
            return
        except sqlite3.IntegrityError:
            await interaction.response.send_message(
                f"Le roster **{normalize_roster_name(str(self.roster_name.value))}** existe déjà.",
                ephemeral=True,
            )
            return
        finally:
            conn.close()

        if self.on_created is not None:
            await self.on_created(interaction, roster_id, roster_name)
        else:
            await interaction.response.send_message(
                f"Roster **{roster_name}** ajouté avec succès !",
                ephemeral=True,
            )


class AddEventModal(discord.ui.Modal):
    titre = discord.ui.TextInput(
        label="Titre de l'événement",
        placeholder="Ex: Scrim vs Team X, Entraînement, Tournoi...",
        required=True,
        max_length=100,
    )
    event_date_input = discord.ui.TextInput(
        label="Date (JJ/MM/AAAA ou JJ/MM)",
        placeholder="Ex: 25/12/2026 ou 25/12",
        required=True,
        max_length=20,
    )
    event_time_input = discord.ui.TextInput(
        label="Heure (HH:MM ou 21h / 21h30)",
        placeholder="Ex: 21:00 ou 20h30",
        required=True,
        max_length=10,
    )
    description = discord.ui.TextInput(
        label="Description (optionnel)",
        placeholder="Informations complémentaires, serveur, adversaire...",
        style=discord.TextStyle.paragraph,
        required=False,
        max_length=300,
    )

    def __init__(
        self,
        db_path: Path,
        roster_id: int,
        roster_name: str,
        refresh_week_start: Optional[date] = None,
    ) -> None:
        super().__init__(title=f"Nouvel événement — {roster_name}"[:45])
        self.db_path = db_path
        self.roster_id = roster_id
        self.roster_name = roster_name
        self.refresh_week_start = refresh_week_start
        self.event_date_input.default = date.today().strftime("%d/%m/%Y")

    async def on_submit(self, interaction: discord.Interaction) -> None:
        try:
            parsed_date = parse_event_date(str(self.event_date_input.value))
            parsed_time = parse_event_time(str(self.event_time_input.value))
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

        conn = _connect(self.db_path)
        try:
            init_calendar_tables(conn)
            add_calendar_event(
                conn,
                roster_id=self.roster_id,
                titre=str(self.titre.value),
                event_date=parsed_date,
                event_time=parsed_time,
                description=str(self.description.value or ""),
                created_by=str(interaction.user),
            )
            week_start = self.refresh_week_start or get_week_bounds(parsed_date)[0]
            events = fetch_week_events(conn, self.roster_id, week_start)
        except ValueError as err:
            await interaction.response.send_message(str(err), ephemeral=True)
            return
        finally:
            conn.close()

        embed = build_week_calendar_embed(self.roster_name, week_start, events)
        view = CalendarWeekView(self.db_path, self.roster_id, self.roster_name, week_start)
        await interaction.response.send_message(
            content=(
                f"Événement **{self.titre.value.strip()}** ajouté au calendrier **{self.roster_name}** "
                f"le **{parsed_date.strftime('%d/%m/%Y')}** à **{parsed_time}**."
            ),
            embed=embed,
            view=view,
        )


class CalendarWeekView(discord.ui.View):
    def __init__(
        self,
        db_path: Path,
        roster_id: int,
        roster_name: str,
        week_start: date,
    ) -> None:
        super().__init__(timeout=300)
        self.db_path = db_path
        self.roster_id = roster_id
        self.roster_name = roster_name
        self.week_start = week_start
        self._update_button_states()

    def _update_button_states(self) -> None:
        cutoff = get_retention_cutoff_date()
        self.prev_week_btn.disabled = (self.week_start - timedelta(weeks=1)) < cutoff

    async def _render_week(self, interaction: discord.Interaction, new_week_start: date) -> None:
        conn = _connect(self.db_path)
        try:
            init_calendar_tables(conn)
            purge_expired_calendar_events(conn)
            events = fetch_week_events(conn, self.roster_id, new_week_start)
        finally:
            conn.close()

        self.week_start = new_week_start
        self._update_button_states()
        embed = build_week_calendar_embed(self.roster_name, self.week_start, events)
        await interaction.response.edit_message(content=None, embed=embed, view=self)

    @discord.ui.button(label="◀ Semaine préc.", style=discord.ButtonStyle.secondary)
    async def prev_week_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await self._render_week(interaction, self.week_start - timedelta(weeks=1))

    @discord.ui.button(label="Semaine actuelle", style=discord.ButtonStyle.secondary)
    async def current_week_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        current_monday, _ = get_week_bounds(date.today())
        await self._render_week(interaction, current_monday)

    @discord.ui.button(label="Semaine suiv. ▶", style=discord.ButtonStyle.secondary)
    async def next_week_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        await self._render_week(interaction, self.week_start + timedelta(weeks=1))

    @discord.ui.button(label="➕ Ajouter un événement", style=discord.ButtonStyle.success)
    async def add_event_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        modal = AddEventModal(
            self.db_path,
            self.roster_id,
            self.roster_name,
            refresh_week_start=self.week_start,
        )
        await interaction.response.send_modal(modal)

    @discord.ui.button(label="🔄 Changer de roster", style=discord.ButtonStyle.primary)
    async def change_roster_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        view = RosterSelectView(self.db_path, mode="show")
        await interaction.response.edit_message(
            content="Sélectionnez le roster dont vous souhaitez afficher le calendrier :",
            embed=None,
            view=view,
        )


class CalendarHistoryView(discord.ui.View):
    def __init__(
        self,
        db_path: Path,
        roster_id: int,
        roster_name: str,
        selected_week_start: Optional[date] = None,
    ) -> None:
        super().__init__(timeout=300)
        self.db_path = db_path
        self.roster_id = roster_id
        self.roster_name = roster_name

        past_weeks = get_past_weeks()
        conn = _connect(self.db_path)
        try:
            init_calendar_tables(conn)
            purge_expired_calendar_events(conn)
            options: list[discord.SelectOption] = []
            for idx, (week_start, week_end) in enumerate(past_weeks, start=1):
                count = count_week_events(conn, roster_id, week_start)
                options.append(
                    discord.SelectOption(
                        label=f"Semaine -{idx} : {week_start.strftime('%d/%m/%Y')} - {week_end.strftime('%d/%m/%Y')}",
                        value=week_start.isoformat(),
                        description=f"{count} événement(s)",
                        default=(selected_week_start == week_start),
                    )
                )
        finally:
            conn.close()

        self.week_select = discord.ui.Select(
            placeholder="Choisir une semaine passée...",
            options=options,
        )
        self.week_select.callback = self._on_week_selected
        self.add_item(self.week_select)

    async def _on_week_selected(self, interaction: discord.Interaction) -> None:
        selected_iso = self.week_select.values[0]
        week_start = date.fromisoformat(selected_iso)

        conn = _connect(self.db_path)
        try:
            init_calendar_tables(conn)
            purge_expired_calendar_events(conn)
            events = fetch_week_events(conn, self.roster_id, week_start)
        finally:
            conn.close()

        embed = build_week_calendar_embed(
            self.roster_name,
            week_start,
            events,
            is_history=True,
        )
        new_view = CalendarHistoryView(
            self.db_path,
            self.roster_id,
            self.roster_name,
            selected_week_start=week_start,
        )
        await interaction.response.edit_message(content=None, embed=embed, view=new_view)

    @discord.ui.button(label="🔄 Changer de roster", style=discord.ButtonStyle.primary)
    async def change_roster_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        view = RosterSelectView(self.db_path, mode="history")
        await interaction.response.edit_message(
            content="Sélectionnez le roster dont vous souhaitez consulter l'historique :",
            embed=None,
            view=view,
        )


class RosterSelectView(discord.ui.View):
    def __init__(self, db_path: Path, mode: str) -> None:
        super().__init__(timeout=300)
        self.db_path = db_path
        self.mode = mode  # "show" | "add" | "history"

        rosters = _load_rosters_with_purge(db_path)
        options: list[discord.SelectOption] = []
        for roster_id, nom, event_count in rosters[:24]:
            options.append(
                discord.SelectOption(
                    label=nom[:100],
                    value=str(roster_id),
                    description=f"{event_count} événement(s)",
                )
            )

        options.append(
            discord.SelectOption(
                label="➕ Ajouter un roster",
                value=ADD_ROSTER_VALUE,
                description="Créer un nouveau roster pour le calendrier",
            )
        )

        self.roster_select = discord.ui.Select(
            placeholder="Sélectionnez un roster ou ajoutez-en un...",
            options=options,
        )
        self.roster_select.callback = self._on_roster_selected
        self.add_item(self.roster_select)

    async def _proceed_with_roster(
        self,
        interaction: discord.Interaction,
        roster_id: int,
        roster_name: str,
        *,
        from_modal: bool = False,
    ) -> None:
        if self.mode == "add":
            if from_modal:
                # Discord ne permet pas d'ouvrir un second modal directement depuis la soumission d'un premier modal.
                embed = discord.Embed(
                    title=f"Roster '{roster_name}' créé !",
                    description="Cliquez sur le bouton ci-dessous pour ajouter votre événement.",
                    color=discord.Color.green(),
                )
                week_start, _ = get_week_bounds(date.today())
                view = CalendarWeekView(self.db_path, roster_id, roster_name, week_start)
                await interaction.response.send_message(embed=embed, view=view)
                return

            modal = AddEventModal(self.db_path, roster_id, roster_name)
            await interaction.response.send_modal(modal)
            return

        if self.mode == "history":
            past_weeks = get_past_weeks()
            default_week_start = past_weeks[0][0]
            conn = _connect(self.db_path)
            try:
                init_calendar_tables(conn)
                purge_expired_calendar_events(conn)
                events = fetch_week_events(conn, roster_id, default_week_start)
            finally:
                conn.close()

            embed = build_week_calendar_embed(
                roster_name,
                default_week_start,
                events,
                is_history=True,
            )
            view = CalendarHistoryView(
                self.db_path,
                roster_id,
                roster_name,
                selected_week_start=default_week_start,
            )
            if from_modal:
                await interaction.response.send_message(
                    content=f"Roster **{roster_name}** créé !",
                    embed=embed,
                    view=view,
                )
            else:
                await interaction.response.edit_message(content=None, embed=embed, view=view)
            return

        # Default mode: "show"
        week_start, _ = get_week_bounds(date.today())
        conn = _connect(self.db_path)
        try:
            init_calendar_tables(conn)
            purge_expired_calendar_events(conn)
            events = fetch_week_events(conn, roster_id, week_start)
        finally:
            conn.close()

        embed = build_week_calendar_embed(roster_name, week_start, events)
        view = CalendarWeekView(self.db_path, roster_id, roster_name, week_start)
        if from_modal:
            await interaction.response.send_message(
                content=f"Roster **{roster_name}** créé !",
                embed=embed,
                view=view,
            )
        else:
            await interaction.response.edit_message(content=None, embed=embed, view=view)

    async def _on_roster_selected(self, interaction: discord.Interaction) -> None:
        selected = self.roster_select.values[0]
        if selected == ADD_ROSTER_VALUE:
            async def after_create(modal_interaction: discord.Interaction, rid: int, rname: str) -> None:
                await self._proceed_with_roster(modal_interaction, rid, rname, from_modal=True)

            await interaction.response.send_modal(AddRosterModal(self.db_path, on_created=after_create))
            return

        roster_id = int(selected)
        conn = _connect(self.db_path)
        try:
            roster = get_roster_by_id(conn, roster_id)
        finally:
            conn.close()

        if roster is None:
            await interaction.response.send_message("Ce roster n'existe plus.", ephemeral=True)
            return

        await self._proceed_with_roster(interaction, roster[0], roster[1], from_modal=False)


class ConfirmDeleteRosterView(discord.ui.View):
    def __init__(self, db_path: Path, roster_id: int, roster_name: str) -> None:
        super().__init__(timeout=120)
        self.db_path = db_path
        self.roster_id = roster_id
        self.roster_name = roster_name

    @discord.ui.button(label="Confirmer la suppression", style=discord.ButtonStyle.danger)
    async def confirm_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        conn = _connect(self.db_path)
        try:
            init_calendar_tables(conn)
            deleted = delete_calendar_roster(conn, self.roster_id)
            rosters = list_calendar_rosters(conn)
        finally:
            conn.close()

        msg = (
            f"Le roster **{self.roster_name}** et son calendrier ont été supprimés."
            if deleted
            else f"Le roster **{self.roster_name}** était déjà supprimé."
        )
        embed = build_rosters_embed(rosters)
        view = ManageRostersView(self.db_path, rosters)
        await interaction.response.edit_message(content=msg, embed=embed, view=view)

    @discord.ui.button(label="Annuler", style=discord.ButtonStyle.secondary)
    async def cancel_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        rosters = _load_rosters_with_purge(self.db_path)
        embed = build_rosters_embed(rosters)
        view = ManageRostersView(self.db_path, rosters)
        await interaction.response.edit_message(content="Suppression annulée.", embed=embed, view=view)


class ManageRostersView(discord.ui.View):
    def __init__(
        self,
        db_path: Path,
        rosters: Optional[list[tuple[int, str, int]]] = None,
    ) -> None:
        super().__init__(timeout=300)
        self.db_path = db_path
        loaded_rosters = rosters if rosters is not None else _load_rosters_with_purge(db_path)

        if loaded_rosters:
            options = [
                discord.SelectOption(
                    label=f"Supprimer : {nom}"[:100],
                    value=str(roster_id),
                    description=f"{event_count} événement(s) seront supprimés",
                )
                for roster_id, nom, event_count in loaded_rosters[:25]
            ]
            self.delete_select = discord.ui.Select(
                placeholder="Sélectionnez un roster à supprimer...",
                options=options,
            )
            self.delete_select.callback = self._on_delete_selected
            self.add_item(self.delete_select)

    async def _on_delete_selected(self, interaction: discord.Interaction) -> None:
        roster_id = int(self.delete_select.values[0])
        conn = _connect(self.db_path)
        try:
            roster = get_roster_by_id(conn, roster_id)
        finally:
            conn.close()

        if roster is None:
            await interaction.response.send_message("Ce roster n'existe plus.", ephemeral=True)
            return

        confirm_view = ConfirmDeleteRosterView(self.db_path, roster[0], roster[1])
        await interaction.response.edit_message(
            content=f"⚠️ Voulez-vous vraiment supprimer le roster **{roster[1]}** ainsi que tous ses événements ?",
            embed=None,
            view=confirm_view,
        )

    @discord.ui.button(label="➕ Ajouter un roster", style=discord.ButtonStyle.success)
    async def add_roster_btn(
        self,
        interaction: discord.Interaction,
        button: discord.ui.Button,
    ) -> None:
        async def after_create(modal_interaction: discord.Interaction, _: int, rname: str) -> None:
            rosters = _load_rosters_with_purge(self.db_path)
            embed = build_rosters_embed(rosters)
            view = ManageRostersView(self.db_path, rosters)
            await modal_interaction.response.send_message(
                content=f"Roster **{rname}** ajouté avec succès !",
                embed=embed,
                view=view,
            )

        await interaction.response.send_modal(AddRosterModal(self.db_path, on_created=after_create))
