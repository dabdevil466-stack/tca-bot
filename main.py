"""
TCA Bot - /commit and /transfer for a Discord league server.

Setup:
    pip install -U discord.py
    1. Fill in the CONFIG section below (run `python tca_bot.py roles` to print role IDs).
    2. Set your bot token:   export DISCORD_TOKEN=...      (Windows: set DISCORD_TOKEN=...)
    3. Run:                  python tca_bot.py

Discord Developer Portal: Bot tab -> turn on "Server Members Intent".
Invite with scopes `bot` + `applications.commands` and permissions Manage Roles, Send Messages, Embed Links.
In Server Settings -> Roles, drag the bot's role ABOVE every team role and the Free Agent role.
"""
import json
import os
import sys
from pathlib import Path

import discord
from discord import app_commands

# ============================== CONFIG ==============================
GUILD_ID = 1452421728163594263                       # your server ID
COMMITMENT_CHANNEL_ID = 1452426774649503805          # channel where commit/transfer embeds are posted
FREE_AGENT_ROLE_ID = 1452799920120660138             # role removed when someone commits (0 = none)
REQUIRE_FREE_AGENT_TO_COMMIT = True

EMBED_AUTHOR = "TCA S1 | 5s"
ROSTER_MAX = 999
TRANSFERS_PER_PLAYER = None        # None = infinite, or a number like 1

# One entry per team:  role_id: "logo image URL"  (use None to fall back to the role icon)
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

DATA_FILE = Path(__file__).with_name("transfers.json")


# ---------- rules (pure logic) ----------
def current_team_ids(member_role_ids):
    return [rid for rid in TEAMS if rid in member_role_ids]


def check_commit(member_role_ids, target_id, roster_count):
    """Returns an error string, or None if the commit is allowed."""
    if target_id not in TEAMS:
        return "That role is not a team. Pick a team from the list."
    current = current_team_ids(member_role_ids)
    if current:
        if target_id in current:
            return "You are already on that team."
        return "You are already on a team. Use `/transfer` to switch teams."
    if REQUIRE_FREE_AGENT_TO_COMMIT and FREE_AGENT_ROLE_ID and FREE_AGENT_ROLE_ID not in member_role_ids:
        return "Only free agents can use `/commit`."
    if roster_count >= ROSTER_MAX:
        return "That team's roster is full."
    return None


def check_transfer(member_role_ids, target_id, roster_count, transfers_used):
    """Returns (error, from_role_id). error is None if allowed."""
    if target_id not in TEAMS:
        return "That role is not a team. Pick a team from the list.", None
    current = current_team_ids(member_role_ids)
    if not current:
        return "You are not on a team. Use `/commit` to sign with one.", None
    if target_id in current:
        return "You are already on that team.", None
    if TRANSFERS_PER_PLAYER is not None and transfers_used >= TRANSFERS_PER_PLAYER:
        return "You have no transfers left.", None
    if roster_count >= ROSTER_MAX:
        return "That team's roster is full.", None
    return None, current[0]


def transfers_left_label(transfers_used):
    if TRANSFERS_PER_PLAYER is None:
        return "infinite"
    return str(max(0, TRANSFERS_PER_PLAYER - transfers_used))


# ---------- tiny JSON store for transfers used ----------
def _load():
    try:
        return json.loads(DATA_FILE.read_text())
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def get_transfers_used(user_id):
    return _load().get(str(user_id), 0)


def add_transfer(user_id):
    data = _load()
    data[str(user_id)] = data.get(str(user_id), 0) + 1
    DATA_FILE.write_text(json.dumps(data, indent=2))


# ---------- embeds ----------
def build_embed(guild, role, user, lines):
    embed = discord.Embed(
        title=role.name,
        description="\n".join(f"> {l}" if l else ">" for l in lines),
        colour=role.colour if role.colour.value else discord.Colour(0x2B2D31),
        timestamp=discord.utils.utcnow(),
    )
    embed.set_author(name=EMBED_AUTHOR, icon_url=guild.icon.url if guild.icon else None)
    embed.set_footer(text=f"Action by {user.name}", icon_url=user.display_avatar.url)
    logo = TEAMS.get(role.id) or (role.icon.url if role.icon else None)
    if logo:
        embed.set_thumbnail(url=logo)
    return embed


async def post_to_commitment_channel(guild, embed):
    channel = guild.get_channel(COMMITMENT_CHANNEL_ID)
    if channel is not None:
        await channel.send(embed=embed)


# ---------- bot ----------
intents = discord.Intents.default()
intents.members = True  # privileged: enable "Server Members Intent" in the Developer Portal


class TCABot(discord.Client):
    def __init__(self):
        super().__init__(intents=intents)
        self.tree = app_commands.CommandTree(self)

    async def setup_hook(self):
        guild = discord.Object(id=GUILD_ID)
        self.tree.copy_global_to(guild=guild)
        await self.tree.sync(guild=guild)


bot = TCABot()


@bot.tree.command(name="commit", description="Commit to a team as a free agent")
@app_commands.describe(team="The team you want to commit to")
async def commit(interaction: discord.Interaction, team: discord.Role):
    await interaction.response.defer(ephemeral=True)
    member, guild = interaction.user, interaction.guild
    member_ids = {r.id for r in member.roles}

    error = check_commit(member_ids, team.id, len(team.members))
    if error:
        return await interaction.followup.send(f"❌ {error}", ephemeral=True)

    await member.add_roles(team, reason="TCA Bot /commit")
    fa_role = guild.get_role(FREE_AGENT_ROLE_ID) if FREE_AGENT_ROLE_ID else None
    if fa_role and fa_role in member.roles:
        await member.remove_roles(fa_role, reason="TCA Bot /commit")

    embed = build_embed(guild, team, member, [
        f"{member.mention} `{member.name}` has committed to {team.mention}!",
        "",
        f"📁 **roster** {len(team.members)}/{ROSTER_MAX}",
    ])
    await post_to_commitment_channel(guild, embed)
    await interaction.followup.send("✅ Commitment completed successfully!", ephemeral=True)


@bot.tree.command(name="transfer", description="Transfer from your current team to a new team")
@app_commands.describe(destination_team="Select the team you want to transfer to")
async def transfer(interaction: discord.Interaction, destination_team: discord.Role):
    await interaction.response.defer(ephemeral=True)
    member, guild = interaction.user, interaction.guild
    member_ids = {r.id for r in member.roles}
    used = get_transfers_used(member.id)

    error, from_id = check_transfer(member_ids, destination_team.id, len(destination_team.members), used)
    if error:
        return await interaction.followup.send(f"❌ {error}", ephemeral=True)

    from_role = guild.get_role(from_id)
    await member.remove_roles(from_role, reason="TCA Bot /transfer")
    await member.add_roles(destination_team, reason="TCA Bot /transfer")
    add_transfer(member.id)

    embed = build_embed(guild, destination_team, member, [
        f"{member.mention} `{member.name}` has transferred from {from_role.mention} to {destination_team.mention}!",
        "",
        f"📁 **roster** {len(destination_team.members)}/{ROSTER_MAX} | 🔵 transfers left {transfers_left_label(used + 1)}",
    ])
    await post_to_commitment_channel(guild, embed)
    await interaction.followup.send("✅ Transfer completed successfully!", ephemeral=True)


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
        # Helper: print every role name + ID, then exit.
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
