
import pytest
from mailbridge import mail, reading as api

MID = mail.encode_id('INBOX', '10', '7')


class Client:
    closed = False

    def logout(self):
        self.closed = True

    def select(self, folder, readonly):
        assert readonly and folder == '"INBOX"'
        return 'OK', []

    def response(self, key):
        assert key == 'UIDVALIDITY'
        return key, [b'10']

    def list(self):
        return 'OK', [br'(\HasNoChildren) "/" INBOX', br'(\Sent) "/" "Sent Mail"',
                      (b'() "/" {4}', b'Test'), b'']

    def status(self, folder, items):
        assert folder == '"Sent Mail"'
        return 'OK', [b'"Sent Mail" (UNSEEN 2 MESSAGES 15)']


@pytest.fixture
def client(monkeypatch):
    fake = Client()
    monkeypatch.setattr(mail, 'open_imap', lambda: fake)
    for key in ('ALLOW_ATTACHMENT_READ', 'ALLOW_ATTACHMENT_DOWNLOAD', 'ALLOW_HTML_READ'):
        monkeypatch.setenv(key, 'true')
    return fake


def test_folders(client):
    assert [f['name'] for f in api.list_folders()['folders']] == ['INBOX', 'Sent Mail', 'Test']
    assert client.closed


def test_stats(client):
    assert api.get_folder_stats('Sent Mail') == {'folder': 'Sent Mail', 'messages': 15, 'unseen': 2}

STRUCT = (b'1 (UID 7 BODYSTRUCTURE (("IMAGE" "PNG" NIL NIL NIL "BASE64" 50000000)'
          b'(("TEXT" "HTML" ("CHARSET" "UTF-8") NIL NIL "8BIT" 120 1 NIL NIL)'
          b'("TEXT" "PLAIN" NIL NIL NIL "BASE64" 8 1 NIL ("ATTACHMENT" ("FILENAME" {8}\r\nnote.txt)))'
          b' "RELATED" NIL NIL) "MIXED" NIL NIL))')


def fake_fetch(client, structure=STRUCT, sections=None):
    def uid(command, uid, request):
        assert command == 'FETCH' and uid == '7'
        if request == '(BODYSTRUCTURE)':
            if b'\r\n' in structure:
                head, rest = structure.split(b'\r\n')
                return 'OK', [(head, rest[:8]), rest[8:]]
            return 'OK', [structure]
        for part, data in (sections or {}).items():
            if request.startswith(f'(BODY.PEEK[{part}]<0.'):
                return 'OK', [(b'1 (UID 7 BODY[]', data), b')']
        raise AssertionError(request)
    client.uid = uid


def test_large_body(client):
    from mailbridge import server
    fake_fetch(client, sections={'HEADER': b'Subject: Large\r\n\r\n', '2.1': b'<p>Hello</p>'.ljust(120)})
    fetch = client.uid
    client.uid = lambda cmd, uid, req: ('OK', [b'1 (RFC822.SIZE 50000555)']) if req == '(RFC822.SIZE)' else fetch(cmd, uid, req)
    details = server.get_message(MID)
    assert details['body_text'].strip() == 'Hello' and details['subject'] == 'Large'
    assert 'note.txt' in details['attachments']


def test_nested_metadata_without_body(client, monkeypatch):
    fake_fetch(client)
    parts = api.list_attachments(MID)['attachments']
    assert parts[-1] == {'attachment_id': '2.2', 'filename': 'note.txt', 'mime': 'text/plain', 'encoded_bytes': 8}
    with pytest.raises(ValueError, match='UIDVALIDITY'):
        api.list_attachments(mail.encode_id('INBOX', '9', '7'))
    monkeypatch.delenv('ALLOW_ATTACHMENT_READ')
    with pytest.raises(ValueError, match='ALLOW_ATTACHMENT_READ'):
        api.list_attachments(MID)

def test_selective_attachment(client, monkeypatch):
    fake_fetch(client, sections={'2.2': b'aGVsbG8='})
    assert api.attachment(MID, '2.2') == ('note.txt', 'text/plain', b'hello')
    assert api.get_attachment(MID, '2.2')['content_base64'] == 'aGVsbG8='
    for part in ('1', '2.1', '2.2] BODY[]'):
        with pytest.raises(ValueError):
            api.attachment(MID, part)
    monkeypatch.setenv('ALLOW_ATTACHMENT_DOWNLOAD', 'false')
    with pytest.raises(ValueError, match='ALLOW_ATTACHMENT_DOWNLOAD'):
        api.get_attachment(MID, '2.2')

def test_html(client, monkeypatch):
    raw = b'<p onclick="bad()">ok</p><script>bad</script><img src="//track"><a href="https://track">go</a>'
    fake_fetch(client, STRUCT.replace(b'120', str(len(raw)).encode()), {'2.1': raw})
    assert api.get_message_html(MID)['html'] == '<p>ok</p>go'
    monkeypatch.delenv('ALLOW_HTML_READ')
    with pytest.raises(ValueError, match='ALLOW_HTML_READ'):
        api.get_message_html(MID)

