"""Extract explicitly labelled lists, without inventing equipment or correcting STT text."""

import re

LABELS = {
    "materials": r"준비물|필요한\s*(?:장비|부품)",
    "precautions": r"주의사항|주의\s*사항",
}
# STT may omit sentence punctuation. End at an explicit predicate instead.
ENDING = r"(?:입니다|이에요|예요|이다)(?=\s|[.。!?]|$)"

# Split only when the entire list is covered by recognisable component names.
# Unrecognised STT words stay intact for human correction.
COMPONENT = re.compile(
    r"Orange\s*Pi(?:\s*5\s*(?:Plus|플러스))?|오렌지\s*파이(?:\s*5\s*플러스)?|"
    r"초음파\s*(?:거리\s*)?센서|조도\s*센서|ADC\s*모듈|LED|엘이디|"
    r"브레드보드|빵보드|점퍼\s*선|연결\s*선|전원\s*장치|저항|측정\s*대상물",
    re.IGNORECASE,
)


def split_spoken_materials(body):
    matches = list(COMPONENT.finditer(body))
    remainder = COMPONENT.sub("", body)
    if len(matches) > 1 and not re.sub(r"\s|및|그리고|하고|와|과", "", remainder):
        return [match.group().strip() for match in matches]
    return None


def extract(text, field):
    pattern = rf"(?:{LABELS[field]})\s*(?:은|는|[:：])\s*(.+?)(?:{ENDING}|[\n。!?]|\.(?=\s|$)|$)"
    items, ambiguous = [], False
    for match in re.finditer(pattern, text):
        body = match.group(1).strip().rstrip(".")
        if not body or re.search(r"없습니다|없어요|미정|정하지\s*않|모르겠", body):
            continue
        parts = re.split(r"[,，·ㆍ]|\s+및\s+", body) if field == "materials" else [body]
        if field == "materials" and len(parts) == 1:
            spoken = split_spoken_materials(body)
            if spoken:
                parts = spoken
            else:
                ambiguous = True
        for part in parts:
            part = part.strip().strip('"“”')
            if part and part not in items:
                if len(part) > 500 or len(items) >= 50:
                    ambiguous = True
                    continue
                items.append(part)
    return items, ambiguous


def content(request):
    result, sources, ambiguous = {}, {}, False
    for field in LABELS:
        if field in request.model_fields_set:
            result[field] = list(getattr(request, field))
            sources[field] = "provided"
        else:
            result[field], uncertain = extract(request.confirmedText, field)
            sources[field] = "explicit-transcript" if result[field] else "not-found"
            ambiguous = ambiguous or uncertain
    result["contentExtraction"] = {
        "method": "explicit-transcript-rules-v1",
        "sources": sources,
        "requiresReview": True,
        "ambiguousMaterials": ambiguous,
    }
    return result


def payload(request):
    """Do not change fingerprints of requests saved before these optional fields existed."""
    data = request.model_dump()
    for field in (
        "materials",
        "precautions",
        "steps",
        "pendingItems",
        "execution",
        "generationMode",
        "title",
    ):
        if field not in request.model_fields_set:
            data.pop(field, None)
    return data
