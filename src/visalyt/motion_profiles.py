from dataclasses import asdict, dataclass

from .localization import translate
from .analysis import MAX_INTERVAL_US, supported_methods
from .motion_formula import MotionCondition, MotionReference, motion_formula


@dataclass(frozen=True)
class MotionProfile:
    id: str
    revision: int
    name: str
    target: str
    seed_kind: str
    method: str
    interval_us: int
    formula: str = ""
    reference: MotionReference | None = None
    condition: MotionCondition | None = None

    def __post_init__(self):
        if not 1 <= len(self.name) <= 80 or not self.name.strip():
            raise ValueError(translate("motion_profiles", "Enter a profile name between 1 and 80 characters."))
        if not 1 <= len(self.target) <= 80 or not self.target.strip():
            raise ValueError(translate("motion_profiles", "Enter a target label between 1 and 80 characters."))
        if self.seed_kind not in {"point", "region"}:
            raise ValueError(translate("motion_profiles", "Choose a point or region as the profile target."))
        if self.method not in supported_methods({"kind": self.seed_kind}):
            raise ValueError(translate("motion_profiles", "Choose a method that supports the profile target."))
        if not 0 < self.interval_us <= MAX_INTERVAL_US:
            raise ValueError(translate("motion_profiles", "Choose a profile interval up to 20 seconds."))
        formula = motion_formula(self.formula, reference=self.reference) if self.formula else None
        if self.condition is not None:
            self.condition.validate_unit(formula.unit if formula else None)

    def snapshot(self) -> dict:
        return asdict(self)


def profile_seed_kind(seed: dict) -> str:
    return "region" if seed["kind"] in {"region", "area"} else seed["kind"]
