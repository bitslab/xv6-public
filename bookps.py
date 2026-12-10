#!/usr/bin/env python3

# Typeset the numbered xv6 listing as PostScript, two pages to a landscape
# A4 sheet, ready for ps2pdf.  Definitions are set bold and comments oblique
# and grey; every use of a name links to its definition, and hidden marks
# let Ctrl-F find definitions, files and structs.
#
# The manifest, written by runoff, has one section per line, tab separated:
#   style (code, index or plain), pad (pad or nopad), path, running title

import collections
import os
import re
import sys

AUTO = -1.0       # a LAYOUT value meaning "derive this from the others"
MM = 72.0 / 25.4  # PostScript points per millimetre

LAYOUT = {
    "sheet_w": 297.0, "sheet_h": 210.0,                      # A4 landscape
    "margin_top": 18.0, "margin_bottom": 10.0, # top margin is bigger for binding
    "margin_left": 13.0, "margin_right": 13.0,

    "col_gap": 8.0, "col1_x": AUTO, "col2_x": AUTO, # columns gap is arbitrary

    "chars_per_line": 80, "lines_per_page": 50,
    "font_size": AUTO, "leading": AUTO, "tab_width": 8,

    "header_gap": 6.5, "footer_gap": 6.0,

    "font": "LucidaSans-Typewriter83",
    "font_bold": "Courier-Bold",
    "font_file": "LucidaSans-Typewriter83",
    "bold_mode": "stroke",
    "bold_offset": 0.030,                   # em, bold_mode "double" only
    "bold_stroke": 0.035,                   # em, bold_mode "stroke" only

    # Font variations for comments and line numbers
    "oblique": 0.21, "comment_grey": 0.20, "lineno_grey": 0.35,
    "boldnum_grey": 0.0,

    # Links
    "links": 1, "link_rise": 1.0,

    # d:<function_name> finds declaration, f:<file_name> finds file,
    # s:<struct_name> finds struct
    "find_marks": 1, "find_prefix": "d:", "file_prefix": "f:",
    "struct_prefix": "s:",
}

INT_KEYS = frozenset(("chars_per_line", "lines_per_page", "tab_width"))
STR_KEYS = frozenset(("font", "font_bold", "font_file", "bold_mode",
                      "find_prefix", "file_prefix", "struct_prefix"))

# How each style is drawn, by operators defined in prolog().  STRUCT draws
# as PLAIN; it only tells draw() where a struct's search mark goes.
PLAIN, BOLD, COMMENT, LINENO, HIDDEN, STRUCT, BOLDNUM = (
    "plain", "bold", "comment", "lineno", "hidden", "struct", "boldnum")
PS_OP = {PLAIN: "XS", BOLD: "B", COMMENT: "C", LINENO: "N", HIDDEN: "H",
         STRUCT: "XS", BOLDNUM: "NB"}

PREFIX = 5                              # width of runoff1's "NNNN " stamp
# The space is optional: load() strips it from runoff1's number-only lines.
NUMBERED = re.compile(r"^\d{4}(?= |$)")
SHEET = re.compile(r"^(\d\d)\d\d(?= |$)")
DOC = re.compile(r"//DOC.*")

# K&R style: a function definition's name starts in column 0, a call's never.
FUNCDEF = re.compile(r"^(?P<name>[A-Za-z_][A-Za-z0-9_]*)[ \t]*\(")

# Words that can open a line as "word(" without being a definition.
NOT_FUNCDEF = frozenset(
    "break case continue default do else for goto if return sizeof switch while".split())

# The name of a struct whose body opens here.
STRUCTDEF = re.compile(r"^struct\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)\s*\{")

# The name a #define introduces, object like or function like.
MACRODEF = re.compile(r"^\s*#\s*define\s+(?P<name>[A-Za-z_][A-Za-z0-9_]*)")

# In a .S file a '#' opens a comment unless it opens one of these.
DIRECTIVE = re.compile(r"#\s*([a-z]+)")
DIRECTIVES = frozenset(
    "include define undef if ifdef ifndef elif else endif error warning"
    " pragma line".split())

# What comments() stops at, and the string and char literals it steps over.
TOKEN = re.compile(r"""\"(?:\\.|[^"\\])*"?|'(?:\\.|[^'\\])*'?|//|/\*|\#""")


