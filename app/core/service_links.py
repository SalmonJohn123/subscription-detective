"""
Where to go to cancel a subscription.

For well-known services we link to the official account / subscription page.
If you are not signed in there, the site shows its sign-in page first and then
takes you to your account. When we are not sure of the exact account page we
link to the service's home page, which always has a sign-in button.

For names we do not know (including the made-up sample services), the link
searches the web for "how to cancel <name> subscription" instead.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote_plus

APPLE_SUBSCRIPTIONS = "https://apps.apple.com/account/subscriptions"
MICROSOFT_SERVICES = "https://account.microsoft.com/services"
AMAZON_PRIME = "https://www.amazon.com/gp/primecentral"

# service name (lowercase, as in categories.KNOWN_SERVICES) -> official page
SERVICE_PAGES: dict[str, str] = {
    # ---- Video ----
    "netflix": "https://www.netflix.com/cancelplan",
    "hulu": "https://secure.hulu.com/account",
    "disney+": "https://www.disneyplus.com/account",
    "disney plus": "https://www.disneyplus.com/account",
    "hbo max": "https://www.hbomax.com/",
    "paramount+": "https://www.paramountplus.com/account/",
    "paramount plus": "https://www.paramountplus.com/account/",
    "peacock": "https://www.peacocktv.com/",
    "apple tv": APPLE_SUBSCRIPTIONS,
    "apple tv+": APPLE_SUBSCRIPTIONS,
    "youtube premium": "https://www.youtube.com/paid_memberships",
    "youtube tv": "https://tv.youtube.com/",
    "prime video": AMAZON_PRIME,
    "amazon prime": AMAZON_PRIME,
    "amazon prime video": AMAZON_PRIME,
    "crunchyroll": "https://www.crunchyroll.com/",
    "discovery+": "https://www.discoveryplus.com/",
    "espn+": "https://www.espn.com/",
    "fubotv": "https://www.fubo.tv/",
    "sling tv": "https://www.sling.com/",
    "bilibili": "https://www.bilibili.com/",
    "iqiyi": "https://www.iqiyi.com/",
    "tencent video": "https://v.qq.com/",
    # ---- Music and audio ----
    "spotify": "https://www.spotify.com/account/",
    "apple music": APPLE_SUBSCRIPTIONS,
    "youtube music": "https://www.youtube.com/paid_memberships",
    "amazon music": "https://music.amazon.com/",
    "audible": "https://www.audible.com/account",
    "deezer": "https://www.deezer.com/",
    "pandora": "https://www.pandora.com/",
    "tidal": "https://account.tidal.com/",
    "soundcloud": "https://soundcloud.com/",
    "netease cloud music": "https://music.163.com/",
    "qq music": "https://y.qq.com/",
    # ---- Software and cloud ----
    "1password": "https://my.1password.com/",
    "adobe": "https://account.adobe.com/plans",
    "adobe creative cloud": "https://account.adobe.com/plans",
    "canva": "https://www.canva.com/",
    "chatgpt plus": "https://chatgpt.com/",
    "claude pro": "https://claude.ai/settings/billing",
    "dropbox": "https://www.dropbox.com/account/plan",
    "evernote": "https://www.evernote.com/",
    "expressvpn": "https://www.expressvpn.com/",
    "github copilot": "https://github.com/settings/copilot",
    "google one": "https://one.google.com/",
    "grammarly": "https://account.grammarly.com/",
    "icloud": APPLE_SUBSCRIPTIONS,
    "icloud+": APPLE_SUBSCRIPTIONS,
    "lastpass": "https://lastpass.com/",
    "linkedin learning": "https://www.linkedin.com/learning/",
    "medium": "https://medium.com/",
    "microsoft 365": MICROSOFT_SERVICES,
    "office 365": MICROSOFT_SERVICES,
    "onedrive": MICROSOFT_SERVICES,
    "nordvpn": "https://my.nordaccount.com/",
    "notion": "https://www.notion.so/",
    "slack": "https://slack.com/",
    "zoom": "https://zoom.us/billing",
    # ---- Gaming ----
    "apple arcade": APPLE_SUBSCRIPTIONS,
    "game pass": MICROSOFT_SERVICES,
    "xbox game pass": MICROSOFT_SERVICES,
    "ea play": "https://www.ea.com/ea-play",
    "geforce now": "https://www.nvidia.com/en-us/geforce-now/",
    "humble choice": "https://www.humblebundle.com/membership",
    "nintendo switch online": "https://accounts.nintendo.com/",
    "playstation plus": "https://www.playstation.com/",
    "ps plus": "https://www.playstation.com/",
    "ubisoft+": "https://www.ubisoft.com/",
    # ---- Health and fitness ----
    "apple fitness+": APPLE_SUBSCRIPTIONS,
    "calm": "https://www.calm.com/",
    "classpass": "https://classpass.com/",
    "fitbit premium": "https://www.fitbit.com/",
    "headspace": "https://www.headspace.com/",
    "myfitnesspal": "https://www.myfitnesspal.com/",
    "noom": "https://www.noom.com/",
    "peloton": "https://www.onepeloton.com/",
    "planet fitness": "https://www.planetfitness.com/",
    "strava": "https://www.strava.com/",
    # ---- Education and reading ----
    "babbel": "https://www.babbel.com/",
    "brilliant": "https://brilliant.org/",
    "chegg": "https://www.chegg.com/",
    "coursera": "https://www.coursera.org/",
    "coursera plus": "https://www.coursera.org/",
    "duolingo": "https://www.duolingo.com/",
    "kindle unlimited": "https://www.amazon.com/",
    "masterclass": "https://www.masterclass.com/",
    "scribd": "https://www.scribd.com/",
    "skillshare": "https://www.skillshare.com/",
    # ---- News ----
    "apple news+": APPLE_SUBSCRIPTIONS,
    "new york times": "https://myaccount.nytimes.com/",
    "nyt": "https://myaccount.nytimes.com/",
    "wall street journal": "https://customercenter.wsj.com/",
    "wsj": "https://customercenter.wsj.com/",
    "washington post": "https://www.washingtonpost.com/",
    "the economist": "https://www.economist.com/",
    # ---- Shopping and food ----
    "costco": "https://www.costco.com/",
    "walmart+": "https://www.walmart.com/plus",
    "instacart+": "https://www.instacart.com/",
    "uber one": "https://www.uber.com/",
    "doordash": "https://www.doordash.com/",
    "dashpass": "https://www.doordash.com/",
    "grubhub+": "https://www.grubhub.com/",
    "blue apron": "https://www.blueapron.com/",
    "hellofresh": "https://www.hellofresh.com/",
    "factor": "https://www.factor75.com/",
}


@dataclass(frozen=True)
class CancelLink:
    url: str
    official: bool        # True: the service's own site; False: a web search
    service: str | None   # which known service matched, e.g. "spotify"


def find_service(name: str) -> str | None:
    """The known service a subscription name refers to.
    Exact match first ("Spotify"), then the longest known name it starts with
    as whole words ("Spotify Family Plan" -> "spotify")."""
    key = " ".join(str(name or "").lower().split())
    if key in SERVICE_PAGES:
        return key
    matches = [service for service in SERVICE_PAGES if key.startswith(service + " ")]
    return max(matches, key=len) if matches else None


def cancel_link(name: str) -> CancelLink:
    service = find_service(name)
    if service:
        return CancelLink(SERVICE_PAGES[service], True, service)
    query = quote_plus(f"how to cancel {' '.join(str(name).split())} subscription")
    return CancelLink(f"https://duckduckgo.com/?q={query}", False, None)
