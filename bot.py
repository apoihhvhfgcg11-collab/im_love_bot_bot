import os
import re
import time
import hashlib
import threading
import requests
import unicodedata
from datetime import datetime, timezone, timedelta
from urllib.parse import quote
from flask import Flask, request, jsonify

app = Flask(__name__)

# --------------------------------
# ENVIRONMENT VARIABLES
# --------------------------------

BOT_TOKEN = os.environ["BOT_TOKEN"]
CHANNEL_1_ID = int(os.environ["CHANNEL_1_ID"])

DESTINATION_IDS = [
    int(os.environ["CHANNEL_2_ID"]),
    -1005992385437,
    -1005758952635
]

SOURCE_MOVIE_CHANNEL_ID = int(
    os.environ.get("SOURCE_MOVIE_CHANNEL_ID", "-1006026282209")
)

SOURCE_MOVIE_CHANNEL_2_ID = int(
    os.environ.get("SOURCE_MOVIE_CHANNEL_2_ID", "0")
)

SOURCE_MOVIE_CHANNEL_IDS = [SOURCE_MOVIE_CHANNEL_ID]

if SOURCE_MOVIE_CHANNEL_2_ID:
    SOURCE_MOVIE_CHANNEL_IDS.append(SOURCE_MOVIE_CHANNEL_2_ID)

MOVIE_CHANNEL_ID = int(os.environ["MOVIE_CHANNEL_ID"])
POSTER_CHANNEL_ID = int(os.environ["POSTER_CHANNEL_ID"])
ADMIN_ID = int(os.environ["ADMIN_ID"])

DEFAULT_SUPABASE_URL = "https://quxujoevwmnifmzxulbt.supabase.co"
raw_supabase_url = os.environ.get("SUPABASE_URL", "").strip().rstrip("/")

if raw_supabase_url.startswith("https://") and raw_supabase_url.endswith(".supabase.co"):
    SUPABASE_URL = raw_supabase_url
else:
    print("WARNING: Invalid SUPABASE_URL. Using default:", DEFAULT_SUPABASE_URL)
    SUPABASE_URL = DEFAULT_SUPABASE_URL

SUPABASE_KEY = os.environ["SUPABASE_SERVICE_ROLE_KEY"].strip()

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Content-Type": "application/json"
}

if not SUPABASE_KEY.startswith("sb_secret_"):
    HEADERS["Authorization"] = f"Bearer {SUPABASE_KEY}"

BOT_USERNAME = os.environ.get(
    "BOT_USERNAME", "im_love_bot_bot"
).replace("@", "").strip()

CHANNEL_INVITE_LINK = "https://t.me/+EB30IZBLq6BiYWVl"

API = f"https://api.telegram.org/bot{BOT_TOKEN}"
WEBHOOK_SECRET = hashlib.sha256(BOT_TOKEN.encode()).hexdigest()
AUTO_DELETE_SECONDS = 300

# --------------------------------
# HTTP CONNECTION REUSE
# --------------------------------

HTTP = requests.Session()

# --------------------------------
# PHOTO BROADCAST STATE
# --------------------------------

BROADCAST_STATE = {
    "step": None,
    "photo_file_id": None,
    "caption": ""
}

BROADCAST_LOCK = threading.Lock()

print("Bot starting...")
print("Source Movie Channel ID:", SOURCE_MOVIE_CHANNEL_ID)
print("Second Source Movie Channel ID:", SOURCE_MOVIE_CHANNEL_2_ID)
print("All Source Movie Channel IDs:", SOURCE_MOVIE_CHANNEL_IDS)
print("Join Request Channel ID:", MOVIE_CHANNEL_ID)
print("Poster Channel ID:", POSTER_CHANNEL_ID)
print("Supabase URL:", SUPABASE_URL)
print("ALL DESTINATION CHANNELS:", DESTINATION_IDS)


# --------------------------------
# TELEGRAM API
# --------------------------------

def telegram(method, payload):
    try:
        response = HTTP.post(
            f"{API}/{method}",
            json=payload,
            timeout=(5, 25)
        )

        try:
            result = response.json()
        except Exception:
            result = {"ok": False, "description": response.text}

        print(
            "TELEGRAM API:",
            method,
            "STATUS:",
            response.status_code,
            "RESULT:",
            result
        )

        return result

    except Exception as error:
        print("TELEGRAM REQUEST ERROR:", method, str(error))
        return {"ok": False, "description": str(error)}


def send_admin(text):
    return telegram("sendMessage", {
        "chat_id": ADMIN_ID,
        "text": text
    })


# --------------------------------
# AUTO DELETE
# --------------------------------

def delete_telegram_message(chat_id, message_id):
    if not chat_id or not message_id:
        return

    try:
        result = telegram("deleteMessage", {
            "chat_id": chat_id,
            "message_id": message_id
        })

        print("AUTO DELETE RESULT:", chat_id, message_id, result)

    except Exception as error:
        print("AUTO DELETE ERROR:", error)


def schedule_delete(chat_id, message_id):
    if not chat_id or not message_id:
        return

    timer = threading.Timer(
        AUTO_DELETE_SECONDS,
        delete_telegram_message,
        args=(chat_id, message_id)
    )

    timer.daemon = True
    timer.start()


def schedule_delete_result(result, chat_id):
    if result and result.get("ok"):
        message_id = result.get("result", {}).get("message_id")

        if message_id:
            schedule_delete(chat_id, message_id)


# --------------------------------
# EXPIRED JOIN MESSAGE CLEANUP
# --------------------------------

def cleanup_expired_join_messages():
    try:
        cutoff = (
            datetime.now(timezone.utc)
            - timedelta(seconds=AUTO_DELETE_SECONDS)
        ).isoformat()

        response = HTTP.get(
            f"{SUPABASE_URL}/rest/v1/pending_downloads",
            headers=HEADERS,
            params={
                "select": "user_id,join_chat_id,join_message_id,created_at",
                "created_at": f"lt.{cutoff}",
                "join_message_id": "not.is.null"
            },
            timeout=(5, 15)
        )

        if response.status_code != 200:
            print(
                "EXPIRED JOIN MESSAGE LOOKUP ERROR:",
                response.status_code,
                response.text
            )
            return

        for row in response.json():
            chat_id = row.get("join_chat_id")
            message_id = row.get("join_message_id")
            user_id = row.get("user_id")

            if chat_id and message_id:
                delete_telegram_message(chat_id, message_id)

                HTTP.delete(
                    f"{SUPABASE_URL}/rest/v1/pending_downloads",
                    headers=HEADERS,
                    params={"user_id": f"eq.{user_id}"},
                    timeout=(5, 15)
                )

    except Exception as error:
        print("EXPIRED JOIN CLEANUP ERROR:", error)


# --------------------------------
# BACKGROUND JOIN MESSAGE CLEANUP
# --------------------------------

def background_cleanup_worker():
    while True:
        try:
            cleanup_expired_join_messages()

        except Exception as error:
            print("BACKGROUND CLEANUP ERROR:", repr(error))

        time.sleep(60)


def start_cleanup_worker():
    worker = threading.Thread(
        target=background_cleanup_worker,
        daemon=True
    )

    worker.start()
    print("BACKGROUND CLEANUP WORKER STARTED")


# --------------------------------
# KANNADA / ENGLISH TRANSLITERATION
# --------------------------------

VOWELS = {
    "à²…": "a", "à²†": "aa", "à²‡": "i", "à²ˆ": "ii",
    "à²‰": "u", "à²Š": "uu", "à²‹": "ru", "à²Ž": "e",
    "à²": "ee", "à²": "ai", "à²’": "o", "à²“": "oo",
    "à²”": "au"
}

CONSONANTS = {
    "à²•": "k", "à²–": "kh", "à²—": "g", "à²˜": "gh",
    "à²™": "ng", "à²š": "ch", "à²›": "chh", "à²œ": "j",
    "à²": "jh", "à²ž": "ny", "à²Ÿ": "t", "à² ": "th",
    "à²¡": "d", "à²¢": "dh", "à²£": "n", "à²¤": "t",
    "à²¥": "th", "à²¦": "d", "à²§": "dh", "à²¨": "n",
    "à²ª": "p", "à²«": "ph", "à²¬": "b", "à²­": "bh",
    "à²®": "m", "à²¯": "y", "à²°": "r", "à²²": "l",
    "à²µ": "v", "à²¶": "sh", "à²·": "sh", "à²¸": "s",
    "à²¹": "h", "à²³": "l"
}

SIGNS = {
    "à²¾": "aa", "à²¿": "i", "à³€": "ii",
    "à³": "u", "à³‚": "uu", "à³ƒ": "ru",
    "à³†": "e", "à³‡": "ee", "à³ˆ": "ai",
    "à³Š": "o", "à³‹": "oo", "à³Œ": "au"
}


def clean_name(name):
    name = unicodedata.normalize("NFKC", str(name or "")).strip()
    name = name.split("\n", 1)[0].strip()

    name = re.sub(
        r"@[A-Za-z0-9_]{2,}",
        " ",
        name
    )

    name = re.sub(
        r"\.(mkv|mp4|avi|mov|wmv|webm|m4v)$",
        "",
        name,
        flags=re.IGNORECASE
    )

    cleaned = []

    for ch in name:
        category = unicodedata.category(ch)

        if category.startswith(("L", "N", "M")):
            cleaned.append(ch)
        else:
            cleaned.append(" ")

    return re.sub(r"\s+", " ", "".join(cleaned)).strip()


