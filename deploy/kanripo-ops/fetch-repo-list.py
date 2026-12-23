#!/usr/bin/env python3
"""Print all kanripo work-repo IDs from the GitHub org (one per line).

Unauthenticated API access is limited to 60 requests/hour; the org list
needs ~95 pages, so this politely sleeps until the rate limit resets.
"""
import json, re, sys, time, urllib.request, urllib.error

def get(url):
    req = urllib.request.Request(url, headers={
        'User-Agent': 'kanripo-ops', 'Accept': 'application/vnd.github+json'})
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        if e.code in (403, 429) and e.headers.get('X-RateLimit-Remaining') == '0':
            reset = int(e.headers.get('X-RateLimit-Reset', '0'))
            wait = max(60.0, reset - time.time() + 5)
            sys.stderr.write('rate limited; sleeping %.0fs\n' % wait)
            sys.stderr.flush()
            time.sleep(wait)
            return get(url)
        raise

names, page = [], 1
while True:
    data = get('https://api.github.com/orgs/kanripo/repos?per_page=100&page=%d' % page)
    if not data:
        break
    names.extend(r['name'] for r in data)
    page += 1
    time.sleep(1)
works = sorted(n for n in names if re.fullmatch(r'KR[0-9][a-z]+[0-9]{4}', n))
if len(works) < 9000:
    sys.stderr.write('suspiciously few work repos: %d\n' % len(works))
    sys.exit(1)
print('\n'.join(works))
sys.stderr.write('%d work repos\n' % len(works))
