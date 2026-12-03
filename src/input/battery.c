#include "battery.h"

#include <ctype.h>
#include <dirent.h>
#include <stdio.h>
#include <string.h>

static bool read_value(const char *directory, const char *name, const char *field, char *out, size_t size) {
    char path[800];
    int n = snprintf(path, sizeof(path), "%s/%s/%s", directory, name, field);
    if (n < 0 || (size_t)n >= sizeof(path)) return false;
    FILE *f = fopen(path, "r");
    if (!f) return false;
    size_t count = fread(out, 1, size - 1, f);
    bool ok = count > 0 && feof(f) && !ferror(f) && !memchr(out, '\0', count);
    fclose(f);
    if (!ok) return false;
    while (count && isspace((unsigned char)out[count - 1])) count--;
    out[count] = '\0';
    return count > 0;
}

static bool capacity(const char *value, int *out) {
    int result = 0;
    for (const unsigned char *p = (const unsigned char *)value; *p; p++) {
        if (*p < '0' || *p > '9') return false;
        result = result * 10 + (*p - '0');
        if (result > 100) return false;
    }
    *out = result;
    return true;
}

static pad_battery_status_t status(const char *value) {
    if (!strcmp(value, "Charging")) return PAD_BATTERY_CHARGING;
    if (!strcmp(value, "Discharging")) return PAD_BATTERY_DISCHARGING;
    if (!strcmp(value, "Full")) return PAD_BATTERY_FULL;
    if (!strcmp(value, "Not charging")) return PAD_BATTERY_NOT_CHARGING;
    return PAD_BATTERY_UNKNOWN;
}

bool pad_battery_read(const char *directory, pad_battery_t *out) {
    if (!out) return false;
    *out = (pad_battery_t){ 0 };
    if (!directory) return false;
    DIR *d = opendir(directory);
    if (!d) return false;
    bool found = false;
    pad_battery_t sample = { 0 };
    for (struct dirent *e; (e = readdir(d));) {
        /* Only the known hid-sony and hid-playstation power-supply names. */
        bool sony = strncmp(e->d_name, "sony_controller_battery_", 24) == 0;
        bool playstation = strncmp(e->d_name, "ps-controller-battery-", 22) == 0;
        if (!sony && !playstation) continue;
        if (found) { /* ambiguous: never choose another battery by directory order */
            closedir(d);
            return false;
        }
        found = true;
        char value[64];
        if (!read_value(directory, e->d_name, "capacity", value, sizeof(value)) || !capacity(value, &sample.percent)) {
            closedir(d);
            return false;
        }
        if (read_value(directory, e->d_name, "status", value, sizeof(value))) sample.status = status(value);
    }
    closedir(d);
    if (found) *out = sample;
    return found;
}

const char *pad_battery_suffix(pad_battery_status_t status) {
    switch (status) {
        case PAD_BATTERY_CHARGING: return " Charging";
        case PAD_BATTERY_FULL: return " Full";
        default: return "";
    }
}
