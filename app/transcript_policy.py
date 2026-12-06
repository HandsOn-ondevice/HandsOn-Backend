"""Apply explicit repetition wording without silently replacing it with defaults."""

import re
from copy import deepcopy

COUNTS = {"한": 1, "두": 2, "세": 3, "네": 4, "다섯": 5, "여섯": 6}


def explicit_repetitions(text):
    matches = re.findall(
        r"(?:측정|반복|검증|실험|진행|총)[은는을를\s]*(\d+|한|두|세|네|다섯|여섯)\s*(?:회|번)"
        r"|(?<![\w.])(\d+|한|두|세|네|다섯|여섯)\s*(?:회|번)\s*(?:반복|측정|진행)",
        text,
    )
    values = {int(n) if n.isdigit() else COUNTS[n] for pair in matches for n in pair if n}
    return next(iter(values)) if len(values) == 1 and 1 <= next(iter(values)) <= 50 else None


def apply_explicit_repetitions(structure, text):
    structure = deepcopy(structure)
    count = explicit_repetitions(text)
    policy = structure.get("execution")
    if count is None or not policy or len(policy.get("conditions", [])) != 1:
        return structure
    policy["conditions"][0]["repetitions"] = count
    structure["pendingItems"] = [
        item for item in structure.get("pendingItems", []) if "반복 횟수(기본" not in item
    ]
    structure["pendingItems"].append(f"원문에 명시한 반복 횟수 {count}회를 확인하세요.")
    return structure
