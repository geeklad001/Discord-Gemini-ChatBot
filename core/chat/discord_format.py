"""Render model tables as Discord lists and paginate without truncating code."""

import re
from collections.abc import Iterator
from itertools import pairwise

_LIMIT = 1900
_FENCE = re.compile(r"^ {0,3}(`{3,64}|~{3,64})([^`~\n]{0,64})$")
_RULE = re.compile(r" {0,3}(?:-{3,}|\*{3,}|_{3,})[ \t]*")
# Scan inline constructs first. Pipes in a link, spoiler or code span are content.
_INLINE = re.compile(
    r"\\.|``[^`]*``|`[^`]*`|\|\|[^|]+\|\||\[[^\[\]\n]*\]\(https?://[^\s)]+\)|<https?://[^\s>]+>|\|"
)
_LINK = re.compile(r"\[[^\[\]\n]*\]\(https?://[^\s)]+\)|<?https?://[^\s>]+>?", re.I)


def discord_length(text: str) -> int:
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


def _cells(line: str) -> list[str]:
    if "|" not in line:
        return []
    line = line.strip()
    edges = [m.start() for m in _INLINE.finditer(line) if m[0] == "|"]
    if not edges:
        return []
    if edges[0] != 0:
        edges.insert(0, -1)
    if edges[-1] != len(line) - 1:
        edges.append(len(line))
    return [line[i + 1:j].strip() for i, j in pairwise(edges)]


def _render_rows(headers: list[str], rows: list[list[str]]) -> Iterator[str]:
    if len(headers) == 2:
        yield " · ".join(headers)
    elif sum(map(len, headers)) > 160:
        # Avoid repeating long labels in every row.
        yield " · ".join(headers)
        headers = [str(n + 1) for n in range(len(headers))]
    for row in rows:
        label = row[0] or headers[0]
        if not label.startswith(("**", "__", "`")):
            label = f"**{label}**"
        if len(headers) == 2:
            yield f"- {label} — {row[1] or '—'}"
        else:
            yield f"- {label}"
            for field, value in zip(headers[1:], row[1:], strict=True):
                yield f"  - {field}：{value or '—'}"


def _format_lines(lines: list[str]) -> Iterator[str]:
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if i + 1 < len(lines) and "|" in line and "|" in lines[i] and "-" in lines[i]:
            headers = _cells(line)
            separators = _cells(lines[i])
            if (2 <= len(headers) == len(separators) and all(headers)
                    and all(re.fullmatch(r":?-{3,}:?", s) for s in separators)):
                rows = []
                end = i + 1
                while end < len(lines):
                    values = _cells(lines[end])
                    if len(values) != len(headers):
                        break
                    rows.append(values)
                    end += 1
                if rows:
                    yield from _render_rows(headers, rows)
                    i = end
                    continue
        yield "" if _RULE.fullmatch(line) else line


def _blocks(text: str) -> Iterator[tuple[str, str, str]]:
    """Keep fenced content opaque to the Markdown converter."""
    lines = text.replace("\r\n", "\n").split("\n")
    start = 0
    i = 0
    while i < len(lines):
        match = _FENCE.fullmatch(lines[i])
        if not match:
            i += 1
            continue
        if i > start:
            yield "", "\n".join(_format_lines(lines[start:i])), ""
        marker = match[1]
        closing = re.compile(r" {0,3}" + marker[0] + "{" + str(len(marker)) + r",}[ \t]*")
        i += 1
        start = i
        while i < len(lines) and not closing.fullmatch(lines[i]):
            i += 1
        fence = "`" * len(marker)
        yield fence + match[2], "\n".join(lines[start:i]), fence
        i += 1
        start = i
    if i > start:
        yield "", "\n".join(_format_lines(lines[start:i])), ""


def _wrap(opener: str, body: str, closer: str) -> str:
    return f"{opener}\n{body}\n{closer}" if opener else body


def format_discord_text(text: str) -> str:
    return "\n".join(_wrap(*block) for block in _blocks(text)).strip()


def _split_body(body: str, limit: int) -> Iterator[str]:
    """Prefer complete lines, then preserve URLs that fit on the next message."""
    start = 0
    while len(body) - start > limit // 2:
        end = min(start + limit, len(body))
        if discord_length(body[start:end]) > limit:
            # Cutting by encoded bytes can split an emoji's surrogate pair.
            end = start + len(body[start:end].encode("utf-16-le", "replace")[:2 * limit].decode("utf-16-le", "ignore"))
        if end == len(body):
            break
        newline = body.rfind("\n", start, end + 1)
        if newline > start:
            yield body[start:newline]
            start = newline + 1
        else:
            for link in _LINK.finditer(body, start, end + limit):
                if start < link.start() < end < link.end() and discord_length(link[0]) <= limit:
                    end = link.start()
                    break
            yield body[start:end]
            start = end
    yield body[start:]


def split_discord_messages(text: str) -> Iterator[str]:
    pending = ""
    for opener, body, closer in _blocks(text):
        budget = _LIMIT - discord_length(_wrap(opener, "", closer))
        for segment in _split_body(body, budget):
            piece = _wrap(opener, segment, closer)
            combined = f"{pending}\n{piece}" if pending else piece
            if discord_length(combined) > _LIMIT:
                chunk = pending.strip()
                if chunk:
                    yield chunk
                pending = piece
            else:
                pending = combined
    tail = pending.strip()
    if tail:
        yield tail
