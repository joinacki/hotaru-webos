/* ui/art.c - device illustrations and the PSN accounts' avatars from PNG (see art.h). */
#include "art.h"

#include <limits.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "../log.h"
#include "../net/avatar.h"
#include "src/extra/libs/png/lodepng.h"

#define CACHE_MAX       32
#define AVATAR_SIDE_MAX 1024 /* a bigger picture is not an avatar: not decoded */

static const char *const g_names[ART__N] = { "ps5", "ps4", "ds4", "ds3", "dualsense", "unknown" };
static struct {
    bool tried;
    unsigned char *rgba;
    unsigned w, h;
} g_src[ART__N]; /* straight alpha */
static struct {
    art_id_t id;
    lv_coord_t h;
    lv_img_dsc_t dsc;
} g_cache[CACHE_MAX];
static int g_cached;

static const char *assets_dir(void) {
    static char dir[512];
    if (dir[0]) return dir;
    const char *env = getenv("HOTARU_ASSETS_DIR");
#ifdef HOTARU_ASSETS_DIR
    if (!env || !*env) env = HOTARU_ASSETS_DIR;
#endif
    if (env && *env) {
        snprintf(dir, sizeof(dir), "%s", env);
        return dir;
    }
    char exe[400];
    ssize_t n = readlink("/proc/self/exe", exe, sizeof(exe) - 1); /* the TV: next to the binary */
    if (n > 0) {
        exe[n] = '\0';
        char *slash = strrchr(exe, '/');
        if (slash) *slash = '\0';
        snprintf(dir, sizeof(dir), "%s/assets", exe);
    } else {
        snprintf(dir, sizeof(dir), "assets");
    }
    return dir;
}

/* a whole file of at most max bytes; NULL when it cannot be read. Read with stdio: LVGL's lodepng
 * opens files through lv_fs, which has no drive in this app */
static unsigned char *read_file(const char *path, long max, size_t *len) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    unsigned char *buf = NULL;
    long n = fseek(f, 0, SEEK_END) == 0 ? ftell(f) : -1;
    if (n > 0 && n <= max && fseek(f, 0, SEEK_SET) == 0 && (buf = malloc((size_t)n)) &&
        fread(buf, 1, (size_t)n, f) != (size_t)n) {
        free(buf);
        buf = NULL;
    }
    fclose(f);
    *len = buf ? (size_t)n : 0;
    return buf;
}

static bool load(art_id_t id) {
    if (g_src[id].tried) return g_src[id].rgba != NULL;
    g_src[id].tried = true;
    char path[600];
    snprintf(path, sizeof(path), "%s/devices/%s.png", assets_dir(), g_names[id]);
    size_t n = 0;
    unsigned char *buf = read_file(path, LONG_MAX, &n);
    if (!buf) {
        log_msg("art: %s missing", path);
        return false;
    }
    unsigned err = lodepng_decode32(&g_src[id].rgba, &g_src[id].w, &g_src[id].h, buf, n);
    free(buf);
    if (err) {
        log_msg("art: %s: %s", path, lodepng_error_text(err));
        g_src[id].rgba = NULL;
        return false;
    }
    return true;
}

bool art_exists(art_id_t id) { return load(id); }

float art_aspect(art_id_t id) { return load(id) ? (float)g_src[id].w / (float)g_src[id].h : 1.0f; }

/* Area resample: each output pixel is the coverage-weighted mean of the source pixels under it,
 * on premultiplied colour so transparent pixels do not darken the edges. Rows, then columns. */
