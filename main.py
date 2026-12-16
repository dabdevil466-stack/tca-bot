"""
TCA Bot - league management for a Discord server.

Commands
    /commit            free agent signs with a team
    /transfer          switch teams (consumes one transfer role)
    /qbb <user> <code> post a QBB (tags the player + server code, 30 min server-wide cooldown)
    /player [user]     player info (team, coach rank, transfers left, history)
    /team <team>       team info (logo, roster, head coach, asst. coach)
    /history [user]    recent commits/transfers (whole league, or one player)
    /rostercheck       roster size of every team, flags small/full rosters
    /coachcheck        shows every team's Head Coach / Asst. Coach, flags gaps
    /appoint           (staff) put anyone on a team as Head Coach (or Asst. Coach)
    /disband           (staff) remove all players + coaches from a team (asks to confirm)
    /add_team          (staff) add a new team: role + emoji (+ optional logo URL)
    /remove_team       (staff) remove a team added with /add_team
    /setup             (admin) set channels + roles, or `view` to see current config

Setup:
    pip install -U discord.py
    export DISCORD_TOKEN=...      (Windows: set DISCORD_TOKEN=...)
    python tca_bot.py
    python tca_bot.py roles       -> prints every role name + ID

Developer Portal: Bot tab -> enable "Server Members Intent".
Invite with scopes `bot` + `applications.commands`, permissions Manage Roles, Send Messages, Embed Links.
Drag the bot's role ABOVE all team roles, the Free Agent role and the transfer roles.
"""
import json
import os
import sys
from pathlib import Path

import discord
from discord import app_commands

# ============================== CONFIG ==============================
GUILD_ID = 1452421728163594263

# Defaults. Everything in this block marked (setup) can be changed in Discord with /setup;
# values saved by /setup override these.
DEFAULT_SETTINGS = {
    "commitment_channel": 1452426774649503805,  # (setup) commit/transfer announcements
    "log_channel": 0,                            # (setup) staff log of every action
    "free_agent_role": 1452799920120660138,      # (setup)
    "head_coach_role": 0,                        # (setup)
    "asst_coach_role": 0,                        # (setup)
    "roster_cap": 999,                           # (setup) max players per team
    "staff_role": 0,                             # (setup) can use /appoint and /add_team
}
REQUIRE_FREE_AGENT_TO_COMMIT = True
QBB_CHANNEL_ID = 1452426802697081004   # where /qbb posts go
QBB_PING_ROLE_ID = 1452426670853062756  # role pinged on every /qbb
QBB_COOLDOWN_MINUTES = 30          # server-wide: after one /qbb, nobody can post another until this passes

EMBED_AUTHOR = "TCA S1 | 5s"
ROSTER_MIN = 5                     # /rostercheck flags teams below this

# Transfer roles. Each one the player holds = 1 transfer. /transfer consumes one
# (in this order: extras first, then the base one) and REMOVES that role.
# When the last one is used, the NO_TRANSFERS role is added.
NO_TRANSFERS_ROLE_ID = 1452426684467908798
TRANSFER_ROLE_IDS = [
    1452426681770840166,  # extra transfer 3
    1452426680663543829,  # extra transfer 2
    1452426678939811953,  # extra transfer 1
    1452824081463378044,  # 1 transfer
]

# "No Team" role: given by /disband, removed when the player joins a team. 0 = off.
NO_TEAM_ROLE_ID = 0

# Given to every player removed by /disband (and nowhere else).
DISBAND_TRANSFER_ROLE_ID = 1452824081463378044  # "1 transfer"

TEAMS = {
    1452426552913432730: "https://cdn.discordapp.com/emojis/1473525867467767808.png?size=256",  # tennessee colts
    1452426520671817760: "https://cdn.discordapp.com/emojis/1473526084757753957.png?size=256",  # glendale ghosts
    1452426548878512253: "https://cdn.discordapp.com/emojis/1453120783319830732.png?size=256",  # scottsdale pheonixes
    1452426503856853002: "https://cdn.discordapp.com/emojis/1453120670270619688.png?size=256",  # anchorage polar bears
    1452426547851034801: "https://cdn.discordapp.com/emojis/1473526268728184907.png?size=256",  # santa barbara cougars
    1452426516683030650: "https://cdn.discordapp.com/emojis/1473526545435070558.png?size=256",  # durango bandits
    1452426535431573564: "https://cdn.discordapp.com/emojis/1473526568906133544.png?size=256",  # oklahoma hunters
    1452426542322810880: "https://cdn.discordapp.com/emojis/1473527169153110199.png?size=256",  # rushmore rhinos
    1452426557586014250: "https://cdn.discordapp.com/emojis/1473527194214076488.png?size=256",  # winchester widows
    1452426530658582548: "https://cdn.discordapp.com/emojis/1473527231409160316.png?size=256",  # mobile flock
    1581443189003526297: "https://cdn.discordapp.com/emojis/1581443615501062297.png?size=256",  # florida jaguars
    1452426528985186356: "https://cdn.discordapp.com/emojis/1544456161506496552.png?size=256",  # tampa bay sunshines
}
# ====================================================================

DATA_FILE = Path(__file__).with_name("tca_data.json")
HISTORY_LIMIT = 1000  # max entries kept on disk


