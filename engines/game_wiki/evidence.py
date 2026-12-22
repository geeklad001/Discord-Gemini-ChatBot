"""Retain only references delivered to this turn, including lookups in worker threads."""
from contextvars import ContextVar
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Reference:
    entry_id: str
    title: str
    source: str
    updated: str
    volatile: bool
    replaces: tuple[str, ...]
    kind: str


@dataclass
class Evidence:
    entries: dict[str, Reference] = field(default_factory=dict)
    missed: bool = False
    dynamic: bool = False

    def record(self, entry, kind):
        uid = str(entry.get("id") or "").strip()
        if not uid or (uid in self.entries and self.entries[uid].kind != "related"):
            return
        self.entries[uid] = Reference(
            uid, str(entry.get("name_zh") or uid), str(entry.get("source") or "本地知識庫"),
            str(entry.get("updated_at") or ""), entry.get("freshness") == "volatile",
            tuple(entry.get("supersedes") or ()), kind,
        )

    @property
    def status(self):
        if any(set(ref.replaces).intersection(self.entries) for ref in self.entries.values()):
            return "🟠 存在版本差異"
        if any(r.kind != "related" and (not r.volatile or r.updated) for r in self.entries.values()):
            return "🟢 直接收錄"
        if self.entries or self.dynamic:
            return "🟡 間接參考或缺少版本基準"
        return "⚪ 尚未收錄"


current_evidence: ContextVar[Evidence | None] = ContextVar("wiki_evidence", default=None)
