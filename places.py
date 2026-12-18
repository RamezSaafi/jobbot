"""Where a job is, and whether you could work from there: country lists, remote wording, focus countries."""

import re
import unicodedata

import cvcompose
from settings import CFG

GULF_LOCAL_ONLY = re.compile(
    r"(?:valid|existing|current|transferable|own)\W+(?:\w+\W+){0,3}?(?:residen\w+|iqama|qid|emirates id|visa|work permit)\W+(?:\w+\W+){0,3}?(?:uae|qatar|saudi|ksa)"
    r"|(?:must|should|need to)\W+(?:be\W+)?(?:\w+\W+){0,3}?(?:based|located|residing|living)\W+(?:\w+\W+){0,2}?(?:uae|dubai|abu dhabi|qatar|doha|saudi|riyadh|jeddah|ksa)"
    r"|(?:candidates?|applicants?)\W+(?:\w+\W+){0,3}?(?:currently\W+)?(?:based|located|residing|living)\W+in\W+(?:the\W+)?(?:uae|dubai|qatar|doha|saudi|riyadh|ksa)"
    r"|local candidates only|residents? only|already (?:in|residing in|located in) (?:the )?(?:uae|qatar|saudi)",
    re.I,
)  # Gulf postings that want someone already holding a local residence permit
# fmt: off
LOCATION_HINTS = ("remote", "gdynia", "limerick", "szeged", "murcia", "trondheim", "stavanger", "aalborg", "odense", "tartu", "debrecen", "ostrava", "europe", "emea", "france", "paris", "lyon", "toulouse", "marseille", "bordeaux", "nantes", "lille", "germany",
    "deutschland", "berlin", "munich", "münchen", "hamburg", "frankfurt", "köln", "cologne", "stuttgart", "düsseldorf", "netherlands",
    "amsterdam", "rotterdam", "utrecht", "eindhoven", "the hague", "sweden", "stockholm", "gothenburg", "göteborg", "malmö", "uppsala",
    "finland", "helsinki", "espoo", "tampere", "belgium", "brussels", "antwerp", "ghent", "leuven", "hannover", "hanover", "leipzig",
    "dresden", "nuremberg", "portugal", "lisbon", "porto", "spain", "madrid", "barcelona", "valencia", "ireland", "dublin", "italy", "milan",
    "rome", "austria", "vienna", "denmark", "copenhagen", "aarhus", "norway", "oslo", "poland", "warsaw", "krakow", "wroclaw", "czech",
    "prague", "brno", "lithuania", "vilnius", "kaunas", "estonia", "tallinn", "latvia", "riga", "switzerland", "zurich", "luxembourg",
    "romania", "bucharest", "cluj", "hungary", "budapest", "greece", "athens", "slovakia", "bratislava", "croatia", "zagreb", "bulgaria",
    "sofia", "freiburg", "bonn", "karlsruhe", "delft", "schiphol", "den haag", "leiden", "groningen", "breda", "tilburg", "haarlem",
    "almere", "nijmegen", "arnhem", "maastricht", "enschede", "amersfoort", "zwolle", "apeldoorn", "hilversum", "utrecht", "rennes",
    "strasbourg", "nice", "montpellier", "grenoble", "sophia antipolis", "nancy", "metz", "rouen", "dijon", "clermont-ferrand", "tours",
    "angers", "reims", "brest", "aix-en-provence", "villeneuve-d'ascq", "boulogne-billancourt", "la défense", "issy-les-moulineaux",
    "saint-denis", "nanterre", "levallois", "aachen", "bochum", "dortmund", "essen", "bremen", "mannheim", "heidelberg", "darmstadt",
    "mainz", "wiesbaden", "münster", "kiel", "rostock", "jena", "erfurt", "regensburg", "augsburg", "ulm", "saarbrücken", "potsdam",
    "magdeburg", "chemnitz", "paderborn", "kassel", "würzburg", "ingolstadt", "wolfsburg", "bielefeld", "osnabrück", "oldenburg", "lübeck",
    "braunschweig", "göttingen", "walldorf", "garching", "linköping", "örebro", "västerås", "norrköping", "lund", "umeå", "jönköping",
    "karlstad", "sundsvall", "luleå", "skellefteå", "helsingborg", "oulu", "turku", "vantaa", "kuopio", "jyväskylä", "lahti", "liège",
    "liege", "namur", "mechelen", "brugge", "bruges", "charleroi", "kortrijk", "hasselt", "graz", "linz", "salzburg", "innsbruck", "geneva",
    "genève", "geneve", "lausanne", "basel", "bern", "lugano", "zug", "winterthur", "lucerne", "st. gallen", "malta", "valletta", "cyprus",
    "limassol", "nicosia", "ljubljana", "slovenia", "iceland", "reykjavik", "málaga", "malaga", "seville", "sevilla", "bilbao", "zaragoza",
    "braga", "coimbra", "turin", "torino", "bologna", "florence", "naples", "gdańsk", "gdansk", "poznań", "poznan", "łódź", "katowice",
    "timisoara", "timișoara", "iasi", "iași", "sibiu", "thessaloniki", "united kingdom", "london", "manchester", "edinburgh", "glasgow",
    "bristol", "cambridge, uk", "cambridge, england", "oxford", "leeds", "birmingham, uk", "birmingham, england", "belfast", "cardiff",
    "england", "scotland", "wales", "northern ireland", "newcastle upon", "sheffield", "nottingham", "liverpool", "reading, uk",
    "reading, england", "u.k.")
