import struct
from dataclasses import dataclass, field

IMAGE = 0x40 << 56
PAGE_ALIGN = 0x1000
SECTION_START = IMAGE + 0x10000


class ObjectError(Exception):
    pass


@dataclass
class Section:
    name: str
    data: bytearray
    code: bool
    base: int = 0
    original: int = 0


@dataclass
class Symbol:
    name: str
    section: int
    value: int
    size: int = None


@dataclass
class Reloc:
    section: int
    offset: int
    kind: str
    symbol: str
    addend: int
    target_section: int = None


@dataclass
class Function:
    name: str
    section: int
    start: int
    end: int

    def address(self, obj):
        return obj.sections[self.section].base + self.start


@dataclass
class ObjectFile:
    fmt: str
    arch: str
    sections: list = field(default_factory=list)
    symbols: list = field(default_factory=list)
    relocs: list = field(default_factory=list)
    externs: dict = field(default_factory=dict)
    got: dict = field(default_factory=dict)
    functions: dict = field(default_factory=dict)
    by_address: dict = field(default_factory=dict)
    reloc_sites: dict = field(default_factory=dict)
    got_base: int = IMAGE + 0x3000000
    extern_base: int = IMAGE + 0x4000000

    def symbol_address(self, name):
        for symbol in self.symbols:
            if symbol.name == name and symbol.section is not None:
                return self.sections[symbol.section].base + symbol.value
        if name not in self.externs:
            self.externs[name] = self.extern_base + 16 * len(self.externs)
        return self.externs[name]

    def got_address(self, name):
        if name not in self.got:
            self.got[name] = self.got_base + 8 * len(self.got)
        return self.got[name]

    def extern_name(self, address):
        for name, at in self.externs.items():
            if at == address:
                return name
        return None

    def got_value(self, address):
        for name, at in self.got.items():
            if at <= address < at + 8:
                return name, address - at
        return None

    def read(self, address, size):
        for section in self.sections:
            if section.base <= address and address + size <= section.base + len(section.data):
                start = address - section.base
                return bytes(section.data[start:start + size])
        got = self.got_value(address)
        if got is not None and got[1] == 0 and size == 8:
            return self.symbol_address(got[0]).to_bytes(8, "little")
        return None

    def section_of(self, address):
        for index, section in enumerate(self.sections):
            if section.base <= address < section.base + max(len(section.data), 1):
                return index
        return None

    def code_bytes(self, address, size):
        return self.read(address, size)


def cstring(blob, offset):
    end = blob.index(b"\0", offset)
    return blob[offset:end].decode("utf-8", "replace")


def parse(data):
    if data[:4] == b"\x7fELF":
        obj = parse_elf(data)
    elif data[:4] == b"\xcf\xfa\xed\xfe":
        obj = parse_macho(data)
    elif data[:2] == b"\x64\x86":
        obj = parse_coff(data)
    else:
        raise ObjectError("unknown object format")
    place(obj)
    link(obj)
    find_functions(obj)
    return obj


