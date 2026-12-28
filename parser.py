import json
import os
import random
import re
import time
from datetime import datetime
from bs4 import BeautifulSoup
import feedparser
import requests
import trafilatura

print(f"[{time.strftime('%H:%M:%S')}] Запуск парсера v5.2 "
      "(3 поста / 2 часа, приоритет русских, фильтр желтухи, картинки)...")

RSS_FEEDS = [
    "https://www.rap-up.com/feed/",
    "https://pagesix.com/feed/",
    "https://people.com/feed/",
    "https://www.fashiongonerogue.com/feed/",
    "https://www.harpersbazaar.com/rss/all.xml/",
    "https://www.reddit.com/r/popculturechat/.rss",
    "https://www.reddit.com/r/Fauxmoi/.rss",
]

TG_CHANNELS = [
    "https://t.me/s/superru",
    "https://t.me/s/spletnik_ru",
    "https://t.me/s/peopletalkru",
    "https://t.me/s/thevoicemag",
]

POLITICS_STOP_WORDS = [
    "trump", "biden", "harris", "vance", "obama", "senate", "congress",
    "election", "white house", "republican", "democrat", "ukraine",
    "russia", "putin", "zelensky", "israel", "gaza", "palestine", "nato",
    "parliament", "prime minister", "sanctions", "tariff", "pentagon",
    "governor", "mayor", "трамп", "байден", "выборы", "сенат", "конгресс",
    "санкции", "митинг", "депутат", "госдума", "министр", "президент",
    "правительство", "законопроект",
]

ADS_STOP_WORDS = [
    "black friday", "cyber monday", "promo code", "discount", "best deals",
    "gift guide", "shop now", "affiliate", "sponsored", "must-have",
    "on sale", "save up to", "черная пятница", "чёрная пятница", "скидки",
    "распродажа", "промокод", "erid", "реклама", "партнерский", "партнёрский",
    "подборка товаров", "купить со скидкой", "акция", "салон красоты",
    "записаться на", "как выбрать", "твердый гель", "твёрдый гель",
]

FOREIGN_AGENTS_STOP = [
    "пугачева", "пугачёва", "галкин", "макаревич", "гребенщиков", "земфира",
    "оксимирон", "oxxxymiron", "моргенштерн", "morgenshtern", "нойз", "noize mc",
    "монеточка", "дудь", "собчак", "ивлеева", "блиновская", "шац", "лазарева",
    "белый", "панин", "смольянинов", "хаматова", "белый", "литвинова",
    "поперечный", "фейс", "face", "фараон", "kizaru", "кизару", "instasamka",
    "инстасамка", "милохин", "даня милохин", "акунин", "быков", "невзоров",
    "кац", "варламов", "шульман",
]

# Желтуха: кликбейт, жуткие детали, секс-скандалы, наркотики, неподтвержденные
# смерти и т.п. Проверяются как подстроки/регэкспы в is_yellow_press().
YELLOW_PRESS_PATTERNS = [
    r"шок[!?\s*.]|шокирующ",
    r"жутк",
    r"страшн",
    r"\bтруп",
    r"изнасил",
    r"секс[- ]скандал",
    r"сексуальн\w* насил",
    r"интим",
    r"обнаженн",
    r"\bгол(ая|ую|ое|ые|ом|ым|ой)\b",
    r"раздет",
    r"топлес",
    r"наркотик",
    r"употреблял\w*\s(наркот|веществ)",
    r"сгорел(а)?\s(заживо|насмерть)",
    r"заживо",
    r"зарезал",
    r"самоубий",
    r"покончил(а)?\sс\sсобой",
    r"повесил(а)?сь",
    r"убил(а)?\s(свою|своего|жену|мужа|ребен|ребён)",
    r"сект",
    r"издевательств",
    r"жесток",
    r"погиб(ла|)",
    r"смертельн",
    r"трупн",
    r"кров(ав|ь) в",
]

HISTORY_FILE = "posted.json"
MAX_HISTORY = 400
BATCH_LIMIT = 3          # 3 публикации за один запуск
STEP_DELAY = 2400        # шаг 40 минут: посты через +40/+80/+120 минут
# Workflow на GitHub Actions запускается по крону каждые 2 часа,
# поэтому за каждые 2 часа выходит ровно 3 поста.

