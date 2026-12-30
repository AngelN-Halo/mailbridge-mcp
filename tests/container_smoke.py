"""Run via docker exec -i ... python - first|restart only in a disposable offline fixture."""
import os
import json
import sys
import httpx

assert os.environ.get('MAIL_ADDRESS') == 'fixture@example.invalid'
assert os.getuid()==10001
url='http://127.0.0.1:8000/mcp'
with httpx.Client(trust_env=False) as c:
    assert c.get('http://127.0.0.1:8000/health').json()['database']=='ok'
    assert c.get(url).status_code==401
    c.headers.update({'Authorization':'Bearer '+os.environ['MCP_BEARER_TOKEN'],'Accept':'application/json, text/event-stream'})
    def rpc(method,**params):
        r=c.post(url,json={'jsonrpc':'2.0','method':method,'params':params,'id':1})
        r.raise_for_status()
        return r.json()['result']
    def tool(name,**arguments):
        return rpc('tools/call',name=name,arguments=arguments)
    assert rpc('initialize',protocolVersion='2025-06-18',clientInfo={'name':'offline','version':'1'},capabilities={})['serverInfo']['name']=='MailBridge'
    tools=rpc('tools/list')['tools']
    assert len(tools)==43
    assert tool('trash_message',message_id='invalid')['isError']
    assert tool('draft_message',to=['invalid'],subject='QA',body='test')['isError']
    def payload(result):
        assert not result['isError']
        return result.get('structuredContent') or json.loads(result['content'][0]['text'])
    if sys.argv[1]=='first' and not payload(tool('list_drafts'))['drafts']:
        result=payload(tool('draft_message',to=['fixture@example.invalid'],subject='QA',body='test'))
        assert result['state']=='pending'
        assert tool('send_reply',draft_id=result['draft_id'])['isError']
    drafts=payload(tool('list_drafts'))['drafts']
    assert len(drafts)==1 and drafts[0]['state']=='pending'
    assert tool('send_reply',draft_id=drafts[0]['draft_id'])['isError']
    assert payload(tool('get_draft',draft_id=drafts[0]['draft_id']))['state']=='pending'
    print(sys.argv[1],len(tools),'tools, health, auth, disabled trash, invalid input, pending draft OK')
