"""
Keeps subscription categories consistent, so the same kind of service is not
entered under many different names (Entertainment / movies / video ...).

Three layers:
  1. KNOWN_SERVICES: common subscription services -> category, used to
     suggest a category automatically from the subscription name
  2. STANDARD_CATEGORIES: a fixed list the user can pick from
  3. CATEGORY_KEYWORDS: when the user types a category, keywords are used
     to guess which standard category they mean
"""

from __future__ import annotations


# ============================================================
# 1. Standard categories as (name, description)
#    Entertainment / Software / Health must stay: the handout's sample
#    data uses these three.
# ============================================================
STANDARD_CATEGORIES = [
    ("Entertainment", "video streaming, TV, movies"),
    ("Music",         "music streaming, podcasts"),
    ("Gaming",        "video game services"),
    ("Software",      "apps, cloud storage, productivity, VPN, AI tools"),
    ("Health",        "fitness, gym, meditation, medical"),
    ("News",          "news, magazines, books, audiobooks"),
    ("Education",     "courses, language learning"),
    ("Shopping",      "shopping memberships"),
    ("Food",          "meal kits, food delivery"),
    ("Other",         "anything else"),
]

STANDARD_NAMES = [name for name, _ in STANDARD_CATEGORIES]


# ============================================================
# 2. Known services -> category (keys are lowercase for case-insensitive lookup)
#    No list can contain every service, so this is only a suggestion
#    that the user can decline.
# ============================================================
KNOWN_SERVICES = {
    # Fictional services from the handout's benchmark data (kept consistent with it)
    "streambox": "Entertainment", "newswire": "Entertainment",
    "clouddrive pro": "Software", "codevault": "Software",
    "gympass": "Health", "medapp": "Health",

    # Entertainment
    "netflix": "Entertainment", "hulu": "Entertainment", "disney+": "Entertainment",
    "disney plus": "Entertainment", "hbo max": "Entertainment", "prime video": "Entertainment",
    "amazon prime video": "Entertainment", "paramount+": "Entertainment",
    "paramount plus": "Entertainment", "peacock": "Entertainment", "apple tv": "Entertainment",
    "apple tv+": "Entertainment", "youtube premium": "Entertainment", "youtube tv": "Entertainment",
    "crunchyroll": "Entertainment", "espn+": "Entertainment", "sling tv": "Entertainment",
    "fubotv": "Entertainment", "discovery+": "Entertainment", "bilibili": "Entertainment",
    "iqiyi": "Entertainment", "tencent video": "Entertainment",

    # Music
    "spotify": "Music", "apple music": "Music", "youtube music": "Music",
    "amazon music": "Music", "tidal": "Music", "pandora": "Music", "deezer": "Music",
    "soundcloud": "Music", "qq music": "Music", "netease cloud music": "Music",

    # Gaming
    "xbox game pass": "Gaming", "game pass": "Gaming", "playstation plus": "Gaming",
    "ps plus": "Gaming", "nintendo switch online": "Gaming", "ea play": "Gaming",
    "ubisoft+": "Gaming", "apple arcade": "Gaming", "geforce now": "Gaming",
    "humble choice": "Gaming",

    # Software
    "microsoft 365": "Software", "office 365": "Software", "adobe creative cloud": "Software",
    "adobe": "Software", "dropbox": "Software", "google one": "Software", "icloud": "Software",
    "icloud+": "Software", "onedrive": "Software", "notion": "Software", "evernote": "Software",
    "1password": "Software", "lastpass": "Software", "nordvpn": "Software",
    "expressvpn": "Software", "chatgpt plus": "Software", "claude pro": "Software",
    "github copilot": "Software", "canva": "Software", "grammarly": "Software",
    "zoom": "Software", "slack": "Software",

    # Health
    "peloton": "Health", "strava": "Health", "headspace": "Health", "calm": "Health",
    "myfitnesspal": "Health", "noom": "Health", "fitbit premium": "Health",
    "apple fitness+": "Health", "classpass": "Health", "planet fitness": "Health",

    # News
    "new york times": "News", "nyt": "News", "washington post": "News",
    "wall street journal": "News", "wsj": "News", "the economist": "News",
    "medium": "News", "kindle unlimited": "News", "audible": "News", "scribd": "News",
    "apple news+": "News",
    # financial news and investment research
    "seeking alpha": "News", "bloomberg": "News", "financial times": "News", "ft": "News",
    "barron's": "News", "barrons": "News", "morningstar": "News", "motley fool": "News",
    "the information": "News",

    # Education
    "duolingo": "Education", "coursera": "Education", "coursera plus": "Education",
    "masterclass": "Education", "skillshare": "Education", "linkedin learning": "Education",
    "babbel": "Education", "brilliant": "Education", "chegg": "Education",

    # Shopping
    "amazon prime": "Shopping", "walmart+": "Shopping", "costco": "Shopping",

    # Food
    "hellofresh": "Food", "blue apron": "Food", "doordash": "Food", "dashpass": "Food",
    "uber one": "Food", "grubhub+": "Food", "instacart+": "Food", "factor": "Food",
}


