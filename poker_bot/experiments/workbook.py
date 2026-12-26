"""The Excel workbook that run_sets keeps up to date. Totals are formulas on the Data sheet."""

import os
from datetime import datetime

from openpyxl import Workbook
from openpyxl.chart import LineChart, Reference
from openpyxl.chart.shapes import GraphicalProperties
from openpyxl.drawing.line import LineProperties
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter as letter

SESSIONS = 5  # per set
FIELDS = (  # what is stored per player and set
    "hands",
    "profit",
    "fair",  # profit with all-in luck removed
    "fair_sq",  # sum of squares, for the margin of error
    "won",
    "shows",  # showdowns
    "shows_won",
    "taken",  # what the main bot took from this player
    "fair_taken",
    "fair_taken_sq",
    "best",
    "worst",
)
COUNTS = ("hands", "won", "shows", "shows_won")

FONT = "Arial"
HEADER_FILL = PatternFill("solid", fgColor="1F4E78")
TOTAL_FILL = PatternFill("solid", fgColor="DDEBF7")
THIN_LINE = Border(bottom=Side(style="thin", color="D9D9D9"))
NUMBER, PERCENT, COUNT = "#,##0.0;-#,##0.0;0.0", "0.0%", "#,##0"
SET_NUMBER = '"Set "0'


# ---------------------------------------------------------------- writing cells
def put(
    sheet,
    row,
    column,
    value,
    fmt=None,
    bold=False,
    fill=None,
    color="000000",
    wrap=False,
    align=None,
):
    cell = sheet.cell(row, column, value)
    cell.font, cell.border = Font(name=FONT, size=10, bold=bold, color=color), THIN_LINE
    if fmt:
        cell.number_format = fmt
    if fill:
        cell.fill = fill
    if wrap or align:
        cell.alignment = Alignment(wrap_text=wrap, horizontal=align, vertical="center")
    return cell


def put_header(sheet, row, names):
    for i, name in enumerate(names, 1):
        align = "left" if i == 1 else "center"
        put(sheet, row, i, name, None, True, HEADER_FILL, "FFFFFF", True, align)


def put_title(sheet, text, notes):
    sheet.sheet_view.showGridLines = False
    sheet["A1"] = text
    sheet["A1"].font = Font(name=FONT, size=14, bold=True)
    for i, note in enumerate(notes, 2):
        sheet.cell(i, 1, note).font = Font(name=FONT, size=10, color="595959")


# ---------------------------------------------------------------- pieces of formulas
def margin(hands, total, squares):
    """95% margin on bb/100, from the number of hands, the total and the sum of squares."""
    return f"196*SQRT(({squares}-({total})^2/{hands})/({hands}-1)/{hands})"


def share(part, whole):
    return f'IF({whole}=0,"",{part}/{whole})'


class Results:
    """The finished sets, and formulas that look them up on the Data sheet."""

    def __init__(self, config, sets, target):
        self.config, self.sets, self.target = config, sets, target
        self.main, self.names = config["main"], list(sets[0]["players"])
        self.done = len(sets)
        self.last_row = 1 + self.done * len(self.names)

    def _range(self, field):
        column = letter(["Set", "Player", *FIELDS].index(field) + 1)
        return f"Data!${column}$2:${column}${self.last_row}"

    def total(self, field, player, number=None):
        """Sum of a field for a player, in one set or in all of them."""
        formula = f"SUMIFS({self._range(field)},{self._range('Player')},{player}"
        if number:
            formula += f",{self._range('Set')},{number}"
        return formula + ")"


# ---------------------------------------------------------------- the sheets
def fill_data(sheet, results):
    """One row per player and set."""
    main = results.main
    headings = [
        "Set",
        "Player",
        "Hands",
        "Profit (bb)",
        "Profit, luck removed (bb)",
        "Luck removed, sum of squares",
        "Hands won",
        "Showdowns",
        "Showdowns won",
        f"Taken by {main} (bb)",
        f"Taken by {main}, luck removed (bb)",
        "Taken, luck removed, sum of squares",
        "Best hand (bb)",
        "Worst hand (bb)",
    ]
    put_header(sheet, 1, headings)
    row = 1
    for finished in results.sets:
        for name in results.names:
            row += 1
            put(sheet, row, 1, finished["set"])
            put(sheet, row, 2, name)
            for column, field in enumerate(FIELDS, 3):
                value = finished["players"][name][field]
                if field in COUNTS:
                    put(sheet, row, column, int(value), COUNT)
                else:
                    put(sheet, row, column, round(value, 4), NUMBER)
    sheet.freeze_panes = "C2"
    sheet.auto_filter.ref = f"A1:{letter(len(headings))}{row}"


