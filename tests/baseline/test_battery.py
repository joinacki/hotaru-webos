"""Production battery reader against isolated synthetic power_supply trees."""
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
DRIVER = r'''
#include "input/battery.h"
#include <assert.h>
#include <stdio.h>
#include <string.h>
int main(int argc, char **argv) {
    assert(argc == 2);
    pad_battery_t b = { .percent = 99, .status = PAD_BATTERY_FULL };
    if (pad_battery_read(argv[1], &b)) printf("%d %d%s\n", b.percent, b.status, pad_battery_suffix(b.status));
    else {
        assert(b.percent == 0 && b.status == PAD_BATTERY_UNKNOWN);
        puts("unknown");
    }
}
'''

def main():
    with tempfile.TemporaryDirectory() as d:
        base = Path(d)
        driver = base / "driver.c"
        driver.write_text(DRIVER)
        exe = base / "test-battery"
        subprocess.run(["cc", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
                        "-fsanitize=undefined", "-fno-sanitize-recover=all",
                        "-I", str(ROOT / "src"), str(driver), str(ROOT / "src/input/battery.c"),
                        "-o", str(exe)], check=True)
        supply = base / "power_supply"
        supply.mkdir()
        def read():
            return subprocess.check_output([str(exe), str(supply)], text=True).strip()
        assert read() == "unknown"
        other = supply / "BAT0"
        other.mkdir()
        (other / "capacity").write_text("90\n")
        assert read() == "unknown"
        sony = supply / "ps-controller-battery-aa:bb:cc:dd:ee:01"
        sony.mkdir()
        cap = sony / "capacity"
        status = sony / "status"
        for pct in [0, 1, 50, 100]:
            cap.write_text(f"{pct}\n")
            assert read() == f"{pct} 0"
        for bad in ["-1", "101", "1junk", "", "1\x00", "9999999999999999999999", "2"*70]:
            cap.write_text(bad)
            assert read() == "unknown"
        cap.write_text("40\n")
        for value, expected in [("Charging", "40 2 Charging"), ("Full", "40 3 Full"),
                                ("Discharging", "40 1"), ("Not charging", "40 4"),
                                ("Unknown", "40 0"), ("Charging garbage", "40 0")]:
            status.write_text(value + "\n")
            assert read() == expected
        duplicate = supply / "sony_controller_battery_aa:bb:cc:dd:ee:02"
        duplicate.mkdir()
        (duplicate / "capacity").write_text("30\n")
        assert read() == "unknown"
        (duplicate / "capacity").unlink()
        duplicate.rmdir()
        cap.unlink()
        assert read() == "unknown"
        print("BATTERY_CAPACITY_STATUS_AND_AMBIGUITY=PASS")

if __name__ == "__main__":
    main()
