"""
Оденься по погоде — главный файл приложения.

Здесь вся логика: маршруты Flask, запросы к OpenWeatherMap,
работа с часовыми поясами и формирование рекомендаций по одежде.

Перед запуском нужно задать переменную окружения OWM_API_KEY:
    Windows:  set OWM_API_KEY=ваш_ключ
    Linux:    export OWM_API_KEY="ваш_ключ"

Затем просто:
    python app.py
"""

import json
import logging
import os
from datetime import datetime

import pytz
import requests
from flask import Flask, render_template, redirect, url_for

# ──────────────────────────────────────────────
# Константы
# ──────────────────────────────────────────────

# Ключ берём из переменной окружения — в код его класть нельзя,
# иначе он попадёт в Git и станет публичным. Подробнее в README.
API_KEY = os.environ.get("OWM_API_KEY", "21e0a2cee9478dde405a79c793e810f7")

OWM_URL = "https://api.openweathermap.org/data/2.5/weather"
OWM_FORECAST_URL = "https://api.openweathermap.org/data/2.5/forecast"
REQUEST_TIMEOUT = 8  # таймаут запросов к API, секунды

# ──────────────────────────────────────────────
# Инициализация приложения
# ──────────────────────────────────────────────
import os as _os
_base_dir = _os.path.dirname(_os.path.abspath(__file__))
app = Flask(
    __name__,
    template_folder=_os.path.join(_base_dir, "templates"),
    static_folder=_os.path.join(_base_dir, "static"),
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(levelname)s  %(message)s",
)
logger = logging.getLogger(__name__)

# ──────────────────────────────────────────────
# Загрузка конфигурации городов
# ──────────────────────────────────────────────
CITIES_FILE = os.path.join(os.path.dirname(__file__), "cities.json")

with open(CITIES_FILE, encoding="utf-8") as f:
    CITIES: dict = json.load(f)


# ──────────────────────────────────────────────
# Вспомогательные функции
# ──────────────────────────────────────────────

