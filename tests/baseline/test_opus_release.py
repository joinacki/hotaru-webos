"""Exercise the actual pinned static Opus release with ordinary codec and PLC."""
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[2]
COMP = next(c for c in json.loads((ROOT / "native-dependencies.lock.json").read_text())["components"]
            if c["name"] == "opus")
FLAGS = ["--enable-static", "--disable-shared", "--with-pic", "--disable-doc",
         "--disable-extra-programs", "--disable-dred", "--disable-deep-plc",
         "--disable-osce", "--disable-osce-training-data"]

TEST = r'''
#include <opus.h>
#include <math.h>
#include <stdio.h>
#include <string.h>

#define CHECK(x) do { if (!(x)) { fprintf(stderr, "failed: %s\n", #x); return 1; } } while (0)
int main(int argc, char **argv)
{
    int error, n;
    opus_int16 pcm[960 * 2], out[960 * 2];
    unsigned char packet[4000];
    CHECK(argc == 2 && strncmp(opus_get_version_string(), "libopus ", 8) == 0);
    CHECK(strcmp(opus_get_version_string() + 8, argv[1]) == 0);
    OpusEncoder *enc = opus_encoder_create(48000, 2, OPUS_APPLICATION_AUDIO, &error);
    CHECK(enc && error == OPUS_OK);
    OpusDecoder *dec = opus_decoder_create(48000, 2, &error);
    CHECK(dec && error == OPUS_OK);
    CHECK(opus_encoder_ctl(enc, OPUS_SET_BITRATE(128000)) == OPUS_OK);
    long energy = 0;
    for (int frame = 0; frame < 10; ++frame) {
        for (int i = 0; i < 960; ++i) {
            pcm[2*i] = (opus_int16)(12000 * sin((frame*960+i)*0.0575958653));
            pcm[2*i+1] = (opus_int16)(8000 * sin((frame*960+i)*0.086393798));
        }
        n = opus_encode(enc, pcm, 960, packet, sizeof(packet));
        CHECK(n > 0);
        CHECK(opus_packet_get_nb_samples(packet, n, 48000) == 960);
        CHECK(opus_decode(dec, frame == 4 ? NULL : packet, frame == 4 ? 0 : n,
                          out, 960, 0) == 960);
        if (frame == 9) {
            for (int i = 0; i < 960*2; ++i)
                energy += out[i] < 0 ? -out[i] : out[i];
        }
    }
    CHECK(energy > 10000);
    opus_encoder_destroy(enc);
    opus_decoder_destroy(dec);
    puts("OPUS_STATIC_CODEC=PASS");
    return 0;
}
'''

def run(*args, **kwargs):
    subprocess.run(args, check=True, timeout=300, **kwargs)


with tempfile.TemporaryDirectory(prefix="hotaru-opus-") as tmp:
    root = Path(tmp)
    archive = root / COMP["download"]
    run("curl", "--fail", "--silent", "--show-error", "--location", "--retry", "3",
        "--proto", "=https", "--proto-redir", "=https", "--output", str(archive), COMP["url"])
    if hashlib.sha256(archive.read_bytes()).hexdigest() != COMP["sha256"]:
        raise RuntimeError("opus archive checksum mismatch")
    run("tar", "-xzf", str(archive), "-C", str(root))
    src = root / ("opus-" + COMP["version"])
    stage = root / "stage"
    run(str(src / "configure"), "--prefix=" + str(stage), "--libdir=" + str(stage / "lib"),
        *FLAGS, cwd=src)
    run("make", "-j2", cwd=src)
    run("make", "install", cwd=src)
    config = (src / "config.h").read_text()
    for flag in ("ENABLE_DRED", "ENABLE_DEEP_PLC", "ENABLE_OSCE", "ENABLE_OSCE_TRAINING_DATA"):
        if any(line.startswith("#define " + flag + " ") for line in config.splitlines()):
            raise RuntimeError("unexpected ML feature: " + flag)
    test = root / "regression.c"
    test.write_text(TEST)
    binary = root / "regression"
    run("cc", "-O2", "-Wall", "-Wextra", "-Werror", "-I" + str(stage / "include/opus"),
        str(test), str(stage / "lib/libopus.a"), "-lm", "-o", str(binary))
    run(str(binary), COMP["version"])
