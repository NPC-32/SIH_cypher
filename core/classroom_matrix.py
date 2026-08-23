from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Any, Literal


MatrixDirection = Literal[
    "bottom_to_top",
    "top_to_bottom",
    "left_to_right",
    "right_to_left",
]

ALLOWED_MATRIX_DIRECTIONS: set[str] = {
    "bottom_to_top",
    "top_to_bottom",
    "left_to_right",
    "right_to_left",
}


@dataclass
class MatrixTrack:
    room_id: str
    view: str
    student_id: str
    student_name: str
    stable_side: str | None = None
    pending_side: str | None = None
    pending_count: int = 0
    presence: str = "unknown"
    last_seen: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    last_event_at: datetime | None = None
    last_cell: tuple[int, int] | None = None
    path: list[tuple[int, int]] = field(default_factory=list)


class ClassroomMatrixTracker:
    """Tracks consented identities as they cross a configurable classroom gate.

    The frame is divided into a 4 x 6 matrix. A central dead-band and two
    consecutive observations on each side prevent one-frame jitter from
    creating attendance events.
    """

    rows = 4
    columns = 6

    def __init__(self, *, cooldown_seconds: int = 15, track_ttl_seconds: int = 300) -> None:
        self.cooldown = timedelta(seconds=cooldown_seconds)
        self.track_ttl = timedelta(seconds=track_ttl_seconds)
        self._tracks: dict[tuple[str, str, str], MatrixTrack] = {}
        self._lock = Lock()

    def observe(
        self,
        *,
        room_id: str,
        view: str,
        student_id: str,
        student_name: str,
        x: float,
        y: float,
        in_direction: MatrixDirection,
        observed_at: datetime | None = None,
    ) -> dict[str, Any]:
        now = observed_at or datetime.now(timezone.utc)
        x = min(max(float(x), 0.0), 0.999999)
        y = min(max(float(y), 0.0), 0.999999)
        row = min(int(y * self.rows), self.rows - 1)
        column = min(int(x * self.columns), self.columns - 1)
        side = self._gate_side(x, y, in_direction)
        key = (room_id, view, student_id)
        movement: str | None = None

        with self._lock:
            self._prune_locked(now)
            track = self._tracks.get(key)
            if track is None:
                track = MatrixTrack(
                    room_id=room_id,
                    view=view,
                    student_id=student_id,
                    student_name=student_name,
                )
                self._tracks[key] = track

            track.student_name = student_name
            track.last_seen = now
            track.last_cell = (row, column)
            if not track.path or track.path[-1] != (row, column):
                track.path.append((row, column))
                track.path = track.path[-12:]

            previous_stable = track.stable_side
            if side is not None:
                if side == track.pending_side:
                    track.pending_count += 1
                else:
                    track.pending_side = side
                    track.pending_count = 1

                if track.pending_count >= 2 and side != track.stable_side:
                    track.stable_side = side
                    track.pending_count = 0
                    if previous_stable and previous_stable != side:
                        movement = "in" if previous_stable == "outside" and side == "inside" else "out"
                        if track.last_event_at and now - track.last_event_at < self.cooldown:
                            movement = None
                        elif movement == track.presence:
                            movement = None
                        else:
                            track.presence = movement
                            track.last_event_at = now

            return {
                "student_id": track.student_id,
                "student_name": track.student_name,
                "row": row,
                "column": column,
                "cell": f"R{row + 1}C{column + 1}",
                "gate_side": side or "transition",
                "presence": track.presence,
                "movement": movement,
                "path": [{"row": item[0], "column": item[1]} for item in track.path],
                "last_seen": track.last_seen.isoformat(),
            }

    def room_snapshot(self, room_id: str) -> dict[str, Any]:
        now = datetime.now(timezone.utc)
        with self._lock:
            self._prune_locked(now)
            tracks = [track for track in self._tracks.values() if track.room_id == room_id]
            latest_by_student: dict[str, MatrixTrack] = {}
            for track in sorted(tracks, key=lambda item: item.last_seen, reverse=True):
                latest_by_student.setdefault(track.student_id, track)
            current_tracks = list(latest_by_student.values())
            return {
                "room_id": room_id,
                "rows": self.rows,
                "columns": self.columns,
                "inside_count": sum(track.presence == "in" for track in current_tracks),
                "outside_count": sum(track.presence == "out" for track in current_tracks),
                "tracks": [
                    {
                        "student_id": track.student_id,
                        "student_name": track.student_name,
                        "view": track.view,
                        "presence": track.presence,
                        "visibility": "visible" if now - track.last_seen <= timedelta(seconds=8) else "temporarily_hidden",
                        "cell": (
                            f"R{track.last_cell[0] + 1}C{track.last_cell[1] + 1}"
                            if track.last_cell
                            else None
                        ),
                        "last_seen": track.last_seen.isoformat(),
                    }
                    for track in sorted(current_tracks, key=lambda item: item.last_seen, reverse=True)
                ],
            }

    def reset_room(self, room_id: str) -> int:
        with self._lock:
            keys = [key for key, track in self._tracks.items() if track.room_id == room_id]
            for key in keys:
                del self._tracks[key]
            return len(keys)

    @staticmethod
    def _gate_side(x: float, y: float, direction: MatrixDirection) -> str | None:
        # The 42%-58% dead-band prevents a face hovering on the center line
        # from repeatedly switching sides.
        coordinate = y if direction in {"bottom_to_top", "top_to_bottom"} else x
        if coordinate <= 0.42:
            physical_side = "low"
        elif coordinate >= 0.58:
            physical_side = "high"
        else:
            return None

        inside_is_low = direction in {"bottom_to_top", "right_to_left"}
        if (physical_side == "low") == inside_is_low:
            return "inside"
        return "outside"

    def _prune_locked(self, now: datetime) -> None:
        for key, track in list(self._tracks.items()):
            if now - track.last_seen > self.track_ttl:
                del self._tracks[key]


classroom_matrix_tracker = ClassroomMatrixTracker()
