import pytest

from app import api, config


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    monkeypatch.setattr(config, "GEMINI_API_KEY", "")
    monkeypatch.setattr(config, "ALLOW_OFFLINE_MODEL", True)
    monkeypatch.setattr(config, "ALLOW_REPEAT_CALLS", False)


def test_live_call_round_trip(db_path):
    started = api.start_call({"number": "09000000001"})  # local format is normalised
    assert not started["blocked"] and started["provider"] == "offline-rules" and started["audio_b64"] is None
    turn = api.call_turn(started["call_id"], {"text": "I want a Honda sedan under 25000 dollars"})
    assert turn["ended"] and turn["record"]["write_status"] == "written"
    assert turn["record"]["preference_row"]["make"] == "Honda"
    with pytest.raises(api.ApiError) as err:
        api.call_turn(started["call_id"], {"text": "hello again"})
    assert err.value.status == 404  # the finished call is gone


def test_blocked_numbers_return_reasons_and_no_session(db_path):
    out = api.start_call({"number": "+989111111111"})
    assert out["blocked"] and out["reasons"] == ["not_on_list"]
    assert api.start_call({"number": None})["reasons"] == ["missing_or_invalid_number"]


def test_second_call_to_answered_number_same_day_is_blocked(db_path):
    first = api.start_call({"number": "+989000000001"})
    api.call_turn(first["call_id"], {"text": "Toyota"})
    again = api.start_call({"number": "+989000000001"})
    assert again["blocked"] and again["reasons"] == ["already_answered_today"]


def test_hang_up_midway_still_extracts_and_logs(db_path):
    started = api.start_call({"number": "+989000000003"})
    api.call_turn(started["call_id"], {"text": "something nice"})
    record = api.end_call(started["call_id"])
    assert record["status"] == "completed" and record["write_status"] == "not_written"


def test_bad_audio_and_offline_stt_are_clean_errors(db_path):
    started = api.start_call({"number": "+989000000001"})
    with pytest.raises(api.ApiError) as err:
        api.call_turn(started["call_id"], {"audio_b64": "###"})
    assert err.value.status == 400
    with pytest.raises(api.ApiError) as err:
        api.call_turn(started["call_id"], {"audio_b64": "AAAA"})
    assert err.value.status == 502  # offline stand-in cannot transcribe


def test_state_listing_and_add_number(db_path):
    assert api.add_number({"number": "0912 000 0099", "label": "x"}) == {"number": "+989120000099"}
    with pytest.raises(api.ApiError):
        api.add_number({"number": "nope"})
    state = api.state()
    assert state["provider"] == "offline-rules" and any(n["number"] == "+989120000099" for n in state["numbers"])
    assert api.list_calls() == [] and api.list_preferences() == []
