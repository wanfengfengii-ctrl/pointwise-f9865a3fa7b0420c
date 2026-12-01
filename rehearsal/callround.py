import json
from dataclasses import dataclass

from rehearsal.errors import ConflictError, require_text

CALL_POLICY = 'aliases'
ALLOCATION_ORDER = ('按声部声明顺序逐条选号，每条取候选号升序中当前未被占用且不与其他提示冲突的最小号；'
                    '若当前选择使后续声明无解则回退到下一个候选，最终取第一个完整解。')


@dataclass(frozen=True)
class CallRound:
    run: str
    policy: str
    allocation_order: str


class CallRoundStore:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        self.db.execute('''CREATE TABLE IF NOT EXISTS call_rounds (
            run TEXT PRIMARY KEY NOT NULL REFERENCES runs(run),
            policy TEXT NOT NULL CHECK (policy IN ('common', 'aliases')),
            allocation_order TEXT NOT NULL
        )''')
        self.db.execute('''CREATE TABLE IF NOT EXISTS call_handouts (
            handout_id INTEGER PRIMARY KEY REFERENCES handouts(handout_id),
            run TEXT NOT NULL REFERENCES call_rounds(run),
            voice TEXT NOT NULL,
            issue INTEGER NOT NULL REFERENCES editions(issue),
            request TEXT NOT NULL,
            record TEXT NOT NULL,
            UNIQUE (run, request)
        )''')

    def create(self, run, policy, allocation_order):
        self.db.execute('INSERT INTO call_rounds(run, policy, allocation_order) VALUES (?, ?, ?)',
                        (run, policy, allocation_order))
        return CallRound(run, policy, allocation_order)

    def get(self, run):
        row = self.db.execute('SELECT run, policy, allocation_order FROM call_rounds WHERE run = ?',
                              (run,)).fetchone()
        return None if row is None else CallRound(*row)

    def require(self, run):
        round = self.get(run)
        if round is None:
            raise KeyError('unknown_call_round')
        return round

    def append(self, record):
        self.db.execute(
            'INSERT INTO call_handouts(handout_id, run, voice, issue, request, record) VALUES (?, ?, ?, ?, ?, ?)',
            (record['handout_id'], record['run'], record['voice'], record['issue'], record['request'],
             json.dumps(record, ensure_ascii=False)),
        )

    def get_by_request(self, run, request):
        row = self.db.execute('SELECT record FROM call_handouts WHERE run = ? AND request = ?',
                              (run, request)).fetchone()
        return None if row is None else json.loads(row[0])

    def get_handout(self, handout_id):
        row = self.db.execute('SELECT record FROM call_handouts WHERE handout_id = ?', (handout_id,)).fetchone()
        if row is None:
            raise KeyError('unknown_call_handout')
        return json.loads(row[0])

    def list_for_run(self, run):
        rows = self.db.execute('SELECT record FROM call_handouts WHERE run = ? ORDER BY handout_id', (run,))
        return [json.loads(row[0]) for row in rows]

    def current_papers(self, run, parts, exclude=None):
        latest = {}
        for record in self.list_for_run(run):
            if record['voice'] == exclude:
                continue
            if parts.get(run, record['voice']).current_issue == record['issue']:
                latest[record['voice']] = record
        return sorted(latest.items(), key=lambda item: item[1]['handout_id'])


def _digit_owners(papers):
    owner, pinned = {}, {}
    for _, record in papers:
        for row in record['printed']:
            digit, cue = row['digit'], row['cue']
            if owner.setdefault(digit, cue) != cue:
                raise ConflictError('call_digits_disagree')
            pinned.setdefault(cue, set()).add(digit)
    return owner, pinned