static lv_color_t *resample(const unsigned char *rgba, int sw, int sh, int dw, int dh) {
    float *tmp = calloc((size_t)dw * (size_t)sh * 4, sizeof(float));
    float *out = calloc((size_t)dw * (size_t)dh * 4, sizeof(float));
    lv_color_t *px = malloc((size_t)dw * (size_t)dh * sizeof(lv_color_t));
    if (!tmp || !out || !px) {
        free(tmp);
        free(out);
        free(px);
        return NULL;
    }
    float sx = (float)sw / (float)dw, sy = (float)sh / (float)dh;
    for (int y = 0; y < sh; y++) {
        const unsigned char *row = &rgba[(size_t)y * (size_t)sw * 4];
        for (int x = 0; x < dw; x++) {
            float x0 = (float)x * sx, x1 = x0 + sx, acc[4] = { 0 }, wsum = 0;
            for (int i = (int)x0; i < (int)ceilf(x1) && i < sw; i++) {
                float w = fminf(x1, (float)(i + 1)) - fmaxf(x0, (float)i);
                if (w <= 0) continue;
                const unsigned char *p = &row[i * 4];
                float a = (float)p[3] / 255.0f * w;
                acc[0] += p[0] * a;
                acc[1] += p[1] * a;
                acc[2] += p[2] * a;
                acc[3] += a;
                wsum += w;
            }
            float *o = &tmp[((size_t)y * (size_t)dw + (size_t)x) * 4];
            for (int c = 0; c < 4; c++) o[c] = wsum > 0 ? acc[c] / wsum : 0;
        }
    }
    for (int y = 0; y < dh; y++) {
        float y0 = (float)y * sy, y1 = y0 + sy;
        float *o = &out[(size_t)y * (size_t)dw * 4];
        for (int i = (int)y0; i < (int)ceilf(y1) && i < sh; i++) {
            float w = (fminf(y1, (float)(i + 1)) - fmaxf(y0, (float)i)) / sy;
            if (w <= 0) continue;
            const float *p = &tmp[(size_t)i * (size_t)dw * 4];
            for (int x = 0; x < dw * 4; x++) o[x] += p[x] * w;
        }
    }
    for (int i = 0; i < dw * dh; i++) {
        const float *p = &out[(size_t)i * 4];
        float a = p[3];
        int r = a > 0 ? (int)lroundf(p[0] / a) : 0, g = a > 0 ? (int)lroundf(p[1] / a) : 0,
            b = a > 0 ? (int)lroundf(p[2] / a) : 0;
        px[i] = lv_color_make((uint8_t)LV_CLAMP(0, r, 255), (uint8_t)LV_CLAMP(0, g, 255), (uint8_t)LV_CLAMP(0, b, 255));
        px[i].ch.alpha = (uint8_t)LV_CLAMP(0, (int)lroundf(a * 255.0f), 255);
    }
    free(tmp);
    free(out);
    return px;
}

const lv_img_dsc_t *art_img(art_id_t id, lv_coord_t h) {
    for (int i = 0; i < g_cached; i++)
        if (g_cache[i].id == id && g_cache[i].h == h) return &g_cache[i].dsc;
    if (h <= 0 || g_cached >= CACHE_MAX || !load(id)) return NULL;
    int w = (int)lroundf(art_aspect(id) * (float)h);
    if (w < 1) w = 1;
    lv_color_t *px = resample(g_src[id].rgba, (int)g_src[id].w, (int)g_src[id].h, w, h);
    if (!px) return NULL;
    lv_img_dsc_t *d = &g_cache[g_cached].dsc;
    memset(d, 0, sizeof(*d));
    d->header.cf = LV_IMG_CF_TRUE_COLOR_ALPHA;
    d->header.w = (uint32_t)w;
    d->header.h = (uint32_t)h;
    d->data_size = (uint32_t)(w * h) * sizeof(lv_color_t);
    d->data = (const uint8_t *)px;
    g_cache[g_cached].id = id;
    g_cache[g_cached].h = h;
    g_cached++;
    return d;
}

lv_obj_t *art_create(lv_obj_t *parent, art_id_t id, lv_coord_t h) {
    lv_obj_t *img = lv_img_create(parent);
    lv_obj_clear_flag(img, LV_OBJ_FLAG_CLICKABLE);
    const lv_img_dsc_t *d = art_img(id, h);
    if (!d) return img;
    lv_img_set_src(img, d);
    lv_img_set_pivot(img, (lv_coord_t)(d->header.w / 2), (lv_coord_t)(d->header.h / 2));
    lv_img_set_antialias(img, true);
    return img;
}

lv_obj_t *art_box(lv_obj_t *parent, art_id_t id, lv_coord_t w, lv_coord_t h) {
    lv_coord_t fit = (lv_coord_t)((float)w / art_aspect(id));
    return art_create(parent, id, fit < h ? fit : h);
}

art_id_t art_console(bool ps5) { return ps5 ? ART_PS5 : ART_PS4; }

art_id_t art_pad(const char *pad_name) {
    if (pad_name && strstr(pad_name, "DualSense")) return ART_DUALSENSE;
    if (pad_name && strstr(pad_name, "PLAYSTATION(R)3")) return ART_DS3;
    return ART_DS4;
}

#if defined(HOTARU_TEST_EVDEV_FIFO) && !defined(HOTARU_HAVE_LIBCHIAKI)
/* ---------- the PSN accounts' avatars ---------- */

static const lv_coord_t g_avatar_sides[] = { ART_AVATAR_TILE, ART_AVATAR_TOPBAR, ART_AVATAR_ROW, ART_AVATAR_SUMMARY };
#define AVATAR_SIDES (sizeof(g_avatar_sides) / sizeof(g_avatar_sides[0]))

