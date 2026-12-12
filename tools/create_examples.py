"""Build original, deterministic Presenter examples with optional ReportLab.

Run from any directory: python tools/create_examples.py
ReportLab is a development dependency, not a requirement for using the PDFs.
"""
from __future__ import annotations

import argparse
from io import BytesIO
from pathlib import Path

try:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.utils import simpleSplit
    from reportlab.pdfgen.canvas import Canvas
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import (ArrayObject, BooleanObject, DecodedStreamObject,
                               DictionaryObject, FloatObject, NameObject,
                               NumberObject, TextStringObject)
    from PIL import Image, ImageDraw
except ImportError as error:
    raise SystemExit("Install example builder dependencies: pip install reportlab==4.4.9 pypdf==6.21.4 Pillow") from error


INK = HexColor("#17344B")
MUTED = HexColor("#526573")
TEAL = HexColor("#007F75")
CORAL = HexColor("#E97867")
PAPER = HexColor("#F4F6F4")
LINE = HexColor("#DAE3E1")
WHITE = HexColor("#FFFFFF")
PALE_TEAL = HexColor("#DCEEE8")
PALE_CORAL = HexColor("#F9E1D9")
SLIDE = (960, 540)
PORTRAIT = (595.2756, 841.8898)
FRAME_SIZE = (434, 201)
FRAME_RECT = (456, 215, 890, 416)
FRAME_X = (58, 164, 270, 376)
ANIMATION_SCRIPT = """var plFrame = 0;
var plTimer = null;
function plShow(frame) {
  plFrame = (frame + 4) % 4;
  for (var index = 0; index < 4; index++) {
    getField("0." + index).display = index === plFrame ? display.visible : display.hidden;
  }
}
function plStop() {
  if (plTimer !== null) {
    app.clearInterval(plTimer);
    plTimer = null;
  }
}
function plAdvance() { plShow(plFrame + 1); }
function plPlayPause() {
  if (plTimer === null) {
    plTimer = app.setInterval("plAdvance();", 500);
  } else {
    plStop();
  }
}
function plStep(direction) { plStop(); plShow(plFrame + direction); }
function plEnd(frame) { plStop(); plShow(frame); }
plShow(0);
"""
CONTROL_ACTIONS = {
    "0.EndLeft": "plEnd(0);",
    "0.StepLeft": "plStep(-1);",
    "0.PlayPauseRight": "plPlayPause();",
    "0.StepRight": "plStep(1);",
    "0.EndRight": "plEnd(3);",
}


def canvas_for(path: Path, size: tuple[float, float], subject: str) -> Canvas:
    target = str(path) if isinstance(path, (Path, str)) else path
    document = Canvas(target, pagesize=size, invariant=1, pageCompression=1,
                      pdfVersion=(1, 4), initialFontName="Helvetica")
    document.setTitle("Presenter")
    document.setAuthor("Presenter")
    document.setCreator("Presenter")
    document.setSubject(subject)
    document.setKeywords("")
    document._doc.info.producer = "Presenter"
    return document


def text(document, value, x, y, size=14, font="Helvetica", color=INK):
    document.setFillColor(color)
    document.setFont(font, size)
    document.drawString(x, y, value)


def paragraph(document, value, x, y, width, size=14, leading=None, color=MUTED):
    leading = leading or size * 1.45
    for line in simpleSplit(value, "Helvetica", size, width):
        text(document, line, x, y, size=size, color=color)
        y -= leading
    return y


def label(document, value, x, y, color=TEAL):
    document.saveState()
    document.setFillColor(color)
    line = document.beginText(x, y)
    line.setFont("Helvetica-Bold", 10)
    line.setCharSpace(1.7)
    line.textLine(value)
    document.drawText(line)
    document.restoreState()


def round_box(document, x, y, width, height, fill=WHITE, radius=12, stroke=None):
    document.setFillColor(fill)
    document.setStrokeColor(stroke or fill)
    document.roundRect(x, y, width, height, radius, fill=1, stroke=bool(stroke))


