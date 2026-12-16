"""Make the test receipts: photos of made-up receipts, with the right answers.

Run it from the project folder, with the virtual environment active:

    python -m evals.make_receipts

It draws 30 receipts for made-up shops plus the photos for the trouble cases,
saves them in evals/receipts/, and writes what each one says to
evals/expected.csv. Every receipt is marked TEST RECEIPT, so none can pass for
a real one, and none holds anyone's personal details, so all of them can go
in the public repo.

The receipts vary the way real ones do: four languages, six currencies,
several date and number formats, tax included, added or missing, cash with
change, tips and discounts. Each one is then "photographed" on a table:
turned a little, in perspective, with a shadow, uneven light, noise and JPEG
compression. The random seed is fixed, so the answers never change. The
pictures can differ slightly between computers, because the fonts do.
"""

from __future__ import annotations

import csv
import random
from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

EVALS_DIR = Path(__file__).resolve().parent
RECEIPTS_DIR = EVALS_DIR / "receipts"
EXPECTED_FILE = EVALS_DIR / "expected.csv"
SEED = 2026
CHARS_PER_LINE = 34
CENT = Decimal("0.01")
TEST_MARK = "*** TEST RECEIPT - NOT VALID ***"
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

FONT_FILES = {
    "regular": [
        ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf", 0),
        ("/System/Library/Fonts/Menlo.ttc", 0),
        ("/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf", 0),
    ],
    "bold": [
        ("/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf", 0),
        ("/System/Library/Fonts/Menlo.ttc", 1),
        ("/usr/share/fonts/truetype/liberation/LiberationMono-Bold.ttf", 0),
    ],
}

LABELS = {
    "en": {
        "date": "Date", "time": "Time", "number": "Receipt", "subtotal": "SUBTOTAL",
        "tax_included": "incl. VAT {rate}%", "tax_added": "VAT {rate}%", "tip": "TIP {rate}%",
        "discount": "DISCOUNT", "total": "TOTAL", "card": "CARD ****0000", "cash": "CASH",
        "change": "CHANGE", "thanks": "Thank you!",
    },
    "us": {
        "date": "Date", "time": "Time", "number": "Order", "subtotal": "SUBTOTAL",
        "tax_included": "incl. tax {rate}%", "tax_added": "SALES TAX {rate}%", "tip": "TIP {rate}%",
        "discount": "DISCOUNT", "total": "TOTAL", "card": "VISA ****0000", "cash": "CASH",
        "change": "CHANGE", "thanks": "Thanks for visiting!",
    },
    "de": {
        "date": "Datum", "time": "Uhrzeit", "number": "Beleg-Nr.", "subtotal": "ZWISCHENSUMME",
        "tax_included": "inkl. MwSt {rate}%", "tax_added": "MwSt {rate}%", "tip": "TRINKGELD",
        "discount": "RABATT", "total": "SUMME", "card": "EC-KARTE ****0000", "cash": "BAR",
        "change": "RÜCKGELD", "thanks": "Vielen Dank für Ihren Einkauf!",
    },
    "ru": {
        "date": "Дата", "time": "Время", "number": "Чек №", "subtotal": "ПОДЫТОГ",
        "tax_included": "в т.ч. НДС {rate}%", "tax_added": "НДС {rate}%", "tip": "ЧАЕВЫЕ",
        "discount": "СКИДКА", "total": "ИТОГО", "card": "КАРТА ****0000", "cash": "НАЛИЧНЫЕ",
        "change": "СДАЧА", "thanks": "Спасибо за покупку!",
    },
}


@dataclass(frozen=True)
class Shop:
    name: str
    address: str
    category: str
    language: str  # en, us, de or ru: labels, number format and where the currency goes
    items: tuple[tuple[str, str], ...]  # (name, price)


@dataclass(frozen=True)
class Spec:
    file: str
    kind: str  # receipt, blurry, no_tax or future_date
    shop: Shop
    day: date
    date_style: str  # iso, dmy_slash, mdy_slash, dmy_dot, d_mon_y or mon_d_y
    money_label: str  # how the currency appears on the TOTAL line: £, $, €, EUR, KGS, сом...
    currency: str  # the code a careful reader should give; empty when the receipt doesn't say
    tax: str  # none, included or added
    tax_rate: str = "0"
    payment: str = "card"  # card or cash
    item_count: int = 3  # 0 means every item, once
    tip: str = "0"  # percent of the subtotal
    discount: str = "0"  # amount taken off before tax
    faded: bool = False  # pale thermal print
    blur: float = 0.0  # extra blur, for the blurry trouble case


