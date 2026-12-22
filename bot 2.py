import os
import re
import json
import random
import shutil
import asyncio
import tempfile
import subprocess
from collections import deque
from typing import Optional

import discord
from discord import app_commands
from dotenv import load_dotenv
import yt_dlp
from spotify_scraper import SpotifyClient  # بدون API key

load_dotenv()

try:                                        # يوتيوب يحتاج JavaScript runtime (deno من requirements)
    import deno
    os.environ["PATH"] = os.path.dirname(deno.find_deno_bin()) + os.pathsep + os.environ.get("PATH", "")
except Exception:
    pass

TOKEN = os.getenv("DISCORD_TOKEN")

# ---------------------------------------------------------------- settings
DEFAULT_VOLUME = 0.5     # 50%
VOL_STEP = 0.1           # كل ضغطة 10%
VOL_MAX = 1.5            # اعلى شي 150%
MAX_PLAYLISTS = 24       # لكل شخص (حد القائمة المنسدلة 25 ومنها وحدة للمفضلة)
MAX_FAVORITES = 100
MAX_QUEUE = 200
MAX_FAILS = 5            # بعد 5 اغاني فاشلة ورا بعض يوقف
IDLE_LEAVE_MIN = 5       # يطلع بعد ما يخلص الطابور بـ 5 دقايق
ALONE_LEAVE_SEC = 60     # يطلع اذا بقى وحده بالروم دقيقة

# مكان الملفات. على الاستضافة اذا عندك مجلد دائم (Volume) حط مساره بمتغير DATA_DIR
DATA_DIR = os.getenv("DATA_DIR") or os.path.dirname(os.path.abspath(__file__))
os.makedirs(DATA_DIR, exist_ok=True)
DATA_FILE = os.path.join(DATA_DIR, "playlists.json")
# كوكيز يوتيوب (اختياري): اذا يوتيوب حجب السيرفر حط ملف cookies.txt بنفس المجلد او مساره بـ YT_COOKIES
COOKIES_FILE = os.getenv("YT_COOKIES") or os.path.join(DATA_DIR, "cookies.txt")
STAY_FILE = os.path.join(DATA_DIR, "stay247.json")   # السيرفرات اللي 24/7 شغال بيها (حتى يرجع بعد اعادة التشغيل)

FFMPEG_BEFORE = "-reconnect 1 -reconnect_streamed 1 -reconnect_delay_max 5"

# ---------------------------------------------------------------- audio filters
# speed = كم تتغير سرعة الاغنية (حتى نحسب مكان الاغنية بشكل صحيح عند تغيير الفلتر)
FILTERS: dict[str, dict] = {
    "none":       {"emoji": "🚫", "label": "بدون فلتر",       "desc": "الصوت الاصلي",                        "af": "", "speed": 1.0},
    "bassboost":  {"emoji": "🔊", "label": "Bass Boost",       "desc": "تقوية الجهير",                        "af": "bass=g=12,alimiter=limit=0.95", "speed": 1.0},
    "treble":     {"emoji": "✨", "label": "Treble Boost",     "desc": "رفع الحدّة والتفاصيل",                "af": "treble=g=8,alimiter=limit=0.95", "speed": 1.0},
    "nightcore":  {"emoji": "⚡", "label": "Nightcore",        "desc": "اسرع ونغمة اعلى",                     "af": "aresample=48000,asetrate=60000,aresample=48000", "speed": 1.25},
    "slowed":     {"emoji": "🌙", "label": "Slowed + Reverb",  "desc": "ابطأ ونغمة اوطأ مع صدى خفيف",         "af": "aresample=48000,asetrate=40800,aresample=48000,aecho=0.8:0.7:50|90:0.3|0.2", "speed": 0.85},
    "vaporwave":  {"emoji": "🌴", "label": "Vaporwave",        "desc": "بطيء جداً ونغمة منخفضة",              "af": "aresample=48000,asetrate=36000,aresample=48000,lowpass=f=12000", "speed": 0.75},
    "speed_075":  {"emoji": "🐌", "label": "سرعة ×0.75",       "desc": "ابطأ بدون ما تتغير النغمة",           "af": "atempo=0.75", "speed": 0.75},
    "speed_125":  {"emoji": "⏩", "label": "سرعة ×1.25",       "desc": "اسرع بدون ما تتغير النغمة",           "af": "atempo=1.25", "speed": 1.25},
    "8d":         {"emoji": "🎧", "label": "8D",               "desc": "الصوت يلف حول راسك (سماعات)",         "af": "apulsator=hz=0.15", "speed": 1.0},
    "reverb":     {"emoji": "🏛️", "label": "Reverb / Echo",    "desc": "صدى مثل قاعة كبيرة",                  "af": "aecho=0.8:0.6:40|70|110:0.4|0.3|0.2", "speed": 1.0},
    "widen":      {"emoji": "🔭", "label": "Stereo Widen",     "desc": "توسيع الصوت بين الاذنين",             "af": "stereowiden=delay=25:feedback=0.35:crossfeed=0.3:drymix=0.8", "speed": 1.0},
    "muffled":    {"emoji": "🌊", "label": "Muffled",          "desc": "صوت مكتوم مثل تحت الماء",             "af": "lowpass=f=800", "speed": 1.0},
    "telephone":  {"emoji": "📞", "label": "Telephone",        "desc": "مثل صوت مكالمة قديمة",                "af": "highpass=f=300,lowpass=f=3400", "speed": 1.0},
    "karaoke":    {"emoji": "🎤", "label": "Karaoke",          "desc": "يخفف صوت المغني",                     "af": "stereotools=mlev=0.015625", "speed": 1.0},
    "normalizer": {"emoji": "📏", "label": "Normalizer",       "desc": "يوازن مستوى الصوت بين الاغاني",       "af": "dynaudnorm=f=200:g=15", "speed": 1.0},
    "tremolo":    {"emoji": "〰️", "label": "Tremolo",          "desc": "اهتزاز بعلو الصوت",                   "af": "tremolo=f=5:d=0.6", "speed": 1.0},
    "vibrato":    {"emoji": "🌀", "label": "Vibrato",          "desc": "اهتزاز بالنغمة",                      "af": "vibrato=f=5:d=0.5", "speed": 1.0},
}

LOOP_LABELS = {"off": "❌ مطفي", "track": "🔂 الاغنية", "queue": "🔁 الطابور"}

# ---------------------------------------------------------------- ffmpeg / opus (للاستضافات اللي ما بيها FFmpeg او libopus)
def find_ffmpeg() -> str:
    import shutil
    path = shutil.which("ffmpeg")
    if path:
        return path
    try:
        import imageio_ffmpeg             # نسخة FFmpeg جاهزة تجي مع pip
        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return "ffmpeg"


def ensure_opus() -> bool:
    """يحمّل libopus (مطلوب للصوت على لينكس). يجرب النظام اولاً وبعدين النسخة اللي تجي مع مكتبة av."""
    if discord.opus.is_loaded():
        return True
    import ctypes.util
    import glob
    candidates = []
    found = ctypes.util.find_library("opus")
    if found:
        candidates.append(found)
    candidates += ["libopus.so.0", "libopus.so", "libopus.0.dylib", "opus"]
    try:
        import av
        libs = os.path.join(os.path.dirname(os.path.dirname(av.__file__)), "av.libs")
        candidates += sorted(glob.glob(os.path.join(libs, "libopus*")))
    except Exception:
        pass
    for c in candidates:
        try:
            discord.opus.load_opus(c)
            if discord.opus.is_loaded():
                return True
        except Exception:
            continue
    return False


def pkg_version(name: str) -> str:
    try:
        from importlib.metadata import version
        return version(name)
    except Exception:
        return "غير مثبتة"


def davey_broken() -> bool:
    """davey 0.2+ مع discord.py 2.7 = البوت يبين يشتغل بس محد يسمع شي."""
    d = pkg_version("davey")
    return d[:1].isdigit() and not d.startswith("0.1") and pkg_version("discord.py").startswith("2.7")


DAVEY_BROKEN = davey_broken()
print(f"discord.py {pkg_version('discord.py')} | davey {pkg_version('davey')} | yt-dlp {pkg_version('yt-dlp')}")
if DAVEY_BROKEN:
    print("⚠️ davey 0.2 ما يشتغل ويا discord.py 2.7: الصوت يطلع صامت. لازم davey==0.1.7")

FFMPEG_EXE = find_ffmpeg()
OPUS_OK = ensure_opus()
print(f"ffmpeg: {FFMPEG_EXE} | opus: {'OK' if OPUS_OK else 'NOT FOUND'}")
if not OPUS_OK:
    print("⚠️ libopus مو موجود: الصوت ما راح يشتغل. تأكد ان 'av' موجودة بـ requirements.txt او ثبت libopus0 بالنظام.")

bot = discord.Client(intents=discord.Intents.default())
tree = app_commands.CommandTree(bot)


# ================================================================ per-server state
class GuildState:
    def __init__(self):
        self.lock = asyncio.Lock()
        self.queue: list[dict] = []          # {"query", "title", "requester"}
        self.current: Optional[dict] = None  # info of the playing track
        self.current_item: Optional[dict] = None
        self.source = None
        self.play_id = 0                     # يتغير مع كل تشغيل حتى نتجاهل after القديم
        self.skipped = False
        self.volume = DEFAULT_VOLUME
        self.loop = "off"                    # off / track / queue
        self.autoplay = False
        self.filter = "none"
        self.last_id: Optional[str] = None   # يوتيوب فقط (للتشغيل التلقائي)
        self.history: deque = deque(maxlen=20)
        self.panel = None
        self.view = None
        self.cmd_channel = None
        self.idle_task = None
        self.alone_task = None
        self.stay247 = False                 # وضع 24/7 (يدوي فقط)
        self.fails = 0                       # اغاني فاشلة ورا بعض

    def reset(self):
        """نظف كل شي يخص التشغيل (يبقى الصوت)."""
        self.play_id += 1
        self.queue = []
        self.current = None
        self.current_item = None
        self.source = None
        self.skipped = False
        self.fails = 0
        self.loop = "off"
        self.autoplay = False
        self.filter = "none"
        self.last_id = None
        for attr in ("idle_task", "alone_task"):
            t = getattr(self, attr)
            if t:
                t.cancel()
                setattr(self, attr, None)


