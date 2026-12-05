# -*- coding: utf-8 -*-

#  This file is part of Calibre-Blacksmith, a fork of Calibre-Web
#  (https://github.com/janeczku/calibre-web)
#
#  This program is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.
#
#  This program is distributed in the hope that it will be useful,
#  but WITHOUT ANY WARRANTY; without even the implied warranty of
#  MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
#  GNU General Public License for more details.
#
#  You should have received a copy of the GNU General Public License
#  along with this program. If not, see <http://www.gnu.org/licenses/>.

"""calibre "General Program Mode" templates (``program: ...``) without calibre.

A port of the parser and evaluator in calibre/utils/formatter.py, plus the
commonly used functions from calibre/utils/formatter_functions.py. Grammar,
operator precedence, truthiness ('' is false) and function behaviour follow
calibre. Anything not implemented here (for loops, def, with, stored templates,
less common functions, custom columns, python: templates) raises Unsupported,
and Blacksmith then uses calibre-debug if it's available.
"""

import re
from math import modf, trunc


class Unsupported(Exception):
    """Template uses something this port doesn't implement."""


class TemplateError(Exception):
    """Template is invalid (calibre would report an error too)."""


# --------------------------------------------------------------------------- lexer
# Same token rules and order as calibre.utils.formatter.cached_lex_scanner

T_STRING_INFIX, T_NUMERIC_INFIX, T_KEYWORD, T_OP, T_CONST, T_ID, T_NEWLINE, T_EOF = range(1, 9)

_scanner = re.Scanner([
    (r'(?:==#|!=#|<=#|<#|>=#|>#)', lambda x, t: (T_NUMERIC_INFIX, t)),
    (r'(?:==|!=|<=|<|>=|>)', lambda x, t: (T_STRING_INFIX, t)),
    (r'(?:if|then|else|elif|fi)\b', lambda x, t: (T_KEYWORD, t)),
    (r'(?:for|in|rof|separator)\b', lambda x, t: (T_KEYWORD, t)),
    (r'(?:separator|limit)\b', lambda x, t: (T_KEYWORD, t)),
    (r'(?:def|fed|continue)\b', lambda x, t: (T_KEYWORD, t)),
    (r'(?:return|inlist|break)\b', lambda x, t: (T_KEYWORD, t)),
    (r'(?:inlist_field)\b', lambda x, t: (T_KEYWORD, t)),
    (r'(?:with|htiw)\b', lambda x, t: (T_KEYWORD, t)),
    (r'(?:\|\||&&|!|{|})', lambda x, t: (T_OP, t)),
    (r'[(),=;:\+\-*/&]', lambda x, t: (T_OP, t)),
    (r'-?[\d\.]+', lambda x, t: (T_CONST, t)),
    (r'\$\$?#?\w+', lambda x, t: (T_ID, t)),
    (r'\$', lambda x, t: (T_ID, t)),
    (r'\w+', lambda x, t: (T_ID, t)),
    (r'".*?(?:(?<!\\)")', lambda x, t: (T_CONST, t[1:-1])),
    (r'\'.*?(?:(?<!\\)\')', lambda x, t: (T_CONST, t[1:-1])),
    (r'\n[ \t]*#.*?(?:(?=\n)|$)', lambda x, t: (T_NEWLINE, '\n')),
    (r'\s', lambda x, t: (T_NEWLINE, '\n') if t == '\n' else None),
], flags=re.DOTALL)


def tokenize(text):
    tokens, rest = _scanner.scan(text)
    if rest:
        raise TemplateError("can't scan template near %r" % rest[:20])
    # calibre skips newlines before every token check, so they are just whitespace here
    return [t for t in tokens if t is not None and t[0] != T_NEWLINE] + [(T_EOF, None)]


# --------------------------------------------------------------------------- parser
# Nodes are tuples: (kind, ...). Precedence follows calibre's _Parser.

