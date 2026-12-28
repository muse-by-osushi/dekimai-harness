"""正規化: 壊れかけの JSON を、パースできる形に直す。

普通の返事は文章のままなので、修復をかけるのは MEMO / TOOL の行の JSON だけ。

暫定版の「全角引用符を半角へ」を引き継ぎ、前後の余計な文やコードの囲み、
最後の余計なカンマも外す。``json-repair`` が入っていれば最後にそれも通す。

直した内容はすべて ``RepairResult.applied`` に残し、記録する。
どの修復がよく働いているかを後で数えて、モデルを替えたときに外す判断に使う。
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

_FULLWIDTH_QUOTES = {
    "\u201c": '"',  # “
    "\u201d": '"',  # ”
    "\uff02": '"',  # ＂
    "\u2018": "'",  # ‘
    "\u2019": "'",  # ’
}


def fullwidth_quotes(text: str) -> str:
    """JSON の構造に使われた全角引用符を半角にする。

    TODO: 文字列の中身として使われた全角引用符まで直してしまう。
    中身の「」は対象外なので実害は小さいはずだが、評価セットで確かめる。
    """
    for src, dst in _FULLWIDTH_QUOTES.items():
        text = text.replace(src, dst)
    return text


_FENCE_RE = re.compile(r"```(?:json)?\s*(.*?)```", re.S)


def strip_prose(text: str) -> str:
    """コードの囲みや、JSON の前後の余計な文を外す。

    最初の ``{`` から、対応する最後の ``}`` までを取り出す。
    """
    m = _FENCE_RE.search(text)
    if m:
        text = m.group(1)
    start = text.find("{")
    end = text.rfind("}")
    if start == -1 or end == -1 or end < start:
        return text.strip()
    return text[start : end + 1]


_TRAILING_COMMA_RE = re.compile(r",(\s*[}\]])")


def trailing_comma(text: str) -> str:
    """閉じ括弧の直前の余計なカンマを外す。"""
    return _TRAILING_COMMA_RE.sub(r"\1", text)


def json_repair_library(text: str) -> str:
    """``json-repair`` が入っていれば通す。入っていなければそのまま返す。"""
    try:
        from json_repair import repair_json  # type: ignore[import-not-found]
    except ImportError:
        return text
    return repair_json(text, ensure_ascii=False)


REPAIRS: dict[str, Callable[[str], str]] = {
    "fullwidth_quotes": fullwidth_quotes,
    "strip_prose": strip_prose,
    "trailing_comma": trailing_comma,
    "json_repair": json_repair_library,
}
"""文字列を直す修復。名前はモデル設定の ``repairs`` に書く。

