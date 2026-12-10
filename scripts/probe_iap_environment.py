"""Manual isolated diagnostic; NOT a release acceptance test.
Run: python -m pytest -q -s scripts/probe_iap_environment.py
Uses the existing synthetic MongoDB fixture and a mocked subscriber provider.
Reported pytest pass means the probe completed, not that isolation is correct.
"""
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend" / "tests"))
import asyncio
import json
from unittest.mock import AsyncMock
import httpx
import pytest
from test_password_boundary_http import server, payload

@pytest.mark.parametrize('route', ['webhook','sync'])
@pytest.mark.parametrize('environment', ['SANDBOX','PRODUCTION','ABSENT'])
def test_probe(server, monkeypatch, route, environment):
    async def run():
        await server.startup()
        monkeypatch.setenv('REVENUECAT_WEBHOOK_TOKEN','synthetic-environment-probe')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server.app),base_url='http://test') as client:
            account=(await client.post('/api/auth/register',json=payload('environment-probe-password'))).json()
            uid=account['user']['id']
            if route=='webhook':
                event={'id':'probe-event','app_user_id':uid,'type':'NON_RENEWING_PURCHASE','product_id':server.FREEZE_PACK_5_ID,'transaction_id':'probe-transaction'}
                if environment!='ABSENT': event['environment']=environment
                args={'headers':{'Authorization':'Bearer synthetic-environment-probe'},'json':{'event':event}}
            else:
                entry={'id':'probe-transaction'}
                if environment!='ABSENT': entry['is_sandbox']=environment=='SANDBOX'
                monkeypatch.setattr(server,'_rc_get_subscriber',AsyncMock(return_value={'non_subscriptions':{server.FREEZE_PACK_5_ID:[entry]}}))
                args={'headers':{'Authorization':'Bearer '+account['token']},'json':{'product_id':server.FREEZE_PACK_5_ID}}
            first=await client.post('/api/iap/'+route,**args)
            user=await server.db.users.find_one({'id':uid})
            retry=await client.post('/api/iap/'+route,**args)
            final=await server.db.users.find_one({'id':uid})
            print(json.dumps({'route':route,'input_environment':environment,'status':first.status_code,'balance':user.get('freezes_available',0),'retry_status':retry.status_code,'retry_balance':final.get('freezes_available',0)}))
    asyncio.run(run())
