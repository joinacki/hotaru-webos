"""Actual config/logger negative cases with synthetic credentials only."""
import os
from pathlib import Path
import stat
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
DRIVER = r'''
#include "config/config.h"
#include "log.h"
#include "log_privacy.h"
#include <stdio.h>
#include <string.h>
#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed: %s\n", #x); return 1; } } while (0)
static int redacted;
static void sink(log_level_t level, const char *tag, const char *msg) {
    (void)level; (void)tag;
    redacted = !strcmp(msg, "[redacted diagnostic]");
}
int main(int argc, char **argv) {
    CHECK(argc >= 2);
    if (!strcmp(argv[1], "save")) {
        config_psn_t account = { .linked = true, .account_id = {1} };
        strcpy(account.access_token, "synthetic-fixture");
        CHECK(config_psn_add(&account) >= 0);
        CHECK(config_save());
    } else if (!strcmp(argv[1], "load")) {
        CHECK(config_load());
        CHECK(config_psn_count() == 1);
        CHECK(!strcmp(config_psn_at(0)->access_token, "synthetic-fixture"));
    } else if (!strcmp(argv[1], "reject")) {
        CHECK(!config_load());
        CHECK(!config_psn_count());
        CHECK(!config_save());
    } else if (!strcmp(argv[1], "log")) {
        CHECK(argc == 3);
        log_init(argv[2]);
        log_set_sink(sink);
        log_msg("normal lifecycle");
        log_msg("Authorization: Bearer synthetic-fixture");
        log_probe("not enabled");
        log_set_probe(true);
        log_probe("response body: synthetic-fixture");
        log_event(LOG_WARN, "TEST", "access_token=%s", "synthetic-fixture");
        CHECK(redacted);
        CHECK(log_protocol_dump("   0000  11 22 33"));
        CHECK(log_protocol_dump("{\"fixture\":1}"));
        CHECK(log_sensitive("line\nsynthetic-fixture"));
        log_close();
    } else return 1;
    return 0;
}
'''


