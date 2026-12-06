"""Gateway contract for a dedicated procedure generator, separate from command interpretation."""

import json
import urllib.request
from typing import Annotated

from pydantic import Field, StrictBool, model_validator

from app.board_http import endpoint, open_board
from app.models import DraftItems, DraftStep, ExecutionPolicy, Model


class GeneratedDraft(Model):
    modelCalled: StrictBool
    modelVersion: Annotated[str, Field(min_length=1, max_length=200)]
    steps: Annotated[list[DraftStep], Field(min_length=1, max_length=50)]
    materials: DraftItems
    precautions: DraftItems
    pendingItems: DraftItems = Field(default_factory=list)
    execution: ExecutionPolicy | None = None

    @model_validator(mode="after")
    def unique_steps(self):
        if self.modelCalled is not True:
            raise ValueError("The generator must report actual model inference")
        if len({s.id for s in self.steps}) != len(self.steps):
            raise ValueError("Generated step IDs must be unique")
        return self


class DraftUnavailable(Exception):
    pass


class BoardDrafts:
    name = "board-procedure-generator"

    def __init__(self, url, token, timeout=100):
        self.url = endpoint(url, "/v1/procedures/draft")
        if not token:
            raise ValueError("HANDSON_DRAFT_TOKEN_FILE must contain a token")
        self.token, self.timeout = token, timeout

    def generate(self, request):
        body = {
            key: getattr(request, key)
            for key in ("requestId", "title", "confirmedText", "environmentId")
        }
        req = urllib.request.Request(
            self.url,
            data=json.dumps(body, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json", "Authorization": "Bearer " + self.token},
            method="POST",
        )
        try:
            with open_board(req, timeout=self.timeout) as response:
                return GeneratedDraft.model_validate(json.load(response))
        except (OSError, ValueError, TypeError) as exc:
            raise DraftUnavailable("Procedure generator unavailable or response invalid") from exc