``name_dictionary`` と ``hanzi_check`` は直さず差し戻す検査なので ``checks`` にある。
"""


@dataclass
class RepairResult:
    text: str
    applied: list[str] = field(default_factory=list)
    """実際に中身を変えた修復の名前。"""
    parsed: dict[str, Any] | None = None
    error: str | None = None


def repair_json(text: str, steps: tuple[str, ...] | list[str]) -> RepairResult:
    """指定の順に修復をかけ、JSON として読めたら返す。

    修復の前にまずそのまま読んでみて、読めればそれを返す（直しすぎを避ける）。
    ``REPAIRS`` に無い名前（検査の名前など）は飛ばす。
    """
    result = RepairResult(text=text)
    parsed = _try_parse(text)
    if parsed is not None:
        result.parsed = parsed
        return result
    for name in steps:
        fn = REPAIRS.get(name)
        if fn is None:
            continue
        fixed = fn(result.text)
        if fixed != result.text:
            result.applied.append(name)
            result.text = fixed
        parsed = _try_parse(result.text)
        if parsed is not None:
            result.parsed = parsed
            return result
    result.error = "修復しても JSON として読めませんでした"
    return result


_FENCE_RE = re.compile(r"```[a-zA-Z]*[ \t]*\n(.*?)\n?```", re.DOTALL)
_JSON_LINE_RE = re.compile(r"^[ \t]*(\{.*\})[ \t]*$", re.MULTILINE)


def _directive_lines(obj: dict[str, Any]) -> list[str]:
    """コードの囲みにあった JSON 1 つを、頭の行（MEMO / TOOL）にする。当てはまらなければ空。"""
    lines: list[str] = []
    for key in ("TOOL", "MEMO"):
        value = obj.get(key) if key in obj else obj.get(key.lower())
        items = value if isinstance(value, list) else [value]
        for item in items:
            if isinstance(item, dict):
                lines += _directive_lines({**item, "_as": key})
    if lines:
        return lines
    as_ = obj.pop("_as", None)
    if isinstance(obj.get("name"), str) and (as_ in (None, "TOOL")) and ("arguments" in obj or as_ == "TOOL"):
        args = obj.get("arguments") or {}
        return [f"TOOL: {json.dumps({'name': obj['name'], 'arguments': args}, ensure_ascii=False)}"]
    if "kind" in obj and "content" in obj and as_ in (None, "MEMO"):
        return [f"MEMO: {json.dumps(obj, ensure_ascii=False)}"]
    return []


_WRAPPED_RE = re.compile(
    r"^[ \t]*(?:[-・][ \t]+)?[`* \t]*(MEMO|TOOL|READ)[`* \t]*[:：][`* \t]*(\{.*\}|https?://[^\s`*]+)[`* \t]*$", re.MULTILINE)
"""1 行まるごとが頭の行で、`` ` `` や ``**`` の囲み、箇条書きの印が付いたもの。前後に文がある行は当てはまらない。"""


def fenced_directives(raw: str, steps: tuple[str, ...] | list[str] = ()) -> tuple[str, list[str]]:
    """頭の行の代わりに書かれた JSON（```json の囲みや、JSON だけの行）を、MEMO / TOOL の行に直す。

    qwen3.5:4b は ``TOOL: {...}`` と書かずに ```json {"TOOL": {...}} ``` と書くことがある。
    決まりの説明の見た目のまま、行を `` ` `` で囲んで書くこともある（囲みを外す）。
    道具や約束と分かる JSON だけを直し、それ以外の囲みはそのまま残す。
    返り値は（直した出力、かけた修復の名前）。
    """

    def convert(body: str) -> list[str] | None:
        result = repair_json(body.strip(), steps)
        if result.parsed is None:
            return None
        return _directive_lines(dict(result.parsed)) or None

    changed = False

    def fence(m: re.Match[str]) -> str:
        nonlocal changed
        lines = convert(m.group(1))
        if lines is None:
            return m.group(0)
        changed = True
        return "\n".join(lines)

    text = _FENCE_RE.sub(fence, raw)

    def json_line(m: re.Match[str]) -> str:
        nonlocal changed
        lines = convert(m.group(1))
        if lines is None:
            return m.group(0)
        changed = True
        return "\n".join(lines)

    text = _JSON_LINE_RE.sub(json_line, text)

    def unwrap(m: re.Match[str]) -> str:
        nonlocal changed
        line = f"{m.group(1)}: {m.group(2)}"
        changed = changed or line != m.group(0).strip()
        return line

    text = _WRAPPED_RE.sub(unwrap, text)
    return (text, ["fenced_directives"]) if changed else (raw, [])


def _try_parse(text: str) -> dict[str, Any] | None:
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


class RepairingLoader:
    """``schema.parse_reply`` に渡す、修復つきの JSON の読み手。

    読んだ行ごとに、かけた修復を ``applied`` に積む（記録と評価で数える）。
    """

    def __init__(self, steps: tuple[str, ...] | list[str]) -> None:
        self.steps = steps
        self.applied: list[str] = []

    def __call__(self, text: str) -> dict[str, Any]:
        result = repair_json(text, self.steps)
        self.applied.extend(result.applied)
        if result.parsed is None:
            raise ValueError(result.error)
        return _readable(result.parsed)


_UNWRITABLE_RE = re.compile("[\x00\ud800-\udfff]")
"""JSON では書けるが、ファイルの名前にも UTF-8 の文にもできない字（``\\u0000`` と、絵文字の片割れ）。"""


def _readable(value: Any) -> Any:
    """書けない字を「\ufffd」に替える。残すと、記録やファイルを探すところで見張りごと止まる。"""
    if isinstance(value, str):
        return _UNWRITABLE_RE.sub("\ufffd", value)
    if isinstance(value, dict):
        return {_readable(k): _readable(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_readable(v) for v in value]
    return value


# ---------- 関数風の道具の書き方（calc(expression="...")）を TOOL の行に直す ----------

_OPEN_PARENS = "(（"
_CLOSE_PARENS = {"(": ")", "（": "）"}
_QUOTE_PAIRS = {'"': '"', "'": "'", "\u201c": "\u201d", "\u2018": "\u2019", "「": "」", "\uff02": "\uff02"}
_LEFTOVER_RE = re.compile(r"^\s*(?:TOOL\s*[:：])?\s*[`\s]*$")


