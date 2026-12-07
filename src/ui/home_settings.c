/* ui/home_settings.c - Home's settings panels: Stream, Controller, PSN account, Log, About.
 *
 * Each panel is big rows on the left and a summary card on the right. A row's value changes
 * in place: LEFT/RIGHT step a segmented choice, the bitrate bar or a toggle, Cross cycles or
 * flips it, or runs an action row. Every edit goes straight to config_get() and is saved
 * debounced (app_settings_changed()).
 */
#include <ctype.h>
#include <stdio.h>
#include <string.h>

#include "../app.h"
#include "../chiaki/session.h"
#include "../config/config.h"
#include "../input/input.h"
#include "../input/dualsense.h"
#include "../log.h"
#include "art.h"
#include "controls.h"
#include "dialog.h"
#include "home_internal.h"
#include "log_view.h"
#include "logo.h"
#include "motion.h"
#include "register.h"

#define MAX_ROWS   5
#define SUM_X      (HOME_PROW_W + 40)
#define SUM_W      (HOME_PANEL_W - SUM_X)
#define SUM_H      (5 * HOME_PROW_H + 4 * HOME_PROW_GAP)
#define SUM_PAD    36
#define SUM_CW     (SUM_W - 2 * SUM_PAD - 4) /* the summary card's content width (inside its border) */
#define HOLD_MS    400                       /* presses closer than this are a held key: a meter speeds up */
#define BUZZ_MS    250                       /* turning rumble on: a short buzz shows it works */
#define BUZZ_LEVEL 160
#define PAD_BATT_W 132 /* the controller summary's battery gauge, and the level it shows as a share of it */
#define PAD_BATT_H 14
#define PAD_BATT_Y 326

typedef enum { ROW_SEG, ROW_METER, ROW_TOGGLE, ROW_ACTION, ROW_INFO, ROW_ACCOUNT } row_kind_t;
typedef enum { ACT_NONE, ACT_ADD_ACCOUNT } row_action_t;

typedef struct {
    lv_obj_t *row, *caption;
    row_kind_t kind;
    row_action_t action;
    bool *flag; /* toggle: the config field it edits */
    ctl_seg_t seg;
    ctl_meter_t meter;
    ctl_toggle_t tgl;
} prow_t;

static const char *const g_names[SET__N] = { "Stream", "Controller", "PSN account", "Log", "About" };
static const uint32_t g_tints[SET__N] = { 0x1d4f9c, 0x58308f, 0x0e6b78, 0x334055, 0x27406a };
static const int g_smooth_ms[] = { 0, 100, 150, 200 };
static const char *const g_codec_opts[] = { "H.264", "H.265", "HDR" };
static const char *const g_smooth_opts[] = { "Off", "100 ms", "150 ms", "200 ms" };

/* The curated choices, as the official Remote Play clients have: one row picks the picture and
 * the bandwidth together. Balanced is the app's default and the official app's default rate.
 * Custom is a fourth segment but a state, not a choice: it is shown when the values match no
 * preset, and it is what reveals the fine rows (Quality and Bitrate). Codec and smoothing are
 * not part of a preset, so they stay where they are. */
typedef struct {
    const char *name;
    int width, height, fps, bitrate_kbps;
} stream_preset_t;

static const stream_preset_t g_presets[] = {
    { "Data saver", 1280, 720, 60, 8000 },
    { "Balanced", 1920, 1080, 60, 15000 },
    { "High quality", 1920, 1080, 60, 30000 },
};
#define PRESET_N      ((int)(sizeof(g_presets) / sizeof(g_presets[0])))
#define PRESET_CUSTOM PRESET_N
static const char *const g_preset_opts[] = { "Data saver", "Balanced", "High quality", "Custom" };
static const char *const g_quality_opts[] = { "720p30", "720p60", "1080p30", "1080p60" };

/* the stream panel's rows, in the order they are built */
enum { ST_PRESET, ST_QUALITY, ST_CODEC, ST_BITRATE, ST_SMOOTH };

static struct {
    lv_obj_t *panel[SET__N];
    prow_t rows[SET__N][MAX_ROWS];
    int nrows[SET__N];
    lv_obj_t *sum_big, *sum_txt, *sum_fill, *sum_note;                 /* Stream */
    lv_obj_t *pad_art_box, *pad_art, *pad_name, *pad_state, *pad_note; /* Controller */
    lv_obj_t *pad_batt, *pad_batt_fill, *pad_batt_pct;                 /* Controller: the battery gauge */
    lv_obj_t *log_card, *log;                                          /* Log */
    lv_obj_t *about_ver, *about_net;                                   /* About */
    art_id_t pad_art_id;
    int shown;
} g = { .shown = -1 };

const char *home_settings_name(int panel) { return panel >= 0 && panel < SET__N ? g_names[panel] : ""; }
uint32_t home_settings_tint(int panel) { return panel >= 0 && panel < SET__N ? g_tints[panel] : COL_TINT_NEUTRAL; }
lv_obj_t *home_settings_log(void) { return g.shown == SET_LOG ? g.log : NULL; }

/* ---------- stream settings <-> controls ---------- */

static int smooth_index(int ms) {
    int best = 0;
    for (int i = 1; i < (int)(sizeof(g_smooth_ms) / sizeof(g_smooth_ms[0])); i++)
        if (ms >= g_smooth_ms[i]) best = i;
    return best;
}

/* "HDR" is the H.265 HDR profile; the old separate HDR switch meant the same. The TV is an
 * HDR10 set and the PS5 sends HDR10, so it stays a first-class choice; a PS4 streams H.264/SDR
 * whatever is picked here (session_real.c). */
static int codec_index(const stream_settings_t *s) {
    return s->hdr || s->codec == CODEC_H265_HDR ? 2 : s->codec == CODEC_H264 ? 0 : 1;
}