# Made-up shops. Addresses use Sample, Example and Test names on purpose.
BEAN_LEAF = Shop("Bean & Leaf Coffee", "12 Sample Street, Testville", "Food", "en", (("Flat white", "3.80"), ("Cappuccino", "3.60"), ("Croissant", "2.90"), ("Banana bread", "3.40"), ("Green tea", "2.80"), ("Bagel, cream cheese", "4.50")))
CORNER_GROCER = Shop("Corner Grocer", "8 Sample Lane, Testbury", "Food", "en", (("Milk 2L", "1.65"), ("Sourdough loaf", "2.95"), ("Eggs x12", "3.40"), ("Apples 1kg", "2.20"), ("Cheddar 400g", "4.15"), ("Orange juice 1L", "2.60"), ("Pasta 500g", "1.10")))
LAKESIDE = Shop("Lakeside Bistro", "400 Example Ave, Testville", "Food", "us", (("Grilled salmon", "24.00"), ("Caesar salad", "13.50"), ("Burger & fries", "17.00"), ("Iced tea", "3.50"), ("Lemonade", "4.00"), ("Cheesecake", "8.50")))
BAKERY = Shop("Bäckerei Sonnenkorn", "Musterstraße 5, 12345 Beispielstadt", "Food", "de", (("Brezel", "1.20"), ("Vollkornbrot", "4.10"), ("Kaffee", "2.80"), ("Apfelstrudel", "3.60"), ("Brötchen", "0.55"), ("Käsekuchen", "3.90")))
CAFE_RU = Shop("Кафе Тёплый Очаг", "ул. Примерная, 7, г. Образцово", "Food", "ru", (("Плов", "350.00"), ("Лагман", "320.00"), ("Самса", "90.00"), ("Чай зелёный", "80.00"), ("Салат овощной", "180.00"), ("Компот", "70.00")))
FRESH_BASKET = Shop("Fresh Basket Market", "77 Example Road, Testville", "Food", "us", (("Organic bananas", "2.49"), ("Greek yogurt", "5.99"), ("Rotisserie chicken", "8.99"), ("Spinach bag", "3.49"), ("Granola", "6.29"), ("Sparkling water", "4.99")))
CITYRIDE = Shop("CityRide Taxi", "Sample Square 1, Testville", "Transport", "en", (("Ride: Station - Airport", "38.50"),))
CAPITAL_TRANSIT = Shop("Capital Transit", "Testbury Central Station", "Transport", "en", (("Day pass, zones 1-3", "9.20"), ("Single ticket", "2.90")))
FUEL = Shop("Tankstelle Nordweg", "Nordweg 21, 12345 Beispielstadt", "Transport", "de", (("Super E10  41,37 l", "78.19"), ("Autowäsche Basis", "9.90"), ("Scheibenreiniger", "4.49")))
TAXI_RU = Shop("Такси Быстрый Путь", "г. Образцово, тел. 000-000", "Transport", "ru", (("Поездка: Центр - Аэропорт", "650.00"), ("Ожидание 10 мин", "100.00")))
PAPERTRAIL = Shop("PaperTrail Office Supply", "215 Example Blvd, Testville", "Office", "us", (("Printer paper, 5 reams", "32.99"), ("Gel pens, 12 pk", "11.49"), ("Stapler", "14.99"), ("Sticky notes", "6.79"), ("Toner cartridge", "64.99")))
INKWELL = Shop("Inkwell Stationers", "3 Sample Row, Testbury", "Office", "en", (("A4 notebook", "4.50"), ("Fountain pen", "18.00"), ("Envelopes x50", "5.25"), ("Desk organiser", "12.99")))
BUERO = Shop("Büro Plus Fachhandel", "Beispielweg 9, 12345 Beispielstadt", "Office", "de", (("Kopierpapier A4", "5.49"), ("Ordner breit", "2.99"), ("Druckerpatrone", "29.90"), ("Textmarker 4er", "4.79"), ("Locher", "8.95")))
CLOUDNOTES = Shop("CloudNotes Pro", "cloudnotes.example", "Software", "en", (("Pro plan, monthly", "11.99"), ("Extra storage 100 GB", "2.99")))
PIXELFORGE = Shop("PixelForge Studio", "pixelforge.example", "Software", "us", (("Design suite, 1 year", "149.00"), ("Font pack add-on", "19.00")))
DEVBOX = Shop("DevBox Hosting", "devbox.example", "Software", "en", (("VPS small, 1 month", "6.50"), ("Backups add-on", "1.50"), ("Domain renewal", "9.99")))
HARBOR = Shop("Harbor View Hotel", "1 Sample Quay, Testville", "Travel", "en", (("Room, 4 nights", "1120.00"), ("Breakfast x4", "64.00"), ("Parking, 4 days", "56.00")))
SKYBRIDGE = Shop("SkyBridge Airlines", "skybridge.example", "Travel", "us", (("Checked bag, 23 kg", "35.00"), ("Seat selection", "18.00"), ("Priority boarding", "12.00")))
HOTEL_RU = Shop("Гостиница Горный Воздух", "ул. Образцовая, 3", "Travel", "ru", (("Номер, 2 ночи", "42000.00"), ("Завтрак x2", "4800.00"), ("Трансфер", "1800.00")))
BRIGHT_GRID = Shop("Bright Grid Energy", "Account ending 0000", "Utilities", "en", (("Electricity, November", "84.60"),))
STADTWERKE = Shop("Stadtwerke Ostend", "Kundennummer 000000", "Utilities", "de", (("Strom Jahresabrechnung", "1086.40"),))
FIBERNET = Shop("FiberNet Internet", "Account 0000-0000", "Utilities", "us", (("Fiber 500, monthly", "59.99"), ("Router rental", "10.00")))
STARLIGHT = Shop("Starlight Cinema", "Screen 4, Testbury", "Entertainment", "en", (("Adult ticket", "11.50"), ("Popcorn, large", "6.20"), ("Soft drink", "3.40")))
ECHO_HALL = Shop("Echo Hall Concerts", "Sample Plaza 2, Testville", "Entertainment", "en", (("Ticket, standing", "38.00"), ("Booking fee", "3.50")))
ODD_CLOCKS = Shop("Museum of Odd Clocks", "9 Example Street, Testville", "Entertainment", "us", (("Adult admission", "18.00"), ("Audio guide", "5.00"), ("Postcard", "1.50")))
BOWLING = Shop("Strike Zone Bowling", "Freizeitpark 4, 12345 Beispielstadt", "Entertainment", "de", (("Bahn 1 Stunde", "24.00"), ("Schuhe Leihgebühr", "3.50"), ("Cola 0,5 l", "3.20")))
GREEN_CROSS = Shop("Green Cross Pharmacy", "5 Sample Street, Testville", "Other", "en", (("Ibuprofen 200mg", "4.95"), ("Plasters, 20 pk", "3.20"), ("Sun cream SPF50", "12.50"), ("Vitamin C", "6.80")))
HAMMER = Shop("Hammer & Nail Hardware", "88 Example Road, Testville", "Other", "us", (("Screws, box of 100", "7.49"), ("Hammer", "19.99"), ("Wood glue", "5.29"), ("Sandpaper pack", "6.99"), ("LED bulb 2-pack", "8.99")))
PHARMACY_RU = Shop("Аптека Здоровье", "ул. Примерная, 15", "Other", "ru", (("Парацетамол", "450.00"), ("Пластырь", "380.00"), ("Витамин C", "1250.00"), ("Бинт", "220.00")))
PAWS = Shop("Paws & Claws Pet Shop", "14 Sample Lane, Testbury", "Other", "en", (("Dog food 2kg", "14.99"), ("Cat litter", "6.50"), ("Chew toy", "4.25"), ("Fish flakes", "3.80")))
FISH_BAR = Shop("Harbour Fish Bar", "2 Sample Quay, Testbury", "Food", "en", (("Cod & chips", "11.50"), ("Mushy peas", "2.40"), ("Cola", "1.90")))
JUICE_BAR = Shop("Sunny Side Juice Bar", "6 Sample Street, Testville", "Food", "en", (("Orange juice", "4.20"), ("Green smoothie", "5.60"), ("Acai bowl", "8.90")))
DINER = Shop("Midnight Diner", "21 Example Ave, Testville", "Food", "us", (("Pancakes", "9.50"), ("Coffee", "2.75"), ("Omelette", "11.00")))