# fmt: on
GENERIC_REMOTE = ("remote", "global", "worldwide", "anywhere", "hybrid", "on-site", "onsite", "flexible")
# fmt: off
NON_EU_HINTS = ("united states", ", us", " us ", "usa", "u.s.", "new york", "san francisco", "california", "texas", "seattle", "boston",
    "austin", "chicago", "canada", "toronto", "united kingdom", "london", "uk", "india", "singapore", "australia", "japan", "tokyo",
    "brazil", "mexico", "israel", "dubai", "emea-excluded", "apac", "latam", "north america")
# fmt: on
FOCUS_PLACES = tuple(p for c in CFG["search"].get("focus_countries") or [] for p in cvcompose.COUNTRIES[c][0])
# fmt: off
UK_PLACES = ("united kingdom", "london", "manchester", "edinburgh", "glasgow", "bristol", "cambridge, uk", "cambridge, england", "oxford",
    "leeds", "birmingham, uk", "birmingham, england", "belfast", "cardiff", "england", "scotland", "wales", "northern ireland",
    "newcastle upon", "sheffield", "nottingham", "liverpool", "reading, uk", "reading, england", "u.k.")
# fmt: on


def is_uk(loc):
    loc = (loc or "").lower()
    return any(k in loc for k in UK_PLACES) or bool(re.search(r"\buk\b", loc))


# fmt: off
NA_PLACES = ("united states", "u.s.", "new york", "san francisco", "california", "texas", "seattle", "boston", "austin", "chicago",
    "los angeles", "washington", "denver", "atlanta", "miami", "massachusetts", "colorado", "virginia", "illinois", "oregon",
    "north carolina", "canada", "toronto", "vancouver", "montreal", "montréal", "ottawa", "calgary", "waterloo", "quebec", "ontario",
    "british columbia", "alberta")
# fmt: on
GULF_PLACES = ("qatar", "doha", "saudi", "riyadh", "jeddah", "dammam", "neom", "khobar", "united arab emirates", "dubai", "abu dhabi", "sharjah")
GULF_NATIONALS = re.compile(
    r"(?:saudi|emirati|qatari|uae|kuwaiti|omani|bahraini)\s+(?:nationals?|citizens?|only)(?:\s+only)?|saudi[sz]ation|nationals? only|citizens? only|gcc nationals?",
    re.I,
)


