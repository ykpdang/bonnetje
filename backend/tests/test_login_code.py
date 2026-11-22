import pytest

from bonnetje.ah.login_code import NoCodeFound, find_login_code

CODE = "0f7179de-f743-4a09-99eb-83dfb184617f"
OTHER = "11111111-2222-3333-4444-555555555555"


def test_bare_code() -> None:
    assert find_login_code(f"  {CODE}\n") == CODE


def test_quoted_uppercase_code() -> None:
    assert find_login_code(f'"{CODE.upper()}"') == CODE


def test_appie_url() -> None:
    assert find_login_code(f"appie://login-exit?code={CODE}") == CODE


def test_url_encoded() -> None:
    assert find_login_code(f"appie%3A%2F%2Flogin-exit%3Fcode%3D{CODE}") == CODE


def test_rsc_body() -> None:
    body = (
        '1:"$Sreact.fragment"\n'
        '2:I["(app)/page",["chunk.js"],"default"]\n'
        f'0:{{"a":"$@1","digest":"NEXT_REDIRECT;replace;appie://login-exit?code={CODE};307;"}}\n'
    )
    assert find_login_code(body) == CODE


def test_last_code_wins() -> None:
    text = f"login-exit?code={OTHER} then login-exit?code={CODE}"
    assert find_login_code(text) == CODE


def test_no_code() -> None:
    with pytest.raises(NoCodeFound):
        find_login_code("hello")


def test_random_uuid_inside_text_ignored() -> None:
    with pytest.raises(NoCodeFound):
        find_login_code(f"some text {CODE} more text")
