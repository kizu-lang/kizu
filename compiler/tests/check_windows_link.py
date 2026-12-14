import json
from pathlib import Path
import struct
import subprocess


IMAGE_SUBSYSTEM_WINDOWS_GUI = 2
IMAGE_SUBSYSTEM_WINDOWS_CUI = 3
IMAGE_SCN_MEM_EXECUTE = 0x20000000
IMAGE_SCN_MEM_WRITE = 0x80000000
DATA_EXPORTS = {"NvOptimusEnablement": 1, "AmdPowerXpressRequestHighPerformance": 1}

PROGRAM = """extern "c" fn kizu_extra_value() -> i32

export "c" const NvOptimusEnablement: u32 = 1;
export "c" const AmdPowerXpressRequestHighPerformance: i32 = 1;

fn main() -> void {
    print(unsafe kizu_extra_value());
    return;
}
"""


IMAGE_FILE_MACHINE_AMD64 = 0x8664
IMAGE_FILE_MACHINE_ARM64 = 0xAA64


def coff_function_object(value, machine):
    name = b"kizu_extra_value"
    if machine == IMAGE_FILE_MACHINE_ARM64:
        code = struct.pack("<II", 0x52800000 | value << 5, 0xD65F03C0)
    else:
        code = b"\xb8" + struct.pack("<i", value) + b"\xc3"
    strings = name + b"\0"
    text_at = 20 + 40
    symbols_at = text_at + len(code)
    header = struct.pack("<HHIIIHH", machine, 1, 0, symbols_at, 1, 0, 0)
    section = struct.pack(
        "<8sIIIIIIHHI", b".text", 0, 0, len(code), text_at, 0, 0, 0, 0, 0x60500020,
    )
    symbol = struct.pack("<IIIhHBB", 0, 4, 0, 1, 0x20, 2, 0)
    table = struct.pack("<I", 4 + len(strings)) + strings
    return header + section + code + symbol + table


def resource_entry(kind, name, data, flags, language):
    header = struct.pack("<IIHHHHIHHII", len(data), 32, 0xFFFF, kind, 0xFFFF, name, 0, flags, language, 0, 0)
    return header + data + b"\0" * (-len(data) % 4)


def resource_file():
    return resource_entry(0, 0, b"", 0, 0) + resource_entry(10, 1, b"kizu resource", 0x30, 0x409)


def pe_checksum(data, checksum_at):
    total = 0
    padded = data + b"\0" * (len(data) % 2)
    for at in range(0, len(padded), 2):
        if at == checksum_at or at == checksum_at + 2:
            continue
        total += padded[at] | padded[at + 1] << 8
        total = (total & 0xFFFF) + (total >> 16)
    total = (total & 0xFFFF) + (total >> 16)
    return (total + len(data)) & 0xFFFFFFFF


def read_pe(path):
    data = Path(path).read_bytes()
    pe = struct.unpack_from("<I", data, 0x3C)[0]
    if data[pe:pe + 4] != b"PE\0\0":
        raise RuntimeError(f"{path}: not a PE image")
    machine, sections, optional_size = struct.unpack_from("<HH12xH", data, pe + 4)
    optional = pe + 24
    if struct.unpack_from("<H", data, optional)[0] != 0x20B:
        raise RuntimeError(f"{path}: not a PE32+ image")
    checksum, subsystem = struct.unpack_from("<IH", data, optional + 64)
    stack_reserve = struct.unpack_from("<Q", data, optional + 72)[0]
    directories = [struct.unpack_from("<II", data, optional + 112 + 8 * index) for index in range(3)]
    table = []
    for index in range(sections):
        at = optional + optional_size + 40 * index
        name, virtual_size, address, raw_size, raw_at = struct.unpack_from("<8sIIII", data, at)
        flags = struct.unpack_from("<I", data, at + 36)[0]
        table.append((name.rstrip(b"\0").decode(), address, max(virtual_size, raw_size), raw_at, flags))

    def section_of(rva):
        for entry in table:
            if entry[1] <= rva < entry[1] + entry[2]:
                return entry
        raise RuntimeError(f"{path}: RVA {rva:#x} is in no section")

    def offset(rva):
        entry = section_of(rva)
        return entry[3] + rva - entry[1]

    exports = {}
    export_rva, export_size = directories[0]
    if export_size:
        base = offset(export_rva)
        count, functions, names, ordinals = struct.unpack_from("<4xIIII", data, base + 20)
        for index in range(count):
            name_at = offset(struct.unpack_from("<I", data, offset(names) + 4 * index)[0])
            name = data[name_at:data.index(b"\0", name_at)].decode()
            ordinal = struct.unpack_from("<H", data, offset(ordinals) + 2 * index)[0]
            rva = struct.unpack_from("<I", data, offset(functions) + 4 * ordinal)[0]
            entry = section_of(rva)
            exports[name] = (struct.unpack_from("<I", data, offset(rva))[0], entry[0], entry[4])
    return {
        "machine": machine,
        "subsystem": subsystem,
        "stack_reserve": stack_reserve,
        "checksum": checksum,
        "computed_checksum": pe_checksum(data, optional + 64),
        "exports": exports,
        "resources": directories[2][1],
    }


