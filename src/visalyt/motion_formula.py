import ast
import operator
import re
from dataclasses import asdict, dataclass
from math import isfinite
from statistics import mean

MAX_EXPRESSION_LENGTH = 160
FORMULA_VERSION = 1
_SCALAR = (0, 0, 0)
_PER_FRAME = (1, -1, 0)
_INPUT_UNITS = {
    "mean_motion": _PER_FRAME,
    "median_motion": _PER_FRAME,
    "motion_sd": _PER_FRAME,
    "mean_rate": (1, 0, -1),
    "measured_pairs": _SCALAR,
    "missing_pairs": _SCALAR,
}
REFERENCE_UNITS = {"px/frame": _PER_FRAME, "px/s": (1, 0, -1), "1": _SCALAR}
REFERENCE_MAX_VALUE = 1_000_000_000
_BINARY = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_UNARY = {ast.UAdd: operator.pos, ast.USub: operator.neg}
_INPUT_CHARACTERS = re.compile(r"[a-zA-Z0-9_.+*/() \t-]+")


def _unit_label(dimensions):
    numerator, denominator = [], []
    for unit, power in zip(("px", "frame", "s"), dimensions):
        if power:
            factors = numerator if power > 0 else denominator
            factors.append(unit if abs(power) == 1 else f"{unit}^{abs(power)}")
    positive = "·".join(numerator)
    if not denominator:
        return positive or "1"
    negative = "·".join(denominator)
    return f"{positive or '1'}/{negative}" if len(denominator) == 1 else f"{positive or '1'}/({negative})"


def _dimensions(node, names, units):
    if isinstance(node, ast.Constant) and type(node.value) in (int, float) and isfinite(node.value):
        return _SCALAR
    if isinstance(node, ast.Name):
        if node.id == "reference" and node.id not in units:
            raise ValueError("Add a reference before using it in a formula.")
        if node.id not in units:
            raise ValueError(f"Unknown formula input: {node.id}")
        names.add(node.id)
        return units[node.id]
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY:
        return _dimensions(node.operand, names, units)
    if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
        left, right = _dimensions(node.left, names, units), _dimensions(node.right, names, units)
        if isinstance(node.op, (ast.Add, ast.Sub)):
            if left != right:
                raise ValueError("Addition and subtraction require matching units.")
            return left
        operation = operator.add if isinstance(node.op, ast.Mult) else operator.sub
        return tuple(map(operation, left, right))
    raise ValueError("Use formula inputs, finite numbers, parentheses and +, −, *, /.")


def _calculate(node, values):
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        return values[node.id]
    if isinstance(node, ast.UnaryOp):
        return _UNARY[type(node.op)](_calculate(node.operand, values))
    value = _BINARY[type(node.op)](_calculate(node.left, values), _calculate(node.right, values))
    if not isfinite(value):
        raise OverflowError
    return value


@dataclass(frozen=True)
class MotionReference:
    label: str
    value: float
    unit: str

    def __post_init__(self):
        if not isinstance(self.label, str) or not 1 <= len(self.label.strip()) <= 80:
            raise ValueError("Enter a reference label between 1 and 80 characters.")
        if self.unit not in REFERENCE_UNITS:
            raise ValueError("Choose a supported reference unit.")
        if type(self.value) not in (int, float) or not -REFERENCE_MAX_VALUE <= self.value <= REFERENCE_MAX_VALUE:
            raise ValueError("Enter a reference value between -1,000,000,000 and 1,000,000,000.")

    def snapshot(self):
        return asdict(self)


@dataclass(frozen=True)
class MotionFormula:
    expression: str
    unit: str
    inputs: tuple[str, ...]
    tree: ast.expr
    reference: MotionReference | None

    def snapshot(self):
        return {"expression": self.expression, "version": FORMULA_VERSION, "unit": self.unit}

    def evaluate(self, result):
        stats = result["statistics_px_per_frame"]
        rates = [sample["px_per_second"] for sample in result["samples"] if sample["px_per_second"] is not None]
        values = {"mean_motion": stats["mean"], "median_motion": stats["median"], "motion_sd": stats["stddev"],
                  "mean_rate": mean(rates) if rates else None,
                  "measured_pairs": stats["count"], "missing_pairs": stats["missing"]}
        if self.reference is not None:
            values["reference"] = self.reference.value
        inputs = {name: values[name] for name in self.inputs}
        record = self.snapshot() | {"inputs": inputs, "value": None, "status": "unavailable"}
        if any(value is None for value in inputs.values()):
            return record | {"reason": "missing_inputs"}
        try:
            value = _calculate(self.tree, inputs)
        except ZeroDivisionError:
            return record | {"reason": "division_by_zero"}
        except OverflowError:
            return record | {"reason": "non_finite"}
        return record | {"status": "computed", "value": value}


def motion_formula(expression: str, version=FORMULA_VERSION, *, reference: MotionReference | None = None) -> MotionFormula:
    if version != FORMULA_VERSION:
        raise ValueError("This formula version is unsupported.")
    expression = expression.strip().replace("−", "-")
    if not 1 <= len(expression) <= MAX_EXPRESSION_LENGTH or not _INPUT_CHARACTERS.fullmatch(expression):
        raise ValueError("Use formula inputs, finite numbers, parentheses and +, −, *, /.")
    try:
        tree = ast.parse(expression, mode="eval")
    except SyntaxError as error:
        raise ValueError("Enter a complete arithmetic expression.") from error
    if sum(1 for _ in ast.walk(tree)) > 64:
        raise ValueError("Use a shorter formula.")
    units = _INPUT_UNITS if reference is None else _INPUT_UNITS | {"reference": REFERENCE_UNITS[reference.unit]}
    names = set()
    dimensions = _dimensions(tree.body, names, units)
    return MotionFormula(expression, _unit_label(dimensions), tuple(sorted(names)), tree.body, reference)


FORMULA_REASONS = {
    "missing_inputs": "Required inputs are unavailable.",
    "division_by_zero": "The denominator is zero.",
    "non_finite": "The calculation exceeded the numeric range.",
}
