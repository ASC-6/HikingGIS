from datetime import datetime, timedelta, timezone
from dataclasses import asdict
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from threading import Event, Thread
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import http.client
import json
import sqlite3
import time

import pytest
from fastapi import HTTPException
from app import cog_entry as cog, cog_https as https

ITEM='S2A_T10SEG_20300102T110000_L2A'
DATA=(b'x'*96,b'other',b'last')
DEADLINE=.50

@pytest.mark.parametrize('action',['time','cancel'])
def test_slow_loopback_persists_terminal_state(tmp_path,monkeypatch,action):
    monkeypatch.setattr(cog,'TRANSFER_TTL_S',DEADLINE if action=='time' else 3)
    reads=[]
    begun=Event()
    sent=Event()
    stopped=Event()
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            reads.append(self.path)
            self.send_response(200)
            self.send_header('Content-Type',https.CONTENT_TYPE)
            self.send_header('Content-Length','96')
            self.send_header('ETag','"B04"')
            self.send_header('Connection','close')
            self.end_headers()
            begun.set()
            for i in range(96):
                if stopped.is_set():break
                try:
                    self.wfile.write(b'x')
                    self.wfile.flush()
                    sent.set()
                except OSError:
                    break
                time.sleep(.025)
        def log_message(self,*args):pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    server.timeout=.1
    worker=Thread(target=server.serve_forever,args=(.02,),daemon=True)
    worker.start()
    monkeypatch.setattr(https,'_default_connection',
        lambda:http.client.HTTPConnection('127.0.0.1',server.server_port,timeout=4))
    assets=[cog.QualifiedBand(ITEM,band,len(data),f'"{band}"',sha256(data).hexdigest())
            for band,data in zip(cog.ROLES,DATA,strict=True)]
    db=tmp_path/'grants.sqlite'
    with sqlite3.connect(db) as conn:conn.execute(https.STATE_DDL)
    clock=datetime.now(timezone.utc)
    fmt=lambda x:x.strftime('%Y-%m-%dT%H:%M:%SZ')
    grant=dict(grant_id='a'*32,purpose=https.PURPOSE,item_id=ITEM,budget_bytes=sum(a.size_bytes for a in assets),
          assets=[asdict(a) for a in assets],not_before=fmt(clock-timedelta(seconds=2)),expires=fmt(clock+timedelta(minutes=2)))
    gf=tmp_path/'grant.json'; gf.write_text(json.dumps(grant),encoding='ascii')
    entry=cog.CogEntry(SimpleNamespace(root=tmp_path,check_disk=lambda n:None),catalogue=[assets],
        publish=lambda **args:pytest.fail('incomplete file published'),
        operator_grant=https.OperatorGrant(gf,sha256(gf.read_bytes()).hexdigest(),db))
    plan=entry.plan(ITEM)
    ident=plan['plan_id']
    confirm=cog.ConfirmCog(confirmed=True,**{k:plan[k] for k in ('plan_id','plan_sha256','purpose','budget_bytes')})
    result={}
    def submit():
        try:entry.confirm(confirm)
        except HTTPException as exc:result['error']=exc
    t=Thread(target=submit,daemon=True)
    try:
        t.start(); assert begun.wait(1) and sent.wait(1)
        if action=='cancel':
            journal=tmp_path/'https-cog-ledgers'/f'{ident}.jsonl'
            until=time.monotonic()+1
            while 'RESERVE' not in journal.read_text():
                assert time.monotonic()<until, 'body reader never reserved bytes'
                time.sleep(.01)
            assert entry.cancel(ident)=={'cancelled':True}
        t.join(1.25)
        assert not t.is_alive(), 'slow trickle kept read blocked past the configured deadline or cancellation'
        reason='TIME_LIMIT' if action=='time' else 'CANCELLED'
        phase='failed' if action=='time' else 'cancelled'
        observed=entry.observe(ident)
        assert result['error'].status_code==409
        assert observed['reason']==reason and observed['phase']==phase and observed['attempts']==1
        assert 0<=observed['body_bytes']<=observed['body_bytes']+observed['pending']<=96
        records=[json.loads(r) for r in (tmp_path/'https-cog-ledgers'/f'{ident}.jsonl').read_text().splitlines()]
        assert records[-1]['event']=='STOP' and records[-1]['reason']==reason
        assert all(r['written']==0 for r in records)
        assert not list((tmp_path/'.staging').iterdir())
        assert len(reads)==1 and reads[0].endswith('/B04.tif')
        with pytest.raises(HTTPException,match='409'):entry.confirm(confirm)
        with sqlite3.connect(db) as conn:assert conn.execute('select count(*) from cog_https_grants').fetchone()==(1,)
    finally:
        stopped.set(); server.shutdown(); server.server_close(); t.join(2)