static int quality_index(const stream_settings_t *s) { return (s->height >= 1080) * 2 + (s->fps >= 60); }

static void quality_values(int i, int *w, int *h, int *fps) {
    *w = i >= 2 ? 1920 : 1280;
    *h = i >= 2 ? 1080 : 720;
    *fps = i % 2 ? 60 : 30;
}

static int preset_index(const stream_settings_t *s) {
    if (s->custom) return PRESET_CUSTOM;
    for (int i = 0; i < PRESET_N; i++)
        if (s->width == g_presets[i].width && s->height == g_presets[i].height && s->fps == g_presets[i].fps &&
            s->bitrate_kbps == g_presets[i].bitrate_kbps)
            return i;
    return PRESET_CUSTOM;
}

static bool stream_custom(const stream_settings_t *s) { return preset_index(s) == PRESET_CUSTOM; }

int home_settings_codec_options(void) { return g.rows[SET_STREAM][ST_CODEC].seg.n; }

/* "Custom" when the values are not a preset (a state, so the caption can say it too) */
static const char *preset_name(const stream_settings_t *s) {
    int i = preset_index(s);
    return i < PRESET_N ? g_presets[i].name : "Custom";
}

/* the panel follows the values: every control's selection, and whether the fine rows (Quality and
 * Bitrate) are shown at all, which is what Custom means here */
static void stream_controls_refresh(void) {
    const stream_settings_t *s = &config_get()->stream;
    prow_t *r = g.rows[SET_STREAM];
    bool custom = stream_custom(s);
    ctl_seg_select(&r[ST_PRESET].seg, preset_index(s));
    ctl_seg_select(&r[ST_QUALITY].seg, quality_index(s));
    ctl_seg_select(&r[ST_CODEC].seg, app_stream_h264_only() ? 0 : codec_index(s));
    ctl_meter_set(&r[ST_BITRATE].meter, s->bitrate_kbps / 1000);
    ctl_seg_select(&r[ST_SMOOTH].seg, smooth_index(s->smooth_ms));
    lv_coord_t y = 0;
    for (int i = 0; i < g.nrows[SET_STREAM]; i++) {
        bool fine = i == ST_QUALITY || i == ST_BITRATE;
        if (fine && !custom) lv_obj_add_flag(r[i].row, LV_OBJ_FLAG_HIDDEN);
        else lv_obj_clear_flag(r[i].row, LV_OBJ_FLAG_HIDDEN);
        if (lv_obj_has_flag(r[i].row, LV_OBJ_FLAG_HIDDEN)) continue;
        lv_obj_set_y(r[i].row, y);
        y += HOME_PROW_H + HOME_PROW_GAP;
    }
}

static void stream_apply(int row, int v) {
    stream_settings_t *s = &config_get()->stream;
    switch (row) {
        case ST_PRESET:
            s->custom = v >= PRESET_N;
            if (v < PRESET_N) {
                s->width = g_presets[v].width;
                s->height = g_presets[v].height;
                s->fps = g_presets[v].fps;
                s->bitrate_kbps = g_presets[v].bitrate_kbps;
            }
            break;
        case ST_QUALITY:
            s->custom = true;
            quality_values(v, &s->width, &s->height, &s->fps);
            break;
        case ST_CODEC:
            s->codec = v == 0 ? CODEC_H264 : v == 1 ? CODEC_H265 : CODEC_H265_HDR;
            s->hdr = v == 2;
            break;
        case ST_BITRATE:
            s->custom = true;
            s->bitrate_kbps = v * 1000;
            break;
        case ST_SMOOTH: s->smooth_ms = g_smooth_ms[v]; break;
        default: return;
    }
    app_settings_changed();
}

/* ---------- building ---------- */

static prow_t *add_row(int p, const char *title, const char *caption) {
    prow_t *r = &g.rows[p][g.nrows[p]];
    int i = g.nrows[p]++;
    r->row = ctl_rect(g.panel[p], HOME_PROW_W, HOME_PROW_H, 26, COL_FROST, 12);
    lv_obj_set_pos(r->row, 0, i * (HOME_PROW_H + HOME_PROW_GAP));
    ctl_outline(r->row, 4, 4);
    lv_obj_t *t = ctl_label(r->row, FONT_HEADING, COL_TEXT, title);
    lv_obj_set_pos(t, 32, 14);
    r->caption = ctl_label(r->row, FONT_CAPTION, COL_MUTED, caption);
    lv_obj_set_pos(r->caption, 32, 52);
    return r;
}

static void row_seg(prow_t *r, const char *const *opts, int n, int sel, lv_coord_t w) {
    r->kind = ROW_SEG;
    ctl_seg_create(&r->seg, r->row, opts, n, sel, w);
    lv_obj_align(r->seg.box, LV_ALIGN_RIGHT_MID, -14, 0);
}

static void row_toggle(prow_t *r, bool *flag) {
    r->kind = ROW_TOGGLE;
    r->flag = flag;
    ctl_toggle_create(&r->tgl, r->row, *flag);
    lv_obj_align(r->tgl.track, LV_ALIGN_RIGHT_MID, -24, 0);
}

static void row_action(prow_t *r, row_action_t act, const char *sym, bool danger) {
    r->kind = ROW_ACTION;
    r->action = act;
    lv_obj_t *ic = ctl_label(r->row, FONT_TITLE, danger ? COL_ERR : COL_TEXT, sym);
    lv_obj_align(ic, LV_ALIGN_RIGHT_MID, -32, 0);
    if (danger) lv_obj_set_style_text_color(lv_obj_get_child(r->row, 0), C(COL_DANGER_TEXT), 0);
}