GEMINI_API_KEY = os.environ.get("GEMINI_API_KEY")
VK_TOKEN = os.environ.get("VK_TOKEN")          # групповой токен — для wall.post
# Пользовательский токен (scope: photos, wall) — НУЖЕН для загрузки картинок.
# Групповой токен метод photos.getWallUploadServer не поддерживает (ошибка 27).
VK_USER_TOKEN = os.environ.get("VK_USER_TOKEN") or VK_TOKEN
RAW_GROUP_ID = os.environ.get("VK_GROUP_ID", "").lstrip("-")


def clean_token(token):
    """Убирает префикс 'access_token=' и лишние пробелы из вставленного токена."""
    if not token:
        return token
    token = token.strip()
    if token.lower().startswith("access_token="):
        token = token[len("access_token="):].strip()
    return token


VK_TOKEN = clean_token(VK_TOKEN)
VK_USER_TOKEN = clean_token(VK_USER_TOKEN)


def mask_token(token):
    """Маскирует токен для диагностики: видно только начало и формат."""
    if not token:
        return "НЕ ЗАДАН"
    kind = (
        "пользовательский (vk1.a.*)"
        if token.startswith("vk1.a.")
        else "групповой/сервисный"
    )
    return f"{token[:10]}...({kind}, длина {len(token)})"


print(
    "Диагностика токенов ВК: "
    f"VK_USER_TOKEN = {mask_token(VK_USER_TOKEN)} | "
    f"VK_TOKEN = {mask_token(VK_TOKEN)}"
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "ru-RU,ru;q=0.9,en-US;q=0.8,en;q=0.7",
}