def lock_icon(document, x, y, size=26, closed=True, color=TEAL):
    document.saveState()
    document.translate(x, y)
    document.scale(size / 26, size / 26)
    document.setStrokeColor(color)
    document.setLineWidth(1.8)
    document.roundRect(5, 1, 16, 13, 2, fill=0, stroke=1)
    path = document.beginPath()
    path.moveTo(8, 14)
    path.lineTo(8, 19)
    if closed:
        path.curveTo(8, 27, 18, 27, 18, 19)
        path.lineTo(18, 14)
    else:
        path.curveTo(8, 27, 18, 27, 18, 21)
    document.drawPath(path)
    document.line(13, 5, 13, 9)
    document.restoreState()


def slide_base(document, number, section):
    document.setFillColor(PAPER)
    document.rect(0, 0, *SLIDE, fill=1, stroke=0)
    label(document, "PAGELOCK", 52, 493, color=INK)
    text(document, section, 780, 493, size=10, color=MUTED)
    document.setStrokeColor(LINE)
    document.line(52, 49, 908, 49)
    text(document, "A small space to try the reader", 52, 29, size=10, color=MUTED)
    document.setFont("Helvetica", 10)
    document.drawRightString(908, 29, f"{number} / 4")


def make_slides(path):
    base = BytesIO()
    document = canvas_for(base, SLIDE, "A demonstration of laser, slide mode, page locks and four-frame animation")
    slide_base(document, 1, "01  LASER")
    label(document, "EXPLAIN AS YOU GO", 52, 434)
    text(document, "Make a point.", 52, 371, 43, "Helvetica-Bold")
    text(document, "Leave no trace.", 52, 320, 43, "Helvetica-Bold")
    paragraph(document, "Select Laser once, then point or sketch on the page. Your marks fade when you stop drawing.",
              52, 271, 395, size=17)
    round_box(document, 510, 167, 398, 268)
    for x, y, caption in [(570, 252, "Point"), (706, 333, "Sketch"), (840, 252, "Explain")]:
        document.setFillColor(PALE_TEAL)
        document.circle(x, y, 24, fill=1, stroke=0)
        document.setFillColor(TEAL)
        document.circle(x, y, 7, fill=1, stroke=0)
        document.setFillColor(MUTED)
        document.setFont("Helvetica", 12)
        document.drawCentredString(x, y-44, caption)
    for color, width in [(PALE_CORAL, 11), (CORAL, 3)]:
        document.setStrokeColor(color)
        document.setLineWidth(width)
        path_line = document.beginPath()
        path_line.moveTo(558, 295)
        path_line.curveTo(615, 387, 663, 376, 709, 367)
        path_line.curveTo(766, 356, 819, 367, 859, 298)
        document.drawPath(path_line)
    for x, heading, body in [(52, "Tap for a dot", "A brief click makes a point."),
                              (341, "Draw a stroke", "Keep drawing to retain the sketch.")]:
        text(document, heading, x, 114, 15, "Helvetica-Bold")
        text(document, body, x, 91, 11, color=MUTED)
    text(document, "Try a rectangle", 630, 114, 15, "Helvetica-Bold")
    text(document, "Double-click ON THE PAGE.", 630, 97, 11, "Helvetica-Bold", MUTED)
    text(document, "HOLD the second press and drag.", 630, 81, 11, color=MUTED)
    text(document, "Do not double-click the Laser button.", 630, 65, 10, color=MUTED)
    document.showPage()

    slide_base(document, 2, "02  PRESENT")
    label(document, "GIVE THE PAGE ROOM", 52, 434)
    text(document, "One idea", 52, 371, 43, "Helvetica-Bold")
    text(document, "at a time.", 52, 320, 43, "Helvetica-Bold")
    paragraph(document, "Choose Present for an uncluttered full-screen view with a laser pointer.",
              52, 269, 340, size=17)
    round_box(document, 438, 199, 470, 236, fill=INK, radius=15)
    round_box(document, 456, 217, 434, 200, fill=WHITE, radius=5)
    label(document, "A CLEAR VIEW", 483, 380)
    text(document, "The page takes", 483, 330, 29, "Helvetica-Bold")
    text(document, "the stage.", 483, 294, 29, "Helvetica-Bold")
    document.setStrokeColor(CORAL)
    document.setLineWidth(3)
    document.line(482, 274, 693, 274)
    document.setFillColor(CORAL)
    document.circle(827, 248, 4, fill=1, stroke=0)
    for x, number, heading, body in [(52, "1", "Enter", "Select Present."),
                                    (341, "2", "Move", "Use arrow keys or the wheel."),
                                    (630, "3", "Return", "Press Escape to keep reading.")]:
        round_box(document, x, 117, 28, 28, fill=PALE_TEAL, radius=14)
        text(document, number, x+10, 126, 12, "Helvetica-Bold", TEAL)
        text(document, heading, x+42, 127, 15, "Helvetica-Bold")
        text(document, body, x, 91, 12, color=MUTED)
    document.showPage()

    slide_base(document, 3, "03  PAGE LOCKS")
    label(document, "KEEP THE REVIEW DECISION", 52, 434)
    text(document, "Mark a page", 52, 371, 43, "Helvetica-Bold")
    text(document, "as approved.", 52, 320, 43, "Helvetica-Bold")
    paragraph(document, "Use the upper-right lock on this page. A closed lock marks an approved page: agents must not edit it. Click again to unlock before making changes.",
              52, 268, 385, size=16)
    round_box(document, 556, 153, 292, 282, fill=WHITE, stroke=LINE)
    label(document, "A REVIEWED PAGE", 582, 395)
    lock_icon(document, 796, 386, size=27)
    text(document, "Ready to keep.", 582, 335, 25, "Helvetica-Bold")
    for y, width in [(300, 204), (280, 188), (260, 204), (240, 145)]:
        document.setFillColor(LINE)
        document.roundRect(582, y, width, 5, 2, fill=1, stroke=0)
    round_box(document, 582, 180, 122, 34, fill=PALE_TEAL, radius=17)
    lock_icon(document, 596, 187, size=18)
    text(document, "Locked", 623, 192, 12, "Helvetica-Bold", TEAL)
    text(document, "Decisions persist outside the PDF; the source file stays unchanged.",
         52, 115, 13, color=MUTED)
    text(document, "Page controls are hidden in Present mode.", 52, 91, 13, color=MUTED)
    document.showPage()
    slide_base(document, 4, "04  ANIMATION")
    label(document, "FOUR FRAMES, ONE SIMPLE LOOP", 52, 434)
    text(document, "See the next", 52, 371, 40, "Helvetica-Bold")
    text(document, "position.", 52, 321, 40, "Helvetica-Bold")
    paragraph(document, "Click Play / Pause to run or stop. Use Back and Next to step through four positions.",
              52, 270, 340, size=17)
    round_box(document, 438, 197, 470, 236, fill=WHITE, stroke=LINE)
    text(document, "The GIF source shows the same four positions.", 52, 132, 13, color=MUTED)
    text(document, "Here the controls animate native PDF frames, not an attached GIF.", 52, 108, 13, color=MUTED)
    text(document, "This bundled demo uses local PDF scripting; no external files are loaded.", 52, 84, 11, color=MUTED)
    document.showPage()
    document.save()
    add_animation(base.getvalue(), path)


