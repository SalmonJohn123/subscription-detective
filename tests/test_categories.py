from app.core.categories import guess_category, normalize_category, service_candidates, suggest_from_keywords


def test_guess_known_services():
    assert guess_category("Netflix") == "Entertainment"
    assert guess_category("  SPOTIFY family ") == "Music"
    assert guess_category("Amazon Prime Video") == "Entertainment"
    assert guess_category("Amazon Prime") == "Shopping"


def test_guess_returns_none_when_unknown_or_ambiguous():
    assert guess_category("My Local Gym") is None
    assert guess_category("Amazon") is None          # music, shopping or video?


def test_service_candidates_for_partial_name():
    assert [s for s, _ in service_candidates("Amazon")] == ["amazon music", "amazon prime", "amazon prime video"]
    assert service_candidates("am") == []


def test_keyword_suggestions_prefer_specific_words():
    assert suggest_from_keywords("video game") == "Gaming"
    assert suggest_from_keywords("music app") == "Music"
    assert suggest_from_keywords("e-sports") == "Gaming"
    assert suggest_from_keywords("pet stuff") is None


def test_normalize_category():
    assert normalize_category("entertainment") == "Entertainment"
    assert normalize_category("video games") == "Gaming"
    assert normalize_category("pets") == "Pets"
    assert normalize_category("PETS", existing=["Pets"]) == "Pets"
    assert normalize_category("") == "Other"


def test_financial_news_services_are_news():
    from app.core.categories import service_candidates
    assert service_candidates("Seeking Alpha Premium") == [("seeking alpha", "News")]
    assert service_candidates("Motley Fool Stock Advisor") == [("motley fool", "News")]
    assert service_candidates("Microsoft 365") == [("microsoft 365", "Software")]   # "ft" is a whole word only