def load_history():
    if not os.path.exists(HISTORY_FILE):
        return []
    try:
        with open(HISTORY_FILE, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return []


def save_history(history):
    with open(HISTORY_FILE, "w", encoding="utf-8") as f:
        json.dump(history[-MAX_HISTORY:], f, ensure_ascii=False, indent=2)


def contains_stop_words(text):
    lower_text = text.lower()
    for word in POLITICS_STOP_WORDS + ADS_STOP_WORDS + FOREIGN_AGENTS_STOP:
        if word in lower_text:
            return word
    return None


def is_yellow_press(text):
    lower_text = text.lower()
    for pattern in YELLOW_PRESS_PATTERNS:
        if re.search(pattern, lower_text):
            return pattern
    return None


def fetch_page(url):
    """Скачивает страницу и возвращает (html_text, BeautifulSoup) или (None, None)."""
    try:
        resp = requests.get(url, headers=HEADERS, timeout=15)
        if resp.status_code != 200:
            return None, None
        return resp.text, BeautifulSoup(resp.text, "html.parser")
    except Exception as e:
        print(f"Ошибка при скачивании страницы {url}: {e}")
        return None, None


def fetch_full_article(url):
    html, soup = fetch_page(url)
    if not html:
        return None

    full_text = trafilatura.extract(
        html, include_comments=False, include_tables=False, no_fallback=False
    )

    if not full_text and soup:
        paragraphs = [
            p.get_text(" ", strip=True)
            for p in soup.find_all("p")
            if len(p.get_text(strip=True)) > 40
        ]
        full_text = "\n\n".join(paragraphs)

    return full_text


def fetch_og_image(url):
    """Достает og:image / twitter:image со страницы статьи (запасной вариант)."""
    _, soup = fetch_page(url)
    if not soup:
        return None
    meta = (
        soup.find("meta", property="og:image")
        or soup.find("meta", attrs={"name": "twitter:image"})
    )
    if meta and meta.get("content"):
        return meta["content"].strip()
    return None


def normalize_image_url(url):
    if not url:
        return None
    url = url.strip()
    if url.startswith("//"):
        url = "https:" + url
    if url.startswith("data:") or url.startswith("blob:"):
        return None
    return url


def extract_image_from_entry(entry):
    """Картинка из RSS-записи (media, enclosure или первая <img> в summary)."""
    for key in ("media_content", "media_thumbnail", "enclosures"):
        for m in entry.get(key) or []:
            url = normalize_image_url(m.get("url") or m.get("href") or "")
            if url:
                return url
    summary = entry.get("summary", "") or ""
    if summary:
        soup = BeautifulSoup(summary, "html.parser")
        img = soup.find("img")
        if img and img.get("src"):
            return normalize_image_url(img["src"])
    return None


def extract_image_from_tg(msg):
    """Картинка из Telegram-поста (background-image у photo / photo_wrap)."""
    for sel in (".tgme_widget_message_photo", ".tgme_widget_message_photo_wrap"):
        el = msg.select_one(sel)
        if el:
            found = re.findall(r"url\('([^']+)'\)", el.get("style", ""))
            if found:
                # при нескольких вариантах (1x, 2x) последний — самый большой
                return normalize_image_url(found[-1])
    return None


def download_image(url):
    """Скачивает картинку. Возвращает байты или None (тогда пост выйдет без нее)."""
    url = normalize_image_url(url)
    if not url:
        return None
    try:
        resp = requests.get(url, headers=HEADERS, timeout=20)
        if resp.status_code != 200:
            return None
        ctype = resp.headers.get("Content-Type", "").lower()
        if not ctype.startswith("image/"):
            return None
        data = resp.content
        if len(data) < 3000 or len(data) > 10 * 1024 * 1024:
            return None
        return data
    except Exception as e:
        print(f"Не удалось скачать картинку ({url[:60]}...): {e}")
        return None


def process_with_gemini(raw_title, full_text, is_russian=False):
    if not GEMINI_API_KEY:
        print("GEMINI_API_KEY не задан!")
        return None

    url = (
        "https://generativelanguage.googleapis.com/v1beta/models/"
        f"gemini-3.5-flash-lite:generateContent?key={GEMINI_API_KEY}"
    )

    task_lang = (
        "Перепиши своими словами (рерайт) русскую новость, убрав упоминания "
        "исходного телеграм-канала."
        if is_russian
        else "Переведи и адаптируй исходную статью на английском языке."
    )

    prompt = (
        "Ты — строгий главный редактор развлекательного паблика ВКонтакте о "
        "звездах, шоу-бизнесе, моде и бьюти.\n"
        f"{task_lang}\n\n"
        f"Заголовок: {raw_title}\n"
        f"Текст материала:\n{full_text[:6000]}\n\n"
        "ВЫПОЛНИ ВСЕ ПРОВЕРКИ И ВЕРНИ ОТВЕТ СТРОГО В ФОРМАТЕ JSON:\n\n"
        "1. ЖЕСТКИЙ ФИЛЬТР (если сработал хоть один пункт — верни ТОЛЬКО "
        '{"skip": true, "reason": "причина"}):\n'
        "- ПОЛИТИКА: выборы, президенты, министры, законы, войны, санкции, "
        "митинги или политические высказывания звезд.\n"
        "- РЕКЛАМА, СКИДКИ И НАТИВНЫЕ СОВЕТЫ: Черная пятница, распродажи, "
        "промокоды, подборки покупок, обзоры баночек, скрытая реклама салонов "
        "или процедур (вроде «как выбрать гель для ногтей», «5 советов по уходу»). "
        "Пропускай материал, если в нем НЕТ живого новостного события (инфоповода)!\n"
        "- ЖЕЛТУХА (запрещена!): кликбейтные сенсации и «шок-контент», "
        "неподтвержденные слухи о смертях и болезнях, интимные подробности и "
        "секс-скандалы, жуткие детали происшествий и криминала, расследования "
        "о наркотиках, инсинуации о личной жизни без фактов. Оставляй только "
        "честные новости о событиях: релизы, концерты, свадьбы, проекты, "
        "подтвержденные заявления звезд и их представителей.\n"
        "- НЕГАТИВНЫЕ ПЕРСОНЫ И ИНОАГЕНТЫ (для российских звезд): пропускай "
        "иноагентов, уехавших со скандалами артистов и блогеров с токсичной "
        "репутацией. Оставляй только новости про любимых и уважаемых в России "
        "звезд (Юра Борисов, Полина Гагарина, Сергей Лазарев, Ирина Шейк, "
        "Люся Чеботина, Баста, Zivert, Милош Бикович, Светлана Ходченкова и др.) "
        "или зарубежных знаменитостей.\n\n"
        "2. ТЕКСТ ПОСТА (если материал прошел все фильтры):\n"
        "- Пиши простыми, живыми, естественными русскими словами.\n"
        "- Избегай канцелярита и дословной кальки с английского.\n"
        "- Тон подстраивай под событие: громкие новости шоу-бизнеса — живо и с "
        "подробностями; смерть или болезнь звезды (только если новость "
        "подтверждена официально) — сдержанно и уважительно; мода, выходы в "
        "свет или музыка (Rap-Up и др.) — стильно и легко.\n"
        "- Передай ВСЕ ключевые факты целиком без обрывов на полуслове. "
        "Объем: 800–1600 символов, 3–4 абзаца. Без Markdown-разметки (** или #).\n\n"
        "3. ХЕШТЕГИ:\n"
        "- Сгенерируй строго от 10 до 12 релевантных хештегов ИЗ САМОЙ СТАТЬИ "
        "(имена знаменитостей на русском и английском, бренды, фильмы/треки, "
        "ключевые события и рубрика) через пробел.\n\n"
        "Формат JSON ответа:\n"
        '{"skip": false, "title": "Заголовок на русском без кавычек", '
        '"body": "Полный текст поста на русском с абзацами", '
        '"hashtags": "#тег1 #тег2 #тег3 #тег4 #тег5 #тег6 #тег7 #тег8 #тег9 #тег10"}'
    )

    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {
            "responseMimeType": "application/json",
            "temperature": 0.65,
        },
    }

    for attempt in range(1, 4):
        try:
            print(
                f"[{time.strftime('%H:%M:%S')}] Обработка в Gemini "
                f"(попытка {attempt}/3)..."
            )
            resp = requests.post(url, json=payload, timeout=40)
            if resp.status_code == 200:
                data = resp.json()
                candidates = data.get("candidates", [])
                if candidates:
                    parts = candidates[0].get("content", {}).get("parts", [])
                    if parts:
                        raw_out = parts[0].get("text", "").strip()
                        raw_out = re.sub(r"^```json\s*|\s*```$", "", raw_out).strip()
                        return json.loads(raw_out)
            else:
                print(f"Ошибка Gemini API {resp.status_code}: {resp.text[:200]}")
        except Exception as e:
            print(f"Сбой при обработке ответа Gemini: {e}")
        time.sleep(3)

    return None


