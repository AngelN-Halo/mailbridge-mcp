"""Container-only test harness; run offline with synthetic identity and a new test volume."""
import os
import runpy
import secrets
import threading
import time
import uvicorn
from mailbridge import server, store

assert os.environ['MAIL_ADDRESS']=='fixture@example.invalid'
os.environ['MCP_BEARER_TOKEN']=secrets.token_urlsafe(36)
store.bind_account(os.environ['MAIL_ADDRESS'])
service=uvicorn.Server(uvicorn.Config(server.http_app(), host='127.0.0.1',port=8000,access_log=False))
worker=threading.Thread(target=service.run,daemon=True)
worker.start()
try:
    for _ in range(100):
        if service.started: break
        time.sleep(.05)
    assert service.started
    runpy.run_path('/checks/container_smoke.py')
finally:
    service.should_exit=True
    worker.join(timeout=10)
    assert not worker.is_alive()
