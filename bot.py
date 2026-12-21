import os
import psycopg2
from threading import Thread
from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands
from flask import Flask

# ==========================================
# 1. CONFIGURATION (PASTE TOKEN & DB URL)
# ==========================================
BOT_TOKEN = "MTU4NDMxNzMxODMzNzUyNzgyMA.GOSQqz.Oj0VNKtDvQkRnT2XXkoTsJF0DVvJKTXUXeiNFA"
DATABASE_URL = "postgresql://postgres.mwumysqgljiobkqywgfk:DevRaagam2805@aws-1-eu-central-1.pooler.supabase.com:5432/postgres"

STAFF_ROLE_IDS = [
    1579967619358785800,  # CEO
    1579968149179080745,  # COO
    1579969466626875612,  # Staff
]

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
# 3. DATABASE SETUP (SUPABASE POSTGRESQL)
# ==========================================
def get_conn():
    return psycopg2.connect(DATABASE_URL, connect_timeout=10, sslmode="require")



with get_conn() as conn:
    with conn.cursor() as c:
        c.execute("""
            CREATE TABLE IF NOT EXISTS pilots (
                user_id BIGINT PRIMARY KEY,
                minutes INTEGER DEFAULT 0,
                flights INTEGER DEFAULT 0,
                sp INTEGER DEFAULT 500,
                boosters INTEGER DEFAULT 0,
                booster_active INTEGER DEFAULT 0
            )
        """)
    conn.commit()

def get_pilot(user_id: int):
    with get_conn() as conn:
        with conn.cursor() as c:
            c.execute("SELECT * FROM pilots WHERE user_id = %s", (user_id,))
            row = c.fetchone()
            if not row:
                c.execute("INSERT INTO pilots (user_id) VALUES (%s)", (user_id,))
                conn.commit()
                return (user_id, 0, 0, 500, 0, 0)
            return row
# ==========================================
# 4. BOT INITIALIZATION & AUTO-ROLES
# ==========================================
intents = discord.Intents.default()
intents.members = True
intents.message_content = True

class MalabarBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)

bot = MalabarBot()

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
    get_pilot(member.id)
    cadet_role = member.guild.get_role(ROLES["cadet"])
    basic_role = member.guild.get_role(ROLES["basic"])
    roles_to_add = [r for r in (cadet_role, basic_role) if r]
    if roles_to_add:
        await member.add_roles(*roles_to_add)

async def check_upgrades(member: discord.Member, total_mins: int):
    guild = member.guild
    user_role_ids = [r.id for r in member.roles]
    upgrades = []

    rank_ladder = [
        (6000, ROLES["scaptain"], ROLES["captain"], "Senior Captain (100+ hrs)"),
        (3000, ROLES["captain"], ROLES["sfo"], "Captain (50+ hrs)"),
        (1500, ROLES["sfo"], ROLES["fo"], "Senior First Officer (25+ hrs)"),
        (600, ROLES["fo"], ROLES["cadet"], "First Officer (10+ hrs)"),
    ]
    for req_mins, add_id, rem_id, title in rank_ladder:
        if total_mins >= req_mins and add_id not in user_role_ids:
            add_r = guild.get_role(add_id)
            rem_r = guild.get_role(rem_id)
            if add_r:
                await member.add_roles(add_r)
            if rem_r and rem_id in user_role_ids:
                await member.remove_roles(rem_r)
            upgrades.append(f"Promoted to **{title}**!")
            break

    club_ladder = [
        (4800, ROLES["diamond"], ROLES["gold"], "Malabar Diamond (80+ hrs)"),
        (2400, ROLES["gold"], ROLES["silver"], "Malabar Gold (40+ hrs)"),
        (900, ROLES["silver"], ROLES["basic"], "Malabar Silver (15+ hrs)"),
    ]
    for req_mins, add_id, rem_id, title in club_ladder:
        if total_mins >= req_mins and add_id not in user_role_ids:
            add_r = guild.get_role(add_id)
            rem_r = guild.get_role(rem_id)
            if add_r:
                await member.add_roles(add_r)
            if rem_r and rem_id in user_role_ids:
                await member.remove_roles(rem_r)
            upgrades.append(f"Upgraded to **{title}**!")
            break

    return upgrades

