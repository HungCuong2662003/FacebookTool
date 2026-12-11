from epb.providers import (
    CATEGORY_ALL,
    CATEGORY_CUSTOM,
    CATEGORY_MAILBOX,
    CATEGORY_MESSAGING,
    CATEGORY_SOCIAL,
)
from epb.ui import (
    check_marker,
    empty_state_messages,
    normalize_add_category,
    profiles_for_opening,
    parse_facebook_import_lines,
    read_facebook_import_file,
    select_heading,
    search_placeholder_visible,
)
from epb.models import EmailProfile


def test_add_dialog_inherits_selected_category() -> None:
    assert normalize_add_category(CATEGORY_SOCIAL) == CATEGORY_SOCIAL
    assert normalize_add_category(CATEGORY_MESSAGING) == CATEGORY_MESSAGING
    assert normalize_add_category(CATEGORY_CUSTOM) == CATEGORY_CUSTOM


def test_add_dialog_uses_mailbox_when_all_or_invalid_is_selected() -> None:
    assert normalize_add_category(CATEGORY_ALL) == CATEGORY_MAILBOX
    assert normalize_add_category("invalid") == CATEGORY_MAILBOX


def test_empty_state_messages_reflect_group_and_search() -> None:
    assert empty_state_messages(CATEGORY_SOCIAL, "") == (
        "No Social Media profiles",
        "Click + Add to create a social media profile.",
    )
    assert empty_state_messages(CATEGORY_ALL, "gmail") == (
        "No matching profiles",
        "Try a different search term.",
    )


def test_search_placeholder_visibility() -> None:
    assert search_placeholder_visible("", False) is True
    assert search_placeholder_visible("", True) is False
    assert search_placeholder_visible("mail", False) is False

def test_profile_check_column_labels() -> None:
    assert check_marker(False) == "[ ]"
    assert check_marker(True) == "[x]"
    assert select_heading(("one", "two"), {"one"}) == "SELECT ALL"
    assert select_heading(("one", "two"), {"one", "two"}) == "CLEAR ALL"

def test_profiles_for_opening_prefers_checked_rows() -> None:
    profiles = [
        EmailProfile("1", "one", "a", "Facebook", "Social Media", "https://a", "c", "u", None),
        EmailProfile("2", "two", "b", "Facebook", "Social Media", "https://b", "c", "u", None),
    ]

    assert [profile.id for profile in profiles_for_opening(profiles, ("2",))] == ["2"]
    assert [profile.id for profile in profiles_for_opening(profiles, ("1",))] == ["1"]
    assert [profile.id for profile in profiles_for_opening(profiles, ())] == []


def test_facebook_import_parser_ignores_password_2fa_and_cookies() -> None:
    text = (
            "61551358268372 |Zzlwjkfe991zl |NJ4L 5OD2 IWMU SYZH IZ2W 6HML 7GEY 4AOZ |"
            "m_page_voice=61551358268372; xs=secret; c_user=61551358268372|"
            "Dungtcz82\\@hotmail.com|j2rBvb90f3|10/03/1997\n"
            "61551881819737 |pass|-|c_user=61551881819737|second@example.com\n"
            "////\n"
            "bad line"
        )

    profiles, errors = parse_facebook_import_lines(text)

    assert profiles == [
        {
            "display_name": "Dungtcz82@hotmail.com [2FA]",
            "email_address": "61551358268372",
            "provider": "Facebook",
            "category": CATEGORY_SOCIAL,
            "start_url": "https://www.facebook.com/",
        },
        {
            "display_name": "second@example.com [No 2FA]",
            "email_address": "61551881819737",
            "provider": "Facebook",
            "category": CATEGORY_SOCIAL,
            "start_url": "https://www.facebook.com/",
        }
    ]
    profile_text = " ".join(" ".join(profile.values()) for profile in profiles)
    assert "Zzlwjkfe991zl" not in profile_text
    assert "NJ4L 5OD2" not in profile_text
    assert "xs=secret" not in profile_text
    assert errors == ["Line 4: missing Facebook UID"]


def test_facebook_import_file_accepts_utf8_sig(tmp_path) -> None:
    path = tmp_path / "accounts.txt"
    path.write_text("\ufeff61551358268372|pass|-|cookie|mail@example.com", encoding="utf-8")

    assert read_facebook_import_file(path).startswith("61551358268372")
