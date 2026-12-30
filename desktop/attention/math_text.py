"""Recognise math in Markdown without importing the UI or evaluating TeX."""
import re


# Consume code and escaped punctuation before matching math. In particular,
# "$10 and $20" is currency. Keep display environments intact through Markdown.
_TOKENS = re.compile(
    r"(?P<fence>^ {0,3}(?P<ticks>\x60{3,}|~{3,})(?P<lang>[^\n]*)\n"
    r"(?P<body>.*?)(?:^ {0,3}(?P=ticks)[ \t]*(?=\n|$)|\Z))"
    r"|(?P<code>(?P<tick>\x60+)[^\n]*?(?P=tick)|\\[\\$])"
    r"|\$\$(?P<block>.+?)(?<!\\)\$\$"
    r"|\\\[(?P<square>.+?)\\\]"
    r"|\\\((?P<round>.+?)\\\)"
    r"|(?<!\$)\$(?![\s$]|\d+(?:\.\d+)?[，。；、])"
    r"(?P<inline>(?:\\[^\n]|[^\\$\n\x60])+?)(?<!\s)\$(?![\d$])"
    r"|(?P<env>\\begin\{(?P<name>(?:equation|align|gather|multline|aligned|[bpvV]?matrix|cases)\*?)\}"
    r".*?\\end\{(?P=name)\})"
    r"|(?P<unmatched>\\[\[\]()])",
    re.MULTILINE | re.DOTALL,
)


def math_spans(text):
    """Yield offsets, bare TeX and display mode. Leave literal code alone."""
    if "$" not in text and "\\" not in text and "math" not in text:
        return
    for match in _TOKENS.finditer(text):
        kind = match.lastgroup
        if kind == "code":
            continue
        if kind == "fence":
            if match["lang"].strip().lower() != "math" or not match[0].rstrip().endswith(match["ticks"]):
                continue
            kind = "body"
        tex = "" if kind == "unmatched" else match[kind].strip()
        yield match.start(), match.end(), tex, kind not in ("inline", "round", "unmatched")
