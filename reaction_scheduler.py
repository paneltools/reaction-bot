import os
import json
import random
import time
import urllib.request
import urllib.error

# --- جمع‌آوری همه ربات‌ها ---
BOTS = []
i = 1
while True:
    key = "TELEGRAM_BOT_TOKEN" if i == 1 else f"TELEGRAM_BOT_TOKEN_{i}"
    token = os.environ.get(key)
    if not token:
        break
    BOTS.append({"key": key, "token": token})
    i += 1

if not BOTS:
    raise SystemExit("ERROR: no TELEGRAM_BOT_TOKEN* secrets found")

print(f"Loaded {len(BOTS)} bots")

# --- تنظیمات ---
EMOJI_POOL = ["👍", "❤️", "🔥", "🎉", "😁", "🤔", "👏", "💯"]
STATE_FILE = "state.json"
SPREAD_HOURS = float(os.environ.get("SPREAD_HOURS", "24"))
MAX_UPDATES_PER_BOT = 10000  # سقف ایمنی برای جلوگیری از حلقه بی‌نهایت


def load_state():
    if os.path.exists(STATE_FILE):
        with open(STATE_FILE, "r", encoding="utf-8") as f:
            state = json.load(f)
    else:
        state = {}

    if "last_update_ids" not in state:
        state["last_update_ids"] = {}
    if "queue" not in state:
        state["queue"] = []

    # مهاجرت از فرمت قدیمی (list) به dict
    sm = state.get("seen_messages")
    if sm is None:
        state["seen_messages"] = {}
    elif isinstance(sm, list):
        now = time.time()
        state["seen_messages"] = {str(m): now for m in sm}
    elif not isinstance(sm, dict):
        state["seen_messages"] = {}

    return state


def save_state(state):
    # پاکسازی: پیام‌های قدیمی‌تر از ۷ روز را حذف کن (برای جلوگیری از بزرگ شدن فایل)
    cutoff = time.time() - 7 * 24 * 3600
    state["seen_messages"] = {
        k: v for k, v in state["seen_messages"].items() if v > cutoff
    }
    with open(STATE_FILE, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)


def call_api(token, method, payload=None):
    url = f"https://api.telegram.org/bot{token}/{method}"
    if payload:
        data = json.dumps(payload).encode()
        req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    else:
        req = urllib.request.Request(url)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode())


def get_all_updates(token, start_offset):
    """همه‌ی آپدیت‌ها را با صفحه‌بندی ۱۰۰تایی می‌گیرد."""
    all_updates = []
    offset = start_offset
    page = 0

    while True:
        page += 1
        try:
            result = call_api(token, "getUpdates", {
                "offset": offset,
                "limit": 100,
                "timeout": 0,
                "allowed_updates": ["channel_post"]
            })
        except Exception as e:
            print(f"  getUpdates error (page {page}): {e}")
            break

        if not result.get("ok"):
            print(f"  getUpdates not ok (page {page}): {result}")
            break

        batch = result.get("result", [])
        if not batch:
            break

        all_updates.extend(batch)
        offset = batch[-1]["update_id"] + 1

        # اگر کمتر از ۱۰۰ گرفتیم، یعنی دیگه چیزی نیست
        if len(batch) < 100:
            break

        # سقف ایمنی
        if len(all_updates) >= MAX_UPDATES_PER_BOT:
            print(f"  WARN: reached {MAX_UPDATES_PER_BOT} updates, stopping")
            break

    print(f"  fetched {len(all_updates)} updates in {page} page(s)")
    return all_updates


def set_reaction(token, chat_id, message_id, emoji):
    url = f"https://api.telegram.org/bot{token}/setMessageReaction"
    payload = {
        "chat_id": chat_id,
        "message_id": message_id,
        "reaction": [{"type": "emoji", "emoji": emoji}]
    }
    data = json.dumps(payload).encode()
    req = urllib.request.Request(url, data=data, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode())
            return result.get("ok", False)
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        print(f"ERROR on msg {message_id} with {emoji}: HTTP {e.code} - {body}")
        return False


def main():
    state = load_state()
    now = time.time()

    # --- مرحله ۱: گرفتن همه پست‌های جدید از همه ربات‌ها ---
    all_messages = {}  # {message_id: {chat_id, message_id}}

    for bot in BOTS:
        start_offset = state["last_update_ids"].get(bot["key"], 0) + 1
        print(f"{bot['key']}: fetching from offset {start_offset}")
        updates = get_all_updates(bot["token"], start_offset)

        for upd in updates:
            state["last_update_ids"][bot["key"]] = max(
                state["last_update_ids"].get(bot["key"], 0), upd["update_id"]
            )
            if "channel_post" not in upd:
                continue
            msg = upd["channel_post"]
            all_messages[msg["message_id"]] = {
                "chat_id": msg["chat"]["id"],
                "message_id": msg["message_id"]
            }

    print(f"Total unique new messages: {len(all_messages)}")

    # --- مرحله ۲: برنامه‌ریزی برای پست‌های جدید ---
    scheduled_count = 0
    for mid, msg_info in all_messages.items():
        mid_str = str(mid)
        if mid_str in state["seen_messages"]:
            continue
        if any(q["message_id"] == mid and q["chat_id"] == msg_info["chat_id"] and not q["done"] for q in state["queue"]):
            continue

        end_time = now + SPREAD_HOURS * 3600
        for bot in BOTS:
            state["queue"].append({
                "chat_id": msg_info["chat_id"],
                "message_id": msg_info["message_id"],
                "bot_key": bot["key"],
                "emoji": random.choice(EMOJI_POOL),
                "due_at": random.uniform(now + 60, end_time),
                "done": False
            })
        state["seen_messages"][mid_str] = now
        scheduled_count += 1
        print(f"Scheduled {len(BOTS)} reactions for message {mid}")

    print(f"Total posts scheduled this run: {scheduled_count}")

    # --- مرحله ۳: اجرای موارد سررسیده ---
    token_map = {b["key"]: b["token"] for b in BOTS}
    pending = []
    executed = 0
    for item in state["queue"]:
        if item["done"]:
            continue
        if item["due_at"] > now:
            pending.append(item)
            continue
        token = token_map.get(item["bot_key"])
        if not token:
            print(f"WARN: token for {item['bot_key']} not found")
            continue
        ok = set_reaction(token, item["chat_id"], item["message_id"], item["emoji"])
        if ok:
            item["done"] = True
            executed += 1
            print(f"OK: {item['bot_key']} -> msg {item['message_id']} {item['emoji']}")
        else:
            pending.append(item)
        time.sleep(random.uniform(2, 5))

    state["queue"] = pending
    save_state(state)
    print(f"Done. Scheduled new: {scheduled_count}, Executed: {executed}, Pending: {len(pending)}")


if __name__ == "__main__":
    main()
