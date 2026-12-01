from dataclasses import dataclass

from rehearsal.errors import require_fields, require_integer, require_text


@dataclass(frozen=True)
class CallDeclaration:
    cue: str
    phrase: str
    position: int
    digits: tuple[int, ...]

    def to_record(self):
        return {'cue': self.cue, 'phrase': self.phrase, 'position': self.position,
                'digits': list(self.digits)}


def _phrase_size(revision, voice, phrase):
    try:
        found = revision.find_phrase(phrase)
    except KeyError:
        return None
    if found.voice != voice:
        return None
    return found.size


def _parse_digits(value):
    if not isinstance(value, list) or not value:
        raise ValueError('invalid_calls')
    digits = []
    for digit in value:
        if type(digit) is not int or not 1 <= digit <= 9 or digit in digits:
            raise ValueError('invalid_calls')
        digits.append(digit)
    return tuple(digits)


def parse_calls(raw, score, revision):
    """Validate an issue payload's calls object and return {voice: declarations}.

    Every voice of the draft gets an entry; voices that declare nothing map to an
    empty tuple so short-number handouts can treat them as an empty table.
    """
    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise ValueError('invalid_calls')
    known = {voice.voice for voice in score.voices}
    declared = {}
    for voice, items in raw.items():
        if voice not in known or not isinstance(items, list):
            raise ValueError('invalid_calls')
        seen = set()
        declarations = []
        for item in items:
            require_fields(item, {'cue', 'phrase', 'position', 'digits'})
            cue = require_text(item['cue'], 'cue')
            if cue in seen:
                raise ValueError('invalid_calls')
            seen.add(cue)
            phrase = require_text(item['phrase'], 'phrase')
            position = require_integer(item['position'], 'position', 0)
            size = _phrase_size(revision, voice, phrase)
            if size is None or position > size:
                raise ValueError('invalid_calls')
            declarations.append(CallDeclaration(cue, phrase, position, _parse_digits(item['digits'])))
        declared[voice] = tuple(declarations)
    return declared
