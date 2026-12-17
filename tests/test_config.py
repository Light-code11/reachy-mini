import pytest
from greeter.config import load_settings

def test_missing_key_raises():
    with pytest.raises(ValueError, match="OPENAI_API_KEY is not set"):
        load_settings({})

def test_blank_key_raises():
    with pytest.raises(ValueError, match="OPENAI_API_KEY is not set"):
        load_settings({"OPENAI_API_KEY": "   "})

def test_defaults_and_overrides():
    s = load_settings({"OPENAI_API_KEY": "sk-x", "GREETER_PORT": "9000"})
    assert s.realtime_model == "gpt-realtime" and s.server_port == 9000
    assert s.event_url == "https://luma.com/event/evt-ZLcgMdLTqHF8bK3"


def test_event_name_defaults_and_overrides():
    from greeter.config import load_settings
    assert load_settings({"OPENAI_API_KEY": "k"}).event_name == "Grokbot Community Meetup"
    assert load_settings({"OPENAI_API_KEY": "k", "EVENT_NAME": "Victor AI Showcase"}).event_name == "Victor AI Showcase"


def test_mode_defaults_to_greeter_and_accepts_translator():
    assert load_settings({"OPENAI_API_KEY": "k"}).mode == "greeter"
    assert load_settings({"OPENAI_API_KEY": "k", "REACHY_MODE": "Translator"}).mode == "translator"


def test_unknown_mode_is_rejected():
    with pytest.raises(ValueError, match="REACHY_MODE"):
        load_settings({"OPENAI_API_KEY": "k", "REACHY_MODE": "dancer"})


def test_compliment_mode():
    from greeter.config import load_settings
    assert load_settings({"OPENAI_API_KEY": "sk-x", "REACHY_MODE": "Compliment"}).mode == "compliment"


def test_roast_mode():
    assert load_settings({"OPENAI_API_KEY": "sk-x", "REACHY_MODE": "roast"}).mode == "roast"


def test_roast_level_defaults_to_savage_and_is_clamped():
    assert load_settings({"OPENAI_API_KEY": "sk-x"}).roast_level == 3
    assert load_settings({"OPENAI_API_KEY": "sk-x", "ROAST_LEVEL": "2"}).roast_level == 2
    assert load_settings({"OPENAI_API_KEY": "sk-x", "ROAST_LEVEL": "7"}).roast_level == 3


def test_mix_and_operator_modes():
    for mode in ("mix", "operator"):
        assert load_settings({"OPENAI_API_KEY": "sk-x", "REACHY_MODE": mode}).mode == mode