def upload_vk_photo(image_bytes):
    """Загружает фото на стену группы. Возвращает 'photo<owner>_<id>' или None."""
    if not VK_USER_TOKEN or not RAW_GROUP_ID:
        return None

    try:
        # 1. Получаем адрес сервера загрузки (нужен ПОЛЬЗОВАТЕЛЬСКИЙ токен!)
        res = requests.get(
            "https://api.vk.com/method/photos.getWallUploadServer",
            params={
                "group_id": RAW_GROUP_ID,
                "access_token": VK_USER_TOKEN,
                "v": "5.199",
            },
            timeout=15,
        ).json()
        if "error" in res:
            if res["error"].get("error_code") == 27:
                print(
                    "Загрузка картинок недоступна: токен групповой. "
                    "Для фото нужен ПОЛЬЗОВАТЕЛЬСКИЙ токен — задайте секрет "
                    "VK_USER_TOKEN (scope: photos, wall), см. инструкцию. "
                    "Посты продолжат выходить без картинок."
                )
            else:
                print(f"Ошибка getWallUploadServer: {res['error']}")
            return None
        upload_url = res["response"]["upload_url"]

        # 2. Загружаем файл
        res = requests.post(
            upload_url,
            files={"photo": ("photo.jpg", image_bytes, "image/jpeg")},
            timeout=40,
        ).json()
        server = res.get("server")
        photo = res.get("photo")
        photo_hash = res.get("hash")
        if not server or not photo or not photo_hash:
            print(f"Некорректный ответ загрузки фото ВК: {str(res)[:200]}")
            return None

        # 3. Сохраняем фото на стене
        res = requests.get(
            "https://api.vk.com/method/photos.saveWallPhoto",
            params={
                "group_id": RAW_GROUP_ID,
                "server": server,
                "photo": photo,
                "hash": photo_hash,
                "access_token": VK_USER_TOKEN,
                "v": "5.199",
            },
            timeout=15,
        ).json()
        if "error" in res:
            print(f"Ошибка saveWallPhoto: {res['error']}")
            return None
        saved = res["response"][0]
        return f"photo{saved['owner_id']}_{saved['id']}"
    except Exception as e:
        print(f"Исключение при загрузке фото в ВК: {e}")
        return None


