"""Documents in: read files, split into clauses, and spot risky wording without any AI."""
import io
import re
from fractions import Fraction

from .model import Clause

NUMBERED = re.compile(
    r"^\s*(?:#+\s*)?(?:(?:clause|section|article|rule|para(?:graph)?|§)\s*)?"
    r"(\d{1,3}(?:\.\d{1,3}){0,4}|[A-Z](?=[.)])|[ivxl]{1,6}(?=[.)]))[.):]?\s+(?=\S)", re.I)
SUB = re.compile(r"^\s*(\([a-z]{1,4}\)|\(\d{1,2}\)|[a-z]\))\s+(?=\S)", re.I)


def read_file(name: str, data: bytes) -> str:
    kind = name.lower().rsplit(".", 1)[-1]
    if kind == "pdf":
        from pypdf import PdfReader
        from pypdf.errors import PyPdfError
        try:
            text = "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(data)).pages)
        except PyPdfError as e:
            raise ValueError(f"{name} could not be read as a PDF: {e}") from None
        if len(text.strip()) < 40:
            raise ValueError(f"{name} looks like a scan with no text in it. Paste the text instead.")
        return text
    if kind == "docx":
        import docx
        from docx.table import Table
        try:
            doc = docx.Document(io.BytesIO(data))
        except Exception as e:  # python-docx raises several unrelated types for a damaged file
            raise ValueError(f"{name} could not be read as a Word file: {e}") from None
        return "\n".join("\n".join(" | ".join(c.text for c in row.cells) for row in b.rows) if isinstance(b, Table) else b.text
                         for b in doc.iter_inner_content())
    if kind in ("txt", "md", "text"):
        return data.decode("utf-8", errors="replace")
    raise ValueError(f"{name}: use a PDF, Word (.docx) or text file, or paste the text.")


def split(text: str, doc: str, prefix: str = "") -> list[Clause]:
    """One clause per numbered item; unnumbered text falls back to paragraphs. Nothing is thrown away."""
    out, used, main = [], set(), ""

    def new(label, body):
        base, n = label, 2
        while label in used:
            label, n = f"{base}~{n}", n + 1
        used.add(label)
        out.append(Clause(id=prefix + label, label=label, doc=doc, text=body))

    blank = True
    for line in text.replace("\r", "").split("\n"):
        line = line.strip()
        if not line:
            blank = True
            continue
        num, sub = NUMBERED.match(line), SUB.match(line)
        if num:
            main = num[1].rstrip(".")
            new(main, line[num.end():].strip())
        elif sub:
            new(main + (sub[1] if sub[1][0] == "(" else f"({sub[1]}"), line[sub.end():].strip())
        elif out and not blank and not out[-1].label.startswith("¶"):
            out[-1].text += " " + line
        elif out and out[-1].label.startswith("¶") and not blank:
            out[-1].text += " " + line
        else:
            new(f"¶{sum(c.label.startswith('¶') for c in out) + 1}", line)
        blank = False
    return out


def clauses_from(docs: list[tuple[str, str]]) -> list[Clause]:
    many = len(docs) > 1
    return [c for i, (name, text) in enumerate(docs) for c in split(text, name, chr(65 + i) + ":" if many else "")]


# ---- numbers in prose ----------------------------------------------------

UNITS = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()
SCALE = {"hundred": 100, "thousand": 1000, "lakh": 10**5, "lac": 10**5, "million": 10**6, "crore": 10**7, "billion": 10**9, "k": 1000}
WORD = "|".join([*UNITS[1:], *TENS[2:]])


def numbers(text: str) -> set[Fraction]:
    """Every number a passage mentions, in digits or words, with lakh/crore and fractions."""
    t = text.lower()
    found = set()
    for m in re.finditer(r"(\d[\d,]*(?:\.\d+)?)\s*(hundred|thousand|lakh|lac|million|crore|billion|k\b)?", t):
        v = Fraction(m[1].rstrip(",").replace(",", ""))
        found |= {v, v * SCALE.get(m[2], 1)}
    for m in re.finditer(rf"\b({WORD})(?:[\s-]+({WORD}))?(?:\s+(hundred|thousand|lakh|lac|million|crore))?\b", t):
        a, b = (UNITS.index(w) if w in UNITS else TENS.index(w) * 10 if w else 0 for w in (m[1], m[2] or ""))
        v = Fraction(a + b if a >= 20 and 0 < b < 10 else a)
        found |= {v * SCALE.get(m[3], 1), v}
        if b and not (a >= 20 and b < 10):
            found.add(Fraction(b))
    for word, v in {"half": Fraction(1, 2), "one-third": Fraction(1, 3), "two-thirds": Fraction(2, 3), "quarter": Fraction(1, 4),
                    "double": Fraction(2), "twice": Fraction(2), "annual": Fraction(12), "once": Fraction(1), "a hundred": Fraction(100)}.items():
        if word in t:
            found.add(v)
    return found


