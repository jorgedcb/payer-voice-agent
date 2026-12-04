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


def nato_spell(word: str) -> str:
    parts = [
        f"{ch.upper()} as in {NATO_ALPHABET[ch]}"
        for ch in word.lower()
        if ch in NATO_ALPHABET
    ]
    return ", ".join(parts)


PAUSE = " ... "

_DIGIT_WORDS = "zero one two three four five six seven eight nine".split()


def speak_digits(s: str) -> str:
    return ", ".join(_DIGIT_WORDS[int(ch)] for ch in s if ch.isdecimal())


def speak_phone(s: str) -> str:
    digits = [ch for ch in s if ch.isdecimal()]
    if len(digits) == 11 and digits[0] == "1":
        digits = digits[1:]
    return _speak_three_three_four(digits)


def speak_npi(s: str) -> str:
    return _speak_three_three_four([ch for ch in s if ch.isdecimal()])


def _speak_grouped(digits: list[str], sizes: tuple[int, ...]) -> str:
    if len(digits) != sum(sizes):
        return speak_digits("".join(digits))
    groups, start = [], 0
    for size in sizes:
        groups.append("".join(digits[start : start + size]))
        start += size
    return PAUSE.join(speak_digits(group) for group in groups)


def _speak_three_three_four(digits: list[str]) -> str:
    return _speak_grouped(digits, (3, 3, 4))


def speak_tax_id(s: str) -> str:
    return _speak_grouped([ch for ch in s if ch.isdecimal()], (2, 7))


_MIN_RANGE_RUN = 3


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
            spoken.append(f"{speak_digits(run[0])}{PAUSE}to {speak_digits(run[-1])}")
            collapsed_any = True
        else:
            spoken.extend(speak_code(code) for code in run)
    if collapsed_any and len(spoken) > 1 and len(runs[-1]) < _MIN_RANGE_RUN:
        spoken[-1] = f"and {spoken[-1]}"
    return PAUSE.join(spoken)


def speak_code(code: str) -> str:
    parts: list[str] = []
    for ch in code.lower():
        if ch in NATO_ALPHABET:
            parts.append(f"{ch.upper()} as in {NATO_ALPHABET[ch]}")
        elif ch.isdecimal():
            parts.append(_DIGIT_WORDS[int(ch)])
        elif ch == ".":
            parts.append("point")
    return ", ".join(parts)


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


_SERVICE_LABELS = {
    "mental_health": "ABA therapy",
    "mental_health_provider_outpatient": "ABA therapy",
    "physical_therapy": "physical therapy",
    "occupational_therapy": "occupational therapy",
    "speech_therapy": "speech therapy",
}


def service_label(service_type: str) -> str:
    return _SERVICE_LABELS[service_type]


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
