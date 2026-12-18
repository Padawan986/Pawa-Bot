import discord
from discord.ext import commands, tasks
from discord import app_commands
import yt_dlp
import asyncio
import json
import os
import random
import re
import shutil
import time
import requests
import base64
from PIL import Image, ImageFilter, ImageDraw, ImageOps
import io
from dotenv import load_dotenv
from datetime import datetime, timedelta
from aiohttp import web
from gtts import gTTS

load_dotenv()

try:
    asyncio.set_event_loop_policy(asyncio.DefaultEventLoopPolicy())
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
except: pass

intents = discord.Intents.all()
bot = commands.Bot(command_prefix='!', intents=intents, help_command=None)

def clean_embed(title=None, description=None):
    return discord.Embed(title=title, description=description, color=discord.Color.from_str("#2B2D31"))

OWNER_IDS = [1216316535006691348, 1304449108177588286]

def owner_only():
    async def predicate(interaction: discord.Interaction) -> bool:
        if interaction.user.id not in OWNER_IDS:
            raise app_commands.CheckFailure()
        return True
    return app_commands.check(predicate)

async def check_dj(interaction: discord.Interaction):
    guild_id = str(interaction.guild.id)
    if data.get(guild_id, {}).get("dj_mode", False):
        if interaction.user.id not in OWNER_IDS and not interaction.user.guild_permissions.administrator:
            return False
    return True

SOURCE_GUILD_ID = 1528072027359936666
TARGET_GUILD_ID = 1400460024144466032

async def get_or_create_forward_channel(target_guild):
    channel_name = "forwarded-1528072027359936666"
    existing = discord.utils.get(target_guild.text_channels, name=channel_name)
    if existing: return existing
    overwrites = {target_guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False), target_guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True)}
    return await target_guild.create_text_channel(channel_name, overwrites=overwrites)

async def get_or_create_voice_status_channel(target_guild):
    channel_name = "voice-status-1528072027359936666"
    existing = discord.utils.get(target_guild.text_channels, name=channel_name)
    if existing: return existing
    overwrites = {target_guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False), target_guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True)}
    return await target_guild.create_text_channel(channel_name, overwrites=overwrites)

async def update_voice_status_message():
    global db_dirty
    source_guild = bot.get_guild(SOURCE_GUILD_ID)
    target_guild = bot.get_guild(TARGET_GUILD_ID)
    if not source_guild or not target_guild: return
    try:
        status_channel = await get_or_create_voice_status_channel(target_guild)
    except: return
    voice_lines = []
    total_in_voice = 0
    for vc in source_guild.voice_channels:
        if vc.members:
            total_in_voice += len(vc.members)
            members_list = ", ".join([m.display_name for m in vc.members])
            voice_lines.append(f"**{vc.name}** ({len(vc.members)}): {members_list}")
    description = "\n".join(voice_lines) if voice_lines else "Niemand ist aktuell in einem Voice Channel."
    embed = clean_embed(title="Live Voice Status", description=description)
    embed.add_field(name="In Voice gesamt", value=str(total_in_voice), inline=True)
    embed.set_footer(text=f"Server: {source_guild.name}")
    target_data = data.get(str(TARGET_GUILD_ID), {})
    msg_id = target_data.get("voice_status_msg_id")
    if msg_id:
        try:
            msg = await status_channel.fetch_message(msg_id)
            await msg.edit(embed=embed)
            return
        except: pass
    msg = await status_channel.send(embed=embed)
    if str(TARGET_GUILD_ID) not in data: data[str(TARGET_GUILD_ID)] = {}
    data[str(TARGET_GUILD_ID)]["voice_status_msg_id"] = msg.id
    db_dirty = True

# ==========================================
# --- PAWA-LITE LIVE STATUS ---
# ==========================================
PAWA_STATUS_URL = "https://padawan985.is-a.dev/pawa-lite/status/data.js"
PAWA_STATUS_PAGE = "https://padawan985.is-a.dev/pawa-lite/status"
PAWA_WEBSITE_URL = "https://padawan985.is-a.dev/pawa-lite/"
ROBLOX_VERSION_URL = "https://weao.xyz/api/versions/current"
STATUS_WORKING_NAME = "🟢 | Working"
STATUS_DOWN_NAME = "🔴 | Not updated"
STATUS_POLL_SECONDS = 30
STATUS_LEVELS = {"online": 0, "updating": 1, "down": 2}
STATUS_EMOJIS = {"online": "🟢", "updating": "🟡", "down": "🔴"}
status_message_signatures = {}
status_last_check = None


def parse_pawa_status(raw):
    def field(source, key):
        match = re.search(rf'{key}\s*:\s*["\']([^"\']*)["\']', source)
        return match.group(1) if match else None

    services = []
    for block in re.findall(r'\{[^{}]*name\s*:[^{}]*\}', raw):
        name = field(block, "name")
        if not name:
            continue
        services.append({
            "name": name,
            "status": (field(block, "status") or "unknown").lower(),
            "note": field(block, "note") or "",
        })

    incidents = []
    for block in re.findall(r'\{[^{}]*title\s*:[^{}]*\}', raw):
        incidents.append({
            "title": field(block, "title") or "Unknown",
            "state": (field(block, "state") or "investigating").lower(),
            "date": field(block, "date") or "",
            "text": field(block, "text") or "",
        })

    return {
        "updated": field(raw, "updated") or "",
        "version": field(raw, "version") or "",
        "latest_supported_roblox_version": field(raw, "latestSupportedRobloxVersion") or "",
        "notice": field(raw, "notice") or "",
        "services": services,
        "incidents": incidents,
    }


def fetch_pawa_status():
    response = requests.get(f"{PAWA_STATUS_URL}?t={int(time.time())}", timeout=10)
    response.raise_for_status()
    return parse_pawa_status(response.text)


async def get_pawa_status():
    try:
        return await asyncio.to_thread(fetch_pawa_status), True
    except Exception as e:
        print(f"Pawa-Lite status fetch error: {e}")
        return {"updated": "", "version": "", "latest_supported_roblox_version": "", "notice": "", "services": [], "incidents": [], "error": str(e)}, False


def fetch_roblox_version():
    response = requests.get(ROBLOX_VERSION_URL, timeout=10)
    response.raise_for_status()
    payload = response.json()
    return payload.get("Windows") or payload.get("WindowsResponse", {}).get("clientVersionUpload") or ""


async def get_roblox_version():
    try:
        return await asyncio.to_thread(fetch_roblox_version), True
    except Exception as e:
        print(f"Roblox version fetch error: {e}")
        return "", False


async def get_status_snapshot():
    global status_last_check
    status, available = await get_pawa_status()
    roblox_version, roblox_ok = await get_roblox_version()
    status_last_check = datetime.now()
    return status, available, roblox_version, roblox_ok


def roblox_support(status, roblox_version, roblox_ok):
    supported = status.get("latest_supported_roblox_version") or ""
    if not supported:
        return "Unknown", "⚪ Not configured"
    if not roblox_ok or not roblox_version:
        return "Unknown", "⚪ Unavailable"
    if supported == roblox_version:
        return "Up to date", "🟢 Up to date"
    return "Not up to date", f"🔴 Not up to date\nSupported: {supported}\nCurrent: {roblox_version}"


def is_pawa_working(status, available, roblox_version="", roblox_ok=False):
    if not available or not status.get("services"):
        return False
    if not all(s["status"] == "online" for s in status["services"]):
        return False
    supported = status.get("latest_supported_roblox_version") or ""
    if supported and (not roblox_ok or not roblox_version or supported != roblox_version):
        return False
    return True


def fit_field(value, limit=1024):
    return value if len(value) <= limit else value[:limit - 1] + "…"


def relative_check(moment):
    seconds = max(0, int((datetime.now() - moment).total_seconds()))
    if seconds < 5:
        return "just now"
    if seconds < 60:
        return f"{seconds} seconds ago"
    minutes = seconds // 60
    if minutes < 60:
        return f"{minutes} minute{'s' if minutes != 1 else ''} {seconds % 60}s ago"
    hours = minutes // 60
    return f"{hours} hour{'s' if hours != 1 else ''} {minutes % 60}m ago"


class StatusLinksView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.add_item(discord.ui.Button(label="Status Page", style=discord.ButtonStyle.link, url=PAWA_STATUS_PAGE, row=0))
        self.add_item(discord.ui.Button(label="Website", style=discord.ButtonStyle.link, url=PAWA_WEBSITE_URL, row=0))


def build_status_embed(status, available, roblox_version="", roblox_ok=False):
    working = is_pawa_working(status, available, roblox_version, roblox_ok)
    support_state, _ = roblox_support(status, roblox_version, roblox_ok)

    bullets = []
    if status.get("version"):
        bullets.append(f"• **Version:** {fit_field(status['version'], 60)}")
    bullets.append(f"• **Roblox Version:** `{fit_field(roblox_version or 'Unavailable', 60)}`")
    bullets.append(f"• **Roblox Support:** {support_state}")
    embed = clean_embed(
        title=f"{'🟢' if working else '🔴'} {'Working' if working else 'Not updated'}",
        description="\n".join(bullets),
    )

    service_lines = []
    if available:
        for service in status["services"]:
            emoji = STATUS_EMOJIS.get(service["status"], "⚪")
            line = f"{emoji} {service['name']}"
            if service["status"] != "online" and service["note"]:
                line += f" — {service['note']}"
            service_lines.append(fit_field(line))
    if not service_lines:
        service_lines = ["⚪ No service data available"]
    embed.add_field(name="Services", value="\n".join(service_lines), inline=False)

    if support_state == "Not up to date":
        embed.add_field(
            name="Version check",
            value=f"Supported: `{status.get('latest_supported_roblox_version') or 'unknown'}`\nCurrent: `{roblox_version or 'unknown'}`",
            inline=False,
        )
    if status.get("notice"):
        embed.add_field(name="Notice", value=fit_field(status["notice"]), inline=False)
    if available:
        for incident in status["incidents"][:3]:
            value = incident["state"].capitalize()
            if incident["text"]:
                value += f" — {incident['text']}"
            embed.add_field(name=f"Incident: {incident['title']}", value=fit_field(value), inline=False)
    else:
        embed.add_field(
            name="Error",
            value="Could not reach the status page. The channel is marked as not updated until it is reachable again.",
            inline=False,
        )

    moment = status_last_check or datetime.now()
    embed.set_footer(text=f"Auto-updated · Last check: {relative_check(moment)}")
    return embed