with tempfile.TemporaryDirectory() as tmp:
    root = Path(tmp)
    source, binary = root / "driver.c", root / "driver"
    source.write_text(DRIVER)
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-pthread",
                    "-I", str(ROOT / "src"), str(source), str(ROOT / "src/config/config.c"),
                    str(ROOT / "src/log.c"), "-o", str(binary)], check=True)

    def invoke(directory, mode, *args):
        env = dict(os.environ, HOTARU_CONFIG_DIR=str(directory))
        subprocess.run([str(binary), mode, *map(str, args)], env=env, check=True, timeout=5)

    def mode(path):
        return stat.S_IMODE(path.stat().st_mode)

    filename = "hotaru-enhanced.conf"
    good = root / "good"
    invoke(good, "save")
    target = good / filename
    assert mode(good) == 0o700 and mode(target) == 0o600
    invoke(good, "load")
    target.chmod(0o644)
    invoke(good, "load")
    assert mode(target) == 0o600
    victim = root / "victim"
    victim.write_bytes(b"untouched")
    # Old predictable temp path must never be opened, even when it is a link.
    (good / (filename + ".tmp")).symlink_to(victim)
    invoke(good, "save")
    assert victim.read_bytes() == b"untouched"
    assert not list(good.glob(".hotaru-save-*"))
    for kind in ("symlink", "hardlink", "fifo", "writable", "oversized"):
        directory = root / kind
        directory.mkdir(mode=0o700)
        path = directory / filename
        if kind == "symlink":
            path.symlink_to(victim)
        elif kind == "hardlink":
            os.link(victim, path)
        elif kind == "fifo":
            os.mkfifo(path, 0o600)
        elif kind == "oversized":
            path.write_bytes(b"x" * (129 * 1024))
            path.chmod(0o600)
        else:
            path.write_bytes(b"untouched")
            path.chmod(0o666)
        invoke(directory, "reject")
        if kind == "hardlink":
            path.unlink()
    alias = root / "alias"
    alias.symlink_to(good, target_is_directory=True)
    invoke(alias, "reject")
    unsafe = root / "unsafe"
    unsafe.mkdir(mode=0o777)
    unsafe.chmod(0o777)
    invoke(unsafe, "reject")
    assert victim.read_bytes() == b"untouched"
    log = root / "log"
    invoke(good, "log", log)
    data = log.read_text()
    assert mode(log) == 0o600 and "normal lifecycle" in data
    assert "synthetic-fixture" not in data and "[redacted diagnostic]" in data
    for kind in ("symlink", "hardlink", "fifo"):
        path = root / ("log-" + kind)
        if kind == "symlink":
            path.symlink_to(victim)
        elif kind == "hardlink":
            os.link(victim, path)
        else:
            os.mkfifo(path, 0o600)
        invoke(good, "log", path)
        assert victim.read_bytes() == b"untouched"
        if kind == "hardlink":
            path.unlink()
    # Reproduce the actual LG C5 default HOME layout reported in #32.
    # The TV-specific build may tighten the legacy app-owned 0777 directory,
    # but must not accept explicit overrides, links or unsafe files.
    tv_binary = root / "driver-tv"
    subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", "-pthread",
                    "-DHOTARU_HAVE_NDL=1", "-I", str(ROOT / "src"),
                    str(source), str(ROOT / "src/config/config.c"),
                    str(ROOT / "src/log.c"), "-o", str(tv_binary)], check=True)

    def tv_invoke(home, operation, override=None):
        env = dict(os.environ, HOME=str(home))
        env.pop("HOTARU_CONFIG_DIR", None)
        if override is not None:
            env["HOTARU_CONFIG_DIR"] = str(override)
        subprocess.run([str(tv_binary), operation], env=env, check=True, timeout=5)

    tv_home = root / "tv-home"
    tv_home.mkdir(mode=0o777)
    tv_home.chmod(0o777)
    tv_dir = tv_home / "conf-enhanced"
    tv_dir.mkdir(mode=0o700)
    tv_invoke(tv_home, "save")
    tv_target = tv_dir / filename
    saved = tv_target.read_bytes()
    tv_dir.chmod(0o777)
    tv_invoke(tv_home, "load")
    assert mode(tv_dir) == 0o700 and mode(tv_home) == 0o777
    assert mode(tv_target) == 0o600 and tv_target.read_bytes() == saved
    tv_invoke(tv_home, "save")
    tv_invoke(tv_home, "load")
    saved = tv_target.read_bytes()
    # Actual 0.3.54 recurrence: the directory is already 0700, but
    # installation has restored the file to 0777. Keep the token bytes.
    tv_target.chmod(0o777)
    tv_invoke(tv_home, "load")
    assert mode(tv_dir) == 0o700 and mode(tv_target) == 0o600
    assert tv_target.read_bytes() == saved
    tv_invoke(tv_home, "load")
    # Both modes may be reset in the same update.
    tv_dir.chmod(0o777)
    tv_target.chmod(0o777)
    tv_invoke(tv_home, "load")
    assert mode(tv_dir) == 0o700 and mode(tv_target) == 0o600
    assert tv_target.read_bytes() == saved
    tv_target.chmod(0o777)
    tv_invoke(tv_home, "reject", override=tv_dir)
    invoke(tv_dir, "reject")
    assert mode(tv_target) == 0o777 and tv_target.read_bytes() == saved
    # A writable hardlink must never be repaired or loaded.
    link = tv_home / "other-file"
    os.link(tv_target, link)
    tv_invoke(tv_home, "reject")
    assert mode(link) == 0o777 and link.read_bytes() == saved
    link.unlink()
    tv_target.chmod(0o4777)
    tv_invoke(tv_home, "reject")
    assert mode(tv_target) == 0o4777
    tv_target.chmod(0o600)
    tv_dir.chmod(0o777)
    tv_invoke(tv_home, "reject", override=tv_dir)
    assert mode(tv_dir) == 0o777
    tv_dir.chmod(0o775)
    tv_invoke(tv_home, "reject")
    assert mode(tv_dir) == 0o775
    tv_dir.chmod(0o777)
    tv_target.chmod(0o666)
    tv_invoke(tv_home, "reject")
    assert mode(tv_dir) == 0o700 and mode(tv_target) == 0o666
    alias_home = root / "tv-alias-home"
    alias_home.mkdir()
    (alias_home / "conf-enhanced").symlink_to(good, target_is_directory=True)
    tv_invoke(alias_home, "reject")
    assert mode(good) == 0o700 and victim.read_bytes() == b"untouched"
    print("WEBOS_CONFIG_LEGACY_MODE_MIGRATION=PASS (directory and file, owner-only, default HOME, restart, unsafe-file rejection)")
    print("PRIVATE_CONFIG_AND_LOG=PASS (roundtrip, migration, links, FIFO, unsafe modes, redaction)")
