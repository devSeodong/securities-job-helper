import pytest

from app.services.review.seats import (
    ROLES,
    TOTAL_SEATS,
    allocate_seats,
    rebuttal_candidates,
    seat_counts,
)


@pytest.mark.parametrize(
    "connected, expected",
    [
        (["gpt", "claude", "gemini"], {"gpt": 5, "claude": 5, "gemini": 5}),
        (["claude", "gemini"], {"claude": 8, "gemini": 7}),
        (["gemini"], {"gemini": 15}),
    ],
)
def test_seat_counts_follow_connected_models(connected, expected):
    seats = allocate_seats(connected)
    assert len(seats) == TOTAL_SEATS
    assert seat_counts(seats) == expected


def test_every_role_has_three_seats():
    seats = allocate_seats(["claude", "gemini"])
    for role in ROLES:
        assert sum(s.role == role for s in seats) == 3


def test_roles_are_spread_across_models():
    seats = allocate_seats(["claude", "gemini"])
    for role in ROLES:
        assert {s.model for s in seats if s.role == role} == {"claude", "gemini"}


def test_no_model_connected_raises():
    with pytest.raises(ValueError):
        allocate_seats([])


def test_unknown_model_raises():
    with pytest.raises(ValueError):
        allocate_seats(["claude", "llama"])


def test_rebuttal_prefers_other_model():
    seats = allocate_seats(["claude", "gemini"])
    raiser = next(s for s in seats if s.model == "claude")
    picked = rebuttal_candidates(seats, raiser)
    assert len(picked) == 2
    assert all(s.model == "gemini" for s in picked)
    assert len({s.role for s in picked}) == 2


def test_rebuttal_with_single_model_uses_other_roles():
    seats = allocate_seats(["gemini"])
    raiser = seats[0]
    picked = rebuttal_candidates(seats, raiser)
    assert len(picked) == 2
    assert all(s.role != raiser.role for s in picked)


def test_size_picks_first_seats_covering_roles_first():
    from app.services.review.seats import ROLES
    seats = allocate_seats(["claude", "gemini"], 5)
    assert len(seats) == 5 and {s.role for s in seats} == set(ROLES)       # 5명이면 다섯 역할이 하나씩
    assert {s.model for s in seats} == {"claude", "gemini"}
    assert len(allocate_seats(["claude"], 1)) == 2                          # 반박하려면 적어도 둘
    assert len(allocate_seats(["claude"], 99)) == 15
    assert [s.no for s in allocate_seats(["claude"], 3)] == [1, 2, 3]
