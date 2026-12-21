import asyncio
import os
import traceback
from threading import Thread
from typing import Optional

import discord
from discord import app_commands
from discord.ext import commands
import psycopg2
from psycopg2 import pool
from flask import Flask

# ==========================================
# 1. CONFIGURATION (ENV VARS WITH FALLBACK)
# ==========================================
BOT_TOKEN = os.environ.get(
    "BOT_TOKEN",
    "MTU4NDMxNzMxODMzNzUyNzgyMA.GOSQqz.Oj0VNKtDvQkRnT2XXkoTsJF0DVvJKTXUXeiNFA",
)
DATABASE_URL = os.environ.get(
    "DATABASE_URL",
    "postgresql://postgres.mwumysqgljiobkqywgfk:DevRaagam2805@aws-1-eu-central-1.pooler.supabase.com:5432/postgres",
)

STAFF_ROLE_IDS = {
    1579967619358785800,  # CEO
    1579968149179080745,  # COO
    1579969466626875612,  # Staff
}

# ==========================================
# 2. SERVER CHANNEL & ROLE IDS
# ==========================================
PILOT_REPORTS_CHANNEL_ID = 1580293455572369428

ROLES = {
    "cadet": 1579972026691752027,
    "fo": 1579971849410842624,
    "sfo": 1579971730037018644,
    "captain": 1579971589318115532,
    "scaptain": 1579970360680382635,
    "basic": 1583964462854176858,
    "silver": 1583964163049521232,
    "gold": 1583963901354188900,
    "diamond": 1583963707015176344,
    "a359_cert": 1584131756284583956,
    "a35k_cert": 1584132283277770832,
}

# ==========================================
# 3. FAILSAFE DATABASE LAYER (SUPABASE)
# ==========================================
db_pool: Optional[pool.ThreadedConnectionPool] = None


def init_db_pool():
    global db_pool
    db_pool = pool.ThreadedConnectionPool(
        minconn=1,
        maxconn=5,
        dsn=DATABASE_URL,
        connect_timeout=8,
        sslmode="require",
    )


def _run_db_sync(fn):
    """Runs a database function with automatic reconnect/pool recovery."""
    global db_pool
    if db_pool is None:
        init_db_pool()

    conn = None
    try:
        conn = db_pool.getconn()
        if conn.closed:
            db_pool.putconn(conn, close=True)
            conn = db_pool.getconn()
        result = fn(conn)
        conn.commit()
        return result
    except Exception:
        if conn and not conn.closed:
            try:
                conn.rollback()
            except Exception:
                pass
        # Reset pool on connection-level failure and retry once
        try:
            if db_pool:
                db_pool.closeall()
            init_db_pool()
            conn = db_pool.getconn()
            result = fn(conn)
            conn.commit()
            return result
        except Exception as retry_err:
            print(f"[DB ERROR] {retry_err}")
            raise
    finally:
        if conn and db_pool:
            try:
                db_pool.putconn(conn)
            except Exception:
                pass


async def db_call(fn):
    """Executes blocking psycopg2 work off the Discord event loop."""
    return await asyncio.to_thread(_run_db_sync, fn)


