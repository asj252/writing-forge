#!/usr/bin/env python3
"""检查标题与细节的回声及可见文案中的内部术语。仅用 Python 标准库。"""

from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import contextlib
import html
from html.parser import HTMLParser
import io
import json
import pathlib
import re
import string
import unicodedata
import unittest
from unittest import mock
from types import SimpleNamespace
from typing import NamedTuple
import xml.etree.ElementTree as ET


HEADER_FIELDS = (
    "title", "capsule", "header", "heading", "badge", "kicker", "label", "headline", "top",
)
DETAIL_FIELDS = (
    "detail", "details", "body", "summary", "bullets", "description", "subtitle",
    "sub", "footer", "caption", "lines", "points", "text",
)
CONTAINER_FIELDS = ("cards", "slides", "items")

HAN_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\U00020000-\U000323af]+")
HAN_PARTICLES = re.compile(r"[的了着和与及或而但并把被给让之其该这那是]+")
HAN_STOPWORDS = frozenset("以及 或者 并且 而且 但是 如果 因为 所以 虽然 然而 其中 同时".split())
ASCII_WORD = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")
ASCII_STOPWORDS = frozenset(
    "a an the and or for with to in on of by is are be as at from that this it via vs "
    "into over under not no all each more than".split()
)

ASCII_LEFT = r"(?<![A-Za-z0-9_])"
ASCII_RIGHT = r"(?![A-Za-z0-9_])"
DEV_JARGON_PATTERNS = (
    ("svg_css_attr", re.compile(
        ASCII_LEFT + r"(?:viewBox|clipPath|foreignObject|aria-labelledby|stroke-width|"
        r"stroke-dasharray|font-family|font-weight|letter-spacing|box-shadow|border-radius|"
        r"z-index|flex-direction|xmlns)" + ASCII_RIGHT, re.I
    )),
    ("hex_color", re.compile(
        ASCII_LEFT + r"#(?:[0-9a-f]{8}|[0-9a-f]{6}|(?=[0-9a-f]*[a-f])[0-9a-f]{3,4}|000)"
        + ASCII_RIGHT, re.I
    )),
    ("css_color_func", re.compile(
        ASCII_LEFT + r"(?:rgba?|hsla?)\([ \t]*(?=[-+0-9.%]|var\(--)"
        r"(?:[^()\r\n]|\([^()\r\n]*\))*\)", re.I
    )),
    ("render_impl_jargon", re.compile(
        r"硬阴影|" + ASCII_LEFT + r"(?:hard[- ]shadow|drop[- ]shadow)" + ASCII_RIGHT, re.I
    )),
    ("version_shorthand", re.compile(
        ASCII_LEFT + r"(?:[Vv][0-9]+(?:\.[0-9]+)*|VS)" + ASCII_RIGHT
    )),
    ("internal_ticket_code", re.compile(
        ASCII_LEFT + r"(?:(?:WF|CMF|MT|HUB)-T[0-9]+|T0[0-9]{2,}|"
        r"(?:SK|EW|PA|PK|RES)-[A-Z][0-9]+)" + ASCII_RIGHT
    )),
    ("internal_issue_pr", re.compile(
        ASCII_LEFT + r"(?:issue|PR)[ \t]*#[0-9]+" + ASCII_RIGHT, re.I
    )),
    ("internal_workflow_phrase", re.compile(
        r"任务书|工单代号|内部工单|交付查验|阻断门禁|验收标准|审稿轮次"
    )),
)
SHORT_COLOR_CONTEXT = re.compile(
    r"(?:背景色|前景色|填充色|描边色|颜色|色码|色值|"
    + ASCII_LEFT + r"(?:colou?r|hex(?:[ \t]+(?:colou?r|code))?)" + ASCII_RIGHT
    + r")[ \t]*(?:(?:(?:默认|建议|可|应)[ \t]*)?"
    r"(?:改为|设为|设置为|设置成|指定为|等于|使用|采用|选用|选为|取为|[为是设用取选])|"
    r"(?:is[ \t]+)?set[ \t]+(?:as|to)|should[ \t]+be|is|as|to)?"
    r"[ \t]*[:=]?[ \t]*(#[0-9]{3,4})" + ASCII_RIGHT, re.I
)


class InputParseError(ValueError):
    """输入不能完整解析。"""


class Copy:
    def __init__(self):
        self.units = []
        self.pairs = []

    def add(self, location, text):
        if text.strip():
            self.units.append((location, text))
            return text
        return ""

    def pair(self, location, headers, details):
        header = "\n".join(filter(None, headers))
        detail = "\n".join(filter(None, details))
        if header and detail:
            self.pairs.append((location, header, detail))


def _norm(text):
    return unicodedata.normalize("NFKC", text)


def _english_words(text):
    result = set()
    for match in ASCII_WORD.finditer(text):
        word = match.group().lower()
        if word in ASCII_STOPWORDS or not re.search(r"[a-z]", word):
            continue
        if len(word) > 4 and word.endswith("ies"):
            word = word[:-3] + "y"
        elif word.endswith(("sses", "xes", "zes", "ches", "shes")):
            word = word[:-2]
        elif len(word) > 2 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
            word = word[:-1]
        result.add(word)
    return result


def _shared_han(left, right):
    """逐行记录公共后缀长度，收集不可继续向右延伸的连续重合。"""
    previous = [0] * (len(right) + 1)
    for i, char in enumerate(left, 1):
        current = [0] * (len(right) + 1)
        for j, other in enumerate(right, 1):
            if char != other:
                continue
            size = current[j] = previous[j - 1] + 1
            if size >= 2 and (i == len(left) or j == len(right) or left[i] != right[j]):
                yield left[i - size:i]
        previous = current


def find_echo_overlaps(header_text: str, detail_text: str) -> list[str]:
    header, detail = _norm(header_text), _norm(detail_text)
    overlaps = _english_words(header) & _english_words(detail)

    def chunks(text):
        return {chunk for run in HAN_RUN.findall(text) for chunk in HAN_PARTICLES.split(run)
                if len(chunk) >= 2}

    shared = {
        word for left in chunks(header) for right in chunks(detail)
        for word in _shared_han(left, right) if word not in HAN_STOPWORDS
    }
    longest = []
    for word in sorted(shared, key=lambda value: (-len(value), value)):
        if not any(word in larger for larger in longest):
            longest.append(word)
    return sorted(overlaps.union(longest))


def _gloss_follows(line, end, reader):
    gloss = re.match(r"[ \t]{0,4}\(([^()]*)\)", line[end:])
    if gloss is None:
        return False
    return any(match.start() <= 12 for match in _term_pattern(reader).finditer(gloss[1]))


def _term_pattern(term):
    left = ASCII_LEFT if re.match(r"[A-Za-z0-9_]", term) else ""
    right = ASCII_RIGHT if re.search(r"[A-Za-z0-9_]$", term) else ""
    return re.compile(left + re.escape(term) + right)


def _scan_jargon_in_text(unit_id, text, *, terms=(), allow_exact=(), allow_lower=()):
    glossary = dict(terms)
    extra_patterns = [_term_pattern(code) for code in glossary]
    findings = []
    for raw_line in text.splitlines():
        line = _norm(raw_line)
        matches = {
            (match.start(), match.end()): rule
            for rule, pattern in DEV_JARGON_PATTERNS for match in pattern.finditer(line)
        }
        matches.update((match.span(1), "hex_color") for match in SHORT_COLOR_CONTEXT.finditer(line))
        for pattern in extra_patterns:
            for match in pattern.finditer(line):
                matches.setdefault(match.span(), "terms_table")
        for (start, end), rule in sorted(matches.items()):
            token = line[start:end]
            case_sensitive = token == "VS" or (
                token in glossary and token.isascii() and token.isalpha() and token.isupper()
            )
            allowed = token in allow_exact or (not case_sensitive and token.lower() in allow_lower)
            if allowed or (token in glossary and _gloss_follows(line, end, glossary[token])):
                continue
            findings.append({
                "unit": unit_id,
                "rule": rule,
                "match": token,
                "excerpt": line[max(0, start - 24):end + 24].strip(),
            })
    return findings


def _unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InputParseError(f"JSON 键重复：{key}")
        result[key] = value
    return result


def _reject_constant(value):
    raise InputParseError(f"JSON 常量无效：{value}")


def _extract_json(raw):
    document = json.loads(raw, object_pairs_hook=_unique_keys, parse_constant=_reject_constant)
    copy = Copy()

    def read_fields(card, location, keys):
        texts = []
        for key in keys:
            if key not in card:
                continue
            value = card[key]
            if isinstance(value, str):
                texts.append(copy.add(f"{location}.{key}", value))
            elif isinstance(value, list) and value and all(
                isinstance(item, str) and item.strip() for item in value
            ):
                texts.extend(copy.add(f"{location}.{key}[{i}]", item) for i, item in enumerate(value))
            else:
                raise InputParseError(f"{location}.{key} 须为字符串或非空字符串列表")
        return texts

    def visit(node, location):
        if isinstance(node, list) and node:
            for i, item in enumerate(node):
                if not isinstance(item, dict):
                    raise InputParseError(f"{location}[{i}] 须为卡片对象")
                visit(item, f"{location}[{i}]")
            return
        if not isinstance(node, dict):
            raise InputParseError(f"{location} 须为卡片对象或非空卡片列表")
        before = len(copy.units)
        headers = read_fields(node, location, HEADER_FIELDS)
        details = read_fields(node, location, DETAIL_FIELDS)
        if (headers or details) and not any(headers + details):
            raise InputParseError(f"{location} 的文案槽位全空")
        copy.pair(location, headers, details)
        for key in CONTAINER_FIELDS:
            if key in node:
                visit(node[key], f"{location}.{key}")
        if len(copy.units) == before:
            raise InputParseError(f"{location} 没有可读文案")

    visit(document, "$")
    return copy


SVG_HIDDEN = {"defs", "clipPath", "mask", "pattern", "style", "script"}
SVG_TEXT = {"text", "title", "desc"}


class SvgLine(NamedTuple):
    text: str
    role: str
    role_group: bool = False


def _local_name(node):
    return node.tag.rsplit("}", 1)[-1]


def _svg_role(node):
    role = (node.get("data-copy-role") or node.get("data-role") or "").strip().lower()
    if role in HEADER_FIELDS:
        return "header"
    if role in DETAIL_FIELDS:
        return "detail"
    return ""