def parse_elf(data):
    header = struct.unpack_from("<16sHHIQQQIHHHHHH", data, 0)
    machine = header[2]
    arch = {62: "x86_64", 183: "arm64"}.get(machine)
    if arch is None:
        raise ObjectError(f"ELF machine {machine}")
    shoff, shentsize, shnum, shstrndx = header[6], header[11], header[12], header[13]
    raw = []
    for index in range(shnum):
        raw.append(struct.unpack_from("<IIQQQQIIQQ", data, shoff + index * shentsize))
    names = raw[shstrndx]
    name_blob = data[names[4]:names[4] + names[5]]
    obj = ObjectFile("elf", arch)
    mapping = {}
    for index, entry in enumerate(raw):
        sh_name, sh_type, sh_flags, _, offset, size = entry[:6]
        if sh_type in (1, 8) and sh_flags & 2:
            content = bytearray(data[offset:offset + size]) if sh_type == 1 else bytearray(size)
            mapping[index] = len(obj.sections)
            obj.sections.append(Section(cstring(name_blob, sh_name), content, bool(sh_flags & 4)))
    symbol_names = {}
    for index, entry in enumerate(raw):
        if entry[1] != 2:
            continue
        strtab = raw[entry[6]]
        blob = data[strtab[4]:strtab[4] + strtab[5]]
        count = entry[5] // 24
        for position in range(count):
            st_name, st_info, _, shndx, value, size = struct.unpack_from("<IBBHQQ", data, entry[4] + position * 24)
            name = cstring(blob, st_name)
            kind = st_info & 15
            if kind == 3 and shndx in mapping:
                name = f"$section{mapping[shndx]}"
            symbol_names[position] = name
            if shndx in mapping:
                obj.symbols.append(Symbol(name, mapping[shndx], value, size if kind == 2 else None))
            elif name:
                obj.symbols.append(Symbol(name, None, 0))
    for index, entry in enumerate(raw):
        if entry[1] != 4 or entry[7] not in mapping:
            continue
        target = mapping[entry[7]]
        for position in range(entry[5] // 24):
            offset, info, addend = struct.unpack_from("<QQq", data, entry[4] + position * 24)
            kind = elf_kind(arch, info & 0xffffffff)
            obj.relocs.append(Reloc(target, offset, kind, symbol_names.get(info >> 32, ""), addend))
    return obj


ELF_X86 = {1: "abs64", 2: "pcrel32", 4: "pcrel32", 9: "got_pcrel32", 41: "got_pcrel32", 42: "got_pcrel32"}
ELF_ARM = {
    257: "abs64", 275: "page21", 277: "pageoff12", 278: "pageoff12", 284: "pageoff12", 285: "pageoff12",
    286: "pageoff12", 299: "pageoff12", 282: "branch26", 283: "branch26", 311: "got_page21", 312: "got_pageoff12",
}


def elf_kind(arch, number):
    table = ELF_X86 if arch == "x86_64" else ELF_ARM
    if number not in table:
        raise ObjectError(f"ELF relocation type {number}")
    return table[number]


MACHO_ARM = {0: "abs64", 2: "branch26", 3: "page21", 4: "pageoff12", 5: "got_page21", 6: "got_pageoff12"}


def parse_macho(data):
    magic, cputype, _, _, ncmds, _, _, _ = struct.unpack_from("<IiiIIIII", data, 0)
    arch = {0x01000007: "x86_64", 0x0100000C: "arm64"}.get(cputype)
    if arch is None:
        raise ObjectError(f"Mach-O cpu {cputype:#x}")
    obj = ObjectFile("macho", arch)
    offset = 32
    raw_sections = []
    symtab = None
    for _ in range(ncmds):
        cmd, cmdsize = struct.unpack_from("<II", data, offset)
        if cmd == 0x19:
            nsects = struct.unpack_from("<I", data, offset + 64)[0]
            for position in range(nsects):
                at = offset + 72 + position * 80
                sectname, segname, addr, size, fileoff, _, reloff, nreloc, flags = \
                    struct.unpack_from("<16s16sQQIIIII", data, at)
                raw_sections.append((sectname.rstrip(b"\0").decode(), segname.rstrip(b"\0").decode(),
                                     addr, size, fileoff, reloff, nreloc, flags))
        elif cmd == 0x2:
            symtab = struct.unpack_from("<IIII", data, offset + 8)
        offset += cmdsize
    for name, segment, addr, size, fileoff, _, _, flags in raw_sections:
        zero = flags & 0xff in (1, 0xc)
        content = bytearray(size) if zero else bytearray(data[fileoff:fileoff + size])
        code = bool(flags & 0x80000000)
        obj.sections.append(Section(f"{segment},{name}", content, code, original=addr))
    names = {}
    if symtab is not None:
        symoff, nsyms, stroff, strsize = symtab
        blob = data[stroff:stroff + strsize]
        for position in range(nsyms):
            strx, n_type, n_sect, _, value = struct.unpack_from("<IBBHQ", data, symoff + position * 16)
            name = cstring(blob, strx)
            names[position] = name
            if n_type & 0xe0:
                continue
            if n_type & 0x0e == 0x0e and n_sect > 0:
                section = n_sect - 1
                obj.symbols.append(Symbol(name, section, value - raw_sections[section][2]))
            elif n_type & 0x0e == 0:
                obj.symbols.append(Symbol(name, None, 0))
    for index, (_, _, _, _, _, reloff, nreloc, _) in enumerate(raw_sections):
        pending = 0
        for position in range(nreloc):
            address, info = struct.unpack_from("<iI", data, reloff + position * 8)
            symbolnum = info & 0xffffff
            external = (info >> 27) & 1
            kind_number = info >> 28
            if arch != "arm64":
                raise ObjectError("Mach-O x86_64 relocations")
            if kind_number == 10:
                pending = symbolnum if symbolnum < 0x800000 else symbolnum - 0x1000000
                continue
            if kind_number not in MACHO_ARM:
                raise ObjectError(f"Mach-O relocation type {kind_number}")
            kind = MACHO_ARM[kind_number]
            if external:
                symbol = names.get(symbolnum, "")
                target_section = None
            else:
                symbol = ""
                target_section = symbolnum - 1
            addend = pending
            pending = 0
            if kind == "abs64":
                addend += struct.unpack_from("<q", obj.sections[index].data, address)[0]
                if target_section is not None:
                    addend -= raw_sections[target_section][2]
            elif kind == "branch26":
                word = struct.unpack_from("<I", obj.sections[index].data, address)[0]
                addend += sign(word & 0x3ffffff, 26) * 4
            elif target_section is not None:
                raise ObjectError("Mach-O section-relative page relocation")
            obj.relocs.append(Reloc(index, address, kind, symbol, addend, target_section))
    return obj


def parse_coff(data):
    machine, nsections, _, symptr, nsymbols, optsize, _ = struct.unpack_from("<HHIIIHH", data, 0)
    obj = ObjectFile("coff", "x86_64")
    strtab = symptr + nsymbols * 18
    def long_name(raw):
        if raw[:4] == b"\0\0\0\0":
            return cstring(data, strtab + struct.unpack_from("<I", raw, 4)[0])
        return raw.rstrip(b"\0").decode()
    raw_sections = []
    for index in range(nsections):
        at = 20 + optsize + index * 40
        name, _, _, rawsize, rawptr, relptr, _, nrel, _, chars = struct.unpack_from("<8sIIIIIIHHI", data, at)
        text = name.rstrip(b"\0").decode()
        if text.startswith("/"):
            text = cstring(data, strtab + int(text[1:]))
        content = bytearray(data[rawptr:rawptr + rawsize]) if rawptr else bytearray(rawsize)
        raw_sections.append((relptr, nrel))
        obj.sections.append(Section(text, content, bool(chars & 0x20000020)))
    names = {}
    position = 0
    while position < nsymbols:
        at = symptr + position * 18
        raw = data[at:at + 8]
        value, number, _, storage, aux = struct.unpack_from("<IhHBB", data, at + 8)
        name = long_name(raw)
        names[position] = name
        if number > 0:
            if storage == 3 and value == 0 and aux:
                obj.symbols.append(Symbol(f"$section{number - 1}", number - 1, 0))
                names[position] = f"$section{number - 1}"
            else:
                obj.symbols.append(Symbol(name, number - 1, value))
        elif number == 0:
            obj.symbols.append(Symbol(name, None, 0))
        position += 1 + aux
    for index, (relptr, nrel) in enumerate(raw_sections):
        for position in range(nrel):
            address, symindex, kind_number = struct.unpack_from("<IIH", data, relptr + position * 10)
            section = obj.sections[index]
            if kind_number in range(4, 10):
                addend = struct.unpack_from("<i", section.data, address)[0] - (kind_number - 4)
                kind = "pcrel32"
            elif kind_number == 1:
                addend = struct.unpack_from("<q", section.data, address)[0]
                kind = "abs64"
            elif kind_number == 0:
                continue
            else:
                raise ObjectError(f"COFF relocation type {kind_number}")
            obj.relocs.append(Reloc(index, address, kind, names.get(symindex, ""), addend))
    return obj


def sign(value, bits):
    return value - (1 << bits) if value >> (bits - 1) & 1 else value


def align_up(value, align):
    return (value + align - 1) & ~(align - 1)


def place(obj):
    cursor = SECTION_START
    for section in obj.sections:
        section.base = cursor
        cursor = align_up(cursor + max(len(section.data), 1), PAGE_ALIGN)
    obj.got_base = align_up(cursor + PAGE_ALIGN, 0x10000)
    obj.extern_base = obj.got_base + 0x100000


def target_of(obj, reloc):
    if reloc.target_section is not None:
        return obj.sections[reloc.target_section].base
    if reloc.symbol.startswith("$section"):
        return obj.sections[int(reloc.symbol[8:])].base
    return obj.symbol_address(reloc.symbol)


def patch(section, offset, size, value):
    section.data[offset:offset + size] = (value % (1 << (8 * size))).to_bytes(size, "little")


def link(obj):
    for reloc in obj.relocs:
        section = obj.sections[reloc.section]
        site = section.base + reloc.offset
        obj.reloc_sites[site] = reloc
        if reloc.kind.startswith("got"):
            target = obj.got_address(reloc.symbol)
        else:
            target = target_of(obj, reloc) + reloc.addend
        if reloc.kind == "abs64":
            patch(section, reloc.offset, 8, target)
        elif reloc.kind == "pcrel32":
            disp = target - (site + 4) if obj.fmt == "coff" else target - site
            patch(section, reloc.offset, 4, disp)
        elif reloc.kind == "got_pcrel32":
            patch(section, reloc.offset, 4, target + reloc.addend - site)
        else:
            word = struct.unpack_from("<I", section.data, reloc.offset)[0]
            patch(section, reloc.offset, 4, arm_patch(reloc.kind, word, target, site))


def arm_patch(kind, word, target, site):
    if kind == "branch26":
        return (word & 0xFC000000) | (((target - site) >> 2) & 0x3ffffff)
    if kind in ("page21", "got_page21"):
        delta = ((target >> 12) - (site >> 12)) & 0x1fffff
        return (word & 0x9F00001F) | ((delta & 3) << 29) | ((delta >> 2) << 5)
    low = target & 0xfff
    if word & 0x3B000000 == 0x39000000:
        size = word >> 30
        if word & 0x04800000 == 0x04800000:
            size = 4
        low >>= size
    return (word & 0xFFC003FF) | ((low & 0xfff) << 10)


def find_functions(obj):
    defined = [s for s in obj.symbols if s.section is not None and not s.name.startswith("$section")]
    for symbol in defined:
        section = obj.sections[symbol.section]
        if not section.code:
            continue
        name = symbol.name
        if not (name.startswith("kz_") or name.startswith("_kz_")):
            continue
        end = len(section.data)
        if symbol.size:
            end = symbol.value + symbol.size
        else:
            for other in defined:
                if other.section == symbol.section and symbol.value < other.value < end:
                    end = other.value
        key = name[1:] if name.startswith("_") else name
        obj.functions[key] = Function(key, symbol.section, symbol.value, end)
        obj.by_address[section.base + symbol.value] = obj.functions[key]


def read_object(path):
    with open(path, "rb") as handle:
        return parse(handle.read())