def is_na(loc):
    loc = (loc or "").lower()
    return any(k in loc for k in NA_PLACES) or bool(re.search(r"(?:^|[\s,(])(?:us|usa|ca)(?:$|[\s,)])", loc))


def is_gulf(loc):
    loc = (loc or "").lower()
    return any(k in loc for k in GULF_PLACES) or bool(re.search(r"(?:^|[\s,(])uae(?:$|[\s,)])", loc))


# fmt: off
AU_CITIES = ("australia", "sydney", "melbourne", "brisbane", "adelaide", "canberra", "gold coast", "hobart", "wollongong", "geelong",
    "new south wales", "queensland", "western australia", "south australia", "tasmania")
# fmt: on
AU_CITIZEN_ONLY = re.compile(
    r"australian\W+(?:citizens?|permanent\W+residen\w+|residen\w+|pr\b)|(?:citizens?|permanent\W+residen\w+)\W+(?:\w+\W+){0,3}?(?:of\W+)?(?:australia|new\W+zealand)\b"
    r"|\b(?:nv1|nv2)\b|(?:baseline|negative vetting|australian government|security)\W+(?:\w+\W+){0,2}?clearance|citizenship\W+(?:is\W+)?required",
    re.I,
)  # roles only open to citizens / permanent residents / cleared staff


def is_au(loc):
    """Australia: any Australian city or state, 'AU' as a country code. Perth (Scotland), Melbourne (Florida) and Newcastle (UK) are not Australia."""
    loc = (loc or "").lower()
    if "melbourne" in loc and re.search(r", fl\b|florida", loc) and "australia" not in loc:
        return False
    if any(k in loc for k in AU_CITIES):
        return True
    if re.search(r"\bperth\b", loc) and not re.search(r"scotland|\buk\b|united kingdom|england|ontario|canada", loc):
        return True
    return bool(re.search(r"(?:^|[,(]\s*)(?:au|aus)(?:\s*[:,)\-]|$)|, nsw\b|, qld\b|, wa, au", loc))


def plain(text):
    """'Zürich' -> 'zurich', 'Wrocław' -> 'wroclaw': city names are compared without accents too."""
    return "".join(c for c in unicodedata.normalize("NFKD", (text or "").lower().replace("ł", "l").replace("ø", "o")) if not unicodedata.combining(c))


def location_ok(loc):
    """True if the location is European, or only says something generic like 'Remote'. 'Vancouver remote' or 'Remote, US' are rejected."""
    loc = (loc or "").lower()
    if cvcompose.home_city(loc):
        return True  # your own cities (the Near you page of the dashboard)
    include_remote = CFG["search"].get("include_remote", False)  # False = relocation only: the job must be tied to a specific European place
    specific = [k for k in LOCATION_HINTS if k not in ("remote", "europe", "emea")]
    if any(k in loc for k in specific) or any(k in plain(loc) for k in specific) or is_uk(loc) or is_na(loc) or is_gulf(loc) or is_au(loc):
        return True  # an explicit European city/country wins over any stray non-EU hint
    if not include_remote:
        return False  # 'Remote', 'Remote, Global', 'Europe remote': no place to relocate to
    if any(k in loc for k in ("europe", "emea")):
        return True
    rest = loc
    for g in GENERIC_REMOTE:
        rest = rest.replace(g, "")
    return not re.sub(r"[\s,;/\-]+", "", rest)  # nothing left but filler words -> ambiguous remote, keep


REMOTE_WORD = re.compile(r"remote|work from home|anywhere|distributed|home[- ]?office|telework|télétravail", re.I)
EUROPE_WORD = re.compile(r"\b(europe|european|emea|eu|eea|eu-based|schengen)\b", re.I)


