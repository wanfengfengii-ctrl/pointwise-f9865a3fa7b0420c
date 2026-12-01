import unittest

from publication.calls import CallDeclaration
from rehearsal.callround import allocate
from rehearsal.errors import ConflictError
from tests.fixtures import WorkflowCase


def cue(name, phrase, position, digits):
    return {'cue': name, 'phrase': phrase, 'position': position, 'digits': digits}


def printed(record):
    return {row['cue']: row['digit'] for row in record['printed']}


class CallTests(WorkflowCase):
    def setUp(self):
        super().setUp()
        self.loaded = self.load()
        self.head = self.working()['phrases'][0]['phrase']
        self.alt = self.working('alto')['phrases'][0]['phrase']

    def issue_calls(self, calls, revision=None, draft='bridge'):
        return self.service.issue({'draft': draft, 'revision': revision or self.loaded['revision'], 'calls': calls})

    def long_handout(self, edition, voice='soprano', run='morning'):
        return self.service.handout({'run': run, 'voice': voice, 'issue': edition['issue']})

    def short_handout(self, edition, voice, request, run='morning'):
        return self.service.handout({'run': run, 'voice': voice, 'issue': edition['issue'], 'request': request})

    def open(self, run='morning'):
        return self.service.open_call_round({'run': run})

    def status(self, **query):
        return self.service.call_round(query)


class IssueDeclarationTests(CallTests):
    def test_calls_roundtrip(self):
        edition = self.issue_calls({'soprano': [cue('X', self.head, 3, [1, 2]), cue('Y', self.head, 0, [3])]})
        sheet = self.fixed(edition)
        self.assertEqual(
            [{'cue': 'X', 'phrase': self.head, 'position': 3, 'digits': [1, 2]},
             {'cue': 'Y', 'phrase': self.head, 'position': 0, 'digits': [3]}],
            sheet['calls'])
        self.assertEqual([], self.fixed(edition, 'alto')['calls'])
    def test_undeclared_and_old_sheets_read_empty(self):
        old = self.issue(self.loaded['revision'])
        self.assertEqual([], self.fixed(old)['calls'])
        declared = self.issue_calls({'soprano': [cue('X', self.head, 2, [1])]})
        self.assertEqual([], self.fixed(declared, 'alto')['calls'])
        self.assertEqual([], self.working()['calls'])

    def test_invalid_declarations_rejected_atomically(self):
        good = {'soprano': [cue('X', self.head, 2, [1])]}
        before = self.count_state()
        for calls in (
            {'tenor': [cue('X', self.head, 2, [1])]},
            {'soprano': [cue('X', 'missing', 0, [1])]},
            {'soprano': [cue('X', self.alt, 0, [1])]},
            {'soprano': [cue('X', self.head, 5, [1])]},
            {'soprano': [cue('X', self.head, 0, [1]), cue('X', self.head, 1, [2])]},
            {'soprano': [cue('X', self.head, 0, [])]},
            {'soprano': [cue('X', self.head, 0, [0])]},
            {'soprano': [cue('X', self.head, 0, [10])]},
            {'soprano': [cue('X', self.head, 0, [1, 1])]},
            {'soprano': [cue('X', self.head, 0, [True])]},
            {'soprano': [cue('X', self.head, 0, '1')]},
            [],
        ):
            with self.subTest(calls=calls):
                with self.assertRaises(ValueError):
                    self.issue_calls(calls)
        self.assertEqual(before, self.count_state())
        self.issue_calls(good)


