#    -*- coding: utf-8 -*-
"""Regression tests for showtext/read_local.

A text must stay reachable when the git working tree is stale or checked
out on another branch (e.g. `_data`), as long as the file exists in the
repository's master (or origin/master) objects. See the 2026-12-23
"kanripo-not-on-website" investigation: KR3k0032 was checked out on _data
and returned "File Not found" although master held all juan files.
"""
import os
import shutil
import tempfile
import unittest

import git

from app import create_app, db


WID = 'KR9z0001'
TEXT = ("# -*- mode: mandoku-view -*-\n"
        "#+TITLE: 測試經\n"
        "#+PROPERTY: ID %s\n"
        "#+PROPERTY: JUAN 0\n"
        "\n* 卷首\n測試內容一二三\n" % WID)
README = ("#+TITLE: 測試經\n"
          "* 目次\n"
          "- [[file:%s_000.txt][卷首]]\n" % WID)


class ShowTextTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix='mdweb-test-')
        txtdir = os.path.join(self.tmp, 'gh')
        self.repo_dir = os.path.join(txtdir, WID[:4], WID)
        os.makedirs(self.repo_dir)
        self.repo = git.Repo.init(self.repo_dir, initial_branch='master')
        with self.repo.config_writer() as cw:
            cw.set_value('user', 'name', 'Test')
            cw.set_value('user', 'email', 'test@example.com')
        self.text_path = os.path.join(self.repo_dir, '%s_000.txt' % WID)
        self.readme_path = os.path.join(self.repo_dir, 'Readme.org')
        with open(self.text_path, 'w', encoding='utf-8') as f:
            f.write(TEXT)
        with open(self.readme_path, 'w', encoding='utf-8') as f:
            f.write(README)
        self.repo.index.add(['%s_000.txt' % WID, 'Readme.org'])
        self.repo.index.commit('master texts')
        # a _data branch whose tree holds only image metadata
        data_head = self.repo.create_head('_data')
        data_head.checkout()
        os.remove(self.text_path)
        os.remove(self.readme_path)
        with open(os.path.join(self.repo_dir, 'imglist'), 'w') as f:
            f.write('img\n')
        self.repo.index.add(['imglist'])
        self.repo.index.remove(['%s_000.txt' % WID, 'Readme.org'])
        self.repo.index.commit('data only')
        self.repo.heads.master.checkout()

        self.app = create_app('testing')
        self.app.config.update(
            TXTDIR=txtdir,
            MDBASE=os.path.join(self.tmp, 'system'),
            INDEX_DB_PATH=os.path.join(self.tmp, 'search.sqlite'),
            USE_GITHUB=False,
            MASTER_ONLY=True,
            RATELIMIT_ENABLED=False,
        )
        self.app_context = self.app.app_context()
        self.app_context.push()
        db.create_all()
        self.client = self.app.test_client()

    def tearDown(self):
        db.session.remove()
        db.drop_all()
        self.app_context.pop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def get(self, url):
        return self.client.get(url)

    def assertServed(self, resp):
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(b'File Not found', resp.data)
        self.assertIn('測試內容一二三'.encode('utf-8'), resp.data)

    def test_master_from_worktree(self):
        self.assertServed(self.get('/text/%s/000' % WID))

    def test_fallback_when_checked_out_on_data(self):
        self.repo.heads._data.checkout()
        self.assertFalse(os.path.exists(self.text_path))
        self.assertServed(self.get('/text/%s/000' % WID))
        # the Readme (toc) must survive the same situation
        resp = self.get('/text/%s/' % WID)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(b'File Not found', resp.data)

    def test_fallback_when_file_deleted_from_worktree(self):
        os.remove(self.text_path)
        self.assertServed(self.get('/text/%s/000' % WID))

    def test_fallback_when_file_empty_in_worktree(self):
        with open(self.text_path, 'w') as f:
            f.write('')
        self.assertServed(self.get('/text/%s/000' % WID))

    def test_fallback_to_origin_master_without_local_master(self):
        # simulate an old clone: no local master branch, only the
        # remote-tracking ref, and a working tree checked out on _data
        master_sha = self.repo.heads.master.commit.hexsha
        self.repo.git.update_ref('refs/remotes/origin/master', master_sha)
        self.repo.heads._data.checkout()
        self.repo.delete_head('master', force=True)
        self.assertServed(self.get('/text/%s/000' % WID))

    def test_missing_juan_still_reports_not_found(self):
        resp = self.get('/text/%s/999' % WID)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'File Not found', resp.data)

    def test_missing_repo_still_reports_not_found(self):
        shutil.rmtree(os.path.join(self.tmp, 'gh', WID[:4], WID))
        resp = self.get('/text/%s/000' % WID)
        self.assertEqual(resp.status_code, 200)
        self.assertIn(b'File Not found', resp.data)

    def test_edition_branch_fallback_to_origin(self):
        # an edition branch that exists only as origin/<branch>
        self.app.config['MASTER_ONLY'] = False
        wyg = self.repo.create_head('WYG')
        wyg.checkout()
        with open(self.text_path, 'w', encoding='utf-8') as f:
            f.write(TEXT.replace('測試內容一二三', '文淵閣本內容'))
        self.repo.index.add(['%s_000.txt' % WID])
        self.repo.index.commit('WYG edition')
        self.repo.git.update_ref('refs/remotes/origin/WYG',
                                 self.repo.heads.WYG.commit.hexsha)
        self.repo.heads.master.checkout()
        self.repo.delete_head('WYG', force=True)
        resp = self.get('/edition/WYG/%s/000' % WID)
        self.assertEqual(resp.status_code, 200)
        self.assertNotIn(b'File Not found', resp.data)
        self.assertIn('文淵閣本內容'.encode('utf-8'), resp.data)


if __name__ == '__main__':
    unittest.main()