def _call_span(text: str, start: int) -> int | None:
    """``start`` の開き括弧に対応する閉じ括弧の位置。引用符の中の括弧は数えない。見つからなければ None。"""
    opener = text[start]
    closer = _CLOSE_PARENS[opener]
    depth = 0
    quote: str | None = None
    i = start
    while i < len(text):
        ch = text[i]
        if quote is not None:
            if ch == "\\" and quote in "\"'":
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in _QUOTE_PAIRS:
            quote = _QUOTE_PAIRS[ch]
        elif ch in (opener, "(" if opener == "（" else "（"):
            depth += 1
        elif ch in (closer, ")" if closer == "）" else "）"):
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return None


def _value(node: Any, source: str) -> Any:
    """引数の値。文字列や数ならその値、式（120000000 / 1000 など）なら書かれたままの文字列。"""
    import ast

    try:
        return ast.literal_eval(node)
    except (ValueError, SyntaxError, TypeError):
        return ast.get_source_segment(source, node) or ast.unparse(node)


def parse_call_arguments(inner: str, params: list[str]) -> dict[str, Any] | None:
    """``expression="1+1"`` や ``"1+1"`` や ``{"expression": "1+1"}`` の引数を dict にする。読めなければ None。

    名前の無い引数は、道具の引数が 1 つだけのときにその名前を当てる。
    """
    import ast

    # まずそのまま読み、読めなければ全角の引用符・かぎ括弧・等号を半角にして読む（直しすぎを避ける）
    loose = fullwidth_quotes(inner).replace("「", '"').replace("」", '"').replace("＝", "=").replace("，", ",")
    call = None
    for candidate in (inner.strip(), loose.strip()):
        source = f"f({candidate})"
        try:
            call = ast.parse(source, mode="eval").body
            break
        except SyntaxError:
            continue
    if not isinstance(call, ast.Call):
        return None
    args: dict[str, Any] = {}
    if call.args:
        if len(call.args) != 1:
            return None
        first = _value(call.args[0], source)
        if isinstance(first, dict) and not call.keywords:
            return {str(k): v for k, v in first.items()}
        if len(params) != 1:
            return None
        args[params[0]] = first
    for kw in call.keywords:
        if kw.arg is None:
            return None
        args[kw.arg] = _value(kw.value, source)
    return args


def call_directives(raw: str, tools: dict[str, list[str]]) -> tuple[str, list[str]]:
    """返事の文の中に関数風に書かれた道具の呼び出しを、TOOL の行に直して文から消す。

    qwen3.5:4b は ``TOOL: {...}`` と書かずに ``calc(expression="120000000 / 1000")`` や
    ``ask_muse(question="…")`` と文の中に書くことがある。そのままだと道具が動かず、書き方が返事に漏れる。
    ``tools`` は道具の名前と引数の名前の対応（許可リストの道具だけ）。名前の直後に括弧があるものだけを読む。
    読めなかったものは文に残す（検査で差し戻す）。返り値は（直した出力、かけた修復の名前）。
    """
    if not tools:
        return raw, []
    names = "|".join(re.escape(n) for n in sorted(tools, key=len, reverse=True))
    head_re = re.compile(rf"(?<![A-Za-z0-9_])({names})[（(]")
    out_lines: list[str] = []
    tool_lines: list[str] = []
    for line in raw.splitlines():
        pieces: list[str] = []
        pos = 0
        changed = False
        for m in head_re.finditer(line):
            if m.start() < pos:
                continue
            end = _call_span(line, m.end() - 1)
            if end is None:
                continue
            args = parse_call_arguments(line[m.end():end], tools[m.group(1)])
            if args is None:
                continue
            start = m.start()
            if start > 0 and line[start - 1] == "`" and line[end + 1:end + 2] == "`":
                start, end = start - 1, end + 1  # `calc(...)` の囲みも一緒に消す
            pieces.append(line[pos:start])
            pos = end + 1
            tool_lines.append("TOOL: " + json.dumps({"name": m.group(1), "arguments": args}, ensure_ascii=False))
            changed = True
        if not changed:
            out_lines.append(line)
            continue
        rest = ("".join(pieces) + line[pos:]).replace("``", "")
        if not _LEFTOVER_RE.match(rest):
            out_lines.append(rest.rstrip())
    if not tool_lines:
        return raw, []
    return "\n".join([*out_lines, *tool_lines]).strip(), ["call_directives"]