def remote_europe_with_help(r):
    """'Remote within Europe' roles are kept ONLY when the posting offers relocation or visa help (visa_signal 'offered'): otherwise there is nothing to move to."""
    if r["visa_signal"] != "offered":
        return False
    loc, text = (r["location"] or ""), (r["description"] or "")[:5000]
    if not REMOTE_WORD.search(loc + " " + text[:800]):
        return False
    if EUROPE_WORD.search(loc):
        return True  # 'Remote, Europe' / 'EMEA' / 'EU'
    if any(k in loc.lower() for k in NON_EU_HINTS):
        return False  # 'Remote, US' stays out
    generic = not re.sub(r"[\s,;/\-]+", "", re.sub("|".join(GENERIC_REMOTE), "", loc.lower()))
    return generic and bool(re.search(r"remote[^.]{0,80}(europe|\beu\b|emea|european)|(europe|\beu\b|emea|european)[^.]{0,60}remote", text, re.I))


WORLD_WORDS = re.compile(
    r"worldwide|world[- ]?wide|anywhere in the world|work from anywhere|\banywhere\b|any (?:country|location)|global(?:ly)?[- ](?:remote|team|hiring)|remote[- ]global|fully remote[^.]{0,40}(?:globally|worldwide)|hire (?:globally|worldwide|in \d+\+? countries)|international candidates|location[- ]independent|open to (?:candidates )?(?:worldwide|globally)",
    re.I,
)
AFRICA_WORDS = re.compile(r"\bemea\b", re.I)
RESTRICT = re.compile(
    r"(?:based|located|residing|reside|resident|living|live)\s+(?:in|within)\s+(?:the\s+)?(?:eu|eea|europe|european union|uk|united kingdom|us|usa|united states|canada|germany|france|spain|portugal|poland|netherlands|ireland|italy|latam|latin america|apac|asia|australia|india|brazil)\b"
    r"|\b(?:eu|eea|uk|us|usa)[- ]?(?:only|based|residents?)\b|\bonly (?:accepting|considering|hiring)[^.]{0,40}(?:from|in|based)\b"
    r"|(?:work authori[sz]ation|right to work|authori[sz]ed to work|eligible to work) (?:for|in) (?:the )?(?:us|u\.s\.|uk|eu|canada)\b|\b(?:us|usa|uk|eu|european) (?:citizens?|work (?:permit|authori[sz]ation))\b"
    r"|\bmust (?:be|reside|live)[^.]{0,30}(?:in|within) (?:the )?(?:us|usa|uk|eu|europe|canada)\b",
    re.I,
)


def remote_scope(r):
    """None if the job is not remote; else 'worldwide' (no country limit), 'unspecified' (just 'Remote': check the posting) or
    'restricted' (limited to Europe, the EU, the US ... where you do not live, so you could not take it)."""
    loc, text = (r["location"] or ""), (r["description"] or "")[:6000]
    if not (REMOTE_WORD.search(loc) or (not loc.strip() and REMOTE_WORD.search(text[:600]))):
        return None
    if AFRICA_WORDS.search(loc):
        return "worldwide"
    if WORLD_WORDS.search(loc) and not re.search(r"(?:excluding|except|not)\b", loc, re.I):
        return "worldwide"
    low = loc.lower()
    if (
        EUROPE_WORD.search(loc)
        or any(k in low for k in NON_EU_HINTS)
        or is_uk(low)
        or any(k in low for k in LOCATION_HINTS if k not in ("remote", "europe", "emea"))
    ):
        return "restricted"
    # fmt: off
    generic = {"remote", "remotely", "first", "fully", "work", "from", "home", "hybrid", "on", "site", "onsite", "full", "time", "part",
        "contract", "flexible", "global", "worldwide", "anywhere", "job", "jobs", "position", "role", "the", "in", "a", "wfh", "virtual",
        "distributed", "only", "friendly", "based", "office", "and", "or"}
    # fmt: on
    left = [w for w in re.findall(r"[a-zà-ÿ]+", low) if w not in generic]
    if 0 < len(left) <= 4 and len(loc) <= 40:
        return "restricted"  # 'Remote, Malaysia' / 'Kosovo remote': a named place the employer hires in
    if RESTRICT.search(text):
        return "restricted"
    if WORLD_WORDS.search(text[:3500]):
        return "worldwide"
    return "unspecified"