# ---- wording that hides a loophole ---------------------------------------

WORDING = [
    ("goalposts", "high", "The rules can be changed later without your agreement",
     r"(?:may|can|reserves? the right to|shall be entitled to)\b[^.;]{0,80}\b(?:amend|modify|change|revise|alter|withdraw|discontinue|vary)\b[^.;]{0,140}|subject to change\b[^.;]{0,60}",
     "Require written notice, a minimum notice period, and no effect on claims already made."),
    ("discretion", "medium", "One side decides, with no test to meet",
     r"[^.;]{0,80}\b(?:sole|absolute|full|unfettered|own|entire)(?: and (?:absolute|exclusive))? discretion\b[^.;]{0,60}|[^.;]{0,80}\b(?:as (?:it|they|we) (?:deems?|sees?|thinks?) (?:fit|appropriate|necessary)|decision (?:shall be|is|will be) final)\b[^.;]{0,60}",
     "State the grounds the decision must rest on, a time limit, and a way to appeal."),
    ("vague", "low", "This word has no fixed meaning here",
     r"\b(?:reasonable|reasonably|as soon as (?:possible|practicable)|promptly|without undue delay|satisfactory|adequate|appropriate|material(?:ly)? (?:change|breach|adverse)|from time to time|exceptional circumstances|genuine|good standing|normally|generally)\b",
     "Replace it with a number, a date or a list."),
    ("elsewhere", "low", "The real rule is in another document",
     r"[^.;]{0,60}\b(?:as per|in accordance with|according to|subject to|governed by|as (?:set out|specified|notified|prescribed|defined|published) (?:in|by|on))\s+(?:the\s+)?(?:[\w’']+\s+){0,4}(?:policy|policies|handbook|guidelines?|schedule|annexure|circular|website|portal|tariff|rate card|manual)\b[^.;]{0,40}",
     "Attach the other document, or copy the rule in here."),
]


def wording(clauses: list[Clause]) -> list[dict]:
    out = []
    known = {}
    for c in clauses:
        known.setdefault(c.doc, set()).add(c.label.split("~")[0].lower())

    def add(kind, severity, title, detail, clause, quote, fix):
        out.append({"key": f"{kind}|{clause.id}|{quote[:60]}", "kind": kind, "severity": severity, "title": title, "detail": detail, "where": [],
                    "fix": fix, "hurts": "", "helps": "", "rules": [], "clauses": [clause.id], "headers": [], "case": None, "facts": None,
                    "chart": None, "quote": quote, "proved": False})

    for c in clauses:
        for kind, severity, title, pattern, fix in WORDING:
            hits = list(dict.fromkeys(m[0].strip(" ,") for m in re.finditer(pattern, c.text, re.I)))
            if hits:
                shown = "”, “".join(hits[:3])
                add(kind, severity, title if kind != "vague" else f"“{hits[0]}” has no fixed meaning here", f"Clause {c.label}: “{shown}”.", c, hits[0], fix)
        for m in re.finditer(r"\b(?:clause|section|article|rule)\s+(\d+(?:\.\d+)*(?:\([a-z0-9]+\))*)(?!\s*(?:of|,?\s*\d{4}))", c.text, re.I):
            ref = m[1].lower()
            labels = known[c.doc]
            if any(l[0].isdigit() for l in labels) and ref not in labels and not any(l.startswith((ref + ".", ref + "(")) for l in labels):
                add("missing", "medium", f"Points to clause {m[1]}, which does not exist", f"Clause {c.label} relies on “{m[0]}”, but there is no such clause here.", c, m[0],
                    "Correct the reference or add the missing clause.")
    return out