class _Parser:
    def __init__(self, tokens):
        self.toks = tokens
        self.pos = 0

    def tok(self):
        return self.toks[self.pos]

    def consume(self):
        t = self.toks[self.pos]
        self.pos += 1
        return t

    def is_op(self, op):
        k, v = self.tok()
        return k == T_OP and v == op

    def is_kw(self, kw):
        k, v = self.tok()
        return k == T_KEYWORD and v == kw

    def is_newline(self):
        return self.tok()[0] == T_NEWLINE

    def is_eof(self):
        return self.tok()[0] == T_EOF

    def expect_kw(self, kw):
        if not self.is_kw(kw):
            raise TemplateError("expected '%s', found %r" % (kw, self.tok()[1]))
        self.consume()

    def program(self):
        tree = self.expression_list()
        if not self.is_eof():
            raise TemplateError("expected end of program, found %r" % (self.tok()[1],))
        return tree

    def expression_list(self):
        exprs = []
        while True:
            while self.is_newline():
                self.consume()
            if self.is_eof():
                break
            exprs.append(self.top_expr())
            if self.is_op(';'):
                self.consume()
            else:
                break
        return ('list', exprs)

    def if_expression(self):
        self.consume()  # if / elif
        cond = self.top_expr()
        self.expect_kw('then')
        then_part = self.expression_list()
        if self.is_kw('elif'):
            return ('if', cond, then_part, ('list', [self.if_expression()]))
        else_part = None
        if self.is_kw('else'):
            self.consume()
            else_part = self.expression_list()
        self.expect_kw('fi')
        return ('if', cond, then_part, else_part)

    def top_expr(self):
        return self.or_expr()

    def or_expr(self):
        left = self.and_expr()
        while self.is_op('||'):
            self.consume()
            left = ('or', left, self.and_expr())
        return left

    def and_expr(self):
        left = self.not_expr()
        while self.is_op('&&'):
            self.consume()
            left = ('and', left, self.not_expr())
        return left

    def not_expr(self):
        if self.is_op('!'):
            self.consume()
            return ('not', self.not_expr())
        return self.string_binary_expr()

    def string_binary_expr(self):
        left = self.compare_expr()
        while self.is_op('&'):
            self.consume()
            left = ('concat', left, self.compare_expr())
        return left

    def compare_expr(self):
        left = self.add_subtract_expr()
        k, v = self.tok()
        if k == T_STRING_INFIX or (k == T_KEYWORD and v in ('in', 'inlist')):
            self.consume()
            return ('strcmp_op', v, left, self.add_subtract_expr())
        if k == T_KEYWORD and v == 'inlist_field':
            raise Unsupported("'inlist_field'")
        if k == T_NUMERIC_INFIX:
            self.consume()
            return ('numcmp_op', v, left, self.add_subtract_expr())
        return left

    def add_subtract_expr(self):
        left = self.times_divide_expr()
        while self.is_op('+') or self.is_op('-'):
            op = self.consume()[1]
            left = ('arith', op, left, self.times_divide_expr())
        return left

    def times_divide_expr(self):
        left = self.unary_expr()
        while self.is_op('*') or self.is_op('/'):
            op = self.consume()[1]
            left = ('arith', op, left, self.unary_expr())
        return left

    def unary_expr(self):
        if self.is_op('+') or self.is_op('-'):
            op = self.consume()[1]
            return ('unary', op, self.unary_expr())
        return self.expr()

    def expr(self):
        if self.is_op('('):
            self.consume()
            rv = self.expression_list()
            if not self.is_op(')'):
                raise TemplateError("expected ')', found %r" % (self.tok()[1],))
            self.consume()
            return rv
        k, v = self.tok()
        if k == T_KEYWORD:
            if v == 'if':
                return self.if_expression()
            raise Unsupported("'%s'" % v)
        if k == T_ID:
            self.consume()
            if len(v) > 1 and v[0] == '$':
                if v[1] == '$':
                    return ('raw_field', ('const', v[2:]))
                return ('field', ('const', v[1:]))
            if not self.is_op('('):
                if self.is_op('='):
                    self.consume()
                    return ('assign', v, self.top_expr())
                return ('var', v)
            name = v.strip()
            self.consume()  # (
            args = []
            while not self.is_op(')'):
                args.append(self.expression_list())
                if not self.is_op(','):
                    break
                self.consume()
            if not self.is_op(')'):
                raise TemplateError("expected ')' in call to %s" % name)
            self.consume()
            if name not in FUNCTIONS and name not in _LAZY:
                raise Unsupported("function %s()" % name)
            return ('call', name, args)
        if k == T_CONST:
            self.consume()
            return ('const', v)
        raise TemplateError("unexpected %r" % (v,))


# --------------------------------------------------------------------------- evaluator

def _strcmp(x, y):
    # calibre uses ICU's case-insensitive collation; casefold is a close approximation
    a, b = x.casefold(), y.casefold()
    return (a > b) - (a < b)


