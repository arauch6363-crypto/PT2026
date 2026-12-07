"""Aufbau des Skills rennkarten-durchgang-neu: der ausführende Agent liest nur verdichtete Dateien, nie die Fallsammlung."""
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SKILL = REPO / ".claude" / "skills" / "rennkarten-durchgang-neu"


def test_fallsammlung_liegt_im_archiv():
    assert not (SKILL / "FAELLE.md").exists()
    assert (REPO / "docs" / "faelle_rennkarten_durchgang.md").exists()


def test_skill_verweist_auf_einsichten_nicht_auf_faelle():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    assert "EINSICHTEN.md" in text
    assert "faelle" not in text.lower()


def test_automatische_aufgabe_liest_einsichten_nicht_faelle():
    text = (REPO / "claude_projekt" / "aufgabe_durchgang.md").read_text(encoding="utf-8")
    assert "EINSICHTEN.md" in text
    assert "faelle" not in text.lower()


def test_einsichten_nennen_nur_gueltige_gewichte():
    text = (SKILL / "EINSICHTEN.md").read_text(encoding="utf-8")
    gewichte = re.findall(r"\*\*\[([^\]]+)\]\*\*", text)
    assert gewichte, "keine Gewichte in EINSICHTEN.md"
    # Gewicht, optional mit Vermerk „vorläufig“ (eine Einsicht aus einem Fall)
    assert {g.removesuffix(" · vorläufig") for g in gewichte} <= {"ausschlaggebend", "gewichtig", "leicht"}
