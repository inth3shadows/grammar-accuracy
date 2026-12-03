"""Ruby: tree-sitter-ruby's expression nodes against Prism, Ruby's own parser.

The oracle is `@ruby/prism` (Prism's wasm build, pinned in `oracles/ruby/package-lock.json`)
parsing each file as Ruby 4.0, run as a long-lived Node helper. A file is rejected when Prism
reports any syntax error.

Prism models operators as method calls; the oracle splits them back out (`a + b` is a binary,
`!a` a unary, `a[b]` an index) when they are written as operators, not as `a.+(b)`.
Conventions (left out or mapped on both sides) are listed in the README.
"""

from __future__ import annotations

import atexit
import json
import shutil
import subprocess
from pathlib import Path

EXTS = frozenset({'.rb', '.rake', '.gemspec', '.ru'})
SYMBOL = 'tree_sitter_ruby'
ORACLE_DIR = Path(__file__).resolve().parents[2] / 'oracles' / 'ruby'

GRAMMAR = {
    'call': 'call',
    'element_reference': 'index',
    'binary': 'binary',
    'unary': 'unary',
    'conditional': 'ternary',
    'if_modifier': 'modifier', 'unless_modifier': 'modifier', 'while_modifier': 'modifier',
    'until_modifier': 'modifier', 'rescue_modifier': 'modifier',
    'range': 'range',
    'lambda': 'lambda',
    'block': 'block', 'do_block': 'block',
    'interpolation': 'interpolation',
    'parenthesized_statements': 'parenthesized',
    'yield': 'yield',
    'assignment': 'assign', 'operator_assignment': 'assign',
}
ASSIGNMENTS = frozenset({'assignment', 'operator_assignment'})
# `a, b.c, d[0] = ...`: the targets are not reads (Prism: CallTargetNode, IndexTargetNode)
TARGET_LISTS = frozenset({'left_assignment_list', 'destructured_left_assignment', 'rest_assignment'})
NUMBERS = frozenset({'integer', 'float', 'rational', 'complex'})


def _skip(n, parent) -> bool:
    """Shapes that are the same source construct but a different node set in Prism."""
    t, pt = n.type, parent.type if parent is not None else None
    if t in ('call', 'element_reference'):
        # the target of `a.b = 1`, `a[0] += 1`: Prism makes the whole assignment one call
        # (an attribute write) or one *WriteNode, with no node for the target
        if pt in ASSIGNMENTS and parent.child_by_field_name('left') == n:
            return True
        return pt in TARGET_LISTS
    if t in ('block', 'do_block'):
        return pt == 'lambda'  # `-> { }`, `-> do end`: Prism's LambdaNode holds the body directly
    if t == 'unary':
        # `-1`, `+1.5`: one numeric literal to Ruby's lexer (Prism IntegerNode/FloatNode)
        op, operand = n.child_by_field_name('operator'), n.child_by_field_name('operand')
        return (op is not None and op.type in ('-', '+') and operand is not None and operand.type in NUMBERS
                and op.end_byte == operand.start_byte)
    if t == 'parenthesized_statements':
        # `defined?(x)`, `not(x)`: the parentheses belong to Prism's DefinedNode / `!` call
        if pt != 'unary':
            return False
        op = parent.child_by_field_name('operator')
        return op.type == 'defined?' or (op.type == 'not' and op.end_byte == n.start_byte)
    return False


class _Oracle:
    def __init__(self) -> None:
        self.proc: subprocess.Popen | None = None

    def start(self) -> subprocess.Popen:
        if self.proc is None:
            if not (ORACLE_DIR / 'node_modules' / '@ruby' / 'prism').is_dir():
                raise SystemExit(f'Ruby oracle not installed: run `npm ci` in {ORACLE_DIR}')
            node = shutil.which('node') or 'node'
            # --no-warnings: Prism's wasm build uses node:wasi, which warns that it is experimental
            self.proc = subprocess.Popen([node, '--no-warnings', str(ORACLE_DIR / 'oracle.mjs')],
                                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, encoding='utf-8')
            atexit.register(self.stop)
        return self.proc

    def ask(self, text: str) -> dict:
        p = self.start()
        p.stdin.write(json.dumps({'src': text}) + '\n')
        p.stdin.flush()
        line = p.stdout.readline()
        if not line:
            raise SystemExit(f'Ruby oracle exited (code {p.poll()})')
        return json.loads(line)

    def version(self) -> str:
        lock = json.loads((ORACLE_DIR / 'package-lock.json').read_text())
        return lock['packages']['node_modules/@ruby/prism']['version']

    def stop(self) -> None:
        if self.proc is not None:
            self.proc.stdin.close()
            self.proc.wait(timeout=10)
            self.proc = None


_oracle = _Oracle()


def oracle_name() -> str:
    return f'prism {_oracle.version()} (Ruby 4.0)'


def oracle_nodes(source: bytes) -> set[tuple[str, int, int]] | None:
    """The nodes Prism builds for the file, or None if it rejects it or it is not UTF-8."""
    try:
        text = source.decode('utf-8')
    except UnicodeDecodeError:
        return None
    reply = _oracle.ask(text)
    if 'error' in reply:
        raise SystemExit(f"Ruby oracle failed: {reply['error']}")
    if 'nodes' not in reply:
        return None
    return {(c, s, e) for c, s, e in reply['nodes']}


def grammar_nodes(tree) -> set[tuple[str, int, int]]:
    """The nodes a tree-sitter-ruby build makes."""
    out: set[tuple[str, int, int]] = set()
    stack = [(tree.root_node, None)]
    while stack:
        n, parent = stack.pop()
        cat = GRAMMAR.get(n.type)
        if cat and not _skip(n, parent):
            out.add((cat, n.start_byte, n.end_byte))
        stack.extend((c, n) for c in n.named_children)
    return out
