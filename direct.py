"""Install and restore verified HD translation packages."""

import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path, PurePosixPath


PACKAGE = Path(__file__).resolve().parent
STATE = ".fvp-jump-direct"
CACHE = "FVPLOG.ini"
BUNDLE = "embedded-hd"
HASH = re.compile(r"[0-9a-f]{64}\Z")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def safe_path(root, name):
    relative = PurePosixPath(name)
    require(relative.parts and not relative.is_absolute() and ".." not in relative.parts and "\\" not in name and ":" not in name,
            "Invalid file name in the direct-install record.")
    path = root.joinpath(*relative.parts)
    require(path.resolve() == path, f"A linked path cannot be changed: {name}")
    return path


def digest(path):
    if not path.exists():
        return None
    require(path.is_file(), f"Expected a regular file: {path.name}")
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            sha.update(block)
    return sha.hexdigest()


def load_profiles():
    return json.loads((PACKAGE / "profiles.json").read_text("ascii"))


def patch_profile(config, script, original=None):
    spec = next((game for game in config["games"] if game["script"] == script), None)
    require(spec is not None, "This game is not supported by direct install.")
    source_hash = original if original is not None else spec["translation_sha256"]
    profile = next((p for p in load_profiles() if p["script"] == script and p["original"] == source_hash), None)
    require(profile is not None, "The translation is not a verified version of this game.")
    return spec, profile


def merge_hcb(source, profile, target):
    require(digest(source) == profile["original"], "The translated HCB differs from the verified package.")
    raw = source.read_bytes()
    boundary = profile.get("boundary", len(raw))
    merged = bytearray(raw[:boundary] + bytes.fromhex(profile["extra"]) + raw[boundary:])
    for offset, data in profile["edits"]:
        replacement = bytes.fromhex(data)
        merged[offset:offset + len(replacement)] = replacement
    target.write_bytes(merged)
    require(digest(target) == profile["patched"], "The merged HCB failed verification.")


def write_record(state, record):
    pending = safe_path(state, "pending.json")
    with pending.open("w", encoding="utf-8") as stream:
        json.dump(record, stream, ensure_ascii=True)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(pending, safe_path(state, "state.json"))


def is_managed(name, profile):
    stem = profile["exe"]
    path = PurePosixPath(name)
    if profile.get("ui_port"):
        from astral import valid_ui_asset

        return valid_ui_asset(name)
    if profile.get("local_sprites"):
        from astral import SPRITES, valid_sprite_name

        managed_files = (profile["script"], *launch_names(profile))
        managed_dirs = ("graph", SPRITES)
        if profile.get("loader_target"):
            managed_files += (CACHE,)
            managed_dirs += ("movei",)
        return (name in managed_files or
                (len(path.parts) == 2 and path.parts[0] in managed_dirs
                 and valid_sprite_name(path.name)))
    candidates = {profile["script"], profile["launcher"], stem + ".exe", CACHE,
                  "." + stem + ".hcb", "." + re.sub(r"_HD$", "", stem, flags=re.I) + ".hcb",
                  "FVPLoaderGui.exe", "FVPKernel.dll", "README.zh-hd-2.2.txt"}
    return (name in candidates or
            (len(path.parts) == 2 and path.parts[0] in ("font", "graph") and
             re.fullmatch(r"[\w.-]+", path.name) is not None))


def replace_file(source, target):
    if source is None:
        target.unlink(missing_ok=True)
        return
    target.parent.mkdir(exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".fvp-replace-", dir=target.parent)
    os.close(fd)
    try:
        shutil.copyfile(source, temporary)
        os.replace(temporary, target)
    finally:
        Path(temporary).unlink(missing_ok=True)


def plan_record(game, state, record, profile, direction):
    other = "after" if direction == "before" else "before"
    operations = []
    for name, versions in record["files"].items():
        require(is_managed(name, profile), f"Unexpected file in the direct-install record: {name}")
        require(all(value is None or (isinstance(value, str) and HASH.fullmatch(value))
                    for value in (versions[direction], versions[other])), "Invalid file hash in the direct-install record.")
        target = safe_path(game, name)
        wanted = versions[direction]
        source = safe_path(state, f"{direction}/{name}") if wanted is not None else None
        if source is not None:
            require(digest(source) == wanted, f"The saved {direction} copy failed verification: {name}")
        current = digest(target)
        require(current in (wanted, versions[other]) or (name == CACHE and direction == "before"),
                f"A file changed since direct install; it was preserved: {name}")
        if current != wanted:
            operations.append((source, target, current, wanted))
    return operations


def apply_record(operations):
    for source, target, current, wanted in operations:
        require(digest(target) == current, f"The target changed during the operation: {target.name}")
        replace_file(source, target)
        require(digest(target) == wanted, f"Write verification failed: {target.name}")