async def get_or_create_status_channel(guild):
    global db_dirty
    guild_id = str(guild.id)
    channel = None
    saved_id = data.get(guild_id, {}).get("status_channel_id")
    if saved_id:
        try:
            channel = guild.get_channel(int(saved_id))
        except (TypeError, ValueError):
            channel = None
    if channel is None:
        for candidate in guild.text_channels:
            if candidate.name in (STATUS_WORKING_NAME, STATUS_DOWN_NAME):
                channel = candidate
                break
    if channel is None:
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=True, send_messages=False),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True),
        }
        channel = await guild.create_text_channel(STATUS_WORKING_NAME, overwrites=overwrites, reason="Pawa-Lite status channel")

    if guild_id not in data:
        data[guild_id] = {}
    if data[guild_id].get("status_channel_id") != str(channel.id):
        data[guild_id]["status_channel_id"] = str(channel.id)
        db_dirty = True
    return channel


async def refresh_status(guild, status=None, available=None, roblox_version="", roblox_ok=False, force=False):
    global db_dirty
    if status is None:
        status, available, roblox_version, roblox_ok = await get_status_snapshot()

    channel = await get_or_create_status_channel(guild)
    expected_name = STATUS_WORKING_NAME if is_pawa_working(status, available, roblox_version, roblox_ok) else STATUS_DOWN_NAME
    if channel.name != expected_name:
        await channel.edit(name=expected_name, reason="Pawa-Lite status changed")

    embed = build_status_embed(status, available, roblox_version, roblox_ok)
    check_stamp = int((status_last_check or datetime.now()).timestamp())
    signature = json.dumps(status, sort_keys=True) + f"|{available}|{roblox_version}|{roblox_ok}|{check_stamp}"
    view = StatusLinksView()
    guild_id = str(guild.id)
    message = None
    saved_msg_id = data[guild_id].get("status_msg_id")
    if saved_msg_id:
        try:
            message = await channel.fetch_message(int(saved_msg_id))
        except (TypeError, ValueError, discord.HTTPException):
            message = None

    if message is not None:
        if force or status_message_signatures.get(guild_id) != signature:
            await message.edit(embed=embed, view=view)
    else:
        message = await channel.send(embed=embed, view=view)
        data[guild_id]["status_msg_id"] = str(message.id)
        db_dirty = True
    status_message_signatures[guild_id] = signature
    return channel


@tasks.loop(seconds=STATUS_POLL_SECONDS)
async def status_task():
    status, available, roblox_version, roblox_ok = await get_status_snapshot()
    for guild in bot.guilds:
        guild_id = str(guild.id)
        saved_id = data.get(guild_id, {}).get("status_channel_id")
        has_channel = False
        if saved_id:
            try:
                has_channel = guild.get_channel(int(saved_id)) is not None
            except (TypeError, ValueError):
                pass
        if not has_channel:
            has_channel = any(ch.name in (STATUS_WORKING_NAME, STATUS_DOWN_NAME) for ch in guild.text_channels)
        if not has_channel:
            continue
        try:
            await refresh_status(guild, status, available, roblox_version, roblox_ok)
        except Exception as e:
            print(f"Pawa-Lite status update failed in {guild.name}: {e}")


@status_task.before_loop
async def before_status_task():
    await bot.wait_until_ready()


db_dirty = False
data = {}

def load_db():
    token = os.getenv("GITHUB_TOKEN")
    repo = os.getenv("GITHUB_REPO")
    if not token or not repo: return
    try:
        url = f"https://api.github.com/repos/{repo}/contents/"
        headers = {"Authorization": f"token {token}"}
        r = requests.get(url, headers=headers)
        if r.status_code == 200:
            for file in r.json():
                if file["name"].endswith("-db.json"):
                    data.update(requests.get(file["download_url"]).json())
            print(f"Loaded {len(data)} server databases from GitHub!")
    except Exception as e:
        print(f"Error loading from GitHub: {e}")

def save_and_sync():
    global db_dirty
    token = os.getenv("GITHUB_TOKEN")
    repo = os.getenv("GITHUB_REPO")
    if not token or not repo: return
    try:
        for guild_id, guild_data in data.items():
            guild = bot.get_guild(int(guild_id))
            if guild:
                safe_name = "".join(c for c in guild.name if c.isalnum() or c in (' ', '-', '_')).rstrip().replace(" ", "_")
                filename = f"{safe_name}-db.json"
            else:
                filename = f"{guild_id}-db.json"
            content = json.dumps({guild_id: guild_data}, indent=4)
            with open(filename, "w") as f: f.write(content)
            api_url = f"https://api.github.com/repos/{repo}/contents/{filename}"
            headers = {"Authorization": f"token {token}"}
            r_get = requests.get(api_url, headers=headers)
            sha = r_get.json().get("sha") if r_get.status_code == 200 else None
            requests.put(api_url, headers=headers, json={"message": f"Auto-Sync {filename}", "content": base64.b64encode(content.encode("utf-8")).decode("utf-8"), "sha": sha})
        db_dirty = False
        print("All server databases synced to GitHub!")
    except Exception as e:
        print(f"GitHub Sync Error: {e}")

@tasks.loop(minutes=5)
async def backup_task():
    if db_dirty: save_and_sync()

ytdl_format_options = {'format': 'bestaudio/best', 'quiet': True, 'no_warnings': True, 'default_search': 'auto', 'source_address': '0.0.0.0', 'noplaylist': False}
ffmpeg_options = {'before_options': '-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5', 'options': '-vn'}
ytdl = yt_dlp.YoutubeDL(ytdl_format_options)

class YTDLSource(discord.PCMVolumeTransformer):
    def __init__(self, source, *, data, volume=0.5):
        super().__init__(source, volume)
        self.data = data
        self.title = data.get('title')
    @classmethod
    async def from_url(cls, search, *, loop=None, stream=True):
        loop = loop or asyncio.get_event_loop()
        if "open.spotify.com/track/" in search:
            try:
                r = requests.get(f"https://open.spotify.com/oembed?url={search}")
                if r.status_code == 200:
                    search = f"ytsearch:{r.json().get('title')} {r.json().get('artist_name', '')}"
            except: pass
        data = await loop.run_in_executor(None, lambda: ytdl.extract_info(search, download=not stream))
        if 'entries' in data:
            sources = []
            for entry in data['entries']:
                if entry:
                    sources.append(cls(discord.FFmpegPCMAudio(entry['url'] if stream else ytdl.prepare_filename(entry), **ffmpeg_options), data=entry))
            return sources
        return cls(discord.FFmpegPCMAudio(data['url'] if stream else ytdl.prepare_filename(data), **ffmpeg_options), data=data)

queues = {}
music_history = {}

def check_queue(guild_id, channel):
    if guild_id in queues and queues[guild_id]:
        next_source = queues[guild_id].pop(0)
        guild = bot.get_guild(guild_id)
        if guild and guild.voice_client:
            guild.voice_client.play(next_source, after=lambda e: check_queue(guild_id, channel))
            if guild_id not in music_history: music_history[guild_id] = []
            music_history[guild_id].append(next_source.title)
            if len(music_history[guild_id]) > 5: music_history[guild_id].pop(0)
            asyncio.run_coroutine_threadsafe(channel.send(embed=clean_embed(description=f"Now playing: **{next_source.title}**")), bot.loop)

async def handle(request):
    return web.Response(text="Bot is online!")
app = web.Application()
app.add_routes([web.get('/', handle)])

async def start_webserver():
    port = int(os.getenv("PORT", 8080))
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, '0.0.0.0', port)
    await site.start()
    print(f"Keep-Alive webserver started on port {port}.")

class AppealModal(discord.ui.Modal, title='Submit Appeal'):
    def __init__(self, guild_id, action_type, reason, user_id):
        super().__init__()
        self.guild_id = guild_id; self.action_type = action_type; self.reason = reason; self.user_id = user_id
    antwort = discord.ui.TextInput(label='Why should we lift the punishment?', style=discord.TextStyle.paragraph, max_length=500)
    async def on_submit(self, interaction: discord.Interaction):
        guild = bot.get_guild(self.guild_id)
        if not guild: return
        appeals_channel = discord.utils.get(guild.text_channels, name="appeals")
        if not appeals_channel:
            overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), guild.me: discord.PermissionOverwrite(view_channel=True)}
            for role in guild.roles:
                if role.permissions.manage_messages or role.permissions.administrator:
                    overwrites[role] = discord.PermissionOverwrite(view_channel=True)
            appeals_channel = await guild.create_text_channel("appeals", overwrites=overwrites)
        embed = clean_embed(title="New Appeal")
        embed.add_field(name="User", value=f"<@{self.user_id}> ({self.user_id})", inline=False)
        embed.add_field(name="Punishment", value=self.action_type, inline=False)
        embed.add_field(name="Original Reason", value=self.reason, inline=False)
        embed.add_field(name="User's Appeal", value=self.antwort.value, inline=False)
        await appeals_channel.send(embed=embed, view=AppealDecisionView(self.user_id, self.action_type))
        await interaction.response.send_message(embed=clean_embed(description="Your appeal has been submitted successfully."), ephemeral=True)

class DMAppealButton(discord.ui.Button):
    def __init__(self, guild_id, action_type, reason, user_id):
        super().__init__(label="Submit Appeal", style=discord.ButtonStyle.success, custom_id=f"appeal_{guild_id}_{action_type}")
        self.guild_id = guild_id; self.action_type = action_type; self.reason = reason; self.user_id = user_id
    async def callback(self, interaction: discord.Interaction):
        await interaction.response.send_modal(AppealModal(self.guild_id, self.action_type, self.reason, self.user_id))

class DMAppealView(discord.ui.View):
    def __init__(self, guild_id, action_type, reason, user_id):
        super().__init__(timeout=None)
        self.add_item(DMAppealButton(guild_id, action_type, reason, user_id))

class AppealDecisionView(discord.ui.View):
    def __init__(self, user_id, action_type):
        super().__init__(timeout=None)
        self.user_id = user_id; self.action_type = action_type
    @discord.ui.button(label="Accept", style=discord.ButtonStyle.green)
    async def accept(self, interaction, button):
        if interaction.user.id not in OWNER_IDS: return
        guild = interaction.guild
        user = await bot.fetch_user(self.user_id)
        try:
            if self.action_type == "ban": await guild.unban(user)
            elif self.action_type == "timeout":
                member = guild.get_member(self.user_id)
                if member: await member.timeout(None)
            channel = guild.system_channel or guild.text_channels[0]
            invite = await channel.create_invite(max_uses=1, unique=True)
            try: await user.send(f"Your appeal has been accepted! You can rejoin here: {invite.url}")
            except: pass
            await interaction.response.edit_message(embed=clean_embed(description=f"Appeal accepted by {interaction.user.mention}."), view=None)
        except Exception as e:
            await interaction.response.send_message(f"Error: {e}", ephemeral=True)
    @discord.ui.button(label="Decline", style=discord.ButtonStyle.red)
    async def decline(self, interaction, button):
        if interaction.user.id not in OWNER_IDS: return
        user = await bot.fetch_user(self.user_id)
        try: await user.send("Your appeal has been rejected.")
        except: pass
        await interaction.response.edit_message(embed=clean_embed(description=f"Appeal rejected by {interaction.user.mention}."), view=None)

