import argparse
import json
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

from rehearsal.server import RehearsalHTTPServer
from rehearsal.service import RehearsalService
from tests.fixtures import sample
from tests.test_http import HttpClient


RUN = 'mixed'


@contextmanager
def serving(database):
    service = RehearsalService(database)
    service.initialize()
    with RehearsalHTTPServer(service, 0) as server:
        worker = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        worker.start()
        try:
            yield service, HttpClient(server.server_port)
        finally:
            server.shutdown()
            worker.join()


def send(client, path, body=None, *, status=200, **query):
    actual, result = client.send(client.prepare(path, body, **query))
    assert actual == status, (path, status, actual, result)
    return result


def cue(name, phrase, position, digits):
    return {'cue': name, 'phrase': phrase, 'position': position, 'digits': digits}


def fixture(client):
    loaded = send(client, '/load', sample())
    draft = loaded['draft']
    first = {'draft': draft, 'revision': loaded['revision']}
    before = send(client, '/issue', first)['issue']
    head = send(client, '/read', issue=before, voice='soprano')['phrases'][0]['phrase']
    edit = send(client, '/edit', {'draft': draft, 'parent': first['revision'], 'kind': 'split',
                                  'phrase': head, 'position': 2})
    next_issue = {'draft': draft, 'revision': edit['revision']}
    after = send(client, '/issue', next_issue)['issue']
    right = send(client, '/read', issue=after, voice='soprano')['phrases'][1]['phrase']
    low = send(client, '/read', issue=after, voice='alto')['phrases'][0]['phrase']
    plans = {
        'high': {**first, 'calls': {'soprano': [cue('X', head, 2, [1])]}},
        'mixed': {**next_issue, 'calls': {'alto': [cue('X', low, 0, [2]), cue('Y', low, 1, [1, 3])]}},
        'replacement': {**next_issue, 'calls': {'alto': [cue('X', low, 0, [1]), cue('Y', low, 2, [4])]}},
        'blocked': {**next_issue, 'calls': {'alto': [cue('Y', low, 1, [1])]}},
        'shift': {**next_issue, 'calls': {'soprano': [cue('X', right, 0, [1])]}},
        'matching': {**next_issue, 'calls': {'soprano': [cue('X', right, 0, [1, 2]), cue('Y', right, 1, [1])]}},
    }
    return before, after, plans


def ordinary(service, client, before, after):
    service.prepare_run('ordinary', 'bridge')
    handouts = [send(client, '/handout', {'run': 'ordinary', 'voice': voice, 'issue': issue})
                for voice, issue in (('soprano', before), ('alto', after))]
    assert send(client, '/close', {'run': 'ordinary'})['handouts'] == handouts
    return handouts


def printed(handout):
    return {row['cue']: row['digit'] for row in handout['printed']}


def check_call(client, digit, name, *handouts):
    fields = ('voice', 'handout_id', 'issue', 'digit', 'phrase', 'position')
    result = send(client, '/call-round', run=RUN, digit=digit)
    assert result['cue'] == name, result
    expected = []
    for handout in handouts:
        row = next(row for row in handout['printed'] if row['cue'] == name)
        record = {**handout, **row}
        expected.append(tuple(record[key] for key in fields))
    actual = sorted(tuple(row[key] for key in fields) for row in result['holders'])
    assert actual == sorted(expected), result


def exercise(service, client, plans):
    service.prepare_run(RUN, 'bridge')
    send(client, '/call-round', {'run': RUN})
    info = send(client, '/call-round', run=RUN)
    policy = info['policy']
    assert policy in {'common', 'aliases'} and info['allocation_order']

    def paper(key, voice, *, status=200, run=RUN):
        plan = plans[key]
        edition = send(client, '/issue', plan)['issue']
        sheet = send(client, '/read', issue=edition, voice=voice)
        declarations = [cue(row['cue'], row['phrase'], row['position'], sorted(row['digits']))
                        for row in sheet['calls']]
        assert sorted(declarations, key=lambda row: row['cue']) == plan['calls'][voice], sheet
        body = {'run': run, 'voice': voice, 'issue': edition, 'request': key}
        handout = send(client, '/handout', body, status=status)
        if status == 200:
            assert handout['issue'] == edition and handout['voice'] == voice, handout
            actual = sorted((row['cue'], row['phrase'], row['position']) for row in handout['printed'])
            expected = sorted((row['cue'], row['phrase'], row['position']) for row in plan['calls'][voice])
            assert actual == expected, handout
        return body, handout

    first_request, high = paper('high', 'soprano')
    assert printed(high) == {'X': 1}
    if policy == 'aliases':
        _, low = paper('mixed', 'alto')
        assert printed(low) == {'X': 2, 'Y': 3}
        check_call(client, 1, 'X', high, low)
        check_call(client, 2, 'X', high, low)
        check_call(client, 3, 'Y', low)
        signed = [high, low]
    else:
        paper('mixed', 'alto', status=409)
        check_call(client, 1, 'X', high)
        send(client, '/call-round', status=404, run=RUN, digit=2)
        signed = [high]

    _, replacement = paper('replacement', 'alto')
    assert printed(replacement) == {'X': 1, 'Y': 4}
    current = send(client, '/call-round', run=RUN)['current']
    paper('blocked', 'alto', status=409)
    assert send(client, '/call-round', run=RUN)['current'] == current
    check_call(client, 4, 'Y', replacement)
    send(client, '/call-round', status=404, run=RUN, digit=2)
    shifted_request, shifted = paper('shift', 'soprano')
    check_call(client, 1, 'X', shifted, replacement)

    service.prepare_run('matching', 'bridge')
    send(client, '/call-round', {'run': 'matching'})
    _, matching = paper('matching', 'soprano', run='matching')
    assert printed(matching) == {'X': 2, 'Y': 1}
    return first_request, shifted_request, signed + [replacement, shifted]


def main():
    parser = argparse.ArgumentParser(description='混版领谱短号演练')
    parser.add_argument('mode', choices=('prepare', 'verify'))
    args = parser.parse_args()
    with TemporaryDirectory(prefix='bridge-calls-') as directory:
        database = Path(directory) / 'rehearsal.sqlite3'
        with serving(database) as (service, client):
            before, after, plans = fixture(client)
            originals = ordinary(service, client, before, after)
            if args.mode == 'prepare':
                print(json.dumps({'ordinary': originals, 'issue_requests': plans}, ensure_ascii=False))
                return
            first, shifted_request, signed = exercise(service, client, plans)
        with serving(database) as (_, client):
            assert send(client, '/handout', first) == signed[0]
            assert send(client, '/call-handout', handout_id=signed[0]['handout_id']) == signed[0]
            assert signed[0]['printed'][0]['phrase'] == plans['high']['calls']['soprano'][0]['phrase']
            assert signed[0]['printed'][0]['position'] == 2
            check_call(client, 1, 'X', signed[-1], signed[-2])
            send(client, '/handout', {**first, 'issue': shifted_request['issue']}, status=409)
            closeout = send(client, '/close', {'run': RUN})
            assert [row['handout_id'] for row in closeout['handouts']] == [row['handout_id'] for row in signed]
            send(client, '/handout', {**shifted_request, 'request': 'closed'}, status=409)
            assert send(client, '/handout', first) == signed[0]
            print(json.dumps({'call': send(client, '/call-round', run=RUN, digit=1),
                              'original': signed[0], 'closeout': closeout}, ensure_ascii=False))


if __name__ == '__main__':
    main()