def transliterate(text):
    result = []
    i = 0

    while i < len(text):
        ch = text[i]

        if ch in VOWELS:
            result.append(VOWELS[ch])

        elif ch in CONSONANTS:
            value = CONSONANTS[ch]

            if i + 1 < len(text) and text[i + 1] == "à³":
                result.append(value)
                i += 1

            elif i + 1 < len(text) and text[i + 1] in SIGNS:
                result.append(value + SIGNS[text[i + 1]])
                i += 1

            else:
                result.append(value + "a")

        elif ch == "à²‚":
            result.append("n")

        elif ch == "à²ƒ":
            result.append("h")

        else:
            result.append(ch)

        i += 1

    return "".join(result)


# --------------------------------
# REMOVE FILE DETAILS / NOISE
# --------------------------------

def remove_movie_details(name):
    name = unicodedata.normalize("NFKC", str(name or "")).strip()
    name = name.split("\n", 1)[0].strip()

    name = re.sub(
        r"@[A-Za-z0-9_]{2,}",
        " ",
        name
    )

    name = re.sub(
        r"\.(mkv|mp4|avi|mov|wmv|webm|m4v)$",
        " ",
        name,
        flags=re.IGNORECASE
    )

    name = re.sub(
        r"(?i)\b[a-z0-9_.]+\s+file\s+group\b",
        " ",
        name
    )

    name = re.sub(
        r"[\(\[]\s*(?:19|20)\d{2}\s*[\)\]]",
        " ",
        name
    )

    name = re.sub(
        r"\b\d+(?:\.\d+)?\s*(?:kb|mb|gb|tb)\b",
        " ",
        name,
        flags=re.IGNORECASE
    )

    name = re.sub(
        r"\b(?:"
        r"360p|480p|540p|720p|1080p|1440p|2160p|4k|8k|"
        r"hdrip|brrip|bdrip|webrip|web\s*dl|bluray|"
        r"hdtv|dvdrip|hdr|hevc|x264|x265|h264|h265|"
        r"aac|ddp|dts|proper|repack|uncut|"
        r"predvd|pre\s*dvd|dvd|"
        r"amzn|nf|sunxt|zee5|hotstar|"
        r"kannada|english|hindi|tamil|telugu|malayalam|"
        r"à²•à²¨à³à²¨à²¡|à²‡à²‚à²—à³à²²à²¿à²·à³|à²¹à²¿à²‚à²¦à²¿|à²¤à²®à²¿à²³à³|à²¤à³†à²²à³à²—à³|à²®à²²à²¯à²¾à²³à²‚|"
        r"kr|filmy|kan|hq|hd|fullhd|"
        r"original|sample|movie|movies"
        r")\b",
        " ",
        name,
        flags=re.IGNORECASE
    )

    name = re.sub(r"\b(?:19|20)\d{2}\b", " ", name)

    cleaned = []

    for ch in name:
        category = unicodedata.category(ch)

        if category.startswith(("L", "N", "M")):
            cleaned.append(ch)
        else:
            cleaned.append(" ")

    name = re.sub(r"\s+", " ", "".join(cleaned)).strip()
    name = re.sub(r"\s+v$", "", name, flags=re.IGNORECASE).strip()

    return name


# --------------------------------
# CANONICAL MOVIE TITLE
# --------------------------------

def movie_title_key(name):
    name = remove_movie_details(name).casefold()
    name = transliterate(name)

    name = re.sub(r"\bchapter\b", "adhyaya", name)

    name = re.sub(r"oo", "u", name)
    name = re.sub(r"aa", "a", name)
    name = re.sub(r"ii", "i", name)
    name = re.sub(r"ee", "e", name)
    name = re.sub(r"uu", "u", name)

    name = re.sub(r"chh", "ch", name)
    name = re.sub(r"kh", "k", name)
    name = re.sub(r"gh", "g", name)
    name = re.sub(r"jh", "j", name)
    name = re.sub(r"th", "t", name)
    name = re.sub(r"dh", "d", name)
    name = re.sub(r"ph", "f", name)
    name = re.sub(r"bh", "b", name)

    name = name.replace("v", "w")

    name = re.sub(r"[^a-z0-9]+", " ", name)

    words = []

    for word in name.split():
        word = re.sub(r"([aeiou])\1+", r"\1", word)
        words.append(word)

    return " ".join(words).strip()


# --------------------------------
# MOVIE NAME MATCHING
# --------------------------------

def movie_names_match(name1, name2):
    a = movie_title_key(name1)
    b = movie_title_key(name2)

    if not a or not b:
        return False

    if a == b:
        return True

    has_kannada = (
        re.search(r"[\u0C80-\u0CFF]", str(name1 or "")) or
        re.search(r"[\u0C80-\u0CFF]", str(name2 or ""))
    )

    if has_kannada:
        if a.replace("k", "c") == b.replace("k", "c"):
            return True

    compact_a = re.sub(r"[^a-z0-9]", "", a)
    compact_b = re.sub(r"[^a-z0-9]", "", b)

    if compact_a and compact_a == compact_b:
        return True

    sorted_a = " ".join(sorted(a.split()))
    sorted_b = " ".join(sorted(b.split()))

    if sorted_a == sorted_b:
        return True

    return False


def names_match(typed_name, file_name):
    return movie_names_match(typed_name, file_name)


# --------------------------------
# POSTER TITLE EXTRACTOR
# --------------------------------

def extract_poster_title(caption):
    caption = str(caption or "").strip()
    lines = [line.strip() for line in caption.splitlines() if line.strip()]

    title_match = re.search(
        r"(?im)^[ \t]*(?:ðŸŽ¬[ \t]*)?Title[ \t]*[:ï¼š\-][ \t]*(.+?)[ \t]*$",
        caption
    )

    if title_match:
        title = title_match.group(1).strip()
        title = title.lstrip("-â€“â€” \u00a0").strip()

        if title and not re.match(
            r"(?i)^(?:year|quality|language|size|file\s*size|channel\s*link)\b",
            title
        ):
            print("POSTER TITLE EXTRACTED:", title)
            return clean_name(title)

    for line in lines:
        line = re.sub(r"^[ \t]*ðŸŽ¬[ \t]*", "", line).strip()

        if re.match(
            r"(?i)^[ \t]*Title[ \t]*[:ï¼š\-][ \t]*$",
            line
        ):
            continue

        if re.match(
            r"(?i)^(?:year|quality|language|size|file\s*size|channel\s*link)\b",
            line
        ):
            continue

        if re.match(r"^(?:19|20)\d{2}$", line):
            continue

        title = clean_name(line)

        if title:
            print("POSTER TITLE FALLBACK:", title)
            return title

    print("POSTER TITLE NOT FOUND")
    return ""


# --------------------------------
# USER DATABASE
# --------------------------------

def register_user(user_id):
    try:
        response = HTTP.post(
            f"{SUPABASE_URL}/rest/v1/bot_users",
            headers={
                **HEADERS,
                "Prefer": "resolution=ignore-duplicates,return=minimal"
            },
            params={"on_conflict": "user_id"},
            json={"user_id": int(user_id)},
            timeout=(5, 15)
        )

        print("USER REGISTER:", user_id, response.status_code, response.text)
        return response.status_code in (200, 201, 204)

    except Exception as error:
        print("USER REGISTER ERROR:", error)
        return False


def get_all_users():
    users = []
    offset = 0
    page_size = 1000

    try:
        while True:
            response = HTTP.get(
                f"{SUPABASE_URL}/rest/v1/bot_users",
                headers=HEADERS,
                params={
                    "select": "user_id",
                    "limit": str(page_size),
                    "offset": str(offset),
                    "order": "user_id.asc"
                },
                timeout=(5, 20)
            )

            if response.status_code != 200:
                print("GET USERS ERROR:", response.status_code, response.text)
                return None

            rows = response.json()

            users.extend([
                row["user_id"] for row in rows if row.get("user_id")
            ])

            if len(rows) < page_size:
                break

            offset += page_size

        return users

    except Exception as error:
        print("GET USERS ERROR:", error)
        return None


# --------------------------------
# PHOTO BROADCAST FUNCTIONS
# --------------------------------

def start_photo_broadcast():
    with BROADCAST_LOCK:
        BROADCAST_STATE["step"] = "photo"
        BROADCAST_STATE["photo_file_id"] = None
        BROADCAST_STATE["caption"] = ""

    send_admin(
        "ðŸ“¢ PHOTO BROADCAST\n\n"
        "à²®à³Šà²¦à²²à³ Photo à²œà³Šà²¤à³†à²—à³† Caption à²•à²³à³à²¹à²¿à²¸à²¿.\n\n"
        "âŒ Cancel à²®à²¾à²¡à²²à³ /cancel à²•à²³à³à²¹à²¿à²¸à²¿."
    )


def save_broadcast_message(user_id, message_id, invite_link):
    try:
        response = HTTP.patch(
            f"{SUPABASE_URL}/rest/v1/bot_users",
            headers=HEADERS,
            params={"user_id": f"eq.{user_id}"},
            json={
                "broadcast_message_id": int(message_id),
                "broadcast_chat_id": int(user_id),
                "broadcast_invite_link": invite_link
            },
            timeout=(5, 15)
        )

        print(
            "BROADCAST MESSAGE SAVED:",
            user_id,
            response.status_code,
            response.text
        )

        return response.status_code in (200, 204)

    except Exception as error:
        print("BROADCAST SAVE ERROR:", repr(error))
        return False