def fill_results(sheet, results):
    """One row per set for the main bot, a total and a chart."""
    main, target, done = results.main, results.target, results.done
    updated = results.sets[-1]["finished"].replace("T", " ")
    put_title(
        sheet,
        f"{main}: {target} sets of {results.config['hands']:,} hands",
        [
            f"{done} of {target} sets finished. Last update {updated}.",
            "All amounts are in big blinds (bb). bb/100 means big blinds won per 100 hands.",
            "Luck is how much better or worse all-in hands paid than the odds when the last "
            "chips went in.",
        ],
    )
    headings = [
        "Set",
        "Finished",
        "Hands",
        "Profit (bb)",
        "All-in luck (bb)",
        "Profit, luck removed (bb)",
        "bb/100",
        "bb/100, luck removed",
        "95% margin (±)",
        "Hands won",
        "Showdowns",
        "Showdowns won",
        "Best hand (bb)",
        "Worst hand (bb)",
    ]
    put_header(sheet, 6, headings)
    first, last = 7, 6 + target
    for number in range(1, target + 1):
        row = first + number - 1
        put(sheet, row, 1, number, align="left")
        if number <= done:
            _fill_finished_set(sheet, results, row, results.sets[number - 1]["finished"])
        else:
            for column in range(2, len(headings) + 1):
                waiting = "waiting" if column == 2 else None
                put(sheet, row, column, waiting, color="A6A6A6")
    _fill_all_sets(sheet, results, first, last)
    sheet.add_chart(_results_chart(sheet, main, done), f"A{last + 3}")
    sheet.freeze_panes = "B7"


def _fill_finished_set(sheet, results, row, finished):
    def total(field):
        return results.total(field, f'"{results.main}"', f"$A{row}")

    put(sheet, row, 2, datetime.fromisoformat(finished), "yyyy-mm-dd hh:mm")
    formulas = [
        (total("hands"), COUNT),
        (total("profit"), NUMBER),
        (f"D{row}-F{row}", NUMBER),
        (total("fair"), NUMBER),
        (f"100*D{row}/C{row}", NUMBER),
        (f"100*F{row}/C{row}", NUMBER),
        (margin(f"C{row}", f"F{row}", total("fair_sq")), NUMBER),
        (f"{total('won')}/C{row}", PERCENT),
        (total("shows"), COUNT),
        (share(total("shows_won"), f"K{row}"), PERCENT),
        (total("best"), NUMBER),
        (total("worst"), NUMBER),
    ]
    for column, (formula, fmt) in enumerate(formulas, 3):
        put(sheet, row, column, "=" + formula, fmt)


def _fill_all_sets(sheet, results, first, last):
    def total(field):
        return results.total(field, f'"{results.main}"')

    def column_total(column, function="SUM"):
        return f"{function}({column}{first}:{column}{last})"

    row = last + 1
    put(sheet, row, 1, "All sets", bold=True, fill=TOTAL_FILL)
    put(sheet, row, 2, None, fill=TOTAL_FILL)
    formulas = [
        (column_total("C"), COUNT),
        (column_total("D"), NUMBER),
        (column_total("E"), NUMBER),
        (column_total("F"), NUMBER),
        (f"100*D{row}/C{row}", NUMBER),
        (f"100*F{row}/C{row}", NUMBER),
        (margin(f"C{row}", f"F{row}", total("fair_sq")), NUMBER),
        (f"{total('won')}/C{row}", PERCENT),
        (column_total("K"), COUNT),
        (share(total("shows_won"), f"K{row}"), PERCENT),
        (column_total("M", "MAX"), NUMBER),
        (column_total("N", "MIN"), NUMBER),
    ]
    for column, (formula, fmt) in enumerate(formulas, 3):
        put(sheet, row, column, "=" + formula, fmt, True, TOTAL_FILL)


