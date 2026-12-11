from app import extract, gemini, phone, safety


def test_phone_normalisation():
    assert phone.normalize("09123456789") == "+989123456789"
    assert phone.normalize("۰۹۱۲۳۴۵۶۷۸۹") == "+989123456789"
    assert phone.normalize("+98 912 345 6789") == "+989123456789"
    assert phone.normalize("0098 912 345 6789") == "+989123456789"
    for bad in (None, "", "abc", "123"):
        assert phone.normalize(bad) is None


def test_opt_out_detection_english_and_persian():
    for text in ["Please do not call me again", "don't call me anymore", "stop calling", "remove my number",
                 "دیگه زنگ نزنید", "لطفا تماس نگیرید", "شماره ام را حذف کنید"]:
        assert safety.is_opt_out(text), text
    for text in ["I like a Toyota", "call my neighbour", "can I pay by card"]:
        assert not safety.is_opt_out(text), text


def test_reply_guard_blocks_numbers_emails_links():
    for leaky in ["Call 09123456789 now", "write to me@example.com", "see https://x.ir", "card 1234 5678 9012 3456"]:
        reply, notes = safety.guard_reply(leaky)
        assert reply == safety.GUARD_REPLY and notes
    assert safety.guard_reply("Which car do you prefer?") == ("Which car do you prefer?", [])
    assert safety.guard_reply("")[0] == safety.GUARD_REPLY


def _t(*caller):
    return [{"role": "caller", "text": c} for c in caller]


def test_evidence_must_appear_in_what_the_caller_said():
    raw = {"intent": "prefer", "make": "Toyota", "body_type_or_model": "hybrid", "complete": True,
           "evidence": {"make": "Toyota", "body_type_or_model": "hybrid"}}
    out = extract.finalize(raw, _t("a hybrid please"), "09123456789")
    assert out["make"] is None and out["body_type_or_model"] == "hybrid"  # make had no support
    assert out["complete"] and any("make" in d for d in out["dropped"])


def test_prefer_without_grounded_car_becomes_unclear():
    raw = {"intent": "prefer", "make": "Toyota", "complete": True, "evidence": {}}
    out = extract.finalize(raw, _t("something nice"), "+989000000001")
    assert out["intent"] == "unclear" and not out["complete"] and out["make"] is None


def test_non_prefer_intents_keep_fields_empty():
    raw = {"intent": "unclear", "make": "Honda", "complete": True, "evidence": {"make": "honda"}}
    out = extract.finalize(raw, _t("honda?"), "+989000000001")
    assert out["make"] is None and out["evidence"] == {} and not out["complete"]


def test_opt_out_stores_opt_out_only():
    out = extract.finalize({"intent": "prefer", "make": "Kia", "complete": True, "evidence": {"make": "kia"}},
                           _t("kia. do not call me again"), "+989000000001", opt_out=True)
    assert out["intent"] == "opt-out" and out["make"] is None and not out["complete"]


def test_model_cannot_mark_incomplete_record_complete_or_vice_versa():
    raw = {"intent": "prefer", "make": "Kia", "complete": False, "evidence": {"make": "kia"}}
    assert not extract.finalize(raw, _t("kia"), "+989000000001")["complete"]


def test_write_gate_reasons():
    prefer = {"intent": "prefer", "complete": True}
    assert extract.write_gate(prefer, True) == (True, [])
    assert extract.write_gate(prefer, False)[0] is False
    assert extract.write_gate({"intent": "prefer", "complete": False}, True)[1] == ["record_not_complete"]
    assert extract.write_gate({"intent": "opt-out", "complete": False}, True)[1] == ["intent_is_opt_out"]


def test_gemini_contents_alternate_and_merge():
    turns = [{"role": "agent", "text": "Hi"}, {"role": "caller", "text": "yes"},
             {"role": "agent", "text": "A"}, {"role": "agent", "text": "B"}]
    contents = gemini.build_contents(turns)
    assert [c["role"] for c in contents] == ["user", "model", "user", "model"]
    assert contents[-1]["parts"][0]["text"] == "A\nB"


def test_extract_json_tolerates_fences_and_prose():
    assert gemini.extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert gemini.extract_json('Sure! {"a": 2} done') == {"a": 2}
    try:
        gemini.extract_json("no json here")
    except gemini.LLMError:
        return
    raise AssertionError("expected LLMError")


def test_socks_system_proxy_is_rewritten_to_socks5(monkeypatch):
    monkeypatch.delenv("GEMINI_PROXY", raising=False)
    monkeypatch.setattr("urllib.request.getproxies", lambda: {"socks": "socks://127.0.0.1:10808"})
    assert gemini.proxy_url() == "socks5://127.0.0.1:10808"
    monkeypatch.setattr("urllib.request.getproxies", lambda: {"https": "http://127.0.0.1:10809"})
    assert gemini.proxy_url() == "http://127.0.0.1:10809"
    monkeypatch.setenv("GEMINI_PROXY", "socks5://1.2.3.4:1")
    assert gemini.proxy_url() == "socks5://1.2.3.4:1"
    monkeypatch.delenv("GEMINI_PROXY")
    monkeypatch.setattr("urllib.request.getproxies", lambda: {})
    assert gemini.proxy_url() is None


def test_retry_delay_policy():
    assert gemini.retry_delay(404, None, 1) is None
    assert gemini.retry_delay(429, None, 1) == 15.0 and gemini.retry_delay(429, None, 2) == 30.0
    assert gemini.retry_delay(429, "7", 1) == 7.0 and gemini.retry_delay(503, "999", 1) == 90.0
    assert gemini.retry_delay(429, None, gemini.MAX_ATTEMPTS) is None
