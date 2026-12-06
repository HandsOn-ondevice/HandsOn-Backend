class DomainError(Exception):
    def __init__(self, code: str, message: str, status: int = 409, **details):
        self.code, self.message, self.status, self.details = code, message, status, details
        super().__init__(message)

    def body(self, request_id: str | None = None):
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "retryable": self.code
                in {
                    "REVISION_CONFLICT",
                    "SENSOR_STALE",
                    "SENSOR_TIMEOUT",
                    "STT_UNAVAILABLE",
                    "STT_IN_PROGRESS",
                    "TTS_UNAVAILABLE",
                    "DRAFT_UNAVAILABLE",
                    "DRAFT_IN_PROGRESS",
                    "CLEANUP_OUTPUT_FAILED",
                    "CLEANUP_OUTPUT_REQUIRED",
                    "CLEANUP_OUTPUT_EXPIRED",
                },
                "requestId": request_id,
                "details": self.details,
            }
        }
