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