# ---------- 式だけ書かれた計算（14 ÷ 35 * 100）を calc の引数にする ----------

_EXPR_RE = re.compile(r"(?:[0-9０-９.．,，万億兆+\-－−*/×÷＊／()（）%％\s]|(?<=[0-9.])[eE](?=[+\-]?[0-9]))+")
_OPERATOR_RE = re.compile(r"[+\-－−*/×÷＊／]")
_NUMBER_RE = re.compile(r"[0-9０-９]+(?:[.．][0-9０-９]+)?")
_CUT_BEFORE_RE = re.compile(r"(?:[A-Za-z_]|[\^＾]\s*)$")
_CUT_AFTER_RE = re.compile(r"\s*[\^＾]")
"""式の途中で切れたとみなす前後の文字（``10^8 / 1000`` から ``8 / 1000`` だけを計算すると、違う答えになる）。"""
_DATE_RE = re.compile(r"\d{4}-\d{1,2}-\d{1,2}")
"""日付（2027-01-10）は式とみなさない。"""


def bare_expression(text: str) -> str | None:
    """文の中に式だけが書かれていれば、その式（calc に渡せる形）を返す。無ければ None。

    qwen3.5:4b は「calc を呼んで」と伝えても、TOOL の行を書かずに ``14 ÷ 35 * 100`` や
    ``2400 - (2400 * 0.15) = 2000`` と式を文に書くことがある。``1.2e8 / 1000`` のような書き方も読む。
    ``=`` の右（暗算の答え）は捨て、左の式だけを使う。数が 2 つ以上と演算子が 1 つ以上ある、いちばん長い式を選ぶ。
    """
    from dekimai.tools.calc import CalcError, evaluate

    best: str | None = None
    for piece in re.split(r"[=＝≒]", text):
        for m in _EXPR_RE.finditer(piece):
            if (_CUT_BEFORE_RE.search(piece[:m.end() - len(m.group(0).lstrip())])
                    or _CUT_AFTER_RE.match(piece[m.end():])):
                continue
            expr = m.group(0).strip(" ,，.．")
            if len(_NUMBER_RE.findall(expr)) < 2 or not _OPERATOR_RE.search(expr) or _DATE_RE.search(expr):
                continue
            expr = (expr.translate(str.maketrans("０１２３４５６７８９．－−＊／（）％", "0123456789.--*/()%"))
                    .replace("%", "/100"))
            try:
                evaluate(expr)
            except (CalcError, ZeroDivisionError, OverflowError):
                continue
            if best is None or len(expr) > len(best):
                best = expr
    return best


# ---------- 道具の名前で書かれた呼び出し（read_file: a.md、{"action": "read_file", …}）を TOOL の行に直す ----------

_NAME_KEYS = ("name", "action", "tool", "tool_name", "function")
_ARGUMENT_KEYS = ("arguments", "args", "parameters", "params", "input", "action_input")
_FILE_PATH_RE = re.compile(r"[^\s、。，,「」『』（）()<>{}\"'`*:：]+\.[A-Za-z0-9]{1,8}")
_NAMED_FENCE_RE = re.compile(r"```[a-zA-Z]*[ \t]*\n(?P<json>.*?)(?:\n?```|\Z)", re.DOTALL)
_JSON_BLOCK_RE = re.compile(r"^(?P<indent>[ \t]*)(?:TOOL[ \t]*[:：][ \t]*)?(?P<json>\{[ \t]*\n(?s:.*?)^(?P=indent)\}|\{[^\n]*\}|\[[^\n]*\])[ \t]*$",
                            re.MULTILINE)
_PAIRED = (("「", "」"), ('"', '"'), ("'", "'"), ("“", "”"), ("`", "`"))


def _bare_argument(name: str, param: str, text: str) -> str | None:
    """``read_file: a.md`` の右側を、ただ 1 つの引数として読む。説明の文（「ファイルを読む」）なら None。

    ファイルの場所と計算の式だけを読む。質問や検索の言葉は、説明の文と見分けられないので読まない。
    """
    text = re.sub(rf"^[`* \t]*{re.escape(param)}[`* \t]*[=:：＝]", "", text).strip(" \t`*")
    for left, right in _PAIRED:
        if len(text) > 2 and text.startswith(left) and text.endswith(right):
            text = text[1:-1].strip()
    if param == "path":
        return text if _FILE_PATH_RE.fullmatch(text) else None
    if param == "expression":
        return bare_expression(text)
    return None


