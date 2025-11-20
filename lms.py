import json
import os
import jdatetime

USERS_DB_FILE = "users_db.json"

PERSIAN_DIGITS = "۰۱۲۳۴۵۶۷۸۹"

def to_persian_number(num: int, pad2: bool = False) -> str:
    s = f"{num:02d}" if pad2 else str(num)
    return "".join(PERSIAN_DIGITS[int(d)] for d in s)

JALALI_MONTHS = [
    "فروردین",
    "اردیبهشت",
    "خرداد",
    "تیر",
    "مرداد",
    "شهریور",
    "مهر",
    "آبان",
    "آذر",
    "دی",
    "بهمن",
    "اسفند",
]

def get_today_jalali_prefix() -> str:
    """
    خروجی: مثل '۲۱ مهر ۰۴'
    """
    now = jdatetime.datetime.now()
    day = to_persian_number(now.day)
    month_name = JALALI_MONTHS[now.month - 1]
    year2 = to_persian_number(now.year % 100, pad2=True)
    return f"{day} {month_name} {year2}"

print("امروز (شمسی):", get_today_jalali_prefix())


import asyncio
from dataclasses import dataclass, field
from typing import Optional, Dict, Set, List

import requests
from lxml import html
from telegram import (
    Update,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
)
from telegram.ext import (
    ApplicationBuilder,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

USERS = {}

def load_users_db():
    if not os.path.exists(USERS_DB_FILE):
        return {}
    try:
        with open(USERS_DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print("ERROR loading users DB:", e)
        return {}

def save_users_db(db):
    try:
        with open(USERS_DB_FILE, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=2)
        print("DEBUG saved USERS_DB:", db)
    except Exception as e:
        print("ERROR saving users DB:", e)

USERS_DB = load_users_db()
print("DEBUG loaded USERS_DB:", USERS_DB)

# Basic Settings

BOT_TOKEN = "8562135366:AAE6yFLj6CLMzL9JDD0CbvExWb2r6rzqVbU"

LMS_BASE = "https://lms.ui.ac.ir"
LMS_LOGIN_URL = f"{LMS_BASE}/login"
LMS_HOME_URL = f"{LMS_BASE}/pages/dashboard/"
LMS_INBOX_URL = f"{LMS_BASE}/messages/inbox"
LMS_ASSIGN_URL = f"{LMS_BASE}/pages/calendarassignment"
LMS_MYCLASS_URL = f"{LMS_BASE}/pages/myclass"

CHECK_INTERVAL_SECONDS = 1 * 60 * 60 

# Data Modules

@dataclass
class ClassInfo:
    group_id: str
    name: str
    time_str: str


@dataclass
class UserData:
    username: Optional[str] = None
    password: Optional[str] = None
    full_name: Optional[str] = None
    session: Optional[requests.Session] = None
    logged_in: bool = False
    state: str = "IDLE"  # IDLE / WAITING_CREDENTIALS
    seen_assignments: Set[str] = field(default_factory=set)
    seen_group_posts: Dict[str, Set[str]] = field(default_factory=dict)
    classes: List[ClassInfo] = field(default_factory=list)


# chat_id -> UserData
USERS: Dict[int, UserData] = {}

# Telegram Tools

def load_users_db():
    if not os.path.exists(USERS_DB_FILE):
        return {}
    try:
        with open(USERS_DB_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}

def save_users_db(db):
    try:
        with open(USERS_DB_FILE, "w", encoding="utf-8") as f:
            json.dump(db, f, ensure_ascii=False, indent=2)
    except Exception as e:
        print("ERROR saving users DB:", e)


from telegram import InlineKeyboardButton, InlineKeyboardMarkup

def main_menu_keyboard(user: UserData):
    """
    منوی اصلی بر اساس وضعیت لاگین:
    - اگر لاگین نیست: فقط دکمه ورود
    - اگر لاگین هست: منوی کامل + دکمه خروج
    """
    if not user.logged_in:
        keyboard = [
            [InlineKeyboardButton("🔑 ورود", callback_data="login")],
        ]
    else:
        keyboard = [
            [InlineKeyboardButton("📨 پیام‌های جدید", callback_data="messages")],
            [InlineKeyboardButton("📝 تکالیف", callback_data="assignments")],
            [InlineKeyboardButton("📚 کلاس‌های من", callback_data="my_classes")],
            [InlineKeyboardButton("🚪 خروج", callback_data="logout")],
        ]

    return InlineKeyboardMarkup(keyboard)


def get_class_name_from_group_page(user: UserData, group_id: str) -> str:
    """
    اگر از myclass اسم کلاس رو نتونستیم بگیریم، از خود صفحه /group/<id> بخونیم.
    """
    if not user.session:
        return f"کلاس {group_id}"

    url = f"{LMS_BASE}/group/{group_id}"
    r = user.session.get(url, timeout=10)
    doc = html.fromstring(r.text)

    name_nodes = doc.xpath('//h2[contains(@class,"classtitle")]/text()')
    name = "".join(t.strip() for t in name_nodes if t.strip())
    return name or f"کلاس {group_id}"


def get_or_create_user(chat_id: int) -> UserData:
    if chat_id not in USERS:
        USERS[chat_id] = UserData()
    return USERS[chat_id]


def lms_login(user: UserData) -> bool:
    """
    لاگین به lms.ui.ac.ir بر اساس فرم واقعی:
    <form action="/login" method="post"> ... username, password, remember, return_url ...

    معیار موفقیت: وجود هدر topmen در صفحه داشبورد بعد از لاگین.
    """

    s = requests.Session()
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/120.0.0.0 Safari/537.36"
        )
    }

    login_url = LMS_LOGIN_URL          # https://lms.ui.ac.ir/login
    home_url = LMS_HOME_URL            # https://lms.ui.ac.ir/pages/dashboard/

    try:
        r = s.get(login_url, headers=headers, timeout=20)
    except Exception as e:
        print("LOGIN GET ERROR:", e)
        return False

    payload = {
        "username": user.username,
        "password": user.password,
        "remember": "1",
        "return_url": "",
    }

    try:
        r2 = s.post(
            login_url,
            data=payload,
            headers=headers,
            timeout=20,
            allow_redirects=True,
        )
    except Exception as e:
        print("LOGIN POST ERROR:", e)
        return False

    try:
        r3 = s.get(home_url, headers=headers, timeout=20)
    except Exception as e:
        print("LOGIN HOME ERROR:", e)
        return False

    doc_home = html.fromstring(r3.text)

    try:
        with open("debug_home_after_login.html", "w", encoding="utf-8") as f:
            f.write(r3.text)
    except Exception:
        pass

    topmen_nodes = doc_home.xpath('//*[@id="topmen"]')
    if not topmen_nodes:
        print("LOGIN FAILED: no topmen found on dashboard")
        return False

    name_nodes = doc_home.xpath(
        '//*[@id="topmen"]//td[contains(@class,"hidden-xs") and contains(@class,"hidden-sm")]//span/text()'
    )
    clean_names = [n.strip() for n in name_nodes if n.strip()]
    print("DEBUG name_nodes:", clean_names)

    if clean_names:
        full_name = clean_names[0] 
    else:
        full_name = user.username or "کاربر"

    user.session = s
    user.full_name = full_name
    user.logged_in = True
    return True