class AllocateTests(unittest.TestCase):
    def declaration(self, name, digits, phrase='p', position=0):
        return CallDeclaration(name, phrase, position, tuple(digits))

    def paper(self, voice, rows, handout_id=1, issue=1, run='r'):
        return voice, {'handout_id': handout_id, 'run': run, 'voice': voice, 'issue': issue,
                       'request': f'{voice}-{handout_id}', 'printed': rows}

    def test_aliases_allows_same_cue_different_digits(self):
        papers = [self.paper('soprano', [{'cue': 'X', 'digit': 1, 'phrase': 'p', 'position': 0}])]
        chosen = allocate('aliases', [self.declaration('X', [2])], papers)
        self.assertEqual(2, chosen[0]['digit'])

    def test_digit_belongs_to_one_cue(self):
        papers = [self.paper('soprano', [{'cue': 'X', 'digit': 1, 'phrase': 'p', 'position': 0}])]
        with self.assertRaisesRegex(ConflictError, 'call_allocation_conflict'):
            allocate('aliases', [self.declaration('Y', [1])], papers)

    def test_common_pins_shared_digit(self):
        papers = [self.paper('soprano', [{'cue': 'X', 'digit': 1, 'phrase': 'p', 'position': 0}])]
        chosen = allocate('common', [self.declaration('X', [1, 2]), self.declaration('Y', [1, 2])], papers)
        self.assertEqual({'X': 1, 'Y': 2}, {row['cue']: row['digit'] for row in chosen})

    def test_common_rejects_different_digits_for_same_cue(self):
        papers = [self.paper('soprano', [{'cue': 'X', 'digit': 1, 'phrase': 'p', 'position': 0}]),
                  self.paper('alto', [{'cue': 'X', 'digit': 2, 'phrase': 'p', 'position': 0}], handout_id=2)]
        with self.assertRaisesRegex(ConflictError, 'call_digits_disagree'):
            allocate('common', [], papers)

    def test_shared_digit_cannot_denote_two_cues(self):
        papers = [self.paper('soprano', [{'cue': 'X', 'digit': 1, 'phrase': 'p', 'position': 0}]),
                  self.paper('alto', [{'cue': 'Y', 'digit': 1, 'phrase': 'p', 'position': 0}], handout_id=2)]
        with self.assertRaisesRegex(ConflictError, 'call_digits_disagree'):
            allocate('aliases', [], papers)

    def test_backtracks_to_avoid_duplicate(self):
        papers = []
        chosen = allocate('aliases', [self.declaration('P', [1, 2]), self.declaration('Q', [1])], papers)
        self.assertEqual([{'cue': 'P', 'digit': 2, 'phrase': 'p', 'position': 0},
                          {'cue': 'Q', 'digit': 1, 'phrase': 'p', 'position': 0}], list(chosen))

    def test_unsatisfiable(self):
        papers = [self.paper('soprano', [{'cue': 'X', 'digit': 1, 'phrase': 'p', 'position': 0}])]
        with self.assertRaisesRegex(ConflictError, 'call_allocation_conflict'):
            allocate('aliases', [self.declaration('Y', [1])], papers)