typedef struct av {
    struct av *next;
    uint8_t id[8];
    bool there;                     /* the kept file was there when decoded ... */
    struct stat st;                 /* ... and was this one: a new picture is a new file renamed over it */
    lv_img_dsc_t dsc[AVATAR_SIDES]; /* data NULL: no picture */
} av_t;

static struct {
    av_t *live, *retired; /* retired: dropped with a picture an image may still show, freed one reload later */
    unsigned gen;         /* the avatar_generation() live was checked at */
} g_av;

static void av_free(av_t *a) {
    for (size_t k = 0; k < AVATAR_SIDES; k++) {
        lv_img_cache_invalidate_src(&a->dsc[k]);
        free((void *)a->dsc[k].data);
    }
    free(a);
}

/* decode the kept PNG once, area-filtered to every side (in LVGL's colour: B, G, R, A in memory) */
static void av_load(av_t *a) {
    char path[600];
    avatar_path(a->id, path, sizeof(path));
    a->there = stat(path, &a->st) == 0; /* before reading: a newer file is seen as changed at the next reload */
    size_t len = 0;
    unsigned char *png = a->there ? read_file(path, AVATAR_FILE_MAX, &len) : NULL;
    if (!png) return;
    unsigned char *rgba = NULL;
    unsigned w = 0, h = 0;
    unsigned err = lodepng_decode32(&rgba, &w, &h, png, len);
    free(png);
    if (err || !rgba || !w || !h || w > AVATAR_SIDE_MAX || h > AVATAR_SIDE_MAX) {
        if (err) log_msg("avatar: a kept picture was not decoded: %s", lodepng_error_text(err));
        free(rgba);
        return;
    }
    float big = (float)(w > h ? w : h);
    for (size_t k = 0; k < AVATAR_SIDES; k++) {
        int dw = (int)lroundf((float)g_avatar_sides[k] * (float)w / big);
        int dh = (int)lroundf((float)g_avatar_sides[k] * (float)h / big);
        if (dw < 1) dw = 1;
        if (dh < 1) dh = 1;
        lv_color_t *px = resample(rgba, (int)w, (int)h, dw, dh);
        if (!px) {
            log_msg("avatar: no memory to scale a picture");
            for (size_t j = 0; j < k; j++) {
                free((void *)a->dsc[j].data);
                memset(&a->dsc[j], 0, sizeof(a->dsc[j]));
            }
            break;
        }
        lv_img_dsc_t *d = &a->dsc[k];
        d->header.cf = LV_IMG_CF_TRUE_COLOR_ALPHA;
        d->header.w = (uint32_t)dw;
        d->header.h = (uint32_t)dh;
        d->data_size = (uint32_t)(dw * dh) * sizeof(lv_color_t);
        d->data = (const uint8_t *)px;
    }
    free(rgba);
}

/* the generation moved on: the copies whose file changed or went are dropped, those with a picture
 * retired (the ones retired the time before are freed now: the UI has refreshed since) */
static void av_sync(void) {
    unsigned gen = avatar_generation();
    if (gen == g_av.gen) return;
    g_av.gen = gen;
    while (g_av.retired) {
        av_t *a = g_av.retired;
        g_av.retired = a->next;
        av_free(a);
    }
    for (av_t **pp = &g_av.live; *pp;) {
        av_t *a = *pp;
        char path[600];
        struct stat st;
        avatar_path(a->id, path, sizeof(path));
        bool there = stat(path, &st) == 0;
        if (there && a->there && st.st_dev == a->st.st_dev && st.st_ino == a->st.st_ino &&
            st.st_size == a->st.st_size && st.st_mtime == a->st.st_mtime) {
            pp = &a->next;
            continue;
        }
        *pp = a->next;
        if (a->dsc[0].data) {
            a->next = g_av.retired;
            g_av.retired = a;
        } else {
            av_free(a);
        }
    }
}

const lv_img_dsc_t *art_avatar(const uint8_t account_id[8], lv_coord_t side) {
    size_t k = 0;
    while (k < AVATAR_SIDES && g_avatar_sides[k] != side) k++;
    if (k == AVATAR_SIDES) return NULL;
    av_sync();
    av_t *a = g_av.live;
    while (a && memcmp(a->id, account_id, sizeof(a->id)) != 0) a = a->next;
    if (!a) {
        a = calloc(1, sizeof(*a));
        if (!a) return NULL;
        memcpy(a->id, account_id, sizeof(a->id));
        av_load(a);
        a->next = g_av.live;
        g_av.live = a;
    }
    return a->dsc[k].data ? &a->dsc[k] : NULL;
}

#else
const lv_img_dsc_t *art_avatar(const uint8_t account_id[8], lv_coord_t side) {
    (void)account_id;
    (void)side;
    return NULL;
}
#endif
