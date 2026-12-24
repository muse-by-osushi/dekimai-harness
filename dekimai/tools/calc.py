"""計算: 四則演算と単位換算。

人口の単位換算で迷った例のような計算は、モデルに考えさせずこの道具を使わせる。
式は ast で読み、数と四則演算・べき乗・括弧だけを許す（eval は使わない）。
"""

from __future__ import annotations

import ast
import operator
from typing import Any

from dekimai.tools import Permission, Tool, ToolContext, ToolResult

_OPS: dict[type, Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}

# 日本語の大きな数の単位（式の中で 1.2億 のように書ける）
_JA_UNITS = {"万": "*10**4", "億": "*10**8", "兆": "*10**12"}


class CalcError(ValueError):
    pass


def evaluate(expression: str) -> float | int:
    """式を計算する。許可していない書き方は CalcError。"""
    expr = expression.replace("×", "*").replace("÷", "/").replace(",", "").replace("，", "")
    for unit, repl in _JA_UNITS.items():
        expr = expr.replace(unit, repl)
    try:
        tree = ast.parse(expr, mode="eval")
    except SyntaxError as e:
        raise CalcError(f"式を読めません: {expression}") from e
    return _eval(tree.body)


def _eval(node: ast.AST) -> float | int:
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        left, right = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and abs(right) > 100:
            raise CalcError("べき乗が大きすぎます")
        return _OPS[type(node.op)](left, right)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS:
        return _OPS[type(node.op)](_eval(node.operand))
    raise CalcError("使えるのは数と + - * / // % ** と括弧だけです")


def _run(ctx: ToolContext, args: dict[str, Any]) -> ToolResult:
    try:
        return ToolResult(ok=True, output=evaluate(str(args.get("expression", ""))))
    except (CalcError, ZeroDivisionError) as e:
        return ToolResult(ok=False, error=str(e))


TOOL = Tool(
    name="calc",
    description="計算する。例: 1.23億 / 1万",
    parameters={
        "type": "object",
        "properties": {"expression": {"type": "string", "description": "計算式"}},
        "required": ["expression"],
    },
    permission=Permission.AUTO,
    run=_run,
    hints=("計算", "何人", "いくつ", "何倍", "割", "倍", "足す", "引く", "億", "万", "合計", "平均", "分の", "÷", "×",
           "%", "％", "パーセント", "率", "割合"),
    modes=("madoguchi", "sagyo"),
)