def emphasis(code, macros):
    """Ranges of `code` to bold, and whether the line defines a function."""
    # macros tells SYSCALL(fork) in column 0 from a function definition.
    m =MACRODEF.match(code) or FUNCDEF.match(code)
    if m and (m.re is MACRODEF or (m.group("name") not in NOT_FUNCDEF
                                   and m.group("name") not in macros)):
        return [(m.start("name"), m.end("name"))], m.re is FUNCDEF
    return [], False


def comments(code, asm, in_block):
    """Comment and literal ranges of one line, and whether a block is open."""
    spans, lits, i, start, n = [], [], 0, 0, len(code)
    while True:
        if in_block:
            end = code.find("*/", i)
            if end < 0:
                break
            spans.append((start, end + 2))
            in_block, i = False, end + 2
            continue
        m = TOKEN.search(code, i)
        if not m:
            return spans, lits, False
        if m.group() == "/*":
            in_block, start = True, m.start()
        elif m.group() == "//" or (m.group() == "#" and asm and not (
                (d := DIRECTIVE.match(code, m.start()))
                and d.group(1) in DIRECTIVES)):
            spans.append((m.start(), n))
            return spans, lits, False
        elif m.group()[0] in "\"'":
            lits.append((m.start(), m.end()))
        i = m.end()
    if start < n:
        spans.append((start, n))
    return spans, lits, True


# A name, but not the x10 of 0x10 and not a struct member.
IDENT = re.compile(r"(?<![A-Za-z0-9_])(?<!\.)(?<!->)[A-Za-z_][A-Za-z0-9_]*")


def uses(code, skip):
    """(column, width, name) for names in one line outside the `skip` ranges."""
    return [(m.start(), len(m.group()), m.group())
            for m in IDENT.finditer(code)
            if not any(s <= m.start() < e for s, e in skip)]


# A table of contents entry (sheet number and file name), and a line number.
SHEETREF = re.compile(r"(?<!\d)\d\d(?!\d) \S+")
LINEREF = re.compile(r"(?<!\d)\d{4}(?!\d)")


def index_links(line):
    """Links out of the table of contents and the cross-reference."""
    return ([(m.start(), m.end() - m.start(), m.group()[:2])
             for m in SHEETREF.finditer(line)]
            + [(m.start(), 4, m.group()) for m in LINEREF.finditer(line)])


def style_line(line, sec_style, asm, macros, in_block):
    """Split one line into (column, text, style) runs, and find its links."""
    if sec_style == "index":
        return [(0, line, PLAIN)], index_links(line), in_block
    if sec_style != "code" or not NUMBERED.match(line):
        return [(0, line, PLAIN)], [], in_block

    code = line[PREFIX:]
    found, lits, still_open = comments(code, asm, in_block)
    spans = [(s + PREFIX, e + PREFIX, COMMENT) for s, e in found]
    defined, numstyle = [], LINENO
    if not in_block:
        bold, is_func = emphasis(code, macros)
        for start, end in bold:
            if not any(start < ce and end > cs for cs, ce in found):
                defined.append((start, end))
                spans.append((start + PREFIX, end + PREFIX, BOLD))
                if is_func:
                    numstyle = BOLDNUM
        m = STRUCTDEF.match(code)
        if m:
            spans.append((m.start("name") + PREFIX, m.end("name") + PREFIX,
                          STRUCT))
    spans.append((0, PREFIX, numstyle))
    spans.sort()

    # Names link from their uses: not from comments, literals or definitions.
    links = [(c + PREFIX, width, name)
             for c, width, name in uses(code, found + lits + defined)]

    out, pos = [], 0
    for start, end, style in spans:
        if start > pos:
            out.append((pos, line[pos:start], PLAIN))
        out.append((start, line[start:end], style))
        pos = end
    if pos < len(line):
        out.append((pos, line[pos:], PLAIN))
    return out, links, still_open


Section = collections.namedtuple("Section", "style pad path title")
Page = collections.namedtuple(
    "Page", "header folio footer path rows links opens")


def read_manifest(path):
    sections = []
    for raw in open(path):
        raw = raw.rstrip("\n")
        if not raw or raw.startswith("#"):
            continue
        fields = raw.split("\t")
        if len(fields) != 4:
            sys.exit("bookps.py: %s: expected 4 tab separated fields: %r"
                     % (path, raw))
        sections.append(Section(*fields))
    return sections


