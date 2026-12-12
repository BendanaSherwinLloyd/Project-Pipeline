import os
import sqlite3
from contextlib import closing

import flet as ft

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "analytics.db")

RED, DEEP, INK, MUTED = "#A61E22", "#5F0F12", "#1C1B1F", "#6B6770"
BG, WHITE, LINE = "#F4F3F5", "#FFFFFF", "#E7E5E9"
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
QUERIES = {
    "summary": ("weekly_net_profit_summary", "summary_date"),
    "margins": ("weekly_profit_margins", "gross_profit DESC"),
    "fuel": ("weekly_consumption_share", "liters_sold DESC"),
    "heat": ("weekly_demand_heatmap", "day_of_week, hour_of_day"),
    "staff": ("weekly_attendant_rankings", "rank"),
}


def query(sql, args=()):
    with closing(sqlite3.connect(DB_PATH)) as conn:
        conn.row_factory = sqlite3.Row
        return [dict(r) for r in conn.execute(sql, args)]


def num(row, key):
    return float(row.get(key) or 0)


def peso(v):
    return f"₱{v:,.2f}"


def hour(h):
    return f"{h % 12 or 12} {'AM' if h < 12 else 'PM'}"


def text(value, size=13, color=INK, bold=False, **kw):
    return ft.Text(value, size=size, color=color, weight=ft.FontWeight.BOLD if bold else None, **kw)


def card(content, bgcolor=WHITE, **kw):
    return ft.Container(content=content, bgcolor=bgcolor, border_radius=12, padding=18, **kw)


def kpi(label, value, note, hero=False):
    main, sub = (WHITE, "#F2C9CA") if hero else (INK, MUTED)
    return card(
        ft.Column(spacing=2, controls=[
            text(label, 13, sub),
            text(value, 28 if hero else 22, main, True),
            text(note, 12, sub),
        ]),
        DEEP if hero else WHITE,
        expand=4 if hero else 3,
        height=104,
    )


def bar_row(name, detail, value, ratio, color=RED):
    return ft.Row(spacing=10, controls=[
        ft.Column(width=165, spacing=0, controls=[text(name, bold=True), text(detail, 11, MUTED)]),
        ft.ProgressBar(value=max(0, min(ratio, 1)), expand=True, bar_height=12,
                       border_radius=7, color=color, bgcolor=BG),
        text(value, bold=True, width=95, text_align=ft.TextAlign.RIGHT),
    ])


def margins_view(rows):
    top = max((num(r, "revenue") for r in rows), default=0) or 1
    bars = [
        bar_row(r.get("product_name") or "Unknown",
                f"{r.get('category')}, {num(r, 'margin_percent'):.1f}% margin",
                peso(num(r, "gross_profit")), num(r, "revenue") / top,
                RED if r.get("category") == "Fuel" else INK)
        for r in rows
    ]
    return [text("Bar length is revenue. Figure on the right is gross profit. Red is fuel, black is oil.", 12, MUTED), *bars]


def fuel_view(rows):
    return [
        bar_row(r.get("fuel_name") or f"Fuel #{r.get('fuel_id')}",
                f"{num(r, 'volume_share_percent'):.1f}% of liters, {num(r, 'revenue_share_percent'):.1f}% of revenue",
                f"{num(r, 'liters_sold'):,.2f} L", num(r, "volume_share_percent") / 100)
        for r in rows
    ]


def heat_view(rows):
    if not rows:
        return []
    cells = {(int(num(r, "day_of_week")), int(num(r, "hour_of_day"))): r for r in rows}
    hours = range(24)
    top = max(num(r, "transaction_count") for r in rows) or 1
    shades = ["#F8DEDF", "#EBA5A7", "#CC5256", RED]

    def cell(day, h):
        r = cells.get((day, h), {})
        n = int(num(r, "transaction_count"))
        level = min(int(n / top * 4), 3)
        return ft.Container(
            expand=True, height=42, border_radius=5, alignment=ft.Alignment.CENTER,
            bgcolor=shades[level] if n else BG,
            tooltip=f"{DAYS[day]} {hour(h)}: {n} transactions, {peso(num(r, 'total_revenue'))}",
            content=text(str(n) if n else "", 11, WHITE if level > 1 else INK),
        )

    header = ft.Row(spacing=3, controls=[
        ft.Container(width=40),
        *[text(hour(h).replace(" ", "\n"), 10, MUTED, expand=True, text_align=ft.TextAlign.CENTER) for h in hours],
    ])
    grid = [ft.Row(spacing=3, controls=[text(d, 12, width=40), *[cell(i, h) for h in hours]])
            for i, d in enumerate(DAYS)]
    return [header, ft.Column(spacing=3, controls=grid)]