def allocate(round_policy, declarations, papers):
    """Choose one candidate digit per declaration for the target voice.

    The in-hand numbers are a global map from digit to cue: a digit on any current
    paper may only denote one cue, so two cues can never claim the same number.
    In ``common`` mode a cue keeps the digit other parts already gave it; in
    ``aliases`` mode a cue may move to a per-part digit while every digit still
    denotes a single cue.
    """
    owner, pinned = _digit_owners(papers)
    if round_policy == 'common':
        for cue, digits in pinned.items():
            if len(digits) != 1:
                raise ConflictError('call_digits_disagree')

    options = {}
    for declaration in declarations:
        candidates = []
        for digit in sorted(declaration.digits):
            if round_policy == 'common' and declaration.cue in pinned:
                if digit not in pinned[declaration.cue]:
                    continue
            if owner.get(digit, declaration.cue) != declaration.cue:
                continue
            candidates.append(digit)
        if not candidates:
            raise ConflictError('call_allocation_conflict')
        options[declaration.cue] = candidates

    used = set()
    chosen = {}

    def solve(index):
        if index == len(declarations):
            return True
        declaration = declarations[index]
        for digit in options[declaration.cue]:
            if digit in used:
                continue
            used.add(digit)
            chosen[declaration.cue] = digit
            if solve(index + 1):
                return True
            used.remove(digit)
            del chosen[declaration.cue]
        return False

    if not solve(0):
        raise ConflictError('call_allocation_conflict')
    return tuple({'cue': declaration.cue, 'digit': chosen[declaration.cue],
                  'phrase': declaration.phrase, 'position': declaration.position}
                 for declaration in declarations)


def open_call_round(runs, rounds, handouts, run):
    rehearsal = runs.get(run)
    existing = rounds.get(run)
    if existing is not None:
        return {'run': existing.run, 'policy': existing.policy}
    if rehearsal.closed:
        raise ConflictError('run_closed')
    if handouts.list_for_run(run):
        raise ConflictError('call_round_has_handouts')
    created = rounds.create(run, CALL_POLICY, ALLOCATION_ORDER)
    return {'run': created.run, 'policy': created.policy}


def record_call_handout(runs, parts, editions, handouts, rounds, *, run, voice, issue, request):
    round = rounds.require(run)
    existing = rounds.get_by_request(run, request)
    if existing is not None:
        if existing['voice'] != voice or existing['issue'] != issue:
            raise ConflictError('request_arguments_changed')
        return existing

    rehearsal = runs.get(run)
    if rehearsal.closed:
        raise ConflictError('run_closed')
    parts.get(run, voice)
    edition = editions.get(issue)
    if edition.draft != rehearsal.draft:
        raise ConflictError('edition_for_other_draft')
    sheet = editions.get_voice_sheet(issue, voice)
    other_papers = rounds.current_papers(run, parts, exclude=voice)
    printed = list(allocate(round.policy, sheet.calls, other_papers))

    base = handouts.append(run, voice, issue)
    parts.set_current_issue(run, voice, issue)
    record = {'handout_id': base.handout_id, 'run': run, 'voice': voice, 'issue': issue,
              'request': request, 'printed': printed}
    rounds.append(record)
    return record


def call_status(rounds, parts, run, digit):
    round = rounds.require(run)
    papers = rounds.current_papers(run, parts)
    if digit is None:
        return {'run': run, 'policy': round.policy, 'allocation_order': round.allocation_order,
                'current': [record for _, record in papers]}
    cue = next((row['cue'] for _, record in papers for row in record['printed'] if row['digit'] == digit), None)
    if cue is None:
        raise KeyError('unknown_digit')
    holders = [{'voice': voice, 'handout_id': record['handout_id'], 'issue': record['issue'],
                'digit': row['digit'], 'phrase': row['phrase'], 'position': row['position']}
               for voice, record in papers for row in record['printed'] if row['cue'] == cue]
    return {'cue': cue, 'holders': holders}


def parse_digit(value):
    if isinstance(value, int) and not isinstance(value, bool):
        digit = value
    elif isinstance(value, str) and value.isascii() and value.isdecimal():
        digit = int(value)
    else:
        raise ValueError('invalid_digit')
    if not 1 <= digit <= 9:
        raise ValueError('invalid_digit')
    return digit


def parse_request(value):
    return require_text(value, 'request')
