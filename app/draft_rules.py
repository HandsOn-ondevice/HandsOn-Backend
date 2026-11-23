"""On-device procedure draft from an expert's confirmed transcript (no network, no model).

The expert explains a procedure aloud; STT turns it into text. This module splits that text
into steps, pulls out materials, hold rules and numeric criteria (distance range, light
threshold, repetitions, settling time), and marks everything for expert review. It never
approves anything: every step has needsReview=True and extracted criteria are listed in
pendingItems so the expert has to confirm them.

Rules are deterministic so the same transcript always gives the same draft.
"""

import re

GENERATOR = "onDevice-rules-v1"

_QUOTES = "\"'“”‘’「」『』"
_SEQUENCE = re.compile(
    r"^(먼저|우선|처음에는?|첫째로?|그다음에?|그 다음에?|다음으로|다음에는?|이어서|그런 다음|"
    r"그리고 나서|그 후에?|둘째로?|셋째로?|마지막으로|끝으로)[,\s]*"
)
# Sentences that only add detail to the step before them (criteria, retry on failure).
_FOLLOW_START = re.compile(r"^(이 |이때|그 |해당|정상 |만약|단,|범위|기준)")
_FOLLOW_ANY = re.compile(
    r"(이상|이하|미만|초과)이면|벗어나면|낮게 측정되면|높게 측정되면|판단합니다|"
    r"보다 (낮|높|작|크)"
)
_HOLD = re.compile(r"보류|진행하지 않|중단")
_RESUME = re.compile(r"재개|다시 확인")
_OVERVIEW = re.compile(
    r"^(이번|오늘|이) ?(작업|실습|절차)[은는]\s*(?P<what>.+?)(입니다|이에요|예요)?\.?$"
)
_MATERIALS = re.compile(
    r"준비물[은는:]?\s*(?P<items>.+?)(입니다|이에요|예요|있습니다|필요합니다)?\.?$"
)
_DISTANCE = re.compile(
    r"(\d+(?:\.\d+)?)\s*(?:cm|센티미터|센티)?\s*(?:에서|부터|~|-|–)\s*(\d+(?:\.\d+)?)\s*(?:cm|센티미터|센티)"
)
_LIGHT = re.compile(r"조도[^.]*?(\d{2,4})\s*(?:이상|부터)")
_REPEAT = re.compile(r"(\d{1,2})\s*(?:회|번)\s*(?:씩\s*)?(?:반복|측정)")
_SETTLE = re.compile(r"(\d+(?:\.\d+)?)\s*초\s*(?:동안\s*)?(?:안정|대기|기다)")

# Title for a step, from its first sentence. Order matters: the first match wins.
_ACTIONS = [
    (re.compile(r"보류"), "이상 시 작업 보류·재개"),
    (re.compile(r"중단|멈추"), "이상 시 작업 중단"),
    (re.compile(r"작업을 시작"), "작업 시작"),
    (re.compile(r"(완료|종료)(하고|합니다|한다)"), "단계 완료·작업 종료"),
    (re.compile(r"(LED|엘이디|엘리디).*(켜|점등)|(켜|점등).*(LED|엘이디|엘리디)"), "LED 점등 확인"),
    (re.compile(r"연결되어 있는지|연결 상태"), "장치·센서 연결 확인"),
    (re.compile(r"안정화.*(반복|측정)"), "안정화 후 반복 측정"),
]
_TITLES = [
    (re.compile(r"연결"), "장치·센서 연결 확인"),
    (re.compile(r"초음파.*거리|거리.*초음파"), "초음파 거리 측정"),
    (re.compile(r"거리"), "거리 측정"),
    (re.compile(r"조도"), "조도 측정"),
    (re.compile(r"온도"), "온도 측정"),
    (re.compile(r"전압|전류"), "전압·전류 측정"),
]
_HANDS_ON = re.compile(
    r"(?P<obj>[^\s,]+(?:\s[^\s,]+){0,2})[을를]\s*(?P<verb>분리|교체|기록|설치|정리|조정|제거|장착|부착|청소)"
)
_GENERIC_TITLE = re.compile(
    r"(?P<obj>[^\s,]+(?:\s[^\s,]+){0,2})[을를]\s*(?P<verb>확인|측정|점검|연결)"
)


def sentences(text):
    clean = "".join(" " if ch in _QUOTES else ch for ch in text)
    # STT can run sentences together; also cut before a sequence word in the middle of text.
    clean = re.sub(
        r"\s+(?=(먼저|그다음|그 다음|다음으로|이어서|그런 다음|마지막으로|끝으로)\s)", "\n", clean
    )
    # Without punctuation, a polite sentence ending followed by a space also ends a sentence.
    clean = re.sub(r"(니다|세요|해요|어요|아요)\s+(?=\S)", "\\1\n", clean)
    parts = re.split(r"(?<=[.!?。])\s+|\n+", clean)
    return [" ".join(p.split()) for p in parts if p and p.strip(" .")]