def clear_broadcast_message(user_id):
    try:
        response = HTTP.patch(
            f"{SUPABASE_URL}/rest/v1/bot_users",
            headers=HEADERS,
            params={"user_id": f"eq.{user_id}"},
            json={
                "broadcast_message_id": None,
                "broadcast_chat_id": None,
                "broadcast_invite_link": None
            },
            timeout=(5, 15)
        )

        print(
            "BROADCAST TRACKING CLEARED:",
            user_id,
            response.status_code
        )

        return response.status_code in (200, 204)

    except Exception as error:
        print("BROADCAST CLEAR ERROR:", repr(error))
        return False


def send_photo_broadcast(button_text, invite_link):
    with BROADCAST_LOCK:
        photo_file_id = BROADCAST_STATE.get("photo_file_id")
        caption = BROADCAST_STATE.get("caption", "")

    if not photo_file_id:
        send_admin("âŒ Broadcast Photo à²¸à²¿à²—à²²à²¿à²²à³à²².")
        return

    users = get_all_users()

    if users is None:
        send_admin("âŒ Users Database à²“à²¦à²²à³ à²†à²—à²²à²¿à²²à³à²².")
        return

    if not users:
        send_admin("à²¯à²¾à²µà³à²¦à³‡ Users à²‡à²²à³à²².")
        return

    send_admin(
        "ðŸ“¢ PHOTO BROADCAST à²ªà³à²°à²¾à²°à²‚à²­à²µà²¾à²—à²¿à²¦à³†.\n\n"
        f"ðŸ‘¥ à²’à²Ÿà³à²Ÿà³ Users: {len(users)}"
    )

    success = 0
    failed = 0
    tracking_failed = 0

    for target_id in users:
        payload = {
            "chat_id": target_id,
            "photo": photo_file_id,
            "reply_markup": {
                "inline_keyboard": [[
                    {
                        "text": button_text,
                        "url": invite_link
                    }
                ]]
            }
        }

        if caption:
            payload["caption"] = caption

        result = telegram("sendPhoto", payload)

        if result.get("ok"):
            success += 1

            message_id = result.get(
                "result", {}
            ).get("message_id")

            if message_id:
                if not save_broadcast_message(
                    target_id,
                    message_id,
                    invite_link
                ):
                    tracking_failed += 1
            else:
                tracking_failed += 1

        else:
            failed += 1
            print("PHOTO BROADCAST FAILED:", target_id, result)

        time.sleep(0.05)

    with BROADCAST_LOCK:
        BROADCAST_STATE["step"] = None
        BROADCAST_STATE["photo_file_id"] = None
        BROADCAST_STATE["caption"] = ""

    send_admin(
        "âœ… PHOTO BROADCAST COMPLETED\n\n"
        f"ðŸ‘¥ à²’à²Ÿà³à²Ÿà³ Users: {len(users)}\n"
        f"âœ… Photo à²¹à³‹à²¦à²µà²°à³: {success}\n"
        f"âŒ à²µà²¿à²«à²²à²µà²¾à²¦à²µà²°à³: {failed}\n"
        f"âš ï¸ Tracking à²µà²¿à²«à²²: {tracking_failed}"
    )


def handle_broadcast_admin_message(message):
    user_id = message.get("from", {}).get("id")
    chat_type = message.get("chat", {}).get("type")

    if user_id != ADMIN_ID or chat_type != "private":
        return False

    text = message.get("text", "").strip()

    with BROADCAST_LOCK:
        step = BROADCAST_STATE.get("step")

    if not step:
        return False

    if text == "/cancel":
        with BROADCAST_LOCK:
            BROADCAST_STATE["step"] = None
            BROADCAST_STATE["photo_file_id"] = None
            BROADCAST_STATE["caption"] = ""

        send_admin("âŒ Photo Broadcast Cancel à²®à²¾à²¡à²²à²¾à²—à²¿à²¦à³†.")
        return True

    if text.startswith("/"):
        send_admin(
            "âš ï¸ Broadcast à²ªà³à²°à²•à³à²°à²¿à²¯à³† à²¨à²¡à³†à²¯à³à²¤à³à²¤à²¿à²¦à³†.\n"
            "/cancel à²•à²³à³à²¹à²¿à²¸à²¿ à²°à²¦à³à²¦à³à²ªà²¡à²¿à²¸à²¬à²¹à³à²¦à³."
        )
        return True

    if step == "photo":
        photos = message.get("photo", [])

        if not photos:
            send_admin("âŒ à²¦à²¯à²µà²¿à²Ÿà³à²Ÿà³ Photo à²œà³Šà²¤à³†à²—à³† Caption à²•à²³à³à²¹à²¿à²¸à²¿.")
            return True

        with BROADCAST_LOCK:
            BROADCAST_STATE["photo_file_id"] = photos[-1]["file_id"]
            BROADCAST_STATE["caption"] = message.get("caption", "").strip()
            BROADCAST_STATE["step"] = "button"

        send_admin(
            "âœ… Photo à²¸à³à²µà³€à²•à²°à²¿à²¸à²²à²¾à²—à²¿à²¦à³†.\n\n"
            "à²ˆà²— Button Name à²®à²¤à³à²¤à³ Request-to-Join Invite Link à²•à²³à³à²¹à²¿à²¸à²¿.\n\n"
            "Format:\n"
            "Button Name | https://t.me/+XXXXXXXX\n\n"
            "à²‰à²¦à²¾à²¹à²°à²£à³†:\n"
            "ðŸ’Ž REQUEST JOIN | https://t.me/+XXXXXXXX"
        )

        return True

    if step == "button":
        if "|" not in text:
            send_admin(
                "âŒ à²¤à²ªà³à²ªà²¾à²¦ Format.\n\n"
                "Button Name | https://t.me/+XXXXXXXX"
            )
            return True

        button_text, invite_link = [
            item.strip() for item in text.split("|", 1)
        ]

        if not button_text or len(button_text) > 64:
            send_admin("âŒ Button Name à²–à²¾à²²à²¿ à²‡à²°à²¬à²¾à²°à²¦à³ à²…à²¥à²µà²¾ 64 à²…à²•à³à²·à²° à²®à³€à²°à²¬à²¾à²°à²¦à³.")
            return True

        if not invite_link.startswith("https://t.me/"):
            send_admin("âŒ à²¸à²°à²¿à²¯à²¾à²¦ Telegram Invite Link à²•à²³à³à²¹à²¿à²¸à²¿.")
            return True

        send_photo_broadcast(button_text, invite_link)
        return True

    return False


def handle_broadcast_join_request(join_request):
    user = join_request.get("from", {})
    user_id = user.get("id")

    invite_data = join_request.get("invite_link") or {}
    received_invite_link = invite_data.get("invite_link")

    if not user_id or not received_invite_link:
        print("BROADCAST JOIN REQUEST: USER OR INVITE LINK MISSING")
        return

    try:
        response = HTTP.get(
            f"{SUPABASE_URL}/rest/v1/bot_users",
            headers=HEADERS,
            params={
                "select": (
                    "user_id,broadcast_message_id,"
                    "broadcast_chat_id,broadcast_invite_link"
                ),
                "user_id": f"eq.{user_id}",
                "limit": "1"
            },
            timeout=(5, 15)
        )

        if response.status_code != 200:
            print(
                "BROADCAST JOIN LOOKUP ERROR:",
                response.status_code,
                response.text
            )
            return

        rows = response.json()

        if not rows:
            print("BROADCAST JOIN: USER NOT FOUND:", user_id)
            return

        row = rows[0]

        saved_link = row.get("broadcast_invite_link")
        message_id = row.get("broadcast_message_id")
        chat_id = row.get("broadcast_chat_id")

        if not saved_link or saved_link != received_invite_link:
            print("BROADCAST JOIN: INVITE LINK DOES NOT MATCH:", user_id)
            return

        if not message_id or not chat_id:
            print("BROADCAST JOIN: MESSAGE TRACKING MISSING:", user_id)
            return

        delete_telegram_message(chat_id, message_id)
        clear_broadcast_message(user_id)

        print(
            "BROADCAST PHOTO DELETED AFTER REAL JOIN REQUEST:",
            user_id,
            message_id
        )

    except Exception as error:
        print("BROADCAST JOIN HANDLER ERROR:", repr(error))


# --------------------------------
# ADMIN COMMANDS
# --------------------------------

def handle_admin_command(message):
    user_id = message.get("from", {}).get("id")
    text = message.get("text", "").strip()
    command = text.split()[0].split("@")[0] if text else ""

    if user_id != ADMIN_ID or not text:
        return False

    if command == "/users":
        users = get_all_users()

        if users is None:
            send_admin("âŒ Users Database à²“à²¦à²²à³ à²†à²—à²²à²¿à²²à³à²².")
        else:
            send_admin(
                "ðŸ‘¥ BOT USERS REPORT\n\n"
                f"à²’à²Ÿà³à²Ÿà³ à²¬à²³à²•à³†à²¦à²¾à²°à²°à³: {len(users)}"
            )

        return True

    if command == "/stats":
        users = get_all_users()
        movies = get_movies()

        if users is None:
            send_admin("âŒ Users Database à²“à²¦à²²à³ à²†à²—à²²à²¿à²²à³à²².")
            return True

        if movies is None:
            send_admin("âŒ Movie Database à²“à²¦à²²à³ à²†à²—à²²à²¿à²²à³à²².")
            return True

        send_admin(
            "ðŸ“Š BOT STATISTICS\n\n"
            f"ðŸ‘¥ à²’à²Ÿà³à²Ÿà³ Users: {len(users)}\n"
            f"ðŸŽ¬ à²’à²Ÿà³à²Ÿà³ Movie Files: {len(movies)}"
        )

        return True

    if command == "/broadcast":
        start_photo_broadcast()
        return True

    return False


