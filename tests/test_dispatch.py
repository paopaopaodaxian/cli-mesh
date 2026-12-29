"""0.2 acceptance checks across real stdio processes and independent clients."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
from unittest.mock import patch

from core import brief, history, runner, store


class DispatchTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cwd = Path(tmp.name)
        env = patch.dict(os.environ, CLI_MESH_HOME=str(self.cwd / 'data'), CLI_MESH_MAX_CONCURRENT='2')
        env.start()
        self.addCleanup(env.stop)
        store.create_or_get_session("s", "Demo", "shell")
        store.create_canvas("s", "DAG", canvas_id="c")
        self.options = dict(session_id="s", canvas_id="c", cwd=str(self.cwd), cli="shell", label="Demo")

    def wait(self, nid, state=None):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            meta = store.get_node('s', 'c', nid)
            if meta['status'] in ([state] if state else ['failed', 'done', 'blocked']):
                return meta
            time.sleep(0.04)
        self.fail((nid, meta['status'], meta.get('reason')))

    def test_stdio_detach_limit_and_join(self):
        def rpc(tool, **args):
            req = {'jsonrpc':'2.0', 'id':1, 'method':'tools/call',
                   'params':{'name':tool, 'arguments':args}}
            p.stdin.write(json.dumps(req) + '\n')
            p.stdin.flush()
            result = json.loads(p.stdout.readline())['result']
            self.assertFalse(result.get('isError'), result)
            return json.loads(result['content'][0]['text'])
        with subprocess.Popen([sys.executable, str(runner.PROJECT_ROOT/'cli_mesh.py'), 'mcp'],
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as p:
            # All three wait on a release file. A synchronous server would time out.
            for nid in 'abc':
                node = rpc('dispatch_cli', **self.options, node_id=nid, background=True,
                           idle_timeout=4, prompt=f'touch {nid}; while [ ! -f release ]; do sleep .05; done')['node']
                self.assertIn(node['status'], ['queued','running'])
            rpc('dispatch_cli', **self.options, node_id='join', parent_ids=list('abc'),
                background=True, prompt='echo finished > out', verify_cmd='test -s out')
            self.assertEqual(len(rpc('get_canvas_status', session_id='s', canvas_id='c')['canvas']['nodes']), 4)
            p.stdin.close()
            p.wait(timeout=2)
        try:
            deadline = time.monotonic() + 3
            while sum((self.cwd/n).exists() for n in 'abc') < 2 and time.monotonic() < deadline:
                time.sleep(.03)
            time.sleep(.3)
            self.assertEqual(sum((self.cwd/n).exists() for n in 'abc'), 2)
            self.assertFalse((self.cwd/'out').exists())
        finally:
            (self.cwd/'release').touch()
        self.assertEqual(self.wait('join')['verification'], 'passed')

    def test_conflict_and_duplicate_protect_history(self):
        opts = dict(self.options, artifacts=['x'], prompt='echo original > x')
        old = runner.run_node(**opts, node_id='first')
        with self.assertRaises(ValueError):
            runner.run_node(**opts, node_id='first')
        store.create_node('s','c',node_id='busy',status='running',cwd=str(self.cwd),artifacts=['./x'])
        with self.assertRaises(ValueError):
            runner.rerun_node('s','c','first')
        self.assertEqual(history.list_runs('s','c','first')[0]['run_id'],old['run_id'])

    def test_retry_and_dependency(self):
        runner.run_node(**self.options, node_id='producer', background=True, max_retries=1,
                        prompt='if [ ! -f flag ]; then touch flag; sleep .2; exit 8; fi; echo ok')
        runner.run_node(**self.options, node_id='consumer', parent_ids=['producer'],
                        background=True, prompt='echo ok')
        self.assertEqual(self.wait('consumer')['status'], 'done')
        runs = history.list_runs('s','c','producer')
        self.assertEqual([r['status'] for r in runs], ['done','failed'])
        self.assertEqual(runs[1]['exit_code'], 8)
        store.gc(days=0, max_canvases=0, mode='prune_logs')
        for r in runs:
            self.assertEqual(history.read_logs('s','c','producer',r['run_id'])['log'], '')

    def test_idle_timeout_no_retry(self):
        node = runner.run_node(**self.options, prompt='sleep 5', idle_timeout=1, max_retries=2)
        self.assertTrue(node['timed_out'])
        self.assertEqual(node['attempt'], 1)
        self.assertEqual(node['status'],'failed')

        receipt = brief.acceptance([node], [node['node_id']], 'attention', 'delta')
        item = receipt['nodes'][0]
        self.assertEqual(item['run_id'], node['run_id'])
        self.assertEqual(item['recovery'], {'tool': 'recover_tasks', 'action': 'preview'})

    def test_verifier_cannot_delete_deliverable(self):
        node = runner.run_node(**self.options, prompt="echo test > result.txt",
                               artifacts=["result.txt"], verify_cmd="mv result.txt rejected.txt")
        self.assertEqual(node['verification'], 'failed')
        self.assertEqual(node['status'], 'failed')

    def test_old_data_and_log_roundtrip(self):
        store.create_node('s', 'c', node_id='old', cwd=str(self.cwd), prompt='echo v2', status='done')
        store.append_log('s','c','old','v1')
        runner.rerun_node('s','c','old',blocking=True)
        runs = history.list_runs('s','c','old')
        self.assertEqual([r['attempt'] for r in runs], [2, 1])
        self.assertEqual(history.read_logs('s','c','old',runs[1]['run_id'])['lines'], ['v1'])
        self.assertEqual(history.read_logs('s','c','old',runs[0]['run_id'])['lines'], ['v2'])

    def test_history_interfaces_and_gc(self):
        import threading
        import urllib.request
        from core import mcp_server, server
        node = runner.run_node(**self.options, node_id='h', prompt='echo before; echo after')
        runner.rerun_node('s', 'c', 'h', blocking=True)
        args = dict(session_id='s', canvas_id='c', node_id='h')
        versions = mcp_server._handle_tool_call('get_node_runs', dict(args, view='full'))['runs']
        self.assertEqual([r['attempt'] for r in versions], [2, 1])
        self.assertEqual(versions[-1]['run_id'], node['run_id'])
        old = mcp_server._handle_tool_call('get_node_runs', dict(args, run_id=node['run_id'], tail=1))
        self.assertEqual(old['lines'], ['after'])
        srv = server.create_server('127.0.0.1', 0)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        try:
            base = f'http://127.0.0.1:{srv.server_port}/api/nodes/s/c/h/'
            with urllib.request.urlopen(base+'runs') as resp:
                self.assertEqual(json.load(resp)['runs'], versions)
            with urllib.request.urlopen(base+'logs?run_id='+node['run_id']+'&tail=1') as resp:
                self.assertEqual(json.load(resp)['lines'], ['after'])
        finally:
            srv.shutdown()
            srv.server_close()
        store.gc(days=0, max_canvases=0, mode='prune_logs')
        for r in versions:
            logs = history.read_logs('s','c','h',r['run_id'])
            self.assertEqual(logs['log'], '')
            self.assertTrue(logs['log_pruned'])

    def test_queue_not_collected_and_no_side_effect_on_block(self):
        runner.run_node(**self.options, node_id='a', background=True, prompt='sleep .5; exit 3')
        runner.run_node(**self.options, node_id='b', background=True, prompt='touch unexpected', parent_ids=['a'])
        self.assertEqual(store.gc(days=0, max_canvases=0, mode='delete_all')['affected_canvases'],0)
        self.assertEqual(self.wait('b')['status'],'blocked')
        self.assertFalse((self.cwd/'unexpected').exists())

    def test_validation_before_retry_or_execution(self):
        for spec in (dict(max_retries=3),dict(max_retries=-1),dict(max_retries=True),
                     dict(verify_cmd=2),dict(allow_overlap='false')):
            with self.assertRaises(ValueError):
                runner.run_node(**self.options, prompt='touch unexpected', **spec)
        self.assertFalse((self.cwd/'unexpected').exists())

    def test_session_separates_failed_and_blocked(self):
        runner.run_node(**self.options,node_id='a',prompt='exit 2')
        runner.run_node(**self.options,node_id='b',prompt='exit 0',parent_ids=['a'])
        session = store.list_sessions()[0]
        self.assertEqual(session['failed_nodes'],1)
        self.assertEqual(session['blocked_nodes'],1)
        self.assertEqual(session['status'],'failed')
        store.update_node('s','c','a',status='done')
        self.assertEqual(store.list_sessions()[0]['status'],'blocked')