def _is_written_right(line: str) -> bool:
    """決まりどおりの ``TOOL: {"name": …, "arguments": {…}}`` の行。直さずにそのまま渡す。"""
    m = re.match(r"^\s*TOOL\s*[:：]\s*(\{.*\})\s*$", line)
    obj = _try_parse(m.group(1)) if m else None
    return bool(obj) and isinstance(obj.get("name"), str) and isinstance(obj.get("arguments") or {}, dict)


def _named_call(obj: Any, tools: dict[str, dict[str, Any]]) -> tuple[str, dict[str, Any]] | None:
    """JSON 1 つを、道具の名前と引数として読む。見せた道具で、要る引数がそろっているときだけ。"""
    if not isinstance(obj, dict):
        return None
    name = next((obj[k] for k in _NAME_KEYS if isinstance(obj.get(k), str) and obj[k] in tools), None)
    if name is not None:
        inner = next((obj[k] for k in _ARGUMENT_KEYS if k in obj), None)
        given = inner if isinstance(inner, dict) else obj
    elif len(obj) == 1 and next(iter(obj)) in tools:  # {"read_file": {"path": "a.md"}}
        name, given = next(iter(obj.items()))
    else:
        return None
    params = list(tools[name].get("properties", {}))
    if isinstance(given, str) and len(params) == 1:
        given = {params[0]: given}
    if not isinstance(given, dict):
        return None
    args = {k: v for k, v in given.items() if k in params}
    if any(not str(args.get(k) or "").strip() for k in tools[name].get("required", [])):
        return None
    return name, args


def named_calls(raw: str, tools: dict[str, dict[str, Any]], steps: tuple[str, ...] | list[str] = ()) -> tuple[str, list[str]]:
    """道具の名前を頭にした行や、名前の入った JSON を、TOOL の行に直す。

    2026-12-27 に Mac で、qwen3.5:4b は ``TOOL: {...}`` の代わりに ``read_file: club-guide.txt`` や
    ```json {"action": "read_file", "path": "parts-list.txt"} ``` と書いた。どちらも道具が動かず、書き方がそのまま返事になった。
    ``tools`` は今回見せた道具の名前と引数の決まり（``Tool.parameters``）。行の全部がこの形で、引数がはっきり読めるものだけを
    直し、読めないものは残す（検査で差し戻す）。返り値は（直した出力、かけた修復の名前）。
    """
    if not tools:
        return raw, []
    changed = False

    def to_lines(body: str) -> list[str] | None:
        try:
            value = json.loads(body.strip())
        except ValueError:
            value = repair_json(body.strip(), steps).parsed
        value = _readable(value)
        calls = [_named_call(x, tools) for x in (value if isinstance(value, list) else [value])]
        if not calls or any(c is None for c in calls):
            return None
        return ["TOOL: " + json.dumps({"name": c[0], "arguments": c[1]}, ensure_ascii=False) for c in calls if c]

    def replace_json(m: re.Match[str]) -> str:
        nonlocal changed
        if m.re is _JSON_BLOCK_RE and _is_written_right(m.group(0)):
            return m.group(0)
        lines = to_lines(m["json"])
        if lines is None:
            lines = named_lines(m["json"].splitlines()) if m.re is _NAMED_FENCE_RE else None
        if lines is None:
            return m.group(0)
        changed = changed or "\n".join(lines) != m.group(0).strip()
        return "\n".join(lines)

    names = "|".join(re.escape(n) for n in sorted(tools, key=len, reverse=True))
    line_re = re.compile(rf"^[ \t]*(?:[-・*][ \t]+)?(?:TOOL[ \t]*[:：][ \t]*)?[`*\"]*({names})[`*\"]*[ \t]*(?:[:：][ \t]*|[ \t]+)(\S.*)$")

    def named_line(line: str) -> str | None:
        m = line_re.match(line)
        if not m:
            return None
        name, rest = m.group(1), m.group(2).strip()
        if rest.strip("`* ").startswith("{"):
            parsed = repair_json(rest.strip("`* "), steps).parsed
            call = _named_call({"name": name, "arguments": parsed}, tools) if parsed else None
        else:
            params = list(tools[name].get("properties", {}))
            value = _bare_argument(name, params[0], rest) if len(params) == 1 else None
            call = (name, {params[0]: value}) if value else None
        return "TOOL: " + json.dumps({"name": call[0], "arguments": call[1]}, ensure_ascii=False) if call else None

    def named_lines(lines: list[str]) -> list[str] | None:
        """コードの囲みの中が、全部この形の行のときだけ読む。"""
        found = [named_line(x) for x in lines if x.strip()]
        return [x for x in found if x] if found and all(found) else None

    text = _NAMED_FENCE_RE.sub(replace_json, raw)
    pieces = re.split(r"(```.*?(?:```|\Z))", text, flags=re.DOTALL)  # 残った囲みはコードなので、中は見ない
    for i in range(0, len(pieces), 2):
        piece = _JSON_BLOCK_RE.sub(replace_json, pieces[i])
        out = []
        for line in piece.split("\n"):
            fixed = named_line(line)
            changed = changed or fixed not in (None, line)
            out.append(line if fixed is None else fixed)
        pieces[i] = "\n".join(out)
    return ("".join(pieces), ["named_calls"]) if changed else (raw, [])