# ---------- storage ----------
def _load():
    try:
        data = json.loads(DATA_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        data = {}
    data.setdefault("settings", {})
    data.setdefault("history", [])
    data.setdefault("teams", {})
    return data


def _save(data):
    DATA_FILE.write_text(json.dumps(data, indent=2))


def get_setting(key):
    return _load()["settings"].get(key, DEFAULT_SETTINGS[key])


def set_setting(key, value):
    data = _load()
    data["settings"][key] = value
    _save(data)


TEAM_EMOJIS = {}  # role_id -> emoji string (teams added with /add_team)


def load_saved_teams():
    """Merge teams created with /add_team into TEAMS (survives restarts)."""
    for rid, info in _load()["teams"].items():
        TEAMS[int(rid)] = info.get("logo")
        if info.get("emoji"):
            TEAM_EMOJIS[int(rid)] = info["emoji"]


def save_team(role_id, logo, emoji):
    data = _load()
    data["teams"][str(role_id)] = {"logo": logo, "emoji": emoji}
    _save(data)
    TEAMS[role_id] = logo
    if emoji:
        TEAM_EMOJIS[role_id] = emoji


def delete_saved_team(role_id):
    data = _load()
    existed = data["teams"].pop(str(role_id), None) is not None
    _save(data)
    if existed:
        TEAMS.pop(role_id, None)
        TEAM_EMOJIS.pop(role_id, None)
    return existed


def get_qbb_last():
    return _load().get("qbb_last", 0)


def set_qbb_last(ts):
    data = _load()
    data["qbb_last"] = ts
    _save(data)


def add_history(kind, user, from_id, to_id):
    data = _load()
    data["history"].append({
        "ts": int(discord.utils.utcnow().timestamp()),
        "type": kind,
        "user_id": user.id,
        "user_name": user.name,
        "from": from_id,
        "to": to_id,
    })
    data["history"] = data["history"][-HISTORY_LIMIT:]
    _save(data)


def get_history(user_id=None, limit=10):
    items = _load()["history"]
    if user_id is not None:
        items = [h for h in items if h["user_id"] == user_id]
    return list(reversed(items))[:limit]


# ---------- rules (pure logic) ----------
def current_team_ids(member_role_ids):
    return [rid for rid in TEAMS if rid in member_role_ids]


def transfer_roles_held(member_role_ids):
    """Transfer roles the member holds, in the order they will be consumed."""
    return [rid for rid in TRANSFER_ROLE_IDS if rid in member_role_ids]


def check_commit(member_role_ids, target_id, roster_count):
    if target_id not in TEAMS:
        return "That role is not a team. Pick a team from the list."
    current = current_team_ids(member_role_ids)
    if current:
        if target_id in current:
            return "You are already on that team."
        return "You are already on a team. Use `/transfer` to switch teams."
    fa = get_setting("free_agent_role")
    if REQUIRE_FREE_AGENT_TO_COMMIT and fa and fa not in member_role_ids:
        return "Only free agents can use `/commit`."
    if roster_count >= roster_max():
        return "That team's roster is full."
    return None


def check_transfer(member_role_ids, target_id, roster_count):
    """Returns (error, from_role_id, transfer_role_to_consume)."""
    if target_id not in TEAMS:
        return "That role is not a team. Pick a team from the list.", None, None
    current = current_team_ids(member_role_ids)
    if not current:
        return "You are not on a team. Use `/commit` to sign with one.", None, None
    if target_id in current:
        return "You are already on that team.", None, None
    held = transfer_roles_held(member_role_ids)
    if not held:
        return "You have no transfers left.", None, None
    if roster_count >= roster_max():
        return "That team's roster is full.", None, None
    return None, current[0], held[0]


def roster_max():
    try:
        return max(1, int(get_setting("roster_cap")))
    except (TypeError, ValueError):
        return 999


def coach_rank(member_role_ids):
    if get_setting("head_coach_role") in member_role_ids:
        return "Head Coach"
    if get_setting("asst_coach_role") in member_role_ids:
        return "Asst. Coach"
    return None


def team_staff(role):
    """(head_coaches, asst_coaches) among members of a team role."""
    hc, ac = get_setting("head_coach_role"), get_setting("asst_coach_role")
    heads = [m for m in role.members if hc and any(r.id == hc for r in m.roles)]
    assts = [m for m in role.members if ac and any(r.id == ac for r in m.roles)]
    return heads, assts


# ---------- embeds / helpers ----------
def team_logo(role):
    return TEAMS.get(role.id) or (role.icon.url if role.icon else None)


def build_embed(guild, role, user, lines):
    embed = discord.Embed(
        title=role.name,
        description="\n".join(lines),
        colour=role.colour if role.colour.value else discord.Colour(0x2B2D31),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(name=EMBED_AUTHOR, icon_url=guild.icon.url if guild.icon else None)
    embed.set_footer(text=f"Action by {user.name}", icon_url=user.display_avatar.url)
    logo = team_logo(role)
    if logo:
        embed.set_thumbnail(url=logo)
    return embed


def move_embed(guild, kind, team, member, from_role=None, left=None):
    """Card for /commit and /transfer announcements."""
    count, cap = len(team.members), roster_max()
    emoji = TEAM_EMOJIS.get(team.id)
    if kind == "commit":
        head = "✍️  NEW SIGNING"
        text = f"{member.mention} has signed with {team.mention}"
    else:
        head = "🔁  TRANSFER"
        text = f"{member.mention} has joined {team.mention}"
    embed = discord.Embed(
        title=f"{emoji + ' ' if emoji else ''}{team.name}",
        description=f"**{head}**\n{text}",
        colour=team.colour if team.colour.value else discord.Colour(0x2B2D31),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(name=EMBED_AUTHOR, icon_url=guild.icon.url if guild.icon else None)
    logo = team_logo(team)
    if logo:
        embed.set_thumbnail(url=logo)
    embed.add_field(name="Player", value=f"{member.mention}\n`{member.name}`", inline=True)
    if from_role:
        embed.add_field(name="Moved from", value=from_role.mention, inline=True)
    else:
        embed.add_field(name="Status", value="Free agent signing", inline=True)
    open_slots = max(0, cap - count)
    embed.add_field(name="Roster", value=f"**{count}/{cap}**\n{open_slots} spot{'s' if open_slots != 1 else ''} open", inline=True)
    if left is not None:
        embed.add_field(name="Transfers left", value=str(left), inline=True)
    embed.set_footer(text=f"Action by {member.name}", icon_url=member.display_avatar.url)
    return embed


def plain_embed(guild, title, description, colour=0x2B2D31):
    embed = discord.Embed(title=title, description=description[:4096],
                          colour=discord.Colour(colour), timestamp=discord.utils.utcnow())
    embed.set_author(name=EMBED_AUTHOR, icon_url=guild.icon.url if guild.icon else None)
    return embed


async def send_to(guild, setting_key, embed):
    cid = get_setting(setting_key)
    channel = guild.get_channel(cid) if cid else None
    if channel is not None:
        try:
            await channel.send(embed=embed)
        except discord.HTTPException as e:
            print(f"Could not post to {setting_key}: {e!r}")


async def log_action(guild, kind, user, from_role, to_role, transfers_left=None):
    """Staff log embed + history entry."""
    add_history(kind, user, from_role.id if from_role else None, to_role.id)
    desc = f"**Player:** {user.mention} (`{user.name}` / `{user.id}`)\n"
    if from_role:
        desc += f"**From:** {from_role.mention}\n"
    desc += f"**To:** {to_role.mention}"
    if transfers_left is not None:
        desc += f"\n**Transfers left:** {transfers_left}"
    await send_to(guild, "log_channel", plain_embed(guild, f"{kind.title()} logged", desc, 0x5865F2))


def mention_list(members, limit=3900):
    out, size = [], 0
    for m in members:
        piece = m.mention
        if size + len(piece) + 1 > limit:
            out.append("…")
            break
        out.append(piece)
        size += len(piece) + 1
    return " ".join(out) if out else "—"


def team_roles(guild):
    return [r for r in (guild.get_role(rid) for rid in TEAMS) if r]


def fmt_entry(h):
    to = f"<@&{h['to']}>"
    frm = f"<@&{h['from']}>" if h["from"] else None
    action = f"{frm} → {to}" if frm else f"signed with {to}"
    return f"<t:{h['ts']}:d> • <@{h['user_id']}> {action}"


load_saved_teams()


def team_label(role):
    """Emoji (if any) + role mention."""
    e = TEAM_EMOJIS.get(role.id)
    return f"{e} {role.mention}" if e else role.mention


def is_staff(member):
    p = member.guild_permissions
    staff = get_setting("staff_role")
    return p.administrator or p.manage_roles or bool(staff and any(r.id == staff for r in member.roles))


# ---------- bot ----------
intents = discord.Intents.default()
intents.members = True


class TCABot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)


bot = TCABot()


# ---------- /commit ----------
@bot.tree.command(name="commit", description="Commit to a team as a free agent")
@app_commands.guild_only()
@app_commands.describe(team="The team you want to commit to")
async def commit(interaction: discord.Interaction, team: discord.Role):
    await interaction.response.defer(ephemeral=True)
    member, guild = interaction.user, interaction.guild
    member_ids = {r.id for r in member.roles}

    error = check_commit(member_ids, team.id, len(team.members))
    if error:
        return await interaction.followup.send(f"❌ {error}", ephemeral=True)

    await member.add_roles(team, reason="TCA Bot /commit")
    nt_id = NO_TEAM_ROLE_ID
    nt_role = guild.get_role(nt_id) if nt_id else None
    if nt_role and nt_role in member.roles:
        await member.remove_roles(nt_role, reason="TCA Bot /commit")
    fa_id = get_setting("free_agent_role")
    fa_role = guild.get_role(fa_id) if fa_id else None
    if fa_role and fa_role in member.roles:
        await member.remove_roles(fa_role, reason="TCA Bot /commit")

    embed = move_embed(guild, "commit", team, member)
    await send_to(guild, "commitment_channel", embed)
    await log_action(guild, "commit", member, None, team)
    await interaction.followup.send("✅ Commitment completed successfully!", ephemeral=True)


# ---------- /transfer ----------
@bot.tree.command(name="transfer", description="Transfer from your current team to a new team")
@app_commands.guild_only()
@app_commands.describe(destination_team="Select the team you want to transfer to")
async def transfer(interaction: discord.Interaction, destination_team: discord.Role):
    await interaction.response.defer(ephemeral=True)
    member, guild = interaction.user, interaction.guild
    member_ids = {r.id for r in member.roles}

    error, from_id, spend_id = check_transfer(member_ids, destination_team.id, len(destination_team.members))
    if error:
        return await interaction.followup.send(f"❌ {error}", ephemeral=True)

    from_role = guild.get_role(from_id)
    spend_role = guild.get_role(spend_id)
    left = len(transfer_roles_held(member_ids)) - 1

    await member.remove_roles(from_role, reason="TCA Bot /transfer")
    await member.add_roles(destination_team, reason="TCA Bot /transfer")
    if spend_role:
        await member.remove_roles(spend_role, reason="TCA Bot /transfer (transfer used)")
    if left == 0:
        none_role = guild.get_role(NO_TRANSFERS_ROLE_ID)
        if none_role:
            await member.add_roles(none_role, reason="TCA Bot /transfer (no transfers left)")

    embed = move_embed(guild, "transfer", destination_team, member, from_role=from_role, left=left)
    await send_to(guild, "commitment_channel", embed)
    await log_action(guild, "transfer", member, from_role, destination_team, transfers_left=left)
    await interaction.followup.send("✅ Transfer completed successfully!", ephemeral=True)


# ---------- /player ----------
@bot.tree.command(name="player", description="Show info about a player")
@app_commands.guild_only()
@app_commands.describe(user="Player to look up (defaults to you)")
async def player(interaction: discord.Interaction, user: discord.Member = None):
    await interaction.response.defer()
    member = user or interaction.user
    guild = interaction.guild
    ids = {r.id for r in member.roles}
    teams = current_team_ids(ids)
    team_role = guild.get_role(teams[0]) if teams else None
    fa_id = get_setting("free_agent_role")

    if team_role:
        status = team_role.mention
    elif fa_id and fa_id in ids:
        status = "Free Agent"
    else:
        status = "No team"

    hist = get_history(member.id, limit=5)
    embed = discord.Embed(
        title=member.display_name,
        colour=team_role.colour if team_role and team_role.colour.value else discord.Colour(0x2B2D31),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(name=EMBED_AUTHOR, icon_url=guild.icon.url if guild.icon else None)
    embed.set_thumbnail(url=member.display_avatar.url)
    embed.add_field(name="Team", value=status, inline=True)
    embed.add_field(name="Staff role", value=coach_rank(ids) or "Player", inline=True)
    embed.add_field(name="Transfers left", value=str(len(transfer_roles_held(ids))), inline=True)
    embed.add_field(name="Joined server", value=discord.utils.format_dt(member.joined_at, "D") if member.joined_at else "—", inline=True)
    embed.add_field(
        name="Recent moves",
        value="\n".join(fmt_entry(h) for h in hist) if hist else "No recorded moves.",
        inline=False,
    )
    if team_role and team_logo(team_role):
        embed.set_footer(text=team_role.name, icon_url=team_logo(team_role))
    await interaction.followup.send(embed=embed)


# ---------- /team ----------
@bot.tree.command(name="team", description="Show info about a team")
@app_commands.guild_only()
@app_commands.describe(team="The team to look up")
async def team_info(interaction: discord.Interaction, team: discord.Role):
    await interaction.response.defer()
    guild = interaction.guild
    if team.id not in TEAMS:
        return await interaction.followup.send("❌ That role is not a team.", ephemeral=True)

    heads, assts = team_staff(team)
    staff_ids = {m.id for m in heads + assts}
    players = [m for m in team.members if m.id not in staff_ids]

    embed = discord.Embed(
        title=team.name,
        colour=team.colour if team.colour.value else discord.Colour(0x2B2D31),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(name=EMBED_AUTHOR, icon_url=guild.icon.url if guild.icon else None)
    logo = team_logo(team)
    if logo:
        embed.set_thumbnail(url=logo)
    embed.add_field(name="Roster", value=f"{len(team.members)}/{roster_max()}", inline=True)
    embed.add_field(name="Head Coach", value=mention_list(heads, 1000), inline=True)
    embed.add_field(name="Asst. Coach", value=mention_list(assts, 1000), inline=True)
    embed.add_field(name="Players", value=mention_list(players, 1000), inline=False)
    await interaction.followup.send(embed=embed)


# ---------- /history ----------
@bot.tree.command(name="history", description="Recent commits and transfers")
@app_commands.guild_only()
@app_commands.describe(user="Only show this player's moves (optional)")
async def history(interaction: discord.Interaction, user: discord.Member = None):
    await interaction.response.defer()
    items = get_history(user.id if user else None, limit=15)
    title = f"Move history{' – ' + user.display_name if user else ''}"
    body = "\n".join(fmt_entry(h) for h in items) if items else "Nothing recorded yet."
    await interaction.followup.send(embed=plain_embed(interaction.guild, title, body))


# ---------- /rostercheck ----------
@bot.tree.command(name="rostercheck", description="Roster size of every team")
@app_commands.guild_only()
async def rostercheck(interaction: discord.Interaction):
    await interaction.response.defer()
    guild = interaction.guild
    rows = sorted(team_roles(guild), key=lambda r: len(r.members), reverse=True)
    lines, warnings = [], 0
    for r in rows:
        n = len(r.members)
        if n < ROSTER_MIN:
            flag = "⚠️ under minimum"
            warnings += 1
        elif n >= roster_max():
            flag = "🔒 full"
        else:
            flag = "✅"
        lines.append(f"{team_label(r)} — **{n}**/{roster_max()} {flag}")
    missing = len(TEAMS) - len(rows)
    if missing:
        lines.append(f"\n*{missing} configured team role(s) not found in this server.*")
    lines.append(f"\nMinimum roster: **{ROSTER_MIN}** • Teams under minimum: **{warnings}**")
    await interaction.followup.send(embed=plain_embed(guild, "Roster check", "\n".join(lines)))


# ---------- /coachcheck ----------
@bot.tree.command(name="coachcheck", description="Head Coach / Asst. Coach of every team")
@app_commands.guild_only()
async def coachcheck(interaction: discord.Interaction):
    await interaction.response.defer()
    guild = interaction.guild
    if not (get_setting("head_coach_role") and get_setting("asst_coach_role")):
        return await interaction.followup.send(
            "❌ Coach roles aren't set. An admin needs to run `/setup head_coach_role:… asst_coach_role:…` first.",
            ephemeral=True)

    lines, problems = [], 0
    for r in team_roles(guild):
        heads, assts = team_staff(r)
        hc = mention_list(heads, 300) if heads else "❌ none"
        ac = mention_list(assts, 300) if assts else "❌ none"
        if not heads or not assts or len(heads) > 1 or len(assts) > 1:
            problems += 1
        extra = " ⚠️ multiple" if len(heads) > 1 or len(assts) > 1 else ""
        lines.append(f"{team_label(r)}\n> HC: {hc} | AC: {ac}{extra}")
    lines.append(f"\nTeams needing attention: **{problems}**")
    await interaction.followup.send(embed=plain_embed(guild, "Coach check", "\n".join(lines)))


# ---------- /setup ----------
@bot.tree.command(name="setup", description="(Admin) Configure the bot, or view the current config")
@app_commands.guild_only()
@app_commands.default_permissions(administrator=True)
@app_commands.describe(
    commitment_channel="Where commit/transfer announcements go",
    log_channel="Staff log channel",
    free_agent_role="Free Agent role",
    head_coach_role="Head Coach role",
    asst_coach_role="Asst. Coach role",
    staff_role="Staff role (can use /appoint and /add_team)",
    roster_cap="Max players allowed on a team",
)
async def setup_cmd(
    interaction: discord.Interaction,
    commitment_channel: discord.TextChannel = None,
    log_channel: discord.TextChannel = None,
    free_agent_role: discord.Role = None,
    head_coach_role: discord.Role = None,
    asst_coach_role: discord.Role = None,
    staff_role: discord.Role = None,
    roster_cap: app_commands.Range[int, 1, 999] = None,
):
    if not interaction.user.guild_permissions.administrator:
        return await interaction.response.send_message("❌ Administrators only.", ephemeral=True)

    if roster_cap is not None:
        set_setting("roster_cap", roster_cap)

    given = {
        "commitment_channel": commitment_channel,
        "log_channel": log_channel,
        "free_agent_role": free_agent_role,
        "head_coach_role": head_coach_role,
        "asst_coach_role": asst_coach_role,
        "staff_role": staff_role,
    }
    for key, obj in given.items():
        if obj is not None:
            set_setting(key, obj.id)

    guild = interaction.guild

    def show(key, kind):
        v = get_setting(key)
        if not v:
            return "*not set*"
        return f"<#{v}>" if kind == "ch" else f"<@&{v}>"

    # sanity checks on role hierarchy
    me = guild.me
    managed = [guild.get_role(r) for r in list(TEAMS) + TRANSFER_ROLE_IDS + [NO_TRANSFERS_ROLE_ID, get_setting("free_agent_role"), NO_TEAM_ROLE_ID] if r]
    too_high = [r.name for r in managed if r and r >= me.top_role]
    missing_ids = [str(r) for r in list(TEAMS) + TRANSFER_ROLE_IDS + [NO_TRANSFERS_ROLE_ID] if not guild.get_role(r)]

    lines = [
        f"**Commitment channel:** {show('commitment_channel', 'ch')}",
        f"**Log channel:** {show('log_channel', 'ch')}",
        f"**Free Agent role:** {show('free_agent_role', 'role')}",
        f"**Head Coach role:** {show('head_coach_role', 'role')}",
        f"**Asst. Coach role:** {show('asst_coach_role', 'role')}",
        f"**Staff role:** {show('staff_role', 'role')}",
        f"**Roster cap:** {roster_max()} players per team",
        "",
        f"**Teams configured:** {len(TEAMS)}",
        f"**Transfer roles:** {len(TRANSFER_ROLE_IDS)} (+ no-transfers role)",
    ]
    if too_high:
        lines.append(f"\n⚠️ My role is not above: {', '.join(too_high)}. Drag my role higher.")
    if missing_ids:
        lines.append(f"\n⚠️ Role IDs not found in this server: {', '.join(missing_ids)}")
    if not too_high and not missing_ids:
        lines.append("\n✅ Role hierarchy and IDs look good.")
    if roster_cap is not None or any(v is not None for v in given.values()):
        lines.insert(0, "✅ Settings saved.\n")
    await interaction.response.send_message(
        embed=plain_embed(guild, "Bot setup", "\n".join(lines)), ephemeral=True)


# ---------- /appoint ----------
@bot.tree.command(name="appoint", description="(Staff) Appoint someone as Head Coach / Asst. Coach of a team")
@app_commands.guild_only()
@app_commands.describe(
    user="The person to appoint (they don't need to be on the team yet)",
    team="The team they will coach",
    position="Head Coach or Asst. Coach (default: Head Coach)",
)
@app_commands.choices(position=[
    app_commands.Choice(name="Head Coach", value="head"),
    app_commands.Choice(name="Asst. Coach", value="asst"),
])
async def appoint(
    interaction: discord.Interaction,
    user: discord.Member,
    team: discord.Role,
    position: app_commands.Choice[str] = None,
):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild

    if not is_staff(interaction.user):
        return await interaction.followup.send("❌ Only staff can use this command.", ephemeral=True)
    if team.id not in TEAMS:
        return await interaction.followup.send("❌ That role is not a team. Add it with `/add_team` first.", ephemeral=True)

    hc_id, ac_id = get_setting("head_coach_role"), get_setting("asst_coach_role")
    hc_role, ac_role = guild.get_role(hc_id) if hc_id else None, guild.get_role(ac_id) if ac_id else None
    if not (hc_role and ac_role):
        return await interaction.followup.send(
            "❌ Coach roles aren't set. Run `/setup head_coach_role:… asst_coach_role:…` first.", ephemeral=True)

    is_head = position is None or position.value == "head"
    new_role, other_role = (hc_role, ac_role) if is_head else (ac_role, hc_role)
    title = "Head Coach" if is_head else "Asst. Coach"

    # Replace whoever currently holds this position on the team.
    heads, assts = team_staff(team)
    replaced = [m for m in (heads if is_head else assts) if m.id != user.id]
    for m in replaced:
        await m.remove_roles(new_role, reason=f"TCA Bot /appoint (replaced by {user.name})")

    # Move the person onto the team: drop old team(s) and Free Agent, add the new team.
    old_ids = [rid for rid in current_team_ids({r.id for r in user.roles}) if rid != team.id]
    old_roles = [r for r in (guild.get_role(i) for i in old_ids) if r]
    if old_roles:
        await user.remove_roles(*old_roles, reason="TCA Bot /appoint (moved to new team)")
    fa_id = get_setting("free_agent_role")
    fa_role = guild.get_role(fa_id) if fa_id else None
    if fa_role and fa_role in user.roles:
        await user.remove_roles(fa_role, reason="TCA Bot /appoint")
    nt_id = NO_TEAM_ROLE_ID
    nt_role = guild.get_role(nt_id) if nt_id else None
    if nt_role and nt_role in user.roles:
        await user.remove_roles(nt_role, reason="TCA Bot /appoint")
    if team not in user.roles:
        await user.add_roles(team, reason=f"TCA Bot /appoint by {interaction.user.name}")

    # One coach role per person (e.g. promoting an AC to HC).
    if other_role in user.roles:
        await user.remove_roles(other_role, reason="TCA Bot /appoint")
    if new_role not in user.roles:
        await user.add_roles(new_role, reason=f"TCA Bot /appoint by {interaction.user.name}")

    add_history("appoint", user, old_roles[0].id if old_roles else None, team.id)

    lines = [f"{user.mention} `{user.name}` has been appointed **{title}** of {team.mention}!"]
    if old_roles:
        lines.append(f"Previously on {', '.join(r.mention for r in old_roles)}.")
    if replaced:
        lines.append(f"Replaces {', '.join(m.mention for m in replaced)}.")
    lines += ["", f"📁 **roster** {len(team.members)}/{roster_max()}"]
    await send_to(guild, "commitment_channel", build_embed(guild, team, interaction.user, lines))
    await send_to(guild, "log_channel", plain_embed(
        guild, "Appointment logged",
        f"**Player:** {user.mention} (`{user.name}` / `{user.id}`)\n"
        f"**Position:** {title}\n**Team:** {team.mention}\n"
        f"**By:** {interaction.user.mention}"
        + (f"\n**Previous team:** {', '.join(r.mention for r in old_roles)}" if old_roles else "")
        + (f"\n**Replaced:** {', '.join(m.mention for m in replaced)}" if replaced else ""),
        0x5865F2))
    await interaction.followup.send(f"✅ {user.mention} is now {title} of {team.mention}.", ephemeral=True)


# ---------- /disband ----------
class DisbandConfirm(discord.ui.View):
    def __init__(self, staff_member, team):
        super().__init__(timeout=60)
        self.staff_member, self.team = staff_member, team

    async def interaction_check(self, interaction: discord.Interaction):
        if interaction.user.id != self.staff_member.id:
            await interaction.response.send_message("Only the staff member who ran the command can confirm.", ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Confirm disband", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="⏳ Disbanding...", view=None)
        guild, team = interaction.guild, self.team

        hc_id, ac_id = get_setting("head_coach_role"), get_setting("asst_coach_role")
        coach_roles = [r for r in (guild.get_role(hc_id) if hc_id else None, guild.get_role(ac_id) if ac_id else None) if r]
        fa_id = get_setting("free_agent_role")
        fa_role = guild.get_role(fa_id) if fa_id else None
        tr_role = guild.get_role(DISBAND_TRANSFER_ROLE_ID)
        nt_id = NO_TEAM_ROLE_ID
        nt_role = guild.get_role(nt_id) if nt_id else None
        no_tr_role = guild.get_role(NO_TRANSFERS_ROLE_ID)

        members = list(team.members)
        heads, assts = team_staff(team)
        done, failed = 0, []
        for m in members:
            try:
                to_remove = [team] + [r for r in coach_roles if r in m.roles]
                await m.remove_roles(*to_remove, reason=f"TCA Bot /disband by {interaction.user.name}")
                to_add = [r for r in (fa_role, tr_role, nt_role) if r and r not in m.roles]
                if to_add:
                    await m.add_roles(*to_add, reason="TCA Bot /disband")
                if no_tr_role and no_tr_role in m.roles:
                    await m.remove_roles(no_tr_role, reason="TCA Bot /disband (given 1 transfer)")
                done += 1
            except discord.HTTPException as e:
                print(f"Disband failed for {m} ({m.id}): {e!r}")
                failed.append(m)

        embed = discord.Embed(
            title=f"🚫  {team.name} has been disbanded",
            description=f"{team.mention} is no longer active. All players have been released.",
            colour=discord.Colour(0xED4245),
            timestamp=discord.utils.utcnow(),
        )
        embed.set_author(name=EMBED_AUTHOR, icon_url=guild.icon.url if guild.icon else None)
        logo = team_logo(team)
        if logo:
            embed.set_thumbnail(url=logo)
        embed.add_field(name="Players released", value=f"**{done}**", inline=True)
        embed.add_field(name="Disbanded by", value=interaction.user.mention, inline=True)
        embed.add_field(name="Roster", value=f"0/{roster_max()}", inline=True)
        embed.add_field(name="Head Coach", value=mention_list(heads, 1000), inline=True)
        embed.add_field(name="Asst. Coach", value=mention_list(assts, 1000), inline=True)
        perks = []
        if fa_role:
            perks.append(f"• {fa_role.mention}")
        if tr_role:
            perks.append(f"• {tr_role.mention}")
        if nt_role:
            perks.append(f"• {nt_role.mention}")
        if perks:
            embed.add_field(name="Released players receive", value="\n".join(perks), inline=False)
        embed.set_footer(text=f"Action by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)
        await send_to(guild, "commitment_channel", embed)
        await send_to(guild, "log_channel", plain_embed(
            guild, "Team disbanded",
            f"**Team:** {team.mention}\n**By:** {interaction.user.mention}\n**Removed:** {done}/{len(members)}\n"
            f"**Players:** {mention_list(members, 2500)}"
            + (f"\n**Failed:** {mention_list(failed, 500)}" if failed else ""), 0xED4245))

        msg = f"✅ Disbanded {team.mention}. Removed {done}/{len(members)} member(s)."
        if failed:
            msg += f"\n⚠️ Couldn't update: {mention_list(failed, 500)} (check my role is above theirs)."
        await interaction.edit_original_response(content=msg)

    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(content="Cancelled. Nothing was changed.", view=None)


@bot.tree.command(name="disband", description="(Staff) Remove every player and the coaches from a team")
@app_commands.guild_only()
@app_commands.describe(team="The team to disband")
async def disband(interaction: discord.Interaction, team: discord.Role):
    if not is_staff(interaction.user):
        return await interaction.response.send_message("❌ Only staff can use this command.", ephemeral=True)
    if team.id not in TEAMS:
        return await interaction.response.send_message("❌ That role is not a team.", ephemeral=True)
    count = len(team.members)
    if count == 0:
        return await interaction.response.send_message(f"❌ {team.mention} has no members.", ephemeral=True)
    await interaction.response.send_message(
        f"⚠️ Disband {team.mention}? This removes the team role and any Head/Asst. Coach role from "
        f"**{count}** member(s). Press confirm within 60 seconds.",
        view=DisbandConfirm(interaction.user, team), ephemeral=True)


# ---------- /add_team and /remove_team ----------
@bot.tree.command(name="add_team", description="(Staff) Add a new team to the league")
@app_commands.guild_only()
@app_commands.describe(
    team="The team's role (@role)",
    emoji="The team's emoji (paste it, custom server emoji works)",
    logo_url="Optional logo image URL (defaults to the emoji image, then the role icon)",
)
async def add_team(interaction: discord.Interaction, team: discord.Role, emoji: str, logo_url: str = None):
    await interaction.response.defer(ephemeral=True)
    if not is_staff(interaction.user):
        return await interaction.followup.send("❌ Only staff can use this command.", ephemeral=True)
    if team.is_default() or team.managed:
        return await interaction.followup.send("❌ That role can't be used as a team.", ephemeral=True)
    if team.id in TEAMS:
        return await interaction.followup.send(f"❌ {team.mention} is already a team.", ephemeral=True)
    if team >= interaction.guild.me.top_role:
        return await interaction.followup.send(
            f"❌ My role must be above {team.mention} so I can assign it. Move my role higher first.", ephemeral=True)

    emoji = emoji.strip()
    parsed = discord.PartialEmoji.from_str(emoji)
    logo = logo_url.strip() if logo_url else None
    if not logo and parsed.is_custom_emoji():
        logo = f"{parsed.url}?size=256"
    if logo and not logo.startswith(("http://", "https://")):
        return await interaction.followup.send("❌ The logo URL must start with http:// or https://", ephemeral=True)

    save_team(team.id, logo, emoji)
    await send_to(interaction.guild, "log_channel", plain_embed(
        interaction.guild, "Team added",
        f"{emoji} {team.mention} was added by {interaction.user.mention}.", 0x57F287))
    embed = build_embed(interaction.guild, team, interaction.user, [f"{emoji} {team.mention} has been added to the league!"])
    await interaction.followup.send(f"✅ Added {emoji} {team.mention}. Teams in league: **{len(TEAMS)}**.", embed=embed, ephemeral=True)


@bot.tree.command(name="remove_team", description="(Staff) Remove a team that was added with /add_team")
@app_commands.guild_only()
@app_commands.describe(team="The team role to remove from the bot's team list")
async def remove_team(interaction: discord.Interaction, team: discord.Role):
    await interaction.response.defer(ephemeral=True)
    if not is_staff(interaction.user):
        return await interaction.followup.send("❌ Only staff can use this command.", ephemeral=True)
    if not delete_saved_team(team.id):
        return await interaction.followup.send(
            "❌ That team wasn't added with `/add_team`. Teams from the file's TEAMS list must be removed by editing the file.",
            ephemeral=True)
    await interaction.followup.send(f"✅ {team.mention} removed from the team list (the role itself is untouched).", ephemeral=True)


# ---------- /qbb ----------
@bot.tree.command(name="qbb", description="Post a QBB: tag the other player and share the server code")
@app_commands.guild_only()
@app_commands.describe(opponent="The player you're playing with", server_code="The code to join your server")
async def qbb(interaction: discord.Interaction, opponent: discord.Member, server_code: app_commands.Range[str, 1, 100]):
    now = int(discord.utils.utcnow().timestamp())
    cooldown = QBB_COOLDOWN_MINUTES * 60
    ready_at = get_qbb_last() + cooldown
    if now < ready_at:
        return await interaction.response.send_message(
            f"⏳ A QBB was posted recently. The next one can be posted <t:{ready_at}:R> (<t:{ready_at}:t>).",
            ephemeral=True)
    if opponent.bot:
        return await interaction.response.send_message("❌ Pick a real player, not a bot.", ephemeral=True)
    if opponent.id == interaction.user.id:
        return await interaction.response.send_message("❌ You can't QBB yourself.", ephemeral=True)

    code = server_code.strip().replace("`", "")
    if not code:
        return await interaction.response.send_message("❌ Enter a server code.", ephemeral=True)

    guild = interaction.guild
    next_at = now + cooldown
    embed = discord.Embed(
        title="🏈  QBB",
        description=f"{interaction.user.mention} vs {opponent.mention}",
        colour=discord.Colour(0x5865F2),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(name=EMBED_AUTHOR, icon_url=guild.icon.url if guild.icon else None)
    embed.add_field(name="Posted by", value=interaction.user.mention, inline=True)
    embed.add_field(name="Playing with", value=opponent.mention, inline=True)
    embed.add_field(name="Server code", value=f"```{code}```", inline=False)
    embed.add_field(name="Next QBB can be posted", value=f"<t:{next_at}:R>", inline=False)
    embed.set_footer(text=f"Posted by {interaction.user.name}", icon_url=interaction.user.display_avatar.url)

    channel = guild.get_channel(QBB_CHANNEL_ID)
    if channel is None:
        return await interaction.response.send_message(
            "❌ I can't find the QBB channel. Check `QBB_CHANNEL_ID` and my permissions.", ephemeral=True)
    ping_role = guild.get_role(QBB_PING_ROLE_ID)
    content = f"{ping_role.mention + ' ' if ping_role else ''}{opponent.mention}"

    await interaction.response.defer(ephemeral=True)
    set_qbb_last(now)  # claim the cooldown first so two people can't post at the same moment
    try:
        await channel.send(
            content=content, embed=embed,
            allowed_mentions=discord.AllowedMentions(users=[opponent], roles=[ping_role] if ping_role else False))
    except discord.HTTPException as e:
        set_qbb_last(0)
        print(f"QBB post failed: {e!r}")
        return await interaction.followup.send(
            "❌ I couldn't post in the QBB channel. Check I can view it, send messages and embed links.", ephemeral=True)
    await interaction.followup.send(f"✅ Your QBB was posted in {channel.mention}.", ephemeral=True)


# ---------- errors / lifecycle ----------
@bot.tree.error
async def on_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    print(f"Command error: {error!r}")
    msg = "❌ Something went wrong. Make sure my role is above the team roles and I have Manage Roles."
    if interaction.response.is_done():
        await interaction.followup.send(msg, ephemeral=True)
    else:
        await interaction.response.send_message(msg, ephemeral=True)


@bot.event
async def on_ready():
    print(f"Logged in as {bot.user} ({bot.user.id})")


if __name__ == "__main__":
    token = os.environ.get("DISCORD_TOKEN")
    if not token:
        sys.exit("Set the DISCORD_TOKEN environment variable first.")

    if len(sys.argv) > 1 and sys.argv[1] == "roles":
        helper = discord.Client(intents=discord.Intents.default())

        @helper.event
        async def on_ready():
            guild = helper.get_guild(GUILD_ID)
            for r in sorted(guild.roles, key=lambda r: -r.position):
                print(f"{r.id}  {r.name}")
            await helper.close()

        helper.run(token)
    else:
        bot.run(token)