def publish_to_vk(title, body, hashtags, publish_time, image_bytes=None):
    if not VK_TOKEN or not RAW_GROUP_ID:
        print("Пропуск публикации: нет VK_TOKEN или VK_GROUP_ID.")
        return False

    full_message = f"{title}\n\n{body}\n\n{hashtags}"

    if len(full_message) > 3900:
        trimmed_body = body[:3400].rsplit(".", 1)[0]
        full_message = f"{title}\n\n{trimmed_body}.\n\n{hashtags}"

    post_data = {
        "owner_id": -int(RAW_GROUP_ID),
        "from_group": 1,
        "message": full_message,
        "publish_date": publish_time,
        "access_token": VK_TOKEN,
        "v": "5.199",
    }

    # Пытаемся прикрепить картинку; не получилось — публикуем без нее.
    attachment = None
    if image_bytes:
        attachment = upload_vk_photo(image_bytes)
        if attachment:
            post_data["attachments"] = attachment
            print(f"Картинка прикреплена ({attachment}).")
        else:
            print("Картинку прикрепить не удалось — публикуем без нее.")

    try:
        res = requests.post(
            "https://api.vk.com/method/wall.post", data=post_data, timeout=15
        ).json()
        if "error" in res:
            print(f"Ошибка ВК wall.post: {res['error']}")
            return False

        post_id = res["response"]["post_id"]
        dt_str = datetime.fromtimestamp(publish_time).strftime("%Y-%m-%d %H:%M")
        with_img = "с картинкой" if attachment else "без картинки"
        print(
            f"[{time.strftime('%H:%M:%S')}] УСПЕХ! Пост ({with_img}, "
            f"ID: {post_id}) в отложке на {dt_str}"
        )
        return True
    except Exception as e:
        print(f"Исключение при отправке в ВК: {e}")
        return False


def collect_rss_candidates(history, seen_urls):
    candidates = []
    for feed_url in RSS_FEEDS:
        print(f"[{time.strftime('%H:%M:%S')}] Чтение RSS: {feed_url}")
        try:
            resp = requests.get(feed_url, headers=HEADERS, timeout=15)
            feed = feedparser.parse(resp.content)
            for entry in feed.entries[:5]:
                raw_link = entry.get("link", "")
                link = raw_link.split("#")[0].split("?")[0].strip()
                title = entry.get("title", "").strip()
                summary = entry.get("summary", "")

                if not link or link in seen_urls:
                    continue

                check_text = f"{title} {summary}"
                bad_word = contains_stop_words(check_text)
                if bad_word:
                    print(f"  [Стоп-слово '{bad_word}'] Пропуск: {title[:55]}...")
                    seen_urls.add(link)
                    history.append(link)
                    continue

                yellow = is_yellow_press(check_text)
                if yellow:
                    print(f"  [Желтуха '{yellow}'] Пропуск: {title[:55]}...")
                    seen_urls.add(link)
                    history.append(link)
                    continue

                seen_urls.add(link)
                candidates.append({
                    "url": link,
                    "title": title,
                    "text": None,
                    "image_url": extract_image_from_entry(entry),
                    "is_russian": False,
                })
        except Exception as e:
            print(f"Ошибка чтения RSS {feed_url}: {e}")
    return candidates