def fetch_assignments(user: UserData):
    """
    لیست تمرین‌ها از صفحه calendarassignment.
    خروجی: دوتا لیست جدا: upcoming و past
    """
    if not user.session:
        return {"upcoming": [], "past": []}

    r = user.session.get(LMS_ASSIGN_URL, timeout=10)
    doc = html.fromstring(r.text)

    upcoming = []
    past = []

    past_lis = doc.xpath(
        '//li[contains(@class,"fadeInUp-animation") and contains(@class,"past")]'
    )

    upcoming_lis = doc.xpath(
        '//li[contains(@class,"fadeInUp-animation") and not(contains(@class,"past"))]'
    )

    def parse_li(li):
        title_nodes = li.xpath('.//div/div/span/a/text()')
        if not title_nodes:
            title_nodes = li.xpath('.//a/text()')
        title = title_nodes[0].strip() if title_nodes else "بدون عنوان"

        deadline_nodes = li.xpath('.//table/tbody/tr/td[2]/span[2]//text()')
        deadline = "".join(t.strip() for t in deadline_nodes if t.strip())
        if not deadline:
            deadline = "نامشخص"

        key = f"{title}|||{deadline}"
        return {"key": key, "title": title, "deadline": deadline}

    for li in upcoming_lis:
        upcoming.append(parse_li(li))

    for li in past_lis:
        past.append(parse_li(li))

    return {"upcoming": upcoming, "past": past}