def names_a_call(text: str, names: list[str]) -> str | None:
    """文章に、道具を呼ぼうとした書き方（``read_file: …`` の行、名前の入った JSON）が残っていれば、その道具の名前。"""
    if not names:
        return None
    any_name = "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True))
    keys = "|".join(_NAME_KEYS)
    m = re.search(rf"\"(?:{keys})\"\s*:\s*\"({any_name})\"|\{{\s*\"({any_name})\"\s*:|^[ \t]*[`*]*({any_name})[`*]*[ \t]*[:：][ \t]*"
                  r"[`*\"']*(?:[^\s、。]+\.[A-Za-z0-9]{1,8}[`*\"']*[ \t]*$|\{)", text, re.MULTILINE)
    return next(g for g in m.groups() if g) if m else None


# ---------- READ で書かれた作業フォルダのファイル（READ: https://a.md）を read_file の TOOL の行に直す ----------

_READ_LINE_RE = re.compile(r"^[ \t]*(?:[-・*][ \t]+)?[`*]*READ[`*]*[ \t]*[:：][ \t]*[`*<\"「]*([^\s`*<>\"」]+)[`*>\"」]*[ \t]*$", re.MULTILINE)
_ONLY_TOOLS_FENCE_RE = re.compile(r"```[a-zA-Z]*[ \t]*\n((?:TOOL: \{[^\n]*\n)+)```")


def file_reads(raw: str, files: list[str], letter: str) -> tuple[str, list[str]]:
    """``READ: https://club-guide.txt`` のように、ファイルの名前を READ で書いた行を、read_file の TOOL の行に直す。

    2026-12-28 に Mac で、qwen3.5:4b は作業フォルダのファイルを読む頼みに 6 回ともこう書いた。
    直すのは、``https://`` を外した全部が ``files``（手紙が名指しした、作業フォルダに本当にあるファイル）と同じときだけ。
    手紙にそのまま書いてある URL と、``https://example.com/club-guide.txt`` のようにほかの場所が付いたものは、ページのまま扱う。
    """
    from urllib.parse import unquote

    names: dict[str, list[str]] = {}
    for rel in files:
        for name in {rel, rel.rsplit("/", 1)[-1]}:
            names.setdefault(name.casefold(), []).append(rel)
    changed = False

    def convert(m: re.Match[str]) -> str:
        nonlocal changed
        target = m.group(1)
        if "://" in target and target in letter:
            return m.group(0)
        path = unquote(re.sub(r"^[A-Za-z]+://", "", target)).removeprefix("./").strip("/").removeprefix("作業フォルダ/")
        found = names.get(path.casefold(), [])
        if len(found) != 1:  # 同じ名前のファイルが 2 つあれば、どちらか分からない
            return m.group(0)
        changed = True
        return "TOOL: " + json.dumps({"name": "read_file", "arguments": {"path": found[0]}}, ensure_ascii=False)

    text = _READ_LINE_RE.sub(convert, raw) if names else raw
    if not changed:
        return raw, []
    return _ONLY_TOOLS_FENCE_RE.sub(lambda m: m.group(1).rstrip("\n"), text), ["file_reads"]