# ============================================================
# 3. Keywords -> standard category, used to interpret what the user types.
#    Example: "video game" contains "game", so we suggest Gaming.
# ============================================================
CATEGORY_KEYWORDS = {
    "game": "Gaming", "gaming": "Gaming", "esport": "Gaming", "videogame": "Gaming",
    "music": "Music", "song": "Music", "podcast": "Music", "radio": "Music",
    "movie": "Entertainment", "film": "Entertainment", "tv": "Entertainment",
    "anime": "Entertainment", "series": "Entertainment",
    "cloud": "Software", "storage": "Software", "vpn": "Software", "ai": "Software",
    "productivity": "Software", "software": "Software",
    "fitness": "Health", "gym": "Health", "workout": "Health",
    "meditation": "Health", "medical": "Health", "wellness": "Health", "health": "Health",
    "cycling": "Health", "running": "Health", "yoga": "Health", "nutrition": "Health",
    "password": "Software", "antivirus": "Software",
    "news": "News", "magazine": "News", "book": "News", "reading": "News", "newspaper": "News",
    "learn": "Education", "course": "Education", "language": "Education",
    "school": "Education", "study": "Education", "education": "Education",
    "shop": "Shopping", "delivery": "Food",
    "food": "Food", "meal": "Food", "grocery": "Food", "restaurant": "Food",
}

# Generic words: only used when no more specific keyword is found.
# Example: "video game" contains both "video" and "game"; the more specific
# "game" should win -> Gaming.
GENERIC_KEYWORDS = {
    "video": "Entertainment", "stream": "Entertainment", "show": "Entertainment",
    "fun": "Entertainment", "app": "Software", "tool": "Software", "store": "Shopping",
}


# ============================================================
# Functions
# ============================================================
def guess_category(service_name):
    """
    Guess a category from a subscription name when there is exactly one
    possibility. Returns None if unknown or ambiguous ("Amazon").
    "Netflix" -> "Entertainment"; "Spotify Family" -> "Music"
    """
    categories = {category for _, category in service_candidates(service_name)}
    if len(categories) == 1:
        return categories.pop()
    return None


def normalize_category(text, existing=()):
    """
    Turn free text into a consistent category name, without asking anyone
    (used by the CSV and email importers):
      - same as a standard or existing category, ignoring case -> that spelling
      - matches a keyword ("video games") -> the standard category ("Gaming")
      - otherwise -> the text with its first letter capitalized
    """
    text = " ".join(str(text or "").split())
    if not text:
        return "Other"
    match = match_category(text, list(STANDARD_NAMES) + list(existing))
    if match is not None:
        return match
    suggestion = suggest_from_keywords(text)
    if suggestion is not None:
        return suggestion
    return text[0].upper() + text[1:]


def service_candidates(service_name):
    """
    Find the known services a name might refer to. Returns [(service, category), ...].
      - Exact match: "Netflix" -> [("netflix", "Entertainment")]
      - Only the beginning of a name: "Amazon" -> amazon music / amazon prime /
        amazon prime video are all returned, because "Amazon" alone could be
        a shopping membership, video streaming or music
      - Unknown: returns []
    """
    if not isinstance(service_name, str):
        return []
    name = service_name.strip().lower()

    # Case 1: recognized directly, so return just that service
    for key in sorted(KNOWN_SERVICES, key=len, reverse=True):
        if name == key or name.startswith(key + " "):
            return [(key, KNOWN_SERVICES[key])]

    # Case 2: the input is the first word(s) of some known services
    # (at least 3 letters, so that "a" does not match half the list)
    if len(name) < 3:
        return []
    matches = []
    for key in sorted(KNOWN_SERVICES):
        if key.startswith(name + " "):
            matches.append((key, KNOWN_SERVICES[key]))
    return matches


def match_category(text, options):
    """Return the option equal to text (case-insensitive), spelled as in options; None if none."""
    target = text.strip().lower()
    for option in options:
        if option.lower() == target:
            return option
    return None


def _find_keyword(words, keywords):
    """Look for a keyword in words: exact matches first, then prefixes (plurals, word forms)."""
    for word in words:
        if word in keywords:                                # "game" == "game"
            return keywords[word]
    for word in words:
        for keyword, category in keywords.items():
            # "games" starts with "game", "movies" starts with "movie"
            if len(keyword) >= 3 and word.startswith(keyword):
                return category
    return None


# ============================================================
# 4. Short descriptions found online ("video streaming service") -> category.
#    The description must sound like a product or service, so that a name that
#    also means something else ("Nebula": "genus of insects") is not misread.
# ============================================================
SERVICE_WORDS = (
    "service", "software", "app", "application", "platform", "website", "site", "streaming",
    "game", "subscription", "magazine", "newspaper", "network", "podcast", "tool", "program",
    "company", "brand", "provider", "membership", "channel", "manager", "library",
)


def category_from_description(description):
    """
    A standard category from a one-line description of a service, or None.
    "video streaming service" -> "Entertainment"; "project management software" -> "Software";
    "genus of insects" -> None (does not describe a service)
    """
    if not isinstance(description, str) or not description.strip():
        return None
    words = "".join(ch if ch.isalnum() else " " for ch in description.lower()).split()
    # Whole words or plurals only: "apps" counts, "apple" does not
    if not any(word in SERVICE_WORDS or (word.endswith("s") and word[:-1] in SERVICE_WORDS) for word in words):
        return None
    return suggest_from_keywords(description)


def suggest_from_keywords(text):
    """Guess a standard category from keywords. "video game" -> "Gaming"; None if no guess."""
    # Drop hyphens ("e-sports" -> "esports"), turn other punctuation into spaces, then split into words
    cleaned = ""
    for ch in text.lower():
        if ch == "-":
            continue
        cleaned += ch if ch.isalnum() else " "
    words = cleaned.split()

    # Try specific keywords first, then fall back to generic ones
    result = _find_keyword(words, CATEGORY_KEYWORDS)
    if result is None:
        result = _find_keyword(words, GENERIC_KEYWORDS)
    return result