# --------------------------------
# MEMBERSHIP CHECK
# --------------------------------

def check_user_membership(user_id):
    result = telegram("getChatMember", {
        "chat_id": MOVIE_CHANNEL_ID,
        "user_id": user_id
    })

    if not result.get("ok"):
        print("MEMBERSHIP CHECK FAILED:", result)
        return None

    member = result.get("result", {})
    status = member.get("status")

    if status in ("creator", "administrator", "member"):
        return True

    if status == "restricted" and member.get("is_member"):
        return True

    return False


# --------------------------------
# SUPABASE MOVIES - CACHE
# --------------------------------

MOVIES_CACHE = {
    "data": None,
    "time": 0
}

MOVIES_CACHE_LOCK = threading.Lock()
MOVIES_CACHE_SECONDS = 20


def clear_movies_cache():
    with MOVIES_CACHE_LOCK:
        MOVIES_CACHE["data"] = None
        MOVIES_CACHE["time"] = 0


def get_movies(force_refresh=False):
    now = time.time()

    with MOVIES_CACHE_LOCK:

        if (
            not force_refresh
            and MOVIES_CACHE["data"] is not None
            and now - MOVIES_CACHE["time"] < MOVIES_CACHE_SECONDS
        ):
            return MOVIES_CACHE["data"]

        all_movies = []
        offset = 0
        page_size = 1000

        try:
            while True:
                response = HTTP.get(
                    f"{SUPABASE_URL}/rest/v1/movie_files",
                    headers={
                        **HEADERS,
                        "Range-Unit": "items",
                        "Range": f"{offset}-{offset + page_size - 1}"
                    },
                    params={
                        "select": "id,movie_name,file_id,file_type,source_message_id,file_size,source_chat_id",
                        "order": "id.asc"
                    },
                    timeout=(5, 20)
                )

                if response.status_code not in (200, 206):
                    print(
                        "SUPABASE MOVIES GET ERROR:",
                        response.status_code,
                        response.text
                    )
                    return None

                rows = response.json()

                if not isinstance(rows, list):
                    print("SUPABASE MOVIES INVALID RESPONSE:", rows)
                    return None

                all_movies.extend(rows)

                if len(rows) < page_size:
                    break

                offset += page_size

            MOVIES_CACHE["data"] = all_movies
            MOVIES_CACHE["time"] = time.time()

            print("TOTAL MOVIES LOADED:", len(all_movies))
            return all_movies

        except Exception as error:
            print("SUPABASE MOVIES ERROR:", repr(error))
            return None


def get_movie_by_id(movie_id):
    try:
        response = HTTP.get(
            f"{SUPABASE_URL}/rest/v1/movie_files",
            headers=HEADERS,
            params={
                "select": "id,movie_name,file_id,file_type,source_message_id,file_size,source_chat_id",
                "id": f"eq.{movie_id}",
                "limit": "1"
            },
            timeout=(5, 15)
        )

        if response.status_code != 200:
            print("MOVIE LOOKUP ERROR:", response.status_code, response.text)
            return None

        movies = response.json()
        return movies[0] if movies else None

    except Exception as error:
        print("MOVIE ID ERROR:", error)
        return None


# --------------------------------
# SAVE SOURCE POST - DIRECT LOOKUP
# --------------------------------

def save_movie(
    movie_name,
    file_id,
    file_type,
    source_message_id,
    file_size=None,
    source_chat_id=None
):
    movie_name = clean_name(movie_name)

    if not movie_name:
        return False

    if not source_message_id:
        print("SAVE MOVIE FAILED: SOURCE MESSAGE ID MISSING")
        return False

    if source_chat_id is None:
        source_chat_id = SOURCE_MOVIE_CHANNEL_ID

    movie_data = {
        "movie_name": movie_name,
        "file_id": file_id,
        "file_type": file_type,
        "source_message_id": int(source_message_id),
        "file_size": int(file_size) if file_size is not None else None,
        "source_chat_id": int(source_chat_id)
    }

    try:
        lookup_params = {
            "select": "id",
            "source_message_id": f"eq.{source_message_id}",
            "limit": "1"
        }

        if str(source_chat_id) == str(SOURCE_MOVIE_CHANNEL_ID):
            lookup_params["or"] = (
                f"(source_chat_id.eq.{source_chat_id},source_chat_id.is.null)"
            )
        else:
            lookup_params["source_chat_id"] = f"eq.{source_chat_id}"

        response = HTTP.get(
            f"{SUPABASE_URL}/rest/v1/movie_files",
            headers=HEADERS,
            params=lookup_params,
            timeout=(5, 15)
        )

        if response.status_code != 200:
            print("MOVIE LOOKUP ERROR:", response.status_code, response.text)
            return False

        existing = response.json()

        if existing:
            response = HTTP.patch(
                f"{SUPABASE_URL}/rest/v1/movie_files",
                headers=HEADERS,
                params={"id": f"eq.{existing[0]['id']}"},
                json=movie_data,
                timeout=(5, 15)
            )

            print("MOVIE SOURCE UPDATED:", response.status_code, response.text)

            success = response.status_code in (200, 204)

        else:
            response = HTTP.post(
                f"{SUPABASE_URL}/rest/v1/movie_files",
                headers=HEADERS,
                json=movie_data,
                timeout=(5, 15)
            )

            print("MOVIE INSERTED:", response.status_code, response.text)

            success = response.status_code in (200, 201)

        if success:
            clear_movies_cache()

        return success

    except Exception as error:
        print("MOVIE SAVE ERROR:", repr(error))
        return False


# --------------------------------
# MOVIE SEARCH
# --------------------------------

def find_movies(typed_name):
    movies = get_movies()

    if movies is None:
        return []

    matches = [
        movie for movie in movies
        if movie.get("file_id")
        and names_match(typed_name, movie.get("movie_name", ""))
    ]

    matches.sort(
        key=lambda movie: (
            int(movie.get("source_message_id") or 0),
            int(movie.get("id") or 0)
        ),
        reverse=True
    )

    print(
        "ALL MOVIE MATCHES:",
        typed_name,
        "COUNT:",
        len(matches),
        [m.get("movie_name") for m in matches]
    )

    return matches


# --------------------------------
# SUPABASE PENDING DOWNLOADS
# --------------------------------

def save_pending_download(user_id, movie_id):
    try:
        response = HTTP.post(
            f"{SUPABASE_URL}/rest/v1/pending_downloads",
            headers={
                **HEADERS,
                "Prefer": "resolution=merge-duplicates,return=minimal"
            },
            params={"on_conflict": "user_id"},
            json={
                "user_id": int(user_id),
                "movie_id": int(movie_id)
            },
            timeout=(5, 15)
        )

        print(
            "PENDING SAVE:",
            "USER:", user_id,
            "MOVIE:", movie_id,
            "STATUS:", response.status_code,
            "RESPONSE:", response.text
        )

        return response.status_code in (200, 201, 204)

    except Exception as error:
        print("PENDING SAVE ERROR:", error)
        return False


def update_pending_join_message(user_id, chat_id, message_id):
    try:
        response = HTTP.patch(
            f"{SUPABASE_URL}/rest/v1/pending_downloads",
            headers=HEADERS,
            params={"user_id": f"eq.{user_id}"},
            json={
                "join_chat_id": int(chat_id),
                "join_message_id": int(message_id)
            },
            timeout=(5, 15)
        )

        print("JOIN MESSAGE ID SAVE:", response.status_code, response.text)
        return response.status_code in (200, 204)

    except Exception as error:
        print("JOIN MESSAGE SAVE ERROR:", error)
        return False


def get_pending_download(user_id):
    try:
        response = HTTP.get(
            f"{SUPABASE_URL}/rest/v1/pending_downloads",
            headers=HEADERS,
            params={
                "select": "user_id,movie_id,created_at,join_message_id,join_chat_id",
                "user_id": f"eq.{user_id}",
                "limit": "1"
            },
            timeout=(5, 15)
        )

        print("PENDING LOOKUP:", user_id, response.status_code, response.text)

        if response.status_code != 200:
            return None

        rows = response.json()
        return rows[0] if rows else None

    except Exception as error:
        print("PENDING LOOKUP ERROR:", error)
        return None


def delete_pending_download(user_id):
    try:
        response = HTTP.delete(
            f"{SUPABASE_URL}/rest/v1/pending_downloads",
            headers=HEADERS,
            params={"user_id": f"eq.{user_id}"},
            timeout=(5, 15)
        )

        print("PENDING DELETE:", response.status_code, response.text)
        return response.status_code in (200, 204)

    except Exception as error:
        print("PENDING DELETE ERROR:", error)
        return False


# --------------------------------
# DAILY REQUEST TRACKING
# --------------------------------

