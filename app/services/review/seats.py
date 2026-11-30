"""모의 심사 자리 배치.

설계는 세 모델(GPT·Claude·Gemini) × 다섯 역할 = 15석이다.
실제 심사에는 설정에서 로그인된 모델만 앉고, 빠진 모델의 자리는 남은 모델이 나눠 맡는다.

- 3개 연결: 5 · 5 · 5
- 2개 연결: 8 · 7 (MODELS 순서상 앞 모델이 1석 더)
- 1개 연결: 15

역할이 한 모델에 몰리지 않도록 자리를 (역할, 회차) 순서로 돌아가며 모델에 배정한다.
"""

from __future__ import annotations

from dataclasses import dataclass

MODELS: tuple[str, ...] = ("gpt", "claude", "gemini")
ROLES: tuple[str, ...] = ("team_lead", "hr", "risk", "executive", "peer")
SEATS_PER_ROLE = 3
TOTAL_SEATS = len(ROLES) * SEATS_PER_ROLE  # 15
MIN_SEATS = 2   # 반박하려면 적어도 두 명


def clamp(n) -> int:
    try:
        n = int(n)
    except (TypeError, ValueError):
        return TOTAL_SEATS
    return max(MIN_SEATS, min(TOTAL_SEATS, n))


@dataclass(frozen=True)
class Seat:
    no: int  # 1..15
    role: str
    model: str


def allocate_seats(connected: list[str] | tuple[str, ...] | set[str], size: int = TOTAL_SEATS) -> list[Seat]:
    """연결된 모델로 size 석(2~15)을 채운다. 연결된 모델이 없으면 ValueError.
    자리는 (회차, 역할) 순서로 앞에서부터 잘라서, 5명 이상이면 다섯 역할이 다 앉고 모델도 돌아가며 앉는다."""
    active = [m for m in MODELS if m in set(connected)]
    unknown = set(connected) - set(MODELS)
    if unknown:
        raise ValueError(f"알 수 없는 모델: {sorted(unknown)}")
    if not active:
        raise ValueError("심사를 하려면 AI 모델을 하나 이상 로그인해야 해요.")

    seats: list[Seat] = []
    i = 0
    for _ in range(SEATS_PER_ROLE):
        for role in ROLES:
            seats.append(Seat(no=len(seats) + 1, role=role, model=active[i % len(active)]))
            i += 1
    return seats[:clamp(size)]


def seat_counts(seats: list[Seat]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for s in seats:
        counts[s.model] = counts.get(s.model, 0) + 1
    return counts


def rebuttal_candidates(seats: list[Seat], raised_by: Seat, k: int = 2) -> list[Seat]:
    """지적에 반박할 심사위원 k명.

    다른 모델의 심사위원을 먼저 고르고, 모델이 하나뿐이면 다른 역할의 심사위원으로 채운다.
    """
    others = [s for s in seats if s.no != raised_by.no]
    other_model = [s for s in others if s.model != raised_by.model]
    same_model_other_role = [s for s in others if s.model == raised_by.model and s.role != raised_by.role]
    pool = other_model + same_model_other_role

    picked: list[Seat] = []
    for s in pool:  # 역할이 겹치지 않게 먼저 고른다
        if len(picked) == k:
            break
        if all(p.role != s.role for p in picked):
            picked.append(s)
    for s in pool:  # 그래도 모자라면 남은 자리로 채운다
        if len(picked) == k:
            break
        if s not in picked:
            picked.append(s)
    return picked
