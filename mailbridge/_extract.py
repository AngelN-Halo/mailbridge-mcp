
"""One-shot extraction worker. Only stdin/stdout carry content."""
import os
import resource
import sys


def restrict(event, args):
    if event.startswith(('socket.', 'subprocess.', 'os.exec', 'os.system', 'os.fork')):
        raise PermissionError
    if event == 'open' and args[2] & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC):
        raise PermissionError


def docx(data):
    import io
    import zipfile
    from xml.parsers import expat

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        info = archive.getinfo('word/document.xml')
        if info.file_size > 8_000_000 or info.compress_type not in (0, 8):
            raise ValueError
        xml = archive.read(info)
    parser = expat.ParserCreate(namespace_separator=' ')
    chunks = []

    def reject(*args):
        raise ValueError

    def start(name, attrs):
        parser.CharacterDataHandler = chunks.append if name.endswith(' t') else None

    def end(name):
        parser.CharacterDataHandler = None
        if name.endswith(' p'):
            chunks.append('\n')

    parser.StartDoctypeDeclHandler = reject
    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.Parse(xml, True)
    return ''.join(chunks)


def extract(mime, data):
    if mime == 'application/vnd.openxmlformats-officedocument.wordprocessingml.document':
        return docx(data)
    if mime == 'application/pdf':
        import io
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted or len(reader.pages) > 100:
            raise ValueError
        text = ''
        for page in reader.pages:
            text += page.extract_text() + '\n'
            if len(text) > 100000:
                break
        return text
    if mime == 'text/plain':
        return data.decode('utf-8-sig', 'replace')
    raise ValueError


if __name__ == '__main__':
    for key, limit in ((resource.RLIMIT_AS, 384 << 20), (resource.RLIMIT_CPU, 4),
                       (resource.RLIMIT_FSIZE, 0), (resource.RLIMIT_CORE, 0),
                       (resource.RLIMIT_NOFILE, 32), (resource.RLIMIT_NPROC, 0)):
        resource.setrlimit(key, (limit, limit))
    sys.addaudithook(restrict)
    data = sys.stdin.buffer.read(5_000_001)
    if len(data) > 5_000_000:
        sys.exit(1)
    text = extract(sys.argv[1], data)
    sys.stdout.buffer.write(text[:100001].encode('utf8', 'replace'))