class SnakeGame:
    def __init__(self):
        self.width = 5; self.height = 5; self.snake = [(2, 2)]; self.direction = (1, 0)
        self.food = self.spawn_food(); self.game_over = False
    def spawn_food(self):
        while True:
            pos = (random.randint(0, self.width-1), random.randint(0, self.height-1))
            if pos not in self.snake: return pos
    def move(self, direction):
        if self.game_over: return
        self.direction = direction
        head = self.snake[0]
        new_head = (head[0] + direction[0], head[1] + direction[1])
        if (new_head in self.snake or new_head[0] < 0 or new_head[0] >= self.width or new_head[1] < 0 or new_head[1] >= self.height):
            self.game_over = True; return
        self.snake.insert(0, new_head)
        if new_head == self.food: self.food = self.spawn_food()
        else: self.snake.pop()
    def render_board(self):
        board = "```\n"
        for y in range(self.height):
            for x in range(self.width):
                if (x, y) in self.snake: board += "X"
                elif (x, y) == self.food: board += "O"
                else: board += "."
            board += "\n"
        return board + "```"

class SnakeView(discord.ui.View):
    def __init__(self, owner_id):
        super().__init__(timeout=120)
        self.game = SnakeGame(); self.owner_id = owner_id
    async def update_game(self, interaction):
        if interaction.user.id != self.owner_id:
            return await interaction.response.send_message("This is not your game!", ephemeral=True)
        embed = clean_embed(title="Snake Game", description=self.game.render_board())
        if self.game.game_over:
            embed.add_field(name="Game Over", value=f"Final Score: {len(self.game.snake) - 1}")
            for child in self.children: child.disabled = True
        await interaction.response.edit_message(embed=embed, view=self)
    @discord.ui.button(label="Up", style=discord.ButtonStyle.primary, row=0)
    async def up(self, interaction, button): self.game.move((0, -1)); await self.update_game(interaction)
    @discord.ui.button(label="Down", style=discord.ButtonStyle.primary, row=0)
    async def down(self, interaction, button): self.game.move((0, 1)); await self.update_game(interaction)
    @discord.ui.button(label="Left", style=discord.ButtonStyle.primary, row=1)
    async def left(self, interaction, button): self.game.move((-1, 0)); await self.update_game(interaction)
    @discord.ui.button(label="Right", style=discord.ButtonStyle.primary, row=1)
    async def right(self, interaction, button): self.game.move((1, 0)); await self.update_game(interaction)

@bot.event
async def on_ready():
    print(f'MEGA BOT ONLINE: {bot.user.name}', flush=True)
    print(f"Rave audio: {RAVE_AUDIO_PATH} | present: {os.path.isfile(RAVE_AUDIO_PATH)} | ffmpeg: {shutil.which('ffmpeg')}", flush=True)
    load_db()
    try:
        synced = await bot.tree.sync()
        print(f'Synced {len(synced)} slash commands!')
    except Exception as e:
        print(f"Error syncing commands: {e}")
    bot.spam_cache = {}
    if not backup_task.is_running(): backup_task.start()
    if not status_task.is_running(): status_task.start()
    if not rave_watchdog.is_running(): rave_watchdog.start()
    bot.loop.create_task(start_webserver())
    await asyncio.sleep(5)
    await update_voice_status_message()

@bot.event
async def on_voice_state_update(member, before, after):
    if member.guild.id == SOURCE_GUILD_ID:
        await update_voice_status_message()

@bot.event
async def on_member_join(member):
    guild_id = str(member.guild.id)
    if guild_id not in data: data[guild_id] = {}
    jl_settings = data[guild_id].get("joinleave_settings", {"enabled": False, "channel_id": None})
    if jl_settings.get("enabled") and jl_settings.get("channel_id"):
        channel = member.guild.get_channel(int(jl_settings["channel_id"]))
        if channel:
            embed = clean_embed(title="Member Joined")
            embed.add_field(name="User", value=f"{member.mention} ({member.name})", inline=False)
            embed.add_field(name="Member Count", value=str(member.guild.member_count), inline=True)
            embed.set_thumbnail(url=member.display_avatar.url)
            try: await channel.send(embed=embed)
            except: pass

@bot.event
async def on_member_remove(member):
    guild_id = str(member.guild.id)
    if guild_id not in data: data[guild_id] = {}
    jl_settings = data[guild_id].get("joinleave_settings", {"enabled": False, "channel_id": None})
    if jl_settings.get("enabled") and jl_settings.get("channel_id"):
        channel = member.guild.get_channel(int(jl_settings["channel_id"]))
        if channel:
            embed = clean_embed(title="Member Left")
            embed.add_field(name="User", value=f"{member.name} ({member.id})", inline=False)
            embed.add_field(name="Member Count", value=str(member.guild.member_count), inline=True)
            embed.set_thumbnail(url=member.display_avatar.url)
            try: await channel.send(embed=embed)
            except: pass

@bot.event
async def on_message(message):
    global db_dirty
    if message.guild and message.guild.id == SOURCE_GUILD_ID and not message.author.bot:
        try:
            target_guild = bot.get_guild(TARGET_GUILD_ID)
            if target_guild:
                forward_channel = await get_or_create_forward_channel(target_guild)
                embed = clean_embed(title=f"{message.author.display_name}", description=message.content or "(No text)")
                embed.add_field(name="Channel", value=message.channel.mention, inline=True)
                embed.timestamp = message.created_at
                embed.set_footer(text=f"User ID: {message.author.id}")
                files = []
                if message.attachments:
                    for att in message.attachments[:5]:
                        try:
                            r = requests.get(att.url)
                            files.append(discord.File(io.BytesIO(r.content), filename=att.filename))
                        except: pass
                if files: await forward_channel.send(embed=embed, files=files)
                else: await forward_channel.send(embed=embed)
        except Exception as e:
            print(f"Forward error: {e}")
    if message.author.bot or not message.guild:
        await bot.process_commands(message)
        return
    guild_id = str(message.guild.id)
    user_id = str(message.author.id)
    if guild_id not in data: data[guild_id] = {}
    if "automod_settings" not in data[guild_id]:
        data[guild_id]["automod_settings"] = {"anti_link": True, "anti_spam": True}
    settings = data[guild_id]["automod_settings"]
    if settings.get("anti_link", True):
        if "discord.gg" in message.content or "http://" in message.content or "https://" in message.content:
            if message.author.id not in OWNER_IDS:
                try:
                    await message.delete()
                    await message.channel.send(embed=clean_embed(description=f"{message.author.mention}, links are not allowed here."), delete_after=3)
                except: pass
    if settings.get("anti_spam", True):
        user_msgs = bot.spam_cache.setdefault(message.author.id, [])
        user_msgs.append(datetime.now())
        if len([t for t in user_msgs if t > datetime.now() - timedelta(seconds=5)]) > 5:
            try:
                await message.author.timeout(timedelta(minutes=1), reason="Spam")
                await message.channel.send(embed=clean_embed(description=f"{message.author.mention} has been muted for spamming."), delete_after=5)
            except: pass
    if user_id.isdigit():
        if user_id not in data[guild_id]: data[guild_id][user_id] = {"balance": 0, "xp": 0, "level": 0, "warns": 0}
        user_data = data[guild_id][user_id]
        user_data["xp"] += random.randint(5, 15)
        user_data["balance"] += 1
        xp_needed = user_data["level"] * 100
        if user_data["xp"] >= xp_needed:
            user_data["level"] += 1
            user_data["xp"] -= xp_needed
            await message.channel.send(embed=clean_embed(description=f"{message.author.mention} has reached Level {user_data['level']}!"))
        db_dirty = True
    await bot.process_commands(message)

joinleave_group = app_commands.Group(name="joinleave", description="Configure join/leave tracking")

@joinleave_group.command(name="set-channel", description="Sets the channel for join/leave messages")
@owner_only()
async def jl_set_channel(interaction: discord.Interaction, channel: discord.TextChannel):
    global db_dirty
    guild_id = str(interaction.guild.id)
    if guild_id not in data: data[guild_id] = {}
    if "joinleave_settings" not in data[guild_id]: data[guild_id]["joinleave_settings"] = {"enabled": False, "channel_id": None}
    data[guild_id]["joinleave_settings"]["channel_id"] = str(channel.id)
    db_dirty = True
    await interaction.response.send_message(embed=clean_embed(title="Join/Leave Updated", description=f"Channel set to {channel.mention}"), ephemeral=True)

