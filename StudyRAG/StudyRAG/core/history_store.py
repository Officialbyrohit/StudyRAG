import json
import logging
import threading
import uuid
from datetime import datetime
from typing import Any, Dict, List, Optional

import config

logger = logging.getLogger(__name__)

HISTORY_FILE = config.BASE_DIR / "chat_history_data.json"


def _now_iso() -> str:
    return datetime.utcnow().isoformat()


def _make_title(text: str, fallback: str = "New Chat") -> str:
    cleaned = " ".join((text or "").split()).strip()
    if not cleaned:
        return fallback
    return cleaned[:55] + ("..." if len(cleaned) > 55 else "")


class HistoryStore:
    """Thread-safe JSON persistence for per-user chat sessions and session-scoped tool artifacts."""

    def __init__(self, file_path=HISTORY_FILE):
        self.file_path = file_path
        self._lock = threading.Lock()
        self._ensure_file()

    def _ensure_file(self):
        if not self.file_path.exists():
            with open(self.file_path, "w", encoding="utf-8") as f:
                json.dump({"users": {}}, f, indent=2)

    def _load_data(self) -> Dict[str, Any]:
        try:
            with open(self.file_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict) and isinstance(data.get("users"), dict):
                return data
        except Exception as e:
            logger.error(f"Error loading history data: {e}")
        return {"users": {}}

    def _save_data(self, data: Dict[str, Any]):
        try:
            tmp_path = self.file_path.with_suffix(".tmp")
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2, ensure_ascii=False)
            tmp_path.replace(self.file_path)
        except Exception as e:
            logger.error(f"Error saving history data: {e}")

    @staticmethod
    def _norm_user(user_id: Optional[str]) -> str:
        return (user_id or "guest").strip() or "guest"

    @staticmethod
    def _session_summary(session: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "id": session["id"],
            "title": session.get("title") or "New Chat",
            "created_at": session.get("created_at", ""),
            "updated_at": session.get("updated_at", ""),
            "pinned": bool(session.get("pinned", False)),
            "favorite": bool(session.get("favorite", False)),
            "message_count": len(session.get("messages", [])),
            "artifact_count": len(session.get("artifacts", [])),
        }

    def list_sessions(self, user_id: Optional[str] = "guest") -> List[Dict[str, Any]]:
        uid = self._norm_user(user_id)
        with self._lock:
            data = self._load_data()
            sessions = data.get("users", {}).get(uid, {}).get("sessions", [])
            ordered = sorted(
                sessions,
                key=lambda s: (bool(s.get("pinned", False)), s.get("updated_at", "")),
                reverse=True,
            )
            return [self._session_summary(s) for s in ordered]

    def get_session(self, session_id: str, user_id: Optional[str] = "guest") -> Optional[Dict[str, Any]]:
        uid = self._norm_user(user_id)
        with self._lock:
            data = self._load_data()
            sessions = data.get("users", {}).get(uid, {}).get("sessions", [])
            for s in sessions:
                if s.get("id") == session_id:
                    return s
            return None

    def record_activity(
        self,
        user_id: Optional[str] = "guest",
        session_id: Optional[str] = None,
        title_hint: Optional[str] = None,
        messages: Optional[List[Dict[str, Any]]] = None,
        tool_artifact: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Create or update a session with chat messages and/or a generated study artifact."""
        uid = self._norm_user(user_id)
        now = _now_iso()
        with self._lock:
            data = self._load_data()
            user_bucket = data.setdefault("users", {}).setdefault(uid, {"sessions": []})
            sessions: List[Dict[str, Any]] = user_bucket.setdefault("sessions", [])

            target = None
            if session_id:
                for s in sessions:
                    if s.get("id") == session_id:
                        target = s
                        break

            if target is None:
                new_id = session_id or f"chat_{int(datetime.utcnow().timestamp() * 1000)}_{uuid.uuid4().hex[:6]}"
                target = {
                    "id": new_id,
                    "title": _make_title(title_hint or ""),
                    "created_at": now,
                    "updated_at": now,
                    "pinned": False,
                    "favorite": False,
                    "messages": [],
                    "artifacts": [],
                }
                sessions.append(target)

            if (not target.get("title") or target.get("title") == "New Chat") and title_hint:
                target["title"] = _make_title(title_hint)

            if messages:
                for msg in messages:
                    entry = dict(msg)
                    entry.setdefault("id", f"msg_{uuid.uuid4().hex[:8]}")
                    entry.setdefault("created_at", now)
                    target.setdefault("messages", []).append(entry)

            saved_artifact = None
            if tool_artifact:
                tool_type = (tool_artifact.get("tool_type") or "summary").strip().lower()
                art_data = tool_artifact.get("data") or {}
                art_title = (
                    tool_artifact.get("title")
                    or art_data.get("title")
                    or f"{tool_type.title()} Artifact"
                )
                saved_artifact = {
                    "id": f"art_{int(datetime.utcnow().timestamp() * 1000)}_{uuid.uuid4().hex[:6]}",
                    "tool_type": tool_type,
                    "title": art_title,
                    "doc_name": tool_artifact.get("doc_name") or art_data.get("doc_name") or "",
                    "doc_names": tool_artifact.get("doc_names") or art_data.get("doc_names") or [],
                    "created_at": now,
                    "data": art_data,
                }
                target.setdefault("artifacts", []).append(saved_artifact)
                target.setdefault("messages", []).append({
                    "id": f"msg_{uuid.uuid4().hex[:8]}",
                    "role": "tool",
                    "tool_type": tool_type,
                    "artifact_id": saved_artifact["id"],
                    "data": art_data,
                    "created_at": now,
                })

            target["updated_at"] = now
            self._save_data(data)
            return {
                "session": self._session_summary(target),
                "artifact": saved_artifact,
                "artifacts": target.get("artifacts", []),
            }

    def update_session(
        self,
        session_id: str,
        user_id: Optional[str] = "guest",
        title: Optional[str] = None,
        pinned: Optional[bool] = None,
        favorite: Optional[bool] = None,
    ) -> Optional[Dict[str, Any]]:
        """Update a saved session's title, pinned state, or favorite state."""
        if title is None and pinned is None and favorite is None:
            raise ValueError("No updates provided.")
        cleaned_title: Optional[str] = None
        if title is not None:
            cleaned_title = title.strip()
            if not cleaned_title:
                raise ValueError("Title cannot be empty.")

        uid = self._norm_user(user_id)
        with self._lock:
            data = self._load_data()
            sessions = data.get("users", {}).get(uid, {}).get("sessions", [])
            for s in sessions:
                if s.get("id") == session_id:
                    if cleaned_title is not None:
                        s["title"] = cleaned_title[:80]
                        s["updated_at"] = _now_iso()
                    if pinned is not None:
                        s["pinned"] = bool(pinned)
                    if favorite is not None:
                        s["favorite"] = bool(favorite)
                    self._save_data(data)
                    return self._session_summary(s)
            return None

    def rename_session(self, session_id: str, new_title: str, user_id: Optional[str] = "guest") -> Optional[Dict[str, Any]]:
        return self.update_session(
            session_id,
            user_id=user_id,
            title=new_title if new_title is not None else "",
        )

    def delete_session(self, session_id: str, user_id: Optional[str] = "guest") -> bool:
        uid = self._norm_user(user_id)
        with self._lock:
            data = self._load_data()
            user_bucket = data.get("users", {}).get(uid)
            if not user_bucket:
                return False
            before = len(user_bucket.get("sessions", []))
            user_bucket["sessions"] = [s for s in user_bucket.get("sessions", []) if s.get("id") != session_id]
            after = len(user_bucket["sessions"])
            if after < before:
                self._save_data(data)
                return True
            return False

    def delete_artifact(self, session_id: str, artifact_id: str, user_id: Optional[str] = "guest") -> Optional[List[Dict[str, Any]]]:
        uid = self._norm_user(user_id)
        with self._lock:
            data = self._load_data()
            sessions = data.get("users", {}).get(uid, {}).get("sessions", [])
            for s in sessions:
                if s.get("id") == session_id:
                    before = len(s.get("artifacts", []))
                    s["artifacts"] = [a for a in s.get("artifacts", []) if a.get("id") != artifact_id]
                    if len(s["artifacts"]) < before:
                        s["updated_at"] = _now_iso()
                        self._save_data(data)
                        return s["artifacts"]
                    return None
            return None


history_store = HistoryStore()
