#!/usr/bin/env python3
"""Re-sync the Kanripo production text mirror with github.com/kanripo.

For every work repo: fetch origin, back up the pre-sync HEAD (and any
uncommitted changes), then check out master at origin/master.
Missing repos are cloned. Results are appended to results.tsv.
"""
import os, subprocess, sys, collections, threading, time
from concurrent.futures import ThreadPoolExecutor

BASE = '/home/Shared/krpdev/gh'
WORK = os.environ.get("RESYNC_WORK") or os.path.expanduser("~/kanripo-ops/mirror-sync")
LOGS = os.path.join(WORK, 'logs')
BACKUP = os.path.join(WORK, 'backup')
BACKUP_REF = 'refs/backup/pre-resync-' + time.strftime('%Y%m%d')
RESULTS = os.path.join(WORK, 'results.tsv')
ENV = dict(os.environ, GIT_TERMINAL_PROMPT='0')
LOCK = threading.Lock()
os.makedirs(LOGS, exist_ok=True)
os.makedirs(BACKUP, exist_ok=True)

def git(d, *a, timeout=900):
    return subprocess.run(['git', '-C', d] + list(a),
                          capture_output=True, text=True, env=ENV, timeout=timeout)

def sync(wid):
    sec = wid[:4]
    d = os.path.join(BASE, sec, wid)
    lines = []
    def g(*a):
        r = git(d, *a)
        lines.append('$ git ' + ' '.join(a) + '\n' + r.stdout + r.stderr)
        return r
    try:
        if not os.path.isdir(os.path.join(d, '.git')):
            os.makedirs(os.path.join(BASE, sec), exist_ok=True)
            r = subprocess.run(['git', 'clone', '--quiet',
                                'https://github.com/kanripo/%s.git' % wid, d],
                               capture_output=True, text=True, env=ENV, timeout=1800)
            lines.append('$ git clone\n' + r.stdout + r.stderr)
            if r.returncode:
                return 'CLONE-FAIL', wid
            if g('rev-parse', '--verify', 'origin/master').returncode:
                return 'CLONED-NO-MASTER', wid
            r = g('checkout', '-q', '-B', 'master', 'origin/master')
            return ('CLONED' if not r.returncode else 'CLONE-CHECKOUT-FAIL'), wid
        if g('fetch', '--quiet', 'origin').returncode:
            return 'FETCH-FAIL', wid
        if g('rev-parse', '--verify', 'origin/master').returncode:
            return 'NO-MASTER', wid
        old = git(d, 'rev-parse', 'HEAD').stdout.strip()
        new = git(d, 'rev-parse', 'origin/master').stdout.strip()
        if old and old != new:
            git(d, 'update-ref', BACKUP_REF, old)
        st = git(d, 'status', '--porcelain').stdout
        if st.strip():
            with open(os.path.join(BACKUP, wid + '.status'), 'w') as f:
                f.write(st)
            patch = git(d, 'diff', 'HEAD').stdout
            if patch:
                with open(os.path.join(BACKUP, wid + '.patch'), 'w') as f:
                    f.write(patch)
        r = g('checkout', '-q', '-f', '-B', 'master', 'origin/master')
        if r.returncode:
            return 'CHECKOUT-FAIL', wid
        return ('OK-UPDATED' if old != new else 'OK-UNCHANGED'), wid
    except subprocess.TimeoutExpired:
        lines.append('TIMEOUT')
        return 'TIMEOUT', wid
    except Exception as e:
        lines.append('ERROR %r' % e)
        return 'ERROR', wid
    finally:
        with open(os.path.join(LOGS, wid + '.log'), 'a') as f:
            f.write('\n'.join(lines) + '\n')

def main():
    ids = [l.strip() for l in open(sys.argv[1]) if l.strip()]
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    counts = collections.Counter()
    done = 0
    with open(RESULTS, 'a') as res, ThreadPoolExecutor(workers) as ex:
        for status, wid in ex.map(sync, ids):
            counts[status] += 1
            done += 1
            with LOCK:
                res.write('%s\t%s\n' % (status, wid))
                res.flush()
            if done % 200 == 0:
                print('%d/%d %s' % (done, len(ids), dict(counts)), flush=True)
    print('DONE %d %s' % (done, dict(counts)), flush=True)

if __name__ == '__main__':
    main()