@joinleave_group.command(name="toggle", description="Turn join/leave tracking on or off")
@owner_only()
@app_commands.choices(state=[app_commands.Choice(name="On", value="true"), app_commands.Choice(name="Off", value="false")])
async def jl_toggle(interaction: discord.Interaction, state: app_commands.Choice[str]):
    global db_dirty
    guild_id = str(interaction.guild.id)
    if guild_id not in data: data[guild_id] = {}
    if "joinleave_settings" not in data[guild_id]: data[guild_id]["joinleave_settings"] = {"enabled": False, "channel_id": None}
    data[guild_id]["joinleave_settings"]["enabled"] = (state.value == "true")
    db_dirty = True
    embed = clean_embed(title="Join/Leave Updated")
    embed.add_field(name="Tracking", value=state.name, inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@joinleave_group.command(name="status", description="View current join/leave settings")
@owner_only()
async def jl_status(interaction: discord.Interaction):
    guild_id = str(interaction.guild.id)
    settings = data.get(guild_id, {}).get("joinleave_settings", {"enabled": False, "channel_id": None})
    embed = clean_embed(title="Join/Leave Status")
    embed.add_field(name="Enabled", value="Yes" if settings.get("enabled") else "No", inline=True)
    channel_mention = "Not set"
    if settings.get("channel_id"):
        ch = interaction.guild.get_channel(int(settings["channel_id"]))
        if ch: channel_mention = ch.mention
    embed.add_field(name="Channel", value=channel_mention, inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)

automod_group = app_commands.Group(name="automod", description="Configure AutoMod settings")

@automod_group.command(name="status", description="View current AutoMod settings")
@owner_only()
async def automod_status(interaction: discord.Interaction):
    guild_id = str(interaction.guild.id)
    settings = data.get(guild_id, {}).get("automod_settings", {"anti_link": True, "anti_spam": True})
    embed = clean_embed(title="AutoMod Status")
    embed.add_field(name="Anti-Link", value="Enabled" if settings.get("anti_link", True) else "Disabled", inline=True)
    embed.add_field(name="Anti-Spam", value="Enabled" if settings.get("anti_spam", True) else "Disabled", inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@automod_group.command(name="toggle", description="Turn AutoMod features on or off")
@owner_only()
@app_commands.choices(feature=[app_commands.Choice(name="Anti-Link", value="anti_link"), app_commands.Choice(name="Anti-Spam", value="anti_spam")])
@app_commands.choices(state=[app_commands.Choice(name="On", value="true"), app_commands.Choice(name="Off", value="false")])
async def automod_toggle(interaction: discord.Interaction, feature: app_commands.Choice[str], state: app_commands.Choice[str]):
    global db_dirty
    guild_id = str(interaction.guild.id)
    if guild_id not in data: data[guild_id] = {}
    if "automod_settings" not in data[guild_id]: data[guild_id]["automod_settings"] = {"anti_link": True, "anti_spam": True}
    data[guild_id]["automod_settings"][feature.value] = (state.value == "true")
    db_dirty = True
    embed = clean_embed(title="AutoMod Updated")
    embed.add_field(name="Feature", value=feature.name, inline=True)
    embed.add_field(name="New State", value=state.name, inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="djmode", description="Toggle DJ mode (restricts music to admins)")
@owner_only()
async def djmode(interaction: discord.Interaction):
    global db_dirty
    guild_id = str(interaction.guild.id)
    if guild_id not in data: data[guild_id] = {}
    data[guild_id]["dj_mode"] = not data[guild_id].get("dj_mode", False)
    db_dirty = True
    state = "Enabled" if data[guild_id]["dj_mode"] else "Disabled"
    await interaction.response.send_message(embed=clean_embed(title="DJ Mode Updated", description=f"DJ mode is now {state}."), ephemeral=True)

@bot.tree.command(name="admin", description="View bot settings for this server")
@owner_only()
async def admin(interaction: discord.Interaction):
    guild_id = str(interaction.guild.id)
    settings = data.get(guild_id, {})
    embed = clean_embed(title=f"Admin Settings for {interaction.guild.name}")
    embed.add_field(name="DJ Mode", value="Enabled" if settings.get("dj_mode", False) else "Disabled", inline=True)
    embed.add_field(name="Anti-Link", value="Enabled" if settings.get("automod_settings", {}).get("anti_link", True) else "Disabled", inline=True)
    embed.add_field(name="Anti-Spam", value="Enabled" if settings.get("automod_settings", {}).get("anti_spam", True) else "Disabled", inline=True)
    jl_settings = settings.get("joinleave_settings", {"enabled": False, "channel_id": None})
    embed.add_field(name="Join/Leave", value="Enabled" if jl_settings.get("enabled") else "Disabled", inline=True)
    ticket_roles = settings.get("ticket_roles", [])
    embed.add_field(name="Ticket Roles", value=str(len(ticket_roles)) if ticket_roles else "0", inline=True)
    status_channel = None
    if settings.get("status_channel_id"):
        try:
            status_channel = interaction.guild.get_channel(int(settings["status_channel_id"]))
        except (TypeError, ValueError):
            pass
    embed.add_field(name="Status Channel", value=status_channel.mention if status_channel else "Not set", inline=True)
    rave_channel = get_rave_channel(interaction.guild)
    embed.add_field(name="Rave Channel", value=rave_channel.mention if rave_channel else "Not set", inline=True)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="servers", description="Shows all servers the bot is in (Owner only)")
@owner_only()
async def servers(interaction: discord.Interaction):
    embed = clean_embed(title=f"Bot is in {len(bot.guilds)} servers")
    for guild in bot.guilds:
        embed.add_field(name=guild.name, value=f"ID: {guild.id} | Members: {guild.member_count}", inline=False)
    await interaction.response.send_message(embed=embed, ephemeral=True)

# ==========================================
# --- LOCK / UNLOCK ALL CHANNELS ---
# ==========================================
lock_group = app_commands.Group(name="lock", description="Lock channels")
unlock_group = app_commands.Group(name="unlock", description="Unlock channels")

@lock_group.command(name="all", description="Locks ALL channels for all non-admin roles and members")
@owner_only()
async def lock_all(interaction: discord.Interaction):
    global db_dirty
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    backup = {}
    locked_count = 0
    errors = []
    all_channels = []
    all_channels.extend(guild.categories)
    all_channels.extend(guild.text_channels)
    all_channels.extend(guild.voice_channels)
    for channel in all_channels:
        try:
            channel_backup = {}
            for target, overwrite in channel.overwrites.items():
                allow, deny = overwrite.pair()
                target_type = "role" if isinstance(target, discord.Role) else "member"
                channel_backup[f"{target_type}_{target.id}"] = {"allow": allow.value, "deny": deny.value}
            backup[f"{channel.type}_{channel.id}"] = channel_backup
            new_overwrites = dict(channel.overwrites)
            for target in list(new_overwrites.keys()):
                is_admin = False
                if isinstance(target, discord.Role):
                    if target.permissions.administrator or target.managed: is_admin = True
                else:
                    if target.guild_permissions.administrator or target.id in OWNER_IDS or target.id == guild.owner_id: is_admin = True
                if not is_admin:
                    if isinstance(channel, discord.TextChannel):
                        new_overwrites[target] = discord.PermissionOverwrite(view_channel=False, send_messages=False)
                    elif isinstance(channel, discord.VoiceChannel):
                        new_overwrites[target] = discord.PermissionOverwrite(view_channel=False, connect=False)
                    else:
                        new_overwrites[target] = discord.PermissionOverwrite(view_channel=False)
            everyone = guild.default_role
            if everyone not in new_overwrites:
                if isinstance(channel, discord.TextChannel):
                    new_overwrites[everyone] = discord.PermissionOverwrite(view_channel=False, send_messages=False)
                elif isinstance(channel, discord.VoiceChannel):
                    new_overwrites[everyone] = discord.PermissionOverwrite(view_channel=False, connect=False)
                else:
                    new_overwrites[everyone] = discord.PermissionOverwrite(view_channel=False)
            await channel.edit(overwrites=new_overwrites)
            locked_count += 1
        except Exception as e:
            errors.append(f"{channel.name}: {e}")
    guild_id = str(guild.id)
    if guild_id not in data: data[guild_id] = {}
    data[guild_id]["lock_backup"] = backup
    db_dirty = True
    embed = clean_embed(title="Lock All", description=f"Locked {locked_count} channels.")
    if errors: embed.add_field(name="Errors", value="\n".join(errors[:5]), inline=False)
    await interaction.followup.send(embed=embed, ephemeral=True)

@unlock_group.command(name="all", description="Unlocks all channels (restores everything exactly)")
@owner_only()
async def unlock_all(interaction: discord.Interaction):
    global db_dirty
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    guild_id = str(guild.id)
    backup = data.get(guild_id, {}).get("lock_backup", {})
    if not backup:
        embed = clean_embed(description="No lock backup found. Nothing to restore.")
        return await interaction.followup.send(embed=embed, ephemeral=True)
    restored = 0
    errors = []
    sorted_items = sorted(backup.items(), key=lambda x: not x[0].startswith("Category"))
    for channel_key, channel_backup in sorted_items:
        try:
            parts = channel_key.split("_", 1)
            actual_id = int(parts[1])
            channel = guild.get_channel(actual_id)
            if not channel: continue
            new_overwrites = dict(channel.overwrites)
            everyone = guild.default_role
            everyone_key = f"role_{everyone.id}"
            if everyone_key not in channel_backup:
                if everyone in new_overwrites: del new_overwrites[everyone]
            for target_key, perms in channel_backup.items():
                target_parts = target_key.split("_", 1)
                target_type = target_parts[0]
                target_id = int(target_parts[1])
                if target_type == "role":
                    target = guild.get_role(target_id)
                else:
                    target = guild.get_member(target_id) or await bot.fetch_user(target_id)
                if not target: continue
                allow = discord.Permissions(perms["allow"])
                deny = discord.Permissions(perms["deny"])
                overwrite = discord.PermissionOverwrite.from_pair(allow, deny)
                if overwrite.is_empty():
                    if target in new_overwrites: del new_overwrites[target]
                else:
                    new_overwrites[target] = overwrite
            await channel.edit(overwrites=new_overwrites)
            restored += 1
        except Exception as e:
            errors.append(f"{channel_key}: {e}")
    data[guild_id].pop("lock_backup", None)
    db_dirty = True
    embed = clean_embed(title="Unlock All", description=f"Restored {restored} channels.")
    if errors: embed.add_field(name="Errors", value="\n".join(errors[:5]), inline=False)
    await interaction.followup.send(embed=embed, ephemeral=True)

# ==========================================
# --- ADMIN MODERATION ---
# ==========================================
@bot.tree.command(name="ban", description="Bans a user")
@owner_only()
async def ban(interaction: discord.Interaction, member: discord.Member, reason: str = None):
    await interaction.response.defer()
    dm_embed = clean_embed(title=f"You have been banned from {interaction.guild.name}!")
    dm_embed.add_field(name="Reason", value=reason or "No reason provided", inline=False)
    try: await member.send(embed=dm_embed, view=DMAppealView(interaction.guild_id, "ban", reason or "No reason", member.id))
    except: pass
    try:
        await member.ban(reason=reason); succ, unsucc = 1, 0
    except: succ, unsucc = 0, 1
    embed = clean_embed(title="Ban Executed")
    embed.add_field(name="Successful", value=str(succ), inline=True)
    embed.add_field(name="Unsuccessful", value=str(unsucc), inline=True)
    embed.add_field(name="Reason", value=reason or "No reason.", inline=False)
    embed.add_field(name="Moderator", value=interaction.user.mention, inline=False)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="unban", description="Unbans a user by ID")
@owner_only()
async def unban(interaction: discord.Interaction, user_id: str, reason: str = None):
    await interaction.response.defer()
    try:
        user = await bot.fetch_user(int(user_id))
        await interaction.guild.unban(user, reason=reason); succ, unsucc = 1, 0
    except: succ, unsucc = 0, 1
    embed = clean_embed(title="Unban Executed")
    embed.add_field(name="Successful", value=str(succ), inline=True)
    embed.add_field(name="Unsuccessful", value=str(unsucc), inline=True)
    embed.add_field(name="Reason", value=reason or "No reason.", inline=False)
    embed.add_field(name="Moderator", value=interaction.user.mention, inline=False)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="kick", description="Kicks a user")