def _extract_svg(raw):
    if re.search(r"<!ENTITY", raw, re.I):
        raise InputParseError("SVG 含 <!ENTITY")
    root = ET.fromstring(raw)
    if _local_name(root) != "svg":
        raise InputParseError("根元素须为 <svg>")
    copy = Copy()

    def scan_aria(node, location):
        for key, value in node.attrib.items():
            if key.rsplit("}", 1)[-1] == "aria-label":
                copy.add(f"{location}@aria-label", value)

    def children(node, location):
        for i, child in enumerate(node, 1):
            tag = _local_name(child)
            if tag not in SVG_HIDDEN:
                yield child, f"{location}/{tag}[{i}]"

    def text_parts(node, location, role):
        # 尾随文字归父元素，即使前面的元素属于非展示定义。
        yield node.text or "", role
        visible = dict(children(node, location))
        for child in node:
            if child in visible:
                child_location = visible[child]
                if _local_name(child) in {"title", "desc"}:
                    walk(child, child_location)
                else:
                    scan_aria(child, child_location)
                    yield from text_parts(child, child_location, _svg_role(child) or role)
            yield child.tail or "", role

    def walk(node, location, inherited_role=""):
        scan_aria(node, location)
        tag = _local_name(node)
        own_role = _svg_role(node)
        role = own_role or inherited_role
        if tag in SVG_TEXT:
            parts = list(text_parts(node, location, role))
            source_text = "".join(value for value, _ in parts)
            copy.add(location, source_text)
            text = " ".join(source_text.split())
            if tag != "text":
                return []
            if not text:
                if own_role:
                    raise InputParseError(f"{location} 的角色标注缺少可读文字")
                return []
            # 组合检查同一行，也允许行内节点用角色标注划出配对的两侧。
            part_roles = {part_role for value, part_role in parts if value.strip()}
            if len(part_roles) == 1:
                return [SvgLine(text, part_roles.pop())]
            snippets = []
            for value, part_role in parts:
                if snippets and snippets[-1].role == part_role:
                    last = snippets.pop()
                    snippets.append(SvgLine(last.text + value, part_role))
                else:
                    snippets.append(SvgLine(value, part_role))
            return [SvgLine(part.text.strip(), part.role) for part in snippets if part.text.strip()]

        lines = [
            entry for child, child_location in children(node, location)
            for entry in walk(child, child_location, role)
        ]
        if tag not in {"g", "svg"}:
            return lines
        if tag == "svg" and any(line.role_group for line in lines):
            raise InputParseError(f"{location} 的角色组须在同一共同卡片 <g> 内配对")

        headers = [line.text for line in lines if line.role == "header"]
        details = [line.text for line in lines if line.role == "detail"]
        unmarked = [line.text for line in lines if not line.role]
        if tag == "g" and (own_role or inherited_role) and not (headers and details):
            if own_role and not lines:
                raise InputParseError(f"{location} 的角色标注缺少可读文字")
            return [SvgLine(line.text, line.role, own_role != "" or line.role_group) for line in lines]
        if headers or details:
            if tag == "svg":
                raise InputParseError(f"{location} 的角色标注须在同一 <g> 内配对")
            if headers:
                details.extend(unmarked)
            else:
                headers = unmarked
            if not headers or not details:
                raise InputParseError(f"{location} 的角色标注缺少配对文字")
        else:
            headers, details = unmarked[:1], unmarked[1:]
        copy.pair(location, headers, details)
        # 完整卡片在自己的容器消费，父容器只接收透传的同卡文字。
        return []

    walk(root, "<svg>")
    return copy


MD_FENCE = re.compile(r"^ {0,3}(?P<fence>[\x60]{3,}|~{3,})(?P<info>.*)$")
MD_SEPARATOR_CELL = re.compile(r":?-{3,}:?")
MD_TICK_RUN = re.compile(r"[\x60]+")
MD_INLINE_MARK = re.compile(r"[\\\x60<]")
MD_BLANK_LINE = re.compile(r"\n[^\S\n]*(?=\n|\Z)")
MD_LINE_COMMENT = re.compile(r"<!--.*?-->")
MD_HTML = re.compile(
    r"""</?[A-Za-z][A-Za-z0-9:-]*(?=[\s/>])"""
    # 保留单行标签的识别范围。跨行时要求合法的 Markdown HTML 属性，避免把正文或围栏接进标签。
    r"""(?:(?:[^<>"'\n]|"[^"\n]*"|'[^'\n]*')*"""
    r"""|(?:\s+[A-Za-z_:][A-Za-z0-9_.:-]*(?:\s*=\s*(?:[^\s"'=<>`]+|"[^"]*"|'[^']*')))*\s*/?)>"""
)
MD_LIST_MARK = re.compile(r"^(?:[-*+]|\d+[.)])[ \t]+")
MD_HEADING = re.compile(r"^ {0,3}#{1,4}(?:[ \t]+|$)(.*)$")
MD_RULE = re.compile(r"-{3,}")
CARD_HEADER_FIELDS = HEADER_FIELDS + ("标题", "胶囊", "主题")
CARD_FIELD = re.compile(
    r"^(" + "|".join(CARD_HEADER_FIELDS + DETAIL_FIELDS + ("细节", "正文", "描述", "要点"))
    + r")[：:][ \t]*(.*)$", re.I
)
MD_HEADER_LABEL = re.compile(r"标题|胶囊|主题|\b(?:title|capsule|header|heading)\b", re.I)
MD_DETAIL_LABEL = re.compile(r"细节|正文|描述|要点|\b(?:detail|body|description|summary)\b", re.I)


def _md_closing_ticks(text, start, width):
    return next((candidate for candidate in MD_TICK_RUN.finditer(text, start)
                 if len(candidate[0]) == width), None)


def _md_field(stripped):
    return CARD_FIELD.fullmatch(MD_LIST_MARK.sub("", stripped))


def _md_fence_opener(line):
    match = MD_FENCE.match(line)
    if match and (match["fence"][0] != "\x60" or "\x60" not in match["info"]):
        return match["fence"]
    return ""


def _md_paragraph_break(line, stripped):
    return not stripped or MD_HEADING.match(line) or MD_RULE.fullmatch(stripped)


def _md_table_start(lines, index, *, header=None):
    line = lines[index] if header is None else header
    if "|" not in line or index + 1 >= len(lines):
        return False
    stripped = line.strip()
    if _md_paragraph_break(line, stripped) or _md_field(stripped):
        return False
    separator = MD_LINE_COMMENT.sub("", lines[index + 1])
    return "|" in separator and "-" in separator and re.fullmatch(r"[ \t|:\-]+", separator) is not None


def _md_table_has_data_row(lines, index):
    return index + 2 < len(lines) and "|" in lines[index + 2]


def _md_multiline_code_end(lines, index, width, *, in_field):
    # 只在同一段落或字段内查找定长闭合符。
    for next_index in range(index + 1, len(lines)):
        line = lines[next_index]
        stripped = line.strip()
        if _md_paragraph_break(line, stripped) or _md_fence_opener(line):
            break
        indent = _indent_columns(line)
        field = _md_field(stripped)
        if field and (field[1].lower() in CARD_HEADER_FIELDS or indent < 2):
            break
        if indent < 2 and _md_table_start(lines, next_index):
            break
        # 字段遇浅缩进管道即结束。普通段落里的缩进示例须有表格数据行才切断代码。
        if indent < 4 and stripped.startswith("|") and (
            in_field or (_md_table_has_data_row(lines, next_index) and _md_table_start(lines, next_index))
        ):
            break
        close = _md_closing_ticks(line, 0, width)
        if close:
            return next_index, close.end()
    return None


def _md_heading_tag_limit(lines, offsets, index, end):
    for next_index in range(index + 1, len(lines)):
        line = lines[next_index]
        if _md_paragraph_break(line, line.strip()) or _md_fence_opener(line):
            return offsets[next_index] - 1
    return end


def _strip_md_preamble_and_fences(raw, *, plain_text=False):
    visible, _ = _prepare_md(raw, plain_text=plain_text)
    return visible


def _prepare_md(raw, *, plain_text):
    """返回可见原文和从上一行延续的行内标记的行索引。"""
    raw = raw.replace("\r\n", "\n").replace("\r", "\n").lstrip("\ufeff")
    # 保留被剥除内容的行界，避免两侧文字连成同一个代号或释义。
    raw = re.sub(r"\A---[ \t]*\n.*?\n(?:---|\.\.\.)[ \t]*(?:\n|$)",
                 lambda match: "\n" * match[0].count("\n"), raw, count=1, flags=re.S)
    lines = raw.split("\n")
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line) + 1)
    visible = []
    inline_continuations = set()
    fence = ""
    in_comment = False
    in_paragraph = False
    in_field = False
    in_table = False
    inline_end = 0
    paragraph_tag_limit = -1
    heading_tag_limit = None
    heading = False
    for index, line in enumerate(lines):
        offset = offsets[index]
        in_table = in_table and "|" in line
        continued_inline = bool(inline_end)
        if continued_inline:
            inline_continuations.add(index)
        if inline_end > offset + len(line):
            visible.append(line)
            continue
        if fence:
            match = MD_FENCE.match(line)
            if match and match["fence"].startswith(fence) and not match["info"].strip():
                fence = ""
            visible.append("")
            continue
        if not in_comment and not inline_end:
            fence = _md_fence_opener(line)
            if fence:
                visible.append("")
                in_paragraph = False
                continue
            if not plain_text and not in_paragraph and not in_field and _indent_columns(line) >= 4:
                visible.append("")
                continue

        if not continued_inline:
            heading = bool(MD_HEADING.match(line))
            heading_tag_limit = None
        stripped = line.strip()
        # 无外框、分隔线另起缩进且无数据的示例仍按段落处理。
        table_header = (
            not in_table and not in_comment and not continued_inline and _md_table_start(lines, index)
            and (stripped.startswith("|") or _md_table_has_data_row(lines, index)
                 or _indent_columns(lines[index + 1]) <= max(1, _indent_columns(line)))
        )
        in_table = in_table or table_header
        # 表头的反引号限于本行，实际跨行 HTML 标签仍可延续。
        single_line_tag = (in_table and not table_header) or not stripped or MD_RULE.fullmatch(stripped)
        single_line_code = single_line_tag or heading or table_header
        pieces = []
        start = 0
        position = inline_end - offset if inline_end else 0
        inline_end = 0
        while position < len(line):
            if in_comment:
                close = line.find("-->", position)
                if close == -1:
                    break
                start = position = close + 3
                in_comment = False
                continue
            mark = MD_INLINE_MARK.search(line, position)
            if not mark:
                break
            position = mark.start()
            if line.startswith("<!--", position):
                pieces.append(line[start:position])
                start = position = position + 4
                in_comment = True
            elif mark[0] == "\x60":
                run = MD_TICK_RUN.match(line, position)
                width = len(run[0])
                close = _md_closing_ticks(line, run.end(), width)
                position = close.end() if close else run.end()
                if not close and not single_line_code:
                    code_end = _md_multiline_code_end(
                        lines, index, width,
                        in_field=bool(_md_field(stripped)) or (in_field and _indent_columns(line) >= 2),
                    )
                    if code_end:
                        last_index, last_position = code_end
                        inline_end = offsets[last_index] + last_position
                        break
            elif mark[0] == "\\" and position + 1 < len(line) and line[position + 1] in string.punctuation:
                position += 2
            elif mark[0] == "<":
                # 完整标签内的注释标记只是属性字面量。
                if single_line_tag:
                    limit = offset + len(line)
                elif heading:
                    if heading_tag_limit is None:
                        heading_tag_limit = _md_heading_tag_limit(lines, offsets, index, len(raw))
                    limit = heading_tag_limit
                else:
                    if offset > paragraph_tag_limit:
                        blank = MD_BLANK_LINE.search(raw, offset)
                        paragraph_tag_limit = blank.start() if blank else len(raw)
                    limit = paragraph_tag_limit
                tag = MD_HTML.match(raw, offset + position, limit)
                if tag:
                    position = tag.end() - offset
                    if position > len(line):
                        inline_end = tag.end()
                else:
                    position += 1
            else:
                position += 1
        if not in_comment:
            pieces.append(line[start:])
        shown = "".join(pieces)
        visible.append(shown)
        if continued_inline:
            continue
        # 用去除注释后的表头确认表格。跨行标签延续到下一行时退出表格状态。
        if table_header or not in_table:
            in_table = not in_comment and not inline_end and _md_table_start(lines, index, header=shown)
        stripped = shown.strip()
        if stripped:
            if MD_HEADING.match(shown) or MD_RULE.fullmatch(stripped):
                in_field = in_paragraph = False
            else:
                in_field = bool(_md_field(stripped)) or (in_field and _indent_columns(shown) >= 2)
                in_paragraph = not in_field
        else:
            in_paragraph = False
    return "\n".join(visible), inline_continuations