def draw_animation_frame(document, index):
    width, height = FRAME_SIZE
    document.setFillColor(WHITE)
    document.rect(0, 0, width, height, fill=1, stroke=0)
    label(document, "FOUR POSITIONS", 20, height-28)
    document.setStrokeColor(LINE)
    document.setLineWidth(3)
    document.line(FRAME_X[0], 102, FRAME_X[-1], 102)
    for position, x in enumerate(FRAME_X):
        document.setFillColor(LINE)
        document.circle(x, 102, 6, fill=1, stroke=0)
        text(document, str(position+1), x-3, 60, 12, color=MUTED)
    document.setFillColor(PALE_CORAL)
    document.circle(FRAME_X[index], 102, 26, fill=1, stroke=0)
    document.setFillColor(CORAL)
    document.circle(FRAME_X[index], 102, 17, fill=1, stroke=0)
    text(document, f"Frame {index+1} / 4", 20, 20, 11, "Helvetica-Bold", TEAL)


def appearance(writer, size, draw):
    """Use ReportLab's own vector output as one native widget appearance."""
    buffer = BytesIO()
    document = canvas_for(buffer, size, "Native PDF widget appearance")
    draw(document)
    document.showPage()
    document.save()
    reader = PdfReader(BytesIO(buffer.getvalue()))
    page = reader.pages[0]
    form = DecodedStreamObject()
    form.set_data(page.get_contents().get_data())
    form.update({NameObject("/Type"): NameObject("/XObject"),
                 NameObject("/Subtype"): NameObject("/Form"),
                 NameObject("/BBox"): ArrayObject([FloatObject(0), FloatObject(0),
                                                    FloatObject(size[0]), FloatObject(size[1])]),
                 NameObject("/Resources"): page["/Resources"].clone(writer)})
    reference = writer._add_object(form.flate_encode())
    reader.close()
    return reference


