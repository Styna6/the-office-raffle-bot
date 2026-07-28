import csv
import io
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")
TEST_GUILD_ID = os.getenv("TEST_GUILD_ID")
DATABASE_PATH = os.getenv("DATABASE_PATH", "raffles.db")
BRAND_NAME = os.getenv("BRAND_NAME", "The Office")
CURRENCY_SYMBOL = os.getenv("CURRENCY_SYMBOL", "$")

intents = discord.Intents.default()
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents)
raffle_group = app_commands.Group(name="raffle", description="Create and manage numbered raffles")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def connect_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DATABASE_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    with connect_db() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS raffles (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id INTEGER NOT NULL,
                channel_id INTEGER NOT NULL,
                message_id INTEGER,
                creator_id INTEGER NOT NULL,
                prize TEXT NOT NULL,
                max_number INTEGER NOT NULL CHECK(max_number > 1),
                max_per_user INTEGER NOT NULL DEFAULT 1 CHECK(max_per_user > 0),
                cost_per_spot REAL NOT NULL DEFAULT 0,
                required_role_id INTEGER,
                rules TEXT,
                status TEXT NOT NULL DEFAULT 'open'
                    CHECK(status IN ('open', 'locked', 'drawn')),
                winner_user_id INTEGER,
                winner_number INTEGER,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                raffle_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                number INTEGER NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'verified')),
                note TEXT,
                verified_by INTEGER,
                verified_at TEXT,
                created_at TEXT NOT NULL,
                UNIQUE(raffle_id, number),
                FOREIGN KEY(raffle_id) REFERENCES raffles(id) ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_entries_raffle
                ON entries(raffle_id);

            CREATE INDEX IF NOT EXISTS idx_entries_user
                ON entries(raffle_id, user_id);
            """
        )


def get_raffle(raffle_id: int, guild_id: int):
    with connect_db() as conn:
        return conn.execute(
            "SELECT * FROM raffles WHERE id = ? AND guild_id = ?",
            (raffle_id, guild_id),
        ).fetchone()


def get_entry(raffle_id: int, number: int):
    with connect_db() as conn:
        return conn.execute(
            "SELECT * FROM entries WHERE raffle_id = ? AND number = ?",
            (raffle_id, number),
        ).fetchone()


def is_admin(interaction: discord.Interaction) -> bool:
    member = interaction.user
    return isinstance(member, discord.Member) and (
        member.guild_permissions.administrator
        or member.guild_permissions.manage_guild
    )


async def require_admin(interaction: discord.Interaction) -> bool:
    if is_admin(interaction):
        return True
    await interaction.response.send_message(
        "You need **Manage Server** or **Administrator** permission.",
        ephemeral=True,
    )
    return False


def stats(raffle_id: int):
    with connect_db() as conn:
        row = conn.execute(
            """
            SELECT
                COUNT(*) AS claimed,
                SUM(CASE WHEN status = 'verified' THEN 1 ELSE 0 END) AS verified,
                SUM(CASE WHEN status = 'pending' THEN 1 ELSE 0 END) AS pending
            FROM entries
            WHERE raffle_id = ?
            """,
            (raffle_id,),
        ).fetchone()
    return (
        int(row["claimed"] or 0),
        int(row["verified"] or 0),
        int(row["pending"] or 0),
    )


def available_numbers(raffle_id: int, max_number: int) -> list[int]:
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT number FROM entries WHERE raffle_id = ?",
            (raffle_id,),
        ).fetchall()
    claimed = {row["number"] for row in rows}
    return [n for n in range(1, max_number + 1) if n not in claimed]


def make_number_board(raffle) -> str:
    with connect_db() as conn:
        rows = conn.execute(
            "SELECT number, status FROM entries WHERE raffle_id = ? ORDER BY number",
            (raffle["id"],),
        ).fetchall()

    state = {row["number"]: row["status"] for row in rows}
    max_number = raffle["max_number"]

    if max_number > 150:
        claimed, verified, pending = stats(raffle["id"])
        return (
            f"✅ Verified: **{verified}**\n"
            f"⏳ Pending: **{pending}**\n"
            f"▫️ Available: **{max_number - claimed}**\n\n"
            "Use **View Available Numbers** to see open spots."
        )

    tokens = []
    for number in range(1, max_number + 1):
        current = state.get(number)
        icon = "✅" if current == "verified" else "⏳" if current == "pending" else "▫️"
        tokens.append(f"{icon}{number}")

    lines = []
    current_line = ""
    for token in tokens:
        candidate = token + " "
        if len(current_line) + len(candidate) > 72:
            lines.append(current_line.rstrip())
            current_line = candidate
        else:
            current_line += candidate
    if current_line:
        lines.append(current_line.rstrip())

    return "\n".join(lines)[:1024]


def raffle_embed(raffle) -> discord.Embed:
    claimed, verified, pending = stats(raffle["id"])
    available = raffle["max_number"] - claimed

    embed = discord.Embed(
        title=f"🎟️ {raffle['prize']}",
        description=(
            f"**{BRAND_NAME} Raffle #{raffle['id']}**\n\n"
            "Choose an available number below. Your number remains pending "
            "until an administrator approves it."
        ),
        color=discord.Color.gold(),
        timestamp=datetime.fromisoformat(raffle["created_at"]),
    )

    embed.add_field(name="Status", value=raffle["status"].upper(), inline=True)
    embed.add_field(name="Spots", value=str(raffle["max_number"]), inline=True)
    embed.add_field(name="Max Picks", value=str(raffle["max_per_user"]), inline=True)
    embed.add_field(
        name="Raffle Cost per Spot",
        value=f"{CURRENCY_SYMBOL}{raffle['cost_per_spot']:,.2f}",
        inline=True,
    )
    embed.add_field(name="✅ Verified", value=str(verified), inline=True)
    embed.add_field(name="⏳ Pending", value=str(pending), inline=True)
    embed.add_field(name="▫️ Available", value=str(available), inline=True)

    if raffle["required_role_id"]:
        embed.add_field(
            name="Required Role",
            value=f"<@&{raffle['required_role_id']}>",
            inline=False,
        )

    if raffle["rules"]:
        embed.add_field(name="Rules", value=raffle["rules"][:1024], inline=False)

    embed.add_field(
        name="Number Board",
        value=make_number_board(raffle),
        inline=False,
    )

    if raffle["status"] == "drawn" and raffle["winner_user_id"]:
        embed.add_field(
            name="🏆 Winner",
            value=f"<@{raffle['winner_user_id']}> — Number **{raffle['winner_number']}**",
            inline=False,
        )

    embed.set_footer(text="✅ approved • ⏳ awaiting approval • ▫️ available")
    return embed


async def refresh_raffle_message(raffle_id: int, guild_id: int) -> None:
    raffle = get_raffle(raffle_id, guild_id)
    if not raffle or not raffle["message_id"]:
        return

    channel = bot.get_channel(raffle["channel_id"])
    if not isinstance(channel, discord.TextChannel):
        return

    try:
        message = await channel.fetch_message(raffle["message_id"])
        view = RaffleMainView(raffle_id)
        if raffle["status"] != "open":
            for item in view.children:
                item.disabled = True
        await message.edit(embed=raffle_embed(raffle), view=view)
    except (discord.NotFound, discord.Forbidden, discord.HTTPException):
        pass


class NumberEntryModal(discord.ui.Modal, title="Choose a Raffle Number"):
    number = discord.ui.TextInput(
        label="Number",
        placeholder="Enter one available number",
        min_length=1,
        max_length=6,
    )
    note = discord.ui.TextInput(
        label="Optional payment note",
        placeholder="Payment name or confirmation note",
        required=False,
        max_length=200,
    )

    def __init__(self, raffle_id: int):
        super().__init__()
        self.raffle_id = raffle_id

    async def on_submit(self, interaction: discord.Interaction):
        if not interaction.guild_id:
            await interaction.response.send_message("Use this inside a server.", ephemeral=True)
            return

        raffle = get_raffle(self.raffle_id, interaction.guild_id)
        if not raffle or raffle["status"] != "open":
            await interaction.response.send_message("This raffle is not open.", ephemeral=True)
            return

        try:
            selected = int(str(self.number.value).strip())
        except ValueError:
            await interaction.response.send_message("Enter a whole number.", ephemeral=True)
            return

        if not 1 <= selected <= raffle["max_number"]:
            await interaction.response.send_message(
                f"Choose a number from 1 to {raffle['max_number']}.",
                ephemeral=True,
            )
            return

        member = interaction.user
        if raffle["required_role_id"]:
            if not isinstance(member, discord.Member) or not any(
                role.id == raffle["required_role_id"] for role in member.roles
            ):
                await interaction.response.send_message(
                    f"You need <@&{raffle['required_role_id']}> to enter.",
                    ephemeral=True,
                )
                return

        with connect_db() as conn:
            current_count = conn.execute(
                "SELECT COUNT(*) FROM entries WHERE raffle_id = ? AND user_id = ?",
                (self.raffle_id, interaction.user.id),
            ).fetchone()[0]

            if current_count >= raffle["max_per_user"]:
                await interaction.response.send_message(
                    f"You have reached the limit of {raffle['max_per_user']} spot(s).",
                    ephemeral=True,
                )
                return

            try:
                conn.execute(
                    """
                    INSERT INTO entries
                    (raffle_id, user_id, number, status, note, created_at)
                    VALUES (?, ?, ?, 'pending', ?, ?)
                    """,
                    (
                        self.raffle_id,
                        interaction.user.id,
                        selected,
                        str(self.note.value).strip() or None,
                        utc_now(),
                    ),
                )
            except sqlite3.IntegrityError:
                await interaction.response.send_message(
                    "That number is already claimed. Choose another number.",
                    ephemeral=True,
                )
                return

        await interaction.response.send_message(
            f"Number **{selected}** is reserved for you and awaiting administrator approval.",
            ephemeral=True,
        )
        await refresh_raffle_message(self.raffle_id, interaction.guild_id)


class RaffleMainView(discord.ui.View):
    def __init__(self, raffle_id: int):
        super().__init__(timeout=None)
        self.raffle_id = raffle_id

        choose = discord.ui.Button(
            label="Choose Number",
            emoji="🎟️",
            style=discord.ButtonStyle.success,
            custom_id=f"raffle_choose:{raffle_id}",
        )
        choose.callback = self.choose_number
        self.add_item(choose)

        available = discord.ui.Button(
            label="View Available Numbers",
            emoji="🔢",
            style=discord.ButtonStyle.primary,
            custom_id=f"raffle_available:{raffle_id}",
        )
        available.callback = self.show_available
        self.add_item(available)

        rules = discord.ui.Button(
            label="Rules",
            emoji="📝",
            style=discord.ButtonStyle.secondary,
            custom_id=f"raffle_rules:{raffle_id}",
        )
        rules.callback = self.show_rules
        self.add_item(rules)

    async def choose_number(self, interaction: discord.Interaction):
        await interaction.response.send_modal(NumberEntryModal(self.raffle_id))

    async def show_available(self, interaction: discord.Interaction):
        if not interaction.guild_id:
            await interaction.response.send_message("Use this inside a server.", ephemeral=True)
            return
        raffle = get_raffle(self.raffle_id, interaction.guild_id)
        if not raffle:
            await interaction.response.send_message("Raffle not found.", ephemeral=True)
            return
        numbers = available_numbers(self.raffle_id, raffle["max_number"])
        if not numbers:
            text = "No numbers are available."
        else:
            chunks = []
            current = ""
            for number in numbers:
                item = f"{number}, "
                if len(current) + len(item) > 950:
                    chunks.append(current.rstrip(", "))
                    current = item
                else:
                    current += item
            if current:
                chunks.append(current.rstrip(", "))
            text = chunks[0]
            if len(chunks) > 1:
                text += "\n\nMore numbers remain available. Use **Choose Number** and enter your selection."

        embed = discord.Embed(
            title=f"Available Numbers — Raffle #{self.raffle_id}",
            description=text,
            color=discord.Color.blurple(),
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def show_rules(self, interaction: discord.Interaction):
        if not interaction.guild_id:
            await interaction.response.send_message("Use this inside a server.", ephemeral=True)
            return
        raffle = get_raffle(self.raffle_id, interaction.guild_id)
        if not raffle:
            await interaction.response.send_message("Raffle not found.", ephemeral=True)
            return
        rules = raffle["rules"] or "No additional rules were added."
        await interaction.response.send_message(
            embed=discord.Embed(
                title=f"Rules — Raffle #{self.raffle_id}",
                description=rules,
                color=discord.Color.gold(),
            ),
            ephemeral=True,
        )


@raffle_group.command(name="create", description="Create a numbered raffle")
@app_commands.describe(
    prize="Prize being raffled",
    spots="Total numbered spots",
    cost_per_spot="Raffle cost per spot",
    max_picks="Maximum spots each member may claim",
    required_role="Optional role required to enter",
    rules="Optional rules or payment instructions",
)
async def create_raffle(
    interaction: discord.Interaction,
    prize: str,
    spots: app_commands.Range[int, 2, 10000],
    cost_per_spot: app_commands.Range[float, 0, 100000],
    max_picks: app_commands.Range[int, 1, 100] = 1,
    required_role: Optional[discord.Role] = None,
    rules: Optional[str] = None,
):
    if not await require_admin(interaction):
        return

    if not interaction.guild_id or not isinstance(interaction.channel, discord.TextChannel):
        await interaction.response.send_message(
            "Use this command in a server text channel.",
            ephemeral=True,
        )
        return

    await interaction.response.defer(ephemeral=True)

    with connect_db() as conn:
        cursor = conn.execute(
            """
            INSERT INTO raffles
            (guild_id, channel_id, creator_id, prize, max_number,
             max_per_user, cost_per_spot, required_role_id, rules, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                interaction.guild_id,
                interaction.channel.id,
                interaction.user.id,
                prize,
                spots,
                max_picks,
                cost_per_spot,
                required_role.id if required_role else None,
                rules,
                utc_now(),
            ),
        )
        raffle_id = cursor.lastrowid

    raffle = get_raffle(raffle_id, interaction.guild_id)
    message = await interaction.channel.send(
        embed=raffle_embed(raffle),
        view=RaffleMainView(raffle_id),
    )

    with connect_db() as conn:
        conn.execute(
            "UPDATE raffles SET message_id = ? WHERE id = ?",
            (message.id, raffle_id),
        )

    await interaction.followup.send(
        f"Raffle **#{raffle_id}** created: {message.jump_url}",
        ephemeral=True,
    )


