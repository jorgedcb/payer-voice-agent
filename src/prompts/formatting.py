from datetime import date

NATO_ALPHABET: dict[str, str] = {
    "a": "alpha",
    "b": "bravo",
    "c": "charlie",
    "d": "delta",
    "e": "echo",
    "f": "foxtrot",
    "g": "golf",
    "h": "hotel",
    "i": "india",
    "j": "juliett",
    "k": "kilo",
    "l": "lima",
    "m": "mike",
    "n": "november",
    "o": "oscar",
    "p": "papa",
    "q": "quebec",
    "r": "romeo",
    "s": "sierra",
    "t": "tango",
    "u": "uniform",
    "v": "victor",
    "w": "whiskey",
    "x": "xray",
    "y": "yankee",
    "z": "zulu",
}

_MIN_RANGE_RUN = 3


def digits(s: str) -> str:
    return "".join(ch for ch in s if "0" <= ch <= "9")


def phone_digits(s: str) -> str:
    number = digits(s)
    if len(number) == 11 and number[0] == "1":
        return number[1:]
    return number


def spell(s: str) -> str:
    return ", ".join(ch.upper() for ch in s if ch.isalpha())


def spoken_code(s: str) -> str:
    kept = "".join(ch for ch in s.upper() if ch.isalnum() or ch.isspace())
    return " ".join(kept.split()) or s.strip()


def speak_cpt_codes(codes: list[str]) -> str:
    unique = list(dict.fromkeys(code for code in codes if code))
    if not unique:
        return ""

    first_seen = {code: index for index, code in enumerate(unique)}
    ordered = sorted((code for code in unique if code.isdecimal()), key=int)

    runs: list[list[str]] = []
    for code in ordered:
        if runs and int(code) == int(runs[-1][-1]) + 1:
            runs[-1].append(code)
        else:
            runs.append([code])
    runs.extend([code] for code in unique if not code.isdecimal())

    runs.sort(key=lambda run: min(first_seen[code] for code in run))

    spoken: list[str] = []
    collapsed_any = False
    for run in runs:
        if len(run) >= _MIN_RANGE_RUN:
            spoken.append(f"{run[0]} to {run[-1]}")
            collapsed_any = True
        else:
            spoken.extend(run)
    if collapsed_any and len(spoken) > 1 and len(runs[-1]) < _MIN_RANGE_RUN:
        spoken[-1] = f"and {spoken[-1]}"
    return ", ".join(spoken)


_SPOKEN_PLACES = {
    "office": "office",
    "home": "home",
    "school": "school",
    "telehealth": "telehealth",
    "daycare": "daycare",
    "community": "community",
    "on_campus_outpatient_hospital": "on-campus outpatient hospital",
}


def speak_places(locations: list[str]) -> str:
    places = [
        spoken for place, spoken in _SPOKEN_PLACES.items() if place in locations
    ] or ["office"]
    if len(places) == 1:
        return places[0]
    if len(places) == 2:
        return " and ".join(places)
    return ", ".join(places[:-1]) + ", and " + places[-1]


IMAGING_SERVICE_TYPES = frozenset(
    {
        "mri_cat_scan",
        "diagnostic_medical",
        "diagnostic_x_ray",
        "mammogram_low_risk_patient",
    }
)

_SERVICE_LABELS = {
    "mental_health": "ABA therapy",
    "mental_health_provider_outpatient": "ABA therapy",
    "physical_therapy": "physical therapy",
    "occupational_therapy": "occupational therapy",
    "speech_therapy": "speech therapy",
    "mri_cat_scan": "diagnostic imaging",
    "diagnostic_medical": "diagnostic imaging",
    "diagnostic_x_ray": "diagnostic imaging",
    "mammogram_low_risk_patient": "mammography",
}


def service_label(service_type: str) -> str:
    return _SERVICE_LABELS[service_type]


def provider_specialty(service_type: str) -> str:
    return (
        "radiology"
        if service_type in IMAGING_SERVICE_TYPES
        else service_label(service_type)
    )


def date_digits(day: date) -> str:
    return f"{day:%m/%d/%Y}"


def date_words(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def us_date(s: str) -> str:
    try:
        return date_digits(date.fromisoformat(s))
    except ValueError:
        return s


def speak_date(s: str) -> str:
    try:
        return date_words(date.fromisoformat(s))
    except ValueError:
        return s