@owner_only()
async def kick(interaction: discord.Interaction, member: discord.Member, reason: str = None):
    await interaction.response.defer()
    dm_embed = clean_embed(title=f"You have been kicked from {interaction.guild.name}!")
    dm_embed.add_field(name="Reason", value=reason or "No reason provided", inline=False)
    try: await member.send(embed=dm_embed, view=DMAppealView(interaction.guild_id, "kick", reason or "No reason", member.id))
    except: pass
    try:
        await member.kick(reason=reason); succ, unsucc = 1, 0
    except: succ, unsucc = 0, 1
    embed = clean_embed(title="Kick Executed")
    embed.add_field(name="Successful", value=str(succ), inline=True)
    embed.add_field(name="Unsuccessful", value=str(unsucc), inline=True)
    embed.add_field(name="Reason", value=reason or "No reason.", inline=False)
    embed.add_field(name="Moderator", value=interaction.user.mention, inline=False)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="timeout", description="Times out a user")
@owner_only()
async def timeout(interaction: discord.Interaction, member: discord.Member, minutes: int, reason: str = None):
    await interaction.response.defer()
    dm_embed = clean_embed(title=f"You have been timed out in {interaction.guild.name}!")
    dm_embed.add_field(name="Duration", value=f"{minutes} minutes", inline=False)
    dm_embed.add_field(name="Reason", value=reason or "No reason provided", inline=False)
    try: await member.send(embed=dm_embed, view=DMAppealView(interaction.guild_id, "timeout", reason or "No reason", member.id))
    except: pass
    try:
        await member.timeout(timedelta(minutes=minutes), reason=reason); succ, unsucc = 1, 0
    except: succ, unsucc = 0, 1
    embed = clean_embed(title="Timeout Executed")
    embed.add_field(name="Successful", value=str(succ), inline=True)
    embed.add_field(name="Unsuccessful", value=str(unsucc), inline=True)
    embed.add_field(name="Duration", value=f"{minutes} minutes", inline=True)
    embed.add_field(name="Reason", value=reason or "No reason.", inline=False)
    embed.add_field(name="Moderator", value=interaction.user.mention, inline=False)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="purge", description="Deletes messages")
@owner_only()
async def purge(interaction: discord.Interaction, amount: int):
    await interaction.response.defer(ephemeral=True)
    await interaction.channel.purge(limit=amount)
    await interaction.followup.send(embed=clean_embed(description=f"Deleted {amount} messages."), ephemeral=True)

@bot.tree.command(name="warn", description="Warns a user")
@owner_only()
async def warn(interaction: discord.Interaction, member: discord.Member, reason: str):
    global db_dirty
    await interaction.response.defer()
    guild_id = str(interaction.guild.id); user_id = str(member.id)
    if guild_id not in data: data[guild_id] = {}
    if user_id not in data[guild_id]: data[guild_id][user_id] = {"balance": 0, "xp": 0, "level": 0, "warns": 0}
    data[guild_id][user_id]["warns"] += 1
    db_dirty = True
    try: await member.send(embed=clean_embed(description=f"You have been warned in {interaction.guild.name}. Reason: {reason}"))
    except: pass
    embed = clean_embed(title="Warning Issued")
    embed.add_field(name="Successful", value="1", inline=True)
    embed.add_field(name="Unsuccessful", value="0", inline=True)
    embed.add_field(name="Reason", value=reason or "No reason.", inline=False)
    embed.add_field(name="Moderator", value=interaction.user.mention, inline=False)
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="setnick", description="Changes a user's nickname")
@owner_only()
async def setnick(interaction: discord.Interaction, member: discord.Member, nick: str):
    await interaction.response.defer()
    try:
        await member.edit(nick=nick)
        embed = clean_embed(description=f"Nickname of {member} has been changed to {nick}.")
    except:
        embed = clean_embed(description="Missing permissions to change this nickname.")
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="adminabuse", description="Report an admin for abuse")
async def adminabuse(interaction: discord.Interaction, member: discord.Member, reason: str):
    await interaction.response.defer(ephemeral=True)
    guild = interaction.guild
    reports_channel = discord.utils.get(guild.text_channels, name="admin-reports")
    if not reports_channel:
        overwrites = {guild.default_role: discord.PermissionOverwrite(view_channel=False), guild.me: discord.PermissionOverwrite(view_channel=True)}
        for role in guild.roles:
            if role.permissions.manage_guild or role.permissions.administrator:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True)
        reports_channel = await guild.create_text_channel("admin-reports", overwrites=overwrites)
    embed = clean_embed(title="Admin Abuse Report")
    embed.add_field(name="Reported Admin", value=f"{member.mention} ({member.name})", inline=False)
    embed.add_field(name="Reported by", value=interaction.user.mention, inline=False)
    embed.add_field(name="Reason", value=reason, inline=False)
    await reports_channel.send(embed=embed)
    await interaction.followup.send(embed=clean_embed(description="Your report has been submitted."), ephemeral=True)

role_group = app_commands.Group(name="role", description="Manages roles")

@role_group.command(name="add", description="Adds a role to a user")
@owner_only()
async def role_add(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    await interaction.response.defer(ephemeral=True)
    try:
        await member.add_roles(role)
        embed = clean_embed(description=f"Added {role.name} to {member.name}.")
    except:
        embed = clean_embed(description="Error (Role higher than bot?)")
    await interaction.followup.send(embed=embed, ephemeral=True)

@role_group.command(name="remove", description="Removes a role from a user")
@owner_only()
async def role_remove(interaction: discord.Interaction, member: discord.Member, role: discord.Role):
    await interaction.response.defer(ephemeral=True)
    try:
        await member.remove_roles(role)
        embed = clean_embed(description=f"Removed {role.name} from {member.name}.")
    except:
        embed = clean_embed(description="Error")
    await interaction.followup.send(embed=embed, ephemeral=True)

@bot.tree.command(name="create-role", description="Creates a role with presets and hierarchy")
@owner_only()
@app_commands.choices(preset=[app_commands.Choice(name="Admin", value="admin"), app_commands.Choice(name="Moderator", value="moderator"), app_commands.Choice(name="Member", value="member"), app_commands.Choice(name="Muted", value="muted")])
@app_commands.choices(position=[app_commands.Choice(name="Bottom", value="bottom"), app_commands.Choice(name="Middle", value="middle"), app_commands.Choice(name="Top", value="top")])
async def create_role(interaction: discord.Interaction, name: str, preset: app_commands.Choice[str] = None, position: app_commands.Choice[str] = None, color: str = None):
    await interaction.response.defer(ephemeral=True)
    role_color = discord.Color.default()
    if color:
        try: role_color = discord.Color(int(color.replace("#", ""), 16))
        except: return await interaction.followup.send(embed=clean_embed(description="Invalid color!"), ephemeral=True)
    try: new_role = await interaction.guild.create_role(name=name, color=role_color, reason=f"Created by {interaction.user}")
    except Exception as e: return await interaction.followup.send(embed=clean_embed(description=f"Error: {e}"), ephemeral=True)
    permissions = discord.Permissions.none()
    preset_val = preset.value if preset else "member"
    if preset_val == "admin": permissions.administrator = True
    elif preset_val == "moderator":
        permissions.view_channel = True; permissions.send_messages = True; permissions.read_message_history = True; permissions.manage_messages = True; permissions.kick_members = True; permissions.moderate_members = True; permissions.manage_channels = True; permissions.view_audit_log = True
    elif preset_val == "member":
        permissions.view_channel = True; permissions.send_messages = True; permissions.read_message_history = True; permissions.connect = True; permissions.speak = True
    elif preset_val == "muted":
        permissions.view_channel = True; permissions.read_message_history = True; permissions.send_messages = False; permissions.add_reactions = False; permissions.connect = False; permissions.speak = False
    try: await new_role.edit(permissions=permissions)
    except: pass
    pos_val = position.value if position else "bottom"
    try:
        bot_highest = interaction.guild.me.top_role.position
        if pos_val == "top": await new_role.edit(position=bot_highest - 1)
        elif pos_val == "middle": await new_role.edit(position=max(1, bot_highest // 2))
    except: pass
    embed = clean_embed(title="Role Created")
    embed.add_field(name="Name", value=name, inline=True)
    embed.add_field(name="Preset", value=preset_val, inline=True)
    embed.add_field(name="Position", value=pos_val, inline=True)
    await interaction.followup.send(embed=embed, ephemeral=True)

# ==========================================
# --- MUSIC SYSTEM ---
# ==========================================
@bot.tree.command(name="play", description="Plays music (YouTube, Spotify, SoundCloud)")
async def play(interaction: discord.Interaction, query: str):
    if not await check_dj(interaction):
        return await interaction.response.send_message(embed=clean_embed(description="DJ mode is enabled. Only admins can control music."), ephemeral=True)
    if not interaction.user.voice:
        return await interaction.response.send_message(embed=clean_embed(description="You must be in a voice channel!"), ephemeral=True)
    await interaction.response.defer()
    if interaction.guild.voice_client is None:
        await interaction.user.voice.channel.connect()
    elif interaction.guild.voice_client.channel != interaction.user.voice.channel:
        return await interaction.followup.send(embed=clean_embed(description="I am already in another channel!"))
    try:
        result = await YTDLSource.from_url(query, loop=bot.loop)
        if isinstance(result, list):
            if not result: return await interaction.followup.send(embed=clean_embed(description="Could not find any songs."))
            first_song = result.pop(0)
            queues.setdefault(interaction.guild.id, []).extend(result)
            if interaction.guild.voice_client.is_playing():
                await interaction.followup.send(embed=clean_embed(description=f"Playlist added: **{len(result)+1} songs** in the queue!"))
            else:
                interaction.guild.voice_client.play(first_song, after=lambda e: check_queue(interaction.guild.id, interaction.channel))
                await interaction.followup.send(embed=clean_embed(description=f"Now playing: **{first_song.title}**\nAdded {len(result)} more songs to the queue."))
        else:
            if interaction.guild.voice_client.is_playing():
                queues.setdefault(interaction.guild.id, []).append(result)
                await interaction.followup.send(embed=clean_embed(description=f"Added to queue: **{result.title}**"))
            else:
                interaction.guild.voice_client.play(result, after=lambda e: check_queue(interaction.guild.id, interaction.channel))
                await interaction.followup.send(embed=clean_embed(description=f"Now playing: **{result.title}**"))
    except Exception as e:
        await interaction.followup.send(embed=clean_embed(description=f"Error playing song: {e}"))

@bot.tree.command(name="play-file", description="Plays an attached audio file")
async def play_file(interaction: discord.Interaction, file: discord.Attachment):
    if not await check_dj(interaction):
        return await interaction.response.send_message(embed=clean_embed(description="DJ mode is enabled."), ephemeral=True)
    if not interaction.user.voice:
        return await interaction.response.send_message(embed=clean_embed(description="You must be in a voice channel!"), ephemeral=True)
    await interaction.response.defer()
    if interaction.guild.voice_client is None:
        await interaction.user.voice.channel.connect()
    elif interaction.guild.voice_client.channel != interaction.user.voice.channel:
        return await interaction.followup.send(embed=clean_embed(description="I am already in another channel!"))
    try:
        r = requests.get(file.url)
        with open(file.filename, "wb") as f: f.write(r.content)
        audio_source = discord.PCMVolumeTransformer(discord.FFmpegPCMAudio(file.filename, **ffmpeg_options))
        if interaction.guild.voice_client.is_playing(): interaction.guild.voice_client.stop()
        interaction.guild.voice_client.play(audio_source)
        await interaction.followup.send(embed=clean_embed(description=f"Now playing: {file.filename}"))
    except Exception as e:
        await interaction.followup.send(embed=clean_embed(description=f"Error: {e}"))

@bot.tree.command(name="music-info", description="Searches for song info without playing")
async def music_info(interaction: discord.Interaction, query: str):
    await interaction.response.defer()
    try:
        info = await bot.loop.run_in_executor(None, lambda: ytdl.extract_info(f"ytsearch1:{query}", download=False))
        if 'entries' in info and info['entries']:
            entry = info['entries'][0]
            embed = clean_embed(title=entry.get('title', 'Unknown'))
            embed.add_field(name="Uploader", value=entry.get('uploader', 'Unknown'), inline=True)
            embed.add_field(name="Views", value=str(entry.get('view_count', 'Unknown')), inline=True)
            mins, secs = divmod(entry.get('duration', 0), 60)
            embed.add_field(name="Duration", value=f"{mins}:{secs:02d}", inline=True)
            if entry.get('thumbnail'): embed.set_thumbnail(url=entry['thumbnail'])
            embed.url = entry.get('webpage_url')
        else:
            embed = clean_embed(description="No results found.")
    except Exception as e:
        embed = clean_embed(description=f"Error: {e}")
    await interaction.followup.send(embed=embed)

@bot.tree.command(name="skip", description="Skips the current song")
async def skip(interaction: discord.Interaction):
    if not await check_dj(interaction):
        return await interaction.response.send_message(embed=clean_embed(description="DJ mode is enabled."), ephemeral=True)
    if interaction.guild.voice_client and interaction.guild.voice_client.is_playing():
        interaction.guild.voice_client.stop()
        embed = clean_embed(description="Song skipped.")
    else:
        embed = clean_embed(description="No music is playing!")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="stop", description="Stops the music")
async def stop(interaction: discord.Interaction):
    if not await check_dj(interaction):
        return await interaction.response.send_message(embed=clean_embed(description="DJ mode is enabled."), ephemeral=True)
    if interaction.guild.voice_client:
        queues[interaction.guild.id] = []
        await interaction.guild.voice_client.disconnect()
        embed = clean_embed(description="Music stopped. Goodbye!")
    else:
        embed = clean_embed(description="I am not in a voice channel.")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="volume", description="Sets the music volume (0-100)")
async def volume(interaction: discord.Interaction, level: int):
    if not await check_dj(interaction):
        return await interaction.response.send_message(embed=clean_embed(description="DJ mode is enabled."), ephemeral=True)
    if interaction.guild.voice_client and interaction.guild.voice_client.source:
        if 0 <= level <= 100:
            interaction.guild.voice_client.source.volume = level / 100
            embed = clean_embed(description=f"Volume set to {level}%")
        else:
            embed = clean_embed(description="Volume must be between 0 and 100")
    else:
        embed = clean_embed(description="No music is currently playing")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="shuffle", description="Shuffles the music queue")