def fetch_notifications(user: UserData):
    """
    اعلان‌های نخوانده از https://lms.ui.ac.ir/activity/notifications
    خروجی: لیست دیکشنری:
    {text: متن دکمه، group_id: '117531'}
    """
    if not user.session:
        return []

    url = f"{LMS_BASE}/activity/notifications"
    r = user.session.get(url, timeout=10)
    doc = html.fromstring(r.text)

    items = []

    notifs = doc.xpath('//*[contains(@class, "notifications_unread")]')

    for n in notifs:
        # span.notification_item_general
        span_nodes = n.xpath('.//span[contains(@class,"notification_item_general")]')
        if not span_nodes:
            continue
        span = span_nodes[0]

        full_text = " ".join(span.itertext()).strip()

        # Link Class: <a class="feed_item_username wp_init" href="/group/117531">
        group_a = span.xpath('.//a[contains(@class,"feed_item_username")]/@href')
        if not group_a:
            continue
        href = group_a[0]  # مثل /group/117531
        if "/group/" not in href:
            continue
        group_id = href.split("/group/")[-1].split("/")[0]

        items.append({
            "text": full_text,
            "group_id": group_id,
        })

    return items

def fetch_assignment_reply_links(user: UserData, group_id: str):
    """
    می‌ره صفحه https://lms.ui.ac.ir/group/<group_id>
    و لینک‌های ارسال پاسخ رو پیدا می‌کنه.
    خروجی: لیست URL کامل.
    """
    if not user.session:
        return []

    url = f"{LMS_BASE}/group/{group_id}"
    r = user.session.get(url, timeout=10)
    doc = html.fromstring(r.text)

    links = doc.xpath(
        '//*[contains(@class,"wall-action-item")]'
        '//a[contains(@class,"assignbutt") and contains(@href,"/assignment/sendreplay/")]/@href'
    )

    full_links = []
    for href in links:
        if not href.startswith("http"):
            full_links.append(f"{LMS_BASE}{href}")
        else:
            full_links.append(href)

    return full_links


def fetch_new_group_posts(user: UserData) -> List[str]:
    """
    همه کلاس‌های کاربر رو چک می‌کنه و فقط پست‌هایی که تاریخ‌شون = امروز شمسیه رو می‌فرسته.
    """
    if not user.session or not user.classes:
        return []

    out_messages: List[str] = []
    today_prefix = get_today_jalali_prefix()  # مثلا '۲۱ مهر ۰۴'

    for c in user.classes:
        group_url = f"{LMS_BASE}/group/{c.group_id}"
        r = user.session.get(group_url, timeout=10)
        doc = html.fromstring(r.text)

        posts = doc.xpath('//*[starts-with(@id, "item-")]')

        seen_for_group = user.seen_group_posts.setdefault(c.group_id, set())

        for p in posts:
            pid = p.get("id", "")
            if not pid or pid in seen_for_group:
                continue

            date_nodes = p.xpath('.//span[contains(@class,"timestamp")]/text()')
            date_str = date_nodes[0].strip() if date_nodes else ""

            if not date_str or not date_str.startswith(today_prefix):
                continue

            # متن پست:
            body_nodes = p.xpath('./div[3]//text()')
            body_text = "\n".join([t.strip() for t in body_nodes if t.strip()])

            if not body_text:
                continue

            seen_for_group.add(pid)

            class_name = c.name
            if not class_name or class_name == "کلاس بدون نام":
                class_name = get_class_name_from_group_page(user, c.group_id)

            out_messages.append(
                f"🧾 پیام جدید در کلاس {class_name} (کد {c.group_id}):\n\n{body_text}"
            )


    return out_messages


def fetch_my_classes(user: UserData) -> List[ClassInfo]:
    """
    از /pages/myclass لیست کلاس‌ها را می‌خواند.
    خروجی: لیست ClassInfo شامل group_id, name, time_str
    """
    if not user.session:
        return []

    r = user.session.get(LMS_MYCLASS_URL, timeout=10)
    doc = html.fromstring(r.text)

    results: List[ClassInfo] = []

    container_nodes = doc.xpath('//*[@id="profile_groups"]')
    if not container_nodes:
        return []

    container = container_nodes[0]

    anchors = container.xpath('.//a[contains(@href, "/group/")]')

    for a in anchors:
        href = a.get("href", "")
        if "/group/" not in href:
            continue

        group_id = href.split("/group/")[-1].split("/")[0].strip()

        # Class Name
        # //*[@id="profile_groups"]/a[1]/div/table/tbody/tr[2]/td[1]/h2
        name_nodes = a.xpath('.//table/tbody/tr[2]/td[1]/h2/text()')
        name = "".join(t.strip() for t in name_nodes if t.strip()) or "کلاس بدون نام"

        # Class Time
        # //*[@id="profile_groups"]/a[1]/div/table/tbody/tr[3]/td/span/text()
        time_nodes = a.xpath('.//table/tbody/tr[3]/td/span//text()')
        time_text = " ".join(t.strip() for t in time_nodes if t.strip()) or "زمان نامشخص"

        results.append(ClassInfo(group_id=group_id, name=name, time_str=time_text))

    return results