def _results_chart(sheet, main, done):
    """bb/100 in each set, as played and with luck removed."""
    chart = LineChart()
    chart.title, chart.height, chart.width = f"{main}: bb/100 in each set", 8.5, 24
    chart.roundedCorners = False
    for column, color in ((7, "9DC3E6"), (8, "1F4E78")):
        values = Reference(sheet, min_col=column, min_row=6, max_row=6 + done)
        chart.add_data(values, titles_from_data=True)
        series = chart.series[-1]
        series.smooth = False
        series.graphicalProperties.line.solidFill = color
        series.graphicalProperties.line.width = 25400
        series.marker.symbol, series.marker.size = "circle", 7
        series.marker.graphicalProperties.solidFill = color
        series.marker.graphicalProperties.line.solidFill = color
    chart.set_categories(Reference(sheet, min_col=1, min_row=7, max_row=6 + done))
    chart.x_axis.title, chart.y_axis.title = "Set", "bb/100"
    chart.y_axis.number_format = "#,##0"
    chart.x_axis.delete = chart.y_axis.delete = False
    chart.x_axis.tickLblPos = "low"
    grid = GraphicalProperties(ln=LineProperties(solidFill="D9D9D9"))
    chart.y_axis.majorGridlines.spPr = grid
    chart.legend.position = "b"
    for part in (chart.title, chart.x_axis.title, chart.y_axis.title, chart.legend):
        part.overlay = False
    return chart


def fill_bots(sheet, results):
    """Every player in every set: a table for each measure."""
    put_title(
        sheet,
        "Every bot, set by set",
        ["Use the first table to compare bots: taking luck out makes it the fairest measure."],
    )

    def rate_formula(player, number=None):
        fair, hands = results.total("fair", player, number), results.total("hands", player, number)
        return f"100*{fair}/{hands}"

    def profit_formula(player, number=None):
        return results.total("profit", player, number)

    def won_formula(player, number=None):
        return f"{results.total('won', player, number)}/{results.total('hands', player, number)}"

    row = _fill_bot_table(
        sheet, results, 4, "bb/100, luck removed", rate_formula, NUMBER, ranked=True
    )
    row = _fill_bot_table(sheet, results, row, "Profit (bb)", profit_formula, NUMBER)
    _fill_bot_table(sheet, results, row, "Hands won", won_formula, PERCENT)
    sheet.freeze_panes = "B4"


def _fill_bot_table(sheet, results, row, name, formula, fmt, ranked=False):
    """Returns the row where the next table goes."""
    names, target = results.names, results.target
    all_sets = target + 2  # the column after the last set
    put(sheet, row, 1, name, bold=True).border = Border()
    header = row + 1
    extra = ["All sets", "95% margin (±)", "Rank"] if ranked else ["All sets"]
    put_header(sheet, header, ["Bot", *range(1, target + 1), *extra])
    for column in range(2, target + 2):
        sheet.cell(header, column).number_format = SET_NUMBER

    top, bottom = header + 1, header + len(names)
    for row, bot in enumerate(names, top):
        is_main, player = bot == results.main, f"$A{row}"
        put(sheet, row, 1, bot, bold=is_main)
        for number in range(1, target + 1):
            column = 1 + number
            finished = number <= results.done
            value = "=" + formula(player, f"{letter(column)}${header}") if finished else None
            put(sheet, row, column, value, fmt, is_main)
        put(sheet, row, all_sets, "=" + formula(player), fmt, True, TOTAL_FILL)
        if ranked:
            fields = [results.total(field, player) for field in ("hands", "fair", "fair_sq")]
            put(sheet, row, all_sets + 1, "=" + margin(*fields), NUMBER, False, TOTAL_FILL)
            column = letter(all_sets)
            rank = f"=RANK({column}{row},{column}${top}:{column}${bottom})"
            put(sheet, row, all_sets + 2, rank, "0", True, TOTAL_FILL)
    return bottom + 2