async def shuffle(interaction: discord.Interaction):
    if not await check_dj(interaction):
        return await interaction.response.send_message(embed=clean_embed(description="DJ mode is enabled."), ephemeral=True)
    if interaction.guild.id in queues and len(queues[interaction.guild.id]) > 0:
        random.shuffle(queues[interaction.guild.id])
        embed = clean_embed(description="Queue has been shuffled.")
    else:
        embed = clean_embed(description="The queue is empty.")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="grab", description="Sends info about the current song to your DMs")
async def grab(interaction: discord.Interaction):
    if interaction.guild.voice_client and interaction.guild.voice_client.source:
        title = interaction.guild.voice_client.source.title
        try:
            await interaction.user.send(embed=clean_embed(title="Now Playing", description=f"**{title}**\nPlayed in {interaction.guild.name}"))
            embed = clean_embed(description="Check your DMs!")
        except:
            embed = clean_embed(description="I couldn't send you a DM.")
    else:
        embed = clean_embed(description="No music is currently playing")
    await interaction.response.send_message(embed=embed, ephemeral=True)

@bot.tree.command(name="nowplaying", description="Shows the currently playing song")
async def nowplaying(interaction: discord.Interaction):
    if interaction.guild.voice_client and interaction.guild.voice_client.source:
        embed = clean_embed(description=f"Currently playing: **{interaction.guild.voice_client.source.title}**")
    else:
        embed = clean_embed(description="No music is currently playing")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="history", description="Shows recently played songs")
async def history(interaction: discord.Interaction):
    tracks = music_history.get(interaction.guild.id, [])
    if not tracks:
        embed = clean_embed(description="No history available yet.")
    else:
        desc = "\n".join([f"{i+1}. {t}" for i, t in enumerate(reversed(tracks[-5:]))])
        embed = clean_embed(title="Recent Tracks", description=desc)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="tts", description="Speaks text in voice channel")
@owner_only()
async def tts(interaction: discord.Interaction, text: str):
    if not interaction.user.voice:
        return await interaction.response.send_message(embed=clean_embed(description="You must be in a voice channel!"), ephemeral=True)
    await interaction.response.defer()
    if interaction.guild.voice_client is None:
        await interaction.user.voice.channel.connect()
    elif interaction.guild.voice_client.channel != interaction.user.voice.channel:
        return await interaction.followup.send(embed=clean_embed(description="I am already in another channel!"))
    try:
        if interaction.guild.voice_client.is_playing(): interaction.guild.voice_client.stop()
        gTTS(text=text, lang='en').save("tts_audio.mp3")
        interaction.guild.voice_client.play(discord.PCMVolumeTransformer(discord.FFmpegPCMAudio("tts_audio.mp3", **ffmpeg_options)))
        await interaction.followup.send(embed=clean_embed(description="Playing TTS message."))
        os.remove("tts_audio.mp3")
    except Exception as e:
        await interaction.followup.send(embed=clean_embed(description=f"Error: {e}"))

# ==========================================
# --- 24/7 RAVE CHANNEL ---
# ==========================================
RAVE_CHANNEL_NAME = "rave"
RAVE_AUDIO_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets", "wave.mp3")


def get_rave_channel(guild):
    guild_id = str(guild.id)
    saved_id = data.get(guild_id, {}).get("rave_channel_id")
    if saved_id:
        try:
            channel = guild.get_channel(int(saved_id))
            if channel:
                return channel
        except (TypeError, ValueError):
            pass
    for channel in guild.voice_channels:
        if channel.name.lower() == RAVE_CHANNEL_NAME:
            return channel
    return None


async def get_or_create_rave_channel(guild):
    global db_dirty
    channel = get_rave_channel(guild)
    if channel is None:
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, connect=True, speak=True),
        }
        channel = await guild.create_voice_channel(RAVE_CHANNEL_NAME, overwrites=overwrites, reason="24/7 rave channel")
    guild_id = str(guild.id)
    if guild_id not in data:
        data[guild_id] = {}
    if data[guild_id].get("rave_channel_id") != str(channel.id):
        data[guild_id]["rave_channel_id"] = str(channel.id)
        db_dirty = True
    return channel


class RaveAudioSource(discord.PCMVolumeTransformer):
    def __init__(self, source):
        super().__init__(source, volume=0.5)
        self.last_data_time = time.time()
        self.total_bytes = 0

    def read(self):
        data = super().read()
        if data:
            self.last_data_time = time.time()
            self.total_bytes += len(data)
        return data


def rave_source():
    if not os.path.isfile(RAVE_AUDIO_PATH):
        raise RuntimeError(f"Rave audio file missing: {RAVE_AUDIO_PATH}")
    print(f"Rave source: {RAVE_AUDIO_PATH} ({os.path.getsize(RAVE_AUDIO_PATH)} bytes) | ffmpeg: {shutil.which('ffmpeg')}", flush=True)
    return RaveAudioSource(
        discord.FFmpegPCMAudio(RAVE_AUDIO_PATH, before_options="-stream_loop -1", options="-vn", stderr=io.BytesIO())
    )


async def start_rave(guild):
    channel = await get_or_create_rave_channel(guild)
    voice_client = guild.voice_client
    if voice_client is None:
        voice_client = await channel.connect()
    elif voice_client.channel != channel:
        await voice_client.move_to(channel)
    if not voice_client.is_playing():
        print(f"Rave starting playback in {guild.name} / {channel.name}", flush=True)
        voice_client.play(
            rave_source(),
            after=lambda e: print(f"Rave playback ended with error: {e}", flush=True) if e else print("Rave playback ended", flush=True),
        )
    return channel


@tasks.loop(seconds=60)
async def rave_watchdog():
    for guild in bot.guilds:
        guild_id = str(guild.id)
        if not data.get(guild_id, {}).get("rave_enabled"):
            continue
        try:
            voice_client = guild.voice_client
            source = voice_client.source if voice_client else None
            if isinstance(source, RaveAudioSource) and time.time() - source.last_data_time > 45:
                print(f"Rave watchdog: no audio bytes for 45s in {guild.name}, restarting playback", flush=True)
                voice_client.stop()
            await start_rave(guild)
        except Exception as e:
            print(f"Rave watchdog error in {guild.name}: {e}")


@rave_watchdog.before_loop
async def before_rave_watchdog():
    await bot.wait_until_ready()


