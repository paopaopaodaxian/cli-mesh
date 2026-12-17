import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core import context, store


class ContextTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.sid = 'agy_aaaaaaaa-bbb'
        env = patch.dict(os.environ, CLI_MESH_HOME=str(root / 'mesh'), CLI_MESH_AGY_BRAIN=str(root))
        env.start()
        self.addCleanup(env.stop)
        store.create_or_get_session(self.sid, initiator='agy')
        self.path = root / 'aaaaaaaa-bbbb' / '.system_generated/logs/transcript.jsonl'
        self.path.parent.mkdir(parents=True)

    def write(self, total, model='example'):
        row = dict(type='PLANNER_RESPONSE', model=model, input_tokens=total-101,
                   output_tokens=1, cache_read_tokens=100, content='private')
        with self.path.open('a') as f:
            print(json.dumps(row), file=f)

    def test_reference_is_scoped_and_estimate_is_not_cumulative(self):
        self.assertIsNone(context.report(self.sid)['controller'])
        self.write(210000)
        self.write(232081)
        self.assertIsNone(context.report(self.sid)['controller']['level'])
        row = context.calibrate(self.sid, dict(limit=512000, model='example'))['controller']
        self.assertEqual(row['trend'], [210000,232081])
        self.assertEqual(row['level'],0)
        self.assertEqual(round(row['used']/row['limit']*100),45)
        self.assertNotIn('private', str(row))
        for total,level in [(256000,1),(358400,2),(435200,3),(100000,0)]:
            self.write(total)
            self.assertEqual(context.report(self.sid)['controller']['level'],level)
        self.write(150000,'another')
        row = context.report(self.sid)['controller']
        self.assertIsNone(row['limit'])
        self.assertEqual(row['trend'],[150000])
        with self.assertRaises(ValueError):
            context.calibrate(self.sid, dict(limit=512000,model='example'))

    def test_invalid_and_clear(self):
        self.write(1200)
        for limit in (0, True, '1234', -1, 10**12, 1024.5):
            with self.assertRaises(ValueError):
                context.calibrate(self.sid,dict(model='example',limit=limit))
        context.calibrate(self.sid,dict(model='example',limit=10000))
        self.assertIsNone(context.calibrate(self.sid,dict(model='example',limit=None))['controller']['level'])

    def test_lane_index_is_matched_by_session_and_latest_turn(self):
        folder=store._session_dir(self.sid)/'.kimi'/'scope'
        folder.mkdir(parents=True)
        (folder/'main.json').write_text(json.dumps(dict(id='task',turn=3,context=2300,max_turns=3,max_tokens=3000)))
        (folder/'invalid.json').write_text('broken')
        nodes = [dict(cli='kimi', status='done',kimi_session=dict(lane='main',turn=t,id=i))
                 for i,t in [('task',2),('task',3),('other',3)]]
        lanes=context.report(self.sid,dict(canvases=[dict(nodes=nodes)]))['kimi']
        self.assertEqual(len(lanes),1)
        self.assertEqual(lanes[0]['context'],2300)
        self.assertTrue(lanes[0]['rotate'])
        self.assertNotIn('id', lanes[0])

    def test_deepseek_lane_index_defaults_and_privacy(self):
        folder=store._session_dir(self.sid)/'.deepseek'/'scope'
        folder.mkdir(parents=True)
        (folder/'main.json').write_text(json.dumps(dict(
            id='ds_task',turn=3,context=2300,max_turns=3,max_tokens=3000,total_tokens=9000)))
        (folder/'broken.json').write_text('broken')
        node=dict(cli='deepseek',status='done',label='private label',
                  cwd='/private/secret/dir',started_at='2026-01-01T00:00:00Z',
                  deepseek_session=dict(id='ds_task',lane='main',mode='reused',turn=3,
                                        context=1,max_turns=1,max_tokens=1,total_tokens=1))
        rows=context.report(self.sid,dict(canvases=[dict(nodes=[node])]))['deepseek']
        self.assertEqual(len(rows),1)
        row=rows[0]
        self.assertEqual((row['lane'],row['turn'],row['mode'],row['directory']),
                         ('main',3,'reused','dir'))
        self.assertEqual((row['context'],row['max_turns'],row['max_tokens'],row['total_tokens']),
                         (2300,3,3000,9000))
        self.assertEqual((row['reuses'],row['rotate']),(2,True))
        self.assertNotIn('id',row)
        self.assertNotIn('/private/secret/dir',json.dumps(row))

        (folder/'default.json').write_text(json.dumps(dict(
            id='ds_default',turn=1,context=120,total_tokens=500)))
        default_node=dict(cli='deepseek',status='done',label='default',cwd='/private/default',
                          deepseek_session=dict(id='ds_default',lane='auto-2',mode='new',turn=1))
        row=context.report(self.sid,dict(canvases=[dict(nodes=[default_node])]))['deepseek'][0]
        self.assertEqual((row['max_turns'],row['max_tokens'],row['context'],row['total_tokens'],
                          row['reuses'],row['rotate']),(8,128000,120,500,0,False))

    def test_deepseek_running_uses_info_and_skips_current_reuse(self):
        nodes=[
            dict(cli='deepseek',status='running',label='work',cwd='/private/work',
                 started_at='2',deepseek_session=dict(
                     id='ds_work',lane='work',mode='reused',turn=2,context=1200,
                     max_turns=6,max_tokens=5000,total_tokens=7000)),
            dict(cli='deepseek',status='running',label='next',cwd='/private/work',
                 started_at='1',deepseek_session=dict(
                     id='ds_next',lane='next',mode='reused',turn=3,context=900,
                     max_turns=6,max_tokens=5000,total_tokens=2100)),
            dict(cli='deepseek',status='running',label='new',cwd='/private/work',
                 started_at='0',deepseek_session=dict(
                     id='',lane='main',mode='new',turn=1,context=None,
                     max_turns=8,max_tokens=48000,total_tokens=None)),
        ]
        rows=context.report(self.sid,dict(canvases=[dict(nodes=nodes)]))['deepseek']
        by={row['lane']:row for row in rows}
        self.assertEqual(set(by),{'work','next','main'})
        self.assertEqual((by['work']['turn'],by['work']['total_tokens'],by['work']['reuses'],
                          by['work']['context'],by['work']['running'],by['work']['rotate']),
                         (2,7000,0,1200,True,False))
        self.assertEqual((by['next']['turn'],by['next']['reuses']),(3,1))
        self.assertIsNone(by['main']['total_tokens'])
        self.assertIsNone(by['main']['context'])
        self.assertEqual(by['main']['reuses'],0)

    def test_deepseek_ignores_legacy_fresh_failed_rotated_and_kimi_unchanged(self):
        folder=store._session_dir(self.sid)/'.deepseek'/'scope'
        folder.mkdir(parents=True)
        (folder/'main.json').write_text(json.dumps(dict(
            id='ds_task',turn=2,context=2300,max_turns=8,max_tokens=48000,total_tokens=9000)))
        base=dict(lane='main',mode='reused',turn=2,id='ds_task',context=2300,
                  max_turns=8,max_tokens=48000,total_tokens=9000)
        nodes=[
            dict(cli='deepseek',status='done',deepseek_session=base),
            dict(cli='deepseek',status='done',deepseek_session=dict(base,mode='fresh')),
            dict(cli='deepseek',status='done',deepseek_session=dict(base,mode='rotated')),
            dict(cli='deepseek',status='failed',deepseek_session=base),
            dict(cli='deepseek',status='done',deepseek_session=dict(base,turn=1)),
            dict(cli='deepseek',status='running',deepseek_session=dict(base,mode='rotated')),
            dict(cli='deepseek',status='done'),
            dict(cli='deepseek',status='done',deepseek_session=dict(lane='main',turn=1)),
        ]
        rows=context.report(self.sid,dict(canvases=[dict(nodes=nodes)]))['deepseek']
        self.assertEqual(len(rows),1)
        self.assertEqual((rows[0]['turn'],rows[0]['reuses'],rows[0]['total_tokens']),
                         (2,1,9000))

        kfolder=store._session_dir(self.sid)/'.kimi'/'scope'
        kfolder.mkdir(parents=True)
        (kfolder/'main.json').write_text(json.dumps(dict(
            id='k_task',turn=2,context=100,max_turns=3,max_tokens=3000)))
        knode=dict(cli='kimi',status='done',label='k',cwd='/private/k',
                   kimi_session=dict(lane='main',turn=2,id='k_task'))
        krow=context.report(self.sid,dict(canvases=[dict(nodes=[knode])]))['kimi'][0]
        self.assertEqual(set(krow),{'lane','turn','mode','directory','task','at','running',
                                    'context','max_turns','max_tokens','rotate'})

    def test_http_reference_requires_local_origin_and_header(self):
        import threading
        import urllib.request
        from urllib.error import HTTPError
        from core import server
        self.write(10000)
        srv = server.create_server('127.0.0.1',0)
        self.addCleanup(srv.server_close)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        self.addCleanup(srv.shutdown)
        origin = f'http://127.0.0.1:{srv.server_port}'
        url = f'{origin}/api/sessions/{self.sid}/context'
        req = urllib.request.Request(url, b'{"limit":512000,"model":"example"}',
                                    {'Origin':origin,'Content-Type':'application/json'})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with self.assertRaises(HTTPError) as caught:
            opener.open(req, timeout=3)
        self.assertEqual(caught.exception.code, 403)
        caught.exception.close()
        req.add_header('X-CLI-Mesh-Review','1')
        with opener.open(req,timeout=3) as response:
            self.assertEqual(json.load(response)['controller']['limit_source'],'reference')
        with opener.open(url,timeout=3) as response:
            self.assertEqual(json.load(response)['controller']['limit'],512000)