states: dict[int, GuildState] = {}


def get_state(guild_id: int) -> GuildState:
    st = states.get(guild_id)
    if st is None:
        st = states[guild_id] = GuildState()
    return st


def cancel_task(st: GuildState, attr: str):
    t = getattr(st, attr)
    if t:
        t.cancel()
        setattr(st, attr, None)


# ================================================================ small helpers
def fmt_duration(sec):
    if not sec:
        return None
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02}:{s:02}" if h else f"{m}:{s:02}"


def shorten(text: str, n: int) -> str:
    text = text or ""
    return text if len(text) <= n else text[: n - 1] + "…"


def item_title(item: dict) -> str:
    return item.get("title") or shorten(item["query"], 50)


def filter_options(current: str) -> list[discord.SelectOption]:
    return [
        discord.SelectOption(label=f["label"], value=key, description=f["desc"], emoji=f["emoji"], default=(key == current))
        for key, f in FILTERS.items()
    ]


# ================================================================ saved playlists + favorites (per user)
def load_data() -> dict:
    try:
        with open(DATA_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save_data(data: dict):
    tmp = DATA_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, DATA_FILE)


def user_playlists(uid: int) -> dict:
    return load_data().get(str(uid), {})


def add_playlist(uid: int, name: str, url: str) -> str:
    data = load_data()
    mine = data.setdefault(str(uid), {})
    replaced = name in mine
    if not replaced and len(mine) >= MAX_PLAYLISTS:
        return "full"
    mine[name] = {"url": url}
    save_data(data)
    return "replaced" if replaced else "ok"


def remove_playlist(uid: int, name: str) -> bool:
    data = load_data()
    mine = data.get(str(uid), {})
    if name not in mine:
        return False
    del mine[name]
    save_data(data)
    return True


def already_saved(uid: int, url: str) -> bool:
    return any(p.get("url") == url for p in user_playlists(uid).values())


def get_favs(uid: int) -> list[dict]:
    return load_data().get("_fav", {}).get(str(uid), [])


def add_fav(uid: int, title: str, url: str) -> str:
    data = load_data()
    favs = data.setdefault("_fav", {}).setdefault(str(uid), [])
    if any(f.get("url") == url for f in favs):
        return "exists"
    if len(favs) >= MAX_FAVORITES:
        return "full"
    favs.append({"title": title, "url": url})
    save_data(data)
    return "ok"


def clear_favs(uid: int):
    data = load_data()
    if data.get("_fav", {}).pop(str(uid), None) is not None:
        save_data(data)


def _write_json(path: str, data: dict):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def load_247() -> dict:
    try:
        with open(STAY_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def remember_247(guild_id: int, channel_id: int):
    data = load_247()
    data[str(guild_id)] = channel_id
    _write_json(STAY_FILE, data)


def forget_247(guild_id: int):
    data = load_247()
    if data.pop(str(guild_id), None) is not None:
        _write_json(STAY_FILE, data)


# ================================================================ resolving links / searching
def is_youtube_playlist(u: str) -> bool:
    return ("youtube.com" in u or "youtu.be" in u) and "/playlist" in u and "list=" in u


def is_collection_url(u: str) -> bool:
    if not u.startswith(("http://", "https://")):
        return False
    if "open.spotify.com" in u:
        return "/playlist/" in u or "/album/" in u
    return is_youtube_playlist(u)


def ydl_opts(**extra) -> dict:
    opts = {"format": "bestaudio/best", "noplaylist": True, "quiet": True, "no_warnings": True}
    if os.path.isfile(COOKIES_FILE):
        opts["cookiefile"] = COOKIES_FILE
    opts.update(extra)
    return opts


def _g(obj, *names, default=None):
    """Read an attribute or a dict key, trying several possible names."""
    if obj is None:
        return default
    for n in names:
        if isinstance(obj, dict):
            v = obj.get(n)
        else:
            v = getattr(obj, n, None)
        if v is not None:
            return v
    return default


def _first_artist(entity) -> str:
    artists = _g(entity, "artists", default=None)
    if isinstance(artists, (list, tuple)) and artists:
        return _g(artists[0], "name", default="") or ""
    return ""


def _track_query(t, fallback_artist: str = "") -> str:
    title = _g(t, "name", "title", default="") or ""
    artist = _first_artist(t) or fallback_artist
    return f"{artist} - {title}".strip(" -") if title else ""


def _track_list(entity, fallback_artist: str = "") -> list[str]:
    tracks = _g(entity, "tracks", "items", default=[])
    if not isinstance(tracks, (list, tuple)):
        tracks = _g(tracks, "items", default=[])
    out = []
    for it in tracks or []:
        t = _g(it, "track", default=it)          # بعض النماذج تلف الاغنية داخل عنصر
        q = _track_query(t, fallback_artist)
        if q:
            out.append(q)
    return out


def resolve_sync(query: str):
    """Return (items, title, is_collection). items = [(query, title_or_None)]."""
    if "open.spotify.com" in query:
        with SpotifyClient() as client:
            if "/track/" in query:
                q = _track_query(client.get_track(query))
                return ([(q, q)] if q else []), None, False
            if "/album/" in query:
                entity = client.get_album(query)
            elif "/playlist/" in query:
                entity = client.get_playlist(query)
            else:
                return [], None, False
        names = _track_list(entity, fallback_artist=_first_artist(entity))[:100]
        if not names:
            print("spotify: ما لكيت اغاني بالرد:", repr(entity)[:400])
        return [(n, n) for n in names], _g(entity, "name", "title"), True

    if is_youtube_playlist(query):
        with yt_dlp.YoutubeDL(ydl_opts(noplaylist=False, extract_flat="in_playlist", playlistend=100)) as ydl:
            info = ydl.extract_info(query, download=False)
        items = []
        for e in info.get("entries") or []:
            if not e:
                continue
            u = e.get("url") or ""
            if not u.startswith("http"):
                u = f"https://www.youtube.com/watch?v={e.get('id')}"
            items.append((u, e.get("title")))
        return items, info.get("title"), True

    if query.startswith("http"):
        return [(query, None)], None, False
    return [(query, query)], None, False


def extract(query: str) -> dict:
    """Return track info for a link or a search string (YouTube first, SoundCloud as backup)."""
    attempts = [query] if query.startswith("http") else [f"ytsearch1:{query}", f"scsearch1:{query}"]
    last = None
    for q in attempts:
        try:
            with yt_dlp.YoutubeDL(ydl_opts()) as ydl:
                info = ydl.extract_info(q, download=False)
            if "entries" in info:
                entries = [e for e in info["entries"] if e]
                if not entries:
                    raise RuntimeError("no results")
                info = entries[0]
            return {
                "stream": info["url"],
                "title": info.get("title", query),
                "url": info.get("webpage_url"),
                "thumb": info.get("thumbnail"),
                "duration": info.get("duration"),
                "id": info.get("id"),
                "headers": info.get("http_headers") or {},
                "yt": (info.get("extractor_key") or "").lower().startswith("youtube"),
            }
        except Exception as e:
            last = e
            print(f"extract failed ({q[:40]}):", e)
    raise last


def search_sync(query: str) -> list[dict]:
    for prefix in ("ytsearch5:", "scsearch5:"):
        try:
            with yt_dlp.YoutubeDL(ydl_opts(extract_flat=True)) as ydl:
                info = ydl.extract_info(prefix + query, download=False)
            res = []
            for e in info.get("entries") or []:
                if not e:
                    continue
                url = e.get("url") or (f"https://www.youtube.com/watch?v={e['id']}" if e.get("id") else None)
                if url and url.startswith("http"):
                    res.append({
                        "title": e.get("title") or url,
                        "url": url,
                        "duration": e.get("duration"),
                        "channel": e.get("channel") or e.get("uploader") or "",
                    })
            if res:
                return res
        except Exception as e:
            print("search failed:", e)
    return []


def related_sync(video_id: str) -> list[dict]:
    """اغاني مشابهة من Mix يوتيوب."""
    url = f"https://www.youtube.com/watch?v={video_id}&list=RD{video_id}"
    with yt_dlp.YoutubeDL(ydl_opts(noplaylist=False, extract_flat="in_playlist", playlistend=15)) as ydl:
        info = ydl.extract_info(url, download=False)
    out = []
    for e in info.get("entries") or []:
        if e and e.get("id"):
            out.append({"id": e["id"], "url": f"https://www.youtube.com/watch?v={e['id']}", "title": e.get("title")})
    return out


# ================================================================ audio source with position tracking
class TrackedAudio(discord.PCMVolumeTransformer):
    """PCM source يحسب مكان الاغنية (حتى نكمل من نفس المكان عند تغيير الفلتر)."""

    def __init__(self, original, volume: float, start: float, speed: float):
        super().__init__(original, volume=volume)
        self.start = start
        self.speed = speed
        self.frames = 0

    def read(self):
        data = super().read()
        if data:
            self.frames += 1
        return data

    @property
    def position(self) -> float:
        return self.start + self.frames * 0.02 * self.speed


def make_source(info: dict, st: GuildState, offset: float = 0.0):
    f = FILTERS[st.filter]
    before = FFMPEG_BEFORE
    ua = (info.get("headers") or {}).get("User-Agent")
    if ua and '"' not in ua and str(info["stream"]).startswith("http"):
        before += f' -user_agent "{ua}"'
    if offset >= 1:
        before = f"-ss {offset:.2f} " + before
    options = "-vn"
    if f["af"]:
        options += f' -af "{f["af"]}"'
    errlog = tempfile.TemporaryFile()            # حتى نعرف ليش FFmpeg فشل
    audio = discord.FFmpegPCMAudio(info["stream"], executable=FFMPEG_EXE, before_options=before,
                                   options=options, stderr=errlog)
    source = TrackedAudio(audio, st.volume, offset, f["speed"])
    source.errlog = errlog
    return source


def short_error(text, n: int = 180) -> str:
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(text))
    text = re.sub(r"https?://\S+", "<url>", text).replace("`", "'").strip()
    return shorten(text, n) or "بدون رسالة"


