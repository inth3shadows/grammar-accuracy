import pytest
import tree_sitter

from grammar_accuracy import harness
from grammar_accuracy import ruby as lang


@pytest.fixture(scope='session')
def parser():
    name, g = next(iter(harness.load_pins('ruby')['grammars'].items()))
    path = harness.fetch_repo(g['repo'], g['sha'], harness.grammar_dir(name, g))
    return tree_sitter.Parser(harness.load_language(harness.compile_grammar(path), lang.SYMBOL))


def both(parser, src: str):
    b = src.encode()
    return lang.grammar_nodes(parser.parse(b)), lang.oracle_nodes(b)


AGREE = [
    ('x = a + b * c; y += 1; z ||= 2', {'assign', 'binary'}),
    ('a && b or c', {'binary'}),
    ('!a; -b; ~c; not d; defined?(e)', {'unary'}),
    ('a.b(1).c { |x| x }; d&.e; f g, h do end', {'call', 'block'}),
    ('a[1][b]', {'index'}),
    ('a ? b : c', {'ternary'}),
    ('x if y; z unless w; a while b; c rescue d', {'modifier'}),
    ('(1..2); (a...)', {'range', 'parenthesized'}),
    ('f = ->(x) { x }', {'assign', 'lambda'}),
    ('"#{a} #@b #$c"', {'interpolation'}),
    ('def f; yield 1; end', {'yield'}),
]


@pytest.mark.parametrize('src,cats', AGREE, ids=[s for s, _ in AGREE])
def test_categories_agree(parser, src, cats):
    mine, theirs = both(parser, src)
    assert mine == theirs
    assert {c for c, *_ in theirs} == cats


@pytest.mark.parametrize('src', [
    'a.b = 1; a[0] = 2; a.c += 3; a[1] ||= 4',   # attribute/index writes: one Prism node, no target
    'a.b, c[1], *d.e = 1, 2, 3',                  # multiple-assignment targets
    'f = -> { 1 }; g = -> do 2 end',               # a lambda's body is not a separate block
    'x = -1; y = +1.5; z = - 1',                   # a signed numeric literal is one token
    'defined?(a.b); not(c)',                       # parentheses of defined? / not
    'def f; return(1); break(2) while x; end',     # return(x): an argument list in tree-sitter
    'f(x:)',                                       # an omitted hash value is no call
    'def f; super; super(); super a; super do end; end',
])
def test_conventions(parser, src):
    mine, theirs = both(parser, src)
    assert mine == theirs


def test_oracle_rejects():
    assert lang.oracle_nodes(b'def (') is None
    assert lang.oracle_nodes(b'x = "\xe9"') is None             # not UTF-8


@pytest.mark.parametrize('prefix', ['', '﻿', '# é ü 漢字 😀\n', '"😀"; "é"\r\n'])
def test_offsets_are_bytes(parser, prefix):
    mine, theirs = both(parser, prefix + 'x = "é" + f(a.b)\n')
    assert mine == theirs and len(theirs) == 4


def test_sees_wrong_trees(parser):
    # upstream reads `return +x` as a binary `return + x` (Ruby: return the unary +x)
    src = 'def f(x) = (return +x)\n'
    mine, theirs = both(parser, src)
    assert ('unary', 19, 21) in theirs - mine


def test_sees_error_files(parser):
    # upstream #242: an endless def whose body is a command call
    assert parser.parse(b'def index = raise "boom"\n').root_node.has_error
    assert lang.oracle_nodes(b'def index = raise "boom"\n') is not None