@bot.tree.command(name="ravechannel", description="Creates a 24/7 rave voice channel (Admin only)")
@owner_only()
async def ravechannel(interaction: discord.Interaction):
    global db_dirty
    if interaction.guild is None:
        return await interaction.response.send_message(embed=clean_embed(description="This command can only be used in a server."), ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    try:
        channel = await start_rave(interaction.guild)
        guild_id = str(interaction.guild.id)
        if guild_id not in data:
            data[guild_id] = {}
        data[guild_id]["rave_enabled"] = True
        db_dirty = True
    except Exception as e:
        detail = str(e)
        if "library needed" in detail:
            detail = "Voice dependencies are missing on the host. Install `discord.py[voice]` (includes PyNaCl and davey) and redeploy."
        return await interaction.followup.send(embed=clean_embed(title="Rave Error", description=f"```\n{detail}\n```"), ephemeral=True)
    await interaction.followup.send(
        embed=clean_embed(
            title="Rave Channel Ready",
            description=f"The bot now chills 24/7 in {channel.mention} and loops **Wave.mp3**.\nIt rejoins automatically after a restart.",
        ),
        ephemeral=True,
    )


# ==========================================
# --- ECONOMY ---
# ==========================================
@bot.tree.command(name="balance", description="Shows your balance")
async def balance(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    user_data = data.get(str(interaction.guild.id), {}).get(str(member.id), {"balance": 0})
    embed = clean_embed(title="Balance")
    embed.add_field(name="User", value=member.mention, inline=True)
    embed.add_field(name="Coins", value=str(user_data["balance"]), inline=True)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="daily", description="Claim your daily coins")
async def daily(interaction: discord.Interaction):
    global db_dirty
    guild_id = str(interaction.guild.id); user_id = str(interaction.user.id)
    if guild_id not in data: data[guild_id] = {}
    if user_id not in data[guild_id]: data[guild_id][user_id] = {"balance": 0, "xp": 0, "level": 0, "warns": 0}
    data[guild_id][user_id]["balance"] += 500
    db_dirty = True
    await interaction.response.send_message(embed=clean_embed(description="You have claimed your 500 daily coins!"))

@bot.tree.command(name="gamble", description="Gamble your coins")
async def gamble(interaction: discord.Interaction, amount: int):
    global db_dirty
    if amount <= 0:
        return await interaction.response.send_message(embed=clean_embed(description="Amount must be greater than 0."))
    guild_id = str(interaction.guild.id); user_id = str(interaction.user.id)
    if guild_id not in data: data[guild_id] = {}
    if user_id not in data[guild_id]: data[guild_id][user_id] = {"balance": 0, "xp": 0, "level": 0, "warns": 0}
    if data[guild_id][user_id]["balance"] < amount:
        return await interaction.response.send_message(embed=clean_embed(description="You do not have enough coins."))
    if random.randint(1, 2) == 1:
        data[guild_id][user_id]["balance"] += amount
        embed = clean_embed(description=f"You won {amount*2} coins!")
    else:
        data[guild_id][user_id]["balance"] -= amount
        embed = clean_embed(description="You lost everything.")
    await interaction.response.send_message(embed=embed)
    db_dirty = True

# ==========================================
# --- LEVELING & STATS ---
# ==========================================
@bot.tree.command(name="rank", description="Shows your level")
async def rank(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    user_data = data.get(str(interaction.guild.id), {}).get(str(member.id), {"xp": 0, "level": 0})
    embed = clean_embed(title=f"Rank of {member.name}")
    embed.add_field(name="Level", value=str(user_data["level"]), inline=True)
    embed.add_field(name="XP", value=str(user_data["xp"]), inline=True)
    embed.set_thumbnail(url=member.display_avatar.url)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="leaderboard", description="Top 5 server members")
async def leaderboard(interaction: discord.Interaction):
    guild_data = data.get(str(interaction.guild.id), {})
    user_items = [(k, v) for k, v in guild_data.items() if k.isdigit()]
    sorted_users = sorted(user_items, key=lambda x: x[1].get("level", 0), reverse=True)[:5]
    embed = clean_embed(title="Leaderboard")
    if not sorted_users:
        embed.description = "No data available yet."
    for i, (user_id, udata) in enumerate(sorted_users, 1):
        member = interaction.guild.get_member(int(user_id))
        name = member.name if member else "Unknown"
        embed.add_field(name=f"#{i} {name}", value=f"Level {udata.get('level', 0)} | {udata.get('xp', 0)} XP", inline=False)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="ping", description="Shows the bot's latency")
async def ping(interaction: discord.Interaction):
    await interaction.response.send_message(embed=clean_embed(description=f"Pong! Latency: {round(bot.latency * 1000)}ms"))

@bot.tree.command(name="stats", description="Shows server statistics")
async def stats(interaction: discord.Interaction):
    guild = interaction.guild
    embed = clean_embed(title=f"{guild.name} Stats")
    embed.add_field(name="Members", value=str(guild.member_count), inline=True)
    embed.add_field(name="Channels", value=str(len(guild.channels)), inline=True)
    embed.add_field(name="Roles", value=str(len(guild.roles)), inline=True)
    embed.add_field(name="Created At", value=guild.created_at.strftime("%Y-%m-%d"), inline=True)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="invites", description="Shows how many invites a user has")
async def invites(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    try:
        all_invites = await interaction.guild.invites()
        count = sum(1 for i in all_invites if i.inviter == member)
        embed = clean_embed(title="Invites", description=f"{member.mention} has {count} invites.")
    except:
        embed = clean_embed(description="I need the Manage Server permission to track invites.")
    await interaction.response.send_message(embed=embed)

# ==========================================
# --- IMAGE MANIPULATION ---
# ==========================================
@bot.tree.command(name="image", description="Manipulate a profile picture")
@app_commands.choices(effect=[app_commands.Choice(name="Blur", value="blur"), app_commands.Choice(name="Invert", value="invert"), app_commands.Choice(name="Greyscale", value="greyscale")])
async def image(interaction: discord.Interaction, member: discord.Member = None, effect: app_commands.Choice[str] = None):
    member = member or interaction.user
    effect_val = effect.value if effect else "blur"
    await interaction.response.defer()
    response = requests.get(member.display_avatar.url)
    img = Image.open(io.BytesIO(response.content))
    if effect_val == "blur": img = img.filter(ImageFilter.BLUR)
    elif effect_val == "invert":
        if img.mode == 'RGBA':
            r,g,b,a = img.split()
            inverted = ImageOps.invert(Image.merge('RGB', (r,g,b)))
            img = Image.merge('RGBA', inverted.split()+(a,))
        else: img = ImageOps.invert(img)
    elif effect_val == "greyscale": img = img.convert('L')
    buf = io.BytesIO(); img.save(buf, format='PNG'); buf.seek(0)
    embed = clean_embed()
    embed.set_image(url="attachment://manipulated.png")
    await interaction.followup.send(embed=embed, file=discord.File(buf, filename='manipulated.png'))

# ==========================================
# --- FUN & UTILITY ---
# ==========================================
@bot.tree.command(name="meme", description="Shows a random meme")
async def meme(interaction: discord.Interaction):
    await interaction.response.defer()
    try:
        r = requests.get("https://meme-api.com/gimme")
        if r.status_code == 200:
            embed = clean_embed(title=r.json()['title'])
            embed.set_image(url=r.json()['url'])
            await interaction.followup.send(embed=embed)
    except:
        await interaction.followup.send(embed=clean_embed(description="Could not load a meme right now."))

@bot.tree.command(name="hug", description="Hug someone")
async def hug(interaction: discord.Interaction, member: discord.Member):
    await interaction.response.send_message(embed=clean_embed(description=f"{interaction.user.mention} hugged {member.mention}!"))

@bot.tree.command(name="weather", description="Shows the weather in Celsius")
async def weather(interaction: discord.Interaction, city: str):
    try:
        r = requests.get(f"https://wttr.in/{city}?format=%l:+%c+%t+%w&lang=en&m")
        embed = clean_embed(title=f"Weather for {city}", description=r.text)
    except:
        embed = clean_embed(description="Could not fetch weather data.")
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="avatar", description="Shows a user's avatar")
async def avatar(interaction: discord.Interaction, member: discord.Member = None):
    member = member or interaction.user
    embed = clean_embed(title=f"Avatar of {member.name}")
    embed.set_image(url=member.display_avatar.url)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="snake", description="Play a game of Snake")
async def snake(interaction: discord.Interaction):
    view = SnakeView(interaction.user.id)
    await interaction.response.send_message(embed=clean_embed(title="Snake Game", description=view.game.render_board()), view=view)

# ==========================================
# --- SUGGESTIONS ---
# ==========================================
@bot.tree.command(name="suggest", description="Make a suggestion")
async def suggest(interaction: discord.Interaction, suggestion: str):
    embed = clean_embed(title="New Suggestion", description=suggestion)
    embed.set_author(name=interaction.user.name, icon_url=interaction.user.display_avatar.url)
    await interaction.response.send_message(embed=embed)

# ==========================================
# --- TICKET SYSTEM (CLAIM / CLOSE / ROLES) ---
# ==========================================
ticket_group = app_commands.Group(name="ticket", description="Ticket system management")

class TicketControlView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
    
    async def can_manage(self, interaction):
        guild_id = str(interaction.guild.id)
        ticket_roles = data.get(guild_id, {}).get("ticket_roles", [])
        user_role_ids = [str(r.id) for r in interaction.user.roles]
        return (any(rid in ticket_roles for rid in user_role_ids) or 
                interaction.user.id in OWNER_IDS or 
                interaction.user.guild_permissions.administrator)
    
    @discord.ui.button(label="Claim", style=discord.ButtonStyle.primary, custom_id="claim_ticket")
    async def claim(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.can_manage(interaction):
            return await interaction.response.send_message("You don't have permission to manage tickets.", ephemeral=True)
        button.disabled = True
        button.label = f"Claimed by {interaction.user.display_name}"
        button.style = discord.ButtonStyle.success
        await interaction.response.edit_message(view=self)
        await interaction.channel.send(embed=clean_embed(description=f"Ticket claimed by {interaction.user.mention}."))
    
    @discord.ui.button(label="Close", style=discord.ButtonStyle.danger, custom_id="close_ticket")
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button):
        if not await self.can_manage(interaction):
            return await interaction.response.send_message("You don't have permission to manage tickets.", ephemeral=True)
        view = CloseConfirmView()
        await interaction.response.send_message(embed=clean_embed(description="Are you sure you want to close this ticket?"), view=view, ephemeral=True)