def fill_targets(sheet, results):
    """Where the main bot's money comes from."""
    main, target = results.main, results.target
    put_title(
        sheet,
        f"Who {main} wins from",
        [
            f"{main}'s bb/100 from each bot, luck removed. Negative means it loses to that bot.",
            "Target or Avoid only appears when the result is larger than the 95% margin.",
        ],
    )
    extra = ["All sets", "95% margin (±)", "Verdict", "Actual profit (bb)"]
    put_header(sheet, 5, ["Bot", *range(1, target + 1), *extra])
    for column in range(2, target + 2):
        sheet.cell(5, column).number_format = SET_NUMBER

    all_sets = target + 2
    for row, bot in enumerate(results.names[1:], 6):

        def total(field, number=None):
            return results.total(field, f"$A{row}", number)

        put(sheet, row, 1, bot)
        for number in range(1, target + 1):
            heading = f"{letter(1 + number)}$5"
            formula = f"=100*{total('fair_taken', heading)}/{total('hands', heading)}"
            put(sheet, row, 1 + number, formula if number <= results.done else None, NUMBER)
        rate, error = f"{letter(all_sets)}{row}", f"{letter(all_sets + 1)}{row}"
        rate_formula = f"=100*{total('fair_taken')}/{total('hands')}"
        margin_formula = "=" + margin(total("hands"), total("fair_taken"), total("fair_taken_sq"))
        verdict = f'=IF({rate}-{error}>0,"Target",IF({rate}+{error}<0,"Avoid","Unclear"))'
        put(sheet, row, all_sets, rate_formula, NUMBER, True, TOTAL_FILL)
        put(sheet, row, all_sets + 1, margin_formula, NUMBER, False, TOTAL_FILL)
        put(sheet, row, all_sets + 2, verdict, None, True, TOTAL_FILL, align="center")
        put(sheet, row, all_sets + 3, f"={total('taken')}", NUMBER, False, TOTAL_FILL)
    sheet.freeze_panes = "B6"


SETTING_NAMES = dict(
    samples="Thinking time (hands simulated)",
    probe="Curiosity",
    decay="Memory (decay per action)",
    fold_prior="Assumed fold rate: small, medium, large, overbet",
    risk="Caution when betting",
    sizes="Bet sizes (share of pot)",
    realise="Confidence when calling: preflop, flop, turn, river",
    realise_bet="Confidence when betting: preflop, flop, turn, river",
    edge="Stick to BalancedBot after the flop",
)


def fill_settings(sheet, results):
    config = results.config
    put_title(
        sheet,
        "What was played",
        ["The same for every set. Each set uses new cards and starts with an empty memory."],
    )
    put_header(sheet, 4, ["Setting", "Value"])
    rows = [
        ("Main bot", results.main),
        ("Opponents", ", ".join(config["opponents"])),
        ("Hands per set", config["hands"]),
        (
            "How a set is split",
            f"{SESSIONS} sessions played side by side, each with its own memory",
        ),
        ("Blinds and stacks", "0.5 / 1 bb, everyone starts every hand with 100 bb"),
        ("Settings from", config["source"]),
    ]
    for key, value in config["settings"].items():
        if isinstance(value, list):
            value = ", ".join(f"{x:g}" for x in value)
        rows.append((SETTING_NAMES.get(key, key), value))
    for row, (name, value) in enumerate(rows, 5):
        put(sheet, row, 1, name, wrap=True)
        put(sheet, row, 2, value, wrap=True, align="left")


# ---------------------------------------------------------------- the whole workbook
def build_workbook(config, sets, target, path):
    """Returns False if the file could not be replaced because it is open in Excel."""
    results = Results(config, sets, target)
    workbook = Workbook()
    sheets = {"Results": workbook.active}
    sheets["Results"].title = "Results"
    for name in ("Bots", "Targets", "Data", "Settings"):
        sheets[name] = workbook.create_sheet(name)

    fill_data(sheets["Data"], results)
    fill_results(sheets["Results"], results)
    fill_bots(sheets["Bots"], results)
    fill_targets(sheets["Targets"], results)
    fill_settings(sheets["Settings"], results)

    widths = {  # first column, the others
        "Results": (10, 13),
        "Bots": (21, 11),
        "Targets": (21, 11),
        "Data": (7, 15),
        "Settings": (48, 60),
    }
    for name, (first, others) in widths.items():
        sheet = sheets[name]
        for column in range(1, sheet.max_column + 1):
            sheet.column_dimensions[letter(column)].width = first if column == 1 else others
        sheet.page_setup.orientation = "landscape"
        sheet.page_setup.fitToWidth, sheet.page_setup.fitToHeight = 1, 0
        sheet.sheet_properties.pageSetUpPr.fitToPage = True
    sheets["Results"].column_dimensions["B"].width = 17
    sheets["Results"].row_dimensions[6].height = 42
    sheets["Data"].row_dimensions[1].height = 42
    sheets["Targets"].row_dimensions[5].height = 30
    workbook.calculation.fullCalcOnLoad = True

    temporary = path.with_suffix(".tmp")
    workbook.save(temporary)
    try:
        os.replace(temporary, path)
        return True
    except PermissionError:  # Excel locks the files it has open
        temporary.unlink()
        return False
