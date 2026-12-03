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
    print("PRIVATE_CONFIG_AND_LOG=PASS (roundtrip, migration, links, FIFO, unsafe modes, redaction)")