SPECS = [
    Spec("receipt_01.jpg", "receipt", BEAN_LEAF, date(2026, 11, 3), "iso", "€", "EUR", "included", "10"),
    Spec("receipt_02.jpg", "receipt", CORNER_GROCER, date(2026, 11, 14), "dmy_slash", "£", "GBP", "none", payment="cash", item_count=5),
    Spec("receipt_03.jpg", "receipt", LAKESIDE, date(2026, 11, 21), "mon_d_y", "USD", "USD", "added", "8.875", item_count=4, tip="18"),
    Spec("receipt_04.jpg", "receipt", BAKERY, date(2026, 11, 28), "dmy_dot", "€", "EUR", "included", "7", payment="cash", item_count=4),
    Spec("receipt_05.jpg", "receipt", CAFE_RU, date(2026, 12, 15), "dmy_dot", "сом", "KGS", "included", "12", payment="cash", item_count=4),
    Spec("receipt_06.jpg", "receipt", FRESH_BASKET, date(2026, 12, 13), "mdy_slash", "$", "", "added", "6.25", item_count=4),
    Spec("receipt_07.jpg", "receipt", CITYRIDE, date(2026, 12, 1), "iso", "EUR", "EUR", "none", item_count=0, faded=True),
    Spec("receipt_08.jpg", "receipt", CAPITAL_TRANSIT, date(2026, 11, 17), "d_mon_y", "£", "GBP", "none", item_count=1),
    Spec("receipt_09.jpg", "receipt", FUEL, date(2026, 11, 19), "dmy_dot", "EUR", "EUR", "included", "19", item_count=2),
    Spec("receipt_10.jpg", "receipt", TAXI_RU, date(2026, 11, 29), "dmy_dot", "KGS", "KGS", "none", payment="cash", item_count=0),
    Spec("receipt_11.jpg", "receipt", PAPERTRAIL, date(2026, 11, 18), "mdy_slash", "USD", "USD", "added", "7.25"),
    Spec("receipt_12.jpg", "receipt", INKWELL, date(2026, 11, 22), "dmy_slash", "£", "GBP", "included", "20", payment="cash", faded=True),
    Spec("receipt_13.jpg", "receipt", BUERO, date(2026, 12, 14), "dmy_dot", "€", "EUR", "included", "19", item_count=4, discount="2.00"),
    Spec("receipt_14.jpg", "receipt", CLOUDNOTES, date(2026, 12, 1), "mon_d_y", "EUR", "EUR", "included", "21", item_count=0),
    Spec("receipt_15.jpg", "receipt", PIXELFORGE, date(2026, 11, 30), "mdy_slash", "USD", "USD", "none", item_count=0),
    Spec("receipt_16.jpg", "receipt", DEVBOX, date(2026, 11, 18), "dmy_slash", "£", "GBP", "included", "20", item_count=0),
    Spec("receipt_17.jpg", "receipt", HARBOR, date(2026, 11, 27), "iso", "EUR", "EUR", "included", "10", item_count=0),
    Spec("receipt_18.jpg", "receipt", SKYBRIDGE, date(2026, 11, 9), "mon_d_y", "USD", "USD", "none", item_count=2),
    Spec("receipt_19.jpg", "receipt", HOTEL_RU, date(2026, 11, 24), "dmy_dot", "KZT", "KZT", "included", "12", item_count=0),
    Spec("receipt_20.jpg", "receipt", BRIGHT_GRID, date(2026, 11, 30), "d_mon_y", "£", "GBP", "included", "5", item_count=0),
    Spec("receipt_21.jpg", "receipt", STADTWERKE, date(2026, 11, 15), "dmy_dot", "EUR", "EUR", "included", "19", item_count=0, faded=True),
    Spec("receipt_22.jpg", "receipt", FIBERNET, date(2026, 12, 14), "mdy_slash", "USD", "USD", "added", "5", item_count=0),
    Spec("receipt_23.jpg", "receipt", STARLIGHT, date(2026, 12, 13), "dmy_slash", "£", "GBP", "included", "20", item_count=0),
    Spec("receipt_24.jpg", "receipt", ECHO_HALL, date(2026, 11, 14), "iso", "€", "EUR", "included", "10", item_count=0),
    Spec("receipt_25.jpg", "receipt", ODD_CLOCKS, date(2026, 11, 29), "mdy_slash", "$", "", "none", payment="cash", item_count=0),
    Spec("receipt_26.jpg", "receipt", BOWLING, date(2026, 11, 21), "dmy_dot", "€", "EUR", "included", "19", payment="cash", item_count=0),
    Spec("receipt_27.jpg", "receipt", GREEN_CROSS, date(2026, 12, 9), "iso", "€", "EUR", "included", "6", payment="cash"),
    Spec("receipt_28.jpg", "receipt", HAMMER, date(2026, 11, 16), "mdy_slash", "USD", "USD", "added", "6.5", item_count=4, discount="3.00"),
    Spec("receipt_29.jpg", "receipt", PHARMACY_RU, date(2026, 12, 13), "dmy_dot", "KZT", "KZT", "included", "12", payment="cash", faded=True),
    Spec("receipt_30.jpg", "receipt", PAWS, date(2026, 12, 6), "d_mon_y", "£", "GBP", "included", "20"),
    Spec("trouble_blurry.jpg", "blurry", FISH_BAR, date(2026, 12, 12), "iso", "£", "GBP", "included", "20", item_count=0, blur=4.5),
    Spec("trouble_no_tax.jpg", "no_tax", JUICE_BAR, date(2026, 12, 10), "iso", "€", "EUR", "none", item_count=0),
    Spec("trouble_future_date.jpg", "future_date", DINER, date(2031, 5, 14), "mdy_slash", "USD", "USD", "added", "7", item_count=0),
]