# Telegram Handlers

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = get_or_create_user(chat_id)

    rec = USERS_DB.get(str(chat_id))
    if rec and not user.logged_in:
        user.username = rec.get("username")
        user.password = rec.get("password")
        user.full_name = rec.get("full_name")
        if user.username and user.password:
            print(f"AUTOLOGIN try for chat {chat_id} as {user.username}")
            ok = lms_login(user)
            print("AUTOLOGIN result:", ok)

    if user.logged_in:
        greet = f"{user.full_name} دوباره خوش اومدی 👋"
        await update.message.reply_text(
            greet,
            reply_markup=main_menu_keyboard(user),
        )
    else:
        await update.message.reply_text(
            "سلام، اول با دکمه 🔑 ورود لاگین کن.",
            reply_markup=main_menu_keyboard(user),
        )




async def handle_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    query = update.callback_query
    await query.answer()
    chat_id = query.message.chat_id
    user = get_or_create_user(chat_id)

    data = query.data

    if data == "login":
        user.state = "WAITING_CREDENTIALS"
        await query.message.reply_text(
            "یوزرنیم و پسورد LMS رو این‌شکلی بفرست:\n\nusername,password"
        )

    elif data == "messages":
        if not user.logged_in:
            await query.message.reply_text("اول باید وارد بشی (دکمه 🔑 ورود).")
            return

        await query.message.reply_text("دارم اعلان‌هات رو میارم...")

        notifs = fetch_notifications(user)

        if not notifs:
            await query.message.reply_text("اعلان نخوانده‌ای نداری.")
            return

        from telegram import InlineKeyboardButton, InlineKeyboardMarkup

        keyboard = []
        for n in notifs:
            # callback_data = notif:<group_id>
            keyboard.append(
                [InlineKeyboardButton(n["text"], callback_data=f"notif:{n['group_id']}")]
            )

        await query.message.reply_text(
            "📣 اعلان‌های نخوانده:",
            reply_markup=InlineKeyboardMarkup(keyboard),
        )


    elif data == "assignments":
        if not user.logged_in:
            await query.message.reply_text("اول باید وارد بشی (دکمه 🔑 ورود).")
            return

        await query.message.reply_text("دارم تمرین‌هاتو میارم...")

        assigns = fetch_assignments(user)

        upcoming = assigns.get("upcoming", [])
        past = assigns.get("past", [])

        if upcoming:
            lines = []
            for a in upcoming:
                lines.append(f"📝 {a['title']}\n⏰ مهلت: {a['deadline']}")
            await query.message.reply_text("✅ تکالیف باز:\n\n" + "\n\n".join(lines))
        else:
            await query.message.reply_text("✅ تکلیف بازی نداری.")

        if past:
            lines = []
            for a in past:
                lines.append(f"🕒 {a['title']}\n⏰ مهلت: {a['deadline']}")
            await query.message.reply_text("⛔️ تکالیف گذشته:\n\n" + "\n\n".join(lines))
        else:
            await query.message.reply_text("⛔️ تکلیف گذشته‌ای هم برات ثبت نشده.")

    elif data.startswith("notif:"):
        if not user.logged_in:
            await query.message.reply_text("اول باید وارد بشی (دکمه 🔑 ورود).")
            return

        group_id = data.split(":", 1)[1]

        await query.message.reply_text(f"دارم می‌گردم ببینم تو کلاس {group_id} چه تکلیفی هست...")

        links = fetch_assignment_reply_links(user, group_id)

        if not links:
            await query.message.reply_text("لینک «ارسال پاسخ» پیدا نکردم.")
        else:
            for link in links:
                await query.message.reply_text(f"لینک ارسال پاسخ:\n{link}")


    elif data == "my_classes":
        if not user.logged_in:
            await query.message.reply_text("اول باید وارد بشی (دکمه 🔑 ورود).")
            return
        classes = fetch_my_classes(user)
        user.classes = classes
        if not classes:
            await query.message.reply_text("کلاسی پیدا نشد.")
        else:
            lines = []
            for c in classes:
                lines.append(f"🏫 {c.name}\n⏰ {c.time_str}\nکد کلاس: {c.group_id}")
            await query.message.reply_text("\n\n".join(lines))

    elif data == "login":
        user.state = "WAITING_CREDENTIALS"
        await query.message.reply_text("یوزرنیم و پسوردت رو این شکلی بفرست:\nusername,password")


    elif data == "logout":
        user.logged_in = False
        user.session = None
        user.classes = []
        user.seen_assignments.clear()
        user.seen_group_posts.clear()

        await query.message.reply_text(
            "از LMS خارج شدی. برای ورود دوباره دکمه 🔑 ورود رو بزن.",
            reply_markup=main_menu_keyboard(user),
        )
        


