# commission_bot.py
# Replit/Railway-ready Discord bot (discord.py v2)
# Features:
# - Configurable ticket panel with button
# - Ticket channel creation (user + staff role + bot)
# - Commission form inside ticket
# - Posts styled commission embed to target channel (ID already set)
# - Verify/Unverify button on each commission card (staff-only)
# - SQLite persistence
# Usage: set environment variable BOT_TOKEN in Replit/Platform, then run.

import os
import discord
from discord.ext import commands, tasks
from discord import ui, Interaction
import asyncio
import sqlite3
import datetime
import random
import re

# ---------- CONFIG ----------
BOT_TOKEN = os.environ.get("BOT_TOKEN")  # set in Replit / Railway secrets
TARGET_CHANNEL_ID = 1416511562251898981  # commissions channel (provided)
DEFAULT_STAFF_ROLE = "Staff"
TICKET_CATEGORY_NAME = "Commissions Tickets"
TICKET_CHANNEL_NAME_PREFIX = "ticket"
DB_PATH = "commissions.db"
QUESTION_TIMEOUT = 300  # seconds per question
# ----------------------------

intents = discord.Intents.default()
intents.message_content = True
intents.members = True

bot = commands.Bot(command_prefix="!", intents=intents, help_command=None)

# ---------- DB ----------
def init_db():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
    CREATE TABLE IF NOT EXISTS commissions (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      message_id INTEGER UNIQUE,
      channel_id INTEGER,
      author_id INTEGER,
      role TEXT,
      description TEXT,
      budget TEXT,
      payment TEXT,
      deadline_ts INTEGER,
      use_type TEXT,
      reference TEXT,
      verified INTEGER DEFAULT 0,
      created_ts INTEGER
    )
    """)
    cur.execute("""
    CREATE TABLE IF NOT EXISTS config (k TEXT PRIMARY KEY, v TEXT)
    """)
    conn.commit()
    conn.close()

def db_set(k,v):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("INSERT OR REPLACE INTO config (k,v) VALUES (?,?)",(k,str(v)))
    conn.commit()
    conn.close()

def db_get(k,default=None):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT v FROM config WHERE k=?",(k,))
    r = cur.fetchone()
    conn.close()
    return r[0] if r else default

def insert_commission(rec):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("""
      INSERT INTO commissions (message_id, channel_id, author_id, role, description, budget, payment, deadline_ts, use_type, reference, verified, created_ts)
      VALUES (?,?,?,?,?,?,?,?,?,?,?,?)
    """,(
        rec.get("message_id"),
        rec.get("channel_id"),
        rec.get("author_id"),
        rec.get("role"),
        rec.get("description"),
        rec.get("budget"),
        rec.get("payment"),
        rec.get("deadline_ts"),
        rec.get("use_type"),
        rec.get("reference"),
        rec.get("verified",0),
        int(datetime.datetime.utcnow().timestamp())
    ))
    conn.commit()
    conn.close()

def update_commission_verified(message_id, verified):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("UPDATE commissions SET verified=? WHERE message_id=?",(1 if verified else 0, message_id))
    conn.commit()
    conn.close()

def get_commission_by_message(message_id):
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT * FROM commissions WHERE message_id=?",(message_id,))
    r = cur.fetchone()
    conn.close()
    return r

# ---------- Utils ----------
def random_suffix(n=4):
    return ''.join(str(random.randint(0,9)) for _ in range(n))

def parse_deadline_to_ts(deadline_str):
    s = (deadline_str or "").strip().lower()
    now = datetime.datetime.utcnow()
    if not s:
        return int((now + datetime.timedelta(hours=48)).timestamp())
    m = re.match(r"^(\d+)\s*(h|hr|hour|hours)$", s)
    if m:
        num = int(m.group(1)); return int((now + datetime.timedelta(hours=num)).timestamp())
    m = re.match(r"^(\d+)\s*(d|day|days)$", s)
    if m:
        num = int(m.group(1)); return int((now + datetime.timedelta(days=num)).timestamp())
    for fmt in ("%Y-%m-%d %H:%M","%Y-%m-%d"):
        try:
            dt = datetime.datetime.strptime(deadline_str, fmt); return int(dt.replace(tzinfo=datetime.timezone.utc).timestamp())
        except Exception:
            pass
    return int((now + datetime.timedelta(hours=48)).timestamp())

def human_readable_delta(future_ts):
    now = datetime.datetime.utcnow().timestamp()
    seconds = int(future_ts - now)
    if seconds <= 0: return "Expired"
    minutes = seconds // 60
    hours = minutes // 60
    days = hours // 24
    if days>0:
        rem_h = hours%24
        return f"{days}d{(' '+str(rem_h)+'h') if rem_h else ''}"
    if hours>0:
        rem_m = minutes%60
        return f"{hours}h{(' '+str(rem_m)+'m') if rem_m else ''}"
    if minutes>0:
        return f"{minutes}m"
    return "<1m"

def build_commission_embed(author, role, description, budget, payment, deadline_ts, use_type, reference, verified):
    embed = discord.Embed(title=f"{role or 'Commission'}", description=description or "No description provided.", color=discord.Color.blue(), timestamp=datetime.datetime.utcnow())
    embed.set_author(name=str(author), icon_url=getattr(author.display_avatar,'url',None) or (author.avatar.url if getattr(author,'avatar',None) else None))
    embed.add_field(name="Budget", value=budget or "N/A", inline=True)
    embed.add_field(name="Payment", value=payment or "N/A", inline=True)
    embed.add_field(name="Deadline", value=human_readable_delta(deadline_ts) if deadline_ts else "N/A", inline=True)
    embed.add_field(name="Use Type", value=use_type or "N/A", inline=True)
    embed.add_field(name="Reference", value=reference or "N/A", inline=True)
    embed.add_field(name="Verified", value=("✅ Verified" if verified else "❌ Not verified"), inline=True)
    try:
        embed.add_field(name="Joined Discord", value=author.created_at.strftime("%Y-%m-%d"), inline=True)
        embed.add_field(name="Joined Server", value=author.joined_at.strftime("%Y-%m-%d") if author.joined_at else "Unknown", inline=True)
    except Exception:
        pass
    embed.set_footer(text=f"User ID: {author.id}")
    return embed

# ---------- Views ----------
class CommissionButtons(ui.View):
    def __init__(self, message_id:int, staff_role_name:str):
        super().__init__(timeout=None)
        self.message_id = message_id
        self.staff_role_name = staff_role_name

    @ui.button(label="Ask Question", style=discord.ButtonStyle.secondary, custom_id="ask_question")
    async def ask_question(self, interaction:Interaction, button:ui.Button):
        await interaction.response.send_message("Reply to me in DM with your question and I'll forward it to the author.", ephemeral=True)
        def check(m): return m.author==interaction.user and isinstance(m.channel, discord.DMChannel)
        try:
            dm = await bot.wait_for("message", check=check, timeout=600)
            row = get_commission_by_message(self.message_id)
            if not row:
                await interaction.followup.send("Couldn't forward — commission not tracked.", ephemeral=True); return
            author_id = row[3]
            user = await bot.fetch_user(author_id)
            try:
                await user.send(f"Question from {interaction.user} on your commission (message: {interaction.message.jump_url}):\\n\\n{dm.content}")
                await interaction.followup.send("Question forwarded to the author.", ephemeral=True)
            except Exception:
                await interaction.followup.send("Couldn't forward — the author may have DMs closed.", ephemeral=True)
        except asyncio.TimeoutError:
            await interaction.followup.send("Timed out. Try again.", ephemeral=True)

    @ui.button(label="✅ Verify", style=discord.ButtonStyle.success, custom_id="verify_btn")
    async def verify_btn(self, interaction:Interaction, button:ui.Button):
        guild = interaction.guild
        staff_role_name = db_get("staff_role", DEFAULT_STAFF_ROLE)
        staff_role = discord.utils.get(guild.roles, name=staff_role_name)
        if not (interaction.user.guild_permissions.manage_guild or (staff_role and staff_role in interaction.user.roles)):
            await interaction.response.send_message("You don't have permission to verify.", ephemeral=True); return
        row = get_commission_by_message(self.message_id)
        if not row:
            await interaction.response.send_message("Couldn't find commission in DB.", ephemeral=True); return
        current = row[11]  # verified column
        new = 0 if current==1 else 1
        update_commission_verified(self.message_id, new)
        chan = bot.get_channel(row[2])
        if chan:
            try:
                msg = await chan.fetch_message(self.message_id)
                author = guild.get_member(row[3]) or await bot.fetch_user(row[3])
                embed = build_commission_embed(author, row[4], row[5], row[6], row[7], row[8], row[9], row[10], new)
                await msg.edit(embed=embed, view=CommissionButtons(self.message_id, staff_role_name))
            except Exception:
                pass
        await interaction.response.send_message("Toggled verified.", ephemeral=True)

# ---------- Panel view ----------
class CreateTicketView(ui.View):
    def __init__(self, button_text="Create Ticket"):
        super().__init__(timeout=None)
        self.button_text = button_text

    @ui.button(label="Create Ticket", style=discord.ButtonStyle.primary, custom_id="create_ticket")
    async def create_ticket(self, interaction:Interaction, button:ui.Button):
        await interaction.response.defer(ephemeral=True, thinking=True)
        guild = interaction.guild
        author = interaction.user
        staff_role_name = db_get("staff_role", DEFAULT_STAFF_ROLE)
        staff_role = discord.utils.get(guild.roles, name=staff_role_name)
        category = discord.utils.get(guild.categories, name=TICKET_CATEGORY_NAME)
        if category is None:
            overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False)}
            category = await guild.create_category(TICKET_CATEGORY_NAME, overwrites=overwrites)
        clean = re.sub(r'[^a-z0-9-]','', author.name.lower())[:15]
        channel_name = f"{TICKET_CHANNEL_NAME_PREFIX}-{clean}-{random_suffix(4)}"
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            author: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_messages=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True, read_messages=True)
        }
        if staff_role:
            overwrites[staff_role] = discord.PermissionOverwrite(view_channel=True, send_messages=True, read_messages=True)
        ticket_channel = await guild.create_text_channel(channel_name, category=category, overwrites=overwrites, reason="New commission ticket")
        try:
            await ticket_channel.send(f"Ticket created for {author.mention}. Staff ({staff_role.name if staff_role else 'staff'}) can join. Run `!cancel` to cancel or `!close` to close.")
        except Exception:
            pass
        try:
            await interaction.followup.send(f"Ticket created: {ticket_channel.mention}", ephemeral=True)
        except Exception:
            pass
        await run_commission_form_in_channel(ticket_channel, author)

# ---------- Form flow ----------
async def ask_question_and_wait(channel, author, prompt, timeout=QUESTION_TIMEOUT):
    try:
        await channel.send(prompt)
    except Exception:
        return None
    def check(m): return m.author==author and m.channel==channel
    try:
        msg = await bot.wait_for("message", check=check, timeout=timeout)
        return msg.content.strip()
    except asyncio.TimeoutError:
        await channel.send("Timed out. Restart the form when ready.")
        return None

async def run_commission_form_in_channel(channel, user):
    questions = [
        ("role","What role are you hiring for? (e.g., Video Editor)"),
        ("description","Please describe the commission."),
        ("budget","What's your budget? (e.g., $30-$60)"),
        ("payment","Payment method(s)? (e.g., PayPal)"),
        ("deadline","Deadline? (e.g., 48h or YYYY-MM-DD HH:MM UTC). Say 'none' for no deadline."),
        ("use_type","Use type? (e.g., Commercial)"),
        ("reference","References? (link or N/A)")
    ]
    answers = {}
    await channel.send(f"✅ Commission form started for {user.mention}. You have {QUESTION_TIMEOUT//60} minutes per question.")
    for key, q in questions:
        resp = await ask_question_and_wait(channel, user, q)
        if resp is None:
            return
        answers[key]=resp
    deadline_ts = None
    if answers.get("deadline","").lower() not in ("","none","n/a"):
        deadline_ts = parse_deadline_to_ts(answers.get("deadline"))
    else:
        deadline_ts = int((datetime.datetime.utcnow()+datetime.timedelta(days=2)).timestamp())
    guild = channel.guild
    member = guild.get_member(user.id) or user
    embed = build_commission_embed(member, answers.get("role"), answers.get("description"), answers.get("budget"), answers.get("payment"), deadline_ts, answers.get("use_type"), answers.get("reference"), verified=0)
    target_channel = bot.get_channel(TARGET_CHANNEL_ID)
    if not target_channel:
        await channel.send("Target commissions channel not found or bot can't access it.")
        return
    post = await target_channel.send(embed=embed, view=CommissionButtons(0, db_get("staff_role", DEFAULT_STAFF_ROLE)))
    # Update DB with message id
    try:
        insert_commission({
            "message_id": post.id,
            "channel_id": target_channel.id,
            "author_id": user.id,
            "role": answers.get("role"),
            "description": answers.get("description"),
            "budget": answers.get("budget"),
            "payment": answers.get("payment"),
            "deadline_ts": deadline_ts,
            "use_type": answers.get("use_type"),
            "reference": answers.get("reference"),
            "verified": 0
        })
        # re-create view with proper message id
        await post.edit(view=CommissionButtons(post.id, db_get("staff_role", DEFAULT_STAFF_ROLE)))
    except Exception:
        pass
    await channel.send(f"✅ Commission posted in {target_channel.mention}. Message ID: `{post.id}`. Ticket remains open for follow-up. Use `!close` when done.")

# ---------- Commands ----------
@bot.command(name="setup_panel")
@commands.has_guild_permissions(manage_guild=True)
async def setup_panel(ctx, title: str, description: str, button_text: str="Create Ticket"):
    view = CreateTicketView(button_text)
    for c in view.children:
        if isinstance(c, ui.Button) and c.custom_id=="create_ticket":
            c.label = button_text
    embed = discord.Embed(title=title, description=description, color=discord.Color.green())
    msg = await ctx.send(embed=embed, view=view)
    db_set("panel_message_id", str(msg.id))
    db_set("panel_channel_id", str(ctx.channel.id))
    db_set("panel_title", title)
    db_set("panel_description", description)
    db_set("panel_button_text", button_text)
    await ctx.send("Panel posted and saved.")

@bot.command(name="set_staff_role")
@commands.has_guild_permissions(manage_guild=True)
async def set_staff_role(ctx, *, role_name: str):
    db_set("staff_role", role_name)
    await ctx.send(f"Staff role set to `{role_name}`.")

@bot.command(name="newcommission")
async def newcommission(ctx):
    await ctx.send("Starting quick commission form. You have 5 minutes per question.")
    await run_commission_form_in_channel(ctx.channel, ctx.author)

@bot.command(name="close")
async def close(ctx):
    ch = ctx.channel
    if ch.category and ch.category.name == TICKET_CATEGORY_NAME:
        await ctx.send("Closing ticket (deleting channel in 3s)...")
        await asyncio.sleep(3)
        try:
            await ch.delete(reason=f"Closed by {ctx.author}")
        except Exception as e:
            await ctx.send(f"Failed to delete: {e}")
    else:
        await ctx.send("This command only works inside ticket channels.")

# ---------- Background tasks ----------
@tasks.loop(seconds=60)
async def update_deadlines_task():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT message_id, channel_id, deadline_ts, verified FROM commissions WHERE deadline_ts IS NOT NULL")
    rows = cur.fetchall()
    conn.close()
    for row in rows:
        msg_id, ch_id, dl_ts, verified = row
        chan = bot.get_channel(ch_id)
        if not chan: continue
        try:
            msg = await chan.fetch_message(msg_id)
        except Exception:
            continue
        try:
            c = get_commission_by_message(msg_id)
            if c:
                guild = chan.guild
                author = guild.get_member(c[3]) or await bot.fetch_user(c[3])
                embed = build_commission_embed(author or bot.user, c[4], c[5], c[6], c[7], c[8], c[9], c[10], c[11])
                await msg.edit(embed=embed, view=CommissionButtons(msg_id, db_get("staff_role", DEFAULT_STAFF_ROLE)))
        except Exception:
            pass

@bot.event
async def on_ready():
    init_db()
    if db_get("staff_role") is None:
        db_set("staff_role", DEFAULT_STAFF_ROLE)
    if not update_deadlines_task.is_running():
        update_deadlines_task.start()
    print(f"Bot ready: {bot.user} ({bot.user.id})")

# ---------- Run ----------
if not BOT_TOKEN:
    print("ERROR: BOT_TOKEN environment variable not set. Set it in Replit/Host secrets.")
else:
    init_db()
    bot.run(BOT_TOKEN)