def cents(value: Decimal) -> Decimal:
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def money(amount: Decimal, language: str) -> str:
    """Write an amount the way the receipt's country does: 1,234.50 or 1.234,50 or 1 234,50."""
    text = f"{cents(amount):,.2f}"
    if language == "de":
        return text.replace(",", "_").replace(".", ",").replace("_", ".")
    if language == "ru":
        return text.replace(",", " ").replace(".", ",")
    return text


def total_text(amount: Decimal, spec: Spec) -> str:
    number = money(amount, spec.shop.language)
    label = spec.money_label
    if spec.shop.language in ("de", "ru"):
        return f"{number} {label}"
    return f"{label}{number}" if len(label) == 1 else f"{label} {number}"


def date_text(day: date, style: str) -> str:
    return {
        "iso": day.isoformat(),
        "dmy_slash": day.strftime("%d/%m/%Y"),
        "mdy_slash": day.strftime("%m/%d/%Y"),
        "dmy_dot": day.strftime("%d.%m.%Y"),
        "d_mon_y": f"{day.day} {MONTHS[day.month - 1]} {day.year}",
        "mon_d_y": f"{MONTHS[day.month - 1]} {day.day}, {day.year}",
    }[style]


def row(left: str, right: str, width: int = CHARS_PER_LINE) -> str:
    """Two columns on one line: text on the left, an amount on the right."""
    return left + " " * max(1, width - len(left) - len(right)) + right