static lv_obj_t *summary(int p, const char *over) {
    lv_obj_t *s = ctl_rect(g.panel[p], SUM_W, SUM_H, 30, COL_SHADE, LV_OPA_20);
    lv_obj_set_pos(s, SUM_X, 0);
    lv_obj_set_style_border_width(s, 2, 0);
    lv_obj_set_style_border_color(s, lv_color_white(), 0);
    lv_obj_set_style_border_opa(s, LV_OPA_10, 0);
    lv_obj_set_style_pad_all(s, SUM_PAD, 0);
    lv_obj_t *o = ctl_label(s, FONT_SMALL, COL_ACCENT_HI, over);
    lv_obj_set_style_text_letter_space(o, 3, 0);
    return s;
}

static void build_stream(void) {
    const stream_settings_t *s = &config_get()->stream;
    row_seg(add_row(SET_STREAM, "Preset", "Picture and bandwidth in one choice"), g_preset_opts, 4, preset_index(s),
            160);
    row_seg(add_row(SET_STREAM, "Quality", "Resolution and frame rate together"), g_quality_opts, 4, quality_index(s),
            140);
    /* a webOS 4 TV's media API has no H.265 and no HDR: one option, and the caption says why */
    bool h264 = app_stream_h264_only();
    row_seg(add_row(SET_STREAM, "Codec",
                    h264 ? "H.264 only: this TV's media API has no H.265 or HDR"
                         : "Decoded in hardware; HDR needs an HDR picture mode"),
            g_codec_opts, h264 ? 1 : 3, h264 ? 0 : codec_index(s), 150);
    prow_t *r = add_row(SET_STREAM, "Bitrate", "Lower it if the picture stutters");
    r->kind = ROW_METER;
    ctl_meter_create(&r->meter, r->row, 300, 2, 50, s->bitrate_kbps / 1000, "%d Mbps");
    lv_obj_align(r->meter.box, LV_ALIGN_RIGHT_MID, -36, 0);
    row_seg(add_row(SET_STREAM, "Smooth playback", "Hides Wi-Fi stalls, adds this much delay"), g_smooth_opts, 4,
            smooth_index(s->smooth_ms), 130);
    stream_controls_refresh();

    lv_obj_t *c = summary(SET_STREAM, "WHAT THE CONSOLE SENDS");
    g.sum_big = ctl_label(c, FONT_HERO, COL_TEXT, "");
    lv_obj_set_pos(g.sum_big, 0, 40);
    g.sum_txt = ctl_label(c, FONT_BODY, COL_MUTED, "");
    lv_obj_set_pos(g.sum_txt, 0, 110);
    lv_obj_t *bw = ctl_label(c, FONT_SMALL, COL_ACCENT_HI, "BANDWIDTH");
    lv_obj_set_style_text_letter_space(bw, 3, 0);
    lv_obj_set_pos(bw, 0, 200);
    lv_obj_t *track = ctl_rect(c, SUM_CW, 16, LV_RADIUS_CIRCLE, COL_FROST, LV_OPA_10);
    lv_obj_set_pos(track, 0, 234);
    g.sum_fill = ctl_rect(track, 16, 16, LV_RADIUS_CIRCLE, COL_ACCENT_HI, LV_OPA_COVER);
    g.sum_note = ctl_label(c, FONT_CAPTION, COL_MUTED, "");
    lv_obj_set_width(g.sum_note, SUM_CW);
    lv_label_set_long_mode(g.sum_note, LV_LABEL_LONG_WRAP);
    lv_obj_set_pos(g.sum_note, 0, 280);
}

static void build_pad(void) {
    input_settings_t *in = &config_get()->input;
    row_toggle(add_row(SET_PAD, "Rumble / haptics", "Vibrate with in-game feedback"), &in->rumble);
    row_toggle(add_row(SET_PAD, "Touchpad", "Send finger positions to the console"), &in->touchpad);
    row_toggle(add_row(SET_PAD, "Motion sensors", "Send gyroscope and accelerometer"), &in->motion);
    row_toggle(add_row(SET_PAD, "Controller lights", "Follow console lightbar and player LEDs"), &in->indicators);
    lv_obj_t *c = summary(SET_PAD, "CONTROLLER");
    g.pad_art_box = ctl_obj(c);
    lv_obj_set_size(g.pad_art_box, SUM_CW, 200);
    lv_obj_set_pos(g.pad_art_box, 0, 30);
    g.pad_name = ctl_label(c, FONT_TITLE, COL_TEXT, "");
    lv_obj_set_pos(g.pad_name, 0, 250);
    g.pad_state = ctl_label(c, FONT_CAPTION, COL_MUTED, "");
    lv_obj_set_pos(g.pad_state, 0, 296);
    /* the level hid-sony publishes for a DualShock 4 or 3; hidden for a pad that reports none */
    g.pad_batt = ctl_obj(c);
    lv_obj_set_size(g.pad_batt, SUM_CW, SP_XL);
    lv_obj_set_pos(g.pad_batt, 0, PAD_BATT_Y);
    lv_obj_t *track = ctl_rect(g.pad_batt, PAD_BATT_W, PAD_BATT_H, R_PILL, COL_FROST, LV_OPA_20);
    lv_obj_set_pos(track, 0, (SP_XL - PAD_BATT_H) / 2);
    g.pad_batt_fill = ctl_rect(track, 0, PAD_BATT_H, R_PILL, COL_OK, LV_OPA_COVER);
    g.pad_batt_pct = ctl_label(g.pad_batt, FONT_CAPTION, COL_SUBTLE, "");
    lv_obj_set_pos(g.pad_batt_pct, PAD_BATT_W + SP_S, 0);
    lv_obj_add_flag(g.pad_batt, LV_OBJ_FLAG_HIDDEN);
    g.pad_note = ctl_label(c, FONT_CAPTION, COL_MUTED, "");
    lv_obj_set_width(g.pad_note, SUM_CW);
    lv_label_set_long_mode(g.pad_note, LV_LABEL_LONG_WRAP);
    lv_obj_set_pos(g.pad_note, 0, 358);
    g.pad_art_id = ART__N;
}