def _title(first):
    body = _SEQUENCE.sub("", first)
    for pattern, title in _ACTIONS:
        if pattern.search(body):
            return title
    found = list(_HANDS_ON.finditer(body))
    if found:
        return f"{found[-1]['obj']} {found[-1]['verb']}"[:120]
    for pattern, title in _TITLES:
        if pattern.search(body):
            return title
    found = list(_GENERIC_TITLE.finditer(body))
    if found:
        return f"{found[-1]['obj']} {found[-1]['verb']}"[:120]
    body = body.rstrip(".")
    return body if len(body) <= 40 else body[:39] + "…"


def _materials(match):
    items = re.split(r",|·|및|그리고", match["items"])
    out = []
    for item in items:
        item = re.sub(r"(입니다|이에요|예요|등)$", "", item.strip(" .")).strip()
        if item and item not in out:
            out.append(item[:100])
    return out


def _criteria(text):
    found = {}
    distance = _DISTANCE.search(text)
    if distance:
        low, high = float(distance[1]), float(distance[2])
        if 0 <= low < high <= 1000:
            found["distanceMinCm"], found["distanceMaxCm"] = low, high
    light = _LIGHT.search(text)
    if light and 0 <= int(light[1]) <= 4095:
        found["lightMinRaw"] = int(light[1])
    repeat = _REPEAT.search(text)
    if repeat and 1 <= int(repeat[1]) <= 50:
        found["repetitions"] = int(repeat[1])
    settle = _SETTLE.search(text)
    if settle and 0 <= float(settle[1]) <= 30:
        found["settlingSeconds"] = float(settle[1])
    return found


def _number(value):
    return int(value) if float(value).is_integer() else value


def build_draft(text):
    """Return steps, materials, precautions, pendingItems, execution and an overview."""
    overview, materials, precautions, steps = None, [], [], []
    for sentence in sentences(text):
        if overview is None and not steps and (m := _OVERVIEW.match(sentence)):
            overview = m["what"].strip()
            continue
        if m := _MATERIALS.search(sentence):
            materials.extend(x for x in _materials(m) if x not in materials)
            continue
        previous = steps[-1] if steps else None
        follows = previous is not None and (
            (_FOLLOW_START.match(sentence) or _FOLLOW_ANY.search(sentence))
            and not _SEQUENCE.match(sentence)
            or previous["hold"]
            and _RESUME.search(sentence)
            and not _SEQUENCE.match(sentence)
        )
        if follows:
            previous["sentences"].append(sentence)
        else:
            steps.append({"sentences": [sentence], "hold": bool(_HOLD.search(sentence))})
        if _HOLD.search(sentence) or (steps[-1]["hold"] and _RESUME.search(sentence)):
            precautions.append(sentence)

    draft_steps = []
    for index, step in enumerate(steps[:50], 1):
        first = step["sentences"][0]
        body = [_SEQUENCE.sub("", first), *step["sentences"][1:]]
        draft_steps.append(
            {
                "id": f"step-{index}",
                "title": _title(first),
                "description": " ".join(body)[:10000],
                "needsReview": True,
            }
        )

    found = _criteria(text)
    pending = ["자동으로 나눈 단계와 준비물을 검토하세요."]
    execution = None
    if "distanceMinCm" in found:
        execution = {
            "conditions": [
                {
                    "id": "condition-1",
                    "label": "기본 조건",
                    "repetitions": found.get("repetitions", 3),
                }
            ],
            "distanceMinCm": found["distanceMinCm"],
            "distanceMaxCm": found["distanceMaxCm"],
            "lightMinRaw": found.get("lightMinRaw", 1500),
            "settlingSeconds": found.get("settlingSeconds", 0.2),
            "staleAfterMs": 30000,
            "checkValidityMs": 30000,
        }
        said = [f"거리 {_number(found['distanceMinCm'])}~{_number(found['distanceMaxCm'])}cm"]
        if "lightMinRaw" in found:
            said.append(f"조도 {found['lightMinRaw']} 이상")
        pending.append(f"설명에서 찾은 기준값을 확인하세요: {', '.join(said)}.")
        missing = [
            label
            for key, label in [
                ("lightMinRaw", "조도 기준(기본 1500)"),
                ("repetitions", "반복 횟수(기본 3회)"),
                ("settlingSeconds", "안정화 시간(기본 0.2초)"),
            ]
            if key not in found
        ]
        if missing:
            pending.append(f"설명에 없어 기본값을 넣었습니다: {', '.join(missing)}.")
    else:
        pending.append("거리·반복·안정화 기준을 지정하세요.")
    return {
        "overview": overview,
        "steps": draft_steps,
        "materials": materials[:50],
        "precautions": precautions[:50],
        "pendingItems": pending,
        "execution": execution,
        "criteriaFound": found,
    }