def has_user_requested_once(user_id):
    try:
        response = HTTP.get(
            f"{SUPABASE_URL}/rest/v1/user_request_once",
            headers=HEADERS,
            params={
                "select": "user_id,created_at",
                "user_id": f"eq.{user_id}",
                "limit": "1"
            },
            timeout=(5, 15)
        )

        print(
            "DAILY REQUEST CHECK:",
            user_id,
            response.status_code,
            response.text
        )

        if response.status_code != 200:
            return None

        rows = response.json()

        if not rows:
            return False

        created_at = rows[0].get("created_at")

        if not created_at:
            return None

        created = datetime.fromisoformat(
            created_at.replace("Z", "+00:00")
        )

        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)

        india_timezone = timezone(timedelta(hours=5, minutes=30))

        created_date = created.astimezone(india_timezone).date()
        today_date = datetime.now(india_timezone).date()

        return created_date == today_date

    except Exception as error:
        print("DAILY REQUEST CHECK ERROR:", error)
        return None


def save_user_request_once(user_id):
    try:
        response = HTTP.post(
            f"{SUPABASE_URL}/rest/v1/user_request_once",
            headers={
                **HEADERS,
                "Prefer": "resolution=merge-duplicates,return=minimal"
            },
            params={"on_conflict": "user_id"},
            json={
                "user_id": int(user_id),
                "created_at": datetime.now(timezone.utc).isoformat()
            },
            timeout=(5, 15)
        )

        print(
            "DAILY REQUEST SAVE:",
            user_id,
            response.status_code,
            response.text
        )

        return response.status_code in (200, 201, 204)

    except Exception as error:
        print("DAILY REQUEST SAVE ERROR:", error)
        return False


# --------------------------------
# FILE SIZE
# --------------------------------

FILE_SIZE_CACHE = {}


def get_file_size_bytes(movie):
    if isinstance(movie, dict):
        file_id = movie.get("file_id")
        file_name = movie.get("movie_name", "")

        stored_size = movie.get("file_size")

        if stored_size is not None:
            try:
                stored_size = int(stored_size)

                if stored_size > 0:
                    if file_id:
                        FILE_SIZE_CACHE[file_id] = stored_size

                    print(
                        "STORED FILE SIZE:",
                        file_name,
                        stored_size,
                        "bytes"
                    )

                    return stored_size

            except (TypeError, ValueError):
                print("INVALID STORED FILE SIZE:", stored_size)

    else:
        file_id = None
        file_name = str(movie or "")

    if file_id and file_id in FILE_SIZE_CACHE:
        return FILE_SIZE_CACHE[file_id]

    if file_id:
        try:
            response = HTTP.get(
                f"{API}/getFile",
                params={"file_id": file_id},
                timeout=(5, 15)
            )

            data = response.json()

            if data.get("ok"):
                file_size = data.get("result", {}).get("file_size")

                if file_size is not None:
                    file_size = int(file_size)
                    FILE_SIZE_CACHE[file_id] = file_size

                    print(
                        "REAL FILE SIZE:",
                        file_name,
                        file_size,
                        "bytes"
                    )

                    return file_size

            print("TELEGRAM FILE SIZE ERROR:", data)

        except Exception as error:
            print("FILE SIZE LOOKUP ERROR:", error)

    match = re.search(
        r"(\d+(?:\.\d+)?)\s*(KB|MB|GB|TB)\b",
        file_name,
        re.IGNORECASE
    )

    if match:
        size = float(match.group(1))
        unit = match.group(2).upper()

        multipliers = {
            "KB": 1024,
            "MB": 1024 ** 2,
            "GB": 1024 ** 3,
            "TB": 1024 ** 4
        }

        return int(size * multipliers[unit])

    return None


# --------------------------------
# POSTER METADATA
# --------------------------------

def extract_poster_metadata(caption):
    caption = str(caption or "")

    year_match = re.search(
        r"(?im)^[ \t]*(?:ðŸ—“[ \t]*)?Year[ \t]*[:ï¼š\-][ \t]*((?:19|20)\d{2})\b",
        caption
    )

    language_match = re.search(
        r"(?im)^[ \t]*(?:ðŸŽ™[ \t]*)?Language[ \t]*[:ï¼š\-][ \t]*(.*?)[ \t]*$",
        caption
    )

    year = year_match.group(1).strip() if year_match else ""
    language = language_match.group(1).strip() if language_match else ""

    language = language.strip()

    language = re.sub(
        r"^[^\w\u0C80-\u0CFF]+|[^\w\u0C80-\u0CFF]+$",
        "",
        language
    ).strip()

    if language.casefold() in ("unknown", "none", "n/a", "-"):
        language = ""

    return language, year


# --------------------------------
# DOWNLOAD BUTTONS + SHARE BUTTON
# --------------------------------

def get_buttons(movies, poster_caption="", poster_movie_name=""):
    keyboard = []

    language, year = extract_poster_metadata(poster_caption)

    movie_sizes = {}

    for movie in movies:
        movie_id = movie.get("id")
        movie_sizes[movie_id] = get_file_size_bytes(movie)

    sorted_movies = sorted(
        movies,
        key=lambda movie: (
            movie_sizes.get(movie.get("id")) is None,
            movie_sizes.get(movie.get("id")) or 0
        )
    )

    for movie in sorted_movies:
        movie_id = movie.get("id")

        if not movie_id:
            continue

        display_title = remove_movie_details(
            poster_movie_name or movie.get("movie_name") or "Movie"
        )

        if not display_title:
            display_title = "Movie"

        file_size = movie_sizes.get(movie_id)

        if file_size is not None and file_size > 0:
            size_mb = file_size / (1024 * 1024)

            if size_mb >= 1024:
                size_text = f"{size_mb / 1024:.2f} GB"
            else:
                size_text = f"{size_mb:.2f} MB"
        else:
            size_text = "Size N/A"

        suffix_parts = []

        if language:
            suffix_parts.append(language)

        if year:
            suffix_parts.append(year)

        suffix_parts.append(size_text)

        suffix = " | ".join(suffix_parts)

        source_chat_id = movie.get("source_chat_id")

        if (
            SOURCE_MOVIE_CHANNEL_2_ID != 0
            and str(source_chat_id) == str(SOURCE_MOVIE_CHANNEL_2_ID)
        ):
            button_text = "ðŸŸ¢â¬‡ï¸Download"

        else:
            button_text = f"ðŸŽ¬ {display_title} | {suffix}"

            if len(button_text) > 64:
                fixed_suffix = f" | {suffix}"

                available_title_length = (
                    64 - len("ðŸŽ¬ ") - len(fixed_suffix)
                )

                if available_title_length < 1:
                    suffix_parts = []

                    if year:
                        suffix_parts.append(year)

                    suffix_parts.append(size_text)

                    suffix = " | ".join(suffix_parts)
                    fixed_suffix = f" | {suffix}"

                    available_title_length = (
                        64 - len("ðŸŽ¬ ") - len(fixed_suffix)
                    )

                available_title_length = max(1, available_title_length)

                if len(display_title) > available_title_length:
                    if available_title_length > 3:
                        display_title = (
                            display_title[:available_title_length - 3] + "..."
                        )
                    else:
                        display_title = display_title[:available_title_length]

                button_text = f"ðŸŽ¬ {display_title} | {suffix}"

        deep_link = (
            f"https://t.me/{BOT_USERNAME}?start=movie_{movie_id}"
        )

        keyboard.append([{
            "text": button_text[:64],
            "url": deep_link
        }])

    share_channel_link = "https://t.me/+P7zk8IVIVb9hYjZl"

    share_text = (
        "ðŸ‘‹ Hello! Welcome to Our Movie Channel â¤ï¸\n\n"
        "ðŸŽ¬ All Types of Movies Are Available Here!\n"
        "ðŸ¿ Kannada | Telugu | Tamil | Hindi | Malayalam | English\n\n"
        "ðŸ‘‡ Join Our Channel and Enjoy Unlimited Movies!\n"
        "ðŸ”— " + share_channel_link + "\n\n"
        "â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”\n\n"
        "ðŸ‘‹ à²¨à²®à²¸à³à²•à²¾à²°! à²¨à²®à³à²® Movie Channelâ€Œà²—à³† à²¸à³à²µà²¾à²—à²¤ â¤ï¸\n\n"
        "ðŸŽ¬ à²‡à²²à³à²²à²¿ à²Žà²²à³à²²à²¾ à²°à³€à²¤à²¿à²¯ à²¸à²¿à²¨à²¿à²®à²¾à²—à²³à³ à²²à²­à³à²¯à²µà²¿à²µà³†!\n"
        "ðŸ¿ à²•à²¨à³à²¨à²¡ | à²¤à³†à²²à³à²—à³ | à²¤à²®à²¿à²³à³ | à²¹à²¿à²‚à²¦à²¿ | à²®à²²à²¯à²¾à²³à²‚ | à²‡à²‚à²—à³à²²à²¿à²·à³\n\n"
        "All Movie Channel ðŸ‘‡\n"
        + share_channel_link + "\n"
        + share_channel_link + "\n\n"
        "Backup 1 Channel\n"
        "https://t.me/+TwvG2BbAAWBiMDRl\n"
        "https://t.me/+TwvG2BbAAWBiMDRl"
    )

    share_url = (
        "https://t.me/share/url?url="
        + quote(share_channel_link, safe="")
        + "&text="
        + quote(share_text, safe="")
    )

    keyboard.append([{
        "text": "ðŸ’Ž Share This Channel Your Friend",
        "url": share_url
    }])

    print("TOTAL FILE BUTTONS:", len(keyboard) - 1)
    print("SHARE BUTTON ADDED: LAST")

    return {"inline_keyboard": keyboard}


# --------------------------------
# ADMIN POSTER
# --------------------------------