/* ---------- the PSN account panel: one row per linked account, and the focused one's summary ---------- */

static struct {
    lv_obj_t *card, *avatar, *ini, *name, *state, *dot[2], *list[2], *more, *status;
    int focus;
    int built; /* the account count the rows were built for: 3 and 4 both make four rows, with different ones */
} A = { .built = -1 };

static ctl_menu_t g_acc_menu;
static int g_acc_menu_row = -1;

static const char *account_name(int i) {
    const char *n = app_psn_account_name(i);
    return n[0] ? n : "PSN account";
}

static void account_initials(char out[8], const char *name) {
    memset(out, 0, 8);
    if (!name[0]) {
        snprintf(out, 8, "%s", LV_SYMBOL_WIFI);
        return;
    }
    for (int i = 0; i < 2 && name[i]; i++) {
        char c = name[i];
        out[i] = c >= 'a' && c <= 'z' ? (char)(c - 'a' + 'A') : c;
    }
}

/* account i's picture in a round avatar of that side, its initials while there is none */
static void account_avatar(lv_obj_t *circle, int i, lv_coord_t side) {
    const config_psn_t *p = i >= 0 ? config_psn_at(i) : NULL;
    ctl_avatar_set(circle, p ? art_avatar(p->account_id, side) : NULL);
}

static void account_caption(int i, char *out, size_t cap) {
    int n = app_psn_account_consoles(i);
    snprintf(out, cap, "%d console%s" BULLET "%s", n, n == 1 ? "" : "s",
             app_psn_account_linked(i) ? "signed in" : "not signed in");
}

static void account_summary_refresh(void) {
    if (!A.card) return;
    int n = app_psn_account_count();
    int i = A.focus;
    if (i < 0 || i >= n) i = n ? 0 : -1;
    const char *name = i >= 0 ? account_name(i) : "Not signed in";
    char ini[8];
    account_initials(ini, i >= 0 ? name : "");
    lv_label_set_text(A.ini, ini);
    account_avatar(A.avatar, i, ART_AVATAR_SUMMARY);
    lv_label_set_text(A.name, name);
    lv_label_set_text(A.state, i < 0                       ? "Sign in to find your consoles"
                               : app_psn_account_linked(i) ? "Signed in on this TV"
                                                           : "Account ID only: not signed in");
    const char *consoles[2];
    int got = 0, total = 0;
    for (int h = 0; h < app_host_count(); h++) {
        const app_host_t *host = app_host(h);
        if (i < 0 || host->account != i) continue;
        total++;
        if (got < 2) consoles[got++] = host->name;
    }
    for (int k = 0; k < 2; k++) {
        bool on = k < got;
        if (on) lv_label_set_text(A.list[k], consoles[k]);
        if (on) {
            lv_obj_clear_flag(A.list[k], LV_OBJ_FLAG_HIDDEN);
            lv_obj_clear_flag(A.dot[k], LV_OBJ_FLAG_HIDDEN);
        } else {
            lv_obj_add_flag(A.list[k], LV_OBJ_FLAG_HIDDEN);
            lv_obj_add_flag(A.dot[k], LV_OBJ_FLAG_HIDDEN);
        }
    }
    if (total > 2) {
        lv_label_set_text_fmt(A.more, "and %d more", total - 2);
        lv_obj_clear_flag(A.more, LV_OBJ_FLAG_HIDDEN);
    } else lv_obj_add_flag(A.more, LV_OBJ_FLAG_HIDDEN);
    const char *msg = i >= 0 ? app_psn_account_status(i) : "";
    bool bad = msg[0] && app_reg_state() == APP_REG_FAILED && !strcmp(msg, app_reg_error());
    lv_label_set_text(A.status, msg);
    lv_obj_set_style_text_color(A.status, C(bad ? COL_DANGER_TEXT : COL_ACCENT_HI), 0);
}

static void account_summary_build(void) {
    lv_obj_t *c = A.card = summary(SET_ACCOUNT, "PLAYSTATION NETWORK");
    A.avatar = ctl_rect(c, ART_AVATAR_SUMMARY, ART_AVATAR_SUMMARY, LV_RADIUS_CIRCLE, 0, LV_OPA_COVER);
    ctl_grad(A.avatar, COL_PSN, COL_PSN_DEEP);
    lv_obj_set_pos(A.avatar, 0, 28);
    A.ini = ctl_label(A.avatar, FONT_HERO, COL_TEXT, "");
    lv_obj_center(A.ini);
    A.name = ctl_label(c, FONT_TITLE, COL_TEXT, "");
    lv_obj_set_pos(A.name, 0, 160);
    lv_obj_set_width(A.name, SUM_CW);
    lv_label_set_long_mode(A.name, LV_LABEL_LONG_DOT);
    A.state = ctl_label(c, FONT_CAPTION, COL_MUTED, "");
    lv_obj_set_pos(A.state, 0, 200);
    lv_obj_t *over = ctl_label(c, FONT_SMALL, COL_ACCENT_HI, "CONSOLES ON THIS ACCOUNT");
    lv_obj_set_style_text_letter_space(over, 3, 0);
    lv_obj_set_pos(over, 0, 244);
    for (int k = 0; k < 2; k++) {
        A.dot[k] = ctl_dot(c, 10, COL_OK);
        lv_obj_set_pos(A.dot[k], 2, 280 + k * 32);
        A.list[k] = ctl_label(c, FONT_BODY, COL_TEXT, "");
        lv_obj_set_pos(A.list[k], 26, 268 + k * 32);
        lv_obj_set_width(A.list[k], SUM_CW - 26);
        lv_label_set_long_mode(A.list[k], LV_LABEL_LONG_DOT);
    }
    A.more = ctl_label(c, FONT_CAPTION, COL_MUTED, "");
    lv_obj_set_pos(A.more, 26, 332);
    A.status = ctl_label(c, FONT_CAPTION, COL_ACCENT_HI, "");
    lv_obj_set_width(A.status, SUM_CW);
    lv_label_set_long_mode(A.status, LV_LABEL_LONG_WRAP);
    lv_obj_set_pos(A.status, 0, 366);
}

