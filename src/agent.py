import re
import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta


TIMEZONE_OFFSETS = {
    "UTC": 0, "GMT": 0,
    "EST": -5, "EDT": -4,
    "CST": -6, "CDT": -5,
    "MST": -7, "MDT": -6,
    "PST": -8, "PDT": -7,
    "HST": -10,
    "CET": 1, "CEST": 2,
    "IST": 5.5, "JST": 9,
    "AEST": 10, "AEDT": 11,
    "NZST": 12, "NZDT": 13,
    "WET": 0, "WEST": 1,
    "MSK": 3,
    "CST_CN": 8, "SGT": 8,
    "KST": 9,
}

MEETING_TYPE_KEYWORDS = {
    "standup": ["standup", "stand-up", "daily", "sync", "check-in", "checkin",
                "status", "update", "scrum", "blockers"],
    "workshop": ["workshop", "brainstorm", "design", "whiteboard", "ideation",
                 "session", "deep-dive", "deep dive", "working session", "hackathon"],
    "1:1": ["1-on-1", "one-on-one", "1:1", "private", "personal", "review",
            "feedback", "mentor", "coaching", "career"],
    "review": ["review", "retrospective", "retro", "post-mortem", "postmortem",
               "lessons", "analysis", "assessment", "evaluation"],
    "allhands": ["all-hands", "allhands", "town hall", "company", "monthly",
                 "quarterly", "presentation", "keynote"],
    "interview": ["interview", "screen", "hiring", "candidate", "recruit",
                  "onsite", "phone screen", "technical interview"],
}


def _parse_time(time_str):
    time_str = time_str.strip().upper()
    parts = re.match(r'(\d{1,2}):(\d{2})\s*(AM|PM)?', time_str)
    if not parts:
        parts = re.match(r'(\d{1,2})\s*(AM|PM)', time_str)
        if not parts:
            return None
        hour = int(parts.group(1))
        minute = 0
        suffix = parts.group(2)
    else:
        hour = int(parts.group(1))
        minute = int(parts.group(2))
        suffix = parts.group(3)

    if suffix == "PM" and hour != 12:
        hour += 12
    elif suffix == "AM" and hour == 12:
        hour = 0
    elif suffix is None and hour < 6:
        hour += 12

    return hour + minute / 60.0


def _normalize_to_utc(hour_float, timezone="UTC"):
    tz = timezone.upper().strip()
    offset = TIMEZONE_OFFSETS.get(tz, 0)
    utc_hour = (hour_float - offset) % 24
    return utc_hour


def _detect_meeting_type(agenda_text):
    if not agenda_text:
        return "general", 0.5

    agenda_lower = agenda_text.lower()
    scores = {}

    for mtype, keywords in MEETING_TYPE_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in agenda_lower)
        scores[mtype] = hits

    best = max(scores, key=scores.get) if any(scores.values()) else "general"
    total_hits = sum(scores.values())
    confidence = scores[best] / max(1, total_hits) if total_hits > 0 else 0.5

    return best, round(confidence, 2)


def _compute_buffer_score(slots, busy_slots):
    if not slots or not busy_slots:
        return 1.0

    scores = []
    for slot_start, slot_end in slots:
        min_gap = float("inf")
        for busy_start, busy_end in busy_slots:
            gap_before = slot_start - busy_end
            gap_after = busy_start - slot_end
            if gap_before > 0:
                min_gap = min(min_gap, gap_before)
            if gap_after > 0:
                min_gap = min(min_gap, gap_after)
        if min_gap == float("inf"):
            scores.append(1.0)
        else:
            scores.append(min(min_gap / 2.0, 1.0))

    return statistics.mean(scores) if scores else 1.0


