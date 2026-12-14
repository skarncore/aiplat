#!/usr/bin/env python3
"""Генерация SVG-схем для архитектурного обзора aiplat.

Скрипт не требует внешних зависимостей: рисует SVG вручную, чтобы
контролировать координаты и не допускать наложения подписей. PNG получается
через `sips` (macOS); если его нет, остаются SVG.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

OUT = Path(__file__).resolve().parent

INK = "#1f2937"
MUTED = "#64748b"
LINE = "#94a3b8"
BG = "#ffffff"

BLUE = "#2563eb"
BLUE_FILL = "#eff6ff"
GREEN = "#059669"
GREEN_FILL = "#ecfdf5"
AMBER = "#d97706"
AMBER_FILL = "#fffbeb"
PURPLE = "#7c3aed"
PURPLE_FILL = "#f5f3ff"
RED = "#dc2626"
RED_FILL = "#fef2f2"
SLATE = "#475569"
SLATE_FILL = "#f8fafc"

NARROW = set("iljtfrI.,:;!'|()[]{}")
WIDE = set("mwMWШЩЖЮФ")


def esc(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def text_w(text: str, size: float) -> float:
    width = 0.0
    for ch in text:
        if ch == " ":
            width += 0.30 * size
        elif ch in NARROW:
            width += 0.32 * size
        elif ch in WIDE:
            width += 0.92 * size
        elif ch.isupper():
            width += 0.68 * size
        elif ch.isdigit():
            width += 0.56 * size
        else:
            width += 0.56 * size
    return width


def text(
    x: float,
    y: float,
    value: str,
    *,
    size: float = 16,
    fill: str = INK,
    anchor: str = "middle",
    weight: str = "normal",
    italic: bool = False,
    rotate: float | None = None,
) -> str:
    transform = f' transform="rotate({rotate} {x} {y})"' if rotate is not None else ""
    style = ' font-style="italic"' if italic else ""
    return (
        f'<text x="{x}" y="{y}" font-family="Helvetica Neue, Helvetica, Arial, sans-serif" '
        f'font-size="{size}" font-weight="{weight}" fill="{fill}" text-anchor="{anchor}"'
        f'{style}{transform}>{esc(value)}</text>'
    )


def rect(
    x: float,
    y: float,
    w: float,
    h: float,
    *,
    fill: str = BG,
    stroke: str = LINE,
    width: float = 1.5,
    rx: float = 12,
    dash: str | None = None,
) -> str:
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    return (
        f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="{width}"{extra}/>'
    )


def box(
    x: float,
    y: float,
    w: float,
    h: float,
    title: str,
    lines: tuple[str, ...] = (),
    *,
    fill: str = BG,
    stroke: str = LINE,
    title_size: float = 20,
    body_size: float = 14,
    title_color: str = INK,
    body_color: str = MUTED,
    rx: float = 12,
    dash: str | None = None,
    width: float = 1.5,
    align: str = "center",
) -> str:
    out = [rect(x, y, w, h, fill=fill, stroke=stroke, rx=rx, dash=dash, width=width)]
    tx = x + w / 2 if align == "center" else x + 18
    anchor = "middle" if align == "center" else "start"
    if lines:
        out.append(text(tx, y + 30, title, size=title_size, fill=title_color, anchor=anchor, weight="600"))
        offset = y + 54
        for line in lines:
            out.append(text(tx, offset, line, size=body_size, fill=body_color, anchor=anchor))
            offset += body_size + 6
    else:
        out.append(text(tx, y + h / 2 + title_size * 0.34, title, size=title_size, fill=title_color, anchor=anchor, weight="600"))
    return "\n".join(out)


def label(cx: float, cy: float, value: str, *, size: float = 13, fill: str = MUTED, bg: str = BG) -> str:
    w = text_w(value, size) + 10
    h = size + 8
    return "\n".join(
        [
            rect(cx - w / 2, cy - h / 2, w, h, fill=bg, stroke="none", rx=3, width=0),
            text(cx, cy + size * 0.35, value, size=size, fill=fill),
        ]
    )


def arrow(
    points: list[tuple[float, float]],
    *,
    color: str = LINE,
    width: float = 1.6,
    dash: str | None = None,
    head: bool = True,
    head_start: bool = False,
    marker: str = "arrow",
) -> str:
    d = f"M {points[0][0]} {points[0][1]}"
    for px, py in points[1:]:
        d += f" L {px} {py}"
    extra = f' stroke-dasharray="{dash}"' if dash else ""
    end = f' marker-end="url(#{marker})"' if head else ""
    begin = f' marker-start="url(#{marker})"' if head_start else ""
    return (
        f'<path d="{d}" fill="none" stroke="{color}" stroke-width="{width}"'
        f"{extra}{end}{begin}/>"
    )


def diamond(cx: float, cy: float, size: float = 76, *, fill: str = AMBER_FILL, stroke: str = AMBER, label_text: str = "") -> str:
    half = size / 2
    out = [
        f'<path d="M {cx} {cy-half} L {cx+half} {cy} L {cx} {cy+half} L {cx-half} {cy} Z" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="1.8"/>'
    ]
    if label_text:
        out.append(text(cx, cy + 6, label_text, size=15, fill=INK, weight="600"))
    return "\n".join(out)


def circle(cx: float, cy: float, r: float = 22, *, fill: str = GREEN_FILL, stroke: str = GREEN, thick: bool = False) -> str:
    width = 3.2 if thick else 1.8
    return f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="{fill}" stroke="{stroke}" stroke-width="{width}"/>'


def cylinder(x: float, y: float, w: float, h: float, title: str, lines: tuple[str, ...] = ()) -> str:
    ry = 16
    out = [
        f'<path d="M {x} {y+ry} A {w/2} {ry} 0 0 1 {x+w} {y+ry} L {x+w} {y+h-ry} '
        f'A {w/2} {ry} 0 0 1 {x} {y+h-ry} Z" fill="{SLATE_FILL}" stroke="{SLATE}" stroke-width="1.6"/>',
        f'<ellipse cx="{x+w/2}" cy="{y+ry}" rx="{w/2}" ry="{ry}" fill="{SLATE_FILL}" stroke="{SLATE}" stroke-width="1.6"/>',
    ]
    out.append(text(x + w / 2, y + 56, title, size=18, fill=INK, weight="600"))
    offset = y + 78
    for line in lines:
        out.append(text(x + w / 2, offset, line, size=13, fill=MUTED))
        offset += 19
    return "\n".join(out)


def person(x: float, y: float, w: float, h: float, title: str, lines: tuple[str, ...]) -> str:
    out = [rect(x, y, w, h, fill=BLUE_FILL, stroke=BLUE)]
    hx, hy = x + 42, y + 44
    out.append(f'<circle cx="{hx}" cy="{hy}" r="15" fill="{BLUE}" opacity="0.9"/>')
    out.append(
        f'<path d="M {hx-20} {y+82} Q {hx-20} {y+58} {hx} {y+58} Q {hx+20} {y+58} {hx+20} {y+82}" '
        f'fill="none" stroke="{BLUE}" stroke-width="7" stroke-linecap="round"/>'
    )
    out.append(text(x + 76, y + 38, title, size=20, fill=INK, anchor="start", weight="600"))
    offset = y + 62
    for line in lines:
        out.append(text(x + 76, offset, line, size=14, fill=MUTED, anchor="start"))
        offset += 20
    return "\n".join(out)


def svg_doc(w: float, h: float, body: str, *, title: str) -> str:
    defs = """