def restore(game, state, profile):
    record = json.loads(safe_path(state, "state.json").read_text("utf-8"))
    require(record["script"] == profile["script"], "The direct-install record is for another game.")
    directories = ("font", "graph")
    if profile.get("local_sprites"):
        directories = ("graph", "graph_bs")
        if profile.get("loader_target"):
            directories += ("movei",)
    if profile.get("ui_port"):
        directories = ("graph", "movei")
    require(all(name in directories for name in record["created_dirs"]), "Invalid directory in the recovery record.")
    operations = plan_record(game, state, record, profile, "before")
    record["phase"] = "restoring"
    write_record(state, record)
    apply_record(operations)
    for name in record["created_dirs"]:
        folder = safe_path(game, name)
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
    require(state.resolve() == state and state.parent == game and state.name == STATE, "Invalid recovery directory.")
    # Delete the journal only after all files are restored. The rename frees the live journal path atomically.
    with tempfile.TemporaryDirectory(prefix=".fvp-direct-restored-", dir=game) as temp:
        recovered = safe_path(Path(temp).resolve(), "record")
        require(recovered.parent.parent == game, "Invalid recovery target.")
        os.replace(state, recovered)


def unpack_archive(temp, config, archive):
    require(archive.is_file() and archive.stat().st_size == config["archive_size"],
            "Select the original, verified HD Chinese translation 2.2 .7z archive.")
    snapshot = temp / "translation.7z"
    shutil.copyfile(archive, snapshot)
    require(digest(snapshot) == config["archive_sha256"], "The HD 2.2 archive SHA-256 does not match.")
    unpacked = temp / "unpacked"
    unpacked.mkdir()
    tar = Path(os.environ["SystemRoot"]) / "System32/tar.exe"
    subprocess.run([str(tar), "-xf", str(snapshot), "-C", str(unpacked)], check=True)
    return unpacked


def translation_files(unpacked, spec, profile, merged):
    source = unpacked / spec["directory"]
    files = {profile["script"]: merged, CACHE: None, "README.zh-hd-2.2.txt": unpacked / "README.txt"}
    for basename in (profile["launcher"], profile["exe"] + ".exe", "FVPKernel.dll", "FVPLoaderGui.exe"):
        files[basename] = source / basename
    for group, folder in (("font", unpacked / "font"), ("graph", source / "graph")):
        if folder.is_dir():
            files.update({f"{group}/{child.name}": child for child in sorted(folder.iterdir())})
    for name in (profile["exe"], re.sub(r"_HD$", "", profile["exe"], flags=re.I)):
        files.setdefault("." + name + ".hcb", None)
    require(all(path is None or path.is_file() for path in files.values()), "The extracted translation package is incomplete.")
    return files


def prepare_sources(temp, spec, profile, config, archive):
    unpacked = unpack_archive(temp, config, archive)
    merged = temp / profile["script"]
    merge_hcb(unpacked / spec["directory"] / profile["script"], profile, merged)
    return translation_files(unpacked, spec, profile, merged)


def read_embedded_record(folder, script):
    index = safe_path(folder, "index.json")
    require(index.is_file(), "Select the original HD Chinese translation 2.2 archive or use the bundled manager.")
    record = json.loads(index.read_text("utf-8"))["games"].get(script)
    require(record is not None, "This game is missing from the bundled translations.")
    return record


def launch_names(profile):
    if profile.get("loader_target"):
        from astral import LOADER_DLL

        return (profile["launcher"], profile["loader_target"], LOADER_DLL)
    if profile.get("local_sprites"):
        return (profile["launcher"],)
    if profile.get("ui_port"):
        from astral import UI_LAUNCH_FILES

        return UI_LAUNCH_FILES
    return (profile["launcher"], profile["exe"] + ".exe", "FVPKernel.dll", "FVPLoaderGui.exe")


def prepare_embedded(temp, folder, profile):
    record = read_embedded_record(folder, profile["script"])
    names = record["files"]
    require(names.get(profile["script"]) == profile["patched"] and all(names.get(name) for name in launch_names(profile)),
            "The bundled HCB or launch files do not match the verified patch.")
    files = {}
    for name, expected in names.items():
        require(is_managed(name, profile), f"Unexpected bundled file: {name}")
        require(not name.startswith("graph_bs/"), "The bundle must use local sprites from the game.")
        require(name != CACHE or not profile.get("loader_target"), "The loader configuration must be generated on install.")
        if expected is None:
            require(name == CACHE or (name.startswith(".") and name.endswith(".hcb")),
                    f"The bundle cannot remove this file: {name}")
            files[name] = None
            continue
        require(isinstance(expected, str) and HASH.fullmatch(expected), f"Invalid bundled hash: {name}")
        source = safe_path(folder, f"files/{expected}/{PurePosixPath(name).name}")
        target = safe_path(temp, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
        require(digest(target) == expected, f"The bundled file failed verification: {name}")
        files[name] = target
    return files


def verify_native_layout(native, source, profile):
    from auto import Hcb, verify_translation

    require(4 < native.stat().st_size <= 12_000_000, "The Japanese HCB size is outside the supported range.")
    raw = source.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == profile["original"], "The reference translation failed verification.")
    try:
        verify_translation(Hcb(native.read_bytes()), raw)
    except (ValueError, IndexError, struct.error) as exc:
        raise ValueError(f"The Japanese HCB does not match the 2.2 translation layout. {exc}") from exc


