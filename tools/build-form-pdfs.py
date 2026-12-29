#!/usr/bin/env python3
"""Build one printable, fillable onboarding PDF per job/site type.

The PDFs are generated from forms/form-definitions.json, the same file the
onboarding page uses, so adding or changing a type updates both.

Usage (from the repo root):
    python3 tools/build-form-pdfs.py            # writes forms/pdf/*.pdf
    python3 tools/build-form-pdfs.py --out DIR  # writes somewhere else

Requires reportlab (pip install reportlab).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from reportlab.lib.colors import HexColor, white, black
from reportlab.lib.pagesizes import letter
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfgen import canvas

ROOT = Path(__file__).resolve().parent.parent
DEFINITIONS = ROOT / "forms" / "form-definitions.json"
LOGO = ROOT / "images" / "aem-logo-transparent.png"

PAGE_W, PAGE_H = letter
MARGIN = 40
CONTENT_W = PAGE_W - 2 * MARGIN
FOOTER_H = 46
BOTTOM = MARGIN + FOOTER_H - 14

BLUE = HexColor("#1a4f9c")
DARK = HexColor("#1f2933")
GRAY = HexColor("#5f6368")
LINE = HexColor("#8a94a6")
SECTION_BG = HexColor("#e8f0fe")
BOX_BG = HexColor("#fbfcfe")

SPAN = {"full": 12, "half": 6, "third": 4, "quarter": 3}
GAP = 8
LABEL_SIZE = 8.2


def opt_value(o):
    return o if isinstance(o, str) else str(o.get("value"))


def opt_label(o):
    return o if isinstance(o, str) else str(o.get("label") or o.get("value"))


def wrap(text, font, size, width):
    words = str(text).split()
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if pdfmetrics.stringWidth(trial, font, size) <= width or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    return lines or [""]


def sections_for(defs, ftype):
    shared = {s["id"]: s for s in defs.get("sharedSections", [])}
    before = [shared[i] for i in defs.get("sharedSectionsBefore", []) if i in shared]
    after = [shared[i] for i in defs.get("sharedSectionsAfter", []) if i in shared]
    return before + list(ftype.get("sections", [])) + after


class FormPdf:
    def __init__(self, path, defs, ftype):
        self.c = canvas.Canvas(str(path), pagesize=letter)
        self.c.setTitle(f"{ftype['name']} — Onboarding Form")
        self.c.setAuthor("Advanced Energy Management, Inc.")
        self.defs = defs
        self.type = ftype
        self.page = 0
        self.y = 0
        self.names = set()

    # ---------- page furniture ----------
    def footer(self):
        c = self.c
        email = self.defs.get("intakeEmail", "forms@oipl.app")
        c.setStrokeColor(LINE)
        c.setLineWidth(0.5)
        c.line(MARGIN, MARGIN + 24, PAGE_W - MARGIN, MARGIN + 24)
        c.setFillColor(BLUE)
        c.setFont("Helvetica-Bold", 9.5)
        c.drawCentredString(PAGE_W / 2, MARGIN + 11, f"Email completed form (scan or photo) to {email}")
        c.setFillColor(GRAY)
        c.setFont("Helvetica", 7.5)
        c.drawString(MARGIN, MARGIN + 1, f"{self.type['name']} onboarding · AEM / CEGY Operational Intelligence Platform")
        c.drawRightString(PAGE_W - MARGIN, MARGIN + 1, f"Page {self.page}")

    def header_first(self):
        c = self.c
        top = PAGE_H - 30
        if LOGO.exists():
            logo_h = 52
            logo_w = logo_h * 1628 / 966
            c.drawImage(str(LOGO), MARGIN - 6, top - logo_h, width=logo_w, height=logo_h, mask="auto")
        # Job ID box
        bw, bh = 170, 40
        bx = PAGE_W - MARGIN - bw
        by = top - bh - 4
        c.setStrokeColor(BLUE)
        c.setLineWidth(1.2)
        c.setFillColor(white)
        c.roundRect(bx, by, bw, bh, 4, stroke=1, fill=1)
        c.setFillColor(BLUE)
        c.setFont("Helvetica-Bold", 8)
        c.drawString(bx + 6, by + bh - 11, "JOB ID (office use)")
        c.acroForm.textfield(
            name="jobId", tooltip="Job ID", x=bx + 6, y=by + 5, width=bw - 12, height=bh - 19,
            borderWidth=0, fillColor=white, textColor=black, fontSize=11, forceBorder=False,
        )
        y = top - 66
        c.setFillColor(DARK)
        c.setFont("Helvetica-Bold", 16)
        c.drawString(MARGIN, y, "Onboarding Form")
        c.setFillColor(BLUE)
        c.setFont("Helvetica-Bold", 12.5)
        c.drawString(MARGIN, y - 17, self.type["name"])
        c.setFillColor(GRAY)
        c.setFont("Helvetica", 8.5)
        desc = self.type.get("description", "")
        for i, line in enumerate(wrap(desc, "Helvetica", 8.5, CONTENT_W - 190)):
            c.drawString(MARGIN, y - 30 - i * 10, line)
        c.setFont("Helvetica-Oblique", 8)
        c.drawString(MARGIN, y - 52, "Fields marked * are required. Print and write clearly, or fill in on a computer.")
        self.y = y - 64

    def header_later(self):
        c = self.c
        y = PAGE_H - 40
        c.setFillColor(BLUE)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(MARGIN, y, f"Onboarding Form — {self.type['name']}")
        c.setFillColor(GRAY)
        c.setFont("Helvetica", 8)
        c.drawRightString(PAGE_W - MARGIN - 120, y, "Job ID:")
        c.setStrokeColor(LINE)
        c.rect(PAGE_W - MARGIN - 114, y - 4, 114, 15, stroke=1, fill=0)
        c.acroForm.textfield(
            name=f"jobId_p{self.page}", tooltip="Job ID", x=PAGE_W - MARGIN - 113, y=y - 3, width=112, height=13,
            borderWidth=0, fillColor=white, textColor=black, fontSize=9, forceBorder=False,
        )
        c.setStrokeColor(BLUE)
        c.setLineWidth(0.8)
        c.line(MARGIN, y - 9, PAGE_W - MARGIN, y - 9)
        self.y = y - 24

    def new_page(self):
        if self.page:
            self.footer()
            self.c.showPage()
        self.page += 1
        if self.page == 1:
            self.header_first()
        else:
            self.header_later()

    def ensure(self, height):
        if self.y - height < BOTTOM:
            self.new_page()

    # ---------- fields ----------
    def field_name(self, fid):
        name = fid
        n = 2
        while name in self.names:
            name = f"{fid}_{n}"
            n += 1
        self.names.add(name)
        return name

    def label_lines(self, field, width):
        text = field["label"] + (f" ({field['units']})" if field.get("units") else "") + (" *" if field.get("required") else "")
        return wrap(text, "Helvetica", LABEL_SIZE, width)

    def choice_rows(self, field, width):
        """Lay out checkbox options; returns list of rows of (label, x_offset)."""
        rows, row, x = [], [], 0
        for o in field.get("options", []):
            lab = opt_label(o)
            w = 13 + pdfmetrics.stringWidth(lab, "Helvetica", 8.5) + 12
            if row and x + w > width:
                rows.append(row)
                row, x = [], 0
            row.append((lab, opt_value(o), x))
            x += w
        if row:
            rows.append(row)
        return rows

    def measure(self, field, width):
        t = field.get("type", "text")
        if t in ("radio", "checkboxes", "select"):
            lines = self.label_lines(field, width)
            return len(lines) * 10 + len(self.choice_rows(field, width)) * 14 + 6
        if t == "checkbox":
            return 16
        lines = self.label_lines(field, width)
        box_h = 34 if t == "textarea" else 16
        return len(lines) * 10 + box_h + 7

    def draw_field(self, field, x, y_top, width):
        c = self.c
        t = field.get("type", "text")
        name = self.field_name(field["id"])
        if t == "checkbox":
            c.acroForm.checkbox(
                name=name, tooltip=field["label"], x=x, y=y_top - 12, size=10,
                borderColor=LINE, fillColor=white, textColor=BLUE, borderWidth=0.8, buttonStyle="check", forceBorder=True,
            )
            c.setFillColor(DARK)
            c.setFont("Helvetica", 8.5)
            c.drawString(x + 15, y_top - 10, field["label"])
            return
        lines = self.label_lines(field, width)
        c.setFillColor(DARK)
        c.setFont("Helvetica", LABEL_SIZE)
        yy = y_top - 8
        for line in lines:
            if line.endswith(" *"):
                c.drawString(x, yy, line[:-2])
                c.setFillColor(HexColor("#c5221f"))
                c.drawString(x + pdfmetrics.stringWidth(line[:-2], "Helvetica", LABEL_SIZE), yy, " *")
                c.setFillColor(DARK)
            else:
                c.drawString(x, yy, line)
            yy -= 10
        top = yy + 7
        if t in ("radio", "checkboxes", "select"):
            for row in self.choice_rows(field, width):
                for lab, val, off in row:
                    if t == "radio":
                        # Independent checkboxes print the same for handwriting and avoid radio export quirks.
                        pass
                    c.acroForm.checkbox(
                        name=f"{name}__{val}" if t != "radio" else f"{name}__{val}", tooltip=f"{field['label']}: {lab}",
                        x=x + off, y=top - 12, size=9.5, borderColor=LINE, fillColor=white, textColor=BLUE,
                        borderWidth=0.8, buttonStyle="check", forceBorder=True,
                    )
                    c.setFillColor(DARK)
                    c.setFont("Helvetica", 8.5)
                    c.drawString(x + off + 13, top - 10, lab)
                top -= 14
            return
        box_h = 34 if t == "textarea" else 16
        c.setStrokeColor(LINE)
        c.setLineWidth(0.7)
        c.setFillColor(BOX_BG)
        c.rect(x, top - box_h, width, box_h, stroke=1, fill=1)
        flags = "multiline" if t == "textarea" else ""
        c.acroForm.textfield(
            name=name, tooltip=field["label"], x=x + 1, y=top - box_h + 1, width=width - 2, height=box_h - 2,
            borderWidth=0, fillColor=BOX_BG, textColor=black, fontSize=9 if t != "textarea" else 8.5,
            fieldFlags=flags, forceBorder=False,
        )

    def draw_section(self, section):
        c = self.c
        fields = section.get("fields", [])
        # Keep the heading with at least the first row of fields.
        self.ensure(24 + 46)
        c.setFillColor(SECTION_BG)
        c.rect(MARGIN, self.y - 17, CONTENT_W, 17, stroke=0, fill=1)
        c.setFillColor(BLUE)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(MARGIN + 6, self.y - 12.5, section["title"])
        self.y -= 22
        if section.get("help"):
            c.setFillColor(GRAY)
            c.setFont("Helvetica-Oblique", 8)
            for line in wrap(section["help"], "Helvetica-Oblique", 8, CONTENT_W - 6):
                c.drawString(MARGIN + 3, self.y - 7, line)
                self.y -= 10
            self.y -= 2

        row, used = [], 0
        rows = []
        for f in fields:
            span = SPAN.get(f.get("width", "full"), 12)
            if row and (f.get("newRow") or used + span > 12):
                rows.append(row)
                row, used = [], 0
            row.append((f, span))
            used += span
        if row:
            rows.append(row)

        col_w = (CONTENT_W - 11 * GAP) / 12
        for row in rows:
            widths = [span * col_w + (span - 1) * GAP for _, span in row]
            h = max(self.measure(f, w) for (f, _), w in zip(row, widths))
            self.ensure(h)
            x = MARGIN
            for (f, span), w in zip(row, widths):
                self.draw_field(f, x, self.y, w)
                x += w + GAP
            self.y -= h
        self.y -= 6

    def build(self):
        self.new_page()
        for section in sections_for(self.defs, self.type):
            self.draw_section(section)
        # Signature line
        self.ensure(40)
        c = self.c
        self.y -= 8
        c.setFillColor(DARK)
        c.setFont("Helvetica", 8.5)
        half = (CONTENT_W - 30) / 2
        c.drawString(MARGIN, self.y - 10, "Completed by (name / signature)")
        c.drawString(MARGIN + half + 30, self.y - 10, "Date")
        for x, w, nm in ((MARGIN, half, "completedBy"), (MARGIN + half + 30, half, "completedDate")):
            c.setStrokeColor(LINE)
            c.rect(x, self.y - 32, w, 16, stroke=1, fill=0)
            c.acroForm.textfield(name=nm, x=x + 1, y=self.y - 31, width=w - 2, height=14, borderWidth=0,
                                 fillColor=white, textColor=black, fontSize=9, forceBorder=False)
        self.footer()
        self.c.save()
        return self.page


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default=str(ROOT / "forms" / "pdf"))
    ap.add_argument("--definitions", default=str(DEFINITIONS))
    args = ap.parse_args()
    defs = json.loads(Path(args.definitions).read_text())
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    for ftype in defs["types"]:
        fname = ftype.get("pdfFile") or f"{ftype['id']}-onboarding.pdf"
        pages = FormPdf(out / fname, defs, ftype).build()
        print(f"{out / fname}  ({pages} pages)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