class RoundLifecycleTests(CallTests):
    def test_open_requires_open_run_without_handouts(self):
        with self.assertRaisesRegex(KeyError, 'unknown_run'):
            self.open()
        self.service.prepare_run('morning', 'bridge')
        edition = self.issue(self.loaded['revision'])
        self.long_handout(edition)
        with self.assertRaisesRegex(ConflictError, 'call_round_has_handouts'):
            self.open()
        self.assertEqual(0, self.count_state()['call_rounds'])
        other = self.issue(self.loaded['revision'])
        self.service.prepare_run('evening', 'bridge')
        opened = self.open('evening')
        self.assertEqual({'run': 'evening', 'policy': 'aliases'}, opened)
        self.assertEqual(opened, self.open('evening'))
        self.long_handout(other, 'alto', 'evening')
        self.assertEqual({'run': 'evening', 'policy': 'aliases',
                          'allocation_order': self.status(run='evening')['allocation_order'], 'current': []},
                         self.status(run='evening'))

    def test_handout_and_recall(self):
        self.service.prepare_run('morning', 'bridge')
        self.open()
        high = self.issue_calls({'soprano': [cue('X', self.head, 2, [1])]})
        first = self.short_handout(high, 'soprano', 'high')
        self.assertEqual({'X': 1}, printed(first))
        self.assertEqual(first, self.short_handout(high, 'soprano', 'high'))
        state = self.count_state()
        for change, error in (
            ({'voice': 'alto'}, 'request_arguments_changed'),
            ({'issue': 999}, 'request_arguments_changed'),
        ):
            with self.subTest(change=change):
                body = {'run': 'morning', 'voice': 'soprano', 'issue': high['issue'], 'request': 'high', **change}
                with self.assertRaisesRegex(ConflictError, error):
                    self.service.handout(body)
        self.assertEqual(state, self.count_state())
        self.assertEqual(first, self.service.call_handout({'handout_id': first['handout_id']}))
        with self.assertRaisesRegex(KeyError, 'unknown_call_handout'):
            self.service.call_handout({'handout_id': 999})
        self.assertEqual([first], self.status(run='morning')['current'])

    def test_cross_voice_aliases_and_preservation(self):
        self.service.prepare_run('morning', 'bridge')
        self.open()
        high = self.issue_calls({'soprano': [cue('X', self.head, 2, [1])]})
        first = self.short_handout(high, 'soprano', 'high')
        mixed = self.issue_calls({'alto': [cue('X', self.alt, 0, [2]), cue('Y', self.alt, 1, [1, 3])]})
        low = self.short_handout(mixed, 'alto', 'mixed')
        self.assertEqual({'X': 2, 'Y': 3}, printed(low))
        self.assertEqual('X', self.status(run='morning', digit='1')['cue'])
        self.assertEqual(2, len(self.status(run='morning', digit='1')['holders']))
        self.assertEqual('Y', self.status(run='morning', digit='3')['cue'])
        with self.assertRaisesRegex(KeyError, 'unknown_digit'):
            self.status(run='morning', digit='4')
        blocked = self.issue_calls({'alto': [cue('Y', self.alt, 1, [1]), cue('Z', self.alt, 2, [4])]})
        before = self.count_state()
        with self.assertRaisesRegex(ConflictError, 'call_allocation_conflict'):
            self.short_handout(blocked, 'alto', 'blocked')
        self.assertEqual(before, self.count_state())
        replacement = self.issue_calls({'alto': [cue('X', self.alt, 0, [2]), cue('Y', self.alt, 2, [4])]})
        third = self.short_handout(replacement, 'alto', 'replacement')
        self.assertEqual({'X': 2, 'Y': 4}, printed(third))
        self.assertEqual(first, self.service.call_handout({'handout_id': first['handout_id']}))
        self.assertEqual(1, printed(first)['X'])
        self.assertEqual([first, third], self.status(run='morning')['current'])

    def test_old_numbers_retire_after_new_issue(self):
        self.service.prepare_run('morning', 'bridge')
        self.open()
        mixed = self.issue_calls({'alto': [cue('X', self.alt, 0, [1, 2]), cue('Y', self.alt, 1, [3])]})
        low = self.short_handout(mixed, 'alto', 'mixed')
        self.assertEqual({'X': 1, 'Y': 3}, printed(low))
        moved = self.issue_calls({'alto': [cue('X', self.alt, 0, [2]), cue('Y', self.alt, 2, [3])]})
        second = self.short_handout(moved, 'alto', 'moved')
        self.assertEqual({'X': 2, 'Y': 3}, printed(second))
        with self.assertRaisesRegex(KeyError, 'unknown_digit'):
            self.status(run='morning', digit='1')
        holders = self.status(run='morning', digit='2')['holders']
        self.assertEqual([{'voice': 'alto', 'handout_id': second['handout_id'], 'issue': second['issue'],
                           'digit': 2, 'phrase': self.alt, 'position': 0}], holders)

    def test_closed_run_queries_and_closeout(self):
        self.service.prepare_run('morning', 'bridge')
        self.open()
        mixed = self.issue_calls({'alto': [cue('X', self.alt, 0, [1, 2]), cue('Y', self.alt, 1, [3])]})
        low = self.short_handout(mixed, 'alto', 'mixed')
        high = self.issue_calls({'soprano': [cue('X', self.head, 2, [1])]})
        first = self.short_handout(high, 'soprano', 'high')
        moved = self.issue_calls({'alto': [cue('X', self.alt, 0, [2]), cue('Y', self.alt, 2, [4])]})
        third = self.short_handout(moved, 'alto', 'replaced')
        summary = self.service.close({'run': 'morning'})
        self.assertEqual([1, 2, 3], [item['handout_id'] for item in summary['handouts']])
        self.assertEqual([low['handout_id'], first['handout_id'], third['handout_id']],
                         [item['handout_id'] for item in summary['handouts']])
        self.assertEqual({'X': 2, 'Y': 4}, printed(third))
        self.assertEqual(first, self.short_handout(high, 'soprano', 'high'))
        with self.assertRaisesRegex(ConflictError, 'run_closed'):
            self.short_handout(moved, 'alto', 'closed')
        self.assertEqual([first, third], self.status(run='morning')['current'])
        self.assertEqual('X', self.status(run='morning', digit='1')['cue'])
        self.assertEqual(summary, self.service.close({'run': 'morning'}))
        self.reopen()
        self.assertEqual(summary, self.service.close({'run': 'morning'}))
        self.assertEqual(first, self.service.call_handout({'handout_id': first['handout_id']}))

    def test_undeclared_voice_gets_empty_table(self):
        self.service.prepare_run('morning', 'bridge')
        self.open()
        edition = self.issue(self.loaded['revision'])
        empty = self.short_handout(edition, 'alto', 'plain')
        self.assertEqual([], empty['printed'])
        self.assertEqual([], self.status(run='morning')['current'][0]['printed'])
        with self.assertRaisesRegex(KeyError, 'unknown_digit'):
            self.status(run='morning', digit='1')

    def test_unknown_call_round(self):
        self.service.prepare_run('morning', 'bridge')
        with self.assertRaisesRegex(KeyError, 'unknown_call_round'):
            self.status(run='morning')
        with self.assertRaisesRegex(KeyError, 'unknown_call_round'):
            self.status(run='morning', digit='1')
        with self.assertRaisesRegex(KeyError, 'unknown_call_round'):
            self.service.handout({'run': 'morning', 'voice': 'soprano', 'issue': 1, 'request': 'x'})