def load(sections, tab_width, chars_per_line):
    """Read every section, and collect the names the whole book #defines."""
    loaded, macros = [], set()
    for sec in sections:
        with open(sec.path) as f:
            lines = [DOC.sub("", l).expandtabs(tab_width).rstrip() for l in f]
        for line in lines:
            if len(line) > chars_per_line:
                sys.stderr.write(
                    "bookps.py: %s: line of %d characters does not fit a %d"
                    " character column\n"
                    % (sec.path, len(line), chars_per_line))
            if sec.style == "code" and NUMBERED.match(line):
                m = MACRODEF.match(line[PREFIX:])
                if m:
                    macros.add(m.group("name"))
        loaded.append((sec, lines))
    return loaded, macros


def paginate(loaded, macros, per_page):
    """Style every line, then chop each section into logical pages."""
    pages = []
    for sec, lines in loaded:
        asm, in_block, rows, links = sec.path.endswith(".S"), False, [], []
        for line in lines:
            row, link, in_block = style_line(line, sec.style, asm, macros,
                                             in_block)
            rows.append(row)
            links.append(link)
        for i in range(0, max(len(rows), 1), per_page):
            text = lines[i:i + per_page]
            pad = [[]] * (per_page - len(text))
            sheet = SHEET.match(text[0]) if text else None
            pages.append(Page(sec.title,
                              "Page %d" % (i // per_page + 1),
                              "Sheet %s" % sheet.group(1) if sheet else "",
                              sec.path,
                              rows[i:i + per_page] + pad,
                              links[i:i + per_page] + pad,
                              sec.path if i == 0 and sec.style == "code"
                              else ""))
        while sec.pad == "pad" and len(pages) % 2:
            pages.append(Page("", "", "", "", [[]] * per_page,
                              [[]] * per_page, ""))
    return pages


def anchors(pages, g):
    """Link targets, by name, then by defining file (None for numbers)."""
    dests = collections.defaultdict(dict)
    for i, page in enumerate(pages):
        sheet, x = i // 2 + 1, g["col_x"][i % 2]
        for j, row in enumerate(page.rows):
            y = g["text_top"] - j * g["leading"]
            for _, text, style in row:
                if style == BOLD:
                    dests[text].setdefault(page.path, (sheet, x, y))
                elif style in (LINENO, BOLDNUM):
                    dests[text[:4]].setdefault(None, (sheet, x, y))
        # A sheet number lands on the sheet's left column.
        if page.footer.startswith("Sheet "):
            dests[page.footer[6:]].setdefault(None, (sheet, x, g["text_top"]))
    return dests


def target(dests, name, path):
    """Where a name used in `path` is defined, if that is not in doubt."""
    places = dests.get(name)
    if not places:
        return None
    if path in places:
        return places[path]
    return next(iter(places.values())) if len(places) == 1 else None


def geometry(L):
    g = {"w": L["sheet_w"] * MM, "h": L["sheet_h"] * MM}
    gap, left = L["col_gap"] * MM, L["margin_left"] * MM
    g["col_w"] = (g["w"] - left - L["margin_right"] * MM - gap) / 2.0
    if g["col_w"] <= 0:
        sys.exit("bookps.py: margins and col_gap leave no room for two columns")
    g["cell"] = g["col_w"] / L["chars_per_line"]
    g["col_x"] = [left if L["col1_x"] == AUTO else L["col1_x"] * MM,
                  left + g["col_w"] + gap if L["col2_x"] == AUTO
                  else L["col2_x"] * MM]

    g["header_y"] = g["h"] - L["margin_top"] * MM
    g["text_top"] = g["header_y"] - L["header_gap"] * MM
    room = g["text_top"] - L["margin_bottom"] * MM - L["footer_gap"] * MM
    g["leading"] = (room / (L["lines_per_page"] - 1) if L["leading"] == AUTO
                    else L["leading"] * MM)
    if g["leading"] <= 0:
        sys.exit("bookps.py: margins leave no room for %d lines"
                 % L["lines_per_page"])
    g["footer_y"] = (g["text_top"] - (L["lines_per_page"] - 1) * g["leading"]
                     - L["footer_gap"] * MM)
    return g


def ps_string(s):
    return "(%s)" % "".join(
        "\\" + c if c in "()\\" else c if " " <= c <= "~"
        else "\\%03o" % (ord(c) & 0xFF) for c in s)


def prolog(L, g, pages, out):
    fonts = [L["font"]]
    if L["bold_mode"] == "weight" and L["font_bold"] not in fonts:
        fonts.append(L["font_bold"])
    # WARR, one cell per character for xshow, must cover the longest string.
    widest = max([len(p.header) for p in pages] + [len(p.footer) for p in pages]
                 + [len(p.header) + 1 + len(L["file_prefix"]) + len(p.opens)
                    for p in pages]
                 + [L["chars_per_line"] + max(len(L["find_prefix"]),
                                              len(L["struct_prefix"]))])
    w, h = g["w"], g["h"]

    out.append(f"""%!PS-Adobe-3.0
%%Creator: bookps.py
%%Title: xv6 source listing
%%DocumentData: Clean7Bit
%%DocumentFonts: {' '.join(fonts)}
%%DocumentMedia: sheet {w:.2f} {h:.2f} 0 () ()
%%BoundingBox: 0 0 {int(w)} {int(h) + 1}
%%Pages: {(len(pages) + 1) // 2}
%%EndComments
%%BeginProlog""")

    if L["font_file"]:
        with open(L["font_file"]) as f:
            out.append("%%%%BeginFont: %s\n%s\n%%%%EndFont"
                       % (L["font"], f.read().rstrip("\n")))

    # font_size AUTO makes one glyph advance exactly one cell.
    size = ("CellW FontRegular findfont 1 scalefont setfont"
            " (0) stringwidth pop div" if L["font_size"] == AUTO
            else "%.4f" % L["font_size"])
    out.append(f"""/CellW {g['cell']:.4f} def
/FontRegular /{L['font']} def
/FS {size} def
/FR FontRegular findfont FS scalefont def
/WARR [ {widest} {{ CellW }} repeat ] def""")
    out.append("/XS { 3 1 roll moveto dup length"
               " WARR exch 0 exch getinterval xshow } bind def")

    if L["bold_mode"] == "weight":
        out.append("/FB /%s findfont FS scalefont def\n"
                   "/B { FB setfont XS FR setfont } bind def" % L["font_bold"])
    elif L["bold_mode"] == "double":
        out.append("/BOFF FS %.4f mul def\n"
                   "/B { /bstr exch def /by exch def /bx exch def\n"
                   "     bx by bstr XS  bx BOFF add by bstr XS } bind def"
                   % L["bold_offset"])
    else:
        # "stroke" draws the name, then strokes its outlines with a round pen.
        out.append("/BLW FS %.4f mul def\n"
                   "/B { /bstr exch def /by exch def /bx exch def\n"
                   "     bx by bstr XS\n"
                   "     gsave BLW setlinewidth 1 setlinejoin newpath\n"
                   "     0 1 bstr length 1 sub { /bi exch def\n"
                   "       bx bi CellW mul add by moveto\n"
                   "       bstr bi 1 getinterval false charpath } for\n"
                   "     stroke grestore } bind def"
                   % L["bold_stroke"])

    # Comments are sheared out of the regular face; it has no italic.
    out.append("/FO FontRegular findfont [FS 0 FS %.4f mul FS 0 0] makefont def\n"
               "/CMGREY %.3f def\n"
               "/C { CMGREY setgray FO setfont XS FR setfont 0 setgray } bind def\n"
               "/LNGREY %.3f def\n"
               "/N { LNGREY setgray XS 0 setgray } bind def\n"
               "/BNGREY %.3f def\n"
               "/NB { BNGREY setgray B 0 setgray } bind def"
               % (L["oblique"], L["comment_grey"], L["lineno_grey"],
                  L["boldnum_grey"]))

    # H draws a search mark in white: invisible, but Ctrl-F finds it.
    if L["find_marks"]:
        out.append("/H { 1 setgray XS 0 setgray } bind def")

    # L hangs a link on a name's rectangle; without pdfmark it does nothing.
    if L["links"]:
        out.append("/pdfmark where {pop}"
                   " {userdict /pdfmark /cleartomark load put} ifelse")
        out.append("/LRISE FS 0.75 mul def\n/LDROP FS 0.25 mul def\n"
                   "/L { /ly exch def /lx exch def /lp exch def\n"
                   "     /ty exch def /tx2 exch def /tx1 exch def\n"
                   "     [ /Rect [tx1 ty LDROP sub tx2 ty LRISE add]\n"
                   "       /Border [0 0 0] /Page lp /View [/XYZ lx ly null]\n"
                   "       /Subtype /Link /ANN pdfmark } bind def")

    out.append(f"""%%EndProlog
%%BeginSetup
<< /PageSize [{w:.2f} {h:.2f}] >> setpagedevice
%%EndSetup""")


def draw(page, g, L, x0, dests, out):
    def put(column, y, text, style):
        out.append("%.2f %.2f %s %s" % (x0 + column * g["cell"], y,
                                        ps_string(text), PS_OP[style]))

    # Search marks go down first, or their white would cover the text.
    if L["find_marks"]:
        if page.opens:
            put(len(page.header) + 1, g["header_y"],
                L["file_prefix"] + page.opens, HIDDEN)
        y = g["text_top"]
        for row in page.rows:
            for column, text, style in row:
                if style == BOLD:
                    put(column, y, L["find_prefix"] + text, HIDDEN)
                elif style == STRUCT:
                    put(column, y, L["struct_prefix"] + text, HIDDEN)
            y -= g["leading"]

    if page.header:
        put(0, g["header_y"], page.header, PLAIN)
        put(L["chars_per_line"] - len(page.folio), g["header_y"],
            page.folio, PLAIN)

    y = g["text_top"]
    rise = L["link_rise"] * g["leading"]
    for row, links in zip(page.rows, page.links):
        for column, text, style in row:
            if text.strip():
                put(column, y, text, style)
        for column, width, key in links:
            place = target(dests, key, page.path)
            if place:
                out.append("%.2f %.2f %.2f %d %.2f %.2f L"
                           % (x0 + column * g["cell"],
                              x0 + (column + width) * g["cell"], y,
                              place[0], place[1], place[2] + rise))
        y -= g["leading"]
    if page.header and page.footer:
        put(0, g["footer_y"], page.footer, PLAIN)


def render(L, g, pages):
    dests = anchors(pages, g) if L["links"] else {}
    out = []
    prolog(L, g, pages, out)
    for sheet, first in enumerate(range(0, len(pages), 2), start=1):
        out.append("%%%%Page: %d %d\nFR setfont" % (sheet, sheet))
        for side, page in enumerate(pages[first:first + 2]):
            draw(page, g, L, g["col_x"][side], dests, out)
        out.append("showpage")
    out.append("%%Trailer\n%%EOF")
    return "\n".join(out) + "\n"


def resolve_font(L):
    """Locate the embedded font, falling back to Courier if it is missing."""
    if not L["font_file"]:
        return
    # join() keeps an absolute font_file as it is.
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                        L["font_file"])
    if os.path.exists(path):
        L["font_file"] = path
    else:
        sys.stderr.write("bookps.py: %s not found, setting in Courier\n" % path)
        L["font"], L["font_file"], L["bold_mode"] = "Courier", "", "weight"