class CalendarNegotiator:
    def __init__(self):
        self._meeting_durations = {
            "standup": 15,
            "workshop": 120,
            "1:1": 30,
            "review": 60,
            "allhands": 90,
            "interview": 45,
            "general": 30,
        }

    def negotiate_time(self, available_slots, preference):
        preference = preference.lower().strip()

        time_map = {
            "morning": (6, 12),
            "afternoon": (12, 17),
            "evening": (17, 21),
            "night": (21, 24),
            "early morning": (6, 9),
            "late morning": (9, 12),
            "early afternoon": (12, 14),
            "late afternoon": (14, 17),
            "early evening": (17, 19),
            "late evening": (19, 21),
        }

        pref_range = time_map.get(preference, (0, 24))

        candidates = []
        for slot in available_slots:
            t = _parse_time(slot)
            if t is not None and pref_range[0] <= t < pref_range[1]:
                candidates.append((t, slot))

        if not candidates:
            return available_slots[0] if available_slots else "No match found"

        candidates.sort(key=lambda x: x[0])
        return candidates[0][1]

    def detect_conflicts(self, slots):
        def parse_time(slot):
            return _parse_time(slot)

        parsed = [(parse_time(s), s) for s in slots]
        parsed = [(t, s) for t, s in parsed if t is not None]
        parsed.sort(key=lambda x: x[0])

        conflicts = []
        for i in range(len(parsed) - 1):
            diff = parsed[i + 1][0] - parsed[i][0]
            if diff < 0.5:
                conflicts.append({
                    "slot_a": parsed[i][1],
                    "slot_b": parsed[i + 1][1],
                    "gap_hours": round(diff, 2),
                })

        return conflicts

    def find_best_slot(self, available_slots, preference, busy_slots=None):
        if busy_slots is None:
            busy_slots = []

        busy_times = set()
        for bs in busy_slots:
            t = _parse_time(bs)
            if t is not None:
                busy_times.add(bs.strip().upper())

        preference = preference.lower().strip()
        time_map = {
            "morning": (6, 12),
            "afternoon": (12, 17),
            "evening": (17, 21),
            "night": (21, 24),
            "early morning": (6, 9),
            "late morning": (9, 12),
            "early afternoon": (12, 14),
            "late afternoon": (14, 17),
            "early evening": (17, 19),
            "late evening": (19, 21),
        }
        pref_range = time_map.get(preference, (0, 24))

        free_slots = []
        for slot in available_slots:
            slot_upper = slot.strip().upper()
            if slot_upper not in busy_times:
                t = _parse_time(slot)
                if t is not None and pref_range[0] <= t < pref_range[1]:
                    free_slots.append((t, slot))

        if not free_slots:
            all_free = []
            for slot in available_slots:
                slot_upper = slot.strip().upper()
                if slot_upper not in busy_times:
                    t = _parse_time(slot)
                    if t is not None:
                        all_free.append((t, slot))
            if all_free:
                all_free.sort(key=lambda x: x[0])
                return {
                    "best_slot": all_free[0][1],
                    "matched_preference": False,
                    "alternatives": [s for _, s in all_free[1:6]],
                }
            return {"best_slot": None, "matched_preference": False, "alternatives": []}

        free_slots.sort(key=lambda x: x[0])
        return {
            "best_slot": free_slots[0][1],
            "matched_preference": True,
            "alternatives": [s for _, s in free_slots[1:6]],
        }

    def optimize_timezone(self, attendee_times):
        if not attendee_times:
            return None

        utc_hours = []
        for attendee, time_str, tz in attendee_times:
            t = _parse_time(time_str)
            if t is not None:
                utc_hours.append((attendee, _normalize_to_utc(t, tz)))

        if not utc_hours:
            return None

        min_utc = min(h for _, h in utc_hours)
        max_utc = max(h for _, h in utc_hours)

        if max_utc - min_utc <= 8:
            spread = max_utc - min_utc
            avg_utc = statistics.mean([h for _, h in utc_hours])
            return {
                "feasible": True,
                "spread_hours": round(spread, 1),
                "suggested_utc_hour": round(avg_utc, 1),
                "attendee_local": [
                    (a, round((h - avg_utc) % 24, 1))
                    for a, h in utc_hours
                ],
            }

        best_slot = min_utc
        local_times = []
        for a, h in utc_hours:
            local = round((h - best_slot) % 24, 1)
            local_times.append((a, local))

        feasible = all(6 <= lt <= 22 for _, lt in local_times)

        return {
            "feasible": feasible,
            "spread_hours": round(max_utc - min_utc, 1),
            "suggested_utc_hour": round(best_slot, 1),
            "attendee_local": local_times,
            "note": "Large timezone spread; some attendees may be outside business hours",
        }

    def meeting_type_match(self, agenda):
        mtype, confidence = _detect_meeting_type(agenda)
        duration = self._meeting_durations.get(mtype, 30)

        return {
            "meeting_format": mtype,
            "confidence": confidence,
            "suggested_duration_minutes": duration,
        }

    def buffer_analysis(self, meeting_slots, busy_slots=None):
        if busy_slots is None:
            busy_slots = []

        parsed_meetings = []
        for slot in meeting_slots:
            t = _parse_time(slot)
            if t is not None:
                duration = 30 / 60.0
                for mtype, dur in self._meeting_durations.items():
                    if mtype in slot.lower():
                        duration = dur / 60.0
                        break
                parsed_meetings.append((t, t + duration, slot))

        parsed_meetings.sort(key=lambda x: x[0])

        gaps = []
        for i in range(len(parsed_meetings) - 1):
            gap = parsed_meetings[i + 1][0] - parsed_meetings[i][1]
            gaps.append({
                "between": (parsed_meetings[i][2], parsed_meetings[i + 1][2]),
                "gap_minutes": round(gap * 60, 1),
            })

        context_switches = 0
        for i in range(len(parsed_meetings) - 1):
            if parsed_meetings[i + 1][0] - parsed_meetings[i][1] < 5 / 60.0:
                context_switches += 1

        avg_gap = statistics.mean([g["gap_minutes"] for g in gaps]) if gaps else 0
        min_gap = min([g["gap_minutes"] for g in gaps]) if gaps else 0

        return {
            "num_meetings": len(parsed_meetings),
            "gaps": gaps,
            "avg_gap_minutes": round(avg_gap, 1),
            "min_gap_minutes": round(min_gap, 1),
            "context_switches": context_switches,
            "recommendation": (
                "Good spacing" if min_gap >= 10 else
                "Consider adding buffers between meetings" if min_gap >= 5 else
                "Very tight schedule; back-to-back meetings detected"
            ),
        }


if __name__ == "__main__":
    agent = CalendarNegotiator()
    print(agent.negotiate_time(["10:00 AM", "02:00 PM"], "morning"))
    print(agent.detect_conflicts(["10:00 AM", "10:15 AM", "02:00 PM", "02:30 PM"]))
    print(agent.find_best_slot(["10:00 AM", "02:00 PM", "03:00 PM"], "afternoon", ["10:00 AM"]))