<defs>
  <marker id="arrow" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto" markerUnits="strokeWidth">
    <path d="M 0 0 L 10 5 L 0 10 z" fill="#64748b"/>
  </marker>
  <marker id="arrow-dark" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto" markerUnits="strokeWidth">
    <path d="M 0 0 L 10 5 L 0 10 z" fill="#334155"/>
  </marker>
  <marker id="arrow-blue" markerWidth="10" markerHeight="10" refX="9" refY="5" orient="auto" markerUnits="strokeWidth">
    <path d="M 0 0 L 10 5 L 0 10 z" fill="#2563eb"/>
  </marker>
</defs>"""
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{w*2}" height="{h*2}" '
        f'viewBox="0 0 {w} {h}">\n'
        f"<title>{esc(title)}</title>{defs}\n"
        f'<rect width="{w}" height="{h}" fill="{BG}"/>\n{body}\n</svg>\n'
    )


def render(name: str, svg: str) -> None:
    svg_path = OUT / f"{name}.svg"
    svg_path.write_text(svg, encoding="utf-8")
    sips = shutil.which("sips")
    if sips:
        subprocess.run(
            [sips, "-s", "format", "png", str(svg_path), "--out", str(OUT / f"{name}.png")],
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )


def layer(
    y: float,
    height: float,
    name: str,
    color: str,
    tint: str,
    items: list[tuple[str, tuple[str, ...]]],
    box_h: float,
) -> str:
    out = [rect(250, y, 1400, height, fill=tint, stroke=color, width=1.2, rx=18)]
    out.append(rect(50, y + (height - 56) / 2, 170, 56, fill=color, stroke=color, rx=28, width=0))
    out.append(text(135, y + height / 2 + 5, name, size=15, fill="#ffffff", weight="600"))
    top = y + (height - box_h) / 2
    for x, (title, lines) in zip((270, 720, 1170), items):
        out.append(
            box(
                x,
                top,
                430,
                box_h,
                title,
                lines,
                fill=BG,
                stroke=color,
                title_size=18,
                body_size=13,
            )
        )
    return "\n".join(out)


def logical() -> str:
    b: list[str] = []
    b.append(text(60, 58, "Логическая архитектура aiplat", size=30, anchor="start", weight="700"))
    b.append(
        text(
            60,
            92,
            "Пять слоёв: кто принимает запрос, где живут правила, как устроены адаптеры и состояние",
            size=16,
            fill=MUTED,
            anchor="start",
        )
    )

    b.append(
        layer(
            140,
            150,
            "Интерфейсы",
            BLUE,
            BLUE_FILL,
            [
                ("CLI", ("index · status · find", "callers · trace · memory")),
                ("MCP-сервер", ("stdio · 25 инструментов", "JSON: ok / error")),
                ("Автоиндексация", ("AIPLAT_AUTO_INDEX=1", "блокировка state.db.lock")),
            ],
            110,
        )
    )
    b.append(
        layer(
            330,
            160,
            "Приложение",
            PURPLE,
            PURPLE_FILL,
            [
                ("Оркестратор", ("зависимости · повторы", "чекпоинты · recover · cancel")),
                ("Репозиторий задач", ("шаги · попытки · события", "транзакции в SQLite")),
                ("Переиндексация", ("no-op / частичная", "полный fallback")),
            ],
            120,
        )
    )
    b.append(
        layer(
            530,
            180,
            "Домен",
            GREEN,
            GREEN_FILL,
            [
                ("Доменные модели", ("Task · Step · Plan", "Project · статусы")),
                ("Память проекта", ("confirmed / hypothesis / stale", "provenance · привязка к символам")),
                ("Граф кода", ("find · callers · callees", "trace · definition · deps")),
            ],
            130,
        )
    )
    b.append(
        layer(
            750,
            170,
            "Адаптеры",
            AMBER,
            AMBER_FILL,
            [
                ("Java + Python", ("javac Compiler API · stdlib ast", "type attribution · без импорта кода")),
                ("TypeScript + Kotlin", ("TS Compiler API · эвристика .kt", "Node · без компилятора Kotlin")),
                ("Реестр и зависимости", ("выбор адаптера · auto", "Maven/Gradle офлайн")),
            ],
            120,
        )
    )
    b.append(
        layer(
            960,
            170,
            "Инфраструктура",
            SLATE,
            SLATE_FILL,
            [
                ("SQLite (state.db)", ("WAL · транзакции", "projects · tasks · steps · events")),
                ("Индекс и знания", ("code_files · symbols · calls", "knowledge · knowledge_symbols")),
                ("Файловая система", ("исходники проекта", "state.db · state.db.lock")),
            ],
            120,
        )
    )

    # Поток зависимостей между слоями.
    b.append(arrow([(485, 290), (485, 330)], color=BLUE, width=1.8))
    b.append(text(500, 313, "команды", size=11, fill=BLUE, anchor="start"))
    b.append(arrow([(935, 290), (935, 330)], color=BLUE, width=1.8))
    b.append(text(950, 313, "MCP-вызовы", size=11, fill=BLUE, anchor="start"))

    b.append(arrow([(935, 490), (935, 530)], color=PURPLE, width=1.8))
    b.append(text(950, 513, "правила и состояние", size=11, fill=PURPLE, anchor="start"))

    b.append(arrow([(485, 710), (485, 750)], color=GREEN, width=1.8))
    b.append(text(500, 733, "контракт языка", size=11, fill=GREEN, anchor="start"))

    b.append(arrow([(935, 920), (935, 960)], color=AMBER, width=1.8))
    b.append(text(950, 943, "нормализованный JSON", size=11, fill=AMBER, anchor="start"))

    b.append(
        text(
            60,
            1170,
            "Стрелки показывают главное направление зависимостей. Любой слой пишет состояние только через storage.Database: "
            "один state.db на проект, WAL, транзакции.",
            size=13,
            fill=MUTED,
            anchor="start",
        )
    )

    return svg_doc(1700, 1210, "\n".join(b), title="Логическая архитектура aiplat")


def bpmn_task(
    cx: float,
    cy: float,
    title: str,
    note: str = "",
    *,
    w: float = 190,
    h: float = 74,
    fill: str = BG,
    stroke: str = SLATE,
    title_size: float = 15,
    note_size: float = 11,
) -> str:
    out = [rect(cx - w / 2, cy - h / 2, w, h, fill=fill, stroke=stroke, rx=10, width=1.6)]
    if note:
        out.append(text(cx, cy - 3, title, size=title_size, weight="600"))
        out.append(text(cx, cy + 18, note, size=note_size, fill=MUTED))
    else:
        out.append(text(cx, cy + 5, title, size=title_size, weight="600"))
    return "\n".join(out)


def bpmn() -> str:
    b: list[str] = []
    b.append(text(60, 58, "BPMN: ответ по коду с доказательствами", size=30, anchor="start", weight="700"))
    b.append(
        text(
            60,
            92,
            "Дорожки показывают, кто действует; пунктир — сообщения между пулами, сплошная линия — поток управления",
            size=15,
            fill=MUTED,
            anchor="start",
        )
    )

    # ── Пулы и дорожки ────────────────────────────────────────────────
    b.append(rect(60, 140, 1800, 220, fill=BG, stroke=SLATE, width=1.6, rx=0))
    b.append(f'<line x1="185" y1="140" x2="185" y2="360" stroke="{SLATE}" stroke-width="1.2"/>')
    b.append(text(122, 250, "Пользователь", size=14, weight="600", rotate=-90))

    b.append(rect(60, 380, 1800, 640, fill=BG, stroke=SLATE, width=1.6, rx=0))
    b.append(f'<line x1="100" y1="380" x2="100" y2="1020" stroke="{SLATE}" stroke-width="1.2"/>')
    b.append(f'<line x1="185" y1="380" x2="185" y2="1020" stroke="{SLATE}" stroke-width="1.2"/>')
    b.append(f'<line x1="100" y1="720" x2="1860" y2="720" stroke="{SLATE}" stroke-width="1.2"/>')
    b.append(text(80, 715, "OpenCode + aiplat", size=13, weight="600", rotate=-90))
    b.append(text(142, 550, "Агент OpenCode", size=14, weight="600", rotate=-90))
    b.append(text(142, 885, "aiplat MCP", size=14, weight="600", rotate=-90))

    # ── Пользователь ──────────────────────────────────────────────────
    b.append(circle(300, 180, 20, fill=GREEN_FILL, stroke=GREEN))
    b.append(arrow([(300, 200), (300, 245)], color=LINE, width=1.6))
    b.append(bpmn_task(300, 275, "Формулирует вопрос", w=190, h=60))
    b.append(bpmn_task(1680, 275, "Проверяет ответ", w=190, h=60))
    b.append(circle(1815, 275, 20, fill=RED_FILL, stroke=RED, thick=True))
    b.append(arrow([(1775, 275), (1795, 275)], color=LINE, width=1.6))

    # ── Агент OpenCode ────────────────────────────────────────────────
    b.append(bpmn_task(300, 470, "Проверяет индекс", "code_index_status", fill=BLUE_FILL, stroke=BLUE, title_size=14))
    b.append(diamond(530, 470, 130))
    b.append(text(530, 464, "Индекс", size=12, weight="600"))
    b.append(text(530, 480, "актуален?", size=12, weight="600"))
    b.append(bpmn_task(760, 470, "Ищет символ", "по имени и kind", fill=BLUE_FILL, stroke=BLUE, title_size=14))
    b.append(bpmn_task(990, 470, "Раскрывает связи", "callers · callees", fill=BLUE_FILL, stroke=BLUE, title_size=14))
    b.append(bpmn_task(1220, 470, "Проверяет file:line", "read + code_definition", fill=BLUE_FILL, stroke=BLUE, title_size=14))
    b.append(bpmn_task(1450, 470, "Ищет знания", "memory_search", fill=BLUE_FILL, stroke=BLUE, title_size=14))
    b.append(bpmn_task(1680, 470, "Формирует ответ", "вывод + доказательства", fill=BLUE_FILL, stroke=BLUE, title_size=14))

    # ── aiplat MCP ────────────────────────────────────────────────────
    b.append(bpmn_task(300, 885, "code_index_status", "files · symbols · stale", fill=GREEN_FILL, stroke=GREEN, title_size=13))
    b.append(bpmn_task(530, 885, "code_reindex", "инкрементально", fill=GREEN_FILL, stroke=GREEN, title_size=13))
    b.append(bpmn_task(760, 885, "code_find_symbol", "name + kind", fill=GREEN_FILL, stroke=GREEN, title_size=13))
    b.append(bpmn_task(990, 885, "code_callers", "callees · code_trace", fill=GREEN_FILL, stroke=GREEN, title_size=13))
    b.append(bpmn_task(1220, 885, "code_definition", "file + line", fill=GREEN_FILL, stroke=GREEN, title_size=13))
    b.append(bpmn_task(1450, 885, "memory_search", "code_symbol_context", fill=GREEN_FILL, stroke=GREEN, title_size=13))

    # ── Поток управления ──────────────────────────────────────────────
    b.append(arrow([(395, 470), (465, 470)], color=INK))
    b.append(arrow([(595, 470), (665, 470)], color=INK))
    b.append(text(620, 455, "да", size=11, fill=INK))
    b.append(arrow([(855, 470), (895, 470)], color=INK))
    b.append(arrow([(1085, 470), (1125, 470)], color=INK))
    b.append(arrow([(1315, 470), (1355, 470)], color=INK))
    b.append(arrow([(1545, 470), (1585, 470)], color=INK))

    b.append(arrow([(530, 535), (530, 845)], color=INK))
    b.append(text(548, 700, "нет", size=11, fill=INK))

    b.append(
        arrow(
            [(625, 885), (640, 885), (640, 560), (700, 560), (700, 510)],
            color=INK,
        )
    )

    # ── Вызовы MCP: запрос и ответ ────────────────────────────────────
    for x in (300, 760, 990, 1220, 1450):
        b.append(arrow([(x, 507), (x, 848)], color=LINE, width=1.5, head_start=True, dash="5 4"))

    # ── Аннотация о доказательности ───────────────────────────────────
    b.append(rect(1015, 575, 180, 72, fill=AMBER_FILL, stroke=AMBER, rx=6, width=1.2, dash="4 4"))
    b.append(text(1105, 597, "unresolved и", size=11))
    b.append(text(1105, 614, "dispatch=interface —", size=11))
    b.append(text(1105, 631, "гипотеза, не факт", size=11))
    b.append(arrow([(1051, 575), (1032, 509)], color=AMBER, width=1.2, dash="4 4", head=False))

    # ── Сообщения между пулами ────────────────────────────────────────
    b.append(arrow([(300, 305), (300, 431)], color=SLATE, width=1.6, dash="7 5"))
    b.append(label(330, 370, "вопрос", size=11, fill=SLATE))
    b.append(arrow([(1680, 431), (1680, 307)], color=SLATE, width=1.6, dash="7 5"))
    b.append(label(1700, 370, "ответ", size=11, fill=SLATE))

    # ── Легенда ───────────────────────────────────────────────────────
    b.append(arrow([(80, 1058), (140, 1058)], color=INK))
    b.append(text(150, 1063, "поток управления", size=12, fill=MUTED, anchor="start"))
    b.append(arrow([(390, 1058), (450, 1058)], color=SLATE, dash="7 5"))
    b.append(text(460, 1063, "сообщение между пулами", size=12, fill=MUTED, anchor="start"))
    b.append(arrow([(760, 1058), (820, 1058)], color=LINE, head_start=True, dash="5 4"))
    b.append(text(830, 1063, "вызов MCP-инструмента и ответ", size=12, fill=MUTED, anchor="start"))

    return svg_doc(1920, 1100, "\n".join(b), title="BPMN: ответ по коду")


def graph_flow() -> str:
    """Как строится индекс и как агент читает граф."""
    b: list[str] = []
    b.append(text(60, 58, "Как формируется и читается граф", size=30, anchor="start", weight="700"))
    b.append(
        text(
            60,
            92,
            "Индекс пишется адаптерами в SQLite; агент читает граф через MCP и проверяет код по file:line",
            size=16,
            fill=MUTED,
            anchor="start",
        )
    )

    # ── 1. Построение ────────────────────────────────────────────────
    b.append(rect(40, 120, 1520, 180, fill=BLUE_FILL, stroke=BLUE, rx=16, width=1.0))
    b.append(text(60, 150, "1. Построение индекса", size=17, fill=BLUE, anchor="start", weight="600"))

    top_y = 170
    top_h = 96
    b.append(box(60, top_y, 230, top_h, "Файлы проекта", (".py · .ts · .java · .kt", "изменения по хешам"), stroke=BLUE))
    b.append(box(330, top_y, 230, top_h, "Реестр языков", ("auto · polyglot", "выбор адаптера"), stroke=BLUE))
    b.append(box(600, top_y, 230, top_h, "Адаптеры", ("Python ast · TS API", "Java javac · Kotlin"), stroke=GREEN, title_color=GREEN))
    b.append(box(870, top_y, 230, top_h, "Нормализация", ("symbols · calls", "imports · extends"), stroke=BLUE))

    for x in (290, 560, 830):
        b.append(arrow([(x, top_y + top_h / 2), (x + 40, top_y + top_h / 2)], color=BLUE, width=1.8))
    b.append(text(310, top_y - 8, "file → adapter", size=11, fill=BLUE, anchor="start"))
    b.append(text(580, top_y - 8, "язык", size=11, fill=BLUE, anchor="start"))
    b.append(text(850, top_y - 8, "IndexPayload", size=11, fill=GREEN, anchor="start"))

    # ── Хранилище ────────────────────────────────────────────────────
    b.append(cylinder(600, 340, 360, 156, "SQLite · state.db", ("files · symbols · calls", "resolution · dispatch", "stale · state.db.lock")))
    b.append(arrow([(985, top_y + top_h), (900, 340)], color=AMBER, width=1.8))
    b.append(label(980, 315, "запись", size=11, fill=AMBER))

    # ── 2. Чтение ────────────────────────────────────────────────────
    b.append(rect(40, 540, 1520, 180, fill=PURPLE_FILL, stroke=PURPLE, rx=16, width=1.0))
    b.append(text(60, 570, "2. Чтение графа", size=17, fill=PURPLE, anchor="start", weight="600"))

    bot_y = 590
    bot_h = 96
    b.append(box(60, bot_y, 230, bot_h, "Агент / CLI", ("MCP stdio · CLI", "вопрос по коду"), stroke=PURPLE, title_color=PURPLE))
    b.append(box(330, bot_y, 230, bot_h, "Запросы к графу", ("find · callers", "callees · trace"), stroke=PURPLE, title_color=PURPLE))
    b.append(box(600, bot_y, 230, bot_h, "JSON-ответ", ("file:line · resolution", "dispatch · why"), stroke=GREEN, title_color=GREEN))
    b.append(box(870, bot_y, 230, bot_h, "Код на диске", ("read file:line", "без пересказа"), stroke=GREEN, title_color=GREEN))
    b.append(box(1140, bot_y, 300, bot_h, "Проверяемый ответ", ("символ + место + степень доверия", "цитата из файла"), stroke=GREEN, title_color=GREEN))

    b.append(arrow([(290, bot_y + bot_h / 2), (330, bot_y + bot_h / 2)], color=PURPLE, width=1.8))
    b.append(text(300, bot_y - 8, "запрос", size=11, fill=PURPLE, anchor="start"))
    b.append(arrow([(560, bot_y + bot_h / 2), (600, bot_y + bot_h / 2)], color=GREEN, width=1.8))
    b.append(text(565, bot_y - 8, "строки", size=11, fill=GREEN, anchor="start"))
    b.append(arrow([(830, bot_y + bot_h / 2), (870, bot_y + bot_h / 2)], color=GREEN, width=1.8))
    b.append(text(834, bot_y - 8, "file:line", size=11, fill=GREEN, anchor="start"))
    b.append(arrow([(1100, bot_y + bot_h / 2), (1140, bot_y + bot_h / 2)], color=GREEN, width=1.8))
    b.append(text(1105, bot_y - 8, "проверка", size=11, fill=GREEN, anchor="start"))

    # SQL: запрос вверх к хранилищу, ответ — в JSON.
    b.append(arrow([(445, bot_y), (650, 496)], color=AMBER, width=1.8, dash="4 4"))
    b.append(label(540, 555, "SQL", size=11, fill=AMBER))
    b.append(arrow([(790, 496), (715, bot_y)], color=AMBER, width=1.8, dash="4 4"))
    b.append(label(790, 535, "rows", size=11, fill=AMBER))

    # ── Пояснения ────────────────────────────────────────────────────
    b.append(
        text(
            60,
            742,
            "Инкрементально: изменившиеся файлы переиндексируются, остальные остаются в state.db. "
            "unresolved и dispatch=interface — гипотеза, а не доказательство вызова.",
            size=13,
            fill=MUTED,
            anchor="start",
        )
    )
    b.append(
        text(
            60,
            766,
            "Граф отвечает «где это и кто вызывает», но не заменяет чтение кода: агент получает file:line и проверяет исходник.",
            size=13,
            fill=MUTED,
            anchor="start",
        )
    )

    return svg_doc(1600, 810, "\n".join(b), title="Как формируется и читается граф")


def c4_context() -> str:
    """C4 Level 1: акторы, aiplat и внешние системы."""
    b: list[str] = []
    b.append(text(60, 58, "C4 Level 1: контекст aiplat", size=30, anchor="start", weight="700"))
    b.append(
        text(
            60,
            92,
            "Кто пользуется, что читается и какие локальные инструменты участвуют. Сеть не используется.",
            size=16,
            fill=MUTED,
            anchor="start",
        )
    )

    # Акторы и системы слева.
    b.append(person(60, 190, 300, 120, "Разработчик", ("ставит цель", "принимает решение")))
    b.append(box(60, 420, 300, 100, "OpenCode", ("агент · модель · права", "runtime сессии"), stroke=PURPLE, title_color=PURPLE))

    # aiplat как система.
    b.append(rect(460, 270, 580, 280, fill=BLUE_FILL, stroke=BLUE, rx=18, width=1.6))
    b.append(box(490, 300, 520, 90, "aiplat", ("CLI · MCP · локальное ядро", "граф · память · задачи · context pack"), stroke=BLUE, title_color=BLUE, title_size=24))
    b.append(box(490, 410, 250, 110, "CLI", ("index · status · find", "memory · task · context"), stroke=BLUE))
    b.append(box(760, 410, 250, 110, "MCP-сервер", ("stdio · 25 инструментов", "JSON: ok / error"), stroke=BLUE))
    b.append(cylinder(560, 620, 360, 140, "SQLite · state.db", ("projects · tasks · steps", "knowledge · code graph", "WAL · .lock")))

    # Внешние системы справа.
    b.append(box(1230, 160, 400, 100, "Анализируемый проект", ("Java · Kotlin · Python · TypeScript", "исходники и build-файлы"), stroke=GREEN, title_color=GREEN))
    b.append(box(1230, 300, 400, 100, "JDK / javac", ("Compiler API", "type attribution"), stroke=GREEN, title_color=GREEN))
    b.append(box(1230, 440, 400, 100, "Node.js / TypeScript", ("TS Compiler API", "локальный пакет typescript"), stroke=GREEN, title_color=GREEN))
    b.append(box(1230, 580, 400, 100, "Maven / Gradle кэши", ("~/.m2 · modules-2", "офлайн classpath"), stroke=GREEN, title_color=GREEN))
    b.append(box(1230, 720, 400, 100, "Graphiti + Neo4j", ("планируемая память", "нужен внешний LLM"), stroke=SLATE, title_color=SLATE, dash="6 4"))

    # Связи.
    b.append(arrow([(210, 310), (210, 420)], color=PURPLE, width=1.8))
    b.append(label(250, 365, "цель", size=11, fill=PURPLE))
    b.append(arrow([(360, 240), (460, 325)], color=BLUE, width=1.8))
    b.append(label(405, 270, "CLI", size=11, fill=BLUE))
    b.append(arrow([(360, 470), (460, 440)], color=PURPLE, width=1.8))
    b.append(label(400, 500, "MCP stdio", size=11, fill=PURPLE))

    b.append(arrow([(1040, 330), (1230, 210)], color=GREEN, width=1.8))
    b.append(label(1115, 250, "читает", size=11, fill=GREEN))
    b.append(arrow([(1040, 370), (1230, 350)], color=GREEN, width=1.8))
    b.append(label(1110, 378, "javac", size=11, fill=GREEN))
    b.append(arrow([(1040, 440), (1230, 490)], color=GREEN, width=1.8))
    b.append(label(1105, 470, "TS API", size=11, fill=GREEN))
    b.append(arrow([(1040, 500), (1230, 630)], color=GREEN, width=1.8))
    b.append(label(1100, 580, "classpath", size=11, fill=GREEN))

    b.append(arrow([(720, 550), (720, 610)], color=SLATE, width=1.8, head_start=True, head=True))
    b.append(label(755, 590, "state", size=11, fill=SLATE))
    b.append(arrow([(1040, 520), (1230, 770)], color=SLATE, width=1.4, dash="6 4"))
    b.append(label(1105, 700, "planned", size=11, fill=SLATE))

    b.append(text(60, 840, "Всё локально: aiplat не ходит в сеть и не выполняет код анализируемого проекта.", size=13, fill=MUTED, anchor="start"))
    b.append(text(60, 864, "Graphiti/Neo4j установлены, но не подключены: для сущностей нужен внешний LLM/embeddings.", size=13, fill=MUTED, anchor="start"))

    return svg_doc(1700, 900, "\n".join(b), title="C4 Level 1: контекст aiplat")


def sequence_compaction() -> str:
    """Sequence: plugin, context pack и компакция."""
    b: list[str] = []
    b.append(text(60, 58, "Sequence: context pack, плагин и компакция", size=30, anchor="start", weight="700"))
    b.append(
        text(
            60,
            92,
            "Что происходит от промпта до следующего запроса: карточка, journal, pack, гейт и handoff.",
            size=16,
            fill=MUTED,
            anchor="start",
        )
    )

    actors = [
        (120, "Пользователь", BLUE),
        (400, "OpenCode Agent", PURPLE),
        (680, "aiplat-context", GREEN),
        (960, "aiplat CLI / MCP", BLUE),
        (1240, "SQLite state.db", SLATE),
    ]
    for x, name, color in actors:
        b.append(box(x - 100, 120, 200, 60, name, stroke=color, title_color=color, title_size=16))
        b.append(f'<line x1="{x}" y1="180" x2="{x}" y2="1120" stroke="{LINE}" stroke-width="1.2" stroke-dasharray="5 5"/>')

    def msg(y: float, x1: float, x2: float, label_text: str, *, color: str = INK, dash: str | None = None) -> None:
        b.append(arrow([(x1, y), (x2, y)], color=color, width=1.6, dash=dash))
        mid = (x1 + x2) / 2
        b.append(label(mid, y - 14, label_text, size=11, fill=color))

    msg(240, 120, 400, "промпт")
    msg(280, 400, 680, "prompt hook")
    msg(320, 680, 960, "aiplat brief")
    msg(360, 960, 1240, "state")
    msg(390, 1240, 960, "index + decisions", dash="4 4")
    msg(420, 960, 680, "brief", dash="4 4")
    msg(460, 680, 400, "instructions.entry", dash="4 4")

    msg(520, 400, 680, "read / edit / write")
    msg(560, 680, 960, "context note (path only)")
    msg(600, 960, 1240, "journal")
    msg(630, 680, 960, "reindex after edit", color=GREEN)
    msg(660, 960, 1240, "incremental index", color=GREEN, dash="4 4")

    msg(730, 400, 680, "compaction hook")
    msg(770, 680, 960, "context pack")
    msg(810, 960, 1240, "task · decisions · files")
    msg(840, 1240, 960, "rows", dash="4 4")
    msg(870, 960, 680, "pack + quality", dash="4 4")

    # Гейт и ветки.
    b.append(rect(720, 900, 260, 76, fill=AMBER_FILL, stroke=AMBER, rx=8, width=1.4, dash="5 4"))
    b.append(text(850, 922, "packUsable?", size=13, weight="600"))
    b.append(text(850, 942, "да → handoff", size=11, fill=MUTED))
    b.append(text(850, 958, "нет → model summary", size=11, fill=MUTED))
    b.append(arrow([(680, 1000), (680, 940)], color=AMBER, width=1.6, dash="4 4"))

    msg(1010, 680, 400, "handoff / brief", color=GREEN)
    msg(1040, 680, 1240, "checkpoint + JSONL", color=SLATE)
    msg(1070, 680, 400, "instructions.entry", color=GREEN, dash="4 4")
    msg(1100, 400, 120, "ответ", color=BLUE, dash="4 4")

    b.append(text(60, 1140, "hybrid: packUsable → детерминированный handoff; иначе остаётся модельная summary.", size=13, fill=MUTED, anchor="start"))
    b.append(text(60, 1164, "Код не пересказывается: pack содержит file:line, агент читает исходник с диска.", size=13, fill=MUTED, anchor="start"))

    return svg_doc(1450, 1200, "\n".join(b), title="Sequence: context pack и компакция")


def main() -> None:
    render("logical", logical())
    render("task-process", bpmn())
    render("graph-flow", graph_flow())
    render("c4-context", c4_context())
    render("sequence-compaction", sequence_compaction())


if __name__ == "__main__":
    main()