static void account_rows_build(void) {
    lv_obj_t *p = g.panel[SET_ACCOUNT];
    if (g_acc_menu.card) ctl_menu_close(&g_acc_menu);
    g_acc_menu_row = -1;
    lv_obj_clean(p);
    memset(g.rows[SET_ACCOUNT], 0, sizeof(g.rows[SET_ACCOUNT]));
    g.nrows[SET_ACCOUNT] = 0;
    for (int i = 0; i < app_psn_account_count(); i++) {
        char cap[80];
        account_caption(i, cap, sizeof(cap));
        prow_t *r = add_row(SET_ACCOUNT, account_name(i), cap);
        r->kind = ROW_ACCOUNT;
        lv_obj_t *av = ctl_rect(r->row, ART_AVATAR_ROW, ART_AVATAR_ROW, LV_RADIUS_CIRCLE, 0, LV_OPA_COVER);
        ctl_grad(av, COL_PSN, COL_PSN_DEEP);
        lv_obj_set_pos(av, 24, 18);
        char ini[8];
        account_initials(ini, account_name(i));
        lv_obj_center(ctl_label(av, FONT_CAPTION, COL_TEXT, ini));
        account_avatar(av, i, ART_AVATAR_ROW);
        lv_obj_set_pos(lv_obj_get_child(r->row, 0), 100, 14);
        lv_obj_set_pos(lv_obj_get_child(r->row, 1), 100, 52);
    }
    if (app_psn_account_count() < CONFIG_MAX_ACCOUNTS) { /* the panel is five rows: no room for a fifth */
        prow_t *add = add_row(SET_ACCOUNT, "Add a PSN account", "Sign in on your phone; it sits next to the others");
        row_action(add, ACT_ADD_ACCOUNT, LV_SYMBOL_PLUS, false);
    }
    A.built = app_psn_account_count();
    account_summary_build();
    account_summary_refresh();
}

static void build_account(void) { account_rows_build(); }