def _num(v):
    return float(v if v and v != 'None' else 0)


def _fmt_number_result(answer):
    return str(answer if modf(answer)[0] != 0 else int(answer))


_STRING_OPS = {
    '==': lambda x, y: _strcmp(x, y) == 0,
    '!=': lambda x, y: _strcmp(x, y) != 0,
    '<': lambda x, y: _strcmp(x, y) < 0,
    '<=': lambda x, y: _strcmp(x, y) <= 0,
    '>': lambda x, y: _strcmp(x, y) > 0,
    '>=': lambda x, y: _strcmp(x, y) >= 0,
    'in': lambda x, y: re.search(x, y, flags=re.I),
    'inlist': lambda x, y: [v for v in (s.strip() for s in y.split(',')) if v and re.search(x, v, flags=re.I)],
}
_NUMERIC_OPS = {
    '==#': lambda x, y: x == y, '!=#': lambda x, y: x != y,
    '<#': lambda x, y: x < y, '<=#': lambda x, y: x <= y,
    '>#': lambda x, y: x > y, '>=#': lambda x, y: x >= y,
}
_ARITH = {
    '+': lambda x, y: x + y, '-': lambda x, y: x - y,
    '*': lambda x, y: x * y, '/': lambda x, y: x / y,
}


def _capitalize(s):
    return s[:1].upper() + s[1:].lower() if s else s


def _format_number(val, template):
    if val in ('', 'None'):
        return ''
    if '{' not in template:
        template = '{0:' + template + '}'
    try:
        v1 = float(val)
    except ValueError:
        return ''
    try:
        return template.format(v1)
    except Exception:
        pass
    try:
        v2 = trunc(v1)
        if v2 == v1:
            return template.format(v2)
    except Exception:
        pass
    return ''


def _list_item(val, index, sep):
    if not val:
        return ''
    try:
        return val.split(sep)[int(index)].strip()
    except Exception:
        return ''


def _shorten(val, leading, center, trailing):
    lead, trail = max(0, int(leading)), max(0, int(trailing))
    if len(val) > lead + len(center) + trail:
        return val[0:lead] + center + ('' if trail == 0 else val[-trail:])
    return val


def _cmp(x, y, lt, eq, gt):
    a, b = _num(x), _num(y)
    return lt if a < b else (eq if a == b else gt)


def _strcmp_fn(x, y, lt, eq, gt):
    v = _strcmp(x, y)
    return lt if v < 0 else (eq if v == 0 else gt)


def _str_in_list(val, sep, *args):
    if len(args) < 2:
        raise TemplateError("str_in_list needs at least 4 arguments")
    items = [v.strip() for v in val.split(sep) if v.strip()]
    for i in range(0, len(args) - 1, 2):
        for candidate in (v.strip() for v in args[i].split(sep) if v.strip()):
            if any(_strcmp(candidate, item) == 0 for item in items):
                return args[i + 1]
    return args[-1] if len(args) % 2 else ''


# Eager functions: arguments are evaluated first (calibre's BuiltinFormatterFunction)
FUNCTIONS = {
    'ifempty': lambda val, empty: val if val else empty,
    're': lambda val, pattern, repl: re.sub(pattern, repl, val, flags=re.I),
    'lowercase': lambda val: val.lower(),
    'uppercase': lambda val: val.upper(),
    'capitalize': _capitalize,
    'substr': lambda v, s, e: v[int(s): len(v) if int(e) == 0 else int(e)],
    'strlen': lambda v: str(len(v)),
    'format_number': _format_number,
    'list_item': _list_item,
    'count': lambda val, sep: str(len([v for v in val.split(sep) if v])),
    'list_count': lambda val, sep: str(len([v for v in val.split(sep) if v])),
    'shorten': _shorten,
    'cmp': _cmp,
    'strcmp': _strcmp_fn,
    'str_in_list': _str_in_list,
    'add': lambda *a: str(sum(_num(v) for v in a)),
    'subtract': lambda x, y: str(_num(x) - _num(y)),
    'multiply': lambda *a: str(_prod(a)),
    'divide': lambda x, y: str(_num(x) / _num(y)),
    'and': lambda *a: '1' if all(a) else '',
    'or': lambda *a: '1' if any(a) else '',
    'not': lambda v: '' if v else '1',
    'print': lambda *a: '',
}


def _prod(values):
    res = 1.0
    for v in values:
        res *= _num(v)
    return res