def ensure_schema():
    def _create(conn):
        with conn.cursor() as c:
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS pilots (
                    user_id BIGINT PRIMARY KEY,
                    minutes INTEGER DEFAULT 0,
                    flights INTEGER DEFAULT 0,
                    sp INTEGER DEFAULT 500,
                    boosters INTEGER DEFAULT 0,
                    booster_active INTEGER DEFAULT 0
                )
                """
            )
            c.execute(
                """
                CREATE TABLE IF NOT EXISTS pending_pireps (
                    message_id BIGINT PRIMARY KEY,
                    pilot_id BIGINT NOT NULL,
                    hours DOUBLE PRECISION NOT NULL,
                    aircraft TEXT NOT NULL,
                    flight_num TEXT NOT NULL,
                    route TEXT NOT NULL,
                    status TEXT DEFAULT 'pending'
                )
                """
            )

    _run_db_sync(_create)


def _get_or_create_pilot_sync(conn, user_id: int):
    with conn.cursor() as c:
        c.execute("SELECT * FROM pilots WHERE user_id = %s", (user_id,))
        row = c.fetchone()
        if not row:
            c.execute(
                """
                INSERT INTO pilots (user_id)
                VALUES (%s)
                ON CONFLICT (user_id) DO NOTHING
                """,
                (user_id,),
            )
            c.execute("SELECT * FROM pilots WHERE user_id = %s", (user_id,))
            row = c.fetchone()
        return row


async def get_pilot(user_id: int):
    return await db_call(lambda conn: _get_or_create_pilot_sync(conn, user_id))


try:
    ensure_schema()
except Exception as e:
    print(f"[STARTUP DB WARNING] Could not initialize schema immediately: {e}")

# ==========================================
# 4. BOT INITIALIZATION & AUTO-ROLES
# ==========================================
intents = discord.Intents.default()
intents.members = True
intents.message_content = True


class MalabarBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        self.add_view(PIREPApprovalView())


bot = MalabarBot()


async def safe_reply(interaction: discord.Interaction, content: Optional[str] = None, *, embed: Optional[discord.Embed] = None, view: Optional[discord.ui.View] = None, ephemeral: bool = False):
    """Replies safely whether or not the interaction was already deferred/responded."""
    kwargs = {}
    if content is not None:
        kwargs["content"] = content
    if embed is not None:
        kwargs["embed"] = embed
    if view is not None:
        kwargs["view"] = view

    if interaction.response.is_done():
        return await interaction.followup.send(ephemeral=ephemeral, **kwargs)
    return await interaction.response.send_message(ephemeral=ephemeral, **kwargs)


@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.MissingPermissions):
        msg = "You don't have permission to use this command."
    elif isinstance(error, app_commands.CommandInvokeError) and isinstance(error.original, discord.Forbidden):
        msg = "I don't have permission to manage roles or send messages here. Check my bot role position and permissions."
    else:
        msg = f"Something went wrong while running that command (`{type(error).__name__}`). Please try again."
        print(f"[APP CMD ERROR] {interaction.command}: {error}")
        traceback.print_exc()

    try:
        await safe_reply(interaction, msg, ephemeral=True)
    except Exception as reply_err:
        print(f"[ERROR HANDLER FAILED] {reply_err}")


@bot.command()
@commands.is_owner()
async def sync(ctx):
    await bot.tree.sync()
    await ctx.send("Slash commands synced!")


@bot.event
async def on_ready():
    print(f"Online as {bot.user}")


@bot.event
async def on_member_join(member: discord.Member):
    try:
        await get_pilot(member.id)
        cadet_role = member.guild.get_role(ROLES["cadet"])
        basic_role = member.guild.get_role(ROLES["basic"])
        roles_to_add = [r for r in (cadet_role, basic_role) if r and r not in member.roles]
        if roles_to_add:
            await member.add_roles(*roles_to_add, reason="Default Malabar Air cadet/basic roles")
    except Exception as e:
        print(f"[ON_MEMBER_JOIN ERROR] {e}")


async def check_upgrades(member: discord.Member, total_mins: int):
    guild = member.guild
    current_ids = {r.id for r in member.roles}
    upgrades = []

    # Highest-to-lowest rank ladder
    rank_tiers = [
        (6000, "scaptain", "Senior Captain (100+ hrs)"),
        (3000, "captain", "Captain (50+ hrs)"),
        (1500, "sfo", "Senior First Officer (25+ hrs)"),
        (600, "fo", "First Officer (10+ hrs)"),
    ]
    all_rank_ids = [ROLES["cadet"], ROLES["fo"], ROLES["sfo"], ROLES["captain"], ROLES["scaptain"]]

    target_rank_key = None
    target_rank_title = None
    for req_mins, key, title in rank_tiers:
        if total_mins >= req_mins:
            target_rank_key = key
            target_rank_title = title
            break

    if target_rank_key:
        target_role = guild.get_role(ROLES[target_rank_key])
        if target_role and target_role.id not in current_ids:
            await member.add_roles(target_role, reason="Career flight hours rank promotion")
            upgrades.append(f"Promoted to **{target_rank_title}**!")
        lower_roles = [
            guild.get_role(rid)
            for rid in all_rank_ids
            if rid != ROLES[target_rank_key] and rid in current_ids and guild.get_role(rid)
        ]
        if lower_roles:
            await member.remove_roles(*lower_roles, reason="Replacing lower rank roles on promotion")

    # Highest-to-lowest club ladder
    club_tiers = [
        (4800, "diamond", "Malabar Diamond (80+ hrs)"),
        (2400, "gold", "Malabar Gold (40+ hrs)"),
        (900, "silver", "Malabar Silver (15+ hrs)"),
    ]
    all_club_ids = [ROLES["basic"], ROLES["silver"], ROLES["gold"], ROLES["diamond"]]

    target_club_key = None
    target_club_title = None
    for req_mins, key, title in club_tiers:
        if total_mins >= req_mins:
            target_club_key = key
            target_club_title = title
            break

    if target_club_key:
        target_club_role = guild.get_role(ROLES[target_club_key])
        if target_club_role and target_club_role.id not in current_ids:
            await member.add_roles(target_club_role, reason="Career flight hours club upgrade")
            upgrades.append(f"Upgraded to **{target_club_title}**!")
        lower_club_roles = [
            guild.get_role(rid)
            for rid in all_club_ids
            if rid != ROLES[target_club_key] and rid in current_ids and guild.get_role(rid)
        ]
        if lower_club_roles:
            await member.remove_roles(*lower_club_roles, reason="Replacing lower club roles on upgrade")

    return upgrades

# ==========================================
# 5. PERSISTENT STAFF APPROVAL BUTTONS
# ==========================================
class PIREPApprovalView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)

    def is_staff(self, interaction: discord.Interaction) -> bool:
        if not isinstance(interaction.user, discord.Member):
            return False
        if interaction.user.guild_permissions.administrator:
            return True
        return any(r.id in STAFF_ROLE_IDS for r in interaction.user.roles)

    async def _claim_pirep(self, message_id: int) -> Optional[tuple]:
        """Atomically marks a pending PIREP as processing so double-clicks cannot double-pay."""
        def _txn(conn):
            with conn.cursor() as c:
                c.execute(
                    """
                    UPDATE pending_pireps
                    SET status = 'processing'
                    WHERE message_id = %s AND status = 'pending'
                    RETURNING pilot_id, hours, aircraft, flight_num, route
                    """,
                    (message_id,),
                )
                return c.fetchone()

        return await db_call(_txn)

    async def _release_pirep(self, message_id: int):
        def _txn(conn):
            with conn.cursor() as c:
                c.execute(
                    "UPDATE pending_pireps SET status = 'pending' WHERE message_id = %s AND status = 'processing'",
                    (message_id,),
                )

        await db_call(_txn)

    async def _finalize_pirep(self, message_id: int, status: str):
        def _txn(conn):
            with conn.cursor() as c:
                c.execute(
                    "UPDATE pending_pireps SET status = %s WHERE message_id = %s",
                    (status, message_id),
                )

        await db_call(_txn)

    @discord.ui.button(label="Approve PIREP", style=discord.ButtonStyle.success, custom_id="malabar:approve_pirep")
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.is_staff(interaction):
            return await safe_reply(interaction, "Only Flight Dispatch / Staff can approve PIREPs.", ephemeral=True)

        await interaction.response.defer()

        claimed = await self._claim_pirep(interaction.message.id)
        if not claimed:
            return await interaction.followup.send("This PIREP has already been processed or is currently being reviewed.", ephemeral=True)

        pilot_id, hours, aircraft, flight_num, route = claimed

        try:
            member = interaction.guild.get_member(pilot_id) if interaction.guild else None
            if member is None and interaction.guild:
                try:
                    member = await interaction.guild.fetch_member(pilot_id)
                except discord.NotFound:
                    member = None

            if member is None:
                await self._release_pirep(interaction.message.id)
                return await interaction.followup.send("Could not find that pilot in the server.", ephemeral=True)

            role_ids = {r.id for r in member.roles}
            _, cur_mins, cur_flights, cur_sp, _, booster_active = await get_pilot(member.id)

            added_mins = int(round(hours * 60))
            new_mins = cur_mins + added_mins
            new_flights = cur_flights + 1

            if ROLES["diamond"] in role_ids:
                rate, tier_name = 1000, "Malabar Diamond (2.0x)"
            elif ROLES["gold"] in role_ids:
                rate, tier_name = 750, "Malabar Gold (1.5x)"
            elif ROLES["silver"] in role_ids:
                rate, tier_name = 600, "Malabar Silver (1.2x)"
            else:
                rate, tier_name = 500, "Malabar Basic (1.0x)"

            earned_sp = int(round(hours * rate))
            booster_note = ""
            next_booster_active = booster_active
            if booster_active == 1:
                earned_sp *= 2
                next_booster_active = 0
                booster_note = " | 2x Booster Applied!"

            new_sp = cur_sp + earned_sp

            def _update_pilot(conn):
                with conn.cursor() as c:
                    c.execute(
                        """
                        UPDATE pilots
                        SET minutes = %s, flights = %s, sp = %s, booster_active = %s
                        WHERE user_id = %s
                        """,
                        (new_mins, new_flights, new_sp, next_booster_active, member.id),
                    )

            await db_call(_update_pilot)
            await self._finalize_pirep(interaction.message.id, "approved")

            upgrades = await check_upgrades(member, new_mins)
            upgrade_text = "\n" + "\n".join(upgrades) if upgrades else ""

            embed = interaction.message.embeds[0].copy() if interaction.message.embeds else discord.Embed()
            embed.color = discord.Color.green()
            embed.title = f"PIREP APPROVED — {flight_num} ({route})"
            embed.add_field(name="SkyPoints Paid", value=f"+{earned_sp:,} SP ({tier_name}){booster_note}", inline=False)
            embed.add_field(
                name="Updated Career Total",
                value=f"{new_mins:,} mins ({new_mins/60:.1f} hrs) | {new_flights} flights",
                inline=True,
            )
            embed.set_footer(text=f"Approved by {interaction.user.display_name}")

            for child in self.children:
                child.disabled = True

            await interaction.message.edit(content=f"{member.mention}{upgrade_text}", embed=embed, view=self)
        except Exception as e:
            await self._release_pirep(interaction.message.id)
            print(f"[APPROVE ERROR] {e}")
            traceback.print_exc()
            await interaction.followup.send("Failed to approve PIREP due to an internal error.", ephemeral=True)

    @discord.ui.button(label="Deny PIREP", style=discord.ButtonStyle.danger, custom_id="malabar:deny_pirep")
    async def deny_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.is_staff(interaction):
            return await safe_reply(interaction, "Only Flight Dispatch / Staff can deny PIREPs.", ephemeral=True)

        await interaction.response.defer()

        claimed = await self._claim_pirep(interaction.message.id)
        if not claimed:
            return await interaction.followup.send("This PIREP has already been processed or is currently being reviewed.", ephemeral=True)

        pilot_id, _, _, flight_num, route = claimed

        try:
            await self._finalize_pirep(interaction.message.id, "denied")

            embed = interaction.message.embeds[0].copy() if interaction.message.embeds else discord.Embed()
            embed.color = discord.Color.red()
            embed.title = f"PIREP DENIED — {flight_num} ({route})"
            embed.set_footer(text=f"Denied by {interaction.user.display_name}")

            for child in self.children:
                child.disabled = True

            await interaction.message.edit(content=f"<@{pilot_id}> Your PIREP was denied by Flight Dispatch.", embed=embed, view=self)
        except Exception as e:
            await self._release_pirep(interaction.message.id)
            print(f"[DENY ERROR] {e}")
            traceback.print_exc()
            await interaction.followup.send("Failed to deny PIREP due to an internal error.", ephemeral=True)

# ==========================================
# 6. FLIGHT LOGGING COMMAND
# ==========================================
@bot.tree.command(name="log-flight", description="Submit a GeoFS PIREP")
@app_commands.describe(
    flight_number="Flight Number (e.g. MLR102)",
    route="Route (ICAO) (e.g. VOHS - OMDB)",
    aircraft_type="Aircraft type (ICAO)",
    tail="Tail (e.g. VT-MLA)",
    geofs_callsign="GeoFS Callsign Used",
    pilot="Pilot",
    hours="Flight Time in Hours (e.g. 1.5, 4.0)",
    screenshot="Screenshot (optional)",
)
@app_commands.choices(
    aircraft_type=[
        app_commands.Choice(name="A339 — Airbus A330-900neo", value="A339"),
        app_commands.Choice(name="A359 — Airbus A350-900", value="A359"),
        app_commands.Choice(name="A35K — Airbus A350-1000", value="A35K"),
    ]
)
async def log_flight(
    interaction: discord.Interaction,
    flight_number: str,
    route: str,
    aircraft_type: str,
    tail: str,
    geofs_callsign: str,
    pilot: discord.Member,
    hours: float,
    screenshot: Optional[discord.Attachment] = None,
):
    await interaction.response.defer(ephemeral=True)

    if interaction.channel_id != PILOT_REPORTS_CHANNEL_ID:
        return await interaction.followup.send(
            f"Please submit PIREPs in <#{PILOT_REPORTS_CHANNEL_ID}>.", ephemeral=True
        )

    if hours < 0.5 or hours > 24.0:
        return await interaction.followup.send("Enter a valid flight duration (0.5 to 24.0 hrs).", ephemeral=True)

    role_ids = {r.id for r in pilot.roles}

    if aircraft_type == "A359" and ROLES["a359_cert"] not in role_ids:
        return await interaction.followup.send(f"{pilot.mention} needs the **A350-900 Type Rating** from /store.", ephemeral=True)
    if aircraft_type == "A35K" and ROLES["a35k_cert"] not in role_ids:
        return await interaction.followup.send(f"{pilot.mention} needs the **A350-1000 Type Rating** from /store.", ephemeral=True)

    has_captain = any(r in role_ids for r in (ROLES["captain"], ROLES["scaptain"]))
    has_sfo = has_captain or (ROLES["sfo"] in role_ids)
    has_fo = has_sfo or (ROLES["fo"] in role_ids)

    if hours >= 15.5 and not has_captain:
        return await interaction.followup.send("Flights **15.5h+** require **Captain** or higher.", ephemeral=True)
    if hours >= 9.0 and not has_sfo:
        return await interaction.followup.send("Flights **9.0h+** require **Senior First Officer** or higher.", ephemeral=True)
    if hours >= 7.5 and not has_fo:
        return await interaction.followup.send("Flights **7.5h+** require **First Officer** or higher.", ephemeral=True)

    await get_pilot(pilot.id)

    f_num = flight_number.strip().upper()
    rt = route.strip().upper()

    embed = discord.Embed(title=f"PENDING PIREP — {f_num} ({rt})", color=discord.Color.orange())
    embed.add_field(name="Pilot", value=pilot.mention, inline=True)
    embed.add_field(name="Flight Number", value=f_num, inline=True)
    embed.add_field(name="Route (ICAO)", value=rt, inline=True)
    embed.add_field(name="Aircraft type (ICAO)", value=aircraft_type, inline=True)
    embed.add_field(name="Tail", value=tail.strip().upper(), inline=True)
    embed.add_field(name="GeoFS Callsign Used", value=geofs_callsign.strip(), inline=True)
    embed.add_field(name="Flight Time", value=f"{hours} hrs ({int(round(hours * 60))} mins)", inline=True)

    if screenshot:
        embed.set_image(url=screenshot.url)

    embed.set_footer(text=f"Submitted by {interaction.user.display_name} | Awaiting Flight Dispatch approval...")

    view = PIREPApprovalView()
    sent_msg = await interaction.channel.send(embed=embed, view=view)

    def _insert_pending(conn):
        with conn.cursor() as c:
            c.execute(
                """
                INSERT INTO pending_pireps (message_id, pilot_id, hours, aircraft, flight_num, route, status)
                VALUES (%s, %s, %s, %s, %s, %s, 'pending')
                ON CONFLICT (message_id) DO NOTHING
                """,
                (sent_msg.id, pilot.id, hours, aircraft_type, f_num, rt),
            )

    await db_call(_insert_pending)
    await interaction.followup.send("PIREP submitted for Flight Dispatch review!", ephemeral=True)

# ==========================================
# 7. ECONOMY, STORE & ADMIN COMMANDS
# ==========================================
@bot.tree.command(name="leaderboard", description="View the top 10 Malabar Air pilots by flight hours")
async def leaderboard(interaction: discord.Interaction):
    await interaction.response.defer()

    def _fetch_top(conn):
        with conn.cursor() as c:
            c.execute("SELECT user_id, minutes, flights, sp FROM pilots ORDER BY minutes DESC LIMIT 10")
            return c.fetchall()

    rows = await db_call(_fetch_top)

    embed = discord.Embed(title="Malabar Air — Top Pilots Leaderboard", color=discord.Color.gold())
    if not rows:
        embed.description = "No flights logged yet!"
    else:
        lines = [
            f"**#{idx}** <@{uid}> — **{mins/60:.1f} hrs** ({flts} flights | {sp:,} SP)"
            for idx, (uid, mins, flts, sp) in enumerate(rows, start=1)
        ]
        embed.description = "\n".join(lines)
    await interaction.followup.send(embed=embed)


@bot.tree.command(name="balance", description="Check your career flight logbook and SkyPoints (SP)")
async def balance(interaction: discord.Interaction):
    await interaction.response.defer()
    _, mins, flts, sp, boosters, booster_active = await get_pilot(interaction.user.id)
    embed = discord.Embed(title=f"{interaction.user.display_name} — Pilot Logbook", color=discord.Color.blue())
    embed.add_field(name="Career Flight Time", value=f"{mins:,} mins (**{mins/60:.1f} hrs**)", inline=True)
    embed.add_field(name="Verified Flights", value=str(flts), inline=True)
    embed.add_field(name="SkyPoints Balance", value=f"**{sp:,} SP**", inline=True)
    embed.add_field(name="2x Boosters", value=f"{boosters} owned ({'Active!' if booster_active else 'Inactive'})", inline=False)
    await interaction.followup.send(embed=embed)


@bot.tree.command(name="store", description="View the Malabar Air SkyPoints Store")
async def store(interaction: discord.Interaction):
    embed = discord.Embed(title="Malabar Air — SkyPoints (SP) Store", color=discord.Color.teal())
    embed.add_field(name="1. A350-900 Type Rating — 3,500 SP", value="Requires @First Officer. Use /buy", inline=False)
    embed.add_field(name="2. A350-1000 Type Rating — 10,000 SP", value="Requires @Captain. Use /buy", inline=False)
    embed.add_field(name="3. 2x SkyPoints Booster — 2,000 SP", value="Requires @Malabar Silver. Doubles SP on your next flight! Use /buy", inline=False)
    await interaction.response.send_message(embed=embed)


@bot.tree.command(name="buy", description="Purchase an item from the SkyPoints Store")
@app_commands.choices(
    item=[
        app_commands.Choice(name="A350-900 Type Rating (3,500 SP)", value="a359"),
        app_commands.Choice(name="A350-1000 Type Rating (10,000 SP)", value="a35k"),
        app_commands.Choice(name="2x SkyPoints Booster (2,000 SP)", value="booster"),
    ]
)
async def buy(interaction: discord.Interaction, item: str):
    await interaction.response.defer()
    member = interaction.user
    if not isinstance(member, discord.Member) or not interaction.guild:
        return await interaction.followup.send("This command can only be used inside the server.")

    role_ids = {r.id for r in member.roles}
    await get_pilot(member.id)

    if item == "a359":
        if ROLES["a359_cert"] in role_ids:
            return await interaction.followup.send("You already have the **A350-900 Type Rating**.")
        if not any(r in role_ids for r in (ROLES["fo"], ROLES["sfo"], ROLES["captain"], ROLES["scaptain"])):
            return await interaction.followup.send("Requires **First Officer** rank or higher.")

        def _buy_a359(conn):
            with conn.cursor() as c:
                c.execute(
                    "UPDATE pilots SET sp = sp - 3500 WHERE user_id = %s AND sp >= 3500 RETURNING sp",
                    (member.id,),
                )
                return c.fetchone()

        updated = await db_call(_buy_a359)
        if not updated:
            return await interaction.followup.send("You need **3,500 SP**.")

        role = interaction.guild.get_role(ROLES["a359_cert"])
        if role:
            await member.add_roles(role, reason="Purchased A350-900 Type Rating")
        await interaction.followup.send("Purchased **A350-900 Type Rating**! You are now certified on the A350-900.")

    elif item == "a35k":
        if ROLES["a35k_cert"] in role_ids:
            return await interaction.followup.send("You already have the **A350-1000 Type Rating**.")
        if not any(r in role_ids for r in (ROLES["captain"], ROLES["scaptain"])):
            return await interaction.followup.send("Requires **Captain** rank or higher.")

        def _buy_a35k(conn):
            with conn.cursor() as c:
                c.execute(
                    "UPDATE pilots SET sp = sp - 10000 WHERE user_id = %s AND sp >= 10000 RETURNING sp",
                    (member.id,),
                )
                return c.fetchone()

        updated = await db_call(_buy_a35k)
        if not updated:
            return await interaction.followup.send("You need **10,000 SP**.")

        role = interaction.guild.get_role(ROLES["a35k_cert"])
        if role:
            await member.add_roles(role, reason="Purchased A350-1000 Type Rating")
        await interaction.followup.send("Purchased **A350-1000 Type Rating**! You are now certified on the flagship A350-1000.")

    elif item == "booster":
        if not any(r in role_ids for r in (ROLES["silver"], ROLES["gold"], ROLES["diamond"])):
            return await interaction.followup.send("Requires **Malabar Silver** or higher.")

        def _buy_booster(conn):
            with conn.cursor() as c:
                c.execute(
                    """
                    UPDATE pilots
                    SET sp = sp - 2000, boosters = boosters + 1
                    WHERE user_id = %s AND sp >= 2000
                    RETURNING boosters
                    """,
                    (member.id,),
                )
                return c.fetchone()

        updated = await db_call(_buy_booster)
        if not updated:
            return await interaction.followup.send("You need **2,000 SP**.")

        await interaction.followup.send("Purchased **2x SkyPoints Booster**! Run /activate-booster before submitting your next PIREP.")


@bot.tree.command(name="activate-booster", description="Activate a 2x SkyPoints Booster for your next flight")
async def activate_booster(interaction: discord.Interaction):
    await interaction.response.defer()
    _, _, _, _, boosters, booster_active = await get_pilot(interaction.user.id)
    if booster_active == 1:
        return await interaction.followup.send("You already have a 2x Booster active!")
    if boosters < 1:
        return await interaction.followup.send("You don't have any boosters! Buy one in /store.")

    def _activate(conn):
        with conn.cursor() as c:
            c.execute(
                """
                UPDATE pilots
                SET boosters = boosters - 1, booster_active = 1
                WHERE user_id = %s AND boosters >= 1 AND booster_active = 0
                RETURNING booster_active
                """,
                (interaction.user.id,),
            )
            return c.fetchone()

    res = await db_call(_activate)
    if not res:
        return await interaction.followup.send("Could not activate booster—check your booster balance.")
    await interaction.followup.send("**2x SkyPoints Booster activated!** Your next approved PIREP will pay **double SkyPoints**.")


@bot.tree.command(name="admin-set", description="[Staff] Set a pilot's minutes, flights, or SkyPoints")
@app_commands.checks.has_permissions(administrator=True)
async def admin_set(interaction: discord.Interaction, pilot: discord.Member, minutes: int, flights: int, sp: int):
    await interaction.response.defer()
    await get_pilot(pilot.id)

    def _set_stats(conn):
        with conn.cursor() as c:
            c.execute(
                "UPDATE pilots SET minutes = %s, flights = %s, sp = %s WHERE user_id = %s",
                (minutes, flights, sp, pilot.id),
            )

    await db_call(_set_stats)
    await check_upgrades(pilot, minutes)
    await interaction.followup.send(f"Updated {pilot.mention} to **{minutes:,} mins**, **{flights} flights**, and **{sp:,} SP**.")

# ==========================================
# 8. RENDER WEB SERVER & STARTUP
# ==========================================
app = Flask(__name__)


@app.route("/")
def home():
    return "Malabar Air Bot is Online!"


def run_bot():
    bot.run(BOT_TOKEN)


if __name__ == "__main__":
    Thread(target=run_bot, daemon=True).start()
    port = int(os.environ.get("PORT", 10000))
    app.run(host="0.0.0.0", port=port)
