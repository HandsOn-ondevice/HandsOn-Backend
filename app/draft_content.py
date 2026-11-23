"""Extract explicitly labelled lists, without inventing equipment or correcting STT text."""

import re

LABELS = {
    "materials": r"준비물|필요한\s*(?:장비|부품)",
    "precautions": r"주의사항|주의\s*사항",
}
# STT may omit sentence punctuation. End at an explicit predicate instead.
ENDING = r"(?:입니다|이에요|예요|이다)(?=\s|[.。!?]|$)"


def extract(text, field):
    pattern = rf"(?:{LABELS[field]})\s*(?:은|는|[:：])\s*(.+?)(?:{ENDING}|[\n。!?]|\.(?=\s|$)|$)"
    items, ambiguous = [], False
    for match in re.finditer(pattern, text):
        body = match.group(1).strip().rstrip(".")
        if not body or re.search(r"없습니다|없어요|미정|정하지\s*않|모르겠", body):
            continue
        parts = re.split(r"[,，·ㆍ]|\s+및\s+", body) if field == "materials" else [body]
        if field == "materials" and len(parts) == 1:
            # Keep uncertain unpunctuated lists intact for a human to split.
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
    ):
        if field not in request.model_fields_set:
            data.pop(field, None)
    return data