def add_animation(base_pdf, path):
    """Add reviewed local JavaScript and native AcroForm buttons, without TeX.

    Fixed names avoid PdfWriter.add_js(), whose random name-tree UUID would
    otherwise make rebuilds differ. No user-controlled expressions are evaluated.
    """
    source = PdfReader(BytesIO(base_pdf))
    writer = PdfWriter()
    writer.clone_document_from_reader(source)
    writer.add_metadata(dict(source.metadata))
    page = writer.pages[3]
    fields = ArrayObject()
    page[NameObject("/Annots")] = ArrayObject()

    def action(code):
        return writer._add_object(DictionaryObject({NameObject("/S"): NameObject("/JavaScript"),
                                                   NameObject("/JS"): TextStringObject(code)}))

    def widget(name, caption, rect, form, hidden=False, code=None):
        field = DictionaryObject({
            NameObject("/Type"): NameObject("/Annot"), NameObject("/Subtype"): NameObject("/Widget"),
            NameObject("/FT"): NameObject("/Btn"), NameObject("/Ff"): NumberObject(65536),
            NameObject("/F"): NumberObject(6 if hidden else 4),
            NameObject("/T"): TextStringObject(name), NameObject("/TU"): TextStringObject(caption),
            NameObject("/Rect"): ArrayObject([FloatObject(value) for value in rect]),
            NameObject("/AP"): DictionaryObject({NameObject("/N"): form}),
            NameObject("/MK"): DictionaryObject({NameObject("/CA"): TextStringObject(caption)}),
            NameObject("/BS"): DictionaryObject({NameObject("/W"): NumberObject(0)}),
            NameObject("/P"): page.indirect_reference,
        })
        if code:
            # One Mouse Up action, rather than duplicate Mouse Up + click actions.
            field[NameObject("/AA")] = DictionaryObject({NameObject("/U"): action(code)})
        reference = writer._add_object(field)
        fields.append(reference)
        page["/Annots"].append(reference)

    empty = appearance(writer, FRAME_SIZE, lambda document: None)
    widget("anm0", "Four-frame animation", FRAME_RECT, empty, hidden=True)
    for index in range(4):
        form = appearance(writer, FRAME_SIZE, lambda document, index=index: draw_animation_frame(document, index))
        widget(f"0.{index}", f"Animation frame {index+1}", FRAME_RECT, form, hidden=index!=0)
    controls = [(456, 70, "First", "0.EndLeft"), (534, 70, "Back", "0.StepLeft"),
                (612, 122, "Play / Pause", "0.PlayPauseRight"),
                (742, 70, "Next", "0.StepRight"), (820, 70, "Last", "0.EndRight")]
    for x, width, caption, name in controls:
        def draw(document, width=width, caption=caption):
            round_box(document, 0, 0, width, 31, fill=PALE_TEAL, radius=8)
            document.setFillColor(TEAL)
            document.setFont("Helvetica-Bold", 11)
            document.drawCentredString(width/2, 11, caption)
        form = appearance(writer, (width, 31), draw)
        widget(name, caption, (x, 151, x+width, 182), form, code=CONTROL_ACTIONS[name])
    font = writer._add_object(DictionaryObject({NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"), NameObject("/BaseFont"): NameObject("/Helvetica"),
        NameObject("/Encoding"): NameObject("/WinAnsiEncoding")}))
    writer.root_object[NameObject("/AcroForm")] = writer._add_object(DictionaryObject({
        NameObject("/Fields"): fields, NameObject("/NeedAppearances"): BooleanObject(False),
        NameObject("/DA"): TextStringObject("/Helv 0 Tf 0 g"),
        NameObject("/DR"): DictionaryObject({NameObject("/Font"): DictionaryObject({NameObject("/Helv"): font})})}))
    writer.root_object[NameObject("/Names")] = DictionaryObject({NameObject("/JavaScript"): DictionaryObject({
        NameObject("/Names"): ArrayObject([TextStringObject("PageLockDemo"), action(ANIMATION_SCRIPT)])})})
    page[NameObject("/AA")] = DictionaryObject({NameObject("/O"): action("plShow(plFrame);"),
                                               NameObject("/C"): action("plStop();")})
    with Path(path).open("wb") as stream:
        writer.write(stream)
    writer.close()
    source.close()