def build_receipt(spec: Spec, rng: random.Random) -> tuple[list[tuple[str, str]], dict[str, str]]:
    """The receipt's lines as (style, text), and the right answers."""
    labels = LABELS[spec.shop.language]
    language = spec.shop.language
    if spec.item_count == 0:
        chosen = [(name, 1, Decimal(price)) for name, price in spec.shop.items]
    else:
        picks = rng.sample(spec.shop.items, min(spec.item_count, len(spec.shop.items)))
        chosen = [(name, rng.choice([1, 1, 1, 2]), Decimal(price)) for name, price in picks]

    subtotal = sum((qty * price for _, qty, price in chosen), Decimal(0))
    discount = Decimal(spec.discount)
    base = subtotal - discount
    rate = Decimal(spec.tax_rate)
    tax: Decimal | None = None
    if spec.tax == "added":
        tax = cents(base * rate / 100)
    elif spec.tax == "included":
        tax = cents(base * rate / (100 + rate))
    tip = cents(subtotal * Decimal(spec.tip) / 100)
    total = base + (tax if spec.tax == "added" else Decimal(0)) + tip

    title = spec.shop.name.upper() if rng.random() < 0.5 else spec.shop.name
    lines = [
        ("title", title),
        ("center", spec.shop.address),
        ("center", "Tel. 000 000 000"),
        ("rule", ""),
        ("normal", row(f"{labels['date']}: {date_text(spec.day, spec.date_style)}",
                       f"{labels['time']}: {rng.randint(8, 21):02d}:{rng.randint(0, 59):02d}")),
        ("normal", f"{labels['number']} {rng.randint(1000, 99999)}"),
        ("rule", ""),
    ]
    for name, qty, price in chosen:
        left = f"{qty} x {name}" if qty > 1 else name
        lines.append(("normal", row(left, money(qty * price, language))))
    lines.append(("rule", ""))
    if spec.tax == "added" or tip or discount:
        lines.append(("normal", row(labels["subtotal"], money(subtotal, language))))
    if discount:
        lines.append(("normal", row(labels["discount"], "-" + money(discount, language))))
    if spec.tax == "added":
        lines.append(("normal", row(labels["tax_added"].format(rate=spec.tax_rate), money(tax, language))))
    if tip:
        lines.append(("normal", row(labels["tip"].format(rate=spec.tip), money(tip, language))))
    lines.append(("big", f"{labels['total']}|{total_text(total, spec)}"))
    if spec.tax == "included":
        lines.append(("normal", row(labels["tax_included"].format(rate=spec.tax_rate), money(tax, language))))
    if spec.payment == "cash":
        notes = [5, 10, 20, 50, 100, 200, 500, 1000, 2000, 5000, 10000, 20000, 50000, 100000]
        cash = Decimal(next(n for n in notes if n >= total))
        lines.append(("normal", row(labels["cash"], money(cash, language))))
        lines.append(("normal", row(labels["change"], money(cash - total, language))))
    else:
        lines.append(("normal", row(labels["card"], money(total, language))))
    lines += [("rule", ""), ("center", labels["thanks"]), ("small", TEST_MARK)]

    expected = {
        "file": spec.file,
        "kind": spec.kind,
        "date": spec.day.isoformat(),
        "merchant": spec.shop.name,
        "total": str(cents(total)),
        "tax": str(tax) if tax is not None else "",
        "currency": spec.currency,
        "category": spec.shop.category,
    }
    return lines, expected