def install(game, state, spec, profile, config, archive):
    require(not state.exists(), "Direct install already has a recovery record. Use Uninstall before switching packages.")
    native = safe_path(game, spec["native"])
    expected_native = spec.get("native_sha256")
    require(native.is_file() and safe_path(game, profile["exe"] + ".exe").is_file()
            and (expected_native is None or digest(native) == expected_native),
            "The selected game does not match the verified HD base.")
    local_sprites = profile.get("local_sprites")
    loader_target = profile.get("loader_target")
    astral_port = local_sprites or profile.get("ui_port")
    if astral_port:
        from astral import verify_native, extract_sprites, loader_config

        require(archive is None, "Use the bundled AstralAir FHD manager for this translation.")
        script_path = Path(profile["script"])
        require(all(path.name.casefold() == script_path.name.casefold() for path in game.glob("*" + script_path.suffix)),
                "Another translated script could be loaded by the Chinese executable; move it before installing.")
        verify_native(native, profile)
    config_bytes = loader_config(safe_path(game, loader_target)) if loader_target else None
    with tempfile.TemporaryDirectory(prefix=".fvp-hd-pack-", dir=game if astral_port else None) as unpacked:
        temp = Path(unpacked).resolve()
        if archive is None:
            bundle = safe_path(PACKAGE, BUNDLE)
            files = prepare_embedded(temp, bundle, profile)
            if config_bytes is not None:
                staged_config = safe_path(temp, CACHE)
                staged_config.write_bytes(config_bytes)
                files[CACHE] = staged_config
            if local_sprites:
                files.update(extract_sprites(game, temp, files[profile["script"]]))
            elif expected_native is None and not astral_port:
                source = safe_path(bundle, f"files/{profile['original']}/{profile['script']}")
                verify_native_layout(native, source, profile)
        else:
            files = prepare_sources(temp, spec, profile, config, archive)
            if expected_native is None:
                verify_native_layout(native, temp / "unpacked" / spec["directory"] / profile["script"], profile)
        with tempfile.TemporaryDirectory(prefix=".fvp-direct-stage-", dir=game) as journal_root:
            journal = safe_path(Path(journal_root).resolve(), "record")
            journal.mkdir()
            record = {"script": profile["script"], "original": profile["original"], "phase": "installing",
                      "files": {}, "created_dirs": []}
            record["launch_files"] = {name: digest(files[name]) for name in launch_names(profile)}
            for name, source in files.items():
                target = safe_path(game, name)
                before = digest(target)
                after = digest(source) if source is not None else None
                if before == after and name != CACHE:
                    continue
                require(not (local_sprites and name.startswith("graph_bs/") and before is not None),
                        f"An existing sprite differs from the original archive and was preserved: {name}")
                record["files"][name] = {"before": before, "after": after}
                if source is not None and not target.parent.exists():
                    folder = target.parent.name
                    if folder not in record["created_dirs"]:
                        record["created_dirs"].append(folder)
                for side, origin, expected in (("before", target, before), ("after", source, after)):
                    if expected is None:
                        continue
                    snapshot = safe_path(journal, f"{side}/{name}")
                    snapshot.parent.mkdir(parents=True, exist_ok=True)
                    if astral_port and side == "after":
                        os.replace(origin, snapshot)
                    else:
                        shutil.copy2(origin, snapshot)
                    require(digest(snapshot) == expected, f"Backup or staging verification failed: {name}")
            write_record(journal, record)
            require(journal.parent.parent == game and state.parent == game, "Invalid installation directory.")
            os.rename(journal, state)
            try:
                apply_record(plan_record(game, state, record, profile, "after"))
                require(digest(safe_path(game, profile["script"])) == profile["patched"], "Installed HCB failed verification.")
                record["phase"] = "installed"
                write_record(state, record)
            except (OSError, ValueError):
                try:
                    restore(game, state, profile)
                except (OSError, ValueError) as recovery:
                    raise ValueError(f"Direct install was interrupted. The backups are intact; retry Uninstall. {recovery}") from recovery
                raise


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("operation", choices=("install", "restore"))
    parser.add_argument("directory", type=Path)
    parser.add_argument("script")
    parser.add_argument("archive", type=Path, nargs="?")
    args = parser.parse_args()
    try:
        game = args.directory.resolve(strict=True)
        require(game.is_dir(), "Select an existing game directory.")
        config = json.loads((PACKAGE / "direct-hd.json").read_text("ascii"))
        variant = None
        if args.operation == "install" and args.archive is None:
            variant = read_embedded_record(safe_path(PACKAGE, BUNDLE), args.script)["original"]
        state = safe_path(game, STATE)
        if args.operation == "restore":
            variant = json.loads(safe_path(state, "state.json").read_text("utf-8")).get("original")
        spec, profile = patch_profile(config, args.script, variant)
        if args.operation == "install":
            install(game, state, spec, profile, config, args.archive)
        else:
            restore(game, state, profile)
    except (OSError, ValueError, KeyError, StopIteration, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"{exc}\n")


if __name__ == "__main__":
    main()