def publish_poster(message):
    user_id = message.get("from", {}).get("id")

    if user_id != ADMIN_ID:
        print("POSTER IGNORED: NOT ADMIN:", user_id)
        return

    photos = message.get("photo", [])
    caption = message.get("caption", "").strip()

    if not photos:
        return

    if not caption:
        send_admin("âŒ à²«à³‹à²Ÿà³‹ à²œà³Šà²¤à³†à²—à³† Movie à²¹à³†à²¸à²°à²¨à³à²¨à³ Caption à²¨à²²à³à²²à²¿ à²¹à²¾à²•à²¿ à²•à²³à³à²¹à²¿à²¸à²¿.")
        return

    poster_movie_name = extract_poster_title(caption)

    if not poster_movie_name:
        send_admin(
            "âŒ Poster Caption à²¨à²²à³à²²à²¿ Movie Title à²¸à²¿à²—à²²à²¿à²²à³à²².\n"
            "Title: à²¨à²‚à²¤à²° à²¸à²¿à²¨à²¿à²®à²¾ à²¹à³†à²¸à²°à³ à²¬à²°à³†à²¯à²¿à²°à²¿."
        )
        return

    print("POSTER SEARCH TITLE:", poster_movie_name)

    movies = find_movies(poster_movie_name)

    if not movies:
        send_admin(
            "âŒ à²ˆ Movie à²«à³ˆà²²à³ Database à²¨à²²à³à²²à²¿ à²¸à²¿à²—à²²à²¿à²²à³à²².\n\n"
            f"à²¹à³à²¡à³à²•à²¿à²¦ Movie à²¹à³†à²¸à²°à³: {poster_movie_name}\n\n"
            "à²®à³Šà²¦à²²à³ Movie à²«à³ˆà²²à³ à²…à²¥à²µà²¾ Photo Post à²…à²¨à³à²¨à³ Private Movie Channel à²—à³† à²¹à²¾à²•à²¿.\n"
            "à²…à²¦à³ Index à²†à²¦ à²¨à²‚à²¤à²° Poster à²•à²³à³à²¹à²¿à²¸à²¿."
        )
        return

    poster_caption = (
        caption
        + "\n\nðŸ‘‘ ð‚ð‹ðˆð‚ðŠ ðð”ð“ð“ðŽð ð“ðŽ ðƒðŽð–ðð‹ðŽð€ðƒ ðŸ‘‘"
    )

    poster_channels = [
        POSTER_CHANNEL_ID,
        -1006032874312,
        -1006055907617
    ]

    reply_markup = get_buttons(
        movies,
        caption,
        poster_movie_name
    )

    success_count = 0
    failed_count = 0

    for channel_id in poster_channels:
        result = telegram("sendPhoto", {
            "chat_id": channel_id,
            "photo": photos[-1]["file_id"],
            "caption": poster_caption,
            "reply_markup": reply_markup
        })

        print(
            "POSTER SEND RESULT:",
            "CHANNEL:",
            channel_id,
            "RESULT:",
            result
        )

        if result.get("ok"):
            success_count += 1
        else:
            failed_count += 1

    send_admin(
        "ðŸ“¢ POSTER SENDING COMPLETED\n\n"
        f"ðŸŽ¬ Poster Title: {poster_movie_name}\n"
        f"ðŸ“ à²’à²Ÿà³à²Ÿà³ à²«à³ˆà²²à³ à²¦à²¾à²–à²²à³†à²—à²³à³: {len(movies)}\n\n"
        f"âœ… à²¯à²¶à²¸à³à²µà²¿à²¯à²¾à²—à²¿ à²¹à³‹à²¦ à²šà²¾à²¨à³†à²²à³â€Œà²—à²³à³: {success_count}\n"
        f"âŒ à²µà²¿à²«à²²à²µà²¾à²¦ à²šà²¾à²¨à³†à²²à³â€Œà²—à²³à³: {failed_count}\n\n"
        f"à²’à²Ÿà³à²Ÿà³ à²šà²¾à²¨à³†à²²à³â€Œà²—à²³à³: {len(poster_channels)}"
    )


# --------------------------------
# PRIVATE MOVIE CHANNEL INDEXING
# --------------------------------

def extract_source_movie_title(file_name, caption=""):
    caption = str(caption or "").strip()

    title_match = re.search(
        r"(?im)^[ \t]*(?:ðŸŽ¬[ \t]*)?Title[ \t]*[:ï¼š\-][ \t]*(.+?)[ \t]*$",
        caption
    )

    if title_match:
        title = title_match.group(1).strip()
        title = title.lstrip("-â€“â€” \u00a0").strip()

        if title and not re.match(
            r"(?i)^(?:year|quality|language|size|file\s*size|channel\s*link)\b",
            title
        ):
            return clean_name(title)

    cleaned_file_name = remove_movie_details(file_name)

    if cleaned_file_name:
        return cleaned_file_name

    for line in caption.splitlines():
        line = line.strip()

        if not line:
            continue

        if re.match(
            r"(?i)^(?:title|year|quality|language|size|file\s*size|channel\s*link)\s*[:ï¼š\-]",
            line
        ):
            continue

        result = remove_movie_details(line)

        if result:
            return result

    return ""


def index_movie_file(message):
    document = message.get("document")
    video = message.get("video")
    photos = message.get("photo")

    source_message_id = message.get("message_id")
    source_chat_id = message.get("chat", {}).get("id")

    if (
        str(source_chat_id) == str(SOURCE_MOVIE_CHANNEL_2_ID)
        and not document
        and not video
        and not photos
    ):
        text_content = (
            message.get("text")
            or message.get("caption")
            or ""
        ).strip()

        if not text_content:
            print("SECOND CHANNEL TEXT POST EMPTY:", source_message_id)
            return

        all_movies = get_movies()

        if all_movies is None:
            print("SECOND CHANNEL LINK INDEX FAILED: DATABASE ERROR")
            return

        previous_movie = None

        for item in all_movies:
            item_chat_id = item.get("source_chat_id")

            if item_chat_id is None:
                item_chat_id = SOURCE_MOVIE_CHANNEL_ID

            if str(item_chat_id) != str(SOURCE_MOVIE_CHANNEL_2_ID):
                continue

            if not item.get("file_id"):
                continue

            if item.get("file_type") not in ("document", "video", "photo"):
                continue

            try:
                old_message_id = int(item.get("source_message_id") or 0)
            except (TypeError, ValueError):
                continue

            try:
                current_message_id = int(source_message_id or 0)
            except (TypeError, ValueError):
                continue

            if old_message_id >= current_message_id:
                continue

            if (
                previous_movie is None
                or old_message_id > int(
                    previous_movie.get("source_message_id") or 0
                )
            ):
                previous_movie = item

        if not previous_movie:
            print(
                "SECOND CHANNEL LINK SKIPPED: NO PREVIOUS MOVIE POST",
                source_message_id
            )
            return

        parent_movie_name = previous_movie.get("movie_name", "")

        print("SECOND CHANNEL LINK POST FOUND")
        print("LINK MESSAGE ID:", source_message_id)
        print("PARENT MOVIE:", parent_movie_name)
        print(
            "PARENT MOVIE MESSAGE ID:",
            previous_movie.get("source_message_id")
        )

        success = save_movie(
            parent_movie_name,
            "",
            "text",
            source_message_id,
            None,
            source_chat_id
        )

        print(
            "SECOND CHANNEL LINK INDEX RESULT:",
            parent_movie_name,
            source_message_id,
            success
        )

        return

    file_id = None
    file_type = None
    file_name = ""
    file_size = None
    caption = message.get("caption", "").strip()

    if document:
        file_id = document.get("file_id")
        file_name = document.get("file_name", "")
        file_type = "document"
        file_size = document.get("file_size")

    elif video:
        file_id = video.get("file_id")
        file_name = video.get("file_name", "")
        file_type = "video"
        file_size = video.get("file_size")

    elif photos:
        file_id = photos[-1].get("file_id")
        file_type = "photo"
        file_name = extract_poster_title(caption)
        file_size = photos[-1].get("file_size")

    else:
        print("INDEX SKIPPED: NO DOCUMENT, VIDEO OR PHOTO")
        return

    movie_name = extract_source_movie_title(file_name, caption)

    if not movie_name:
        print("INDEX SKIPPED: MOVIE NAME MISSING")
        return

    print("CLEAN MOVIE TITLE:", movie_name)
    print("SOURCE FILE SIZE:", file_size)
    print("SOURCE CHAT ID:", source_chat_id)

    success = save_movie(
        movie_name,
        file_id,
        file_type,
        source_message_id,
        file_size,
        source_chat_id
    )

    print(
        "INDEX RESULT:",
        movie_name,
        file_type,
        source_message_id,
        "SOURCE CHAT:",
        source_chat_id,
        "FILE SIZE:",
        file_size,
        success
    )


# --------------------------------
# SEND FILE + NOTICE
# --------------------------------

def get_delivery_caption():
    return (
        "@Movies_file_group\n"
        "@Movies_file_group\n\n"
        "<b>Join your channel ðŸ‘‡</b>\n"
        "https://t.me/+OSwiFHgS9GYxMGQ1\n"
        "https://t.me/+OSwiFHgS9GYxMGQ1\n\n"
        "<b>Miss Channel Backup  Join ðŸ¤—</b>\n"
        "https://t.me/+tL9TDpLtOk5mZjhl\n"
        "https://t.me/+tL9TDpLtOk5mZjhl"
    )