class _ImageAlt(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.alt = ""

    def handle_starttag(self, tag, attrs):
        if tag == "img":
            self.alt = next((value or "" for key, value in attrs if key == "alt"), "")


def _clean_md_inline(text):
    """从左到右区分转义字符、代码跨度和带引号属性的 HTML 标签。"""
    pieces = []
    start = position = 0
    while position < len(text):
        char = text[position]
        if char == "\\" and position + 1 < len(text) and text[position + 1] in string.punctuation:
            pieces.append(html.unescape(text[start:position]))
            pieces.append(text[position + 1])
            start = position = position + 2
            continue
        if char == "\x60":
            run = MD_TICK_RUN.match(text, position)
            close = _md_closing_ticks(text, run.end(), len(run[0]))
            if close:
                pieces.append(html.unescape(text[start:position]))
                pieces.append(html.unescape(text[run.end():close.start()]))
                start = position = close.end()
            else:
                position = run.end()
            continue
        if char == "<":
            tag = MD_HTML.match(text, position)
            if tag:
                pieces.append(html.unescape(text[start:position]))
                parser = _ImageAlt()
                parser.feed(tag[0])
                parser.close()
                if parser.alt.strip():
                    pieces.extend(("\n", parser.alt, "\n"))
                elif re.match(r"<br(?=[\s/>])", tag[0], re.I):
                    pieces.append("\n")
                start = position = tag.end()
                continue
        position += 1
    pieces.append(html.unescape(text[start:]))
    return "".join(pieces)


def _split_md_cells(line):
    cells = [""]
    # 逐个消费转义，避免把 \| 当分栏，也保留双反斜杠后的分栏符。
    for token in re.findall(r"\\.|[^\\|]+|[|\\]", line.strip()):
        if token == "|":
            cells.append("")
        else:
            cells[-1] += token
    if len(cells) > 1 and not cells[0]:
        cells.pop(0)
    if len(cells) > 1 and not cells[-1]:
        cells.pop()
    return [cell.strip() for cell in cells]


def _table_separator(line, width, location):
    cells = _split_md_cells(line)
    if len(cells) != width or not all(MD_SEPARATOR_CELL.fullmatch(cell) for cell in cells):
        raise InputParseError(f"{location} 表格分隔线列数不匹配或含无效列")


def _indent_columns(line):
    expanded = line.expandtabs(4)
    return len(expanded) - len(expanded.lstrip(" "))


def read_terms_markdown(raw):
    lines = _strip_md_preamble_and_fences(raw).split("\n")
    terms = {}
    found = False
    for i, line in enumerate(lines):
        headings = _split_md_cells(line)
        if headings != ["内部代号", "读者用语"]:
            continue
        found = True
        _table_separator(lines[i + 1] if i + 1 < len(lines) else "", len(headings), f"第 {i + 2} 行")
        for row in lines[i + 2:]:
            if "|" not in row:
                break
            cells = _split_md_cells(row)
            if len(cells) != len(headings):
                raise InputParseError("对照表数据行须含两列")
            code, reader = (_norm(_clean_md_inline(cell)).strip() for cell in cells)
            if not code or not reader or len(code.splitlines()) != 1 or len(reader.splitlines()) != 1:
                raise InputParseError("对照表代号和读者用语须为非空单行")
            if code in terms and terms[code] != reader:
                raise InputParseError(f"对照表为 {code} 指定了不同释义")
            terms[code] = reader
    if not found:
        raise InputParseError("对照表缺少「内部代号」与「读者用语」表头及分隔线")
    return list(terms.items())


def _extract_md(raw, *, plain_text=False):
    visible, inline_continuations = _prepare_md(raw, plain_text=plain_text)
    lines = visible.split("\n")
    copy = Copy()
    headers, details = [], []
    location = ""
    continuation = None
    section = False
    paragraph = []
    field_lines = []

    def flush_paragraph():
        if paragraph:
            number, _ = paragraph[0]
            text = copy.add(f"第 {number} 行", _clean_md_inline("\n".join(value for _, value in paragraph)))
            if section:
                details.append(text)
            paragraph.clear()

    def flush_field():
        if field_lines:
            number, _ = field_lines[0]
            text = copy.add(f"第 {number} 行", _clean_md_inline("\n".join(value for _, value in field_lines)))
            if text:
                continuation.append(text)
            field_lines.clear()

    def flush_card():
        flush_paragraph()
        flush_field()
        copy.pair(location, headers, details)
        headers.clear()
        details.clear()

    def append_inline_lines(target, value):
        nonlocal i
        target.append((i, value))
        while i in inline_continuations:
            target.append((i + 1, lines[i]))
            i += 1

    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        stripped = line.strip()
        line_location = f"第 {i} 行"
        indent = _indent_columns(line)
        if not stripped:
            flush_paragraph()
            flush_field()
            continue
        if not plain_text and indent >= 4 and not paragraph and continuation is None:
            continue

        heading = MD_HEADING.match(line)
        field = _md_field(stripped)
        if heading or field or MD_RULE.fullmatch(stripped):
            if heading or not field or field[1].lower() in CARD_HEADER_FIELDS:
                flush_card()
                location, section = line_location, bool(heading)
                continuation = headers if field else None
                if heading:
                    title_lines = []
                    append_inline_lines(title_lines, heading[1])
                    title = re.sub(r"[ \t]+#+[ \t]*$", "", "\n".join(value for _, value in title_lines))
                    headers.append(copy.add(location, _clean_md_inline(title)))
            else:
                flush_paragraph()
                flush_field()
                continuation = details
            if field:
                append_inline_lines(field_lines, field[2])
            continue

        if i not in inline_continuations and _md_table_start(lines, i - 1):
            flush_card()
            section, continuation = False, None
            columns = _split_md_cells(line)
            _table_separator(lines[i], len(columns), f"第 {i + 1} 行")
            headings = [
                copy.add(f"{line_location}.{column}", _clean_md_inline(value))
                for column, value in enumerate(columns, 1)
            ]
            i += 1
            while i < len(lines) and "|" in lines[i] and i + 1 not in inline_continuations:
                values = [
                    copy.add(f"第 {i + 1} 行.{column}", _clean_md_inline(value))
                    for column, value in enumerate(_split_md_cells(lines[i]), 1)
                ]
                copy.pair(
                    f"表格第 {i + 1} 行",
                    [value for label, value in zip(headings, values) if MD_HEADER_LABEL.search(label)],
                    [value for label, value in zip(headings, values) if MD_DETAIL_LABEL.search(label)],
                )
                i += 1
            continue

        if continuation is not None and indent >= 2:
            append_inline_lines(field_lines, stripped)
        else:
            flush_field()
            continuation = None
            append_inline_lines(paragraph, MD_LIST_MARK.sub("", stripped))

    flush_card()
    return copy


MMD_SHAPES = (
    ("[[", "]]"), ("((", "))"), ("{{", "}}"), ("[(", ")]"),
    ("[", "]"), ("(", ")"), ("{", "}"),
)
MMD_QUOTES = re.compile(r'"(?:\\.|[^"\\])*"', re.S)
MMD_DECLARATION = re.compile(
    r"(?:block-beta|(?:flowchart|graph)(?:[ \t]+(?:TB|TD|BT|RL|LR))?)(?=\s|$)"
)
MMD_STYLE = re.compile(r"(?:classDef|class|style|linkStyle|click)(?=\s|$)")
MMD_ARROW = re.compile(
    r'(?:--[ \t]+(?P<thin>"(?:\\.|[^"\\])*"|(?:(?!-->)[^"\r\n])+?)[ \t]+-->'
    r'|==[ \t]+(?P<thick>"(?:\\.|[^"\\])*"|(?:(?!==>)[^"\r\n])+?)[ \t]+==>'
    r'|<-->|<==>|-->|---|==>|-\.->|-\.-)'
)
MMD_NODE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*(?:-(?!-)[A-Za-z0-9_]+)*")
MMD_SPAN = re.compile(r":[1-9][0-9]*")
MMD_COLUMNS = re.compile(r"columns[ \t]+(?:[1-9][0-9]*|auto)")
MMD_BLOCK_OPEN = re.compile(r"block(?::[A-Za-z_][\w-]*)?(?::[1-9][0-9]*)?")
MMD_SUBGRAPH = re.compile(
    r'subgraph[ \t]+(?:(?:[A-Za-z_][\w-]*[ \t]*)?\[[ \t]*'
    r'(?P<label>"(?:\\.|[^"\\])*"|[^\[\]"\r\n]+)[ \t]*\]'
    r'|(?P<title>"(?:\\.|[^"\\])*"|[\w-]+(?:[ \t]+[\w-]+)*))', re.S
)
MMD_SPACE = re.compile(r"space(?::[1-9][0-9]*)?(?=\s|$)")
MMD_BREAK = re.compile(r"<br[ \t]*/?>|\r?\n", re.I)
MMD_ENTITY = re.compile(r"#(quot|lt|gt|amp|[0-9]+);")


def _mmd_statements(raw):
    """按语句分割，保留引号内真实换行和标签内的分号。"""
    start = position = 0
    closing = ""
    while position < len(raw):
        char = raw[position]
        if char == '"':
            quoted = MMD_QUOTES.match(raw, position)
            if not quoted:
                raise InputParseError("Mermaid 存在未闭合引号")
            position = quoted.end()
            continue
        if closing and raw.startswith(closing, position):
            position += len(closing)
            closing = ""
            continue
        if not closing:
            if raw.startswith("%%", position):
                yield raw[start:position].strip()
                newline = raw.find("\n", position)
                position = start = len(raw) if newline == -1 else newline + 1
                continue
            for opener, closer in (*MMD_SHAPES, ("|", "|")):
                if raw.startswith(opener, position):
                    closing = closer
                    position += len(opener) - 1
                    break
            if char in ";\r\n":
                yield raw[start:position].strip()
                start = position + 1
        elif char in "\r\n":
            raise InputParseError("Mermaid 标签的多行文字须置于双引号内")
        position += 1
    if closing:
        raise InputParseError("Mermaid 标签缺少闭合符号")
    yield raw[start:].strip()


def _mmd_label(value):
    value = value.strip()
    if MMD_QUOTES.fullmatch(value):
        value = value[1:-1]
    value = MMD_ENTITY.sub(lambda match: f"&{match[1]};" if not match[1].isdigit()
                           else f"&#{match[1]};", value)
    return html.unescape(value)


def _add_mmd_label(copy, location, label):
    lines = MMD_BREAK.split(_mmd_label(label))
    for number, line in enumerate(lines, 1):
        copy.add(f"{location}.{number}", line)
    copy.pair(location, lines[:1], lines[1:])


def _mmd_shape_end(statement, position, closer, location):
    while position < len(statement):
        if statement.startswith(closer, position):
            return position
        if statement[position] == '"':
            quoted = MMD_QUOTES.match(statement, position)
            if quoted is None:
                break
            position = quoted.end()
        else:
            position += 1
    raise InputParseError(f"{location} 的标签缺少闭合符号")


def _parse_mmd_statement(statement, kind, location, copy):
    block = kind == "block-beta"
    position = count = 0
    state = "start"

    def add_label(label):
        nonlocal count
        count += 1
        _add_mmd_label(copy, f"{location}.{count}", label)

    while position < len(statement):
        if statement[position].isspace():
            position += 1
            continue
        arrow = MMD_ARROW.match(statement, position)
        if arrow:
            if state != "node":
                raise InputParseError(f"{location} 的边缺少起点")
            label = arrow["thin"] or arrow["thick"]
            if label:
                add_label(label)
            position, state = arrow.end(), "arrow"
            continue
        if statement[position] == "|":
            if state != "arrow":
                raise InputParseError(f"{location} 的边标签须紧跟箭头")
            end = _mmd_shape_end(statement, position + 1, "|", location)
            add_label(statement[position + 1:end])
            position, state = end + 1, "edge_label"
            continue

        if state in {"node", "layout", "quoted"} and (
            not block or not statement[position - 1].isspace()
        ):
            raise InputParseError(f"{location} 缺少节点分隔符或箭头")
        spacer = MMD_SPACE.match(statement, position) if block else None
        quoted = MMD_QUOTES.match(statement, position)
        node = MMD_NODE.match(statement, position)
        if spacer:
            if state in {"arrow", "edge_label"}:
                raise InputParseError(f"{location} 的边终点须为节点")
            position, state = spacer.end(), "layout"
            continue
        if quoted:
            if not block or state in {"arrow", "edge_label"}:
                raise InputParseError(f"{location} 的独立引号块仅用于 block-beta 布局")
            label = quoted[0]
            position, state = quoted.end(), "quoted"
        elif node:
            label = node[0]
            position, state = node.end(), "node"
            shape_at = position
            while shape_at < len(statement) and statement[shape_at] in " \t":
                shape_at += 1
            for opener, closer in MMD_SHAPES:
                if statement.startswith(opener, shape_at):
                    label_start = shape_at + len(opener)
                    label_end = _mmd_shape_end(statement, label_start, closer, location)
                    label = statement[label_start:label_end]
                    position = label_end + len(closer)
                    break
        else:
            raise InputParseError(f"{location} 存在无法识别的语法：{statement[position:position + 24]}")
        span = MMD_SPAN.match(statement, position) if block else None
        if span:
            position = span.end()
        add_label(label)

    if state in {"arrow", "edge_label"}:
        raise InputParseError(f"{location} 的边缺少终点")


def _extract_mmd(raw):
    copy = Copy()
    kind = ""
    has_nodes = False
    blocks = []
    for number, statement in enumerate(filter(None, _mmd_statements(raw)), 1):
        location = f"Mermaid 语句 {number}"
        declaration = MMD_DECLARATION.match(statement)
        if declaration:
            if blocks:
                raise InputParseError(f"{blocks[-1]} 的块缺少 end")
            kind = declaration[0].split()[0]
            statement = statement[declaration.end():].lstrip()
        if not statement or MMD_STYLE.match(statement):
            continue
        if statement == "end":
            if not blocks:
                raise InputParseError(f"{location} 的 end 缺少对应开块")
            blocks.pop()
            continue
        if kind == "block-beta":
            if MMD_BLOCK_OPEN.fullmatch(statement):
                blocks.append(location)
                continue
            if MMD_COLUMNS.fullmatch(statement):
                continue
        else:
            subgraph = MMD_SUBGRAPH.fullmatch(statement)
            if subgraph:
                blocks.append(location)
                _add_mmd_label(copy, location, subgraph["label"] or subgraph["title"])
                continue
            if re.fullmatch(r"direction[ \t]+(?:TB|TD|BT|RL|LR)", statement):
                continue
        accessibility = re.fullmatch(r"acc(?:Title|Descr):[ \t]*(.+)", statement)
        if accessibility:
            copy.add(location, _mmd_label(accessibility[1]))
            continue
        before = len(copy.units)
        _parse_mmd_statement(statement, kind, location, copy)
        if len(copy.units) > before:
            has_nodes = True
    if blocks:
        raise InputParseError(f"{blocks[-1]} 的块缺少 end")
    if not has_nodes:
        raise InputParseError("Mermaid 无有效上屏节点")
    return copy


EXTRACTORS = {"json": _extract_json, "svg": _extract_svg, "md": _extract_md,
              "text": lambda raw: _extract_md(raw, plain_text=True), "mmd": _extract_mmd}
FORMATS_BY_SUFFIX = {".json": "json", ".svg": "svg", ".md": "md", ".markdown": "md",
                     ".txt": "text", ".mmd": "mmd"}


def analyze_text(raw, *, fmt, unit_prefix="input", terms=(), allow_jargon=()):
    if not raw.strip():
        raise InputParseError("输入为空")
    if fmt not in EXTRACTORS:
        raise InputParseError(f"不支持的格式：{fmt}")
    copy = EXTRACTORS[fmt](raw)
    if not copy.units:
        raise InputParseError("输入没有可读文案")
    allowed = {_norm(word) for word in allow_jargon}
    lower = {word.lower() for word in allowed}
    results = {"checked_pairs": len(copy.pairs), "checked_units": len(copy.units),
               "echo_violations": [], "jargon_violations": []}
    for location, header, detail in copy.pairs:
        overlaps = find_echo_overlaps(header, detail)
        if overlaps:
            results["echo_violations"].append({
                "unit": f"{unit_prefix}:{location}", "header": header, "detail": detail, "overlaps": overlaps,
            })
    for location, value in copy.units:
        results["jargon_violations"].extend(_scan_jargon_in_text(
            f"{unit_prefix}:{location}", value, terms=terms, allow_exact=allowed, allow_lower=lower
        ))
    count = len(results["echo_violations"]) + len(results["jargon_violations"])
    return {"ok": count == 0, "blocker_count": count, **results}


class _Parser(argparse.ArgumentParser):
    def error(self, message):
        self.exit(2, f"[ERROR] 参数错误：{message}\n")


def _check_files(args):
    terms_path = getattr(args, "terms", None)
    terms = []
    if terms_path is not None:
        try:
            terms = read_terms_markdown(pathlib.Path(terms_path).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError) as exc:
            raise InputParseError(f"对照表 {terms_path}：{exc}") from exc

    report = {"checked_files": len(args.inputs), "checked_units": 0, "checked_pairs": 0,
              "echo_violations": [], "jargon_violations": []}
    for filename in args.inputs:
        path = pathlib.Path(filename)
        fmt = getattr(args, "format", "auto")
        if fmt == "auto":
            fmt = FORMATS_BY_SUFFIX.get(path.suffix.lower())
        if fmt is None:
            raise InputParseError(f"{filename} 的扩展名不受支持，请用 --format 指定格式")
        try:
            result = analyze_text(
                path.read_text(encoding="utf-8-sig"), fmt=fmt, unit_prefix=filename,
                terms=terms, allow_jargon=getattr(args, "allow_jargon", ()),
            )
        except (OSError, ValueError, ET.ParseError, RecursionError) as exc:
            raise InputParseError(f"{filename}：{exc}") from exc
        for key in ("checked_units", "checked_pairs"):
            report[key] += result[key]
        for key in ("echo_violations", "jargon_violations"):
            report[key].extend(result[key])
    count = len(report["echo_violations"]) + len(report["jargon_violations"])
    return {"ok": count == 0, "blocker_count": count, **report}


def main(argv=None):
    parser = _Parser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--selftest", action="store_true", help="独立运行内置单元测试")
    parser.add_argument("--format", choices=("auto", *EXTRACTORS), default=argparse.SUPPRESS)
    parser.add_argument("--terms", metavar="对照表.md", default=argparse.SUPPRESS)
    parser.add_argument("--allow-jargon", action="append", metavar="词", default=argparse.SUPPRESS)
    parser.add_argument("inputs", nargs="*", metavar="输入文件")
    args = parser.parse_args(argv)
    if args.selftest:
        if args.inputs or any(hasattr(args, option) for option in ("format", "terms", "allow_jargon")):
            parser.error("--selftest 须独立使用")
        suite = unittest.defaultTestLoader.loadTestsFromTestCase(PrecheckSelfTest)
        return 0 if unittest.TextTestRunner(stream=sys.stderr).run(suite).wasSuccessful() else 1
    if not args.inputs:
        parser.error("至少提供一个输入文件")
    if any(not word.strip() for word in getattr(args, "allow_jargon", ())):
        parser.error("--allow-jargon 须提供非空词条")
    try:
        report = _check_files(args)
    except InputParseError as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 2
    output = json.dumps(report, ensure_ascii=False, indent=2)
    # 文件重定向也使用 UTF-8，同时允许内存测试捕获标准输出。
    if hasattr(sys.stdout, "buffer"):
        sys.stdout.buffer.write((output + "\n").encode("utf-8", errors="backslashreplace"))
    else:
        print(output)
    return 0 if report["ok"] else 1


class PrecheckSelfTest(unittest.TestCase):
    def check(self, raw, fmt="text", **options):
        return analyze_text(raw, fmt=fmt, **options)

    def matches(self, raw, fmt="text", **options):
        return [item["match"] for item in self.check(raw, fmt, **options)["jargon_violations"]]

    def cli(self, args, files=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        files = files or {}

        def memory_path(name):
            def read(encoding):
                if name not in files:
                    raise FileNotFoundError(name)
                return files[name].decode(encoding)

            return SimpleNamespace(suffix=pathlib.PurePath(name).suffix, read_text=read)

        # 仅替换文件读取，保留参数解析、格式识别和报告汇总的真实入口。
        with mock.patch.object(pathlib, "Path", side_effect=memory_path), \
                contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            try:
                rc = main(args)
            except SystemExit as exc:
                rc = exc.code
        return rc, stdout.getvalue(), stderr.getvalue()

    def test_han_preserves_content_words(self):
        self.assertEqual(find_echo_overlaps("过渡与对象和类型", "筛查对象、列出类型，说明过渡条件"),
                         ["对象", "类型", "过渡"])

    def test_han_whole_overlap_and_phrases(self):
        self.assertEqual(find_echo_overlaps("精细沟通", "精细沟通需求与取舍"), ["精细沟通"])
        self.assertEqual(find_echo_overlaps("风险，因为需要", "排查，因为常见"), [])
        self.assertEqual(find_echo_overlaps("研究生", "研究生命周期"), ["研究生"])

    def test_han_does_not_join_separate_runs(self):
        self.assertEqual(find_echo_overlaps("证，据", "证据"), [])
        self.assertEqual(find_echo_overlaps("证的据", "证据"), [])

    def test_english_plural_endings_and_nfkc(self):
        self.assertEqual(find_echo_overlaps("Case Card Ｓｔｕｄｙ Match 2D Class",
                                            "cases cards studies matches 2d classes"),
                         ["2d", "card", "case", "class", "match", "study"])

    def test_english_ordinary_words_and_step_number(self):
        self.assertTrue(self.check("Gate compared with baseline vs. proposed step #100")["ok"])
        self.assertEqual(find_echo_overlaps("123 compare", "123 review"), [])

    def test_all_eight_jargon_rules(self):
        report = self.check("clipPath ＃１Ａ１４２３ rgba(-10, 0, 0, .2) hard shadow V1 WF-T016 issue #90 交付查验")
        self.assertEqual({item["rule"] for item in report["jargon_violations"]},
                         {rule for rule, _ in DEV_JARGON_PATTERNS})
        self.assertEqual(report["blocker_count"], 8)

    def test_css_color_and_ascii_boundaries(self):
        self.assertEqual(self.matches("rgb(var(--tone), 0, 0) hsl(-20, 100%, 50%) previewBox"),
                         ["rgb(var(--tone), 0, 0)", "hsl(-20, 100%, 50%)"])

    def test_short_numeric_hex_colors_require_color_context(self):
        for raw, expected in (
            ("背景色 #1234，正文正常。", [("hex_color", "#1234")]),
            ("颜色 #123、色码 #999", [("hex_color", "#123"), ("hex_color", "#999")]),
            ("color: ＃１２３", [("hex_color", "#123")]),
            ("背景色为 #1234，颜色是 #123，填充色：#123，color is #123",
             [("hex_color", "#1234"), ("hex_color", "#123"), ("hex_color", "#123"), ("hex_color", "#123")]),
            ("前景色设 #123，背景色用 #123，色值改为 #1234，描边色设为：#123，色码取 #123，颜色选 #123",
             [("hex_color", "#123"), ("hex_color", "#123"), ("hex_color", "#1234")] + [("hex_color", "#123")] * 3),
            ("color as #123, colour to #123, hex code = #123, color is set to #123",
             [("hex_color", "#123")] * 4),
            ("颜色建议用 #123，背景色默认是 #123，色值等于 #123", [("hex_color", "#123")] * 3),
            ("Step #100、第 #100、Order #123、颜色 #12345、颜色 #123g", []),
            ("颜色为，#123；背景色是。#123；填充色设为；#123\ncolor is\n#123", []),
            ("issue #100，PR #123", [("internal_issue_pr", "issue #100"), ("internal_issue_pr", "PR #123")]),
        ):
            with self.subTest(raw=raw):
                rc, out, err = self.cli(["caption.txt"], {"caption.txt": raw.encode("utf-8")})
                self.assertEqual((rc, err), (int(bool(expected)), ""))
                self.assertEqual([(v["rule"], v["match"]) for v in json.loads(out)["jargon_violations"]], expected)

    def test_whitelist_matches_exact_terms(self):
        caption = "VIEWBOX stroke-width VS V1"
        self.assertEqual(self.matches(caption, allow_jargon=["viewBox", "vs", "stroke"]), ["stroke-width", "VS", "V1"])
        self.assertTrue(self.check(caption, allow_jargon=["viewBox", "stroke-width", "VS", "v1"])["ok"])

    def test_json_reads_nested_containers_and_slot_aliases(self):
        raw = '{"title":"进展","items":{"cards":[{"top":"证据","description":["证据样本","资料归档"]}]}}'
        report = self.check(raw, "json")
        self.assertEqual((report["checked_units"], report["checked_pairs"]), (4, 1))
        self.assertEqual(report["echo_violations"][0]["overlaps"], ["证据"])

    def test_json_rejects_duplicate_keys_and_constants(self):
        for raw in ('{"title":"甲","title":"乙"}', '{"title":"甲","meta":NaN}'):
            with self.subTest(raw=raw), self.assertRaises(InputParseError):
                self.check(raw, "json")

    def test_json_rejects_invalid_cards_and_slots(self):
        for raw in ('[{}]', '[1]', '[]', '{"text":[]}', '{"text":true}', '{"text":10}',
                    '{"text":null}', '{"text":[null,"正交"]}', '{"text":[" "]}', '{"cards":false}'):
            with self.subTest(raw=raw), self.assertRaises(InputParseError):
                self.check(raw, "json")

    def test_json_fields_never_borrow_gloss(self):
        raw = '{"title":"甲","body":["执行 SK-B1","（读者方案）"]}'
        self.assertEqual(self.matches(raw, "json", terms=[("SK-B1", "读者方案")]), ["SK-B1"])

    def test_svg_keeps_attributes_and_definition_text_out(self):
        raw = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 12 12">'
               '<defs><text aria-label="V1">硬阴影</text></defs><rect fill="#1A1423"/>'
               '<g><text>观察窗口</text><text>按证据落笔</text></g></svg>')
        report = self.check(raw, "svg")
        self.assertTrue(report["ok"])
        self.assertEqual(report["checked_pairs"], 1)

    def test_svg_tspan_assembly_and_accessible_text(self):
        raw = ('<svg aria-label="V1"><title>VS</title><desc>clipPath</desc>'
               '<text>view<title>font-family</title><tspan aria-label="硬阴影">Box</tspan></text></svg>')
        self.assertCountEqual(self.matches(raw, "svg"),
                              ["V1", "VS", "clipPath", "font-family", "viewBox", "硬阴影"])

    def test_svg_overlays_unmarked_text_into_explicit_detail(self):
        raw = ('<svg><g><text data-copy-role="capsule">精细沟通</text>'
               '<text data-copy-role="detail">按时核对</text>'
               '<a><text>精细沟通需求</text></a></g></svg>')
        report = self.check(raw, "svg")
        self.assertEqual(report["echo_violations"][0]["overlaps"], ["精细沟通"])

    def test_svg_completes_one_sided_label_in_same_group(self):
        raw = ('<svg><g><a><g data-copy-role="detail"><text>采取抽样</text></g></a>'
               '<a><text>观察窗口</text></a></g></svg>')
        report = self.check(raw, "svg")
        self.assertTrue(report["ok"])
        self.assertEqual(report["checked_pairs"], 1)

    def test_svg_does_not_pair_across_g_or_root_branches(self):
        for raw in (
            '<svg><g><text data-role="title">观察窗口</text></g><g><text>按证据落笔</text></g></svg>',
            '<svg><a><g data-role="title"><text>观察窗口</text></g></a><a><text>按证据落笔</text></a></svg>',
            '<svg><g><g><text data-role="title">观察窗口</text></g><text>按证据落笔</text></g></svg>',
        ):
            with self.subTest(raw=raw), self.assertRaises(InputParseError):
                self.check(raw, "svg")

    def test_svg_rejects_entities_and_no_visible_text(self):
        for raw in ('<!DOCTYPE svg [<!ENTITY test "文本">]><svg><text>&test;</text></svg>',
                    '<svg/>', '<svg><mask><text>未显示</text></mask></svg>', '<html>正常</html>'):
            with self.subTest(raw=raw), self.assertRaises(InputParseError):
                self.check(raw, "svg")

    def test_md_discards_preamble_comments_and_fences(self):
        raw = '---\ntitle: VS\n---\n<!-- \n\x60\x60\x60\n-->\n   ~~~md\nviewBox\n   ~~~\n可读正文'
        report = self.check(raw, "md")
        self.assertTrue(report["ok"])
        self.assertEqual(report["checked_units"], 1)

    def test_md_comments_and_fences_are_isolated(self):
        for hidden in (
            "\x60\x60\x60html\n<!--\nV1\n\x60\x60\x60\n",
            "~~~html\n-->\n<!--\nV1\n~~~~\n",
            "<!-- \x60\x60\x60html V1 -->\n",
            "<!--\n\x60\x60\x60html\nV1\n-->\n",
            "<!-- \x60V1\n~~~html\n    <img alt=V1>\n-->\n",
            "<!--\n\x60\x60V1\n-->\n\x60\x60示例\n",
        ):
            with self.subTest(hidden=hidden):
                prefix = f"---\n标题: V1\n---\n正文\n{hidden}"
                raw = prefix + "<img alt=viewBox>\n"
                visible = _strip_md_preamble_and_fences(raw)
                self.assertEqual(visible.count("\n"), raw.count("\n"))
                for text, code in ((raw, 1), (prefix + "<img alt=说明>\n", 0)):
                    rc, out, err = self.cli(["card.md"], {"card.md": text.encode("utf-8")})
                    self.assertEqual((rc, err), (code, ""))
                    self.assertEqual([v["match"] for v in json.loads(out)["jargon_violations"]],
                                     ["viewBox"] if code else [])

    def test_md_multiline_inline_code_protects_literal_comment_openers(self):
        for prefix in (
            "\x60字面示例\n<!--\x60\n\n",
            "示例 \x60字面示例\n<!--\x60\n\n",
            "\x60\x60字面示例\n<!-- \x60\n    \x60\x60\n\n",
        ):
            for alt, expected in (("viewBox", 1), ("说明", 0)):
                with self.subTest(prefix=prefix, alt=alt):
                    raw = prefix + f'<img src="hero.svg" alt="{alt}">\n'
                    self.assertEqual(_strip_md_preamble_and_fences(raw), raw)
                    rc, out, err = self.cli(["card.md"], {"card.md": raw.encode("utf-8")})
                    self.assertEqual((rc, err), (expected, ""))
                    violations = json.loads(out)["jargon_violations"]
                    self.assertEqual([v["match"] for v in violations], ["viewBox"] if expected else [])
                    if expected:
                        self.assertTrue(violations[0]["unit"].endswith(f"第 {len(prefix.splitlines()) + 1} 行"))
        raw = '示例 \x60\n<!--\x60 <!-- <img alt=clipPath>\n-->\n\n<img alt=viewBox>'
        self.assertEqual(self.matches(raw, "md"), ["viewBox"])

    def test_md_inline_code_cannot_open_across_blank_lines(self):
        raw = '示例 \x60\n\n<!-- <img alt=clipPath> \x60\n-->\n\n<img alt=viewBox>'
        self.assertEqual(_strip_md_preamble_and_fences(raw), '示例 \x60\n\n\n\n\n<img alt=viewBox>')
        self.assertEqual(self.matches(raw, "md"), ["viewBox"])

    def test_md_explicit_fields_protect_multiline_inline_code(self):
        for prefix in (
            "标题：角色视角\n正文：字面示例 \x60\n<!--\x60\n\n",
            "标题：角色视角\n正文：字面示例\n    \x60\n    <!--\x60\n\n",
            "- 标题：字面示例 \x60\n  <!--\x60\n正文：正常说明\n\n",
        ):
            with self.subTest(prefix=prefix):
                raw = prefix + "<img alt=viewBox>\n"
                self.assertEqual(_strip_md_preamble_and_fences(raw), raw)
                rc, out, err = self.cli(["card.md"], {"card.md": raw.encode("utf-8")})
                self.assertEqual((rc, err), (1, ""))
                report = json.loads(out)
                self.assertEqual((report["checked_pairs"], report["blocker_count"]), (1, 1))
                violation, = report["jargon_violations"]
                self.assertEqual(violation["match"], "viewBox")
                self.assertTrue(violation["unit"].endswith(f"第 {len(prefix.splitlines()) + 1} 行"))

    def test_md_multiline_code_keeps_indented_table_like_lines(self):
        for body in (
            "标题：角色视角\n正文：字面示例 \x60\n    示例 | 解释\n    --- | ---\n    <!--\x60",
            "说明 \x60\n  | 示例 | 解释 |\n  | --- | --- |\n  <!--\x60",
            "字面 | 示例 \x60\n  --- | ---\n  <!--\x60",
        ):
            for name in ("card.md", "card.txt"):
                for alt, expected in (("viewBox", 1), ("图示说明", 0)):
                    with self.subTest(body=body, name=name, alt=alt):
                        raw = f"{body}\n\n<img alt={alt}>"
                        rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                        self.assertEqual((rc, err), (expected, ""))
                        report = json.loads(out)
                        matches = [item["match"] for item in report["jargon_violations"]]
                        self.assertEqual(matches, [alt] if expected else [])

    def test_md_explicit_code_spans_respect_block_boundaries(self):
        for prefix in (
            "# 字面示例 \x60\n",
            "正文：字面示例 \x60\n\n",
            "正文：字面示例 \x60\n## 新标题\n",
            "正文：字面示例 \x60\n标题：新字段\n",
            "正文：字面示例 \x60\n---\n",
            "正文：字面示例 \x60\n~~~html\n~~~\n",
        ):
            with self.subTest(prefix=prefix):
                raw = prefix + "<!-- <img alt=clipPath> \x60\n-->\n\n<img alt=viewBox>"
                self.assertNotIn("clipPath", _strip_md_preamble_and_fences(raw))
                self.assertEqual(self.matches(raw, "md"), ["viewBox"])

    def test_md_multiline_code_keeps_indented_detail_like_lines_in_the_same_unit(self):
        for prefix, pair_count in (
            ("标题：角色视角\n正文：示例 \x60\n", 1),
            ("标题：角色视角\n正文：结构图\n  示例 \x60\n", 1),
            ("图示\n\n示例 \x60\n", 0),
        ):
            for name in ("card.md", "card.txt"):
                with self.subTest(prefix=prefix, name=name):
                    raw = prefix + "  正文：viewBox\x60"
                    rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                    self.assertEqual((rc, err), (1, ""))
                    report = json.loads(out)
                    self.assertEqual((report["checked_pairs"], report["checked_units"]), (pair_count, 2))
                    violation, = report["jargon_violations"]
                    self.assertEqual(violation["match"], "viewBox")
                    self.assertIn("正文:viewBox", violation["excerpt"])

    def test_md_multiline_code_stops_at_explicit_titles(self):
        for title in ("标题：", "- 标题：", "  - 标题："):
            for name in ("card.md", "card.txt"):
                with self.subTest(title=title, name=name):
                    raw = f"标题：角色视角\n正文：字面反引号 \x60\n{title}精细沟通\n正文：精细沟通需求与取舍 \x60"
                    rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                    self.assertEqual((rc, err), (1, ""))
                    report = json.loads(out)
                    self.assertEqual(report["checked_pairs"], 2)
                    self.assertEqual([v["overlaps"] for v in report["echo_violations"]], [["精细沟通"]])

    def test_md_multiline_code_stops_at_empty_titles(self):
        for title in ("标题：", "- 标题：", "  - 标题："):
            for name in ("card.md", "card.txt"):
                with self.subTest(title=title, name=name):
                    raw = f"标题：精细沟通\n正文：字面反引号 \x60\n{title}\n正文：精细沟通需求与取舍 \x60"
                    rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                    self.assertEqual((rc, err), (0, ""))
                    report = json.loads(out)
                    self.assertEqual((report["checked_pairs"], report["checked_units"]), (1, 3))
                    self.assertEqual(report["echo_violations"], [])

    def test_md_multiline_code_stops_at_unindented_explicit_detail(self):
        for name in ("card.md", "card.txt"):
            with self.subTest(name=name):
                raw = "标题：精细沟通 \x60\n正文：精细沟通需求 \x60"
                rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                self.assertEqual((rc, err), (1, ""))
                report = json.loads(out)
                self.assertEqual(report["checked_pairs"], 1)
                violation, = report["echo_violations"]
                self.assertEqual(violation["overlaps"], ["精细沟通"])

    def test_md_explicit_field_keeps_literal_tag_in_multiline_code(self):
        prefix = "标题：角色视角\n"
        suffix = "\n\n<img alt=说明>"
        for body in (
            "正文：字面示例 \x60\n  <!-- <viewBox>\x60",
            "字面示例 \x60\n  <!-- <viewBox>\x60",
            "正文：字面示例 \x60<!-- <viewBox>\x60",
        ):
            with self.subTest(body=body):
                self.assertEqual(self.matches(prefix + body + suffix, "md"), ["viewBox"])
        raw = prefix + "正文：字面示例 \x60\n\n  <viewBox>\x60" + suffix
        self.assertTrue(self.check(raw, "md")["ok"])

    def test_md_multiline_html_preserves_quoted_comment_openers(self):
        for attribute in ('  title="示例 <!--"', "    title='示例 <!-- >\n    字面内容'"):
            with self.subTest(attribute=attribute):
                first_image = f"<img\n{attribute}\n  alt=viewBox>"
                raw = f"图示说明\n\n{first_image}\n\n<img alt=clipPath>"
                self.assertEqual(_strip_md_preamble_and_fences(raw), raw)
                rc, out, err = self.cli(["card.md"], {"card.md": raw.encode("utf-8")})
                self.assertEqual((rc, err), (1, ""))
                report = json.loads(out)
                self.assertEqual(report["blocker_count"], 2)
                first, second = report["jargon_violations"]
                self.assertEqual([first["match"], second["match"]], ["viewBox", "clipPath"])
                self.assertTrue(first["unit"].endswith("第 3 行"))
                self.assertTrue(second["unit"].endswith(f"第 {len(raw.splitlines())} 行"))

    def test_md_explicit_field_keeps_real_multiline_image_alt(self):
        prefix = "标题：角色视角\n正文：结构图\n"
        for image in ('  <img\n    title="示例 <!--"\n    alt="<viewBox>">',
                      '  <img title="示例 <!--" alt="<viewBox>">'):
            with self.subTest(image=image):
                self.assertEqual(self.matches(prefix + image, "md"), ["viewBox"])

    def test_md_explicit_field_ignores_multiline_image_title(self):
        prefix = "标题：角色视角\n正文：结构图\n"
        for image in ('  <img\n    title="示例 <!-- viewBox"\n    alt="图示说明">',
                      '  <img title="示例 <!-- viewBox" alt="图示说明">'):
            with self.subTest(image=image):
                report = self.check(prefix + image, "md")
                self.assertTrue(report["ok"])
                self.assertEqual(report["checked_pairs"], 1)

    def test_md_multiline_image_with_table_like_title(self):
        for prefix, pairs in (("标题：角色视角\n正文：结构图 ", 1), ("结构图 ", 0), ("## 角色视角 ", 1)):
            for name in ("card.md", "card.txt"):
                for title, alt, expected in (("处理案例", "<viewBox>", 1), ("viewBox", "图示说明", 0)):
                    with self.subTest(prefix=prefix, name=name, title=title, alt=alt):
                        raw = prefix + f'<img title="示例 | 说明\n  --- | ---\n  正文：{title}" alt="{alt}">'
                        if prefix.startswith("#"):
                            raw += "\n正文：补充细节"
                        rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                        self.assertEqual((rc, err), (expected, ""))
                        report = json.loads(out)
                        self.assertEqual((report["checked_pairs"], report["blocker_count"]), (pairs, expected))
                        matches = [item["match"] for item in report["jargon_violations"]]
                        self.assertEqual(matches, ["viewBox"] if expected else [])

    def test_md_field_like_image_title_preserves_real_alt(self):
        for prefix in ("标题：角色视角\n正文：结构图\n  ", "标题：角色视角\n正文：结构图 "):
            for label in ("正文", "标题", "备注"):
                with self.subTest(prefix=prefix, label=label):
                    raw = prefix + f'<img\n    title="示例\n    {label}：处理案例"\n    alt="<viewBox>">'
                    rc, out, err = self.cli(["card.md"], {"card.md": raw.encode("utf-8")})
                    self.assertEqual((rc, err), (1, ""))
                    report = json.loads(out)
                    self.assertEqual((report["checked_pairs"], report["blocker_count"]), (1, 1))
                    violation, = report["jargon_violations"]
                    self.assertEqual(violation["match"], "viewBox")
                    self.assertTrue(violation["unit"].endswith("第 2 行"))

    def test_md_field_like_image_title_stays_out_of_visible_copy(self):
        for label in ("正文", "标题", "备注"):
            with self.subTest(label=label):
                raw = ("标题：角色视角\n正文：结构图\n  <img\n"
                       f'    title="示例\n    {label}：viewBox"\n    alt="图示说明">')
                rc, out, err = self.cli(["card.md"], {"card.md": raw.encode("utf-8")})
                self.assertEqual((rc, err), (0, ""))
                report = json.loads(out)
                self.assertEqual((report["checked_pairs"], report["blocker_count"]), (1, 0))

    def test_md_paragraph_keeps_multiline_image_attributes_together(self):
        for title, alt, expected in (("viewBox", "正常说明", 0), ("处理案例", "<viewBox>", 1)):
            with self.subTest(title=title, alt=alt):
                raw = f'图示\n\n<img\n  title="示例\n  正文：{title}"\n  alt="{alt}">'
                rc, out, err = self.cli(["card.md"], {"card.md": raw.encode("utf-8")})
                self.assertEqual((rc, err), (expected, ""))
                report = json.loads(out)
                self.assertEqual((report["checked_units"], report["blocker_count"]), (2, expected))
                self.assertEqual([v["match"] for v in report["jargon_violations"]],
                                 ["viewBox"] if expected else [])

    def test_md_inline_continuation_keeps_block_markers_as_literals(self):
        for inline in (
            '<img title="示例\n甲 | 乙\n|---|\n# viewBox\n---\n~~~\n" alt="<clipPath>">',
            '甲 | 乙 \x60\n| --- | 示例 |\n  正文：<clipPath>\x60',
        ):
            with self.subTest(inline=inline):
                raw = f'图示 {inline}\n    <img alt="viewBox">\n## 实际标题\n正文：说明'
                report = self.check(raw, "md")
                self.assertEqual(report["checked_pairs"], 1)
                self.assertEqual([v["match"] for v in report["jargon_violations"]], ["clipPath", "viewBox"])

    def test_md_unclosed_multiline_html_leaves_following_copy_visible(self):
        for raw, visible in (
            ("<abc\n正文 viewBox\n<img alt=clipPath>", "<abc\n正文 viewBox\n<img alt=clipPath>"),
            ("<abc\nviewBox\n \t\n>\n<img alt=clipPath>", "<abc\nviewBox\n \t\n>\n<img alt=clipPath>"),
            ("<abc\n~~~text\nV1 >\n~~~\nviewBox\n<img alt=clipPath>",
             "<abc\n\n\n\nviewBox\n<img alt=clipPath>"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(_strip_md_preamble_and_fences(raw), visible)
                self.assertEqual(self.matches(raw, "md"), ["viewBox", "clipPath"])

    def test_md_real_comments_still_strip_multiline_html(self):
        raw = ('图示说明\n<!--\n<img\n  title="示例 <!--"\n  alt=viewBox>\n-->\n'
               '<img\n  alt=clipPath><!-- <img alt=V1> -->\n正文')
        visible = '图示说明\n\n\n\n\n\n<img\n  alt=clipPath>\n正文'
        self.assertEqual(_strip_md_preamble_and_fences(raw), visible)
        self.assertEqual(self.matches(raw, "md"), ["clipPath"])

    def test_md_indented_code_protects_literal_comment_openers(self):
        self.assertEqual(self.matches('    <!--\n\n<img src="hero.svg" alt="viewBox">', "md"), ["viewBox"])
        for prefix in ("", "图示说明\n\n", "# 图示说明\n"):
            for indent in ("    ", "\t"):
                with self.subTest(prefix=prefix, indent=indent):
                    raw = prefix + f"{indent}<!--\n{indent}<img alt=clipPath>\n\n<img alt=viewBox>"
                    self.assertEqual(_strip_md_preamble_and_fences(raw), prefix + "\n\n\n<img alt=viewBox>")
                    rc, out, err = self.cli(["card.md"], {"card.md": raw.encode("utf-8")})
                    self.assertEqual((rc, err), (1, ""))
                    self.assertEqual([v["match"] for v in json.loads(out)["jargon_violations"]], ["viewBox"])
        raw = '图示说明\n    <!-- <img alt=clipPath>\n-->\n\n<img alt=viewBox>'
        self.assertEqual(self.matches(raw, "md"), ["viewBox"])

    def test_md_literal_comment_markers_remain_visible(self):
        for line in ('\x60<!-- viewBox\x60', '\\<!-- viewBox', '<img alt="<!-- viewBox">'):
            with self.subTest(line=line):
                self.assertEqual(self.matches(f'{line}\n<img alt=clipPath>', "md"), ["viewBox", "clipPath"])

    def test_md_inline_code_and_single_entity_decode(self):
        raw = '\x60<viewBox>\x60，view&#66;ox，<img alt="&lt;viewBox&gt;"> <img alt="&amp;#118;iewBox">'
        self.assertEqual(self.matches(raw, "md"), ["viewBox"] * 3)

    def test_md_alt_uses_real_attribute_with_all_quote_forms(self):
        raw = """<img title="literal alt='硬阴影'" alt=viewBox>
<img alt='clipPath' data-alt="V1">
<img data-alt="V1" alt="显示 VS">
<span style="fill:#abc">正常</span>"""
        self.assertEqual(self.matches(raw, "md"), ["viewBox", "clipPath", "VS"])

    def test_md_real_tags_vs_escaped_and_inline_examples(self):
        raw = ('\\<img alt="硬阴影">\n\n'
               '\x60<img\nalt="viewBox">\x60\n\n'
               '<img alt="标签内有 \x60VS\x60 标记">')
        self.assertEqual(self.matches(raw, "md"), ["硬阴影", "viewBox", "VS"])

    def test_md_indent_code_and_paragraph_continuation(self):
        raw = ' \t<img alt="V1">\n\n可读正文\n    <img alt="viewBox">\n'
        self.assertEqual(self.matches(raw, "md"), ["viewBox"])

    def test_md_blank_title_splits_cards(self):
        raw = '- 标题：精细沟通\n- 标题：\n\n- 细节：精细沟通需求'
        self.assertEqual(self.check(raw, "md")["echo_violations"], [])

    def test_md_indented_lines_are_part_of_explicit_card(self):
        for boundary in ("\n", "\n\n"):
            with self.subTest(boundary=boundary):
                raw = f"- 标题：精细沟通\n\n- 细节：处理案例{boundary}    精细沟通细节"
                self.assertEqual(self.check(raw, "md")["echo_violations"][0]["overlaps"], ["精细沟通"])

    def test_md_heading_owns_only_its_section(self):
        raw = '# 精细沟通\n处理案例\n\n## 进度\n精细沟通需求'
        report = self.check(raw, "md")
        self.assertEqual(report["checked_pairs"], 2)
        self.assertTrue(report["ok"])

    def test_md_heading_cleans_multiline_image_before_pairing(self):
        for level in range(1, 5):
            for name in ("card.md", "card.txt"):
                for title, alt, expected in (("处理案例", "<viewBox>", 1), ("viewBox", "图示说明", 0)):
                    with self.subTest(level=level, name=name, title=title, alt=alt):
                        raw = (f'{"#" * level} 角色视角 <img title="示例\n备注：{title}" alt="{alt}">'
                               "\n正文：结构图")
                        rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                        self.assertEqual((rc, err), (expected, ""))
                        report = json.loads(out)
                        self.assertEqual((report["checked_units"], report["checked_pairs"]), (2, 1))
                        if expected:
                            violation, = report["jargon_violations"]
                            self.assertEqual(violation["match"], "viewBox")
                            self.assertTrue(violation["unit"].endswith("第 1 行"))

    def test_md_heading_tags_stop_at_block_boundaries(self):
        for boundary in ("\n", "## 下一标题\n", "---\n", "~~~\nV1\n~~~\n"):
            for name in ("card.md", "card.txt"):
                with self.subTest(boundary=boundary, name=name):
                    raw = f'## 角色视角 <img title="示例\n{boundary}viewBox" alt="图示说明">'
                    rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                    self.assertEqual((rc, err), (1, ""))
                    violation, = json.loads(out)["jargon_violations"]
                    self.assertEqual(violation["match"], "viewBox")

    def test_md_heading_pairs_with_labeled_details(self):
        for label in ("正文", "细节", "描述", "要点", "Body"):
            with self.subTest(label=label):
                raw = f"# 精细沟通\n{label}：处理案例\n\n- 细节：精细沟通需求与取舍"
                report = self.check(raw, "md")
                self.assertEqual(report["checked_pairs"], 1)
                self.assertEqual(report["echo_violations"][0]["overlaps"], ["精细沟通"])
                self.assertEqual(report["echo_violations"][0]["detail"], "处理案例\n精细沟通需求与取舍")

    def test_md_labeled_details_respect_card_boundaries(self):
        for boundary in ("## ", "---", "标题：", "## 样本分类", "标题：样本分类"):
            with self.subTest(boundary=boundary):
                raw = (f"# 精细沟通\n细节：处理案例\n{boundary}\n正文：精细沟通需求\n"
                       "标题：资料归档\n细节：复核条目\n标题：进度评估\n细节：资料归档时间")
                report = self.check(raw, "md")
                self.assertEqual(report["checked_pairs"], 4 if "样本分类" in boundary else 3)
                self.assertTrue(report["ok"])
        for label in ("正文", "细节"):
            with self.subTest(label=label):
                raw = f"# 精细沟通\n处理案例\n{label}：精细沟通需求与取舍"
                rc, out, err = self.cli(["card.md"], {"card.md": raw.encode("utf-8")})
                self.assertEqual((rc, err), (1, ""))
                report = json.loads(out)
                self.assertEqual(report["checked_pairs"], 1)
                self.assertFalse(report["ok"])
                self.assertEqual(report["echo_violations"][0]["overlaps"], ["精细沟通"])
                self.assertEqual(report["echo_violations"][0]["detail"], "处理案例\n精细沟通需求与取舍")
        report = self.check("标题：A\n细节：B\n\n标题：C\n细节：D", "md")
        self.assertEqual(report["checked_pairs"], 2)
        self.assertTrue(report["ok"])

    def test_md_table_scans_headers_rows_and_echo(self):
        raw = '|标题|正文|viewBox|\n|---|:---|---:|\n|信息密度|控制信息密度|V1|'
        report = self.check(raw, "md")
        self.assertEqual(report["blocker_count"], 3)
        self.assertEqual(report["echo_violations"][0]["overlaps"], ["信息密度"])

    def test_md_table_lines_isolate_backticks(self):
        table = ("| 标题 | 正文 |\n| --- | --- |\n| 审阅流程 | 单个反引号 \x60 |\n"
                 "| 精细沟通 | 精细沟通 \x60 |")
        for prefix in ("", "正文：字面反引号 \x60\n"):
            for name in ("card.md", "card.txt"):
                with self.subTest(prefix=prefix, name=name):
                    raw = prefix + table
                    rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                    self.assertEqual((rc, err), (1, ""))
                    report = json.loads(out)
                    self.assertEqual(report["checked_pairs"], 2)
                    self.assertEqual([v["overlaps"] for v in report["echo_violations"]], [["精细沟通"]])

    def test_md_table_header_backtick_stays_on_header_line(self):
        for header, separator in (("| 标题 | 正文 |", "| --- | --- |"), ("标题 | 正文", "--- | ---")):
            for comment in ("", " <!-- 说明 viewBox -->"):
                for name in ("card.md", "card.txt"):
                    for header_tick, row_tick in ((" \x60", " \x60"), ("", " \x60"), (" \x60", "")):
                        with self.subTest(name=name, header=header, comment=comment,
                                          header_tick=header_tick, row_tick=row_tick):
                            title = header.replace("正文", "正文" + header_tick)
                            raw = (f"{title}\n{separator}{comment}\n"
                                   f"| 精细沟通 | 精细沟通需求与取舍{row_tick} |")
                            rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                            self.assertEqual((rc, err), (1, ""))
                            report = json.loads(out)
                            self.assertEqual((report["checked_pairs"], report["blocker_count"]), (1, 1))
                            self.assertEqual([v["overlaps"] for v in report["echo_violations"]], [["精细沟通"]])

    def test_md_field_backtick_stops_before_shallow_pipe_table(self):
        table = ("| 标题 | 正文 |\n| --- | --- |\n| 审阅流程 | 单个反引号 \x60 |\n"
                 "| 精细沟通 | 精细沟通 \x60 |")
        for name in ("card.md", "card.txt"):
            for indent in range(4):
                for ending in ("\n", " \x60\n", " \x60\n\n"):
                    with self.subTest(name=name, indent=indent, ending=ending):
                        raw = "标题：角色视角\n正文：结构说明" + ending
                        raw += "\n".join(" " * indent + line for line in table.splitlines())
                        rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                        self.assertEqual((rc, err), (1, ""))
                        report = json.loads(out)
                        self.assertEqual((report["checked_pairs"], report["blocker_count"]), (3, 1))
                        self.assertEqual([v["overlaps"] for v in report["echo_violations"]], [["精细沟通"]])

    def test_md_table_separator_accepts_trailing_comments(self):
        for header, separator in (("| 标题 | 正文 |", "| --- | --- |"), ("标题 | 正文", "--- | ---")):
            for name in ("card.md", "card.txt"):
                for detail, expected in (("精细沟通", 1), ("处理案例", 0)):
                    with self.subTest(header=header, name=name, detail=detail):
                        raw = (f"正文：字面反引号 \x60\n{header}\n{separator} <!-- 说明 viewBox -->\n"
                               f"| 审阅流程 | 单个反引号 \x60 |\n| 精细沟通 | {detail} \x60 |")
                        rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                        self.assertEqual((rc, err), (expected, ""))
                        report = json.loads(out)
                        self.assertEqual(report["checked_pairs"], 2)
                        self.assertEqual(report["jargon_violations"], [])
                        overlaps = [item["overlaps"] for item in report["echo_violations"]]
                        self.assertEqual(overlaps, [["精细沟通"]] if expected else [])

    def test_md_table_lines_isolate_html_tags(self):
        table = '| 标题 | 正文 |\n| --- | --- |\n| 审阅流程 | <img title="示例 |\n'
        for name in ("card.md", "card.txt"):
            with self.subTest(name=name):
                raw = table + '| 精细沟通 | 精细沟通需求" alt="说明"> |'
                rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                self.assertEqual((rc, err), (1, ""))
                report = json.loads(out)
                self.assertEqual(report["checked_pairs"], 2)
                self.assertEqual([v["overlaps"] for v in report["echo_violations"]], [["精细沟通"]])

    def test_md_table_rejects_separator_width_and_empty_columns(self):
        for separator in ("|---|", "|---|---|---|", "||---|---||", "|---||"):
            with self.subTest(separator=separator), self.assertRaises(InputParseError):
                self.check(f"|标题|正文|\n{separator}\n|甲|乙|", "md")

    def test_terms_table_enforces_visible_header_and_separator(self):
        valid = "| 内部代号 | 读者用语 |\n|---|---|\n| PROTO | 流程方案 |"
        self.assertEqual(read_terms_markdown(valid), [("PROTO", "流程方案")])
        for raw in (f"~~~\n{valid}\n~~~", f"<!--{valid}-->", valid.replace("|---|---|", "||---|---||"),
                    valid.replace("|---|---|", "|---|"), valid.replace("|---|---|", "|---|---|---|")):
            with self.subTest(raw=raw), self.assertRaises(InputParseError):
                read_terms_markdown(raw)

    def test_terms_scans_each_occurrence_and_extends_builtin_rules(self):
        terms = [("Q-PLATE", "读者用语"), ("SK-B1", "方案")]
        raw = 'Q-PLATE（又名读者用语），裸写 Q-PLATE。SK-B1（方案），SK-B1。'
        self.assertEqual(self.matches(raw, terms=terms), ["Q-PLATE", "SK-B1"])

    def test_terms_enforces_spaces_parentheses_and_prefix_length(self):
        terms = [("SK-B1", "读者用语")]
        self.assertTrue(self.check("SK-B1    （123456789012读者用语）", terms=terms)["ok"])
        for ending in ("     （读者用语）", "\n（读者用语）", "（读者用语",
                       "（1234567890123读者用语）", "（读者用）"):
            with self.subTest(ending=ending):
                self.assertEqual(self.matches(f"SK-B1{ending}", terms=terms), ["SK-B1"])

    def test_terms_preserves_markdown_table_alt_and_entity_boundaries(self):
        terms = [("SK-B1", "读者用语")]
        for raw in ('| 标题 | 正文 |\n|---|---|\n| SK-B1 | （读者用语） |',
                    '<img alt=SK-B1>（读者用语）', 'SK-B1&#10;（读者用语）',
                    '| 标题 | 正文 |\n|---|---|\n| 方案 | SK-B1     （读者用语） |'):
            with self.subTest(raw=raw):
                self.assertEqual(self.matches(raw, "md", terms=terms), ["SK-B1"])

    def test_text_keeps_indented_copy(self):
        for raw, expected in (
            ("    viewBox\n\n正文正常", ["viewBox"]),
            ("\tview&#66;ox\n\n正文正常", ["viewBox"]),
            ('    <img alt=viewBox>\n\n正文正常', ["viewBox"]),
            ('    <!--\n<img alt=viewBox>\n-->\n正文正常', []),
        ):
            with self.subTest(raw=raw):
                files = {name: raw.encode("utf-8") for name in ("copy.txt", "copy.md")}
                rc, out, err = self.cli(["copy.txt"], files)
                self.assertEqual((rc, err), (int(bool(expected)), ""))
                self.assertEqual([v["match"] for v in json.loads(out)["jargon_violations"]], expected)
                self.assertEqual(self.cli(["copy.md"], files)[0], int(not expected))
        report = self.check("标题：精细沟通\n细节：处理案例\n    精细沟通需求")
        self.assertEqual(report["echo_violations"][0]["overlaps"], ["精细沟通"])

    def test_text_shares_markdown_card_table_and_inline_rules(self):
        for raw, expected, pairs, jargon in (
            ("# 精细沟通\n精细沟通需求", 1, 1, []),
            ("# 精细沟通\n- 正文：精细沟通需求", 1, 1, []),
            ("- 标题：精细沟通\n- 正文：精细沟通需求", 1, 1, []),
            ("|标题|正文|\n|---|---|\n|精细沟通|精细沟通需求|", 1, 1, []),
            ("|标题|正文|\n||---|---||\n|精细沟通|精细沟通需求|", 2, None, []),
            ("view&#66;ox", 1, 0, ["viewBox"]),
            ('<img alt="view&#66;ox">', 1, 0, ["viewBox"]),
            ("---\n标题: V1\n---\n~~~html\n<!-- clipPath -->\n~~~\n正文正常", 0, 0, []),
        ):
            for name in ("copy.txt", "copy.md", "copy.markdown"):
                with self.subTest(raw=raw, name=name):
                    rc, out, err = self.cli([name], {name: raw.encode("utf-8")})
                    self.assertEqual(rc, expected)
                    if expected == 2:
                        self.assertEqual(out, "")
                        self.assertTrue(err.startswith("[ERROR]"))
                    else:
                        self.assertEqual(err, "")
                        report = json.loads(out)
                        self.assertEqual(report["checked_pairs"], pairs)
                        self.assertEqual([v["overlaps"] for v in report["echo_violations"]], [["精细沟通"]] * pairs)
                        self.assertEqual([v["match"] for v in report["jargon_violations"]], jargon)

    def test_mmd_mixed_shapes_edges_and_style_isolation(self):
        raw = ('flowchart LR; A[正常] -- stroke-width --> B(viewBox) -->|硬阴影| C{VS}\n'
               '  %% V1\n  classDef dark fill:#1A1423')
        self.assertEqual(self.matches(raw, "mmd"), ["stroke-width", "viewBox", "硬阴影", "VS"])

    def test_mmd_multiline_labels_check_echo_and_terms_per_line(self):
        raw = 'graph TD; A["精细沟通 SK-B1\n精细沟通条件（读者用语）"]'
        report = self.check(raw, "mmd", terms=[("SK-B1", "读者用语")])
        self.assertEqual(report["blocker_count"], 2)
        self.assertEqual(report["echo_violations"][0]["overlaps"], ["精细沟通"])

    def test_mmd_block_spans_and_quoted_blocks(self):
        raw = 'block-beta\ncolumns 3\nV1:2 "读者描述"\nblock:more:3\ncolumns 2\nspace X[补充]\nend'
        report = self.check(raw, "mmd")
        self.assertEqual([item["match"] for item in report["jargon_violations"]], ["V1"])
        self.assertEqual(report["checked_units"], 3)

    def test_mmd_requires_balanced_blocks_and_subgraphs(self):
        for declaration, opener, nested in (
            ("block-beta", "block", "block:inner"), ("block-beta", "block:panel", "block:inner"),
            ("flowchart LR", "subgraph panel[概览]", "subgraph inner[观察窗口]"),
            ("graph TB", "subgraph 观察窗口", 'subgraph "操作流程"'),
        ):
            for body, expected in (
                (f"{opener}\nA[读者描述]\nend", 0),
                (f"{opener}\n{nested}\nA[viewBox]\nend\nend", 1),
                (f"{opener}\nA[读者描述]", 2),
                (f"{opener}\n{nested}\nA[读者描述]\nend", 2),
                ("A[读者描述]\nend", 2),
                (f"{opener}\nA[读者描述]\nend\nend", 2),
                (f"{opener}\nA[读者描述]\n{declaration}\nB[说明]\nend", 2),
            ):
                with self.subTest(declaration=declaration, body=body):
                    raw = f"{declaration}\n{body}".encode("utf-8")
                    rc, out, err = self.cli(["card.mmd"], {"card.mmd": raw})
                    self.assertEqual(rc, expected)
                    if expected == 2:
                        self.assertEqual(out, "")
                        self.assertTrue(err.startswith("[ERROR]"))
                    else:
                        self.assertEqual(err, "")
                        self.assertEqual(json.loads(out)["blocker_count"], expected)

    def test_mmd_rejects_missing_edge_endpoints_and_stray_tokens(self):
        for statement in ('A -->', '--> B', 'A --> !!!', 'A |孤立|', 'A -->|标签|', 'A[未闭合',
                          'A["未闭合]', 'A B', '"起点" --> B', 'A --> "终点"', '"孤立"'):
            with self.subTest(statement=statement), self.assertRaises(InputParseError):
                self.check(f"flowchart LR; {statement}", "mmd")

    def test_mmd_rejects_layout_without_nodes(self):
        with self.assertRaises(InputParseError):
            self.check("block-beta\ncolumns 2\nspace:2\n%% 没有文字\n", "mmd")

    def test_cli_selftest_must_be_standalone_and_options_are_strict(self):
        for args in ([], ["--wat"], ["--format", "bad", "n"], ["--selftest", "--format", "auto"],
                     ["--selftest", "--terms="], ["--selftest", "--allow-jargon=VS"], ["--selftest", "x"]):
            with self.subTest(args=args):
                rc, out, err = self.cli(args)
                self.assertEqual((rc, out), (2, ""))
                self.assertTrue(err.startswith("[ERROR]"))

    def test_cli_positive_and_negative_aggregate_stdout(self):
        files = {"a.txt": "可读正文".encode("utf-8"), "b.md": b"viewBox"}
        rc, out, err = self.cli(["a.txt"], files)
        self.assertEqual((rc, err), (0, ""))
        self.assertIs(json.loads(out)["ok"], True)
        rc, out, err = self.cli(["a.txt", "b.md"], files)
        self.assertEqual((rc, err), (1, ""))
        report = json.loads(out)
        self.assertIs(report["ok"], False)
        self.assertEqual((report["checked_files"], report["blocker_count"]), (2, 1))

    def test_cli_parse_error_beats_prior_blocker_and_suppresses_json(self):
        files = {"valid.txt": b"V1", "empty.svg": b"<svg/>", "invalid.txt": b"\xff", "blank.txt": b" \t"}
        for args in (["valid.txt", "empty.svg"], ["invalid.txt"], ["blank.txt"],
                     ["--terms", "missing.md", "valid.txt"]):
            with self.subTest(args=args):
                rc, out, err = self.cli(args, files)
                self.assertEqual((rc, out), (2, ""))
                self.assertTrue(err.startswith("[ERROR]"))


if __name__ == "__main__":
    sys.exit(main())
