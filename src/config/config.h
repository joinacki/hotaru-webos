/* config/config.h - user settings, registered consoles, the PSN account and the device UID.
 *
 * Everything lives in memory and is persisted to one file by config_save().
 * The mutators below only change memory; callers save afterwards (app.c saves
 * after registration/forget and debounced after settings edits). The one
 * exception is config_device_uid(): it saves as soon as it generates the UID,
 * so the id stays stable even if the app is killed before the next save.
 *
 * Location: $HOTARU_CONFIG_DIR/hotaru-enhanced.conf when that variable is set (host
 * tests, simulator). Otherwise, on the TV, $HOME/conf-enhanced/hotaru-enhanced.conf: the jailer
 * sets HOME to the app's install directory, which is writable on webOS 4+ and
 * survives reboots (moonlight-tv keeps its pairing keys there the same way).
 * TODO(path): confirm on the TV whether an update over the same app id keeps
 * that directory; an uninstall certainly removes it. Elsewhere (macOS) the
 * default is $HOME/.hotaru-enhanced. Only if neither path is supplied, use
 * /tmp/hotaru-enhanced. Unsafe or unavailable selected paths disable persistence.
 * Credentials remain plaintext protected by owner-only permissions, not encrypted.
 *
 * Format: UTF-8 text, one `key=value` per line, '#' starts a comment line.
 * The value is everything after the first '='; in strings `\\`, `\n` and `\r`
 * are escaped. Byte arrays are lower-case hex. Hosts are `host.<i>.<field>`
 * with i = 0..CONFIG_MAX_HOSTS-1. Unknown keys and invalid values are skipped,
 * so a missing, partial or corrupt file falls back to the defaults. Saving
 * uses an exclusive 0600 temporary file in a pinned 0700 directory and atomically
 * renames it over the old one. Symlinks, hardlinks and unsafe ownership are rejected.
 *
 *   version=1
 *   device_uid=0000000700410080<32 hex>
 *   stream.codec=1
 *   input.rumble=1
 *   session.sleep_on_disconnect=0
 *   psn.0.account_id=<16 hex>
 *   psn.0.online_id=renjfk
 *   host.0.nickname=PS5-123
 *   host.0.psn_account_id=<16 hex>
 *   host.0.rp_key=<32 hex>
 */
#ifndef HOTARU_CONFIG_H
#define HOTARU_CONFIG_H

#include <stdbool.h>
#include <stdint.h>

#define CONFIG_MAX_HOSTS    16
#define CONFIG_MAX_ACCOUNTS 4
#define CONFIG_DUID_LEN     48 /* chiaki's DUID_PREFIX (16 hex) + 16 random bytes as hex */

typedef enum { CODEC_H264, CODEC_H265, CODEC_H265_HDR } video_codec_t;

typedef struct {
    video_codec_t codec;
    int width, height; /* 1280x720 or 1920x1080 */
    int fps;           /* 30 or 60 */
    int bitrate_kbps;
    bool hdr;
    bool custom;   /* the Stream panel's Custom mode: show the fine rows, the values are not a preset */
    int smooth_ms; /* playout buffer that hides Wi-Fi stalls: 0 (off) .. 300; applies live */
} stream_settings_t;

typedef struct {
    bool rumble;     /* the console's rumble reaches the pad */
    bool touchpad;   /* touches on the pad's touchpad reach the console (its click always does) */
    bool indicators; /* follow console lightbar and player LEDs */
    bool motion;     /* calibrated gyro and accelerometer reach the console */
} input_settings_t;

typedef struct {
    bool sleep_on_disconnect; /* ending a stream from the menu asks the console to go to rest mode */
} session_settings_t;

typedef struct {
    bool probe; /* Settings > About > Diagnostics: log what the TV checks need (log.h log_probe) */
} debug_settings_t;

typedef struct {
    stream_settings_t stream;
    input_settings_t input;
    session_settings_t session;
    debug_settings_t debug;
} config_t;

/* a console paired via Remote Play registration (keys come from libchiaki), or
 * one found through the linked PSN account (holepunch; no address/keys) */
typedef struct {
    char nickname[64];
    char addr[64]; /* last known IP or hostname; empty for a PSN console */
    bool is_ps5;
    uint8_t server_mac[6]; /* identity of a LAN console (all zero = unknown) */
    uint8_t rp_regist_key[16];
    uint8_t rp_key[16];
    bool via_psn;              /* found through the PSN account, connect over holepunch */
    uint8_t psn_uid[32];       /* PSN device uid (all zero = not a PSN console) */
    uint8_t psn_account_id[8]; /* the PSN account this pairing belongs to (all zero: none) */
    bool prefer_psn;           /* on a PSN entry whose console is PIN-paired too: connect over PSN (app.h routes) */
} config_host_t;

/* a linked PSN account (OAuth via QR + code, see chiaki/session.h); a console is paired per
 * account, so a shared console has one entry and one tile per account */
typedef struct {
    bool linked;
    uint8_t account_id[8]; /* PSN account id */
    char online_id[32];
    char access_token[256];
    char refresh_token[256];
    long long expires_at; /* unix time the access token expires; 0 = unknown (refresh on next use) */
} config_psn_t;

config_t *config_get(void);
const char *config_codec_name(video_codec_t codec);

bool config_load(void);        /* defaults, then the file; false if there was no readable file */
bool config_save(void);        /* atomic write; false (and logged) on any I/O error */
const char *config_path(void); /* the file config_load()/config_save() use */

/* registered consoles, in registration order. A host is a duplicate of another
 * when both have a MAC and the MACs match, or (when a MAC is unknown) when they
 * share a non-empty addr. */
int config_host_count(void);
const config_host_t *config_host(int index);     /* NULL if out of range */
int config_host_find(const config_host_t *host); /* index of its duplicate, or -1 */
bool config_host_add(const config_host_t *host); /* false when full, empty or a duplicate */
bool config_host_update(int index, const config_host_t *host);
bool config_host_remove(int index);

int config_psn_count(void);
const config_psn_t *config_psn_at(int index);       /* NULL if out of range */
config_psn_t *config_psn_edit(int index);           /* the backend updates tokens and expiry in place */
int config_psn_find(const uint8_t account_id[8]);   /* -1 when that account is not stored */
int config_psn_add(const config_psn_t *account);    /* add, or merge into the account with its id; -1 */
int config_psn_add_id(const uint8_t account_id[8]); /* manual entry: an id without tokens */
void config_psn_set_tokens(int index, const char *access_token, const char *refresh_token, long long expires_at);
void config_psn_remove(int index); /* drops its PSN-only consoles; PIN pairings keep their keys */

const char *config_device_uid(void); /* stable device UID; generated (and saved) on first call */

#endif