def get_weather(city_data: dict) -> dict | None:
    """
    Получить данные о погоде через OpenWeatherMap API.

    Args:
        city_data: словарь с ключами lat, lon.

    Returns:
        Словарь с данными OWM или None при ошибке.
    """
    params = {
        "lat": city_data["lat"],
        "lon": city_data["lon"],
        "appid": API_KEY,
        "units": "metric",
        "lang": "ru",
    }
    try:
        response = requests.get(OWM_URL, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        return response.json()
    except requests.exceptions.Timeout:
        logger.error("Таймаут запроса к OWM (lat=%s, lon=%s)", city_data["lat"], city_data["lon"])
    except requests.exceptions.HTTPError as exc:
        logger.error("HTTP-ошибка OWM: %s", exc)
    except requests.exceptions.RequestException as exc:
        logger.error("Ошибка сети: %s", exc)
    return None


def get_local_time(timezone_str: str) -> dict:
    """
    Получить текущее локальное время для заданного часового пояса.

    Args:
        timezone_str: строка часового пояса, напр. «Asia/Vladivostok».

    Returns:
        Словарь с полями time (HH:MM:SS), date, day_period, tz.
    """
    tz = pytz.timezone(timezone_str)
    now = datetime.now(tz)

    hour = now.hour
    if 6 <= hour < 12:
        day_period = "утро"
    elif 12 <= hour < 17:
        day_period = "день"
    elif 17 <= hour < 22:
        day_period = "вечер"
    else:
        day_period = "ночь"

    return {
        "time": now.strftime("%H:%M:%S"),
        "date": now.strftime("%d.%m.%Y"),
        "weekday": _weekday_ru(now.weekday()),
        "day_period": day_period,
        "tz": timezone_str,
    }


def _weekday_ru(weekday: int) -> str:
    """Название дня недели на русском (0 = понедельник)."""
    names = ["Понедельник", "Вторник", "Среда", "Четверг", "Пятница", "Суббота", "Воскресенье"]
    return names[weekday]


def get_forecast(city_data: dict, timezone_str: str) -> list:
    """
    Получить почасовой прогноз начиная с текущего часа на 24 часа вперёд.
    OWM даёт точки каждые 3 ч; интерполируем между ними, затем
    отрезаем всё до начала текущего часа.

    Returns:
        Список из 24 словарей (каждый час, начиная с текущего).
    """
    from datetime import timedelta

    params = {
        "lat": city_data["lat"],
        "lon": city_data["lon"],
        "appid": API_KEY,
        "units": "metric",
        "lang": "ru",
        "cnt": 11,  # 11 × 3 ч = 33 ч — с запасом, чтобы после обрезки осталось 24
    }
    try:
        response = requests.get(OWM_FORECAST_URL, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.RequestException as exc:
        logger.error("Ошибка прогноза: %s", exc)
        return []

    raw = data.get("list", [])
    if len(raw) < 2:
        return []

    tz = pytz.timezone(timezone_str)
    now = datetime.now(tz)
    current_hour = now.replace(minute=0, second=0, microsecond=0)

    # Строим почасовую сетку интерполяцией между 3-часовыми точками
    all_hours = []
    for i in range(len(raw) - 1):
        a, b = raw[i], raw[i + 1]
        t_a = datetime.fromtimestamp(a["dt"], tz=tz)
        for step in range(3):
            frac = step / 3.0
            dt = t_a + timedelta(hours=step)
            src = a if step < 2 else b
            all_hours.append({
                "dt":          dt,
                "time":        dt.strftime("%H:%M"),
                "date":        dt.strftime("%d.%m"),
                "weekday":     _weekday_ru(dt.weekday()),
                "temp":        round(a["main"]["temp"]       + frac * (b["main"]["temp"]       - a["main"]["temp"])),
                "feels_like":  round(a["main"]["feels_like"] + frac * (b["main"]["feels_like"] - a["main"]["feels_like"])),
                "humidity":    round(a["main"]["humidity"]   + frac * (b["main"]["humidity"]   - a["main"]["humidity"])),
                "wind_speed":  round(a["wind"]["speed"]      + frac * (b["wind"]["speed"]      - a["wind"]["speed"])),
                "icon":        _weather_icon(src["weather"][0]["id"]),
                "description": src["weather"][0]["description"].capitalize(),
            })

    # Оставляем только записи начиная с текущего часа
    result = [h for h in all_hours if h["dt"] >= current_hour]

    # Убираем служебное поле dt перед отдачей в шаблон
    for h in result:
        del h["dt"]

    return result[:24]


def get_weekly_forecast(city_data: dict, timezone_str: str) -> list:
    """
    Получить прогноз на 5 дней (группируем 3-часовые точки OWM по дням).
    Сегодняшний день пропускаем — он уже в почасовом блоке.

    Returns:
        Список до 5 словарей: date, weekday, temp_min, temp_max, icon, description.
    """
    params = {
        "lat": city_data["lat"],
        "lon": city_data["lon"],
        "appid": API_KEY,
        "units": "metric",
        "lang": "ru",
        "cnt": 40,  # максимум — 5 суток × 8 точек
    }
    try:
        response = requests.get(OWM_FORECAST_URL, params=params, timeout=REQUEST_TIMEOUT)
        response.raise_for_status()
        data = response.json()
    except requests.exceptions.RequestException as exc:
        logger.error("Ошибка недельного прогноза: %s", exc)
        return []

    tz = pytz.timezone(timezone_str)
    today = datetime.now(tz).date()

    # Группируем по дате
    days: dict = {}
    for item in data.get("list", []):
        dt = datetime.fromtimestamp(item["dt"], tz=tz)
        day = dt.date()
        if day == today:
            continue  # сегодня уже в почасовом блоке
        if day not in days:
            days[day] = {"temps": [], "icons": [], "descriptions": []}
        days[day]["temps"].append(item["main"]["temp"])
        days[day]["icons"].append(item["weather"][0]["id"])
        days[day]["descriptions"].append(item["weather"][0]["description"])

    result = []
    for day in sorted(days.keys()):
        d = days[day]
        # Берём наиболее частый condition_id как главный для дня
        from collections import Counter
        main_id = Counter(d["icons"]).most_common(1)[0][0]
        main_desc = Counter(d["descriptions"]).most_common(1)[0][0].capitalize()
        dt_day = datetime.combine(day, datetime.min.time()).replace(tzinfo=tz)
        result.append({
            "date":     day.strftime("%d.%m"),
            "weekday":  _weekday_ru(dt_day.weekday()),
            "temp_min": round(min(d["temps"])),
            "temp_max": round(max(d["temps"])),
            "icon":     _weather_icon(main_id),
            "description": main_desc,
        })

    return result[:5]


def get_season(timezone_str: str) -> str:
    """
    Определить текущий сезон по местному времени города.

    Returns:
        «зима», «весна», «лето» или «осень».
    """
    tz = pytz.timezone(timezone_str)
    month = datetime.now(tz).month
    if month in (12, 1, 2):
        return "зима"
    if month in (3, 4, 5):
        return "весна"
    if month in (6, 7, 8):
        return "лето"
    return "осень"


def get_movie_quote(temp: float, condition_id: int) -> dict:
    """
    Подобрать цитату из фильма, подходящую под погодные условия.

    Returns:
        Словарь с ключами text (цитата) и movie (фильм).
    """
    # Гроза
    if condition_id < 300:
        quotes = [
            {"text": "Это не просто дождь. Это конец света.", "movie": "Меланхолия (2011)"},
            {"text": "Когда гремит гром, нужно кричать ещё громче.", "movie": "Август: Графство Осейдж (2013)"},
        ]
    # Морось / дождь
    elif condition_id < 600:
        quotes = [
            {"text": "Лучше промокнуть под дождём, чем засохнуть на солнце.", "movie": "Форрест Гамп (1994)"},
            {"text": "Мне нравится дождь. Он смывает всё лишнее.", "movie": "Блейд Раннер (1982)"},
            {"text": "Я видел такие вещи, которым вы не поверите. Атакующие корабли в огне у плеча Ориона... Все эти мгновения исчезнут во времени, как слёзы под дождём.", "movie": "Бегущий по лезвию (1982)"},
        ]
    # Снег
    elif condition_id < 700:
        quotes = [
            {"text": "Снег — это просто дождь, который решил попробовать что-то новое.", "movie": "Хроники Нарнии (2005)"},
            {"text": "Зима — это напоминание о том, что после любого холода приходит тепло.", "movie": "Вечное сияние чистого разума (2004)"},
            {"text": "Отпусти и забудь. Холод меня не берёт.", "movie": "Холодное сердце (2013)"},
        ]
    # Туман / мгла
    elif condition_id < 800:
        quotes = [
            {"text": "В тумане всё выглядит иначе. Может, так оно и есть.", "movie": "Мгла (2007)"},
            {"text": "Иногда туман — это не помеха, а защита.", "movie": "Безмолвный холм (2006)"},
        ]
    # Ясно, жарко
    elif temp >= 28:
        quotes = [
            {"text": "Сегодня слишком жарко, чтобы быть злодеем.", "movie": "Крепкий орешек 3 (1995)"},
            {"text": "Жара — это когда даже тени ищут тень.", "movie": "Однажды в Америке (1984)"},
        ]
    # Ясно, тепло
    elif temp >= 18:
        quotes = [
            {"text": "Жизнь прекрасна. Особенно сегодня.", "movie": "Жизнь прекрасна (1997)"},
            {"text": "В такой день хочется жить вечно.", "movie": "День сурка (1993)"},
            {"text": "Сегодня хороший день. Почему бы не сделать его великим?", "movie": "В погоне за счастьем (2006)"},
        ]
    # Облачно / прохладно
    elif temp >= 8:
        quotes = [
            {"text": "Пасмурные дни — лучшие дни для размышлений.", "movie": "Достать ножи (2019)"},
            {"text": "Серость — это не отсутствие цвета, это его ожидание.", "movie": "Плезантвиль (1998)"},
        ]
    # Холодно
    elif temp >= -10:
        quotes = [
            {"text": "Зима пришла.", "movie": "Игра престолов (2011)"},
            {"text": "Холод — это просто тепло, которое ещё не добралось до тебя.", "movie": "Выживший (2015)"},
        ]
    # Экстремальный мороз
    else:
        quotes = [
            {"text": "Никто... не выходит... на улицу.", "movie": "Нечто (1982)"},
            {"text": "Это не погода. Это испытание.", "movie": "Выживший (2015)"},
        ]

    import random
    return random.choice(quotes)


def get_clothing_recommendation(temp: float, day_period: str, season: str) -> dict:
    """
    Сформировать рекомендацию по одежде на основе температуры,
    времени суток и сезона.

    Args:
        temp: температура в °C.
        day_period: «утро», «день», «вечер» или «ночь».
        season: «зима», «весна», «лето» или «осень».

    Returns:
        Словарь с ключами items (список предметов одежды) и tip (совет).
    """
    items: list[str] = []
    tip = ""

    # Базовый слой по температуре
    if temp < -25:
        items = [
            "Термобельё (верх и низ)",
            "Тёплый свитер или флис",
            "Зимняя куртка с мехом",
            "Зимние брюки / комбинезон",
            "Шапка-ушанка",
            "Балаклава или тёплый шарф",
            "Варежки с утеплителем",
            "Зимние сапоги (-30 °C и ниже)",
        ]
        tip = "Экстремальный мороз! Ограничьте время на улице, закрывайте все открытые участки кожи."
    elif temp < -10:
        items = [
            "Термобельё",
            "Тёплый свитер",
            "Зимняя куртка",
            "Тёплые брюки",
            "Шапка",
            "Шарф",
            "Тёплые перчатки или варежки",
            "Зимние сапоги",
        ]
        tip = "Сильный мороз. Одевайтесь многослойно, не забудьте шарф и перчатки."
    elif temp < 0:
        items = [
            "Тёплый свитер или толстовка",
            "Зимняя / демисезонная куртка",
            "Тёплые брюки или джинсы",
            "Шапка или вязаная шапка",
            "Перчатки",
            "Ботинки или сапоги",
        ]
        tip = "Ниже нуля. Не забудьте головной убор — через голову уходит до 30% тепла."
    elif temp < 5:
        items = [
            "Свитер или водолазка",
            "Осенняя / зимняя куртка",
            "Джинсы или плотные брюки",
            "Шапка или кепка",
            "Лёгкие перчатки",
            "Ботинки",
        ]
        tip = "Прохладно. Наденьте куртку поверх свитера — утром может быть холоднее."
    elif temp < 10:
        items = [
            "Лёгкий свитер или кофта",
            "Осенняя куртка или плащ",
            "Джинсы",
            "Кроссовки или ботинки",
        ]
        tip = "Свежая погода. Возьмите куртку с собой — вечером похолодает."
    elif temp < 15:
        items = [
            "Рубашка / лёгкая кофта",
            "Лёгкая ветровка или кардиган",
            "Джинсы или чиносы",
            "Кроссовки",
        ]
        tip = "Умеренно прохладно. Ветровка не помешает."
    elif temp < 20:
        items = [
            "Футболка или рубашка",
            "Лёгкая куртка или кардиган",
            "Джинсы или брюки",
            "Кроссовки или мокасины",
        ]
        tip = "Комфортная температура. Лёгкая верхняя одежда не будет лишней."
    elif temp < 25:
        items = [
            "Футболка или рубашка",
            "Лёгкие брюки или шорты",
            "Кроссовки или сандалии",
        ]
        tip = "Тепло и комфортно. Хорошая погода для прогулок!"
    elif temp < 30:
        items = [
            "Лёгкая футболка или майка",
            "Шорты или лёгкое платье",
            "Сандалии или лёгкие кроссовки",
            "Головной убор от солнца",
        ]
        tip = "Жаркий день. Пейте больше воды и носите головной убор."
    else:
        items = [
            "Максимально лёгкая одежда (майка / сарафан)",
            "Шорты или лёгкая юбка",
            "Открытая обувь",
            "Шляпа или кепка",
            "Солнцезащитный крем",
        ]
        tip = "Сильная жара! Избегайте открытого солнца с 12 до 16 часов."

    # Корректировки по времени суток
    if day_period == "ночь" and temp > 15:
        items.append("Лёгкая накидка или кардиган (ночью прохладнее)")
        tip += " Ночью температура опускается — возьмите что-нибудь сверху."
    elif day_period == "утро" and season in ("весна", "осень"):
        tip += " Утром прохладнее — слой одежды можно снять в течение дня."

    # Корректировки по сезону
    if season == "зима" and temp > 5:
        tip += " Необычно тёплая зима — одевайтесь чуть легче обычного."
    if season == "лето" and temp < 10:
        tip += " Необычно холодное лето — не забудьте тёплую вещь."

    return {"items": items, "tip": tip}


def _weather_icon(condition_id: int) -> str:
    """
    Вернуть ключ погодной иконки по коду OWM.
    https://openweathermap.org/weather-conditions
    """
    if condition_id < 300:
        return "thunderstorm"
    if condition_id < 400:
        return "drizzle"
    if condition_id < 600:
        return "rain"
    if condition_id < 700:
        return "snow"
    if condition_id < 800:
        return "fog"
    if condition_id == 800:
        return "clear"
    if condition_id < 803:
        return "partly_cloudy"
    return "cloudy"


# ──────────────────────────────────────────────
# Маршруты Flask
# ──────────────────────────────────────────────

@app.route("/")
def index():
    """Главная страница — список городов."""
    return render_template("index.html", cities=list(CITIES.keys()))


@app.route("/weather/<path:city>")
def weather(city: str):
    """Страница погоды для выбранного города."""
    # Валидация входных данных
    if city not in CITIES:
        logger.warning("Запрошен неизвестный город: %s", city)
        return redirect(url_for("index"))

    city_data = CITIES[city]

    # Получаем погоду и прогнозы
    owm_data = get_weather(city_data)
    forecast = get_forecast(city_data, city_data["tz"])
    weekly   = get_weekly_forecast(city_data, city_data["tz"])

    # Получаем локальное время и сезон
    time_info = get_local_time(city_data["tz"])
    season = get_season(city_data["tz"])

    if owm_data and owm_data.get("cod") == 200:
        temp = round(owm_data["main"]["temp"])
        feels_like = round(owm_data["main"]["feels_like"])
        humidity = owm_data["main"]["humidity"]
        wind_speed = round(owm_data["wind"]["speed"])
        description = owm_data["weather"][0]["description"].capitalize()
        condition_id = owm_data["weather"][0]["id"]
        icon = _weather_icon(condition_id)
        clothing = get_clothing_recommendation(temp, time_info["day_period"], season)
        quote = get_movie_quote(temp, condition_id)
        error = None
        tz_obj = pytz.timezone(city_data["tz"])
        sr = owm_data.get("sys", {}).get("sunrise")
        ss = owm_data.get("sys", {}).get("sunset")
        sunrise = datetime.fromtimestamp(sr, tz=tz_obj).strftime("%H:%M") if sr else None
        sunset  = datetime.fromtimestamp(ss, tz=tz_obj).strftime("%H:%M") if ss else None
    else:
        # Graceful деградация: показываем страницу с сообщением об ошибке
        temp = feels_like = humidity = wind_speed = None
        description = "Нет данных"
        icon = "unknown"
        clothing = {"items": [], "tip": ""}
        quote = None
        weekly = []
        sunrise = sunset = None
        error = "Не удалось загрузить данные о погоде. Проверьте API-ключ или подключение к интернету."
        logger.error("Ошибка получения погоды для города %s", city)

    context = {
        "city": city,
        "temp": temp,
        "feels_like": feels_like,
        "humidity": humidity,
        "wind_speed": wind_speed,
        "description": description,
        "icon": icon,
        "time_info": time_info,
        "season": season,
        "clothing": clothing,
        "quote": quote,
        "forecast": forecast,
        "weekly": weekly,
        "error": error,
        "sunrise": sunrise,
        "sunset": sunset,
    }
    return render_template("city_weather.html", **context)


# ──────────────────────────────────────────────
# Запуск
# ──────────────────────────────────────────────

if __name__ == "__main__":
    app.run(debug=True)
