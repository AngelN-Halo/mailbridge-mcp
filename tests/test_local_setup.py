import threading
import httpx
from mailbridge import setup


def test_local(tmp_path):
    from mailbridge.local_setup import wizard

    dest = tmp_path / "profile"
    with (
        wizard(dest, "test@example.invalid", "box.example.invalid") as srv,
        httpx.Client(trust_env=False) as c,
    ):
        job = threading.Thread(target=srv.serve_forever, daemon=True)
        job.start()
        try:
            url = srv.url
            page = c.get(url)
            assert page.status_code == 200 and "box.example.invalid" in page.text
            assert page.headers["cache-control"] == "no-store"
            assert c.get(srv.origin).status_code == 404
            assert c.get(url, headers={"Host": "other.invalid"}).status_code == 403
            data = {"password": "fixture +&!$"}
            for origin in ["null", "https://other.invalid", ""]:
                assert (
                    c.post(url, data=data, headers={"Origin": origin}).status_code
                    == 403
                )
            c.headers["Origin"] = srv.origin
            for invalid in [
                {"password": ""},
                {**data, "host": "other.invalid"},
                {**data, "ALLOW_MOVE": "true"},
            ]:
                assert c.post(url, data=invalid).status_code == 400
            assert not dest.exists()
            res = c.post(url, data=data)
            assert res.status_code == 200 and "fixture" not in res.text
            conf = setup.profile(dest)
            assert (
                conf["MAIL_READ_ONLY"] == "true"
                and conf["ALLOW_DIRECT_SEND"] == "false"
            )
            assert (
                conf["MAIL_PROVIDER"] == "mailinabox"
                and conf["MAIL_ADDRESS"] == "test@example.invalid"
            )
            assert c.post(url, data=data).status_code == 410
        finally:
            srv.shutdown()
            job.join()


def test_profile_stays_outside_source():
    import pytest
    from pathlib import Path
    from mailbridge.local_setup import wizard

    inside = Path(setup.__file__).resolve().parents[1] / "never-created"
    with pytest.raises(ValueError, match="outside"):
        wizard(inside, "test@example.invalid", "box.example.invalid")
    assert not inside.exists()


def test_prints_client_settings(tmp_path, monkeypatch, capsys):
    import json
    import sys
    from mailbridge import local_setup

    dest = tmp_path / "profile"

    def submit(url):
        def post():
            with httpx.Client(trust_env=False) as c:
                origin = url.rsplit("/", 1)[0]
                c.post(url, data={"password": "synthetic"}, headers={"Origin": origin})

        threading.Thread(target=post, daemon=True).start()
        return True

    monkeypatch.setattr(local_setup.webbrowser, "open", submit)
    monkeypatch.setattr(
        sys, "argv", ["x", "test@example.invalid", "box.example.invalid", str(dest)]
    )
    local_setup.main()
    text = capsys.readouterr().out
    server = json.loads(text[text.index("{") :])["mcpServers"]["mailbridge"]
    assert server["args"][-1] == str(dest) and "synthetic" not in text