def verify_image(path, machine, subsystem, stack_reserve, resources):
    image = read_pe(path)
    if image["machine"] != machine:
        raise RuntimeError(f"{path}: machine {image['machine']:#x}, want {machine:#x}")
    if image["subsystem"] != subsystem:
        raise RuntimeError(f"{path}: subsystem {image['subsystem']}, want {subsystem}")
    if image["stack_reserve"] != stack_reserve:
        raise RuntimeError(f"{path}: stack reserve {image['stack_reserve']}, want {stack_reserve}")
    if image["checksum"] == 0 or image["checksum"] != image["computed_checksum"]:
        raise RuntimeError(f"{path}: PE checksum {image['checksum']:#x}, computed {image['computed_checksum']:#x}")
    for name, value in DATA_EXPORTS.items():
        if name not in image["exports"]:
            raise RuntimeError(f"{path}: {name} missing from the export table {sorted(image['exports'])}")
        held, section, flags = image["exports"][name]
        if held != value or flags & (IMAGE_SCN_MEM_EXECUTE | IMAGE_SCN_MEM_WRITE):
            raise RuntimeError(f"{path}: {name} exports {held} from {section} ({flags:#x})")
    if (image["resources"] > 0) != resources:
        raise RuntimeError(f"{path}: resource directory size {image['resources']}")
    if Path(path).with_suffix(".lib").exists():
        raise RuntimeError(f"{path}: the linker wrote an import library")


def expect_output(command, env, expected):
    result = subprocess.run(command, env=env, capture_output=True, text=True)
    if result.returncode != 0 or result.stdout != expected:
        raise RuntimeError(f"{command}: exit {result.returncode}, stdout {result.stdout!r}, stderr {result.stderr!r}")


def expect_refused(kizu, env, args, message):
    result = subprocess.run([kizu, *args], env=env, capture_output=True, text=True)
    if result.returncode == 0 or message not in result.stderr:
        raise RuntimeError(f"{args}: exit {result.returncode}, stderr {result.stderr!r}")


def verify_windows_link(kizu, root, env, target, run, machine=IMAGE_FILE_MACHINE_AMD64):
    package = root / "windows link"
    (package / "src").mkdir(parents=True)
    (package / "res").mkdir()
    (package / "src" / "main.kizu").write_text(PROGRAM, encoding="utf-8")
    extra = package / "res" / "extra.obj"
    extra.write_bytes(coff_function_object(7, machine))
    (package / "res" / "app.res").write_bytes(resource_file())
    (package / "kizu.toml").write_text(
        '[package]\nname = "windows_link"\n\n[native.windows]\nsubsystem = "windows"\n'
        'stack_size = 16777216\nlink_objects = ["res/extra.obj", "res/app.res"]\n',
        encoding="utf-8",
    )
    gui = root / "gui.exe"
    subprocess.run([kizu, "build", "--target", "native", *target, "-o", gui, package], env=env, check=True)
    verify_image(gui, machine, IMAGE_SUBSYSTEM_WINDOWS_GUI, 16777216, True)
    command = json.loads(Path(str(gui) + ".kizu-build.json").read_text(encoding="utf-8"))["command"]
    for flag in ("/subsystem:windows", "/stack:16777216", "/release", "/brepro", "/entry:mainCRTStartup"):
        if flag not in command:
            raise RuntimeError(f"{flag} missing from {command}")

    source = root / "flags.kizu"
    source.write_text(PROGRAM, encoding="utf-8")
    flags = root / "flags.exe"
    subprocess.run(
        [kizu, "build", "--target", "native", *target, "--subsystem", "console", "--stack-size", "4194304",
         "--link-obj", extra, "-o", flags, source],
        env=env, check=True,
    )
    verify_image(flags, machine, IMAGE_SUBSYSTEM_WINDOWS_CUI, 4194304, False)

    plain = root / "plain.kizu"
    plain.write_text('export "c" const NvOptimusEnablement: u32 = 1;\n'
                     'export "c" const AmdPowerXpressRequestHighPerformance: i32 = 1;\n'
                     'fn main() -> void {\n    print("plain");\n    return;\n}\n', encoding="utf-8")
    default = root / "plain.exe"
    subprocess.run([kizu, "build", "--target", "native", *target, "-o", default, plain], env=env, check=True)
    verify_image(default, machine, IMAGE_SUBSYSTEM_WINDOWS_CUI, 8388608, False)

    expect_refused(kizu, env, ["build", "--target", "native", *target, "--subsystem", "gui", "-o", root / "x.exe", plain],
                   "subsystem `gui` is not one of console, windows")
    expect_refused(kizu, env, ["build", "--target", "native", *target, "--stack-size", "0", "-o", root / "x.exe", plain],
                   "invalid --stack-size value: 0")
    expect_refused(kizu, env, ["build", "--target", "native", "--triple", "x86_64-unknown-linux-gnu",
                               "--subsystem", "windows", "--emit", "unit-obj", "-o", root / "x.o", plain],
                   "a PE subsystem needs a Windows target")

    if run:
        expect_output([gui], env, "7\n")
        expect_output([flags], env, "7\n")
        run_env = env | {"KIZU_CACHE_DIR": str(root / "windows-link-cache")}
        expect_output([kizu, "run", package], run_env, "7\n")
        extra.write_bytes(coff_function_object(9, machine))
        expect_output([kizu, "run", package], run_env, "9\n")
    print("windows link options: ok")