static void build_log(void) {
    g.log_card = ctl_rect(g.panel[SET_LOG], HOME_PANEL_W, SUM_H, 30, COL_SHADE, LV_OPA_30);
    lv_obj_set_style_border_width(g.log_card, 2, 0);
    lv_obj_set_style_border_color(g.log_card, lv_color_white(), 0);
    lv_obj_set_style_border_opa(g.log_card, LV_OPA_10, 0);
    ctl_outline(g.log_card, 4, 4);
    lv_obj_set_style_pad_all(g.log_card, SP_M, 0);
    lv_obj_set_flex_flow(g.log_card, LV_FLEX_FLOW_COLUMN);
    g.log = log_view_create(g.log_card);
    lv_obj_set_style_bg_opa(g.log, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(g.log, 0, 0);
    g.nrows[SET_LOG] = 1; /* the console itself: UP/DOWN scroll it */
}

static void build_about(void) {
    char ver[64];
    snprintf(ver, sizeof(ver), "LVGL %d.%d.%d, SDL2, libchiaki from chiaki-ng", LVGL_VERSION_MAJOR, LVGL_VERSION_MINOR,
             LVGL_VERSION_PATCH);
    prow_t *app = add_row(SET_ABOUT, HOTARU_APP_NAME " " HOTARU_VERSION, "");
    app->kind = ROW_INFO;
    g.about_ver = app->caption;
    add_row(SET_ABOUT, "Remote Play",
            session_available() ? "libchiaki: real sessions and registration"
                                : "Simulated sessions (libchiaki not linked)")
        ->kind = ROW_INFO;
    prow_t *net = add_row(SET_ABOUT, "Network", "");
    net->kind = ROW_INFO;
    g.about_net = net->caption;
    add_row(SET_ABOUT, "Built with", ver)->kind = ROW_INFO;
    row_toggle(add_row(SET_ABOUT, "Diagnostics", "Logs input, discovery and frame timing to " LOG_PATH),
               &config_get()->debug.probe);
    lv_obj_t *c = summary(SET_ABOUT, "ABOUT");
    lv_obj_t *logo = ui_logo(c, 140);
    lv_obj_set_pos(logo, 0, 50);
    lv_obj_t *n = ctl_label(c, FONT_TITLE, COL_TEXT, HOTARU_APP_NAME);
    lv_obj_set_pos(n, 0, 220);
    lv_obj_t *d = ctl_label(c, FONT_CAPTION, COL_MUTED,
                            "Open source (AGPL-3.0), built on chiaki-ng. "
                            "Source: " HOME_SOURCE_URL);
    lv_obj_set_width(d, SUM_CW);
    lv_label_set_long_mode(d, LV_LABEL_LONG_WRAP);
    lv_obj_set_pos(d, 0, 266);
}

void home_settings_build(lv_obj_t *parent) {
    for (int p = 0; p < SET__N; p++) {
        g.panel[p] = ctl_obj(parent);
        lv_obj_set_size(g.panel[p], HOME_PANEL_W, SUM_H);
        lv_obj_set_pos(g.panel[p], HOME_SAFE_X, HOME_PANEL_Y);
        ctl_margin(g.panel[p], 16); /* a focused row's ring is 8 px outside it */
        lv_obj_add_flag(g.panel[p], LV_OBJ_FLAG_HIDDEN);
    }
    build_stream();
    build_pad();
    build_account();
    build_log();
    build_about();
    home_settings_refresh();
}

/* ---------- state ---------- */

static void refresh_stream(void) {
    const stream_settings_t *s = &config_get()->stream;
    int kbps = s->bitrate_kbps;
    stream_controls_refresh();
    lv_label_set_text_fmt(g.sum_big, "%dp%d", s->height, s->fps);
    bool h264 = app_stream_h264_only();
    lv_label_set_text_fmt(g.sum_txt, "%s" BULLET "%s" BULLET "%d Mbps",
                          h264 || s->codec == CODEC_H264 ? "H.264" : "H.265",
                          !h264 && codec_index(s) == 2 ? "HDR" : "SDR", kbps / 1000);
    motion_to(g.sum_fill, MO_W, 16 + (SUM_CW - 16) * kbps / 50000, 260, 0, NULL);
    lv_label_set_text(g.sum_note, app_conn_state() == CONN_IDLE
                                      ? "Video settings apply the next time you connect."
                                      : "Changes restart the stream when you close the menu.");
}

static void refresh_pad(void) {
    pad_state_t st = input_pad_state();
    const char *name = input_pad_name();
    art_id_t id = art_pad(name);
    if (id != g.pad_art_id) {
        g.pad_art_id = id;
        lv_obj_clean(g.pad_art_box);
        lv_obj_align(art_create(g.pad_art_box, id, 190), LV_ALIGN_LEFT_MID, -6, 0);
    }
    pad_kind_t kind = input_pad_kind();
    lv_label_set_text(g.pad_name, input_pad_title());
    lv_label_set_text(g.pad_note, kind == PAD_KIND_DS3         ? "Select + Start opens the menu while you play"
                                  : kind == PAD_KIND_DUALSENSE ? "Create + Options opens the menu while you play"
                                                               : "Share + Options opens the menu while you play");
    lv_label_set_text(g.pad_state, st == PAD_ONLINE    ? "Connected"
                                   : st == PAD_OFFLINE ? "Offline: turn it on again"
                                                       : "Not found: pair it with the TV");
    lv_obj_set_style_text_color(g.pad_state, C(st == PAD_ONLINE ? COL_OK : st == PAD_OFFLINE ? COL_ERR : COL_MUTED), 0);
    /* its battery, when the pad reports one (a DualShock 4 or 3 does, a DualSense on webOS 6 does not) */
    pad_battery_t battery;
    if (st == PAD_ONLINE && input_pad_battery_info(&battery)) {
        int pct = battery.percent;
        uint32_t col = pct <= BATT_CRIT ? COL_ERR : pct <= BATT_LOW ? COL_WARN : COL_OK;
        lv_obj_set_style_bg_color(g.pad_batt_fill, C(col), 0);
        lv_obj_set_width(g.pad_batt_fill, PAD_BATT_W * pct / 100);
        lv_label_set_text_fmt(g.pad_batt_pct, "%d%%%s", pct, pad_battery_suffix(battery.status));
        lv_obj_clear_flag(g.pad_batt, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(g.pad_batt, LV_OBJ_FLAG_HIDDEN);
    }
    /* what this pad can do on this TV (a DualSense on webOS 6: neither rumble nor touches reach the app) */
    bool on = st == PAD_ONLINE;
    lv_label_set_text(g.rows[SET_PAD][0].caption, on && !input_pad_rumbles() && !dualsense_ready()
                                                      ? "This controller cannot rumble on this TV"
                                                      : "Vibrate with in-game feedback");
    lv_label_set_text(g.rows[SET_PAD][1].caption, on && !input_pad_touches()
                                                      ? "Its touches do not reach the console on this TV"
                                                      : "Send finger positions to the console");
    lv_label_set_text(g.rows[SET_PAD][2].caption, on && !input_pad_motion() ? "Motion sensors unavailable on this TV"
                                                                            : "Send gyroscope and accelerometer");
    lv_label_set_text(g.rows[SET_PAD][3].caption, on && !dualsense_indicators_ready()
                                                      ? "Console light control unavailable on this TV"
                                                      : "Follow console lightbar and player LEDs");
}

static void refresh_account(void) {
    int n = app_psn_account_count();
    if (A.built != n) { /* signed in, added, or signed out; 3 and 4 accounts both make four rows */
        account_rows_build();
        home_settings_panel_rebuilt(SET_ACCOUNT);
        return;
    }
    for (int i = 0; i < n; i++) { /* signing an id-only account in gives it a name */
        prow_t *r = &g.rows[SET_ACCOUNT][i];
        lv_label_set_text(lv_obj_get_child(r->row, 0), account_name(i));
        char cap[80], ini[8];
        account_caption(i, cap, sizeof(cap));
        lv_label_set_text(r->caption, cap);
        lv_obj_t *av = lv_obj_get_child(r->row, 2);
        if (av && lv_obj_get_child_cnt(av)) {
            account_initials(ini, account_name(i));
            lv_label_set_text(lv_obj_get_child(av, 0), ini);
            account_avatar(av, i, ART_AVATAR_ROW);
        }
    }
    account_summary_refresh();
}

void home_settings_refresh(void) {
    refresh_stream();
    refresh_pad();
    refresh_account();
    const char *update = app_update_version();
    if (update[0]) lv_label_set_text_fmt(g.about_ver, "Version %s is available at " HOME_SOURCE_URL, update);
    else lv_label_set_text(g.about_ver, "PlayStation Remote Play for LG webOS TVs");
    lv_obj_set_style_text_color(g.about_ver, C(update[0] ? COL_ACCENT_HI : COL_MUTED), 0);
    char ifname[32], ip[64];
    if (app_local_ip(ifname, sizeof(ifname), ip, sizeof(ip))) lv_label_set_text_fmt(g.about_net, "%s  %s", ifname, ip);
    else lv_label_set_text(g.about_net, "No network");
}

void home_settings_show(int panel, bool anim) {
    for (int p = 0; p < SET__N; p++)
        if (p != panel) lv_obj_add_flag(g.panel[p], LV_OBJ_FLAG_HIDDEN);
    g.shown = panel;
    if (panel < 0 || panel >= SET__N) return;
    lv_obj_clear_flag(g.panel[panel], LV_OBJ_FLAG_HIDDEN);
    if (anim) motion_enter(g.panel[panel], 40, 28);
    if (panel == SET_LOG) lv_obj_scroll_to_y(g.log, LV_COORD_MAX, LV_ANIM_OFF);
}

/* the first row the focus can take: info rows are only read */
int home_settings_first_row(int panel) {
    if (panel == SET_LOG) return 0;
    for (int i = 0; panel >= 0 && panel < SET__N && i < g.nrows[panel]; i++)
        if (g.rows[panel][i].kind != ROW_INFO) return i;
    return -1;
}

bool home_settings_enterable(int panel) { return home_settings_first_row(panel) >= 0; }

void home_settings_focus(int panel, int row) {
    for (int p = 0; p < SET__N; p++) {
        if (p == SET_LOG) {
            bool on = p == panel && row >= 0;
            motion_to(g.log_card, MO_OUTLINE_OPA, on ? LV_OPA_COVER : LV_OPA_TRANSP, 160, 0, NULL);
            continue;
        }
        for (int i = 0; i < g.nrows[p]; i++) {
            prow_t *r = &g.rows[p][i];
            bool on = p == panel && i == row;
            motion_to(r->row, MO_OUTLINE_OPA, on ? LV_OPA_COVER : LV_OPA_TRANSP, 160, 0, NULL);
            motion_to(r->row, MO_BG_OPA, on ? LV_OPA_20 : 12, 160, 0, NULL);
            if (r->kind == ROW_SEG) ctl_seg_focus(&r->seg, on);
            if (r->kind == ROW_METER) ctl_meter_focus(&r->meter, on);
        }
    }
    if (panel == SET_ACCOUNT) {
        A.focus = row;
        account_summary_refresh();
    }
}

static void bump(lv_obj_t *o, int dir) { motion_from(o, MO_TX, dir * 14, 0, 380, 0, motion_shake); }

static void account_sign_out(void *user) {
    int i = (int)(intptr_t)user;
    if (app_psn_sign_out(i)) return;
    if (A.status) { /* in use: say so in the summary */
        lv_label_set_text(A.status, "Disconnect before signing out");
        lv_obj_set_style_text_color(A.status, C(COL_DANGER_TEXT), 0);
    }
}

static void account_sign_out_ask(int i) {
    char title[64], msg[256];
    const char *name = account_name(i);
    snprintf(title, sizeof(title), "Sign out of %s?", name);
    snprintf(msg, sizeof(msg), "The consoles found through %s leave Home. Consoles paired with a PIN keep their keys.",
             name);
    ui_confirm(title, msg, "Sign out", ART__N, account_sign_out, (void *)(intptr_t)i);
}

static void account_menu_open(int row) {
    if (g_acc_menu.card || row < 0 || row >= app_psn_account_count()) return;
    g_acc_menu_row = row;
    static const ctl_menu_item_t linked_items[] = {
        { LV_SYMBOL_REFRESH, "Refresh consoles", "Lists this account's consoles again", false, false },
        { LV_SYMBOL_CLOSE, "Sign out", "Keeps the consoles paired with a PIN", false, true },
    };
    static const ctl_menu_item_t id_only_items[] = {
        { LV_SYMBOL_DOWNLOAD, "Sign in again", "Sign in on your phone to use this account", false, false },
        { LV_SYMBOL_CLOSE, "Sign out", "Keeps the consoles paired with a PIN", false, true },
    };
    const ctl_menu_item_t *items = app_psn_account_linked(row) ? linked_items : id_only_items;
    lv_area_t a;
    lv_obj_update_layout(g.panel[SET_ACCOUNT]);
    lv_obj_get_coords(g.rows[SET_ACCOUNT][row].row, &a);
    bool up = a.y2 + SP_M + ctl_menu_height(2) > 1080 - HOME_SAFE_Y; /* the title-safe bottom */
    ctl_menu_open(&g_acc_menu, lv_obj_get_parent(g.panel[SET_ACCOUNT]), &a, up, items, 2, 0);
}

bool home_settings_menu_open(void) { return g_acc_menu.card != NULL; }

void home_settings_menu_close(void) {
    ctl_menu_close(&g_acc_menu);
    g_acc_menu_row = -1;
}

static void account_menu_choose(void) {
    int sel = g_acc_menu.sel, row = g_acc_menu_row;
    ctl_menu_close(&g_acc_menu);
    g_acc_menu_row = -1;
    if (row < 0) return;
    if (sel == 0) {
        if (app_psn_account_linked(row)) {
            app_psn_refresh(row);
            home_settings_refresh();
        } else ui_register_open_psn_add(); /* signing in with that account's id updates the row */
    } else account_sign_out_ask(row);
}

static void run_action(prow_t *r) {
    switch (r->action) {
        case ACT_ADD_ACCOUNT: ui_register_open_psn_add(); break;
        case ACT_NONE: break;
    }
}

static void buzz_end_cb(lv_timer_t *t) {
    (void)t;
    input_rumble(0, 0);
}

static void edit_row(int panel, int row, uint32_t key) {
    prow_t *r = &g.rows[panel][row];
    int d = key == LV_KEY_LEFT ? -1 : 1;
    switch (r->kind) {
        case ROW_SEG: {
            /* a one-choice row (the Codec row on a webOS 4 TV) has nothing to step to: Cross bumps like LEFT/RIGHT */
            int s = key != LV_KEY_ENTER ? r->seg.sel + d : r->seg.n == 1 ? -1 : (r->seg.sel + 1) % r->seg.n;
            if (s < 0 || s >= r->seg.n) {
                bump(r->seg.box, d);
                return;
            }
            ctl_seg_select(&r->seg, s);
            if (panel == SET_STREAM) stream_apply(row, s);
            break;
        }
        case ROW_METER: {
            if (key == LV_KEY_ENTER) return;
            if ((d < 0 && r->meter.val == r->meter.min) || (d > 0 && r->meter.val == r->meter.max)) {
                bump(r->meter.box, d);
                return;
            }
            /* held: 1 a step at first, then 2, then 5, landing on multiples of the step */
            static uint32_t held_at;
            static int held_run, held_dir;
            held_run = d == held_dir && lv_tick_elaps(held_at) < HOLD_MS ? held_run + 1 : 0;
            held_dir = d;
            held_at = lv_tick_get();
            int step = held_run < 4 ? 1 : held_run < 10 ? 2 : 5;
            int v = d > 0 ? (r->meter.val / step + 1) * step : ((r->meter.val + step - 1) / step - 1) * step;
            ctl_meter_set(&r->meter, LV_CLAMP(r->meter.min, v, r->meter.max));
            if (panel == SET_STREAM) stream_apply(row, r->meter.val);
            break;
        }
        case ROW_TOGGLE: {
            bool v = key == LV_KEY_ENTER ? !r->tgl.val : d > 0;
            if (v == r->tgl.val) {
                bump(r->tgl.track, d);
                return;
            }
            ctl_toggle_set(&r->tgl, v);
            *r->flag = v;
            app_settings_changed();
            if (v && r->flag == &config_get()->input.rumble && input_pad_rumbles()) {
                input_rumble(BUZZ_LEVEL, BUZZ_LEVEL);
                lv_timer_set_repeat_count(lv_timer_create(buzz_end_cb, BUZZ_MS, NULL), 1);
            }
            break;
        }
        case ROW_ACCOUNT:
            if (key == LV_KEY_ENTER && panel == SET_ACCOUNT) account_menu_open(row);
            return;
        case ROW_ACTION:
            if (key == LV_KEY_ENTER) run_action(r);
            return;
        case ROW_INFO: return;
    }
    refresh_stream();
    home_values_changed();
}

bool home_settings_key(int panel, int *row, uint32_t key) {
    if (panel == SET_ACCOUNT && g_acc_menu.card) { /* the account's menu takes every key */
        if (key == LV_KEY_UP) ctl_menu_move(&g_acc_menu, -1);
        else if (key == LV_KEY_DOWN) ctl_menu_move(&g_acc_menu, 1);
        else if (key == LV_KEY_ENTER) account_menu_choose();
        return true;
    }
    if (panel == SET_LOG) { /* the console: UP/DOWN scroll it, UP at the top leaves */
        lv_coord_t step = 3 * (lv_font_get_line_height(FONT_BODY) + SP_S);
        if (key == LV_KEY_UP) {
            if (lv_obj_get_scroll_top(g.log) <= 0) return false;
            lv_obj_scroll_by(g.log, 0, LV_MIN(step, lv_obj_get_scroll_top(g.log)), LV_ANIM_ON);
        } else if (key == LV_KEY_DOWN) {
            lv_obj_scroll_by(g.log, 0, -LV_MIN(step, lv_obj_get_scroll_bottom(g.log)), LV_ANIM_ON);
        }
        return true;
    }
    if (key == LV_KEY_UP || key == LV_KEY_DOWN) { /* the next row that is not an info or a hidden row */
        int d = key == LV_KEY_UP ? -1 : 1, r = *row + d;
        while (r >= 0 && r < g.nrows[panel] &&
               (g.rows[panel][r].kind == ROW_INFO || lv_obj_has_flag(g.rows[panel][r].row, LV_OBJ_FLAG_HIDDEN)))
            r += d;
        if (r < 0) return false;
        if (r < g.nrows[panel]) *row = r;
    } else if (key == LV_KEY_LEFT || key == LV_KEY_RIGHT || key == LV_KEY_ENTER) {
        edit_row(panel, *row, key);
    }
    home_settings_focus(panel, *row);
    return true;
}

const char *home_settings_caption(int panel) {
    static char buf[64];
    const stream_settings_t *s = &config_get()->stream;
    switch (panel) {
        case SET_STREAM:
            snprintf(buf, sizeof(buf), "%s" BULLET "%dp" BULLET "%d fps" BULLET "%d Mbps", preset_name(s), s->height,
                     s->fps, s->bitrate_kbps / 1000);
            return buf;
        case SET_PAD: return input_pad_state() == PAD_ONLINE ? input_pad_name() : "No controller";
        case SET_ACCOUNT: {
            int n = app_psn_account_count();
            if (!n) return "Not signed in";
            if (n == 1) return account_name(0);
            snprintf(buf, sizeof(buf), "%s + %d", account_name(0), n - 1);
            return buf;
        }
        case SET_LOG: return "What just happened";
        case SET_ABOUT: return "Versions, network, diagnostics";
    }
    return "";
}

/* for the host tests: whether a Stream row is shown at all (Quality and Bitrate only in Custom) */
bool home_stream_row_visible(int row) {
    return row >= 0 && row < g.nrows[SET_STREAM] && !lv_obj_has_flag(g.rows[SET_STREAM][row].row, LV_OBJ_FLAG_HIDDEN);
}
