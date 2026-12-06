"""HTML5 DOM helpers on selectolax's Lexbor parser — the same engine PHP 8.4's Dom\\HTMLDocument uses, so pages parse
the same way. Scripting is OFF while parsing, querySelector does not look inside <template> content, and the
serializer below follows the HTML5 fragment serialization algorithm as PHP writes it (attribute values escape only
& " and U+00A0; Lexbor's own serializer also escapes < and >), so both editions write byte-identical HTML."""
from __future__ import annotations

from selectolax.lexbor import LexborHTMLParser, LexborNode

VOID = {'area', 'base', 'basefont', 'bgsound', 'br', 'col', 'embed', 'frame', 'hr', 'img', 'input', 'keygen', 'link',
        'meta', 'param', 'source', 'track', 'wbr'}
RAW = {'style', 'script', 'xmp', 'iframe', 'noembed', 'noframes', 'plaintext'}


class Doc:
    def __init__(self, html: str):
        self.parser = LexborHTMLParser(html)
        self.documentElement = self.parser.css_first('html')
        self.head = self.parser.head
        self.body = self.parser.body

    def css(self, sel):
        return self.parser.css(sel)

    def css_first(self, sel):
        return self.parser.css_first(sel)


def dom(html: str) -> Doc: return Doc(html)


def qsa(n, sel: str) -> list:
    try:
        return list(n.css(sel))
    except Exception:
        return []


def qs(n, sel: str):
    try:
        return n.css_first(sel)
    except Exception:
        return None


def matches(el, sel: str) -> bool:
    """Element.matches(): does el itself match? (selectolax's css_matches also looks at descendants)"""
    scope = el.parent if el.parent is not None else el
    try:
        mid = el.mem_id
        return any(x.mem_id == mid for x in scope.css(sel))
    except Exception:
        return False


def closest(el, sel: str):
    c = el
    while c is not None and c.is_element_node:
        if matches(c, sel):
            return c
        c = c.parent
    return None


def attr(el, name: str):
    if el is None:
        return None
    a = el.attributes
    return a.get(name) if name in a else None


def set_attr(el, name: str, v) -> None: el.attrs[name] = str(v)


def remove_attr(el, name: str) -> None:
    if name in el.attributes:
        del el.attrs[name]


def kids(el) -> list:
    """element children (a <template>'s content is not a child)"""
    if el is None or el.tag == 'template':
        return []
    return [c for c in el.iter() if c.is_element_node]


def remove(n) -> None:
    if n.parent is not None:
        n.remove()


def replace_with_comment(n, text: str):
    c = LexborHTMLParser(f'<body><!--{text}-->').body.child
    n.replace_with(c)
    return c


def _children(n):
    if n.tag == 'template':
        fr = n.template_fragments() if callable(getattr(n, 'template_fragments', None)) else []
        out = []
        for f in fr or []:
            out.extend(f.iter(include_text=True))
        return out
    return list(n.iter(include_text=True))


def text_content(n) -> str:
    if n is None:
        return ''
    if n.is_text_node:
        return n.text_content or ''
    if n.is_comment_node:
        return ''
    if n.tag == 'template':
        return ''
    return ''.join(text_content(c) for c in n.iter(include_text=True) if not c.is_comment_node)


def own_text(el) -> str:
    return ''.join(c.text_content or '' for c in el.iter(include_text=True) if c.is_text_node)


def _esc_attr(s: str) -> str: return s.replace('&', '&amp;').replace(' ', '&nbsp;').replace('"', '&quot;')
def _esc_text(s: str) -> str: return s.replace('&', '&amp;').replace(' ', '&nbsp;').replace('<', '&lt;').replace('>', '&gt;')


def _ser(n, out: list, parent: str | None) -> None:
    if n.is_text_node:
        t = n.text_content or ''
        out.append(t if parent in RAW else _esc_text(t))
        return
    if n.is_comment_node:
        out.append(n.html or '<!---->')  # comment_content is stripped; .html is the raw <!--data-->
        return
    if not n.is_element_node:
        return
    name = n.tag
    out.append('<' + name)
    for k, v in n.attributes.items():
        out.append(' ' + k + '="' + _esc_attr(v if v is not None else '') + '"')
    out.append('>')
    if name in VOID:
        return
    _inner(n, out)
    out.append('</' + name + '>')


def _inner(n, out: list) -> None:
    name = n.tag
    for c in _children(n):
        _ser(c, out, name)


def outer_html(n) -> str:
    o: list = []
    _ser(n, o, None)
    return ''.join(o)


def inner_html(n) -> str:
    o: list = []
    _inner(n, o)
    return ''.join(o)


def attrs_json(el) -> str:
    from util import json_encode
    a = dict(el.attributes.items())
    return json_encode(a) if a else '[]'