def make_gif(path):
    """Original four-frame source: the same positions, not a PDF attachment."""
    colors = ["#FFFFFF", "#17344B", "#007F75", "#E97867", "#DAE3E1", "#F4F6F4", "#F9E1D9"]
    palette = [int(color[start:start+2], 16) for color in colors for start in (1, 3, 5)]
    palette += [0]*(768-len(palette))
    frames = []
    for index in range(4):
        image = Image.new("P", FRAME_SIZE, 0)
        image.putpalette(palette)
        draw = ImageDraw.Draw(image)
        draw.line((FRAME_X[0], 99, FRAME_X[-1], 99), fill=4, width=3)
        for position, x in enumerate(FRAME_X):
            draw.ellipse((x-6, 93, x+6, 105), fill=4)
            draw.text((x-3, 136), str(position+1), fill=1)
        x = FRAME_X[index]
        draw.ellipse((x-26, 73, x+26, 125), fill=6)
        draw.ellipse((x-17, 82, x+17, 116), fill=3)
        frames.append(image)
    frames[0].save(path, format="GIF", save_all=True, append_images=frames[1:],
                   duration=500, loop=0, disposal=2, optimize=False)
    for frame in frames:
        frame.close()


def document_base(document, number, section):
    width, height = PORTRAIT
    document.setFillColor(WHITE)
    document.rect(0, 0, width, height, fill=1, stroke=0)
    label(document, "PRESENTER", 48, height-47, color=INK)
    document.setFont("Helvetica", 10)
    document.setFillColor(MUTED)
    document.drawRightString(width-48, height-47, section)
    document.setStrokeColor(LINE)
    document.line(48, 47, width-48, 47)
    text(document, "A sample reading document", 48, 29, size=9, color=MUTED)
    document.drawRightString(width-48, 29, f"{number} / 2")