def ffmpeg_error(source) -> str:
    try:
        source.errlog.seek(0)
        lines = source.errlog.read().decode("utf-8", "ignore").strip().splitlines()
        return short_error("\n".join(lines[-3:]), 300)
    except Exception:
        return "بدون رسالة"


async def connect_voice(guild, channel):
    """يرجع اتصال صوتي شغال (ويتخلص من الاتصال المعلق)."""
    vc = guild.voice_client
    if vc and not vc.is_connected():
        try:
            await vc.disconnect(force=True)
        except Exception:
            pass
        vc = None
    return vc or await channel.connect()


# ================================================================ voice helpers
async def check_voice(interaction: discord.Interaction) -> bool:
    """Quick checks (must be called before the interaction is answered)."""
    uv = interaction.user.voice
    if not uv or not uv.channel:
        await interaction.response.send_message("ادخل روم صوتي اول.", ephemeral=True)
        return False
    vc = interaction.guild.voice_client
    if vc and vc.channel != uv.channel:
        await interaction.response.send_message("البوت موجود بروم صوتي ثاني.", ephemeral=True)
        return False
    return True


async def control_guard(interaction: discord.Interaction, need_track: bool = True):
    """للتحكم: لازم يكون بنفس الروم مال البوت. يرجع VoiceClient او None."""
    guild = interaction.guild
    vc = guild.voice_client if guild else None
    st = get_state(guild.id) if guild else None
    if not vc or (need_track and not st.current):
        await interaction.response.send_message("ماكو شي يشتغل.", ephemeral=True)
        return None
    uv = interaction.user.voice
    if not uv or uv.channel != vc.channel:
        await interaction.response.send_message("لازم تكون بنفس الروم الصوتي مال البوت.", ephemeral=True)
        return None
    return vc


async def notify(guild: discord.Guild, text: str, delete_after: Optional[float] = None):
    """رسالة بشات الروم الصوتي (او بالشات اللي انكتب بي الامر اذا ما يكدر)."""
    st = get_state(guild.id)
    vc = guild.voice_client
    targets = []
    if vc:
        targets.append(vc.channel)
    if st.cmd_channel:
        targets.append(st.cmd_channel)
    for ch in targets:
        try:
            await ch.send(text, delete_after=delete_after, allowed_mentions=discord.AllowedMentions.none())
            return
        except (discord.HTTPException, AttributeError):
            continue


async def enqueue(interaction: discord.Interaction, items: list) -> tuple[int, Optional[str]]:
    """items = [(query, title)]. يرجع (عدد المضاف, رسالة خطأ)."""
    guild = interaction.guild
    st = get_state(guild.id)
    items = items[: max(0, MAX_QUEUE - len(st.queue))]
    if not items:
        return 0, None
    try:
        vc = await connect_voice(guild, interaction.user.voice.channel)
    except Exception as e:
        print("voice connect error:", e)
        return 0, "ما كدرت ادخل الروم الصوتي. تأكد من صلاحيتي Connect و Speak."
    cancel_task(st, "idle_task")
    cancel_task(st, "alone_task")
    st.cmd_channel = interaction.channel
    st.fails = 0
    requester = interaction.user.display_name
    st.queue.extend({"query": q, "title": t, "requester": requester} for q, t in items)
    if not vc.is_playing() and not vc.is_paused():
        await play_next(guild)
    else:
        await refresh_panel(guild)
    return len(items), None


async def add_to_queue(interaction: discord.Interaction, items: list, label: Optional[str] = None) -> str:
    """يضيف للطابور + يبلغ شات الروم الصوتي. يرجع نص للشخص اللي طلب."""
    st = get_state(interaction.guild.id)
    was_playing = bool(st.current)
    added, err = await enqueue(interaction, items)
    if err:
        return err
    if not added:
        return "الطابور ممتلئ."
    if was_playing:
        who = interaction.user.display_name
        if added == 1:
            what = f"**{shorten(items[0][1] or items[0][0], 60)}**"
        else:
            what = f"**{shorten(label, 50)}** ({added} اغنية)" if label else f"{added} اغنية"
        await notify(interaction.guild, f"➕ **{who}** ضاف {what}", delete_after=20)
    return f"✅ انضافت {added} للطابور"


# ================================================================ now-playing panel
def build_embed(guild: discord.Guild) -> discord.Embed:
    st = get_state(guild.id)
    info = st.current
    vc = guild.voice_client
    f = FILTERS[st.filter]
    stay = "✅ شغال" if st.stay247 else "❌ مطفي"

    if not info:                                   # وضع 24/7 والطابور فاضي
        embed = discord.Embed(
            title="🕒 وضع 24/7 شغال",
            description="البوت باقي بالروم ومحد شغل شي هسه.\nاضغط **🔎 بحث** او **📂 قوائمي** او اكتب `/play`.",
            color=0x5865F2,
        )
        embed.add_field(name="🔊 الصوت", value=f"{round(st.volume * 100)}%", inline=True)
        embed.add_field(name="🎛️ الفلتر", value=f"{f['emoji']} {f['label']}", inline=True)
        embed.add_field(name="🕒 24/7", value=stay, inline=True)
        embed.set_footer(text="يطلع بس اذا اطفيت 24/7 او فصلته يدوي")
        return embed

    paused = bool(vc and vc.is_paused())
    title = info["title"].replace("[", "(").replace("]", ")")
    desc = f"**[{title}]({info['url']})**" if info.get("url") else f"**{title}**"

    embed = discord.Embed(
        title="⏸️ موقفة مؤقتاً" if paused else "🎶 يشتغل هسه",
        description=desc,
        color=0xF1C40F if paused else 0x1DB954,
    )
    if info.get("thumb"):
        embed.set_thumbnail(url=info["thumb"])

    embed.add_field(name="⏳ المدة", value=fmt_duration(info.get("duration")) or "مباشر", inline=True)
    embed.add_field(name="🔊 الصوت", value=f"{round(st.volume * 100)}%", inline=True)
    embed.add_field(name="👤 طلبها", value=shorten(info.get("requester", "-"), 25), inline=True)
    embed.add_field(name="🎛️ الفلتر", value=f"{f['emoji']} {f['label']}", inline=True)
    embed.add_field(name="🔁 التكرار", value=LOOP_LABELS[st.loop], inline=True)
    embed.add_field(name="♾️ تلقائي", value="✅ شغال" if st.autoplay else "❌ مطفي", inline=True)
    embed.add_field(name="🕒 24/7", value=stay, inline=True)

    if st.queue:
        lines = [f"**{i}.** {shorten(item_title(it), 55)}" for i, it in enumerate(st.queue[:3], 1)]
        if len(st.queue) > 3:
            lines.append(f"… و {len(st.queue) - 3} بعد")
        nxt = "\n".join(lines)
    else:
        nxt = "♾️ راح يكمل بأغاني مشابهة" if st.autoplay else "الطابور فارغ"
    embed.add_field(name=f"📜 التالي ({len(st.queue)})", value=nxt, inline=False)
    embed.set_footer(text="التحكم للي بنفس الروم الصوتي")
    return embed


def queue_embed(guild: discord.Guild) -> discord.Embed:
    st = get_state(guild.id)
    e = discord.Embed(title="📜 الطابور", color=0x5865F2)
    lines = []
    if st.current:
        lines.append(f"🎶 **يشتغل هسه:** {shorten(st.current['title'], 70)}\n")
    for i, it in enumerate(st.queue[:15], 1):
        lines.append(f"`{i}.` {shorten(item_title(it), 55)} — {shorten(it['requester'], 15)}")
    if len(st.queue) > 15:
        lines.append(f"… و {len(st.queue) - 15} بعد")
    if not st.queue:
        lines.append("الطابور فارغ.")
    e.description = "\n".join(lines)
    e.set_footer(text=f"التكرار: {LOOP_LABELS[st.loop]} • تلقائي: {'شغال' if st.autoplay else 'مطفي'}")
    return e


class FilterSelect(discord.ui.Select):
    def __init__(self):
        super().__init__(placeholder="🎛️ فلتر الصوت", options=filter_options("none"), row=3)

    async def callback(self, interaction: discord.Interaction):
        vc = await control_guard(interaction)
        if not vc:
            return
        await interaction.response.defer()
        await set_filter(interaction.guild, self.values[0])


