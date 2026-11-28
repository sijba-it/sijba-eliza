"""The engine and the invoke contract. No network: registration is not exercised here."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import main  # noqa: E402


def test_same_text_same_reply():
    assert main.reply("I am sad") == main.reply("I am sad")


def test_i_am_reflects_pronouns():
    out = main.reply("I am worried about my job")
    assert "your job" in out and "worried" in out


def test_german_detected_and_reflected():
    assert main.language("Ich bin müde und mein Chef nervt") == "de"
    out = main.reply("Ich bin müde wegen meiner Arbeit")
    assert "müde" in out and "deiner arbeit" in out


def test_english_detected():
    assert main.language("I feel like nobody listens") == "en"


def test_fallback_when_no_rule_matches():
    assert main.reply("xyzzy plugh") in main.FALLBACK["en"]
    assert main.reply("blorp quux zonk ja") != ""  # a German hint without a rule still answers


def test_empty_text():
    assert main.reply("   ") == main.EMPTY["en"]


def test_invoke_answers_and_stops_the_pipeline():
    r = main.handle_invoke({"pipeline_text": "hello there"})
    assert r["continue"] is False
    assert r["respond"]["target"] == "source" and r["respond"]["text"]


def test_invoke_ignores_empty_messages():
    assert main.handle_invoke({"pipeline_text": "  "}) == {"continue": True}
    assert main.handle_invoke({}) == {"continue": True}


def test_registration_is_inbound_catch_all_by_default(monkeypatch):
    monkeypatch.setattr(main, "ELIZA_MATCH_SOURCES", [])
    body = main.registration_body()
    assert body["direction"] == "inbound" and body["id"] == "eliza"
    assert body["match"] == {"regex": "(?s).*"}


def test_registration_can_be_limited_to_sources(monkeypatch):
    monkeypatch.setattr(main, "ELIZA_MATCH_SOURCES", ["webhook:example"])
    assert main.registration_body()["match"] == {"source": ["webhook:example"]}