@raffle_group.command(name="pending", description="View pending entries")
async def pending_entries(interaction: discord.Interaction, raffle_id: int):
    if not await require_admin(interaction):
        return

    raffle = get_raffle(raffle_id, interaction.guild_id)
    if not raffle:
        await interaction.response.send_message("Raffle not found.", ephemeral=True)
        return

    with connect_db() as conn:
        rows = conn.execute(
            """
            SELECT * FROM entries
            WHERE raffle_id = ? AND status = 'pending'
            ORDER BY number
            """,
            (raffle_id,),
        ).fetchall()

    if not rows:
        text = "There are no pending entries."
    else:
        lines = []
        for row in rows:
            note = f"\n   Note: {row['note']}" if row["note"] else ""
            lines.append(f"⏳ **#{row['number']}** — <@{row['user_id']}>{note}")
        text = "\n".join(lines)[:3900]

    await interaction.response.send_message(
        embed=discord.Embed(
            title=f"Pending Entries — Raffle #{raffle_id}",
            description=text,
            color=discord.Color.orange(),
        ),
        ephemeral=True,
    )


@raffle_group.command(name="approve", description="Approve a pending number")
async def approve_entry(
    interaction: discord.Interaction,
    raffle_id: int,
    number: int,
):
    if not await require_admin(interaction):
        return

    entry = get_entry(raffle_id, number)
    if not entry or entry["status"] != "pending":
        await interaction.response.send_message(
            "That pending number was not found.",
            ephemeral=True,
        )
        return

    with connect_db() as conn:
        conn.execute(
            """
            UPDATE entries
            SET status = 'verified', verified_by = ?, verified_at = ?
            WHERE id = ?
            """,
            (interaction.user.id, utc_now(), entry["id"]),
        )

    await interaction.response.send_message(
        f"Approved number **#{number}** for <@{entry['user_id']}>.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="reject", description="Reject and release a pending number")
async def reject_entry(
    interaction: discord.Interaction,
    raffle_id: int,
    number: int,
):
    if not await require_admin(interaction):
        return

    entry = get_entry(raffle_id, number)
    if not entry:
        await interaction.response.send_message("That number was not found.", ephemeral=True)
        return

    with connect_db() as conn:
        conn.execute("DELETE FROM entries WHERE id = ?", (entry["id"],))

    await interaction.response.send_message(
        f"Rejected and released number **#{number}**.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="assign", description="Assign a number to a member")
async def assign_entry(
    interaction: discord.Interaction,
    raffle_id: int,
    member: discord.Member,
    number: int,
    approved: bool = True,
):
    if not await require_admin(interaction):
        return

    raffle = get_raffle(raffle_id, interaction.guild_id)
    if not raffle or raffle["status"] != "open":
        await interaction.response.send_message("Open raffle not found.", ephemeral=True)
        return

    if not 1 <= number <= raffle["max_number"]:
        await interaction.response.send_message("Number is outside the raffle range.", ephemeral=True)
        return

    with connect_db() as conn:
        current_count = conn.execute(
            "SELECT COUNT(*) FROM entries WHERE raffle_id = ? AND user_id = ?",
            (raffle_id, member.id),
        ).fetchone()[0]

        if current_count >= raffle["max_per_user"]:
            await interaction.response.send_message(
                "That member has reached the maximum number of picks.",
                ephemeral=True,
            )
            return

        try:
            conn.execute(
                """
                INSERT INTO entries
                (raffle_id, user_id, number, status, verified_by, verified_at, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    raffle_id,
                    member.id,
                    number,
                    "verified" if approved else "pending",
                    interaction.user.id if approved else None,
                    utc_now() if approved else None,
                    utc_now(),
                ),
            )
        except sqlite3.IntegrityError:
            await interaction.response.send_message(
                "That number is already claimed.",
                ephemeral=True,
            )
            return

    await interaction.response.send_message(
        f"Assigned number **#{number}** to {member.mention}.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="move", description="Move a claimed spot to another number")
async def move_entry(
    interaction: discord.Interaction,
    raffle_id: int,
    current_number: int,
    new_number: int,
):
    if not await require_admin(interaction):
        return

    raffle = get_raffle(raffle_id, interaction.guild_id)
    if not raffle:
        await interaction.response.send_message("Raffle not found.", ephemeral=True)
        return

    entry = get_entry(raffle_id, current_number)
    if not entry:
        await interaction.response.send_message("Current number was not found.", ephemeral=True)
        return

    if not 1 <= new_number <= raffle["max_number"]:
        await interaction.response.send_message("New number is outside the raffle range.", ephemeral=True)
        return

    if get_entry(raffle_id, new_number):
        await interaction.response.send_message("The new number is already claimed.", ephemeral=True)
        return

    with connect_db() as conn:
        conn.execute(
            "UPDATE entries SET number = ? WHERE id = ?",
            (new_number, entry["id"]),
        )

    await interaction.response.send_message(
        f"Moved <@{entry['user_id']}> from **#{current_number}** to **#{new_number}**.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="remove", description="Remove and release a claimed number")
async def remove_entry(
    interaction: discord.Interaction,
    raffle_id: int,
    number: int,
):
    if not await require_admin(interaction):
        return

    entry = get_entry(raffle_id, number)
    if not entry:
        await interaction.response.send_message("That number was not found.", ephemeral=True)
        return

    with connect_db() as conn:
        conn.execute("DELETE FROM entries WHERE id = ?", (entry["id"],))

    await interaction.response.send_message(
        f"Released number **#{number}**.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="set-cost", description="Change the raffle cost per spot")
async def set_cost(
    interaction: discord.Interaction,
    raffle_id: int,
    cost_per_spot: app_commands.Range[float, 0, 100000],
):
    if not await require_admin(interaction):
        return

    with connect_db() as conn:
        cursor = conn.execute(
            "UPDATE raffles SET cost_per_spot = ? WHERE id = ? AND guild_id = ?",
            (cost_per_spot, raffle_id, interaction.guild_id),
        )

    if cursor.rowcount == 0:
        await interaction.response.send_message("Raffle not found.", ephemeral=True)
        return

    await interaction.response.send_message(
        f"Raffle cost changed to **{CURRENCY_SYMBOL}{cost_per_spot:,.2f} per spot**.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="set-limit", description="Change the maximum picks per member")
async def set_limit(
    interaction: discord.Interaction,
    raffle_id: int,
    max_picks: app_commands.Range[int, 1, 100],
):
    if not await require_admin(interaction):
        return

    with connect_db() as conn:
        cursor = conn.execute(
            "UPDATE raffles SET max_per_user = ? WHERE id = ? AND guild_id = ?",
            (max_picks, raffle_id, interaction.guild_id),
        )

    if cursor.rowcount == 0:
        await interaction.response.send_message("Raffle not found.", ephemeral=True)
        return

    await interaction.response.send_message(
        f"Maximum picks changed to **{max_picks}**.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="lock", description="Lock the raffle to new entries")
async def lock_raffle(interaction: discord.Interaction, raffle_id: int):
    if not await require_admin(interaction):
        return

    with connect_db() as conn:
        cursor = conn.execute(
            """
            UPDATE raffles
            SET status = 'locked'
            WHERE id = ? AND guild_id = ? AND status = 'open'
            """,
            (raffle_id, interaction.guild_id),
        )

    if cursor.rowcount == 0:
        await interaction.response.send_message("Open raffle not found.", ephemeral=True)
        return

    await interaction.response.send_message(f"Raffle #{raffle_id} is locked.", ephemeral=True)
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="unlock", description="Reopen a locked raffle")
async def unlock_raffle(interaction: discord.Interaction, raffle_id: int):
    if not await require_admin(interaction):
        return

    with connect_db() as conn:
        cursor = conn.execute(
            """
            UPDATE raffles
            SET status = 'open'
            WHERE id = ? AND guild_id = ? AND status = 'locked'
            """,
            (raffle_id, interaction.guild_id),
        )

    if cursor.rowcount == 0:
        await interaction.response.send_message("Locked raffle not found.", ephemeral=True)
        return

    await interaction.response.send_message(f"Raffle #{raffle_id} reopened.", ephemeral=True)
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="draw", description="Randomly select a verified winner")
async def draw_winner(
    interaction: discord.Interaction,
    raffle_id: int,
    announce: bool = True,
):
    if not await require_admin(interaction):
        return

    raffle = get_raffle(raffle_id, interaction.guild_id)
    if not raffle or raffle["status"] == "drawn":
        await interaction.response.send_message("Undrawn raffle not found.", ephemeral=True)
        return

    with connect_db() as conn:
        eligible = conn.execute(
            """
            SELECT * FROM entries
            WHERE raffle_id = ? AND status = 'verified'
            """,
            (raffle_id,),
        ).fetchall()

        if not eligible:
            await interaction.response.send_message(
                "There are no verified entries to draw from.",
                ephemeral=True,
            )
            return

        winner = secrets.choice(eligible)
        conn.execute(
            """
            UPDATE raffles
            SET status = 'drawn', winner_user_id = ?, winner_number = ?
            WHERE id = ?
            """,
            (winner["user_id"], winner["number"], raffle_id),
        )

    await interaction.response.send_message(
        f"Winner selected: <@{winner['user_id']}> with number **#{winner['number']}**.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)

    if announce:
        updated = get_raffle(raffle_id, interaction.guild_id)
        channel = bot.get_channel(updated["channel_id"])
        if isinstance(channel, discord.TextChannel):
            await channel.send(
                f"🎉 **Raffle #{raffle_id} Winner!**\n"
                f"Congratulations <@{winner['user_id']}>! Number **#{winner['number']}** "
                f"won **{updated['prize']}**."
            )


@raffle_group.command(name="redraw", description="Select a different verified winner")
async def redraw_winner(interaction: discord.Interaction, raffle_id: int):
    if not await require_admin(interaction):
        return

    raffle = get_raffle(raffle_id, interaction.guild_id)
    if not raffle or raffle["status"] != "drawn":
        await interaction.response.send_message("Drawn raffle not found.", ephemeral=True)
        return

    with connect_db() as conn:
        eligible = conn.execute(
            """
            SELECT * FROM entries
            WHERE raffle_id = ?
              AND status = 'verified'
              AND NOT (user_id = ? AND number = ?)
            """,
            (raffle_id, raffle["winner_user_id"], raffle["winner_number"]),
        ).fetchall()

        if not eligible:
            await interaction.response.send_message(
                "No alternate verified entry is available.",
                ephemeral=True,
            )
            return

        winner = secrets.choice(eligible)
        conn.execute(
            """
            UPDATE raffles
            SET winner_user_id = ?, winner_number = ?
            WHERE id = ?
            """,
            (winner["user_id"], winner["number"], raffle_id),
        )

    await interaction.response.send_message(
        f"New winner: <@{winner['user_id']}> with number **#{winner['number']}**.",
        ephemeral=True,
    )
    await refresh_raffle_message(raffle_id, interaction.guild_id)


@raffle_group.command(name="entries", description="View all raffle entries")
async def list_entries(interaction: discord.Interaction, raffle_id: int):
    if not await require_admin(interaction):
        return

    raffle = get_raffle(raffle_id, interaction.guild_id)
    if not raffle:
        await interaction.response.send_message("Raffle not found.", ephemeral=True)
        return

    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM entries WHERE raffle_id = ? ORDER BY number",
            (raffle_id,),
        ).fetchall()

    if not rows:
        text = "No entries yet."
    else:
        lines = []
        for row in rows:
            icon = "✅" if row["status"] == "verified" else "⏳"
            note = f" — {row['note']}" if row["note"] else ""
            lines.append(f"{icon} **#{row['number']}** — <@{row['user_id']}>{note}")
        text = "\n".join(lines)[:3900]

    await interaction.response.send_message(
        embed=discord.Embed(
            title=f"Entries — Raffle #{raffle_id}",
            description=text,
            color=discord.Color.blurple(),
        ),
        ephemeral=True,
    )


@raffle_group.command(name="export", description="Export raffle entries to CSV")
async def export_entries(interaction: discord.Interaction, raffle_id: int):
    if not await require_admin(interaction):
        return

    raffle = get_raffle(raffle_id, interaction.guild_id)
    if not raffle:
        await interaction.response.send_message("Raffle not found.", ephemeral=True)
        return

    with connect_db() as conn:
        rows = conn.execute(
            "SELECT * FROM entries WHERE raffle_id = ? ORDER BY number",
            (raffle_id,),
        ).fetchall()

    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow(
        [
            "Raffle ID",
            "Prize",
            "Cost Per Spot",
            "Number",
            "Discord User ID",
            "Status",
            "Note",
            "Verified By",
            "Verified At",
        ]
    )

    for row in rows:
        writer.writerow(
            [
                raffle_id,
                raffle["prize"],
                raffle["cost_per_spot"],
                row["number"],
                row["user_id"],
                row["status"],
                row["note"] or "",
                row["verified_by"] or "",
                row["verified_at"] or "",
            ]
        )

    file = discord.File(
        io.BytesIO(output.getvalue().encode("utf-8")),
        filename=f"raffle_{raffle_id}_entries.csv",
    )

    await interaction.response.send_message(file=file, ephemeral=True)


@bot.event
async def setup_hook():
    init_db()
    bot.tree.add_command(raffle_group)

    with connect_db() as conn:
        rows = conn.execute(
            "SELECT id FROM raffles WHERE status = 'open'"
        ).fetchall()

    for row in rows:
        bot.add_view(RaffleMainView(row["id"]))

    if TEST_GUILD_ID:
        guild = discord.Object(id=int(TEST_GUILD_ID))
        bot.tree.copy_global_to(guild=guild)
        await bot.tree.sync(guild=guild)
    else:
        await bot.tree.sync()


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} ({bot.user.id})")


if not TOKEN:
    raise RuntimeError(
        "DISCORD_TOKEN is missing. Copy .env.example to .env and paste your bot token."
    )

bot.run(TOKEN)
