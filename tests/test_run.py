"""`grammar-accuracy run` end to end on a tiny corpus: scoring, corpus rules and the --json record."""

import json

import pytest

from grammar_accuracy import harness
from grammar_accuracy import javascript, ruby

FILES = {
    'ok.py': 'x = a + b\n',
    'skipped.py': '# SKIP-ME\nx = 1\n',
    'rejected.py': 'def (:\n',
    'wrong.py': '[*a.b()]\n',            # upstream reads it as (*a).b(): a wrong tree, no ERROR
    'error.py': 'def f(x: a[:, c:d]): pass\n',  # upstream: an ERROR; CPython accepts it
}


@pytest.fixture
def tiny(tmp_path, monkeypatch):
    name, g = next(iter(harness.load_pins('python')['grammars'].items()))
    grammar = harness.fetch_repo(g['repo'], g['sha'], harness.grammar_dir(name, g))
    pins = {'python': {'grammars': {}, 'corpora': [
        {'name': 'tiny', 'repo': 'example/tiny', 'ref': 'x', 'sha': '0' * 40, 'subdir': '', 'skip_if': 'SKIP-ME'}]}}
    pins_file = tmp_path / 'pins.json'
    pins_file.write_text(json.dumps(pins))
    monkeypatch.setattr(harness, 'PINS', pins_file)
    cache = tmp_path / 'cache'
    monkeypatch.setenv('GRAMMAR_ACCURACY_CACHE', str(cache))
    corpus = harness.corpus_dir(pins['python']['corpora'][0])
    corpus.mkdir(parents=True)
    (corpus / '.fetched').write_text('0' * 40 + '\n')
    for f, text in FILES.items():
        (corpus / f).write_text(text)
    return grammar, tmp_path / 'out.json', g['sha']


def test_run_records_scores_and_provenance(tiny, capsys):
    grammar, out, sha = tiny
    assert harness.main(['run', '--lang', 'python', '--build', f'up={grammar}', '--json', str(out)]) == 0
    r = json.loads(out.read_text())
    assert (r['files'], r['rejected'], r['skipped']) == (3, 1, 1)
    assert r['corpora'] == {'tiny': '0' * 40}
    b = r['builds']['up']
    assert b['error_file_list'] == ['tiny:error.py']
    assert b['wrong'] >= 1 and b['missed'] >= 1
    assert b['categories']['spread'] == {'wrong': 1, 'missed': 1, 'oracle': 1}  # (*a) built, *a.b() missed
    assert b['commit'] == sha
    assert b['dirty'] is False and len(b['so_sha256']) == 64
    assert 'up ' in capsys.readouterr().out


def test_run_with_a_prebuilt_so_has_no_commit(tiny):
    grammar, out, _ = tiny
    so = harness.compile_grammar(grammar)
    harness.main(['run', '--lang', 'python', '--build', f'so={so}', '--json', str(out)])
    b = json.loads(out.read_text())['builds']['so']
    assert b['commit'] is None and b['dirty'] is None and len(b['so_sha256']) == 64


def test_header_edit_changes_the_build(tmp_path, monkeypatch):
    monkeypatch.setenv('GRAMMAR_ACCURACY_CACHE', str(tmp_path / 'cache'))
    src, common = tmp_path / 'g' / 'src', tmp_path / 'common'
    src.mkdir(parents=True)
    common.mkdir()
    (common / 'scanner.h').write_text('static int v(void) { return 1; }\n')
    (src / 'parser.c').write_text('int tree_sitter_x(void) { return 0; }\n')
    (src / 'scanner.c').write_text('#include "../../common/scanner.h"\nint s(void) { return v(); }\n')
    assert (common / 'scanner.h').resolve() in harness._inputs(src, [(src / 'scanner.c').resolve()])
    first = harness.compile_grammar(src.parent)
    (common / 'scanner.h').write_text('static int v(void) { return 2; }\n')
    assert harness.compile_grammar(src.parent) != first


@pytest.mark.parametrize('lang', [javascript, ruby], ids=['javascript', 'ruby'])
def test_oracle_failure_stops_the_run(lang, monkeypatch):
    # the helper answers a line it cannot handle with {"error"}, never {"rejected"}
    p = lang._oracle.start()
    p.stdin.write('not json\n')
    p.stdin.flush()
    assert 'error' in json.loads(p.stdout.readline())
    monkeypatch.setattr(lang._oracle, 'ask', lambda text: {'error': 'boom'})
    with pytest.raises(SystemExit, match='oracle failed: boom'):
        lang.oracle_nodes(b'x = 1\n')