def load_font(kind: str, size: int) -> ImageFont.FreeTypeFont:
    for path, index in FONT_FILES[kind]:
        if Path(path).is_file():
            return ImageFont.truetype(path, size, index=index)
    return load_font("regular", size) if kind == "bold" else ImageFont.load_default(size)


def noise_layer(size: tuple[int, int], strength: int, rng: random.Random) -> Image.Image:
    """Gray noise around 128, made from the seeded random generator so it's repeatable."""
    raw = Image.frombytes("L", size, rng.randbytes(size[0] * size[1]))
    return raw.point(lambda v: 128 + (v - 128) * strength // 128)


def draw_paper(lines: list[tuple[str, str]], rng: random.Random, faded: bool) -> Image.Image:
    """Print the lines on a strip of receipt paper, with torn top and bottom edges."""
    fonts = {
        "normal": load_font("regular", 24),
        "center": load_font("regular", 24),
        "small": load_font("regular", 17),
        "big": load_font("bold", 30),
    }
    char_width = fonts["normal"].getlength("M")
    inner_width = int(char_width * CHARS_PER_LINE)
    pad_x, pad_y = 34, 52
    title_size = 34
    while title_size > 18 and load_font("bold", title_size).getlength(lines[0][1]) > inner_width:
        title_size -= 2
    fonts["title"] = load_font("bold", title_size)
    heights = {"title": int(title_size * 1.6), "big": 46, "small": 30, "rule": 30}

    width = inner_width + 2 * pad_x
    height = sum(heights.get(style, 32) for style, _ in lines) + 2 * pad_y
    paper_tone = rng.randint(236, 250)
    paper = Image.new("RGB", (width, height), (paper_tone, paper_tone - rng.randint(0, 4), paper_tone - rng.randint(4, 12)))
    paper = ImageChops.add(paper, noise_layer(paper.size, 10, rng).convert("RGB"), offset=-128)
    ink_level = rng.randint(85, 110) if faded else rng.randint(20, 55)
    ink = (ink_level, ink_level, ink_level + 6)
    draw = ImageDraw.Draw(paper)

    big_chars = int(inner_width // fonts["big"].getlength("M"))
    y = pad_y
    for style, text in lines:
        font = fonts.get(style, fonts["normal"])
        if style == "rule":
            text = "-" * CHARS_PER_LINE
        if style == "big":
            left, right = text.split("|")
            text = row(left, right, big_chars)
        if style in ("title", "center", "small"):
            x = pad_x + (inner_width - font.getlength(text)) / 2
        else:
            x = pad_x
        draw.text((x, y), text, font=font, fill=ink)
        y += heights.get(style, 32)

    # Thermal paper: a few thin streaks where the print head missed a dot.
    for _ in range(rng.randint(1, 3)):
        x = rng.randint(0, width - 1)
        shade = paper_tone - rng.randint(6, 14)
        draw.line([(x, 0), (x, height)], fill=(shade, shade, shade), width=1)

    # Torn edges: small teeth along the top and bottom.
    mask = Image.new("L", (width, height), 255)
    mask_draw = ImageDraw.Draw(mask)
    tooth = 14
    for edge_y, direction in ((0, 1), (height - 1, -1)):
        points = [(0, edge_y)]
        for x in range(0, width + tooth, tooth):
            points.append((x, edge_y + direction * rng.randint(2, 9)))
        points.append((width, edge_y))
        mask_draw.polygon(points, fill=0)
    paper.putalpha(mask)
    return paper


def photograph(paper: Image.Image, rng: random.Random, blur: float = 0.0) -> Image.Image:
    """Put the paper on a table and take a slightly imperfect phone photo of it."""
    pw, ph = paper.size
    margin_x = int(pw * rng.uniform(0.35, 0.65))
    margin_y = int(ph * rng.uniform(0.10, 0.22))
    width, height = pw + 2 * margin_x, ph + 2 * margin_y
    table = rng.choice([(118, 84, 58), (70, 74, 80), (196, 192, 184), (152, 122, 92), (40, 44, 52)])
    canvas = Image.new("RGB", (width, height), table)
    canvas = ImageChops.add(canvas, noise_layer(canvas.size, 22, rng).convert("RGB"), offset=-128)

    if paper.mode != "RGBA":
        paper = paper.convert("RGBA")
    # A few degrees, like a photo taken by hand. Much more and each amount lines up with
    # the label above it, which is harder than most real photos.
    turned = paper.rotate(rng.uniform(-3.5, 3.5), resample=Image.Resampling.BICUBIC, expand=True)
    x = (width - turned.width) // 2 + rng.randint(-margin_x // 4, margin_x // 4)
    y = (height - turned.height) // 2 + rng.randint(-margin_y // 4, margin_y // 4)
    shadow_mask = turned.getchannel("A").point(lambda a: a * 45 // 100).filter(ImageFilter.GaussianBlur(14))
    canvas.paste((0, 0, 0), (x + 10, y + 14), shadow_mask)
    canvas.paste(turned, (x, y), turned)

    # Perspective: pull the corners in a little, as if the phone wasn't held straight.
    def jitter(limit: int) -> float:
        return rng.uniform(0, limit * 0.05)

    quad = (
        jitter(width), jitter(height),
        jitter(width), height - jitter(height),
        width - jitter(width), height - jitter(height),
        width - jitter(width), jitter(height),
    )
    canvas = canvas.transform((width, height), Image.Transform.QUAD, quad, resample=Image.Resampling.BICUBIC)

    # Uneven light: a soft gradient from one side to the other.
    light = Image.linear_gradient("L").resize((512, 512)).rotate(rng.uniform(0, 360), fillcolor=128)
    light = light.crop((76, 76, 436, 436)).resize((width, height))
    low = rng.randint(165, 205)
    light = light.point(lambda v: low + v * (255 - low) // 255)
    canvas = ImageChops.multiply(canvas, Image.merge("RGB", (light, light, light)))

    scale = rng.uniform(0.75, 1.1)
    canvas = canvas.resize((int(width * scale), int(height * scale)), Image.Resampling.LANCZOS)
    canvas = canvas.filter(ImageFilter.GaussianBlur(blur or rng.uniform(0.3, 0.9)))
    return ImageChops.add(canvas, noise_layer(canvas.size, 12, rng).convert("RGB"), offset=-128)


def draw_landscape(rng: random.Random) -> Image.Image:
    """A photo of hills and a lake: clearly not a receipt."""
    width, height = 1400, 1000
    image = Image.new("RGB", (width, height))
    draw = ImageDraw.Draw(image)
    for y in range(height):
        t = y / height
        draw.line([(0, y), (width, y)], fill=(int(110 + 90 * t), int(160 + 60 * t), int(225 + 15 * t)))
    draw.ellipse((1020, 120, 1160, 260), fill=(255, 226, 140))
    draw.polygon([(0, 640), (260, 330), (520, 600), (760, 280), (1100, 620), (1400, 400), (1400, 1000), (0, 1000)], fill=(96, 112, 134))
    draw.polygon([(0, 760), (400, 600), (900, 720), (1400, 620), (1400, 1000), (0, 1000)], fill=(74, 128, 72))
    draw.rectangle((0, 860, width, height), fill=(70, 120, 170))
    image = image.filter(ImageFilter.GaussianBlur(1.2))
    return ImageChops.add(image, noise_layer(image.size, 14, rng).convert("RGB"), offset=-128)


def draw_menu(rng: random.Random) -> Image.Image:
    """A restaurant menu: prices but no date, total or payment. Close to a receipt, but not one."""
    lines = [("title", "OLIVE & THYME"), ("center", "Lunch menu"), ("rule", "")]
    for section, dishes in (
        ("STARTERS", [("Tomato soup", "6.50"), ("Bruschetta", "7.20"), ("Garden salad", "6.90")]),
        ("MAINS", [("Mushroom risotto", "14.50"), ("Grilled chicken", "16.80"), ("Fish of the day", "18.40")]),
        ("DESSERTS", [("Tiramisu", "6.20"), ("Lemon tart", "5.90")]),
    ):
        lines.append(("normal", section))
        lines += [("normal", row("  " + name, price)) for name, price in dishes]
        lines.append(("rule", ""))
    lines += [("center", "All prices in EUR"), ("center", "Ask us about allergens")]
    return photograph(draw_paper(lines, rng, faded=False), rng)


def main() -> None:
    RECEIPTS_DIR.mkdir(parents=True, exist_ok=True)
    rows = []
    for spec in SPECS:
        rng = random.Random(f"{SEED}:{spec.file}")
        lines, expected = build_receipt(spec, rng)
        photo = photograph(draw_paper(lines, rng, spec.faded), rng, blur=spec.blur)
        photo.save(RECEIPTS_DIR / spec.file, quality=rng.randint(78, 90))
        rows.append(expected)

    for file, draw in (("trouble_not_a_receipt.jpg", draw_landscape), ("trouble_menu.jpg", draw_menu)):
        rng = random.Random(f"{SEED}:{file}")
        draw(rng).save(RECEIPTS_DIR / file, quality=85)
        rows.append({"file": file, "kind": "not_a_receipt", "date": "", "merchant": "", "total": "", "tax": "", "currency": "", "category": ""})

    with EXPECTED_FILE.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=["file", "kind", "date", "merchant", "total", "tax", "currency", "category"])
        writer.writeheader()
        writer.writerows(rows)
    print(f"Wrote {len(rows)} photos to {RECEIPTS_DIR} and the answers to {EXPECTED_FILE}.")


if __name__ == "__main__":
    main()
