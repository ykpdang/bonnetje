import json
import re
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"
LEGACY_DIR = Path(__file__).resolve().parents[2] / "legacy"
PRIVATE_STRINGS_FILE = LEGACY_DIR / "private_strings.txt"
TOKENS_FILE = LEGACY_DIR / "ah_tokens.json"

EMAIL = re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")
POSTCODE = re.compile(r"\b\d{4}\s?[A-Z]{2}\b")
AH_RECEIPT_ID = re.compile(r"AH[0-9a-f]{20,}")
FORBIDDEN_KEYS = ("memberId", "bonusCardId", "giftCards", "eftReceipt")


def fixture_texts() -> list[tuple[str, str]]:
    return [
        (str(path.relative_to(FIXTURES_DIR)), path.read_text(encoding="utf-8"))
        for path in sorted(FIXTURES_DIR.rglob("*"))
        if path.is_file()
    ]


def whole_word(text: str) -> re.Pattern[str]:
    return re.compile(rf"(?<!\w){re.escape(text)}(?!\w)", re.IGNORECASE)


def load_private_strings(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def private_string_problems(private: list[str], texts: list[tuple[str, str]]) -> list[str]:
    """Name each file and line holding a private string, without repeating the string."""
    patterns = [whole_word(text) for text in private if text]
    return [
        f"{name}: private string on line {text[: m.start()].count(chr(10)) + 1}"
        for name, text in texts
        for pattern in patterns
        if (m := pattern.search(text))
    ]


def test_fixtures_exist() -> None:
    assert fixture_texts()


def test_fixtures_have_no_personal_data() -> None:
    problems = []
    for name, text in fixture_texts():
        if EMAIL.search(text):
            problems.append(f"{name}: email address")
        postcodes = {m.group(0) for m in POSTCODE.finditer(text)} - {"1234AB"}
        if postcodes:
            problems.append(f"{name}: postcode {sorted(postcodes)}")
        if AH_RECEIPT_ID.search(text):
            problems.append(f"{name}: AH receipt id")
        for key in FORBIDDEN_KEYS:
            if f'"{key}"' in text:
                problems.append(f"{name}: key {key}")
    assert not problems, problems


def test_fixtures_have_no_private_strings() -> None:
    if not PRIVATE_STRINGS_FILE.exists():
        pytest.skip(f"{PRIVATE_STRINGS_FILE} is missing, so private strings cannot be checked")
    private = load_private_strings(PRIVATE_STRINGS_FILE)
    if TOKENS_FILE.exists():
        tokens = json.loads(TOKENS_FILE.read_text(encoding="utf-8"))
        private += [tokens.get("access_token") or "", tokens.get("refresh_token") or ""]
    problems = private_string_problems(private, fixture_texts())
    assert not problems, problems


def test_private_string_check_ignores_case_and_matches_whole_words(tmp_path: Path) -> None:
    private_file = tmp_path / "private_strings.txt"
    private_file.write_text("Fakestraat\nFakestad\n", encoding="utf-8")
    private = load_private_strings(private_file)
    texts = [
        ("upper.json", '{\n  "name": "FAKESTRAAT 12"\n}'),
        ("lower.json", '{"city": "fakestad"}'),
        ("longer_word.json", '{"title": "Fakestadse koekjes"}'),
    ]
    assert private_string_problems(private, texts) == [
        "upper.json: private string on line 2",
        "lower.json: private string on line 1",
    ]