# ==========================================
# 5. STAFF APPROVAL BUTTONS
# ==========================================
class PIREPApprovalView(discord.ui.View):
    def __init__(self, pilot: discord.Member, hours: float, aircraft: str, flight_num: str, route: str):
        super().__init__(timeout=None)
        self.pilot = pilot
        self.hours = hours
        self.aircraft = aircraft
        self.flight_num = flight_num
        self.route = route

    def is_staff(self, interaction: discord.Interaction) -> bool:
        if interaction.user.guild_permissions.administrator:
            return True
        return any(r.id in STAFF_ROLE_IDS for r in interaction.user.roles)

    @discord.ui.button(label="Approve PIREP", style=discord.ButtonStyle.success)
    async def approve_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.is_staff(interaction):
            return await interaction.response.send_message("Only Flight Dispatch / Staff can approve PIREPs.", ephemeral=True)

        member = self.pilot
        role_ids = [r.id for r in member.roles]
        _, cur_mins, cur_flights, cur_sp, boosters, booster_active = get_pilot(member.id)

        added_mins = int(round(self.hours * 60))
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

        earned_sp = int(round(self.hours * rate))

        booster_note = ""
        if booster_active == 1:
            earned_sp *= 2
            booster_active = 0
            booster_note = " | 2x Booster Applied!"

        new_sp = cur_sp + earned_sp

        with get_conn() as conn:
            with conn.cursor() as c:
                c.execute(
                    "UPDATE pilots SET minutes = %s, flights = %s, sp = %s, booster_active = %s WHERE user_id = %s",
                    (new_mins, new_flights, new_sp, booster_active, member.id)
                )
            conn.commit()

        upgrades = await check_upgrades(member, new_mins)
        upgrade_text = "\n" + "\n".join(upgrades) if upgrades else ""

        embed = interaction.message.embeds[0]
        embed.color = discord.Color.green()
        embed.title = f"PIREP APPROVED — {self.flight_num} ({self.route})"
        embed.add_field(name="SkyPoints Paid", value=f"+{earned_sp:,} SP ({tier_name}){booster_note}", inline=False)
        embed.add_field(name="Updated Career Total", value=f"{new_mins:,} mins ({new_mins/60:.1f} hrs) | {new_flights} flights", inline=True)
        embed.set_footer(text=f"Approved by {interaction.user.display_name}")

        for child in self.children:
            child.disabled = True

        await interaction.response.edit_message(content=f"{member.mention}{upgrade_text}", embed=embed, view=self)

    @discord.ui.button(label="Deny PIREP", style=discord.ButtonStyle.danger)
    async def deny_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not self.is_staff(interaction):
            return await interaction.response.send_message("Only Flight Dispatch / Staff can deny PIREPs.", ephemeral=True)

        embed = interaction.message.embeds[0]
        embed.color = discord.Color.red()
        embed.title = f"PIREP DENIED — {self.flight_num} ({self.route})"
        embed.set_footer(text=f"Denied by {interaction.user.display_name}")

        for child in self.children:
            child.disabled = True

        await interaction.response.edit_message(content=f"{self.pilot.mention} Your PIREP was denied by Flight Dispatch.", embed=embed, view=self)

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
    screenshot="Screenshot (optional)"
)
@app_commands.choices(aircraft_type=[
    app_commands.Choice(name="A339 — Airbus A330-900neo", value="A339"),
    app_commands.Choice(name="A359 — Airbus A350-900", value="A359"),
    app_commands.Choice(name="A35K — Airbus A350-1000", value="A35K"),
])
async def log_flight(
    interaction: discord.Interaction,
    flight_number: str,
    route: str,
    aircraft_type: str,
    tail: str,
    geofs_callsign: str,
    pilot: discord.Member,
    hours: float,
    screenshot: Optional[discord.Attachment] = None
):
    if interaction.channel_id != PILOT_REPORTS_CHANNEL_ID:
        return await interaction.response.send_message(
            f"Please submit PIREPs in <#{PILOT_REPORTS_CHANNEL_ID}>.", ephemeral=True
        )

    if hours <= 0 or hours > 24:
        return await interaction.response.send_message("Enter a valid flight duration (0.5 to 24.0 hrs).", ephemeral=True)

    role_ids = [r.id for r in pilot.roles]

    if aircraft_type == "A359" and ROLES["a359_cert"] not in role_ids:
        return await interaction.response.send_message(f"{pilot.mention} needs the **A350-900 Type Rating** from /store.", ephemeral=True)
    if aircraft_type == "A35K" and ROLES["a35k_cert"] not in role_ids:
        return await interaction.response.send_message(f"{pilot.mention} needs the **A350-1000 Type Rating** from /store.", ephemeral=True)

    if hours >= 15.5 and ROLES["captain"] not in role_ids and ROLES["scaptain"] not in role_ids:
        return await interaction.response.send_message("Flights **15.5h+** require **Captain** or higher.", ephemeral=True)
    elif hours >= 9.0 and (ROLES["cadet"] in role_ids or ROLES["fo"] in role_ids):
        return await interaction.response.send_message("Flights **9.0h+** require **Senior First Officer** or higher.", ephemeral=True)
    elif hours >= 7.5 and ROLES["cadet"] in role_ids:
        return await interaction.response.send_message("Flights **7.5h+** require **First Officer** or higher.", ephemeral=True)

    f_num = flight_number.strip().upper()
    rt = route.strip().upper()

    embed = discord.Embed(title=f"PENDING PIREP — {f_num} ({rt})", color=discord.Color.orange())
    embed.add_field(name="Pilot", value=pilot.mention, inline=True)
    embed.add_field(name="Flight Number", value=f_num, inline=True)
    embed.add_field(name="Route (ICAO)", value=rt, inline=True)
    embed.add_field(name="Aircraft type (ICAO)", value=aircraft_type, inline=True)
    embed.add_field(name="Tail", value=tail.strip().upper(), inline=True)
    embed.add_field(name="GeoFS Callsign Used", value=geofs_callsign.strip(), inline=True)
    embed.add_field(name="Flight Time", value=f"{hours} hrs ({int(round(hours*60))} mins)", inline=True)

    if screenshot:
        embed.set_image(url=screenshot.url)

    embed.set_footer(text=f"Submitted by {interaction.user.display_name} | Awaiting Flight Dispatch approval...")

    view = PIREPApprovalView(pilot, hours, aircraft_type, f_num, rt)
    await interaction.response.send_message(embed=embed, view=view)