async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    chat_id = update.effective_chat.id
    user = get_or_create_user(chat_id)
    text = (update.message.text or "").strip()

    if user.state == "WAITING_CREDENTIALS":
        try:
            username, password = [x.strip() for x in text.split(",", 1)]
        except ValueError:
            await update.message.reply_text("فرمت اشتباهه. این‌جوری بفرست:\nusername,password")
            return

        user.username = username
        user.password = password

        await update.message.reply_text("دارم وارد LMS می‌شم...")

        ok = lms_login(user)
        if not ok:
            user.logged_in = False
            await update.message.reply_text("ورود ناموفق. یوزر/پسورد یا ساختار LMS تغییر کرده.")
            return

        user.state = "IDLE"

        USERS_DB[str(chat_id)] = {
            "username": user.username,
            "password": user.password,
            "full_name": user.full_name,
        }
        save_users_db(USERS_DB)

        greet = f"{user.full_name} خوش اومدی داش 👋"
         

        await update.message.reply_text(
            greet,
            reply_markup = main_menu_keyboard(user),
        )
        return




def schedule_jobs_for_user(app, chat_id: int):
    app.job_queue.run_repeating(
        check_assignments_job,
        interval=CHECK_INTERVAL_SECONDS,
        first=10,
        data={"chat_id": chat_id},
        name=f"assign_{chat_id}",
    )
    app.job_queue.run_repeating(
        check_groups_job,
        interval=CHECK_INTERVAL_SECONDS,
        first=20,
        data={"chat_id": chat_id},
        name=f"group_{chat_id}",
    )

def ensure_logged_in(chat_id: int, user: UserData) -> bool:
    """
    مطمئن می‌شه یوزر برای LMS لاگین هست.
    اگر سشن نداره یا logged_in=False بود:
      - از USERS_DB یوزرنیم/پسورد رو می‌خونه
      - دوباره lms_login رو صدا می‌زنه
    """
    if user.logged_in and user.session is not None:
        return True

    rec = USERS_DB.get(str(chat_id))
    if not rec:
        print(f"ensure_logged_in: no record in USERS_DB for chat {chat_id}")
        return False

    user.username = rec.get("username")
    user.password = rec.get("password")
    user.full_name = rec.get("full_name")

    if not user.username or not user.password:
        print(f"ensure_logged_in: missing username/password for chat {chat_id}")
        return False

    ok = lms_login(user)
    print(f"ensure_logged_in: relogin for chat {chat_id} -> {ok}")
    return ok


async def check_assignments_job(context: ContextTypes.DEFAULT_TYPE):
    chat_id = context.job.data["chat_id"]
    user = get_or_create_user(chat_id)
    if not ensure_logged_in(chat_id, user):
        return

    assigns = fetch_assignments(user)
    new_texts = []
    for a in assigns:
        if a["key"] not in user.seen_assignments:
            user.seen_assignments.add(a["key"])
            new_texts.append(f"🆕 تمرین جدید:\n{a['title']}\n⏰ مهلت: {a['deadline']}")

    for t in new_texts:
        await context.bot.send_message(chat_id=chat_id, text=t)


async def check_groups_job(context: ContextTypes.DEFAULT_TYPE):
    chat_id = context.job.data["chat_id"]
    user = get_or_create_user(chat_id)
    if not ensure_logged_in(chat_id, user):
        return

    if not user.classes:
        user.classes = fetch_my_classes(user)

    msgs = fetch_new_group_posts(user)
    for m in msgs:
        await context.bot.send_message(chat_id=chat_id, text=m)


# main

if __name__ == "__main__":
    app = ApplicationBuilder().token(BOT_TOKEN).build()

    app.add_handler(CommandHandler("start", start))
    app.add_handler(CallbackQueryHandler(handle_callback))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    print("Bot started...")
    app.run_polling()
