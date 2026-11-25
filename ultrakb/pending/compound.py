"""Read complete compound files and their standard Package payload without activation."""

import io
import struct

import olefile

from ultrakb.pending.budget import BudgetWait


def native_payload(data):
    """MS-OLEDS Ole10Native: bounded ANSI strings followed by a counted native file."""
    if len(data) < 8:
        raise ValueError("Truncated Ole10Native header")
    declared = struct.unpack_from("<I", data)[0]
    if declared > len(data) - 4:
        raise ValueError("Truncated Ole10Native record")
    end = 4 + declared
    offset = 6  # NativeDataSize and WORD flags.

    def string():
        nonlocal offset
        finish = data.find(b"\0", offset, end)
        if finish < 0:
            raise ValueError("Unterminated Ole10Native string")
        raw_label = data[offset:finish]
        offset = finish + 1
        for encoding in ("utf-8", "gb18030", "cp1252"):
            try:
                return raw_label.decode(encoding)
            except UnicodeDecodeError:
                continue
        return raw_label.decode("utf-8", errors="replace")

    filename = string()
    string()  # Original path is only a label, never a filesystem target.
    offset += 8  # Reserved DWORDs.
    string()
    if offset + 4 > end:
        raise ValueError("Ole10Native has no native file size")
    size = struct.unpack_from("<I", data, offset)[0]
    offset += 4
    if size > end - offset:
        raise ValueError("Ole10Native file is truncated")
    return data[offset : offset + size], filename


def extract_ole10_filename(data: bytes) -> str | None:
    """Best-effort clean basename from an OLE2 ``Ole10Native`` wrapper, if present."""
    if not data.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"):
        return None
    try:
        with olefile.OleFileIO(
            io.BytesIO(data), raise_defects=olefile.DEFECT_INCORRECT
        ) as compound:
            for path in compound.listdir(streams=True, storages=False):
                if len(path) == 1 and path[0].lower() == "\x01ole10native":
                    _, label = native_payload(compound.openstream(path).read())
                    cleaned = label.replace("\\", "/").rsplit("/", 1)[-1].strip()
                    if cleaned and cleaned not in {".", ".."}:
                        return cleaned
    except Exception:
        return None
    return None


def inspect_compound(data, meter):
    with olefile.OleFileIO(io.BytesIO(data), raise_defects=olefile.DEFECT_INCORRECT) as compound:
        paths = compound.listdir(streams=True, storages=False)
        special = {}
        for path in paths:
            size = compound.get_size(path)
            if size > meter.remaining:
                raise BudgetWait("Compound stream exceeds decompression budget")
            value = compound.openstream(path).read()
            meter.consume(len(value))
            if len(value) != size:
                raise ValueError("Compound stream is truncated")
            if len(path) == 1:
                special[path[0].lower()] = value
        if "\x01ole10native" in special:
            payload, filename = native_payload(special["\x01ole10native"])
            return payload, filename, None
        # MS-CFB stream names are case-insensitive; WPS/Word write both "Package" and "package".
        if "package" in special:
            return special["package"], "package.bin", None
        kinds = [
            extension
            for stream, extension in (
                ("worddocument", "doc"),
                ("workbook", "xls"),
                ("book", "xls"),
                ("powerpoint document", "ppt"),
            )
            if stream in special
        ]
        if len(set(kinds)) == 1:
            return data, None, kinds[0]
        if kinds:
            raise ValueError("Ambiguous compound document type")
        if any(
            path[-1].lower() in {"worddocument", "workbook", "book", "powerpoint document"}
            for path in paths
        ):
            return None, None, "requires_container_rebuild"
        return None, None, "private_object"