# ==========================================
# 7. ECONOMY, STORE & ADMIN COMMANDS
# ==========================================
@bot.tree.command(name="leaderboard", description="View the top 10 Malabar Air pilots by flight hours")
async def leaderboard(interaction: discord.Interaction):
    await interaction.response.defer()
    with get_conn() as conn:
        with conn.cursor() as c:
            c.execute("SELECT user_id, minutes, flights, sp FROM pilots ORDER BY minutes DESC LIMIT 10")
            rows = c.fetchall()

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
    _, mins, flts, sp, boosters, booster_active = get_pilot(interaction.user.id)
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
@app_commands.choices(item=[
    app_commands.Choice(name="A350-900 Type Rating (3,500 SP)", value="a359"),
    app_commands.Choice(name="A350-1000 Type Rating (10,000 SP)", value="a35k"),
    app_commands.Choice(name="2x SkyPoints Booster (2,000 SP)", value="booster"),
])
async def buy(interaction: discord.Interaction, item: str):
    await interaction.response.defer()
    member = interaction.user
    role_ids = [r.id for r in member.roles]
    _, _, _, sp, boosters, _ = get_pilot(member.id)

    if item == "a359":
        if not any(r in role_ids for r in [ROLES["fo"], ROLES["sfo"], ROLES["captain"], ROLES["scaptain"]]):
            return await interaction.followup.send("Requires **First Officer** rank or higher.")
        if sp < 3500:
            return await interaction.followup.send("You need **3,500 SP**.")
        role = member.guild.get_role(ROLES["a359_cert"])
        if role:
            await member.add_roles(role)
        with get_conn() as conn:
            with conn.cursor() as c:
                c.execute("UPDATE pilots SET sp = sp - 3500 WHERE user_id = %s", (member.id,))
            conn.commit()
        await interaction.followup.send("Purchased **A350-900 Type Rating**! You are now certified on the A350-900.")

    elif item == "a35k":
        if not any(r in role_ids for r in [ROLES["captain"], ROLES["scaptain"]]):
            return await interaction.followup.send("Requires **Captain** rank or higher.")
        if sp < 10000:
            return await interaction.followup.send("You need **10,000 SP**.")
        role = member.guild.get_role(ROLES["a35k_cert"])
        if role:
            await member.add_roles(role)
        with get_conn() as conn:
            with conn.cursor() as c:
                c.execute("UPDATE pilots SET sp = sp - 10000 WHERE user_id = %s", (member.id,))
            conn.commit()
        await interaction.followup.send("Purchased **A350-1000 Type Rating**! You are now certified on the flagship A350-1000.")

    elif item == "booster":
        if not any(r in role_ids for r in [ROLES["silver"], ROLES["gold"], ROLES["diamond"]]):
            return await interaction.followup.send("Requires **Malabar Silver** or higher.")
        if sp < 2000:
            return await interaction.followup.send("You need **2,000 SP**.")
        with get_conn() as conn:
            with conn.cursor() as c:
                c.execute("UPDATE pilots SET sp = sp - 2000, boosters = boosters + 1 WHERE user_id = %s", (member.id,))
            conn.commit()
        await interaction.followup.send("Purchased **2x SkyPoints Booster**! Run /activate-booster before submitting your next PIREP.")

@bot.tree.command(name="activate-booster", description="Activate a 2x SkyPoints Booster for your next flight")
async def activate_booster(interaction: discord.Interaction):
    await interaction.response.defer()
    _, _, _, _, boosters, booster_active = get_pilot(interaction.user.id)
    if booster_active == 1:
        return await interaction.followup.send("You already have a 2x Booster active!")
    if boosters < 1:
        return await interaction.followup.send("You don't have any boosters! Buy one in /store.")
    with get_conn() as conn:
        with conn.cursor() as c:
            c.execute("UPDATE pilots SET boosters = boosters - 1, booster_active = 1 WHERE user_id = %s", (interaction.user.id,))
        conn.commit()
    await interaction.followup.send("**2x SkyPoints Booster activated!** Your next approved PIREP will pay **double SkyPoints**.")

@bot.tree.command(name="admin-set", description="[Staff] Set a pilot's minutes, flights, or SkyPoints")
@app_commands.checks.has_permissions(administrator=True)
async def admin_set(interaction: discord.Interaction, pilot: discord.Member, minutes: int, flights: int, sp: int):
    await interaction.response.defer()
    get_pilot(pilot.id)
    with get_conn() as conn:
        with conn.cursor() as c:
            c.execute("UPDATE pilots SET minutes = %s, flights = %s, sp = %s WHERE user_id = %s", (minutes, flights, sp, pilot.id))
        conn.commit()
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
