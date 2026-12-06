"""Find and read lyric-aligned numbered scores from Jianpu Space."""

from collections import Counter
from html import unescape
import re
import unicodedata
from urllib.request import urlopen

from pypinyin import lazy_pinyin


CATALOG = "https://jianpu.space/zh-tw/songList"
LINK = re.compile(r'<a href="/zh-tw/songList/([0-9a-f]{24})">([^<]+)</a>')
SCORE = re.compile(r'<div\b[^>]*\bid="jianpuOut"[^>]*>(.*?)</div>', re.S)
KEY = re.compile(r"/key\(([A-Ga-g])([#b]?)(\d?)\)")
NOTE = re.compile(r"(?P<alter>#{1,2}|b{1,2}|n)?(?P<degree>[0-7-])(?P<octave>[',]*)(?P<length>-+|=*_?)?(?P<dots>\.{0,2})")
LYRIC = re.compile(r'"(?:[^"]|"")*"|[^\W\d_]+|[_*]|\s+|[^\w\s]', re.UNICODE)
HAN = re.compile(r"[\u3400-\u9fff]")
PITCH_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")


def _page(url):
    with urlopen(url, timeout=10) as response:
        return response.read(2_000_000).decode("utf-8")


def _catalog_matches(title, catalog):
    def fold(text):
        return unicodedata.normalize("NFKC", text).strip().casefold()

    entries = [(song_id, fold(unescape(name))) for song_id, name in LINK.findall(catalog)]
    wanted = fold(title)
    exact = [song_id for song_id, name in entries if name == wanted]
    if exact:
        return exact
    # The catalog uses Traditional Chinese titles.
    phonetic = lazy_pinyin(wanted)
    if not HAN.search(wanted):
        return []
    matches = [song_id for song_id, name in entries if len(name) == len(wanted)
               and lazy_pinyin(name) == phonetic]
    return matches if len(matches) == 1 else []


def _parse_notes(line, tonic, beat):
    for match in NOTE.finditer(line):
        alter, degree, octave, length, dots = match.groups()
        length = length or ""
        beats = (1 + len(length)) if length.startswith("-") else 0.5 ** (
            2 * length.count("=") + length.count("_")
        )
        seconds = beat * beats * (2 - 0.5 ** len(dots))
        if degree in "0-":
            yield degree, None, seconds
        else:
            pitch = tonic + (0, 2, 4, 5, 7, 9, 11)[int(degree) - 1]
            pitch += 12 * (octave.count("'") - octave.count(","))
            pitch += (alter or "").count("#") - (alter or "").count("b")
            yield degree, pitch, seconds


def _lyric_phrases(line):
    phrase = []
    for token in LYRIC.findall(line):
        if token.startswith('"') or token == "*":
            phrase.append("*")
        elif token == "_":
            phrase.append(token)
        elif token.isalpha():
            phrase.extend(token if all(HAN.fullmatch(char) for char in token) else ["*"])
        elif phrase:
            yield phrase
            phrase = []
    if phrase:
        yield phrase


def parse_chorus(score):
    """Find four or five adjacent lyric phrases and align them to timed notes."""
    notes, phrases = [], []
    tonic, beat = 60, 0.5
    for raw in score.splitlines():
        line = unicodedata.normalize("NFKC", raw).strip()
        key = KEY.fullmatch(line)
        if key:
            name, alter, octave = key.groups()
            tonic = 12 * (int(octave or 4) + 1) + PITCH_NAMES.index(name.upper())
            tonic += alter.count("#") - alter.count("b")
        elif re.fullmatch(r"bpm\s*\d+(?:\.\d+)?", line, re.I):
            bpm = float(line[3:])
            if 20 <= bpm <= 500:
                beat = 60 / bpm
        elif line.startswith("L:"):
            phrases.extend(_lyric_phrases(line[2:]))
        elif re.fullmatch(r"[0-7#bn',._=|:\-\s]+", line):
            notes.extend(_parse_notes(line, tonic, beat))

    onsets = [i for i, (degree, _, _) in enumerate(notes) if degree not in "0-"]
    segments = []
    cursor = 0
    for phrase in phrases:
        end = cursor + len(phrase)
        if end > len(onsets):
            break
        label = "".join(char for char in phrase if HAN.fullmatch(char))
        segments.append((label, phrase, cursor, end))
        cursor = end

    labels = [segment[0] for segment in segments]
    pairs = Counter(zip(labels, labels[1:]))
    options = []
    for start in range(len(segments)):
        for count in (5, 4):
            window = segments[start:start + count]
            if len(window) != count or any(
                len(label) < 3 or len(set(label)) < 2 or "*" in phrase
                for label, phrase, _, _ in window
            ):
                continue
            repetition = sum(pairs[a[0], b[0]] - 1 for a, b in zip(window, window[1:]))
            options.append((repetition, count, -start, window))
    if not options:
        return None
    window = max(options, key=lambda option: option[:3])[3]
    start, end = window[0][2], window[-1][3]
    tokens = (char for _, phrase, _, _ in window for char in phrase)
    groups = []
    for degree, pitch, seconds in notes[onsets[start]:onsets[end] if end < len(onsets) else len(notes)]:
        if degree == "0":
            groups.append(("SP", [(None, seconds)]))
        elif degree == "-":
            parts = groups[-1][1]
            last_pitch, last_seconds = parts[-1]
            parts[-1] = (last_pitch, last_seconds + seconds)
        else:
            char = next(tokens)
            if char == "_":
                if not groups or groups[-1][0] == "SP":
                    return None
                groups[-1][1].append((pitch, seconds))
            else:
                groups.append((char, [(pitch, seconds)]))
    while groups and groups[-1][0] == "SP":
        groups.pop()
    pitches = sorted(pitch for _, parts in groups for pitch, _ in parts if pitch is not None)
    shift = 12 * round((66 - pitches[len(pitches) // 2]) / 12)
    return {
        "lyrics": "".join(char for char, _ in groups),
        "notes": " | ".join(" ".join(
            "rest" if pitch is None else f"{PITCH_NAMES[(pitch + shift) % 12]}{(pitch + shift) // 12 - 1}"
            for pitch, _ in parts
        ) for _, parts in groups),
        "durations": " | ".join(" ".join(f"{seconds:.6f}" for _, seconds in parts)
                                  for _, parts in groups),
    }


def find_chorus(title):
    """Return the source URL and a DiffSinger input when the catalog has a score."""
    for song_id in _catalog_matches(title, _page(CATALOG)):
        url = f"{CATALOG}/{song_id}"
        match = SCORE.search(_page(url))
        if match:
            score = parse_chorus(unescape(match[1]))
            if score:
                return url, score
    return None
