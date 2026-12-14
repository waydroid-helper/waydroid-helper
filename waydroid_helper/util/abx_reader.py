import base64
import struct
import xml.etree.ElementTree as ET
from pathlib import Path


class AbxDecodeError(Exception):
    pass

class XmlType:
    START_DOCUMENT = 0
    END_DOCUMENT = 1
    START_TAG = 2
    END_TAG = 3
    TEXT = 4
    ATTRIBUTE = 15

class DataType:
    TYPE_NULL = 1 << 4
    TYPE_STRING = 2 << 4
    TYPE_STRING_INTERNED = 3 << 4
    TYPE_BYTES_HEX = 4 << 4
    TYPE_BYTES_BASE64 = 5 << 4
    TYPE_INT = 6 << 4
    TYPE_INT_HEX = 7 << 4
    TYPE_LONG = 8 << 4
    TYPE_LONG_HEX = 9 << 4
    TYPE_FLOAT = 10 << 4
    TYPE_DOUBLE = 11 << 4
    TYPE_BOOLEAN_TRUE = 12 << 4
    TYPE_BOOLEAN_FALSE = 13 << 4


class AbxReader:
    MAGIC = b"ABX\0"

    def __init__(self, filename: str | Path):
        self.filename = filename

    def read(self, is_multi_root=False, *, allow_text=False) -> ET.Element:
        """Read one file into an ElementTree, accepting plain XML when requested.

        Android may store the same metadata file as either ABX or UTF-8 XML.
        Inspect and parse the same open file so a concurrent replacement cannot
        change its format between the check and the read. Each document has its
        own string table, including when this reader is reused after an error.
        """
        with open(self.filename, "rb") as stream:
            if stream.read(len(self.MAGIC)) != self.MAGIC:
                if not allow_text:
                    raise AbxDecodeError("Invalid magic number")
                stream.seek(0)
                return ET.fromstring(stream.read().decode("utf-8", errors="replace"))
            self.stream = stream
            self.interned_strings: list[str] = []
            return self._read_document(is_multi_root)

    def _read_document(self, is_multi_root: bool) -> ET.Element:
        self.skip_header_extension()

        element_stack = []
        root = None
        if is_multi_root:
            root = ET.Element("root")
            element_stack.append(root)

        while True:
            token_bytes = self.stream.read(1)
            if not token_bytes:
                break
            token = token_bytes[0]
            xml_type = token & 0x0F
            data_type = token & 0xF0

            if xml_type == XmlType.START_DOCUMENT:
                continue
            elif xml_type == XmlType.END_DOCUMENT:
                if not element_stack or (is_multi_root and len(element_stack) == 1):
                    break
                raise AbxDecodeError("Unclosed elements at END_DOCUMENT")
            elif xml_type == XmlType.START_TAG:
                if data_type != DataType.TYPE_STRING_INTERNED:
                    raise AbxDecodeError("Invalid START_TAG type")
                tag = self.read_interned_string()
                element = ET.Element(tag)
                if not element_stack:
                    root = element
                else:
                    element_stack[-1].append(element)
                element_stack.append(element)
            elif xml_type == XmlType.END_TAG:
                tag = self.read_interned_string()
                if not element_stack or (is_multi_root and len(element_stack) == 1):
                    raise AbxDecodeError("Unexpected END_TAG")
                if element_stack[-1].tag != tag:
                    raise AbxDecodeError("Mismatched END_TAG")
                element_stack.pop()
            elif xml_type == XmlType.TEXT:
                value = self.read_string_raw()
                if not value.strip():
                    continue
                if not element_stack:
                    raise AbxDecodeError("Unexpected TEXT")
                element = element_stack[-1]
                element.text = (element.text or "") + value
            elif xml_type == XmlType.ATTRIBUTE:
                name = self.read_interned_string()
                value = self.read_value_by_type(data_type)
                if not element_stack:
                    raise AbxDecodeError("Unexpected ATTRIBUTE")
                element_stack[-1].set(name, value)
            else:
                # Skip unknown
                self.read_value_by_type(data_type)

        if len(element_stack) > int(is_multi_root):
            raise AbxDecodeError("Unclosed elements at end of file")
        if root is None:
            raise AbxDecodeError("No root element found")

        return root

    def read_value_by_type(self, dtype):
        if dtype == DataType.TYPE_NULL:
            return "null"
        elif dtype == DataType.TYPE_BOOLEAN_TRUE:
            return "true"
        elif dtype == DataType.TYPE_BOOLEAN_FALSE:
            return "false"
        elif dtype == DataType.TYPE_INT:
            return str(self.read_int())
        elif dtype == DataType.TYPE_INT_HEX:
            return hex(self.read_int())
        elif dtype == DataType.TYPE_LONG:
            return str(self.read_long())
        elif dtype == DataType.TYPE_LONG_HEX:
            return hex(self.read_long())
        elif dtype == DataType.TYPE_FLOAT:
            return str(self.read_float())
        elif dtype == DataType.TYPE_DOUBLE:
            return str(self.read_double())
        elif dtype == DataType.TYPE_STRING:
            return self.read_string_raw()
        elif dtype == DataType.TYPE_STRING_INTERNED:
            return self.read_interned_string()
        elif dtype == DataType.TYPE_BYTES_HEX:
            length = self.read_short()
            data = self.stream.read(length)
            return data.hex()
        elif dtype == DataType.TYPE_BYTES_BASE64:
            length = self.read_short()
            data = self.stream.read(length)
            return base64.b64encode(data).decode()
        else:
            raise AbxDecodeError(f"Unknown data type: {hex(dtype)}")

    def skip_header_extension(self):
        while True:
            token = self.read_byte()
            xml_type = token & 0x0F
            data_type = token & 0xF0
            if xml_type == XmlType.START_DOCUMENT:
                self.stream.seek(-1, 1)
                break
            self.read_value_by_type(data_type)

    def read_byte(self):
        data = self.stream.read(1)
        if not data:
            raise AbxDecodeError("Unexpected end of file")
        return data[0]

    def read_short(self):
        return struct.unpack(">H", self.stream.read(2))[0]

    def read_int(self):
        return struct.unpack(">I", self.stream.read(4))[0]

    def read_long(self):
        return struct.unpack(">Q", self.stream.read(8))[0]

    def read_float(self):
        return struct.unpack(">f", self.stream.read(4))[0]

    def read_double(self):
        return struct.unpack(">d", self.stream.read(8))[0]

    def read_string_raw(self):
        length = self.read_short()
        return self.stream.read(length).decode("utf-8")

    def read_interned_string(self):
        reference = self.read_short()
        if reference == 0xFFFF:
            value = self.read_string_raw()
            self.interned_strings.append(value)
            return value
        if reference >= len(self.interned_strings):
            raise AbxDecodeError(f"Unknown string reference {reference}")
        return self.interned_strings[reference]

    def to_xml_string(self, element=None, indent=0):
        if element is None:
            element = self.read()

        # Let the XML serializer escape attributes and text from the guest.
        return ET.tostring(element, encoding="unicode", xml_declaration=indent == 0)


def read_android_xml(path: str | Path) -> ET.Element:
    return AbxReader(path).read(allow_text=True)
