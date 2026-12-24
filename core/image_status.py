"""Per-turn diagnostics for Discord images. Never retain raw files in feedback."""
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass(frozen=True)
class ImageEvent:
    width: int = 0
    height: int = 0
    status: str = "failed"
    reason: str = ""
    cached: bool = False
    digest: str = ""


@dataclass
class ImageTrace:
    events: list[ImageEvent] = field(default_factory=list)

    @property
    def failed(self) -> bool:
        return any(event.status == "failed" for event in self.events)

    @property
    def failure_message(self) -> str:
        reasons = dict.fromkeys(e.reason or "無法辨識圖片" for e in self.events if e.status == "failed")
        if not reasons:
            return ""
        return f"⚠️ 這次未能讀取全部圖片（{'、'.join(reasons)}）。請分批上傳較小的圖片或貼上文字，我才能核對內容。"


current_image_trace: ContextVar[ImageTrace | None] = ContextVar("current_image_trace", default=None)