REGION_WORDS = {
    "na": r"united states|\busa\b|\bu\.s\.|\bus[- ]based\b|canada|canadian|toronto|vancouver|montreal|new york|san francisco|california|texas|austin|boston|seattle|chicago|bay area|silicon valley|delaware|colorado|\bnyc\b",
    "europe": r"united kingdom|\buk\b|london|germany|berlin|munich|france|paris|netherlands|amsterdam|spain|madrid|barcelona|portugal|lisbon|poland|warsaw|krak[oó]w|sweden|stockholm|finland|helsinki|ireland|dublin|italy|milan|estonia|tallinn|lithuania|vilnius|czech|prague|romania|bucharest|denmark|copenhagen|norway|oslo|switzerland|zurich|austria|vienna|belgium|brussels|cyprus|greece|athens|hungary|budapest|european union|\beu\b|north macedonia|serbia|bulgaria|croatia",
    "gulf": r"qatar|doha|saudi|riyadh|jeddah|\buae\b|united arab emirates|dubai|abu dhabi",
    "africa": r"\bafrica\b|african|nigeria|lagos|kenya|nairobi|south africa|cape town|johannesburg|egypt|cairo|morocco|casablanca|ghana|accra|tunisia|tunis\b|algeria|rwanda|kigali|uganda|ethiopia|senegal|\bmena\b|middle east|jordan|lebanon|ibadan|kuwait|bahrain|oman|iraq|iran|israel|turkey",
    "asia_pac": r"\bindia\b|indian|bangalore|bengaluru|mumbai|pakistan|philippines|manila|singapore|malaysia|indonesia|jakarta|vietnam|thailand|sri lanka|colombo|bangladesh|hong kong|china|japan|australia|australian|sydney|melbourne|new zealand|\bapac\b|southeast asia|asia[- ]pacific",
}
REGION_RE = {k: re.compile(v, re.I) for k, v in REGION_WORDS.items()}
CUE = re.compile(
    r"(?:based in|headquartered in|head office in|offices? in|founded in|located in|hq in|operat\w+ (?:from|in)|company from|team in)\s+(?:the\s+)?([A-Za-z .,]{3,40})",
    re.I,
)


def employer_region(r):
    """Where the EMPLOYER seems to be based, from the posting: 'na' (US/Canada), 'europe', 'africa', 'asia_pac' or None when the text does not say clearly."""
    text = " ".join([r["title"] or "", r["company"] or "", re.sub(r"\s+", " ", (r["description"] or "")[:5000])])
    score = {k: 0 for k in REGION_RE}
    for k, rx in REGION_RE.items():
        score[k] += min(len(rx.findall(text)), 4)
    for m in CUE.finditer(text):  # 'headquartered in Singapore': the strongest signal
        for k, rx in REGION_RE.items():
            if rx.search(m.group(1)):
                score[k] += 4
    best = sorted(score.items(), key=lambda kv: -kv[1])
    if best[0][1] >= 3 and best[0][1] >= best[1][1] * 1.5:
        return best[0][0]
    return None


def remote_region_ok(r):
    """Remote jobs: is the employer based in a region you accept (config search.remote_employer_regions)? Unknown counts as yes."""
    prefer = CFG["search"].get("remote_employer_regions")
    if not prefer:
        return True
    return employer_region(r) in (None, *prefer)


def remote_open(r):
    """Remote jobs you can do from home: worldwide or with no stated country limit (config search.remote_open)."""
    return bool(CFG["search"].get("remote_open")) and remote_scope(r) in ("worldwide", "unspecified") and remote_region_ok(r)


def remote_label(r):
    s = remote_scope(r)
    return {
        "worldwide": "REMOTE, open worldwide (you can work from home)",
        "unspecified": "REMOTE, no country stated (check the posting accepts your country)",
        "restricted": "remote but limited to a region you are not in",
    }.get(s, "")
