"""Tests for the SM-2 spaced repetition algorithm."""
from datetime import date, timedelta

import pytest

from app.sm2 import sm2


def test_first_correct_gives_one_day_interval():
    result = sm2(quality=4, repetitions=0, easiness_factor=2.5, interval=0)
    assert result["repetitions"] == 1
    assert result["interval"] == 1
    assert result["next_review_date"] == (date.today() + timedelta(days=1)).isoformat()


def test_second_correct_gives_six_day_interval():
    result = sm2(quality=4, repetitions=1, easiness_factor=2.5, interval=1)
    assert result["repetitions"] == 2
    assert result["interval"] == 6


def test_subsequent_interval_scaled_by_ef():
    result = sm2(quality=4, repetitions=2, easiness_factor=2.5, interval=6)
    assert result["interval"] == round(6 * 2.5)
    assert result["repetitions"] == 3


def test_failed_card_resets_repetitions_and_interval():
    result = sm2(quality=1, repetitions=5, easiness_factor=2.5, interval=30)
    assert result["repetitions"] == 0
    assert result["interval"] == 0
    assert result["next_review_date"] == date.today().isoformat()


def test_ef_increases_on_easy_response():
    before = 2.5
    result = sm2(quality=5, repetitions=1, easiness_factor=before, interval=1)
    assert result["easiness_factor"] > before


def test_ef_decreases_on_hard_response():
    before = 2.5
    result = sm2(quality=2, repetitions=1, easiness_factor=before, interval=1)
    # quality < 3 resets; ef still changes
    assert result["easiness_factor"] < before


def test_ef_floor_is_1_3():
    result = sm2(quality=0, repetitions=0, easiness_factor=1.3, interval=0)
    assert result["easiness_factor"] >= 1.3


def test_quality_3_is_passing_threshold():
    result = sm2(quality=3, repetitions=0, easiness_factor=2.5, interval=0)
    assert result["repetitions"] == 1
    assert result["interval"] == 1
