// Ruby oracle for grammar-accuracy: Prism, Ruby's own parser (the @ruby/prism wasm build pinned in
// package-lock.json), as a long-lived helper.
//
// Protocol: one JSON object per line on stdin, {"src": "<file text>"}; one JSON object per line
// on stdout, {"nodes": [[category, startByte, endByte], ...]} or {"rejected": "<reason>"}.
// Offsets are UTF-8 byte offsets, to match tree-sitter (Prism's locations are byte offsets into
// the bytes it was given).
//
// A file is rejected when Prism reports any syntax error for it. A failure of the oracle itself
// is {"error": "<message>"}, which stops the run: it must never pass as a rejected file.
import readline from 'node:readline';
import * as prism from '@ruby/prism';

// The Ruby version the corpora are parsed as: pinned, so a Prism upgrade can't move the target.
const VERSION = '4.0';

const BINARY_OPS = new Set(['+', '-', '*', '/', '%', '**', '==', '!=', '<', '>', '<=', '>=', '<=>', '===',
  '=~', '!~', '<<', '>>', '&', '|', '^']);
const UNARY_OPS = new Set(['!', '-@', '+@', '~']);

const BY_CLASS = new Map([
  [prism.AndNode, 'binary'], [prism.OrNode, 'binary'],
  [prism.RangeNode, 'range'],
  [prism.LambdaNode, 'lambda'],
  [prism.BlockNode, 'block'],
  [prism.EmbeddedStatementsNode, 'interpolation'], [prism.EmbeddedVariableNode, 'interpolation'], // "#{x}", "#@x"
  [prism.ParenthesesNode, 'parenthesized'],
  [prism.YieldNode, 'yield'],
  [prism.RescueModifierNode, 'modifier'],
  [prism.DefinedNode, 'unary'], // tree-sitter: unary with operator `defined?`
  [prism.SuperNode, 'call'], // super(...) / super x: tree-sitter's call with a `super` method
]);

function callCategory(n) {
  if (n.isVariableCall()) return null; // a bare name: an identifier in tree-sitter
  if (n.isAttributeWrite()) return 'assign'; // a.b = 1, a[b] = 1
  const dotted = n.callOperatorLoc !== null;
  if (!dotted && n.name === '[]') return 'index';
  const args = n.arguments_?.arguments_ ?? [];
  if (!dotted && n.receiver && BINARY_OPS.has(n.name) && args.length === 1 && n.openingLoc === null) return 'binary';
  if (!dotted && n.receiver && UNARY_OPS.has(n.name) && args.length === 0) return 'unary';
  return 'call';
}

// `x if y` (statements before the keyword) is a modifier; `c ? a : b` is an IfNode with no keyword.
function conditionalCategory(n, keywordLoc) {
  if (keywordLoc === null) return n instanceof prism.IfNode ? 'ternary' : null;
  const body = n.statements;
  return body && body.location.startOffset < keywordLoc.startOffset ? 'modifier' : null;
}

function category(n) {
  if (n instanceof prism.CallNode) return callCategory(n);
  // a bare `super` is not a call in tree-sitter; `super do ... end` is
  if (n instanceof prism.ForwardingSuperNode) return n.block ? 'call' : null;
  if (n instanceof prism.IfNode) return conditionalCategory(n, n.ifKeywordLoc);
  if (n instanceof prism.UnlessNode) return conditionalCategory(n, n.unlessKeywordLoc);
  if (n instanceof prism.WhileNode) return conditionalCategory(n, n.whileKeywordLoc);
  if (n instanceof prism.UntilNode) return conditionalCategory(n, n.untilKeywordLoc);
  const name = n.constructor.name;
  if (name.endsWith('WriteNode') && name !== 'MatchWriteNode') return 'assign';
  for (const [cls, cat] of BY_CLASS) if (n instanceof cls) return cat;
  return null;
}

// `return(x)`, `break(x)`, `next(x)`: tree-sitter reads the parentheses as an argument list, so the
// ParenthesesNode Prism builds there has no counterpart.
const JUMPS = [prism.ReturnNode, prism.BreakNode, prism.NextNode];
function argumentParens(n) {
  if (!JUMPS.some((cls) => n instanceof cls)) return null;
  const args = n.arguments_?.arguments_ ?? [];
  const p = args.length === 1 ? args[0] : null;
  return p instanceof prism.ParenthesesNode && p.location.startOffset === n.keywordLoc.startOffset + n.keywordLoc.length
    ? p : null;
}

function collect(root) {
  const out = [];
  const stack = [root];
  const skip = new Set();
  while (stack.length) {
    const n = stack.pop();
    const parens = argumentParens(n);
    if (parens) skip.add(parens);
    const cat = skip.has(n) ? null : category(n);
    if (cat) out.push([cat, n.location.startOffset, n.location.startOffset + n.location.length]);
    // `f(x:)`: the omitted value is an implicit read of x, not written in the source
    if (n instanceof prism.ImplicitNode) continue;
    for (const c of n.compactChildNodes()) stack.push(c);
  }
  return out;
}

const parse = await prism.loadPrism();
const enc = new TextEncoder();
const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of rl) {
  let reply;
  try {
    const { src } = JSON.parse(line);
    const result = parse(enc.encode(src), { version: VERSION });
    reply = result.errors.length
      ? { rejected: result.errors[0].message }
      : { nodes: collect(result.value) };
  } catch (e) {
    reply = { error: e.stack || String(e) };
  }
  process.stdout.write(JSON.stringify(reply) + '\n');
}
