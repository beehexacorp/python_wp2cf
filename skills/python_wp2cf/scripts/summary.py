"""Prints the final JSON summary of a run. Usage: python summary.py <workspace> [preview-url]"""
import os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'lib'))
from util import read_json, real_or, json_encode

w = real_or(sys.argv[1] if len(sys.argv) > 1 else '.')
r = lambda f: (lambda x: x if isinstance(x, (dict, list)) else {})(read_json(f'{w}/migration/{f}', {}))
s, e, v, c = r('survey.json'), r('export.json'), r('verify.json'), r('compare/report.json')
s, e, v = [x if isinstance(x, dict) else {} for x in (s, e, v)]
c = c if isinstance(c, list) else []
d = [x for x in c if 'diffPct' in x]
skipped = f"skipped: {c[0].get('reason')}" if c and c[0].get('skipped') else ('no screenshots succeeded (see migration/compare/report.json)' if c else 'skipped')
print(json_encode({
    'workspace': w, 'mode': 'sample (3 pages)' if e.get('sample') else 'full', 'preview': (sys.argv[2] if len(sys.argv) > 2 else '') or None,
    'origin': s.get('origin'), 'risks': s.get('risks'), 'export': e, 'coverage': v.get('coverage'),
    'missingOld': len(v.get('missingOld', [])), 'brokenInternal': v.get('brokenInternal'),
    'assetsLeftOnOrigin': len(v.get('assetsLeftOnOrigin', [])), 'pagesWithForms': v.get('pagesWithForms'),
    'visual': {'avgDiffPct': round(sum(x['diffPct'] for x in d) / len(d), 2), 'worst': [f"{x['viewport']} {x['path']} {x['diffPct']}%" for x in d[:5]]} if d else skipped,
}, 4))