# Lazy ("inlined") functions: evaluated with access to unevaluated arguments
_LAZY = {'strcat', 'contains', 'test', 'first_non_empty', 'switch', 'switch_if', 'field', 'raw_field', 'assign'}


class _Evaluator:
    def __init__(self, fields):
        self.fields = fields
        self.vars = {}

    def field(self, name):
        key = name.strip().lower()
        if key not in self.fields:
            raise Unsupported("field %r" % name)
        return self.fields[key]

    def ev(self, node):
        kind = node[0]
        if kind == 'list':
            val = ''
            for n in node[1]:
                val = self.ev(n)
            return val
        if kind == 'const':
            return node[1]
        if kind == 'var':
            return self.vars.get(node[1], '')
        if kind == 'assign':
            self.vars[node[1]] = v = self.ev(node[2])
            return v
        if kind == 'field':
            return self.field(self.ev(node[1]))
        if kind == 'raw_field':
            name = self.ev(node[1]).strip().lower()
            raw = self.fields.get('_raw_' + name)
            if raw is None:
                raise Unsupported("raw field %r" % name)
            return raw
        if kind == 'if':
            if self.ev(node[1]):
                return self.ev(node[2])
            return self.ev(node[3]) if node[3] else ''
        if kind == 'or':
            return '1' if (self.ev(node[1]) or self.ev(node[2])) else ''
        if kind == 'and':
            return '1' if (self.ev(node[1]) and self.ev(node[2])) else ''
        if kind == 'not':
            return '' if self.ev(node[1]) else '1'
        if kind == 'concat':
            return self.ev(node[1]) + self.ev(node[2])
        if kind == 'strcmp_op':
            return '1' if _STRING_OPS[node[1]](self.ev(node[2]), self.ev(node[3])) else ''
        if kind == 'numcmp_op':
            return '1' if _NUMERIC_OPS[node[1]](_num(self.ev(node[2])), _num(self.ev(node[3]))) else ''
        if kind == 'arith':
            return _fmt_number_result(_ARITH[node[1]](_num(self.ev(node[2])), _num(self.ev(node[3]))))
        if kind == 'unary':
            v = float(self.ev(node[2]))  # calibre doesn't treat '' as 0 here
            return _fmt_number_result(-v if node[1] == '-' else v)
        if kind == 'call':
            return self.call(node[1], node[2])
        raise TemplateError("bad node %r" % (kind,))

    def call(self, name, args):
        n = len(args)
        if name == 'strcat':
            return ''.join(self.ev(a) for a in args)
        if name == 'contains' and n == 4:
            v, t = self.ev(args[0]), self.ev(args[1])
            return self.ev(args[2]) if re.search(t, v, flags=re.I) else self.ev(args[3])
        if name == 'test' and n == 3:
            return self.ev(args[1]) if self.ev(args[0]) else self.ev(args[2])
        if name == 'first_non_empty' and n >= 1:
            for a in args:
                v = self.ev(a)
                if v:
                    return v
            return ''
        if name == 'switch' and n >= 3 and n % 2 == 0:
            val = self.ev(args[0])
            for i in range(1, n - 1, 2):
                if re.search(self.ev(args[i]), val, flags=re.I):
                    return self.ev(args[i + 1])
            return self.ev(args[-1])
        if name == 'switch_if' and n > 0 and n % 2 == 1:
            for i in range(0, n - 1, 2):
                if self.ev(args[i]):
                    return self.ev(args[i + 1])
            return self.ev(args[-1])
        if name == 'field' and n == 1:
            return self.field(self.ev(args[0]))
        if name == 'raw_field' and n in (1, 2):
            return self.ev(('raw_field', args[0]))
        if name == 'assign' and n == 2 and args[0][0] == 'list' and len(args[0][1]) == 1 \
                and args[0][1][0][0] == 'var':
            self.vars[args[0][1][0][1]] = v = self.ev(args[1])
            return v
        if name in FUNCTIONS:
            values = [self.ev(a) for a in args]
            try:
                return str(FUNCTIONS[name](*values))
            except TypeError:
                raise TemplateError("wrong number of arguments for %s()" % name)
        raise Unsupported("function %s() with %d arguments" % (name, n))


def run_program(source, fields):
    """Evaluate the text after 'program:' against a dict of field values."""
    tree = _Parser(tokenize(source)).program()
    return _Evaluator(fields).ev(tree).strip(' ')