def staff_view(rows):
    top = max((num(r, "total_revenue") for r in rows), default=0) or 1
    return [
        bar_row(f"{int(num(r, 'rank'))}. {r.get('attendant_name') or 'Unknown'}",
                f"{num(r, 'liters_sold'):,.0f} L, {int(num(r, 'total_transactions'))} transactions",
                peso(num(r, "total_revenue")), num(r, "total_revenue") / top)
        for r in rows
    ]


def main(page: ft.Page):
    page.title = "GAStoKITA weekly analytics"
    page.theme_mode = ft.ThemeMode.LIGHT
    page.theme = ft.Theme(color_scheme_seed=RED)
    page.bgcolor = BG
    page.padding = 20
    page.spacing = 14
    page.scroll = ft.ScrollMode.AUTO
    page.window.maximized = True

    data = {}
    kpis = ft.Row(spacing=14)
    week = ft.Dropdown(width=190, label="Week ending", bgcolor=WHITE)
    panels = {
        "margins": ("Profit margins (bar: revenue, figure: gross profit)", margins_view),
        "fuel": ("Fuel share", fuel_view),
        "heat": ("Demand by day and hour", heat_view),
        "staff": ("Attendant ranking", staff_view),
    }
    bodies = {k: ft.Column(spacing=12) for k in panels}

    def panel(key, size=None):
        return card(ft.Column(spacing=14, controls=[text(panels[key][0], 15, bold=True), bodies[key]]),
                    expand=size)

    def show():
        for key, (_, view) in panels.items():
            rows = data.get(key)
            content = view(rows) if rows else [text("No records for this week.", color=MUTED)]
            if key == "margins" and rows:
                content = content[1:]  # the card title already explains the bars
            bodies[key].controls = content
        page.update()

    def load_week(e=None):
        data.clear()
        for key, (table, order) in QUERIES.items():
            data[key] = query(f"SELECT * FROM {table} WHERE summary_date = ? ORDER BY {order}", (week.value,))
        s = data["summary"][0] if data["summary"] else {}
        busy = {}
        for r in data["heat"]:
            h = int(num(r, "hour_of_day"))
            busy[h] = busy.get(h, 0) + int(num(r, "transaction_count"))
        peak = max(busy, key=busy.get) if busy else None
        kpis.controls = [
            kpi("Net profit", peso(num(s, "net_profit")), f"{num(s, 'net_margin_percent'):.2f}% net margin", True),
            kpi("Revenue", peso(num(s, "total_revenue")),
                f"Fuel {peso(num(s, 'fuel_revenue'))}, oil {peso(num(s, 'oil_revenue'))}"),
            kpi("Expenses", peso(num(s, "total_expenses")), f"{int(num(s, 'total_transactions'))} transactions"),
            kpi("Busiest hour", hour(peak) if peak is not None else "None",
                f"{busy.get(peak, 0)} transactions this week"),
        ]
        show()

    def refresh(e=None):
        try:
            if not os.path.isfile(DB_PATH):
                raise FileNotFoundError(f"No database at {DB_PATH}. Run run_pipeline.py, then refresh.")
            dates = [r["summary_date"] for r in query(
                "SELECT DISTINCT summary_date FROM weekly_net_profit_summary ORDER BY summary_date DESC")]
            week.options = [ft.DropdownOption(key=d, text=d) for d in dates]
            week.value = week.value if week.value in dates else (dates[0] if dates else None)
            load_week()
        except (OSError, sqlite3.Error) as error:
            kpis.controls = []
            for body in bodies.values():
                body.controls = []
            bodies["margins"].controls = [text(str(error), color=RED)]
            page.update()

    week.on_select = load_week

    page.add(
        ft.Row(controls=[
            text("Weekly station analytics", 24, bold=True, expand=True),
            week,
            ft.IconButton(ft.Icons.REFRESH, tooltip="Refresh data", on_click=refresh),
        ]),
        kpis,
        ft.Row(spacing=14, vertical_alignment=ft.CrossAxisAlignment.START, controls=[
            panel("margins", 1),
            ft.Column(expand=1, spacing=14, horizontal_alignment=ft.CrossAxisAlignment.STRETCH,
                      controls=[panel("fuel"), panel("staff")]),
        ]),
        ft.Row(controls=[panel("heat", 1)]),
    )
    refresh()


if __name__ == "__main__":
    ft.run(main)