def send_delivery_notice(user_id):
    notice = (
        "âš¡ðŸ“¥ <b>Please forward the file as soon as possible!</b>\n\n"
        "â³ The file will be automatically deleted after 5 minutes.\n\n"
        "ðŸ”„ If you need the file again, click the button in the channel.\n\n"
        "â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”\n\n"
        "âš¡ðŸ“¥ <b>à²«à³ˆà²²à³ à²¬à³‡à²—à²¨à³† à²«à²¾à²°à³à²µà²°à³à²¡à³ à²®à²¾à²¡à²¿à²•à³Šà²³à³à²³à²¿!</b>\n\n"
        "â³ 5 à²¨à²¿à²®à²¿à²·à²—à²³ à²¨à²‚à²¤à²° à²«à³ˆà²²à³ à²†à²Ÿà³‹à²®à³à²¯à²¾à²Ÿà²¿à²•à³ à²†à²—à²¿ à²¡à²¿à²²à³€à²Ÿà³ à²†à²—à³à²¤à³à²¤à²¦à³†.\n\n"
        "ðŸ”„ à²®à²¤à³à²¤à³† à²«à³ˆà²²à³ à²¬à³‡à²•à²¾à²¦à²°à³† à²šà²¾à²¨à³†à²²à³â€Œà²¨à²²à³à²²à²¿ à²•à³à²²à²¿à²•à³ à²®à²¾à²¡à²¿.\n\n"
        "â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”â”\n"
        "â¤ï¸ Enjoy Watching! ðŸŽ¬"
    )

    telegram("sendChatAction", {
        "chat_id": user_id,
        "action": "typing"
    })

    result = telegram("sendMessage", {
        "chat_id": user_id,
        "text": notice,
        "parse_mode": "HTML"
    })

    schedule_delete_result(result, user_id)


# --------------------------------
# SEND ALL MATCHING MOVIE FILES + PHOTO POSTS
# --------------------------------

def deliver_movie_to_user(user_id, movie):
    selected_name = movie_title_key(movie.get("movie_name", ""))

    if not selected_name:
        print("DELIVERY FAILED: MOVIE NAME MISSING")
        return False

    all_movies = get_movies()

    if all_movies is None:
        send_admin("âŒ Movie Database à²“à²¦à²²à³ à²†à²—à²²à²¿à²²à³à²².")
        return False

    selected_source_chat = movie.get("source_chat_id")

    if selected_source_chat is None:
        selected_source_chat = SOURCE_MOVIE_CHANNEL_ID

    is_second_source_movie = (
        str(selected_source_chat) == str(SOURCE_MOVIE_CHANNEL_2_ID)
        and SOURCE_MOVIE_CHANNEL_2_ID != 0
    )

    related_movies = []

    for item in all_movies:
        item_source_chat = item.get("source_chat_id")

        if item_source_chat is None:
            item_source_chat = SOURCE_MOVIE_CHANNEL_ID

        if is_second_source_movie:
            if str(item_source_chat) != str(SOURCE_MOVIE_CHANNEL_2_ID):
                continue

            if not movie_names_match(
                movie.get("movie_name", ""),
                item.get("movie_name", "")
            ):
                continue

            related_movies.append(item)

        else:
            if not item.get("file_id"):
                continue

            if movie_names_match(
                movie.get("movie_name", ""),
                item.get("movie_name", "")
            ):
                related_movies.append(item)

    if not related_movies:
        related_movies = [movie]

    unique_movies = []
    seen_source_ids = set()
    seen_file_ids = set()

    for item in related_movies:
        source_id = str(item.get("source_message_id") or "")
        source_chat_id = str(
            item.get("source_chat_id") or SOURCE_MOVIE_CHANNEL_ID
        )
        file_id = str(item.get("file_id") or "")

        source_key = (source_chat_id, source_id)

        if not source_id or source_key in seen_source_ids:
            continue

        if file_id and file_id in seen_file_ids:
            continue

        seen_source_ids.add(source_key)

        if file_id:
            seen_file_ids.add(file_id)

        unique_movies.append(item)

    related_movies = unique_movies

    related_movies.sort(
        key=lambda item: (
            int(item.get("source_message_id") or 0),
            int(item.get("id") or 0)
        )
    )

    print(
        "RELATED MOVIE POSTS:",
        movie.get("movie_name"),
        "SECOND SOURCE:",
        is_second_source_movie,
        "TOTAL:",
        len(related_movies),
        [
            (
                item.get("movie_name"),
                item.get("file_type"),
                item.get("source_message_id"),
                item.get("source_chat_id") or SOURCE_MOVIE_CHANNEL_ID
            )
            for item in related_movies
        ]
    )

    success_count = 0
    failed_count = 0

    for item in related_movies:
        source_message_id = item.get("source_message_id")

        source_chat_id = (
            item.get("source_chat_id") or SOURCE_MOVIE_CHANNEL_ID
        )

        movie_name = item.get("movie_name", "Movie")
        file_type = item.get("file_type", "")

        if not source_message_id:
            failed_count += 1
            continue

        if is_second_source_movie:
            copy_payload = {
                "chat_id": user_id,
                "from_chat_id": source_chat_id,
                "message_id": source_message_id
            }

        else:
            copy_payload = {
                "chat_id": user_id,
                "from_chat_id": source_chat_id,
                "message_id": source_message_id,
                "caption": get_delivery_caption(),
                "parse_mode": "HTML"
            }

        result = telegram("copyMessage", copy_payload)

        if result.get("ok"):
            copied_message_id = result.get(
                "result", {}
            ).get("message_id")

            if copied_message_id:
                schedule_delete(user_id, copied_message_id)

            success_count += 1

            print(
                "MOVIE POST SENT:",
                movie_name,
                file_type,
                "SOURCE CHAT:",
                source_chat_id,
                "USER:",
                user_id
            )

        else:
            failed_count += 1
            print("MOVIE POST COPY FAILED:", movie_name, file_type, result)

        time.sleep(0.3)

    if success_count > 0:
        send_delivery_notice(user_id)

    print(
        "MOVIE DELIVERY COMPLETED:",
        "SUCCESS:", success_count,
        "FAILED:", failed_count
    )

    if failed_count > 0:
        send_admin(
            "âš ï¸ à²•à³†à²²à²µà³ Movie à²«à³ˆà²²à³/à²ªà³‹à²¸à³à²Ÿà³â€Œà²—à²³à³ à²•à²³à³à²¹à²¿à²¸à²²à²¾à²—à²²à²¿à²²à³à²².\n"
            f"Movie: {movie.get('movie_name')}\n"
            f"User ID: {user_id}\n"
            f"à²¯à²¶à²¸à³à²µà²¿: {success_count}\n"
            f"à²µà²¿à²«à²²: {failed_count}"
        )

    return success_count > 0


# --------------------------------
# START COMMAND
# --------------------------------

def handle_start(message):
    chat_id = message["chat"]["id"]
    user_id = message.get("from", {}).get("id")
    text = message.get("text", "")

    print("START RECEIVED:", chat_id, user_id, text)

    if not user_id:
        return

    if not register_user(user_id):
        print("WARNING: USER REGISTRATION FAILED:", user_id)

    parts = text.split(maxsplit=1)

    if len(parts) < 2 or not parts[1].startswith("movie_"):
        telegram("sendMessage", {
            "chat_id": chat_id,
            "text": "ðŸŽ¬ Movie Download Bot Ready."
        })
        return

    try:
        movie_id = int(parts[1].replace("movie_", "", 1))

    except ValueError:
        telegram("sendMessage", {
            "chat_id": chat_id,
            "text": "âŒ à²¤à²ªà³à²ªà²¾à²¦ Movie Link."
        })
        return

    movie = get_movie_by_id(movie_id)

    if not movie:
        telegram("sendMessage", {
            "chat_id": chat_id,
            "text": "âŒ Movie à²«à³ˆà²²à³ à²¸à²¿à²—à²²à²¿à²²à³à²²."
        })
        return

    already_requested = has_user_requested_once(user_id)

    if already_requested is None:
        telegram("sendMessage", {
            "chat_id": chat_id,
            "text": "âŒ Database check à²®à²¾à²¡à²²à³ à²†à²—à²²à²¿à²²à³à²². à²®à²¤à³à²¤à³† à²ªà³à²°à²¯à²¤à³à²¨à²¿à²¸à²¿."
        })
        return

    if already_requested:
        print("USER ALREADY REQUESTED TODAY. DIRECT DELIVERY:", user_id)

        delivered = deliver_movie_to_user(user_id, movie)

        if delivered:
            delete_pending_download(user_id)

        return

    saved = save_pending_download(user_id, movie_id)

    if not saved:
        telegram("sendMessage", {
            "chat_id": chat_id,
            "text": "âŒ Movie à²†à²¯à³à²•à³† à²‰à²³à²¿à²¸à²²à³ à²†à²—à²²à²¿à²²à³à²². à²®à²¤à³à²¤à³† à²ªà³à²°à²¯à²¤à³à²¨à²¿à²¸à²¿."
        })
        return

    print("SHOWING DAILY REQUEST BUTTON:", user_id, movie_id)

    join_message = telegram("sendMessage", {
        "chat_id": chat_id,
        "text": (
            "ðŸŽ¬ MOVIE FILE + Link REQUEST\n\n"
            "Request Join Wait 10 SecðŸ‘‡.\n"
            "âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸âž–ï¸\n\n"
            "à²°à²¿à²•à³à²µà³†à²¸à³à²Ÿà³ à²œà²¾à²¯à²¿à²¨à³ wait 10 à²¸à³†à²•à³†à²‚à²¡à³ðŸ‘‡.\n"
        ),
        "reply_markup": {
            "inline_keyboard": [[
                {
                    "text": "ðŸ’Ž REQUEST JOIN MOVIE FILE",
                    "url": CHANNEL_INVITE_LINK
                }
            ]]
        }
    })

    if not join_message.get("ok"):
        print("JOIN MESSAGE SEND FAILED:", join_message)

        delete_pending_download(user_id)

        send_admin(
            "âŒ Request Button à²•à²³à³à²¹à²¿à²¸à²²à³ à²†à²—à²²à²¿à²²à³à²².\n"
            f"User ID: {user_id}\n"
            f"Error: {join_message}"
        )
        return

    join_message_id = join_message.get("result", {}).get("message_id")

    if join_message_id:
        update_pending_join_message(
            user_id,
            chat_id,
            join_message_id
        )

        schedule_delete(chat_id, join_message_id)