class CloseConfirmView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=30)
    
    @discord.ui.button(label="Confirm Close", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=clean_embed(description="Closing ticket..."), view=None)
        try:
            await interaction.channel.delete(reason="Ticket closed")
        except: pass
    
    @discord.ui.button(label="Cancel", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(embed=clean_embed(description="Close cancelled."), view=None)

class TicketPanelView(discord.ui.View):
    def __init__(self): super().__init__(timeout=None)
    @discord.ui.button(label="Create Ticket", style=discord.ButtonStyle.green, custom_id="create_ticket")
    async def create_ticket(self, interaction: discord.Interaction, button: discord.ui.Button):
        guild = interaction.guild
        guild_id = str(guild.id)
        ticket_roles = data.get(guild_id, {}).get("ticket_roles", [])
        
        overwrites = {
            guild.default_role: discord.PermissionOverwrite(view_channel=False),
            interaction.user: discord.PermissionOverwrite(view_channel=True, send_messages=True),
            guild.me: discord.PermissionOverwrite(view_channel=True, send_messages=True)
        }
        for role_id in ticket_roles:
            role = guild.get_role(int(role_id))
            if role:
                overwrites[role] = discord.PermissionOverwrite(view_channel=True, send_messages=True)
        
        channel = await guild.create_text_channel(f'ticket-{interaction.user.name}', overwrites=overwrites)
        
        embed = clean_embed(title="Ticket Created", description=f"Welcome {interaction.user.mention}. A staff member will assist you shortly.")
        
        roles_mention = "No roles configured"
        if ticket_roles:
            roles_mention = ", ".join([f"<@&{rid}>" for rid in ticket_roles])
        embed.add_field(name="Staff Roles", value=roles_mention, inline=False)
        
        control_view = TicketControlView()
        content = f"{interaction.user.mention}"
        if ticket_roles:
            content += " " + " ".join([f"<@&{rid}>" for rid in ticket_roles])
        await channel.send(content=content, embed=embed, view=control_view, allowed_mentions=discord.AllowedMentions(roles=True, users=True))
        await interaction.response.send_message(f"Ticket created: {channel.mention}", ephemeral=True)

@ticket_group.command(name="setup", description="Creates the ticket panel")
@owner_only()
async def ticket_setup(interaction: discord.Interaction, channel: discord.TextChannel = None):
    target_channel = channel or interaction.channel
    embed = clean_embed(title="Support Tickets", description="Click the button below to open a ticket!\nA staff member will assist you shortly.")
    await target_channel.send(embed=embed, view=TicketPanelView())
    confirm_embed = clean_embed(description=f"Ticket panel created in {target_channel.mention}.")
    await interaction.response.send_message(embed=confirm_embed, ephemeral=True)

@ticket_group.command(name="add-role", description="Add a role that can manage tickets")
@owner_only()
async def ticket_add_role(interaction: discord.Interaction, role: discord.Role):
    global db_dirty
    guild_id = str(interaction.guild.id)
    if guild_id not in data: data[guild_id] = {}
    if "ticket_roles" not in data[guild_id]: data[guild_id]["ticket_roles"] = []
    if str(role.id) not in data[guild_id]["ticket_roles"]:
        data[guild_id]["ticket_roles"].append(str(role.id))
        db_dirty = True
        embed = clean_embed(title="Ticket Role Added", description=f"{role.mention} can now manage tickets.")
    else:
        embed = clean_embed(description="This role is already a ticket manager.")
    await interaction.response.send_message(embed=embed, ephemeral=True)

@ticket_group.command(name="remove-role", description="Remove a role from ticket management")
@owner_only()
async def ticket_remove_role(interaction: discord.Interaction, role: discord.Role):
    global db_dirty
    guild_id = str(interaction.guild.id)
    if guild_id not in data: data[guild_id] = {}
    if "ticket_roles" not in data[guild_id]: data[guild_id]["ticket_roles"] = []
    if str(role.id) in data[guild_id]["ticket_roles"]:
        data[guild_id]["ticket_roles"].remove(str(role.id))
        db_dirty = True
        embed = clean_embed(title="Ticket Role Removed", description=f"{role.mention} can no longer manage tickets.")
    else:
        embed = clean_embed(description="This role is not a ticket manager.")
    await interaction.response.send_message(embed=embed, ephemeral=True)

@ticket_group.command(name="roles", description="List all roles that can manage tickets")
@owner_only()
async def ticket_roles(interaction: discord.Interaction):
    guild_id = str(interaction.guild.id)
    roles = data.get(guild_id, {}).get("ticket_roles", [])
    if not roles:
        embed = clean_embed(description="No ticket roles configured. Use /ticket add-role to add one.")
    else:
        roles_list = "\n".join([f"<@&{rid}>" for rid in roles])
        embed = clean_embed(title="Ticket Manager Roles", description=roles_list)
    await interaction.response.send_message(embed=embed, ephemeral=True)

@ticket_group.command(name="close", description="Close the current ticket channel")
@owner_only()
async def ticket_close(interaction: discord.Interaction):
    if not interaction.channel.name.startswith("ticket-"):
        embed = clean_embed(description="This is not a ticket channel.")
        return await interaction.response.send_message(embed=embed, ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    try:
        await interaction.channel.delete(reason="Ticket closed by admin")
    except:
        pass

# ==========================================
# --- GIVEAWAYS ---
# ==========================================
class GiveawayView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.participants = []
    @discord.ui.button(label="Enter Giveaway", style=discord.ButtonStyle.primary, custom_id="enter_giveaway")
    async def enter(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id not in self.participants:
            self.participants.append(interaction.user.id)
            await interaction.response.send_message("You have entered the giveaway!", ephemeral=True)
        else:
            await interaction.response.send_message("You have already entered!", ephemeral=True)

@bot.tree.command(name="gstart", description="Starts a giveaway")
@owner_only()
async def gstart(interaction: discord.Interaction, minutes: int, prize: str):
    await interaction.response.defer()
    view = GiveawayView()
    await interaction.followup.send(embed=clean_embed(title="Giveaway", description=f"Prize: **{prize}**\nEnds in {minutes} minutes.\nClick the button to enter!"), view=view)
    msg = await interaction.original_response()
    await asyncio.sleep(minutes * 60)
    msg = await interaction.channel.fetch_message(msg.id)
    if view.participants:
        winner = await bot.fetch_user(random.choice(view.participants))
        await interaction.channel.send(embed=clean_embed(title="Giveaway Ended", description=f"Winner: {winner.mention}\nPrize: **{prize}**"))
    else:
        await interaction.channel.send(embed=clean_embed(title="Giveaway Ended", description="No one entered the giveaway."))

# ==========================================
# --- PAWA-LITE STATUS COMMAND ---
# ==========================================
@bot.tree.command(name="status", description="Sets up or updates the live Pawa-Lite status channel (Admin only)")
@owner_only()
async def status(interaction: discord.Interaction):
    if interaction.guild is None:
        return await interaction.response.send_message(embed=clean_embed(description="This command can only be used in a server."), ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    try:
        channel = await refresh_status(interaction.guild, force=True)
    except Exception as e:
        return await interaction.followup.send(embed=clean_embed(title="Status Error", description=f"```\n{e}\n```"), ephemeral=True)
    await interaction.followup.send(
        embed=clean_embed(
            title="Status Channel Ready",
            description=f"Pawa-Lite status is live in {channel.mention}.\nThe channel name and message update automatically every {STATUS_POLL_SECONDS} seconds.",
        ),
        ephemeral=True,
    )


# ==========================================
# --- HELP & DASHBOARD ---
# ==========================================
@bot.tree.command(name="help", description="Shows the detailed help menu")
async def help(interaction: discord.Interaction):
    embed = clean_embed(title="Help Menu", description="Use /dashboard for a quick overview.")
    embed.add_field(name="Music", value="/play, /play-file, /skip, /stop, /volume, /shuffle, /grab, /nowplaying, /history, /music-info, /tts", inline=False)
    embed.add_field(name="Admin", value="/admin, /status, /ravechannel, /djmode, /automod toggle, /joinleave set-channel, /servers", inline=False)
    embed.add_field(name="Tickets", value="/ticket setup, /ticket add-role, /ticket remove-role, /ticket roles, /ticket close", inline=False)
    embed.add_field(name="Lock/Unlock", value="/lock all, /unlock all", inline=False)
    embed.add_field(name="Moderation", value="/ban, /unban, /kick, /timeout, /purge, /warn, /setnick", inline=False)
    embed.add_field(name="Economy", value="/balance, /daily, /gamble", inline=False)
    embed.add_field(name="Leveling", value="/rank, /leaderboard", inline=False)
    embed.add_field(name="Utility", value="/ping, /stats, /invites, /weather, /avatar", inline=False)
    embed.add_field(name="Fun & Games", value="/image, /meme, /hug, /snake", inline=False)
    await interaction.response.send_message(embed=embed)

@bot.tree.command(name="dashboard", description="Overview of all commands")
async def dashboard(interaction: discord.Interaction):
    embed = clean_embed(title="Server Dashboard", description="Overview of all slash commands")
    embed.add_field(name="AutoMod", value="/automod status, /automod toggle", inline=False)
    embed.add_field(name="Status", value="/status (Pawa-Lite live status channel)", inline=False)
    embed.add_field(name="Rave", value="/ravechannel (24/7 voice channel with Wave.mp3)", inline=False)
    embed.add_field(name="Join/Leave", value="/joinleave set-channel, /joinleave toggle, /joinleave status", inline=False)
    embed.add_field(name="Tickets", value="/ticket setup, /ticket add-role, /ticket remove-role, /ticket roles, /ticket close", inline=False)
    embed.add_field(name="Lock/Unlock", value="/lock all, /unlock all", inline=False)
    embed.add_field(name="Moderation", value="/ban, /unban, /kick, /timeout, /purge, /warn, /setnick", inline=False)
    embed.add_field(name="Roles", value="/role add, /role remove, /create-role", inline=False)
    embed.add_field(name="Reporting", value="/adminabuse", inline=False)
    embed.add_field(name="Music", value="/play, /play-file, /skip, /stop, /volume, /shuffle, /grab, /nowplaying, /history, /music-info, /tts", inline=False)
    embed.add_field(name="Economy", value="/balance, /daily, /gamble", inline=False)
    embed.add_field(name="Leveling", value="/rank, /leaderboard", inline=False)
    embed.add_field(name="Utility", value="/ping, /stats, /invites, /weather, /avatar, /servers", inline=False)
    embed.add_field(name="Fun & Games", value="/image, /meme, /hug, /snake", inline=False)
    embed.add_field(name="Server", value="/suggest, /gstart", inline=False)
    await interaction.response.send_message(embed=embed)

# ==========================================
# --- ERROR HANDLER ---
# ==========================================
@bot.tree.error
async def on_app_command_error(interaction: discord.Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.CheckFailure):
        if not interaction.response.is_done():
            await interaction.response.defer(ephemeral=True)
        return
    print(f"Slash Command Error: {error}")
    error_msg = str(error)
    if len(error_msg) > 1000: error_msg = error_msg[:1000]
    try:
        if interaction.response.is_done():
            await interaction.followup.send(embed=clean_embed(title="Error", description=f"```\n{error_msg}\n```"), ephemeral=True)
        else:
            await interaction.response.send_message(embed=clean_embed(title="Error", description=f"```\n{error_msg}\n```"), ephemeral=True)
    except: pass

# ==========================================
# --- BOT START ---
# ==========================================
bot.tree.add_command(role_group)
bot.tree.add_command(automod_group)
bot.tree.add_command(joinleave_group)
bot.tree.add_command(lock_group)
bot.tree.add_command(unlock_group)
bot.tree.add_command(ticket_group)

TOKEN = os.getenv("TOKEN")
if not TOKEN:
    print("ERROR: Token not found.")
else:
    bot.run(TOKEN)
