import pytest
from mailbridge import server, outgoing


def test_registry(monkeypatch):
    names = {t.name for t in server.mcp._tool_manager.list_tools()}
    assert len(names) == 43 and {'save_native_draft','list_native_drafts','get_native_draft'} <= names
    assert {'draft_forward','list_attachments','undo_bulk_move','mailbox_digest'} <= names
    monkeypatch.setattr(outgoing,'send_draft',lambda draft_id: {'id':draft_id})
    assert server.send_reply('test') == {'id':'test'}


def test_profile_binding(monkeypatch,tmp_path):
    monkeypatch.setenv('AUDIT_DB',str(tmp_path/'db'))
    server.store.bind_account('one@example.invalid')
    server.store.bind_account('one@example.invalid')
    with pytest.raises(ValueError): server.store.bind_account('two@example.invalid')


def test_access(monkeypatch,tmp_path):
    import secrets
    from starlette.testclient import TestClient
    monkeypatch.setenv('AUDIT_DB',str(tmp_path/'db'))
    monkeypatch.delenv('MCP_BEARER_TOKEN',raising=False)
    with pytest.raises(ValueError): server.http_app()
    token=secrets.token_urlsafe(36)
    monkeypatch.setenv('MCP_BEARER_TOKEN',token)
    headers={'Authorization':'Bearer '+token,'Accept':'application/json, text/event-stream'}
    body={'id':1,'jsonrpc':'2.0','method':'tools/list','params':{}}
    with TestClient(server.http_app()) as c:
        assert c.get('/health').status_code==200
        assert c.get('/mcp').status_code==401
        assert c.post('/mcp',json=body,headers={'authorization':'Bearer '+secrets.token_urlsafe(36)}).status_code==401
        assert c.post('/mcp',json=body,headers={**headers,'Origin':'https://other.invalid'}).status_code==403
        assert len(c.post('/mcp',json=body,headers=headers).json()['result']['tools'])==43