def collect_tg_candidates(history, seen_urls):
    candidates = []
    for tg_url in TG_CHANNELS:
        print(f"[{time.strftime('%H:%M:%S')}] Чтение Telegram: {tg_url}")
        try:
            resp = requests.get(tg_url, headers=HEADERS, timeout=15)
            if resp.status_code != 200:
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            messages = soup.select(".tgme_widget_message_wrap")[-6:]
            for msg in messages:
                link_el = msg.select_one("a.tgme_widget_message_date")
                text_el = msg.select_one(".tgme_widget_message_text")
                if not link_el or not text_el:
                    continue
                post_url = link_el.get("href", "").strip()
                post_text = text_el.get_text("\n", strip=True)
                if not post_url or post_url in seen_urls or len(post_text) < 180:
                    continue

                bad_word = contains_stop_words(post_text)
                if bad_word:
                    print(f"  [Стоп-слово '{bad_word}'] Пропуск TG-поста...")
                    seen_urls.add(post_url)
                    history.append(post_url)
                    continue

                yellow = is_yellow_press(post_text)
                if yellow:
                    print(f"  [Желтуха '{yellow}'] Пропуск TG-поста...")
                    seen_urls.add(post_url)
                    history.append(post_url)
                    continue

                first_line = post_text.split("\n")[0][:90]
                seen_urls.add(post_url)
                candidates.append({
                    "url": post_url,
                    "title": first_line,
                    "text": post_text,
                    "image_url": extract_image_from_tg(msg),
                    "is_russian": True,
                })
        except Exception as e:
            print(f"Ошибка чтения Telegram {tg_url}: {e}")
    return candidates


def run():
    history = load_history()
    seen_urls = set(history)

    # Русские источники собираем первыми — они в приоритете.
    ru_candidates = collect_tg_candidates(history, seen_urls)
    foreign_candidates = collect_rss_candidates(history, seen_urls)
    save_history(history)

    random.shuffle(ru_candidates)
    random.shuffle(foreign_candidates)

    candidates = ru_candidates + foreign_candidates
    print(
        f"[{time.strftime('%H:%M:%S')}] Кандидаты: {len(ru_candidates)} русских, "
        f"{len(foreign_candidates)} зарубежных (всего {len(candidates)})"
    )
    if not candidates:
        return

    published_count = 0

    for item in candidates:
        if published_count >= BATCH_LIMIT:
            break

        url = item["url"]
        raw_title = item["title"]
        is_russian = item["is_russian"]
        image_url = item.get("image_url")
        print(f"\n--- Проверяем материал: {raw_title[:65]} ({url}) ---")

        full_text = item["text"] if item["text"] else fetch_full_article(url)
        if not full_text or len(full_text) < 220:
            print("Текст слишком короткий или страница недоступна, пропуск.")
            history.append(url)
            save_history(history)
            continue

        bad_word = contains_stop_words(full_text[:2000])
        if bad_word:
            print(f"Обнаружено стоп-слово '{bad_word}' в тексте, пропуск.")
            history.append(url)
            save_history(history)
            continue

        yellow = is_yellow_press(full_text[:2000])
        if yellow:
            print(f"Обнаружена желтуха ('{yellow}') в тексте, пропуск.")
            history.append(url)
            save_history(history)
            continue

        result = process_with_gemini(raw_title, full_text, is_russian=is_russian)
        if not result:
            print("Gemini не вернул корректный JSON, попробуем в следующий раз.")
            continue

        if result.get("skip"):
            print(
                "ИИ отфильтровал материал "
                f"(причина: {result.get('reason', 'не подходит')})."
            )
            history.append(url)
            save_history(history)
            continue

        ru_title = result.get("title", "").strip()
        ru_body = result.get("body", "").strip()
        hashtags = result.get("hashtags", "").strip()

        if not ru_title or not ru_body:
            continue

        # Картинка: из источника или og:image статьи. Не скачалась — без нее.
        image_bytes = None
        if not image_url:
            image_url = fetch_og_image(url)
        if image_url:
            image_bytes = download_image(image_url)
        if image_bytes:
            print("Картинка для поста скачана.")
        else:
            print("Картинки нет — пост выйдет без изображения.")

        # 3 публикации каждые 2 часа: +40 мин, +80 мин, +120 мин от запуска.
        publish_time = int(time.time()) + (published_count + 1) * STEP_DELAY
        if publish_to_vk(ru_title, ru_body, hashtags, publish_time, image_bytes):
            published_count += 1
            history.append(url)
            save_history(history)

        time.sleep(3)

    print(f"\n[{time.strftime('%H:%M:%S')}] Готово! В отложке: {published_count}")


if __name__ == "__main__":
    run()