def make_document(path):
    document = canvas_for(path, PORTRAIT, "A two-page sample for focused reading")
    document_base(document, 1, "READING GUIDE")
    document.bookmarkPage("reading-guide")
    label(document, "READ WITH A PURPOSE", 48, 732)
    text(document, "A small guide to", 48, 679, 35, "Helvetica-Bold")
    text(document, "focused reading.", 48, 637, 35, "Helvetica-Bold")
    paragraph(document, "A useful reading session begins with a question. The goal is not to mark everything, but to understand the detail that matters next.",
              48, 589, 490, size=13, leading=20)
    sections = [
        ("01", "Start with one question", "Before turning the page, decide what you want to understand. Look for an explanation, a contrast or a detail that answers that question."),
        ("02", "Make a temporary mark", "Use a dot to direct attention or a short stroke to follow an idea. A temporary sketch can help an explanation without becoming part of the source."),
        ("03", "Return to the detail", "Change the zoom when the page needs more space. Read the surrounding paragraph again, then decide whether the detail supports your first impression."),
    ]
    for index, (number, heading, body) in enumerate(sections):
        y = 491-index*104
        label(document, number, 48, y, color=TEAL)
        text(document, heading, 89, y-1, 17, "Helvetica-Bold")
        paragraph(document, body, 89, y-27, 449, size=12, leading=18)
    round_box(document, 48, 102, 499, 76, fill=PAPER, radius=8)
    text(document, "Try the checklist on page 2", 66, 149, 14, "Helvetica-Bold", TEAL)
    paragraph(document, "This link stays inside the document. No network connection is needed.",
              66, 126, 461, size=11, leading=15)
    document.linkRect("", "checklist", (61, 138, 307, 161), relative=0, thickness=0)
    document.showPage()

    document_base(document, 2, "READING CHECKLIST")
    document.bookmarkPage("checklist")
    label(document, "PAUSE AND REVIEW", 48, 732)
    text(document, "Keep the next", 48, 679, 35, "Helvetica-Bold")
    text(document, "step simple.", 48, 637, 35, "Helvetica-Bold")
    paragraph(document, "Use this page as a small practice surface. Zoom in, point to a sentence, sketch beside a heading, or try a page lock after reviewing the content.",
              48, 589, 490, size=13, leading=20)
    rows = [
        ("Read", "Choose a comfortable zoom and find one clear idea."),
        ("Explain", "Use Laser for a dot, a stroke or a rectangle."),
        ("Present", "Show the page without the surrounding controls."),
        ("Review", "Use the page lock to record an approval decision."),
    ]
    round_box(document, 48, 267, 499, 245, fill=PAPER, radius=8)
    label(document, "ACTION", 65, 486)
    label(document, "TRY THIS", 179, 486)
    for index, (heading, body) in enumerate(rows):
        y = 447-index*50
        document.setStrokeColor(LINE)
        document.line(65, y+20, 530, y+20)
        text(document, heading, 65, y, 13, "Helvetica-Bold")
        paragraph(document, body, 179, y, 346, size=12, leading=17)
    text(document, "A note on the source", 48, 226, 18, "Helvetica-Bold")
    paragraph(document, "Temporary marks and reader decisions are separate from the PDF. A page lock records a review state; it is not filesystem write protection. Keep the original file when you need an unchanged reference.",
              48, 197, 490, size=12, leading=18)
    text(document, "Back to the reading guide", 48, 96, 12, "Helvetica-Bold", TEAL)
    document.linkRect("", "reading-guide", (44, 91, 222, 112), relative=0, thickness=0)
    document.showPage()
    document.save()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=Path(__file__).resolve().parents[1]/"examples")
    options = parser.parse_args(argv)
    options.output.mkdir(parents=True, exist_ok=True)
    make_slides(options.output/"demo-slides.pdf")
    make_document(options.output/"sample-document.pdf")
    make_gif(options.output/"demo-animation.gif")
    print("Built demo-slides.pdf (4 pages), sample-document.pdf (2 pages) and demo-animation.gif (4 frames)")


if __name__ == "__main__":
    main()