class PlayerView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=None)
        self.filter_select = FilterSelect()
        self.add_item(self.filter_select)

    def sync(self, guild: discord.Guild):
        st = get_state(guild.id)
        vc = guild.voice_client
        self.pause_resume.emoji = "▶️" if vc and vc.is_paused() else "⏸️"
        self.loop_btn.emoji = "🔂" if st.loop == "track" else "🔁"
        self.loop_btn.style = discord.ButtonStyle.success if st.loop != "off" else discord.ButtonStyle.secondary
        self.autoplay_btn.style = discord.ButtonStyle.success if st.autoplay else discord.ButtonStyle.secondary
        self.stay_btn.style = discord.ButtonStyle.success if st.stay247 else discord.ButtonStyle.secondary
        self.filter_select.options = filter_options(st.filter)
        return self

    async def _edit(self, interaction: discord.Interaction):
        await interaction.response.edit_message(embed=build_embed(interaction.guild), view=self.sync(interaction.guild))

    # ---- row 0: playback
    @discord.ui.button(emoji="⏸️", style=discord.ButtonStyle.primary, row=0)
    async def pause_resume(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        if vc.is_paused():
            vc.resume()
        elif vc.is_playing():
            vc.pause()
        await self._edit(interaction)

    @discord.ui.button(emoji="⏭️", style=discord.ButtonStyle.secondary, row=0)
    async def skip_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        await interaction.response.defer()
        get_state(interaction.guild.id).skipped = True
        if vc.is_playing() or vc.is_paused():
            vc.stop()

    @discord.ui.button(emoji="⏹️", style=discord.ButtonStyle.danger, row=0)
    async def stop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        await interaction.response.defer()
        stay = get_state(interaction.guild.id).stay247
        await stop_all(interaction.guild)
        if stay:
            await interaction.followup.send("⏹️ وقفت الاغنية وبقيت بالروم لأن 24/7 شغال. اطفيه اذا تريدني اطلع.", ephemeral=True)

    @discord.ui.button(emoji="🔉", style=discord.ButtonStyle.secondary, row=0)
    async def vol_down(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        st = get_state(interaction.guild.id)
        set_volume(interaction.guild, st.volume - VOL_STEP)
        await self._edit(interaction)

    @discord.ui.button(emoji="🔊", style=discord.ButtonStyle.secondary, row=0)
    async def vol_up(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        st = get_state(interaction.guild.id)
        set_volume(interaction.guild, st.volume + VOL_STEP)
        await self._edit(interaction)

    # ---- row 1: queue tools
    @discord.ui.button(emoji="🔁", style=discord.ButtonStyle.secondary, row=1)
    async def loop_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        st = get_state(interaction.guild.id)
        st.loop = {"off": "track", "track": "queue", "queue": "off"}[st.loop]
        await self._edit(interaction)

    @discord.ui.button(emoji="🔀", style=discord.ButtonStyle.secondary, row=1)
    async def shuffle_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        random.shuffle(get_state(interaction.guild.id).queue)
        await self._edit(interaction)

    @discord.ui.button(emoji="❤️", style=discord.ButtonStyle.secondary, row=1)
    async def fav_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        st = get_state(interaction.guild.id)
        info = st.current
        if not info or not info.get("url"):
            return await interaction.response.send_message("ماكو اغنية اقدر احفظها.", ephemeral=True)
        res = add_fav(interaction.user.id, info["title"], info["url"])
        text = {"ok": "❤️ انضافت لمفضلتك.", "exists": "هذي موجودة بمفضلتك من قبل.",
                "full": f"مفضلتك وصلت الحد ({MAX_FAVORITES})."}[res]
        await interaction.response.send_message(text, ephemeral=True)

    @discord.ui.button(emoji="📜", style=discord.ButtonStyle.secondary, row=1)
    async def queue_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(embed=queue_embed(interaction.guild), ephemeral=True)

    @discord.ui.button(emoji="🕘", style=discord.ButtonStyle.secondary, row=1)
    async def history_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await show_history(interaction)

    # ---- row 2: extras
    @discord.ui.button(label="بحث", emoji="🔎", style=discord.ButtonStyle.secondary, row=2)
    async def search_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SearchModal())

    @discord.ui.button(label="قوائمي", emoji="📂", style=discord.ButtonStyle.primary, row=2)
    async def playlists_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        await show_playlists(interaction)

    @discord.ui.button(label="تلقائي", emoji="♾️", style=discord.ButtonStyle.secondary, row=2)
    async def autoplay_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        st = get_state(interaction.guild.id)
        st.autoplay = not st.autoplay
        await self._edit(interaction)

    @discord.ui.button(label="مسح", emoji="🧹", style=discord.ButtonStyle.secondary, row=2)
    async def clear_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction)
        if not vc:
            return
        get_state(interaction.guild.id).queue.clear()
        await self._edit(interaction)

    @discord.ui.button(label="24/7", emoji="🕒", style=discord.ButtonStyle.secondary, row=2)
    async def stay_btn(self, interaction: discord.Interaction, button: discord.ui.Button):
        vc = await control_guard(interaction, need_track=False)
        if not vc:
            return
        st = get_state(interaction.guild.id)
        enable = not st.stay247
        await interaction.response.defer()
        await set_247(interaction.guild, enable)
        await interaction.followup.send(
            "🕒 24/7 شغال: ما اطلع الا اذا اطفيته او فصلتني." if enable
            else f"🕒 24/7 اطفى: يرجع يطلع تلقائياً بعد {IDLE_LEAVE_MIN} دقايق.",
            ephemeral=True)


async def delete_panel(guild: discord.Guild):
    st = get_state(guild.id)
    msg, st.panel, st.view = st.panel, None, None
    if msg:
        try:
            await msg.delete()
        except discord.HTTPException:
            pass


async def send_panel(guild: discord.Guild):
    """Send the now-playing embed (with all buttons) to the voice channel's chat."""
    await delete_panel(guild)
    st = get_state(guild.id)
    vc = guild.voice_client
    if not vc or (not st.current and not st.stay247):
        return

    view = PlayerView().sync(guild)
    embed = build_embed(guild)
    targets = [vc.channel]
    if st.cmd_channel:
        targets.append(st.cmd_channel)
    msg = None
    for ch in targets:
        try:
            msg = await ch.send(embed=embed, view=view)   # شات الروم الصوتي
            break
        except (discord.HTTPException, AttributeError):
            continue
    if not msg:
        print("ما كدرت ارسل بشات الروم الصوتي. تأكد من صلاحيات البوت (View Channel, Send Messages, Embed Links).")
        return
    st.panel, st.view = msg, view


async def refresh_panel(guild: discord.Guild):
    st = get_state(guild.id)
    if st.panel and st.view and (st.current or st.stay247):
        try:
            await st.panel.edit(embed=build_embed(guild), view=st.view.sync(guild))
        except discord.HTTPException:
            pass


# ================================================================ search / history / favorites UI
class SearchModal(discord.ui.Modal):
    def __init__(self):
        super().__init__(title="🔎 بحث عن اغنية")
        self.q = discord.ui.TextInput(label="اسم الاغنية او الفنان", max_length=100)
        self.add_item(self.q)

    async def on_submit(self, interaction: discord.Interaction):
        await run_search(interaction, self.q.value.strip())


class SearchSelect(discord.ui.Select):
    def __init__(self, results: list[dict]):
        self.results = results
        options = []
        for i, r in enumerate(results[:5]):
            dur = fmt_duration(r.get("duration"))
            desc = " • ".join(x for x in (r.get("channel"), dur) if x)
            options.append(discord.SelectOption(label=shorten(r["title"], 100), value=str(i),
                                                description=shorten(desc, 100) or None, emoji="🎵"))
        super().__init__(placeholder="اختار الاغنية...", options=options)

    async def callback(self, interaction: discord.Interaction):
        r = self.results[int(self.values[0])]
        if not await check_voice(interaction):
            return
        await interaction.response.defer()
        text = await add_to_queue(interaction, [(r["url"], r["title"])])
        await interaction.edit_original_response(content=text, view=None)


class SearchResultsView(discord.ui.View):
    def __init__(self, results: list[dict]):
        super().__init__(timeout=120)
        self.add_item(SearchSelect(results))


async def run_search(interaction: discord.Interaction, query: str):
    if not query:
        return await interaction.response.send_message("اكتب شي تبحث عنه.", ephemeral=True)
    if not await check_voice(interaction):
        return
    await interaction.response.defer(ephemeral=True)
    results = await asyncio.get_running_loop().run_in_executor(None, search_sync, query)
    if not results:
        return await interaction.followup.send("ما لكيت نتائج.", ephemeral=True)
    await interaction.followup.send("🔎 اختار الاغنية:", view=SearchResultsView(results), ephemeral=True)


class HistorySelect(discord.ui.Select):
    def __init__(self, entries: list[dict]):
        self.entries = entries
        options = [
            discord.SelectOption(label=shorten(e["title"], 100), value=str(i),
                                 description=shorten(f"طلبها {e['requester']}", 100), emoji="🕘")
            for i, e in enumerate(entries)
        ]
        super().__init__(placeholder="اختار اغنية تعيدها...", options=options)

    async def callback(self, interaction: discord.Interaction):
        e = self.entries[int(self.values[0])]
        if not await check_voice(interaction):
            return
        await interaction.response.defer()
        text = await add_to_queue(interaction, [(e["url"], e["title"])])
        await interaction.edit_original_response(content=text, view=None)


class HistoryView(discord.ui.View):
    def __init__(self, entries: list[dict]):
        super().__init__(timeout=120)
        self.add_item(HistorySelect(entries))


async def show_history(interaction: discord.Interaction):
    st = get_state(interaction.guild.id)
    seen, entries = set(), []
    for e in reversed(st.history):          # الاحدث اول
        if e.get("url") and e["url"] not in seen:
            seen.add(e["url"])
            entries.append(e)
        if len(entries) >= 10:
            break
    if not entries:
        return await interaction.response.send_message("ماكو سجل لهسه.", ephemeral=True)
    await interaction.response.send_message("🕘 آخر ما اشتغل:", view=HistoryView(entries), ephemeral=True)


class FavoritesView(discord.ui.View):
    def __init__(self):
        super().__init__(timeout=180)

    @discord.ui.button(label="شغل الكل", emoji="▶️", style=discord.ButtonStyle.success)
    async def play_all(self, interaction: discord.Interaction, button: discord.ui.Button):
        favs = get_favs(interaction.user.id)
        if not favs:
            return await interaction.response.send_message("مفضلتك فاضية.", ephemeral=True)
        if not await check_voice(interaction):
            return
        await interaction.response.defer(ephemeral=True)
        text = await add_to_queue(interaction, [(f["url"], f["title"]) for f in favs], label="المفضلة")
        await interaction.followup.send(text, ephemeral=True)

    @discord.ui.button(label="مسح الكل", emoji="🗑️", style=discord.ButtonStyle.danger)
    async def clear_all(self, interaction: discord.Interaction, button: discord.ui.Button):
        clear_favs(interaction.user.id)
        await interaction.response.edit_message(content="🗑️ انمسحت مفضلتك.", embed=None, view=None)


# ================================================================ saved playlists UI
class SaveModal(discord.ui.Modal):
    def __init__(self, url: str, default: Optional[str]):
        super().__init__(title="حفظ البلاي ليست")
        self.url = url
        self.pl_name = discord.ui.TextInput(
            label="اسم البلاي ليست",
            default=(default or "")[:80] or None,
            max_length=80,
            required=True,
        )
        self.add_item(self.pl_name)

    async def on_submit(self, interaction: discord.Interaction):
        name = self.pl_name.value.strip()
        result = add_playlist(interaction.user.id, name, self.url)
        if result == "full":
            text = f"وصلت الحد الاعلى ({MAX_PLAYLISTS}). احذف وحدة بـ /deleteplaylist"
        elif result == "replaced":
            text = f"✅ استبدلت البلاي ليست اللي بنفس الاسم: **{name}**"
        else:
            text = f"✅ انحفظت: **{name}**"
        await interaction.response.send_message(text, ephemeral=True)


class SaveView(discord.ui.View):
    """يطلع بعد تشغيل بلاي ليست/البوم. الحفظ اختياري."""
    def __init__(self, url: str, default_name: Optional[str]):
        super().__init__(timeout=180)
        self.url = url
        self.default_name = default_name
        self.message = None

    @discord.ui.button(label="احفظ البلاي ليست", emoji="💾", style=discord.ButtonStyle.success)
    async def save(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_modal(SaveModal(self.url, self.default_name))

    async def on_timeout(self):
        if self.message:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


class PlaylistSelect(discord.ui.Select):
    def __init__(self, pls: dict, n_favs: int):
        options = []
        if n_favs:
            options.append(discord.SelectOption(label=f"المفضلة ({n_favs})", value="fav",
                                                description="كل اغانيك المفضلة", emoji="❤️"))
        for name, p in list(pls.items())[:MAX_PLAYLISTS]:
            options.append(discord.SelectOption(
                label=shorten(name, 100),
                value="pl:" + name,
                description="Spotify" if "spotify" in p.get("url", "") else "YouTube",
                emoji="🎧",
            ))
        super().__init__(placeholder="اختار بلاي ليست...", options=options)

    async def callback(self, interaction: discord.Interaction):
        value = self.values[0]
        if value == "fav":
            favs = get_favs(interaction.user.id)
            items, name = [(f["url"], f["title"]) for f in favs], "المفضلة"
            if not items:
                return await interaction.response.edit_message(content="مفضلتك فاضية.", view=None)
            if not await check_voice(interaction):
                return
            await interaction.response.defer()
        else:
            name = value[3:]
            pl = user_playlists(interaction.user.id).get(name)
            if not pl:
                return await interaction.response.edit_message(content="ما لكيتها (انحذفت؟).", view=None)
            if not await check_voice(interaction):
                return
            await interaction.response.defer()
            try:
                items, _, _ = await asyncio.get_running_loop().run_in_executor(None, resolve_sync, pl["url"])
            except Exception as e:
                print("playlist resolve error:", e)
                return await interaction.edit_original_response(content="ما كدرت افتح البلاي ليست.", view=None)
            if not items:
                return await interaction.edit_original_response(content="البلاي ليست فارغة.", view=None)
        text = await add_to_queue(interaction, items, label=name)
        await interaction.edit_original_response(content=f"{text} — **{shorten(name, 50)}**", view=None)


class PlaylistPicker(discord.ui.View):
    def __init__(self, pls: dict, n_favs: int):
        super().__init__(timeout=120)
        self.add_item(PlaylistSelect(pls, n_favs))


async def show_playlists(interaction: discord.Interaction):
    pls = user_playlists(interaction.user.id)
    n_favs = len(get_favs(interaction.user.id))
    if not pls and not n_favs:
        return await interaction.response.send_message(
            "ما عندك بلاي ليستات محفوظة.\nشغل رابط بلاي ليست او البوم، وبعدها اضغط 💾 احفظ.\nاو اضغط ❤️ على اغنية تنحفظ بالمفضلة.",
            ephemeral=True,
        )
    await interaction.response.send_message("📂 بلاي ليستاتك:", view=PlaylistPicker(pls, n_favs), ephemeral=True)


# ================================================================ playback engine
def start_source(guild: discord.Guild, st: GuildState, offset: float = 0.0):
    vc = guild.voice_client
    st.play_id += 1
    pid = st.play_id
    if vc.is_playing() or vc.is_paused():
        vc.stop()                         # after القديم يتجاهله play_id
    source = make_source(st.current, st, offset)
    st.source = source

    def after(err):
        if err:
            print("player error:", err)
        asyncio.run_coroutine_threadsafe(on_track_end(guild, pid), bot.loop)

    vc.play(source, after=after)


async def count_failure(guild: discord.Guild, st: GuildState):
    st.fails += 1
    if st.fails >= MAX_FAILS:
        st.queue.clear()
        st.autoplay = False
        st.loop = "off"
        await notify(guild, f"⛔ وقفت لأن {MAX_FAILS} اغاني ورا بعض فشلت. شغل `/diag` وصور النتيجة.", delete_after=180)


async def on_track_end(guild: discord.Guild, pid: int):
    st = states.get(guild.id)
    if not st or pid != st.play_id:
        return
    vc = guild.voice_client
    if not vc:
        st.reset()
        return
    cur = st.current_item
    source = st.source
    if source is not None and not st.skipped:
        if getattr(source, "frames", 1) == 0:            # ولا لحظة صوت => FFmpeg فشل
            title = shorten(st.current["title"], 60) if st.current else "الاغنية"
            await notify(guild, f"⚠️ ما طلع صوت لـ **{title}**\n`{ffmpeg_error(source)}`", delete_after=90)
            cur = None
            await count_failure(guild, st)
        else:
            st.fails = 0
    if cur:
        if st.loop == "track" and not st.skipped:
            st.queue.insert(0, cur)
        elif st.loop == "queue":
            st.queue.append(cur)
    st.skipped = False
    st.current_item = None
    await play_next(guild)


async def fill_autoplay(st: GuildState):
    if not st.last_id:
        return
    try:
        entries = await asyncio.get_running_loop().run_in_executor(None, related_sync, st.last_id)
    except Exception as e:
        print("autoplay error:", e)
        return
    recent = {h.get("id") for h in st.history if h.get("id")}
    for e in entries:
        if e["id"] != st.last_id and e["id"] not in recent:
            st.queue.append({"query": e["url"], "title": e.get("title"), "requester": "♾️ تلقائي"})
            return


def idle_check(vc, st: GuildState) -> bool:
    return not st.stay247 and not vc.is_playing() and not vc.is_paused() and not st.queue


def alone_check(vc, st: GuildState) -> bool:
    if st.stay247:
        return False
    me = bot.user.id if bot.user else None
    for uid in vc.channel.voice_states:            # يشمل حتى اللي مو محفوظين بالكاش
        if uid == me:
            continue
        member = vc.channel.guild.get_member(uid)
        if member is None or not member.bot:
            return False
    return True


def schedule_leave(guild: discord.Guild, attr: str, seconds: float, check, message: Optional[str] = None):
    st = get_state(guild.id)
    cancel_task(st, attr)

    async def _run():
        try:
            await asyncio.sleep(seconds)
        except asyncio.CancelledError:
            return
        setattr(st, attr, None)           # حتى stop_all ما يلغي هذي المهمة وهي تشتغل
        vc = guild.voice_client
        if vc and check(vc, st):
            if message:
                await notify(guild, message, delete_after=30)
            await stop_all(guild)

    setattr(st, attr, asyncio.create_task(_run()))


async def play_next(guild: discord.Guild):
    st = get_state(guild.id)
    async with st.lock:
        while True:
            vc = guild.voice_client
            if not vc:
                st.reset()
                await delete_panel(guild)
                return
            if vc.is_playing() or vc.is_paused():
                return
            if not st.queue and st.autoplay:
                await fill_autoplay(st)
            if not st.queue:
                st.current = None
                st.current_item = None
                st.source = None
                if st.stay247:
                    await ensure_panel(guild)       # يبقى بالروم ولوحة "24/7" ظاهرة
                else:
                    await delete_panel(guild)
                    schedule_leave(guild, "idle_task", IDLE_LEAVE_MIN * 60, idle_check, IDLE_MSG)
                return

            cancel_task(st, "idle_task")
            item = st.queue.pop(0)
            try:
                info = await asyncio.get_running_loop().run_in_executor(None, extract, item["query"])
            except Exception as e:
                print("extract error:", e)
                await notify(guild, f"⚠️ ما كدرت اشغل **{shorten(item_title(item), 60)}**\n`{short_error(e)}`",
                             delete_after=90)
                await count_failure(guild, st)
                continue                    # جرب اللي بعده

            if not guild.voice_client:
                return
            info["requester"] = item["requester"]
            st.current = info
            st.current_item = item
            st.skipped = False
            st.last_id = info["id"] if info.get("yt") and info.get("id") else None
            st.history.append({"title": info["title"], "url": info.get("url"),
                               "id": info.get("id"), "requester": item["requester"]})
            try:
                start_source(guild, st, 0.0)
            except Exception as e:
                print("play error:", repr(e))
                await notify(guild, f"⚠️ خطأ بالتشغيل: `{short_error(repr(e))}`\nشغل `/diag`", delete_after=180)
                st.queue.clear()
                st.current = st.current_item = st.source = None
                await delete_panel(guild)
                return
            await send_panel(guild)
            if DAVEY_BROKEN:
                await notify(guild, "⚠️ نسخة davey غلط والصوت راح يطلع صامت. لازم `davey==0.1.7` بـ requirements.txt")
            return


def set_volume(guild: discord.Guild, v: float):
    st = get_state(guild.id)
    st.volume = round(max(0.0, min(VOL_MAX, v)), 2)
    if st.source:
        st.source.volume = st.volume


async def set_filter(guild: discord.Guild, key: str):
    st = get_state(guild.id)
    if key not in FILTERS:
        return
    st.filter = key
    vc = guild.voice_client
    if vc and st.current and st.source:
        pos = st.source.position
        was_paused = vc.is_paused()
        start_source(guild, st, pos)       # يعيد التشغيل من نفس المكان بالفلتر الجديد
        if was_paused:
            vc.pause()
    await refresh_panel(guild)


IDLE_MSG = "👋 طلعت لأن الطابور خلص ومحد شغل شي."
ALONE_MSG = "👋 طلعت لأن ماكو أحد بالروم."


async def ensure_panel(guild: discord.Guild):
    st = get_state(guild.id)
    if st.panel and st.view:
        await refresh_panel(guild)
    else:
        await send_panel(guild)


async def stop_all(guild: discord.Guild):
    """يوقف التشغيل ويمسح الطابور. اذا 24/7 شغال يبقى بالروم، وغير هيك يطلع."""
    st = get_state(guild.id)
    vc = guild.voice_client
    if st.stay247 and vc:
        st.reset()                           # play_id يتغير حتى after القديم ينتجاهل
        if vc.is_playing() or vc.is_paused():
            vc.stop()
        await ensure_panel(guild)
        return
    st.reset()
    await delete_panel(guild)
    if vc:
        await vc.disconnect()


async def set_247(guild: discord.Guild, enabled: bool):
    """تفعيل/ايقاف وضع 24/7 (يدوي فقط)."""
    st = get_state(guild.id)
    vc = guild.voice_client
    st.stay247 = enabled
    if enabled:
        cancel_task(st, "idle_task")
        cancel_task(st, "alone_task")
        if vc:
            remember_247(guild.id, vc.channel.id)
        await ensure_panel(guild)
        return
    forget_247(guild.id)
    if vc:                                   # ارجع للسلوك الاعتيادي
        if alone_check(vc, st):
            schedule_leave(guild, "alone_task", ALONE_LEAVE_SEC, alone_check, ALONE_MSG)
        elif idle_check(vc, st):
            schedule_leave(guild, "idle_task", IDLE_LEAVE_MIN * 60, idle_check, IDLE_MSG)
    if st.current:
        await refresh_panel(guild)
    else:
        await delete_panel(guild)


async def restore_247():
    """بعد اعادة تشغيل البوت يرجع للرومات اللي كان 24/7 شغال بيها."""
    for gid, cid in list(load_247().items()):
        guild = bot.get_guild(int(gid))
        ch = guild.get_channel(int(cid)) if guild else None
        if not ch or guild.voice_client:
            continue
        try:
            await ch.connect()
        except Exception as e:
            print(f"24/7 rejoin failed ({gid}):", e)
            continue
        st = get_state(guild.id)
        st.stay247 = True
        await ensure_panel(guild)


# ================================================================ commands
@tree.command(name="play", description="رابط سبوتفاي/يوتيوب او اسم اغنية. فاضي = بلاي ليستاتك")
@app_commands.describe(query="رابط او اسم اغنية. اتركه فاضي حتى تشوف بلاي ليستاتك المحفوظة")
async def cmd_play(interaction: discord.Interaction, query: Optional[str] = None):
    if not query:
        return await show_playlists(interaction)
    if not await check_voice(interaction):
        return

    await interaction.response.defer(ephemeral=True)
    try:
        items, title, is_collection = await asyncio.get_running_loop().run_in_executor(None, resolve_sync, query)
    except Exception as e:
        print("resolve error:", e)
        return await interaction.followup.send("ما كدرت افتح الرابط.", ephemeral=True)
    if not items:
        return await interaction.followup.send("الرابط مو مدعوم (track / album / playlist بس).", ephemeral=True)

    text = await add_to_queue(interaction, items, label=title)
    if is_collection and not already_saved(interaction.user.id, query):
        view = SaveView(query, title)
        view.message = await interaction.followup.send(text, view=view, ephemeral=True, wait=True)
    else:
        await interaction.followup.send(text, ephemeral=True)


@tree.command(name="search", description="ابحث واختار من 5 نتائج")
@app_commands.describe(query="اسم الاغنية او الفنان")
async def cmd_search(interaction: discord.Interaction, query: str):
    await run_search(interaction, query.strip())


@tree.command(name="pause", description="ايقاف مؤقت")
async def cmd_pause(interaction: discord.Interaction):
    vc = await control_guard(interaction)
    if not vc:
        return
    if vc.is_playing():
        vc.pause()
    await interaction.response.send_message("⏸️ تم", ephemeral=True)
    await refresh_panel(interaction.guild)


@tree.command(name="resume", description="كمل التشغيل")
async def cmd_resume(interaction: discord.Interaction):
    vc = await control_guard(interaction)
    if not vc:
        return
    if vc.is_paused():
        vc.resume()
    await interaction.response.send_message("▶️ تم", ephemeral=True)
    await refresh_panel(interaction.guild)


@tree.command(name="skip", description="تخطي الاغنية")
async def cmd_skip(interaction: discord.Interaction):
    vc = await control_guard(interaction)
    if not vc:
        return
    get_state(interaction.guild.id).skipped = True
    vc.stop()
    await interaction.response.send_message("⏭️ تم", ephemeral=True)


@tree.command(name="stop", description="وقف ونظف الطابور واطلع")
async def cmd_stop(interaction: discord.Interaction):
    vc = await control_guard(interaction, need_track=False)
    if not vc:
        return
    stay = get_state(interaction.guild.id).stay247
    await interaction.response.send_message(
        "⏹️ وقفت وبقيت بالروم لأن 24/7 شغال. اطفيه اذا تريدني اطلع." if stay else "⏹️ تم", ephemeral=True)
    await stop_all(interaction.guild)


@tree.command(name="247", description="خلي البوت يبقى 24/7 بالروم (تفعيل يدوي)")
async def cmd_247(interaction: discord.Interaction):
    guild = interaction.guild
    st = get_state(guild.id)
    uv = interaction.user.voice
    vc = guild.voice_client
    if not uv or not uv.channel:
        return await interaction.response.send_message("ادخل روم صوتي اول.", ephemeral=True)
    if vc and vc.channel != uv.channel:
        return await interaction.response.send_message("البوت موجود بروم صوتي ثاني.", ephemeral=True)
    await interaction.response.defer(ephemeral=True)
    if st.stay247:
        await set_247(guild, False)
        return await interaction.followup.send(
            f"🕒 24/7 اطفى: يرجع يطلع تلقائياً بعد {IDLE_LEAVE_MIN} دقايق.", ephemeral=True)
    if not vc or not vc.is_connected():
        try:
            await connect_voice(guild, uv.channel)
        except Exception as e:
            print("voice connect error:", e)
            return await interaction.followup.send(
                "ما كدرت ادخل الروم الصوتي. تأكد من صلاحيتي Connect و Speak.", ephemeral=True)
    st.cmd_channel = interaction.channel
    await set_247(guild, True)
    await interaction.followup.send("🕒 24/7 شغال: ما اطلع الا اذا اطفيته او فصلتني.", ephemeral=True)


@tree.command(name="panel", description="ارسل لوحة التحكم من جديد بشات الروم الصوتي")
async def cmd_panel(interaction: discord.Interaction):
    vc = await control_guard(interaction)
    if not vc:
        return
    st = get_state(interaction.guild.id)
    st.cmd_channel = interaction.channel
    await interaction.response.send_message("📨 تم", ephemeral=True)
    await send_panel(interaction.guild)


@tree.command(name="queue", description="شوف الطابور")
async def cmd_queue(interaction: discord.Interaction):
    await interaction.response.send_message(embed=queue_embed(interaction.guild), ephemeral=True)


@tree.command(name="remove", description="احذف اغنية من الطابور برقمها")
@app_commands.describe(position="رقم الاغنية بالطابور")
async def cmd_remove(interaction: discord.Interaction, position: app_commands.Range[int, 1, 500]):
    vc = await control_guard(interaction, need_track=False)
    if not vc:
        return
    st = get_state(interaction.guild.id)
    if position > len(st.queue):
        return await interaction.response.send_message("الرقم مو موجود بالطابور.", ephemeral=True)
    item = st.queue.pop(position - 1)
    await interaction.response.send_message(f"🗑️ انحذفت: **{shorten(item_title(item), 60)}**", ephemeral=True)
    await refresh_panel(interaction.guild)


@tree.command(name="clear", description="امسح الطابور (الاغنية الحالية تكمل)")
async def cmd_clear(interaction: discord.Interaction):
    vc = await control_guard(interaction, need_track=False)
    if not vc:
        return
    get_state(interaction.guild.id).queue.clear()
    await interaction.response.send_message("🧹 تم", ephemeral=True)
    await refresh_panel(interaction.guild)


@tree.command(name="jump", description="اقفز لاغنية معينة بالطابور")
@app_commands.describe(position="رقم الاغنية بالطابور")
async def cmd_jump(interaction: discord.Interaction, position: app_commands.Range[int, 1, 500]):
    vc = await control_guard(interaction)
    if not vc:
        return
    st = get_state(interaction.guild.id)
    if position > len(st.queue):
        return await interaction.response.send_message("الرقم مو موجود بالطابور.", ephemeral=True)
    dropped, st.queue = st.queue[: position - 1], st.queue[position - 1:]
    if st.loop == "queue":
        st.queue.extend(dropped)         # مع تكرار الطابور ما تضيع الاغاني
    st.skipped = True
    vc.stop()
    await interaction.response.send_message(f"⤵️ قفزت للاغنية {position}", ephemeral=True)


@tree.command(name="shuffle", description="اخلط ترتيب الطابور")
async def cmd_shuffle(interaction: discord.Interaction):
    vc = await control_guard(interaction, need_track=False)
    if not vc:
        return
    random.shuffle(get_state(interaction.guild.id).queue)
    await interaction.response.send_message("🔀 تم", ephemeral=True)
    await refresh_panel(interaction.guild)


@tree.command(name="loop", description="تكرار: مطفي / الاغنية / الطابور")
@app_commands.describe(mode="نوع التكرار")
@app_commands.choices(mode=[
    app_commands.Choice(name="❌ مطفي", value="off"),
    app_commands.Choice(name="🔂 الاغنية", value="track"),
    app_commands.Choice(name="🔁 الطابور", value="queue"),
])
async def cmd_loop(interaction: discord.Interaction, mode: app_commands.Choice[str]):
    vc = await control_guard(interaction, need_track=False)
    if not vc:
        return
    get_state(interaction.guild.id).loop = mode.value
    await interaction.response.send_message(f"التكرار: {LOOP_LABELS[mode.value]}", ephemeral=True)
    await refresh_panel(interaction.guild)


@tree.command(name="autoplay", description="شغّل/اطفي التشغيل التلقائي لاغاني مشابهة (يوتيوب)")
async def cmd_autoplay(interaction: discord.Interaction):
    vc = await control_guard(interaction, need_track=False)
    if not vc:
        return
    st = get_state(interaction.guild.id)
    st.autoplay = not st.autoplay
    await interaction.response.send_message(f"♾️ التشغيل التلقائي: {'شغال' if st.autoplay else 'مطفي'}", ephemeral=True)
    await refresh_panel(interaction.guild)


@tree.command(name="volume", description="حدد مستوى الصوت (0 - 150)")
@app_commands.describe(level="من 0 الى 150")
async def cmd_volume(interaction: discord.Interaction, level: app_commands.Range[int, 0, 150]):
    vc = await control_guard(interaction, need_track=False)
    if not vc:
        return
    set_volume(interaction.guild, level / 100)
    await interaction.response.send_message(f"🔊 الصوت: {level}%", ephemeral=True)
    await refresh_panel(interaction.guild)


@tree.command(name="filter", description="فلتر الصوت: Bass Boost, Nightcore, Slowed, 8D ...")
@app_commands.describe(name="اختار الفلتر")
@app_commands.choices(name=[app_commands.Choice(name=f"{f['emoji']} {f['label']}", value=k) for k, f in FILTERS.items()])
async def cmd_filter(interaction: discord.Interaction, name: app_commands.Choice[str]):
    vc = await control_guard(interaction, need_track=False)
    if not vc:
        return
    await interaction.response.send_message(f"🎛️ الفلتر: {FILTERS[name.value]['label']}", ephemeral=True)
    await set_filter(interaction.guild, name.value)


@tree.command(name="history", description="آخر الاغاني اللي اشتغلت (وتعيدها)")
async def cmd_history(interaction: discord.Interaction):
    await show_history(interaction)


@tree.command(name="favorites", description="مفضلتك ❤️ (تنحفظ بزر ❤️ على اللوحة)")
async def cmd_favorites(interaction: discord.Interaction):
    favs = get_favs(interaction.user.id)
    if not favs:
        return await interaction.response.send_message(
            "مفضلتك فاضية. اضغط ❤️ على لوحة التحكم لما تشتغل اغنية تعجبك.", ephemeral=True)
    lines = [f"`{i}.` {shorten(f['title'], 70)}" for i, f in enumerate(favs[:20], 1)]
    if len(favs) > 20:
        lines.append(f"… و {len(favs) - 20} بعد")
    embed = discord.Embed(title=f"❤️ مفضلتك ({len(favs)})", description="\n".join(lines), color=0xE91E63)
    await interaction.response.send_message(embed=embed, view=FavoritesView(), ephemeral=True)


@tree.command(name="playlists", description="شوف بلاي ليستاتك المحفوظة وشغل وحدة")
async def cmd_playlists(interaction: discord.Interaction):
    await show_playlists(interaction)


@tree.command(name="saveplaylist", description="احفظ بلاي ليست/البوم باسم تختاره")
@app_commands.describe(name="الاسم", link="رابط بلاي ليست/البوم سبوتفاي او بلاي ليست يوتيوب")
async def cmd_saveplaylist(interaction: discord.Interaction, name: app_commands.Range[str, 1, 80], link: str):
    link = link.strip()
    if not is_collection_url(link):
        return await interaction.response.send_message(
            "لازم رابط بلاي ليست/البوم سبوتفاي او بلاي ليست يوتيوب.", ephemeral=True
        )
    result = add_playlist(interaction.user.id, name.strip(), link)
    text = {
        "ok": f"✅ انحفظت: **{name}**",
        "replaced": f"✅ استبدلت البلاي ليست اللي بنفس الاسم: **{name}**",
        "full": f"وصلت الحد الاعلى ({MAX_PLAYLISTS}). احذف وحدة بـ /deleteplaylist",
    }[result]
    await interaction.response.send_message(text, ephemeral=True)


@tree.command(name="deleteplaylist", description="احذف بلاي ليست من المحفوظات")
@app_commands.describe(name="اسم البلاي ليست")
async def cmd_deleteplaylist(interaction: discord.Interaction, name: str):
    if remove_playlist(interaction.user.id, name):
        await interaction.response.send_message(f"🗑️ انحذفت: **{name}**", ephemeral=True)
    else:
        await interaction.response.send_message("ما لكيت بلاي ليست بهالاسم.", ephemeral=True)


@cmd_deleteplaylist.autocomplete("name")
async def deleteplaylist_autocomplete(interaction: discord.Interaction, current: str):
    names = user_playlists(interaction.user.id).keys()
    return [
        app_commands.Choice(name=n[:100], value=n)
        for n in names
        if current.lower() in n.lower()
    ][:25]


# ================================================================ /diag (فحص الصوت)
DIAG_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


def diag_stream_sync() -> str:
    """يجرب يوتيوب + FFmpeg فعلياً (ثانيتين)."""
    try:
        info = extract(DIAG_URL)
    except Exception as e:
        return f"يوتيوب: ❌ `{short_error(e)}`"
    cmd = [FFMPEG_EXE, "-v", "error"]
    ua = info["headers"].get("User-Agent")
    if ua:
        cmd += ["-user_agent", ua]
    cmd += ["-i", info["stream"], "-t", "2", "-f", "s16le", "-ar", "48000", "-ac", "2", "pipe:1"]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=40)
    except Exception as e:
        return f"يوتيوب: ✅\nسحب الصوت بـ FFmpeg: ❌ `{short_error(e)}`"
    if len(r.stdout) > 10000:
        return "يوتيوب: ✅\nسحب الصوت بـ FFmpeg: ✅"
    err = short_error(r.stderr.decode("utf-8", "ignore") or f"exit code {r.returncode}")
    return f"يوتيوب: ✅\nسحب الصوت بـ FFmpeg: ❌ `{err}`"


def ffmpeg_version_sync() -> str:
    try:
        r = subprocess.run([FFMPEG_EXE, "-version"], capture_output=True, timeout=15)
        return "✅ " + r.stdout.decode("utf-8", "ignore").split(" Copyright")[0].replace("ffmpeg version ", "")[:40]
    except Exception as e:
        return f"❌ `{short_error(e)}`"


@tree.command(name="diag", description="فحص: ليش ما يطلع صوت؟")
async def cmd_diag(interaction: discord.Interaction):
    guild = interaction.guild
    await interaction.response.defer(ephemeral=True)
    loop = asyncio.get_running_loop()
    ok = lambda v: "✅" if v else "❌"
    lines = [
        f"discord.py: {pkg_version('discord.py')}",
        f"davey: {pkg_version('davey')} " + ("❌ لازم 0.1.7 (هذا يسبب صوت صامت)" if davey_broken() else "✅"),
        f"yt-dlp: {pkg_version('yt-dlp')}",
        f"opus: {ok(discord.opus.is_loaded())}",
        f"ffmpeg: {await loop.run_in_executor(None, ffmpeg_version_sync)}",
        f"deno: {ok(shutil.which('deno'))}",
    ]
    lines.append(await loop.run_in_executor(None, diag_stream_sync))

    uv = interaction.user.voice
    if not uv or not uv.channel:
        lines.append("ادخل روم صوتي وشغل `/diag` مرة ثانية حتى افحص الصوت.")
    else:
        perms = uv.channel.permissions_for(guild.me)
        lines.append(f"صلاحية Connect: {ok(perms.connect)} · Speak: {ok(perms.speak)}")
        try:
            vc = await connect_voice(guild, uv.channel)
            me = guild.me.voice
            if me:
                lines.append(f"البوت مو مكتوم من السيرفر: {ok(not (me.mute or me.suppress))}")
            if vc.is_playing() or vc.is_paused():
                lines.append("اكو اغنية شغالة، وقفها وعيد الفحص حتى اجرب النغمة.")
            else:
                tone = discord.FFmpegPCMAudio("sine=frequency=600:duration=4", executable=FFMPEG_EXE,
                                              before_options="-f lavfi")

                def done(err):
                    if err:
                        print("tone error:", err)
                    asyncio.run_coroutine_threadsafe(play_next(guild), bot.loop)

                vc.play(discord.PCMVolumeTransformer(tone, volume=0.5), after=done)
                lines.append("🔔 دا اشغل نغمة 4 ثواني بالروم. **سمعتها؟**")
        except Exception as e:
            lines.append(f"الصوت: ❌ `{short_error(repr(e))}`")
    await interaction.followup.send("🩺 **نتيجة الفحص**\n" + "\n".join(lines), ephemeral=True)


# ================================================================ /command (help)
HELP = {
    "ar": {
        "title": "📖 اوامر البوت — العربية",
        "color": 0x1DB954,
        "sections": [
            ("🎵 التشغيل", [
                ("`/play`", "رابط سبوتفاي (اغنية/البوم/بلاي ليست) او يوتيوب (فيديو/بلاي ليست) او اسم اغنية. فاضي = بلاي ليستاتك."),
                ("`/search`", "ابحث واختار من 5 نتائج."),
                ("`/pause` `/resume`", "ايقاف مؤقت / كمل."),
                ("`/skip`", "تخطي الاغنية."),
                ("`/stop`", "ايقاف ومسح الطابور وطلوع البوت."),
                ("`/panel`", "ارسل لوحة التحكم من جديد."),
                ("`/247`", "يبقى البوت 24/7 بالروم (يدوي). ما يطلع الا اذا اطفيته او فصلته."),
            ]),
            ("📜 الطابور", [
                ("`/queue`", "شوف الطابور."),
                ("`/remove` `/jump`", "احذف اغنية / اقفز لاغنية برقمها."),
                ("`/clear` `/shuffle`", "امسح الطابور / اخلطه."),
                ("`/loop`", "تكرار: مطفي / الاغنية / الطابور."),
                ("`/autoplay`", "يكمل بأغاني مشابهة اذا خلص الطابور (يوتيوب)."),
                ("`/history`", "آخر ما اشتغل وتعيده."),
            ]),
            ("🎛️ الصوت والفلاتر", [
                ("`/volume`", "مستوى الصوت 0 - 150."),
                ("`/filter`", "Bass Boost · Treble · Nightcore · Slowed · Vaporwave · ×0.75 · ×1.25 · 8D · Reverb · Widen · Muffled · Telephone · Karaoke · Normalizer · Tremolo · Vibrato"),
            ]),
            ("❤️ المفضلة والبلاي ليستات", [
                ("`/favorites`", "مفضلتك (تنحفظ بزر ❤️)."),
                ("`/playlists`", "اختار بلاي ليست محفوظة وشغلها."),
                ("`/saveplaylist` `/deleteplaylist`", "احفظ / احذف بلاي ليست."),
                ("💾", "زر الحفظ يطلع بعد تشغيل بلاي ليست (اختياري)."),
            ]),
            ("🖲️ ازرار اللوحة (بشات الروم الصوتي)", [
                ("الصف 1", "⏯️ ايقاف/كمل · ⏭️ تخطي · ⏹️ ايقاف وطلوع · 🔉🔊 الصوت"),
                ("الصف 2", "🔁 تكرار · 🔀 خلط · ❤️ مفضلة · 📜 الطابور · 🕘 السجل"),
                ("الصف 3", "🔎 بحث · 📂 قوائمي · ♾️ تلقائي · 🧹 مسح · 🕒 24/7"),
                ("الصف 4", "🎛️ قائمة الفلاتر"),
            ]),
            ("ℹ️ ملاحظات", [
                ("•", "ادخل روم صوتي حتى تشغل، والتحكم للي بنفس الروم."),
                ("•", "يطلع تلقائياً بعد 5 دقايق من انتهاء الطابور، او دقيقة اذا بقى وحده (الا اذا 24/7 شغال)."),
                ("•", "البلاي ليستات والمفضلة خاصة بكل شخص."),
                ("•", "اذا ما طلع صوت: `/diag`."),
            ]),
        ],
    },
    "en": {
        "title": "📖 Bot Commands — English",
        "color": 0x5865F2,
        "sections": [
            ("🎵 Playback", [
                ("`/play`", "Spotify link (track/album/playlist), YouTube link (video/playlist) or a song name. Empty = your playlists."),
                ("`/search`", "Search and pick from 5 results."),
                ("`/pause` `/resume`", "Pause / resume."),
                ("`/skip`", "Skip the song."),
                ("`/stop`", "Stop, clear the queue and leave."),
                ("`/panel`", "Re-send the control panel."),
                ("`/247`", "Keep the bot in the room 24/7 (manual). It leaves only if you turn it off or disconnect it."),
            ]),
            ("📜 Queue", [
                ("`/queue`", "Show the queue."),
                ("`/remove` `/jump`", "Remove a song / jump to a song by number."),
                ("`/clear` `/shuffle`", "Clear / shuffle the queue."),
                ("`/loop`", "Loop: off / track / queue."),
                ("`/autoplay`", "Keep playing similar songs when the queue ends (YouTube)."),
                ("`/history`", "Recently played, replay any."),
            ]),
            ("🎛️ Sound & filters", [
                ("`/volume`", "Volume 0 - 150."),
                ("`/filter`", "Bass Boost · Treble · Nightcore · Slowed · Vaporwave · ×0.75 · ×1.25 · 8D · Reverb · Widen · Muffled · Telephone · Karaoke · Normalizer · Tremolo · Vibrato"),
            ]),
            ("❤️ Favorites & playlists", [
                ("`/favorites`", "Your favorites (saved with the ❤️ button)."),
                ("`/playlists`", "Pick a saved playlist and play it."),
                ("`/saveplaylist` `/deleteplaylist`", "Save / delete a playlist."),
                ("💾", "Save button shown after playing a playlist (optional)."),
            ]),
            ("🖲️ Panel buttons (in the voice channel chat)", [
                ("Row 1", "⏯️ pause/resume · ⏭️ skip · ⏹️ stop & leave · 🔉🔊 volume"),
                ("Row 2", "🔁 loop · 🔀 shuffle · ❤️ favorite · 📜 queue · 🕘 history"),
                ("Row 3", "🔎 search · 📂 my lists · ♾️ autoplay · 🧹 clear · 🕒 24/7"),
                ("Row 4", "🎛️ filters menu"),
            ]),
            ("ℹ️ Notes", [
                ("•", "Join a voice channel to play; only people in it can control the bot."),
                ("•", "Leaves automatically 5 min after the queue ends, or 1 min when left alone (unless 24/7 is on)."),
                ("•", "Playlists and favorites are private to each person."),
                ("•", "No sound? Run `/diag`."),
            ]),
        ],
    },
}


def build_help_embed(lang: str) -> discord.Embed:
    data = HELP[lang]
    embed = discord.Embed(title=data["title"], color=data["color"])
    for name, rows in data["sections"]:
        embed.add_field(
            name=name,
            value="\n".join(f"{label} — {text}" if label != "•" else f"• {text}" for label, text in rows),
            inline=False,
        )
    return embed


@tree.command(name="command", description="كل الاوامر وشنو تسوي | All commands and what they do")
async def cmd_help(interaction: discord.Interaction):
    await interaction.response.send_message(
        embeds=[build_help_embed("ar"), build_help_embed("en")], ephemeral=True
    )


# ================================================================ events
@bot.event
async def on_voice_state_update(member: discord.Member, before, after):
    guild = member.guild
    if bot.user and member.id == bot.user.id:
        st = states.get(guild.id)
        if after.channel is None:               # انطرد او انفصل (يدوي) => يطفي 24/7
            if st:
                if st.stay247:
                    st.stay247 = False
                    forget_247(guild.id)
                st.reset()
                await delete_panel(guild)
        elif st and st.stay247 and before.channel != after.channel:
            remember_247(guild.id, after.channel.id)     # انتقل لروم ثاني
        return
    vc = guild.voice_client
    if not vc or (before.channel != vc.channel and after.channel != vc.channel):
        return
    st = get_state(guild.id)
    if alone_check(vc, st):
        schedule_leave(guild, "alone_task", ALONE_LEAVE_SEC, alone_check, ALONE_MSG)
    else:
        cancel_task(st, "alone_task")


_synced = False
_restored = False


@bot.event
async def on_ready():
    global _synced, _restored
    if not _synced:
        await tree.sync()
        _synced = True
    if not _restored:
        _restored = True
        await restore_247()
    print(f"Logged in as {bot.user}")


if __name__ == "__main__":
    bot.run(TOKEN)