def main(argv):
    L, args, argv = dict(LAYOUT), [], argv[1:]
    while argv:
        arg = argv.pop(0)
        if arg != "--set":
            args.append(arg)
            continue
        if not argv:
            sys.exit("bookps.py: --set needs key=value")
        key, _, value = argv.pop(0).partition("=")
        if key not in L:
            sys.exit("bookps.py: unknown key %r" % key)
        L[key] = (value if key in STR_KEYS else
                  int(value) if key in INT_KEYS else float(value))

    if len(args) != 1:
        sys.exit("usage: bookps.py [--set key=value]... manifest >out.ps")
    if L["bold_mode"] not in ("weight", "double", "stroke"):
        sys.exit("bookps.py: bold_mode must be weight, double or stroke")
    resolve_font(L)

    loaded, macros = load(read_manifest(args[0]), L["tab_width"],
                          L["chars_per_line"])
    pages = paginate(loaded, macros, L["lines_per_page"])
    if not pages:
        sys.exit("bookps.py: manifest selected no pages")

    g = geometry(L)
    sys.stdout.write(render(L, g, pages))
    sys.stderr.write(
        "bookps.py: %d logical pages on %d sheets in %s, column %.1fmm wide,"
        " cell %.3fmm, leading %.3fmm, %d macros\n"
        % (len(pages), (len(pages) + 1) // 2, L["font"], g["col_w"] / MM,
           g["cell"] / MM, g["leading"] / MM, len(macros)))


if __name__ == "__main__":
    main(sys.argv)