# --------------------------------
# JOIN REQUEST: REAL REQUEST ONLY
# --------------------------------

def handle_join_request(join_request):
    chat = join_request.get("chat", {})
    user = join_request.get("from", {})

    received_channel_id = chat.get("id")
    user_id = user.get("id")

    print("--------------------------------")
    print("JOIN REQUEST RECEIVED")
    print("REQUEST CHANNEL ID:", received_channel_id)
    print("EXPECTED CHANNEL ID:", MOVIE_CHANNEL_ID)
    print("REQUEST USER ID:", user_id)
    print("--------------------------------")

    if not user_id:
        print("JOIN REQUEST ERROR: USER ID MISSING")
        return

    # PHOTO BROADCAST JOIN REQUEST
    handle_broadcast_join_request(join_request)

    # KEEP EXISTING MOVIE JOIN REQUEST CHANNEL CHECK
    if str(received_channel_id) != str(MOVIE_CHANNEL_ID):
        print("JOIN REQUEST IGNORED: CHANNEL ID DOES NOT MATCH")
        return

    pending = get_pending_download(user_id)

    if not pending:
        print("NO PENDING MOVIE FOR USER:", user_id)

        send_admin(
            "âš ï¸ Join Request à²¬à²‚à²¦à²¿à²¦à³†, à²†à²¦à²°à³† Pending Movie à²¸à²¿à²—à²²à²¿à²²à³à²².\n"
            f"User ID: {user_id}"
        )
        return

    if not save_user_request_once(user_id):
        send_admin(
            "âŒ à²¨à²¿à²œà²µà²¾à²¦ Join Request à²¬à²‚à²¦à²°à³‚ User Request Status à²‰à²³à²¿à²¸à²²à²¾à²—à²²à²¿à²²à³à²².\n"
            f"User ID: {user_id}"
        )
        return

    join_chat_id = pending.get("join_chat_id")
    join_message_id = pending.get("join_message_id")

    if join_chat_id and join_message_id:
        delete_telegram_message(join_chat_id, join_message_id)

    movie_id = pending.get("movie_id")

    if not movie_id:
        print("PENDING ROW HAS NO MOVIE ID:", pending)
        return

    movie = get_movie_by_id(movie_id)

    if not movie:
        send_admin(
            "âŒ Pending Movie Database à²¨à²²à³à²²à²¿ à²¸à²¿à²—à²²à²¿à²²à³à²².\n"
            f"User ID: {user_id}\n"
            f"Movie ID: {movie_id}"
        )
        return

    delivered = deliver_movie_to_user(user_id, movie)

    if delivered:
        delete_pending_download(user_id)

        send_admin(
            "âœ… Movie à²•à²³à³à²¹à²¿à²¸à²²à²¾à²—à²¿à²¦à³†!\n"
            f"Movie: {movie['movie_name']}\n"
            f"User ID: {user_id}\n"
            "Join Request à²…à²¨à³à²¨à³ Bot approve à²®à²¾à²¡à²¿à²²à³à²²."
        )

    else:
        print("MOVIE DELIVERY FAILED. REQUEST STATE KEPT:", user_id)

        send_admin(
            "âš ï¸ Join Request à²¬à²‚à²¦à²¿à²¦à³†. User Request Status à²‰à²³à²¿à²¸à²²à²¾à²—à²¿à²¦à³†.\n"
            "à²«à³ˆà²²à³ à²•à²³à³à²¹à²¿à²¸à²²à³ à²µà²¿à²«à²²à²µà²¾à²—à²¿à²¦à³†.\n"
            f"User ID: {user_id}\n"
            f"Movie: {movie.get('movie_name')}"
        )


# --------------------------------
# WEBHOOK
# --------------------------------

@app.route("/", methods=["GET"])
def home():
    return "Telegram Movie Bot is Running!"


@app.route("/webhook", methods=["POST"])
def webhook():
    print("WEBHOOK REQUEST ARRIVED")

    secret = request.headers.get(
        "X-Telegram-Bot-Api-Secret-Token"
    )

    if secret != WEBHOOK_SECRET:
        print("WEBHOOK ERROR: SECRET TOKEN DOES NOT MATCH")
        return jsonify({"ok": False}), 403

    data = request.get_json(silent=True) or {}

    print("WEBHOOK UPDATE RECEIVED. KEYS:", list(data.keys()))

    join_request = data.get("chat_join_request")

    if join_request:
        try:
            handle_join_request(join_request)

        except Exception as error:
            print("JOIN REQUEST HANDLER CRASH:", repr(error))
            send_admin("âŒ Join Request Handler Error:\n" + str(error))

        return jsonify({"ok": True})

    message = data.get("message")

    if message:
        user_id = message.get("from", {}).get("id")
        chat_type = message.get("chat", {}).get("type")
        text = message.get("text", "")

        print("PRIVATE MESSAGE:", user_id, chat_type, text)

        if text.startswith("/start"):
            try:
                handle_start(message)

            except Exception as error:
                print("START HANDLER ERROR:", repr(error))

                telegram("sendMessage", {
                    "chat_id": message.get("chat", {}).get("id"),
                    "text": "âŒ Error à²†à²¯à²¿à²¤à³. à²®à²¤à³à²¤à³† à²ªà³à²°à²¯à²¤à³à²¨à²¿à²¸à²¿."
                })

                send_admin("âŒ Start Handler Error:\n" + str(error))

            return jsonify({"ok": True})

        if user_id == ADMIN_ID and chat_type == "private":
            try:
                command = text.split()[0].split("@")[0] if text else ""

                if command in ("/users", "/stats", "/broadcast"):
                    handle_admin_command(message)
                    return jsonify({"ok": True})

                if command == "/cancel":
                    if handle_broadcast_admin_message(message):
                        return jsonify({"ok": True})

                if handle_broadcast_admin_message(message):
                    return jsonify({"ok": True})

                if message.get("photo"):
                    publish_poster(message)
                    return jsonify({"ok": True})

            except Exception as error:
                print("ADMIN HANDLER ERROR:", repr(error))
                send_admin("âŒ Admin Command Error:\n" + str(error))

        return jsonify({"ok": True})

    channel_post = data.get("channel_post")

    if channel_post:
        source_id = channel_post.get("chat", {}).get("id")

        print("CHANNEL POST RECEIVED:", source_id)

        if str(source_id) in [
            str(channel_id) for channel_id in SOURCE_MOVIE_CHANNEL_IDS
        ]:
            try:
                index_movie_file(channel_post)

            except Exception as error:
                print("MOVIE INDEX ERROR:", repr(error))
                send_admin("âŒ Movie Index Error:\n" + str(error))

            return jsonify({"ok": True})

        if str(source_id) == str(CHANNEL_1_ID):
            message_id = channel_post.get("message_id")

            for destination in DESTINATION_IDS:
                result = telegram("copyMessage", {
                    "chat_id": destination,
                    "from_chat_id": CHANNEL_1_ID,
                    "message_id": message_id
                })

                print(
                    "CHANNEL COPY RESULT:",
                    "DESTINATION:",
                    destination,
                    "RESULT:",
                    result
                )

            return jsonify({"ok": True})

    print("WEBHOOK UPDATE: NO MATCHING HANDLER")
    return jsonify({"ok": True})


# --------------------------------
# WEBHOOK SETUP
# --------------------------------

def setup_webhook():
    render_url = os.environ.get("RENDER_EXTERNAL_URL")

    if not render_url:
        print("RENDER_EXTERNAL_URL NOT FOUND")
        return

    try:
        response = HTTP.post(
            f"{API}/setWebhook",
            json={
                "url": render_url.rstrip("/") + "/webhook",
                "secret_token": WEBHOOK_SECRET,
                "allowed_updates": [
                    "message",
                    "channel_post",
                    "chat_join_request"
                ]
            },
            timeout=(5, 20)
        )

        print("WEBHOOK SETUP:", response.text)

        info = HTTP.get(
            f"{API}/getWebhookInfo",
            timeout=(5, 20)
        )

        print("WEBHOOK INFO:", info.text)

    except Exception as error:
        print("WEBHOOK SETUP ERROR:", error)


# --------------------------------
# START BACKGROUND WORKER
# --------------------------------

start_cleanup_worker()

setup_webhook()


# --------------------------------
# SERVER
# --------------------------------

if __name__ == "__main__":
    app.run(
        host="0.0.0.0",
        port=int(os.environ.get("PORT", 10000))
    )
