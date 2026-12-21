"""Read the main story of Word 97–2003 binary documents without running Office."""
import re
from struct import unpack_from

from .source_locations import LocatedText


def read_word_binary(path, limit):
    import olefile

    text = LocatedText(limit)
    with olefile.OleFileIO(path) as package:
        if not package.exists('WordDocument') or package.get_size('WordDocument') > 100_000_000:
            return text.result('没有可用的旧版 Word 正文')
        with package.openstream('WordDocument') as main:
            fib = main.read(0x1AA)
            identifier, version = unpack_from('<HH',fib)
            if identifier != 0xA5EC or version < 0x00C1:
                return text.result('不支持此旧版 Word 格式')
            flags, = unpack_from('<H',fib,10)
            if flags & 0x8100:
                return text.result('此 Word 文档受加密保护')
            story_length, = unpack_from('<I',fib,0x4C)
            # MS-DOC FibRgFcLcb97.fcClx identifies the piece table in the table stream.
            offset, size = unpack_from('<II',fib,0x1A2)
            table_name = '1Table' if flags & 0x0200 else '0Table'
            if not size or size > 8_000_000 or not package.exists(table_name):
                return text.result('未找到旧版 Word 正文索引')
            with package.openstream(table_name) as table:
                table.seek(offset)
                clx = table.read(size)
            pos = 0
            while pos+3 <= len(clx) and clx[pos] == 1:
                pos += 3 + unpack_from('<H',clx,pos+1)[0]
            if pos+5 > len(clx) or clx[pos] != 2:
                return text.result('旧版 Word 正文索引不完整')
            length, = unpack_from('<I',clx,pos+1)
            if length < 4 or (length-4) % 12 or pos+5+length > len(clx):
                return text.result('旧版 Word 正文索引不完整')
            count = (length-4)//12
            plc = memoryview(clx)[pos+5:pos+5+length]
            blocks = []
            remaining = limit
            for index in range(count):
                start, end = unpack_from('<II',plc,index*4)
                if start >= story_length or not remaining:
                    break
                chars = min(end,story_length)-start
                if chars <= 0:
                    continue
                chars = min(chars,remaining)
                position, = unpack_from('<I',plc,4*(count+1)+8*index+2)
                compressed = bool(position & 0x40000000)
                position &= 0x3FFFFFFF
                main.seek(position//2 if compressed else position)
                blocks.append(main.read(chars if compressed else chars*2)
                              .decode('cp1252' if compressed else 'utf-16le','replace'))
                remaining -= chars
    body = ''.join(blocks).replace('\r','\n').replace('\x07',' | ').replace('\x0b','\n')
    body = re.sub(r'[\x00-\x08\x0c-\x1f]', '',body)
    text.append(body,'正文')
    return text.result('' if body.strip() else '未找到旧版 Word 正文')