def test_extract_without_download(client, monkeypatch):
    fake_fetch(client, sections={'2.2': b'aGVsbG8='})
    monkeypatch.delenv('ALLOW_ATTACHMENT_DOWNLOAD')
    assert api.extract_attachment_text(MID, '2.2')['text'] == 'hello'
    monkeypatch.setattr(api, 'attachment', lambda *_: ('x', 'text/plain', b'a' * 100001))
    result = api.extract_attachment_text(MID, '1')
    assert result['truncated'] and len(result['text']) == 100000

def test_docx(monkeypatch):
    import io
    import zipfile
    mime = 'application/vnd.openxmlformats-officedocument.wordprocessingml.document'
    def extract(xml):
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as doc:
            doc.writestr('word/document.xml', xml)
        monkeypatch.setattr(api, 'attachment', lambda *_: ('test.docx', mime, stream.getvalue()))
        return api.extract_attachment_text(MID, '2')['text']
    xml = '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:p><w:r><w:t>Hello</w:t></w:r></w:p></w:document>'
    assert extract(xml).strip() == 'Hello'
    with pytest.raises(ValueError):
        extract('<!DOCTYPE x>' + xml)
    with pytest.raises(ValueError):
        extract(xml + ' ' * 9000000)

def test_pdf(monkeypatch):
    import io
    from pypdf import PdfWriter
    from pypdf.generic import DecodedStreamObject, NameObject, DictionaryObject
    writer = PdfWriter()
    page = writer.add_blank_page(200, 200)
    font = DictionaryObject({NameObject('/Type'): NameObject('/Font'),
                             NameObject('/Subtype'): NameObject('/Type1'),
                             NameObject('/BaseFont'): NameObject('/Helvetica')})
    page['/Resources'][NameObject('/Font')] = DictionaryObject({NameObject('/F'): font})
    stream = DecodedStreamObject()
    stream.set_data(b'BT /F 12 Tf 10 10 Td (Hello) Tj ET')
    page[NameObject('/Contents')] = stream
    data = io.BytesIO()
    writer.write(data)
    monkeypatch.setattr(api, 'attachment', lambda *_: ('x.pdf', 'application/pdf', data.getvalue()))
    assert api.extract_attachment_text(MID, '2')['text'].strip() == 'Hello'

def test_advanced(client):
    requests = []
    def uid(command, uid, *args):
        if command == 'SEARCH':
            requests.extend(args)
            return 'OK', [b'6 7']
        if args == ('(BODYSTRUCTURE)',):
            if uid == '7':
                return 'OK', [b'1 (BODYSTRUCTURE ("TEXT" "PLAIN" NIL NIL NIL "7BIT" 2 1))']
            return 'OK', [STRUCT.replace(b'{8}\r\nnote.txt', b'"note.txt"')]
        assert 'BODY.PEEK[HEADER' in args[0]
        return 'OK', [(b'1 (FLAGS ()', b'Subject: OK\r\n')]
    client.uid = uid
    result = api.search_messages_advanced(sender='a"b', subject='hi', since='2026-01-01',
                                          before='2026-02-01', unread_only=True, has_attachment=True)
    assert requests == ['UNSEEN', 'FROM', r'"a\"b"', 'SUBJECT', '"hi"', 'SINCE', '01-Jan-2026', 'BEFORE', '01-Feb-2026']
    assert [m['subject'] for m in result['messages']] == ['OK']
    assert result['total_matches'] == 1
    with pytest.raises(ValueError):
        api.search_messages_advanced(subject='hi\r\n')
    with pytest.raises(ValueError):
        api.search_messages_advanced(since='2026-02-30')

def test_thread(client):
    def uid(command, uid, *args):
        if command == 'SEARCH':
            assert 'REFERENCES' in args and '"<root@local>"' in args
            return 'OK', [b'1 7 8 9']
        assert 'BODY.PEEK[HEADER' in args[0]
        mid = {'1': 'root', '7': 'reply', '8': 'other', '9': 'next'}[uid]
        raw = f'Message-ID: <{mid}@local>\r\nSubject: {mid}\r\n'
        if uid == '7':
            raw += 'References: <root@local>\r\n'
        if uid == '9':
            raw += 'In-Reply-To: <reply@local>\r\n'
        return 'OK', [(b'1 (FLAGS ()', raw.encode())]
    client.uid = uid
    assert [m['subject'] for m in api.get_thread(MID)['messages']] == ['root', 'reply', 'next']

def test_register():
    import asyncio
    from mcp.server.fastmcp import FastMCP
    mcp = FastMCP('offline')
    api.register(mcp)
    tools = asyncio.run(mcp.list_tools())
    assert {tool.name for tool in tools} == {
        'list_folders', 'get_folder_stats', 'list_attachments', 'get_attachment',
        'extract_attachment_text', 'get_message_html', 'search_messages_advanced', 'get_thread'}
    assert all(tool.annotations.readOnlyHint for tool in tools)

def test_attached_multipart_not_html_body(client):
    attached = STRUCT.replace(b'"RELATED" NIL NIL', b'"RELATED" NIL ("ATTACHMENT" NIL)')
    fake_fetch(client, attached)
    with pytest.raises(ValueError, match='No HTML body'):
        api.get_message_html(MID)

def test_filename_continuation(client):
    structure = STRUCT.replace(b'"FILENAME" {8}\r\nnote.txt',
                               b'"filename*0*" "utf-8\'\'my%20" "filename*1" "file.txt"')
    fake_fetch(client, structure)
    assert api.list_attachments(MID)['attachments'][-1]['filename'] == 'my file.txt'
