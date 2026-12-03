"""Verify event node policy independently of SDL; FIFO only in explicit test mode."""
from pathlib import Path
import os
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
DRIVER = r'''
#include "input/evdev_open.h"
#include <assert.h>
#include <stdio.h>
#include <sys/stat.h>
int main(int argc, char **argv) {
    assert(argc == 4);
    assert(evdev_event_name("event0") && evdev_event_name("event123"));
    assert(!evdev_event_name("event") && !evdev_event_name("event0x") && !evdev_event_name("../event0"));
    assert(evdev_open_node(argv[1], O_RDONLY) < 0); /* regular file */
    assert(evdev_open_node(argv[2], O_RDONLY) < 0); /* symlink */
    assert(evdev_open_node(argv[3], O_RDWR) < 0); /* FIFO never writable */
    int fd = evdev_open_node(argv[3], O_RDONLY);
#ifdef HOTARU_TEST_EVDEV_FIFO
    assert(fd >= 0 && evdev_path_matches(argv[3], fd));
    assert(evdev_reopen_writable(argv[3], fd) < 0);
    assert(unlink(argv[3]) == 0);
    assert(!evdev_path_matches(argv[3], fd));
    assert(mkfifo(argv[3], 0600) == 0);
    assert(!evdev_path_matches(argv[3], fd));
    close(fd);
#else
    assert(fd < 0);
#endif
    return 0;
}
'''
with tempfile.TemporaryDirectory() as temp:
    root = Path(temp)
    source = root / "driver.c"
    source.write_text(DRIVER)
    regular, link, fifo = (root / f"event{i}" for i in range(3))
    regular.write_text("untouched")
    os.mkfifo(fifo, 0o600)
    link.symlink_to(fifo)
    for flags in ([], ["-DHOTARU_TEST_EVDEV_FIFO=1"]):
        binary = root / "driver"
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror", *flags,
                        "-I", str(ROOT / "src"), str(source), "-o", str(binary)], check=True)
        subprocess.run([str(binary), str(regular), str(link), str(fifo)], check=True, timeout=5)
    assert regular.read_text() == "untouched"
    result = subprocess.run(["cc", "-std=gnu11", "-DHOTARU_TEST_EVDEV_FIFO=1", "-DHOTARU_HAVE_NDL=1",
                             "-I", str(ROOT / "src"), "-fsyntax-only", str(source)], capture_output=True)
    assert result.returncode != 0
    print("EVDEV_NODE_POLICY=PASS (names, symlinks, non-device files, test-only FIFO, TV guard)")
