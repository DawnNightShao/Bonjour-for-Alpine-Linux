#define _GNU_SOURCE
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
#include <fcntl.h>
#include <time.h>
#include <math.h>
#include <dirent.h>
#include <errno.h>
#include <sys/mman.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <netinet/in.h>
#include <arpa/inet.h>
#include <linux/fb.h>
#include <linux/input.h>

#include "lvgl/lvgl.h"

#define SCREEN_W 480
#define SCREEN_H 272

// Safe circular visible area avoiding top 10px and bottom 30px defective rows
#define SAFE_X 128
#define SAFE_Y 17
#define SAFE_W 224
#define SAFE_H 216

#define DISP_DEVICE_SWITCH 0x0F
#define FBIOBLANK_CMD 0x4611
#define EQ_BAR_COUNT 16

// Framebuffer globals
static int fb_fd = -1;
static uint32_t *fb_mem = NULL;
static size_t fb_size = 0;
static struct fb_var_screeninfo vinfo;

// Draw buffer (1/4 screen height)
static uint8_t draw_buf[SCREEN_W * 68 * 4];

// Fonts
static lv_font_t *font_time = NULL;
static lv_font_t *font_colon = NULL;
static lv_font_t *font_sec = NULL;
static lv_font_t *font_cn_md = NULL;
static lv_font_t *font_cn_sm = NULL;

// Page containers
static lv_obj_t *page_clock = NULL;
static lv_obj_t *page_music = NULL;
static lv_obj_t *page_voice = NULL;

// Clock page widgets
static lv_obj_t *lbl_greeting = NULL;
static lv_obj_t *lbl_hour = NULL;
static lv_obj_t *lbl_colon = NULL;
static lv_obj_t *lbl_min = NULL;
static lv_obj_t *lbl_sec = NULL;
static lv_obj_t *bar_sec = NULL;
static lv_obj_t *lbl_date = NULL;
static lv_obj_t *env_card = NULL;
static lv_obj_t *lbl_temp = NULL;
static lv_obj_t *lbl_hum = NULL;
static lv_obj_t *lbl_weather_desc = NULL;

// Compact music footer inside clock page
#define CLOCK_EQ_COUNT 7
static lv_obj_t *clock_music_box = NULL;
static lv_obj_t *clock_eq_bars[CLOCK_EQ_COUNT];
static lv_obj_t *lbl_cm_title = NULL;
static lv_obj_t *bar_cm_prog = NULL;

// Music rhythm page widgets
static lv_obj_t *lbl_m_time = NULL;
static lv_obj_t *lbl_m_badge = NULL;
static lv_obj_t *lbl_m_title = NULL;
static lv_obj_t *eq_bars[EQ_BAR_COUNT];
static lv_obj_t *bar_music = NULL;
static lv_obj_t *lbl_m_pos = NULL;
static lv_obj_t *lbl_m_vol = NULL;

// Voice assistant page widgets
#define VOICE_BAR_COUNT 5
static lv_obj_t *lbl_v_badge = NULL;
static lv_obj_t *lbl_v_text = NULL;
static lv_obj_t *lbl_v_time = NULL;
static lv_obj_t *voice_bars[VOICE_BAR_COUNT];

// Shared toast
static lv_obj_t *toast_box = NULL;
static lv_obj_t *toast_lbl = NULL;

// State from /run/bonjour_state.txt and /run/bonjour_dlna.txt
static char st_city[64] = "昌乐·营丘";
static char st_w_desc[64] = "--";
static char st_temp[32] = "--";
static char st_hum[32] = "--";
static int dlna_vol = 80;
static char dlna_state[32] = "STOPPED";
static int dlna_pos = 0;
static int dlna_dur = 0;
static char dlna_title[128] = "DLNA 音乐投屏";
static char ma_state[32] = "STOPPED";
static int ma_pos = 0;
static int ma_dur = 0;
static int ma_vol = 80;
static char ma_title[128] = "";
static char voice_status[24] = "idle";
static char voice_text[256] = "";
static int wifi_ap_mode = 0;
static uint32_t toast_hide_tick = 0;

// Key polling & sync protection
#define MAX_KEY_FDS 4
typedef struct {
    int fd;
    char devname[64];
} key_dev_t;
static key_dev_t key_devs[MAX_KEY_FDS];
static int num_key_devs = 0;
static uint32_t last_key_tick = 0;
static uint32_t last_vol_key_tick = 0;
static uint32_t last_play_key_tick = 0;
static int held_code = -1;
static uint32_t held_start_tick = 0;
static uint32_t top_139_down_tick = 0;
static int top_139_active = 0;

static uint32_t my_tick_cb(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return (uint32_t)(ts.tv_sec * 1000ULL + ts.tv_nsec / 1000000ULL);
}

static void init_fb(void) {
    fb_fd = open("/dev/fb0", O_RDWR);
    if (fb_fd < 0) {
        perror("open /dev/fb0");
        exit(1);
    }

    int disp_fd = open("/dev/disp", O_RDWR);
    if (disp_fd >= 0) {
        unsigned long args[4] = {0, 1, 0, 0};
        ioctl(disp_fd, DISP_DEVICE_SWITCH, args);
        close(disp_fd);
    }

    ioctl(fb_fd, FBIOBLANK_CMD, 0);

    if (ioctl(fb_fd, FBIOGET_VSCREENINFO, &vinfo) < 0) {
        perror("FBIOGET_VSCREENINFO");
        exit(1);
    }

    fb_size = SCREEN_W * SCREEN_H * 4;
    fb_mem = (uint32_t *)mmap(NULL, fb_size, PROT_READ | PROT_WRITE, MAP_SHARED, fb_fd, 0);
    if (fb_mem == MAP_FAILED) {
        perror("mmap fb0");
        exit(1);
    }

    // Clear entire screen to pure white to blend defective top/bottom rows
    for (size_t i = 0; i < SCREEN_W * SCREEN_H; i++) {
        fb_mem[i] = 0xFFFFFFFF;
    }
    ioctl(fb_fd, FBIOPAN_DISPLAY, &vinfo);
}

static void fb_flush_cb(lv_display_t *disp, const lv_area_t *area, uint8_t *px_map) {
    int32_t x1 = area->x1 < 0 ? 0 : area->x1;
    int32_t y1 = area->y1 < 0 ? 0 : area->y1;
    int32_t x2 = area->x2 >= SCREEN_W ? SCREEN_W - 1 : area->x2;
    int32_t y2 = area->y2 >= SCREEN_H ? SCREEN_H - 1 : area->y2;

    int32_t w = area->x2 - area->x1 + 1;
    uint32_t *src = (uint32_t *)px_map;

    for (int32_t y = y1; y <= y2; y++) {
        uint32_t *dst_row = fb_mem + y * SCREEN_W + x1;
        uint32_t *src_row = src + (y - area->y1) * w + (x1 - area->x1);
        memcpy(dst_row, src_row, (size_t)(x2 - x1 + 1) * 4);
    }

    lv_display_flush_ready(disp);
}

static void send_udp_cmd(int port, const char *msg) {
    int sock = socket(AF_INET, SOCK_DGRAM, 0);
    if (sock < 0) return;
    struct sockaddr_in addr;
    memset(&addr, 0, sizeof(addr));
    addr.sin_family = AF_INET;
    addr.sin_port = htons((uint16_t)port);
    addr.sin_addr.s_addr = inet_addr("127.0.0.1");
    sendto(sock, msg, strlen(msg), 0, (struct sockaddr *)&addr, sizeof(addr));
    close(sock);
}

static void trim_newline(char *s) {
    size_t len = strlen(s);
    while (len > 0 && (s[len - 1] == '\n' || s[len - 1] == '\r')) {
        s[--len] = '\0';
    }
}

static void read_state_files(void) {
    uint32_t now_ms = my_tick_cb();

    FILE *f = fopen("/run/bonjour_state.txt", "r");
    if (f) {
        char line[256];
        while (fgets(line, sizeof(line), f)) {
            trim_newline(line);
            if (strncmp(line, "city=", 5) == 0) snprintf(st_city, sizeof(st_city), "%.*s", (int)sizeof(st_city) - 1, line + 5);
            else if (strncmp(line, "w_desc=", 7) == 0) snprintf(st_w_desc, sizeof(st_w_desc), "%.*s", (int)sizeof(st_w_desc) - 1, line + 7);
            else if (strncmp(line, "temp=", 5) == 0) snprintf(st_temp, sizeof(st_temp), "%.*s", (int)sizeof(st_temp) - 1, line + 5);
            else if (strncmp(line, "hum=", 4) == 0) snprintf(st_hum, sizeof(st_hum), "%.*s", (int)sizeof(st_hum) - 1, line + 4);
        }
        fclose(f);
    }

    FILE *fd = fopen("/run/bonjour_dlna.txt", "r");
    if (fd) {
        char line[256];
        while (fgets(line, sizeof(line), fd)) {
            trim_newline(line);
            if (strncmp(line, "vol=", 4) == 0) {
                if (last_vol_key_tick == 0 || (now_ms - last_vol_key_tick) > 2000) {
                    dlna_vol = atoi(line + 4);
                    if (dlna_vol < 0) dlna_vol = 0;
                    if (dlna_vol > 100) dlna_vol = 100;
                }
            } else if (strncmp(line, "state=", 6) == 0) {
                if (last_play_key_tick == 0 || (now_ms - last_play_key_tick) > 1000) {
                    snprintf(dlna_state, sizeof(dlna_state), "%.*s", (int)sizeof(dlna_state) - 1, line + 6);
                }
            } else if (strncmp(line, "pos=", 4) == 0) {
                dlna_pos = atoi(line + 4);
            } else if (strncmp(line, "dur=", 4) == 0) {
                dlna_dur = atoi(line + 4);
            } else if (strncmp(line, "title=", 6) == 0) {
                snprintf(dlna_title, sizeof(dlna_title), "%.*s", (int)sizeof(dlna_title) - 1, line + 6);
            }
        }
        fclose(fd);
    }

    FILE *fm = fopen("/run/bonjour_ma.txt", "r");
    if (fm) {
        char line[256];
        char ms[32] = "STOPPED";
        char mt[128] = "";
        int mp = 0, md = 0, mv = 80;
        while (fgets(line, sizeof(line), fm)) {
            trim_newline(line);
            if (strncmp(line, "state=", 6) == 0) snprintf(ms, sizeof(ms), "%.*s", (int)sizeof(ms) - 1, line + 6);
            else if (strncmp(line, "title=", 6) == 0) snprintf(mt, sizeof(mt), "%.*s", (int)sizeof(mt) - 1, line + 6);
            else if (strncmp(line, "pos=", 4) == 0) mp = atoi(line + 4);
            else if (strncmp(line, "dur=", 4) == 0) md = atoi(line + 4);
            else if (strncmp(line, "vol=", 4) == 0) mv = atoi(line + 4);
        }
        if (last_play_key_tick == 0 || (now_ms - last_play_key_tick) > 2500) {
            snprintf(ma_state, sizeof(ma_state), "%s", ms);
        }
        snprintf(ma_title, sizeof(ma_title), "%s", mt);
        ma_pos = mp;
        ma_dur = md;
        if (last_vol_key_tick == 0 || (now_ms - last_vol_key_tick) > 2500) {
            ma_vol = mv;
        }
        fclose(fm);
    } else {
        snprintf(ma_state, sizeof(ma_state), "STOPPED");
    }

    FILE *fv = fopen("/run/bonjour_voice.txt", "r");
    if (fv) {
        char line[300];
        char ns[24] = "idle";
        char nt[256] = "";
        while (fgets(line, sizeof(line), fv)) {
            trim_newline(line);
            if (strncmp(line, "status=", 7) == 0) {
                snprintf(ns, sizeof(ns), "%.*s", (int)sizeof(ns) - 1, line + 7);
            } else if (strncmp(line, "text=", 5) == 0) {
                snprintf(nt, sizeof(nt), "%.*s", (int)sizeof(nt) - 1, line + 5);
            }
        }
        snprintf(voice_status, sizeof(voice_status), "%s", ns);
        snprintf(voice_text, sizeof(voice_text), "%s", nt);
        fclose(fv);
    } else {
        snprintf(voice_status, sizeof(voice_status), "idle");
        voice_text[0] = '\0';
    }

    FILE *fa = fopen("/run/bonjour_wifi_ap.txt", "r");
    if (fa) {
        wifi_ap_mode = 1;
        fclose(fa);
    } else {
        wifi_ap_mode = 0;
    }
}

static void show_toast(const char *text) {
    if (!toast_box || !toast_lbl) return;
    lv_label_set_text(toast_lbl, text);
    lv_obj_clear_flag(toast_box, LV_OBJ_FLAG_HIDDEN);
    toast_hide_tick = my_tick_cb() + 2000;
}

static void init_keys(void) {
    // Only open event4 (iqs263 capacitive buttons) and event0 (axp81x power button).
    // Never open event3 (sunxi-keyboard floating ADC pin spams key 139).
    const char *targets[] = {"/dev/input/event4", "/dev/input/event0"};
    for (int i = 0; i < 2; i++) {
        int fd = open(targets[i], O_RDONLY | O_NONBLOCK);
        if (fd >= 0 && num_key_devs < MAX_KEY_FDS) {
            key_devs[num_key_devs].fd = fd;
            snprintf(key_devs[num_key_devs].devname, sizeof(key_devs[num_key_devs].devname), "%s", targets[i]);
            num_key_devs++;
        }
    }
}

static void dispatch_key(int code, int is_repeat) {
    uint32_t now = my_tick_cb();
    uint32_t min_gap = is_repeat ? 120 : 90;
    if (now - last_key_tick < min_gap) return;
    last_key_tick = now;

    send_udp_cmd(19999, "WAKE_BOOST");

    int use_ma = (strcmp(dlna_state, "PLAYING") != 0 &&
                  (strcmp(ma_state, "PLAYING") == 0 || strcmp(ma_state, "PAUSED_PLAYBACK") == 0));

    if (code == 114) { // Left button -> Volume Down
        last_vol_key_tick = now;
        char cmd[32], buf[64];
        if (use_ma) {
            ma_vol -= 5;
            if (ma_vol < 0) ma_vol = 0;
            snprintf(cmd, sizeof(cmd), "MA_SET_VOL:%d", ma_vol);
            send_udp_cmd(19999, cmd);
            snprintf(buf, sizeof(buf), "音量 %d%%", ma_vol);
        } else {
            dlna_vol -= 5;
            if (dlna_vol < 0) dlna_vol = 0;
            snprintf(cmd, sizeof(cmd), "SET_VOL:%d", dlna_vol);
            send_udp_cmd(19998, cmd);
            snprintf(buf, sizeof(buf), "音量 %d%%", dlna_vol);
        }
        show_toast(buf);
    } else if (code == 115) { // Right button -> Volume Up
        last_vol_key_tick = now;
        char cmd[32], buf[64];
        if (use_ma) {
            ma_vol += 5;
            if (ma_vol > 100) ma_vol = 100;
            snprintf(cmd, sizeof(cmd), "MA_SET_VOL:%d", ma_vol);
            send_udp_cmd(19999, cmd);
            snprintf(buf, sizeof(buf), "音量 %d%%", ma_vol);
        } else {
            dlna_vol += 5;
            if (dlna_vol > 100) dlna_vol = 100;
            snprintf(cmd, sizeof(cmd), "SET_VOL:%d", dlna_vol);
            send_udp_cmd(19998, cmd);
            snprintf(buf, sizeof(buf), "音量 %d%%", dlna_vol);
        }
        show_toast(buf);
    } else if ((code == 139 || code == 116) && !is_repeat) { // Top/Middle button -> Stop alarm or Play / Pause
        last_play_key_tick = now;
        if (strcmp(voice_status, "speaking") == 0 && strncmp(voice_text, "闹钟", 6) == 0) {
            send_udp_cmd(19999, "ALARM_STOP");
            snprintf(voice_status, sizeof(voice_status), "idle");
            voice_text[0] = '\0';
            show_toast("已关闭闹钟");
        } else if (use_ma) {
            send_udp_cmd(19999, "MA_PLAY_PAUSE");
            if (strcmp(ma_state, "PLAYING") == 0) {
                snprintf(ma_state, sizeof(ma_state), "PAUSED_PLAYBACK");
                show_toast("已暂停播放");
            } else {
                snprintf(ma_state, sizeof(ma_state), "PLAYING");
                show_toast("继续播放");
            }
        } else {
            send_udp_cmd(19998, "PLAY_PAUSE");
            if (strcmp(dlna_state, "PLAYING") == 0) {
                snprintf(dlna_state, sizeof(dlna_state), "PAUSED_PLAYBACK");
                show_toast("已暂停播放");
            } else if (strcmp(dlna_state, "PAUSED_PLAYBACK") == 0) {
                snprintf(dlna_state, sizeof(dlna_state), "PLAYING");
                show_toast("继续播放");
            } else {
                show_toast("暂停 / 播放");
            }
        }
    }
}

static void poll_keys(void) {
    struct input_event ev;
    uint32_t now = my_tick_cb();

    for (int i = 0; i < num_key_devs; i++) {
        while (read(key_devs[i].fd, &ev, sizeof(ev)) == (ssize_t)sizeof(ev)) {
            if (ev.type != EV_KEY) continue;
            if (ev.code != 114 && ev.code != 115 && ev.code != 139 && ev.code != 116) continue;

            // iqs263 proximity/touch (code 139): separate hover/bounce from intentional press
            if (ev.code == 139) {
                if (ev.value == 1) {
                    if (!top_139_active) {
                        top_139_active = 1;
                        top_139_down_tick = now;
                        send_udp_cmd(19999, "WAKE_BOOST"); // always brighten on approach
                    }
                } else if (ev.value == 0 && top_139_active) {
                    uint32_t dur = now - top_139_down_tick;
                    top_139_active = 0;
                    if (strcmp(voice_status, "speaking") == 0 && strncmp(voice_text, "闹钟", 6) == 0 && dur >= 120) {
                        // Easy wave/tap to dismiss ringing alarm
                        dispatch_key(139, 0);
                    } else if (dur >= 500) {
                        // Intentional hold/press (>=500ms) -> Play / Pause
                        dispatch_key(139, 0);
                    }
                    // Hover/bounce (<500ms) -> wake screen only, do NOT pause music
                }
                continue;
            }

            if (ev.value == 1) {
                held_code = ev.code;
                held_start_tick = now;
                dispatch_key(ev.code, 0);
            } else if (ev.value == 0) {
                if (held_code == ev.code) held_code = -1;
            }
        }
    }

    // Smooth continuous volume step when holding Left (114) or Right (115)
    if ((held_code == 114 || held_code == 115) && (now - held_start_tick > 350)) {
        dispatch_key(held_code, 1);
    }
}

static const char *get_greeting(int hour) {
    if (hour >= 5 && hour < 9) return "早上好";
    if (hour >= 9 && hour < 12) return "上午好";
    if (hour >= 12 && hour < 14) return "中午好";
    if (hour >= 14 && hour < 18) return "下午好";
    if (hour >= 18 && hour < 22) return "晚上好";
    return "夜深了";
}

static void build_ui(void) {
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_white(), 0);
    lv_obj_set_style_bg_opa(scr, LV_OPA_COVER, 0);
    lv_obj_clear_flag(scr, LV_OBJ_FLAG_SCROLLABLE);

    // Safe circular container (warm cream palette, outer screen stays pure white to hide defective rows)
    lv_obj_t *box = lv_obj_create(scr);
    lv_obj_set_pos(box, SAFE_X, SAFE_Y);
    lv_obj_set_size(box, SAFE_W, SAFE_H);
    lv_obj_set_style_bg_color(box, lv_color_hex(0xFFF8EE), 0);
    lv_obj_set_style_bg_opa(box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(box, lv_color_hex(0xF5DEC0), 0);
    lv_obj_set_style_border_width(box, 1, 0);
    lv_obj_set_style_radius(box, 108, 0);
    lv_obj_set_style_pad_all(box, 0, 0);
    lv_obj_clear_flag(box, LV_OBJ_FLAG_SCROLLABLE);

    // ==================== PAGE 1: CLOCK + TEMP/HUMIDITY ====================
    page_clock = lv_obj_create(box);
    lv_obj_set_size(page_clock, SAFE_W, SAFE_H);
    lv_obj_set_style_bg_opa(page_clock, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(page_clock, 0, 0);
    lv_obj_set_style_pad_all(page_clock, 0, 0);
    lv_obj_clear_flag(page_clock, LV_OBJ_FLAG_SCROLLABLE);

    lbl_greeting = lv_label_create(page_clock);
    lv_obj_set_style_text_font(lbl_greeting, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_greeting, lv_color_hex(0x9A6B4C), 0);
    lv_label_set_text(lbl_greeting, "早上好 · 昌乐·营丘");
    lv_obj_align(lbl_greeting, LV_ALIGN_TOP_MID, 0, 12);

    lv_obj_t *top_line = lv_obj_create(page_clock);
    lv_obj_set_size(top_line, 44, 2);
    lv_obj_set_style_bg_color(top_line, lv_color_hex(0xF3D5B0), 0);
    lv_obj_set_style_border_width(top_line, 0, 0);
    lv_obj_set_style_radius(top_line, 1, 0);
    lv_obj_align(top_line, LV_ALIGN_TOP_MID, 0, 33);

    lv_obj_t *time_row = lv_obj_create(page_clock);
    lv_obj_set_size(time_row, SAFE_W, 74);
    lv_obj_set_style_bg_opa(time_row, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(time_row, 0, 0);
    lv_obj_set_style_pad_all(time_row, 0, 0);
    lv_obj_clear_flag(time_row, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_align(time_row, LV_ALIGN_TOP_MID, 0, 40);

    lbl_hour = lv_label_create(time_row);
    lv_obj_set_style_text_font(lbl_hour, font_time, 0);
    lv_obj_set_style_text_color(lbl_hour, lv_color_hex(0x3E2723), 0);
    lv_label_set_text(lbl_hour, "12");
    lv_obj_align(lbl_hour, LV_ALIGN_CENTER, -48, 0);

    lbl_colon = lv_label_create(time_row);
    lv_obj_set_style_text_font(lbl_colon, font_colon, 0);
    lv_obj_set_style_text_color(lbl_colon, lv_color_hex(0xEA580C), 0);
    lv_label_set_text(lbl_colon, ":");
    lv_obj_align(lbl_colon, LV_ALIGN_CENTER, -6, -3);

    lbl_min = lv_label_create(time_row);
    lv_obj_set_style_text_font(lbl_min, font_time, 0);
    lv_obj_set_style_text_color(lbl_min, lv_color_hex(0x3E2723), 0);
    lv_label_set_text(lbl_min, "00");
    lv_obj_align(lbl_min, LV_ALIGN_CENTER, 36, 0);

    lbl_sec = lv_label_create(time_row);
    lv_obj_set_style_text_font(lbl_sec, font_sec, 0);
    lv_obj_set_style_text_color(lbl_sec, lv_color_hex(0xA1887F), 0);
    lv_label_set_text(lbl_sec, "00");
    lv_obj_align(lbl_sec, LV_ALIGN_CENTER, 88, 12);

    bar_sec = lv_bar_create(page_clock);
    lv_obj_set_size(bar_sec, 136, 4);
    lv_obj_align(bar_sec, LV_ALIGN_TOP_MID, 0, 115);
    lv_bar_set_range(bar_sec, 0, 60000);
    lv_obj_set_style_bg_color(bar_sec, lv_color_hex(0xFDE6C8), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(bar_sec, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_radius(bar_sec, 2, LV_PART_MAIN);
    lv_obj_set_style_bg_color(bar_sec, lv_color_hex(0xF59E0B), LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(bar_sec, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_radius(bar_sec, 2, LV_PART_INDICATOR);

    lbl_date = lv_label_create(page_clock);
    lv_obj_set_style_text_font(lbl_date, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_date, lv_color_hex(0x6D4C41), 0);
    lv_label_set_text(lbl_date, "12月10日 星期四");
    lv_obj_align(lbl_date, LV_ALIGN_TOP_MID, 0, 126);

    env_card = lv_obj_create(page_clock);
    lv_obj_set_size(env_card, 176, 50);
    lv_obj_align(env_card, LV_ALIGN_TOP_MID, 0, 148);
    lv_obj_set_style_bg_color(env_card, lv_color_hex(0xFFF1E0), 0);
    lv_obj_set_style_bg_opa(env_card, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(env_card, lv_color_hex(0xF5D0A9), 0);
    lv_obj_set_style_border_width(env_card, 1, 0);
    lv_obj_set_style_radius(env_card, 14, 0);
    lv_obj_set_style_pad_all(env_card, 0, 0);
    lv_obj_clear_flag(env_card, LV_OBJ_FLAG_SCROLLABLE);

    lv_obj_t *env_div = lv_obj_create(env_card);
    lv_obj_set_size(env_div, 1, 26);
    lv_obj_align(env_div, LV_ALIGN_CENTER, 0, 0);
    lv_obj_set_style_bg_color(env_div, lv_color_hex(0xECC8A1), 0);
    lv_obj_set_style_border_width(env_div, 0, 0);

    lv_obj_t *lbl_t_title = lv_label_create(env_card);
    lv_obj_set_style_text_font(lbl_t_title, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_t_title, lv_color_hex(0x9A6B4C), 0);
    lv_label_set_text(lbl_t_title, "温度");
    lv_obj_align(lbl_t_title, LV_ALIGN_TOP_MID, -44, 5);

    lbl_temp = lv_label_create(env_card);
    lv_obj_set_style_text_font(lbl_temp, font_cn_md, 0);
    lv_obj_set_style_text_color(lbl_temp, lv_color_hex(0xC2410C), 0);
    lv_label_set_text(lbl_temp, "--°C");
    lv_obj_align(lbl_temp, LV_ALIGN_BOTTOM_MID, -44, -4);

    lv_obj_t *lbl_h_title = lv_label_create(env_card);
    lv_obj_set_style_text_font(lbl_h_title, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_h_title, lv_color_hex(0x9A6B4C), 0);
    lv_label_set_text(lbl_h_title, "湿度");
    lv_obj_align(lbl_h_title, LV_ALIGN_TOP_MID, 44, 5);

    lbl_hum = lv_label_create(env_card);
    lv_obj_set_style_text_font(lbl_hum, font_cn_md, 0);
    lv_obj_set_style_text_color(lbl_hum, lv_color_hex(0xB45309), 0);
    lv_label_set_text(lbl_hum, "--%");
    lv_obj_align(lbl_hum, LV_ALIGN_BOTTOM_MID, 44, -4);

    // Compact music footer (replaces env_card while music is playing/paused)
    clock_music_box = lv_obj_create(page_clock);
    lv_obj_set_size(clock_music_box, 176, 50);
    lv_obj_align(clock_music_box, LV_ALIGN_TOP_MID, 0, 148);
    lv_obj_set_style_bg_color(clock_music_box, lv_color_hex(0xFFF1E0), 0);
    lv_obj_set_style_bg_opa(clock_music_box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(clock_music_box, lv_color_hex(0xF5D0A9), 0);
    lv_obj_set_style_border_width(clock_music_box, 1, 0);
    lv_obj_set_style_radius(clock_music_box, 14, 0);
    lv_obj_set_style_pad_all(clock_music_box, 0, 0);
    lv_obj_clear_flag(clock_music_box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(clock_music_box, LV_OBJ_FLAG_HIDDEN);

    static const uint32_t ceq_colors[CLOCK_EQ_COUNT] = {
        0xFBBF24, 0xF59E0B, 0xEA580C, 0xDC2626, 0xEA580C, 0xF59E0B, 0xFBBF24
    };
    for (int i = 0; i < CLOCK_EQ_COUNT; i++) {
        clock_eq_bars[i] = lv_obj_create(clock_music_box);
        lv_obj_set_size(clock_eq_bars[i], 4, 10);
        lv_obj_set_pos(clock_eq_bars[i], 10 + i * 6, 30);
        lv_obj_set_style_bg_color(clock_eq_bars[i], lv_color_hex(ceq_colors[i]), 0);
        lv_obj_set_style_bg_opa(clock_eq_bars[i], LV_OPA_COVER, 0);
        lv_obj_set_style_border_width(clock_eq_bars[i], 0, 0);
        lv_obj_set_style_radius(clock_eq_bars[i], 2, 0);
    }

    lbl_cm_title = lv_label_create(clock_music_box);
    lv_obj_set_width(lbl_cm_title, 108);
    lv_obj_set_pos(lbl_cm_title, 58, 9);
    lv_obj_set_style_text_font(lbl_cm_title, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_cm_title, lv_color_hex(0x451A03), 0);
    lv_label_set_long_mode(lbl_cm_title, LV_LABEL_LONG_SCROLL_CIRCULAR);
    lv_label_set_text(lbl_cm_title, "正在播放");

    bar_cm_prog = lv_bar_create(clock_music_box);
    lv_obj_set_size(bar_cm_prog, 108, 4);
    lv_obj_set_pos(bar_cm_prog, 58, 34);
    lv_bar_set_range(bar_cm_prog, 0, 100);
    lv_obj_set_style_bg_color(bar_cm_prog, lv_color_hex(0xFDE6C8), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(bar_cm_prog, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_radius(bar_cm_prog, 2, LV_PART_MAIN);
    lv_obj_set_style_bg_color(bar_cm_prog, lv_color_hex(0xEA580C), LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(bar_cm_prog, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_radius(bar_cm_prog, 2, LV_PART_INDICATOR);

    lbl_weather_desc = lv_label_create(page_clock);
    lv_obj_set_style_text_font(lbl_weather_desc, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_weather_desc, lv_color_hex(0xA1887F), 0);
    lv_label_set_text(lbl_weather_desc, "--");
    lv_obj_align(lbl_weather_desc, LV_ALIGN_BOTTOM_MID, 0, -4);

    // ==================== PAGE 2: DLNA MUSIC RHYTHM ====================
    page_music = lv_obj_create(box);
    lv_obj_set_size(page_music, SAFE_W, SAFE_H);
    lv_obj_set_style_bg_opa(page_music, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(page_music, 0, 0);
    lv_obj_set_style_pad_all(page_music, 0, 0);
    lv_obj_clear_flag(page_music, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(page_music, LV_OBJ_FLAG_HIDDEN);

    // Top small clock + play state
    lbl_m_time = lv_label_create(page_music);
    lv_obj_set_style_text_font(lbl_m_time, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_m_time, lv_color_hex(0x9A6B4C), 0);
    lv_label_set_text(lbl_m_time, "12:00");
    lv_obj_align(lbl_m_time, LV_ALIGN_TOP_MID, 0, 12);

    lbl_m_badge = lv_label_create(page_music);
    lv_obj_set_style_text_font(lbl_m_badge, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_m_badge, lv_color_hex(0xEA580C), 0);
    lv_label_set_text(lbl_m_badge, "▶ 律动播放中");
    lv_obj_align(lbl_m_badge, LV_ALIGN_TOP_MID, 0, 29);

    // Track title (scrolling if long)
    lbl_m_title = lv_label_create(page_music);
    lv_obj_set_width(lbl_m_title, 180);
    lv_label_set_long_mode(lbl_m_title, LV_LABEL_LONG_SCROLL_CIRCULAR);
    lv_obj_set_style_text_align(lbl_m_title, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(lbl_m_title, font_cn_md, 0);
    lv_obj_set_style_text_color(lbl_m_title, lv_color_hex(0x3E2723), 0);
    lv_label_set_text(lbl_m_title, "DLNA 音乐投屏");
    lv_obj_align(lbl_m_title, LV_ALIGN_TOP_MID, 0, 48);

    // 16-bar rhythmic spectrum visualizer container
    lv_obj_t *eq_box = lv_obj_create(page_music);
    lv_obj_set_size(eq_box, 184, 72);
    lv_obj_align(eq_box, LV_ALIGN_TOP_MID, 0, 76);
    lv_obj_set_style_bg_color(eq_box, lv_color_hex(0xFFF1E0), 0);
    lv_obj_set_style_bg_opa(eq_box, LV_OPA_COVER, 0);
    lv_obj_set_style_border_color(eq_box, lv_color_hex(0xF5D0A9), 0);
    lv_obj_set_style_border_width(eq_box, 1, 0);
    lv_obj_set_style_radius(eq_box, 14, 0);
    lv_obj_set_style_pad_all(eq_box, 0, 0);
    lv_obj_clear_flag(eq_box, LV_OBJ_FLAG_SCROLLABLE);

    static const uint32_t bar_colors[EQ_BAR_COUNT] = {
        0xF59E0B, 0xF59E0B, 0xF97316, 0xF97316,
        0xEA580C, 0xEA580C, 0xC2410C, 0xC2410C,
        0xC2410C, 0xC2410C, 0xEA580C, 0xEA580C,
        0xF97316, 0xF97316, 0xF59E0B, 0xF59E0B
    };
    int start_x = 14;
    for (int i = 0; i < EQ_BAR_COUNT; i++) {
        eq_bars[i] = lv_obj_create(eq_box);
        lv_obj_set_size(eq_bars[i], 6, 12);
        lv_obj_set_pos(eq_bars[i], start_x + i * 10, 52);
        lv_obj_set_style_bg_color(eq_bars[i], lv_color_hex(bar_colors[i]), 0);
        lv_obj_set_style_bg_opa(eq_bars[i], LV_OPA_COVER, 0);
        lv_obj_set_style_border_width(eq_bars[i], 0, 0);
        lv_obj_set_style_radius(eq_bars[i], 3, 0);
    }

    // Track progress bar
    bar_music = lv_bar_create(page_music);
    lv_obj_set_size(bar_music, 160, 5);
    lv_obj_align(bar_music, LV_ALIGN_TOP_MID, 0, 156);
    lv_bar_set_range(bar_music, 0, 100);
    lv_obj_set_style_bg_color(bar_music, lv_color_hex(0xFDE6C8), LV_PART_MAIN);
    lv_obj_set_style_bg_opa(bar_music, LV_OPA_COVER, LV_PART_MAIN);
    lv_obj_set_style_radius(bar_music, 3, LV_PART_MAIN);
    lv_obj_set_style_bg_color(bar_music, lv_color_hex(0xEA580C), LV_PART_INDICATOR);
    lv_obj_set_style_bg_opa(bar_music, LV_OPA_COVER, LV_PART_INDICATOR);
    lv_obj_set_style_radius(bar_music, 3, LV_PART_INDICATOR);

    lbl_m_pos = lv_label_create(page_music);
    lv_obj_set_style_text_font(lbl_m_pos, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_m_pos, lv_color_hex(0x6D4C41), 0);
    lv_label_set_text(lbl_m_pos, "00:00 / 00:00");
    lv_obj_align(lbl_m_pos, LV_ALIGN_TOP_MID, 0, 166);

    lbl_m_vol = lv_label_create(page_music);
    lv_obj_set_style_text_font(lbl_m_vol, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_m_vol, lv_color_hex(0x9A6B4C), 0);
    lv_label_set_text(lbl_m_vol, "音量 80%");
    lv_obj_align(lbl_m_vol, LV_ALIGN_BOTTOM_MID, 0, -6);

    // ==================== PAGE 3: VOICE ASSISTANT ====================
    page_voice = lv_obj_create(box);
    lv_obj_set_size(page_voice, SAFE_W, SAFE_H);
    lv_obj_set_style_bg_opa(page_voice, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(page_voice, 0, 0);
    lv_obj_set_style_pad_all(page_voice, 0, 0);
    lv_obj_clear_flag(page_voice, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(page_voice, LV_OBJ_FLAG_HIDDEN);

    lbl_v_badge = lv_label_create(page_voice);
    lv_obj_set_style_text_font(lbl_v_badge, font_cn_md ? font_cn_md : font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_v_badge, lv_color_hex(0x0284C7), 0);
    lv_label_set_text(lbl_v_badge, "我在听");
    lv_obj_align(lbl_v_badge, LV_ALIGN_TOP_MID, 0, 14);

    lv_obj_t *v_wave = lv_obj_create(page_voice);
    lv_obj_set_size(v_wave, 110, 62);
    lv_obj_align(v_wave, LV_ALIGN_TOP_MID, 0, 48);
    lv_obj_set_style_bg_opa(v_wave, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(v_wave, 0, 0);
    lv_obj_set_style_pad_all(v_wave, 0, 0);
    lv_obj_clear_flag(v_wave, LV_OBJ_FLAG_SCROLLABLE);

    static const uint32_t v_colors[VOICE_BAR_COUNT] = {
        0x38BDF8, 0x0EA5E9, 0x0284C7, 0x0EA5E9, 0x38BDF8
    };
    for (int i = 0; i < VOICE_BAR_COUNT; i++) {
        voice_bars[i] = lv_obj_create(v_wave);
        lv_obj_set_size(voice_bars[i], 10, 16);
        lv_obj_set_pos(voice_bars[i], 17 + i * 16, 23);
        lv_obj_set_style_bg_color(voice_bars[i], lv_color_hex(v_colors[i]), 0);
        lv_obj_set_style_bg_opa(voice_bars[i], LV_OPA_COVER, 0);
        lv_obj_set_style_border_width(voice_bars[i], 0, 0);
        lv_obj_set_style_radius(voice_bars[i], 5, 0);
    }

    lbl_v_text = lv_label_create(page_voice);
    lv_obj_set_width(lbl_v_text, SAFE_W - 18);
    lv_obj_set_style_text_font(lbl_v_text, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_v_text, lv_color_hex(0x451A03), 0);
    lv_obj_set_style_text_align(lbl_v_text, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_long_mode(lbl_v_text, LV_LABEL_LONG_WRAP);
    lv_label_set_text(lbl_v_text, "我在听，请说...");
    lv_obj_align(lbl_v_text, LV_ALIGN_TOP_MID, 0, 120);

    lbl_v_time = lv_label_create(page_voice);
    lv_obj_set_style_text_font(lbl_v_time, font_cn_sm, 0);
    lv_obj_set_style_text_color(lbl_v_time, lv_color_hex(0x9A6B4C), 0);
    lv_label_set_text(lbl_v_time, "00:00");
    lv_obj_align(lbl_v_time, LV_ALIGN_BOTTOM_MID, 0, -6);

    // ==================== SHARED FLOATING TOAST ====================
    toast_box = lv_obj_create(box);
    lv_obj_set_size(toast_box, 140, 30);
    lv_obj_align(toast_box, LV_ALIGN_BOTTOM_MID, 0, -8);
    lv_obj_set_style_bg_color(toast_box, lv_color_hex(0x451A03), 0);
    lv_obj_set_style_bg_opa(toast_box, LV_OPA_90, 0);
    lv_obj_set_style_border_width(toast_box, 0, 0);
    lv_obj_set_style_radius(toast_box, 15, 0);
    lv_obj_set_style_pad_all(toast_box, 0, 0);
    lv_obj_clear_flag(toast_box, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(toast_box, LV_OBJ_FLAG_HIDDEN);

    toast_lbl = lv_label_create(toast_box);
    lv_obj_set_style_text_font(toast_lbl, font_cn_sm, 0);
    lv_obj_set_style_text_color(toast_lbl, lv_color_hex(0xFFF8EE), 0);
    lv_label_set_text(toast_lbl, "");
    lv_obj_center(toast_lbl);
}

static void update_ui(void) {
    struct timespec ts;
    clock_gettime(CLOCK_REALTIME, &ts);
    struct tm tm_now;
    localtime_r(&ts.tv_sec, &tm_now);

    static int last_sec = -1;
    static uint32_t last_state_read = 0;
    static char last_title[128] = "";
    uint32_t now_ms = my_tick_cb();

    if (now_ms - last_state_read > 150) {
        last_state_read = now_ms;
        read_state_files();
    }

    int is_voice_active = (strcmp(voice_status, "listening") == 0 ||
                           strcmp(voice_status, "thinking") == 0 ||
                           strcmp(voice_status, "speaking") == 0);
    int is_dlna_playing = (strcmp(dlna_state, "PLAYING") == 0);
    int is_dlna_paused  = (strcmp(dlna_state, "PAUSED_PLAYBACK") == 0);
    int is_ma_playing   = (strcmp(ma_state, "PLAYING") == 0);
    int is_ma_paused    = (strcmp(ma_state, "PAUSED_PLAYBACK") == 0);

    int use_ma = 0;
    int is_music_active = 0;
    int is_music_playing = 0;
    if (is_dlna_playing) {
        is_music_active = 1; is_music_playing = 1; use_ma = 0;
    } else if (is_ma_playing) {
        is_music_active = 1; is_music_playing = 1; use_ma = 1;
    } else if (is_dlna_paused) {
        is_music_active = 1; is_music_playing = 0; use_ma = 0;
    } else if (is_ma_paused) {
        is_music_active = 1; is_music_playing = 0; use_ma = 1;
    }

    const char *act_title = use_ma ? ma_title : dlna_title;
    int act_pos = use_ma ? ma_pos : dlna_pos;
    int act_dur = use_ma ? ma_dur : dlna_dur;

    if (is_voice_active) {
        lv_obj_add_flag(page_clock, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(page_music, LV_OBJ_FLAG_HIDDEN);
        lv_obj_clear_flag(page_voice, LV_OBJ_FLAG_HIDDEN);
    } else {
        lv_obj_add_flag(page_music, LV_OBJ_FLAG_HIDDEN);
        lv_obj_add_flag(page_voice, LV_OBJ_FLAG_HIDDEN);
        lv_obj_clear_flag(page_clock, LV_OBJ_FLAG_HIDDEN);
    }

    if (is_voice_active) {
        double t = (double)now_ms / 1000.0;
        int is_listen = (strcmp(voice_status, "listening") == 0);
        int is_think = (strcmp(voice_status, "thinking") == 0);
        double speed = is_listen ? 7.0 : (is_think ? 3.8 : 9.5);
        for (int i = 0; i < VOICE_BAR_COUNT; i++) {
            double center = 1.0 - fabs((double)i - 2.0) / 3.0;
            double w = 0.5 + 0.5 * sin(t * speed + i * 0.9);
            int min_h = is_think ? 10 : 12;
            int amp = is_think ? 22 : 42;
            int h = min_h + (int)(amp * w * center);
            lv_obj_set_height(voice_bars[i], h);
            lv_obj_set_y(voice_bars[i], (62 - h) / 2);
        }
        if (is_listen) {
            lv_label_set_text(lbl_v_badge, "我在听");
            lv_obj_set_style_text_color(lbl_v_badge, lv_color_hex(0x0284C7), 0);
        } else if (is_think) {
            lv_label_set_text(lbl_v_badge, "识别思考中");
            lv_obj_set_style_text_color(lbl_v_badge, lv_color_hex(0xD97706), 0);
        } else {
            lv_label_set_text(lbl_v_badge, "语音回复");
            lv_obj_set_style_text_color(lbl_v_badge, lv_color_hex(0x059669), 0);
        }
        static char last_v_text[256] = "";
        if (strcmp(last_v_text, voice_text) != 0) {
            snprintf(last_v_text, sizeof(last_v_text), "%s", voice_text);
            lv_label_set_text(lbl_v_text, voice_text[0] ? voice_text : "我在听，请说...");
        }
        char vtime[32];
        snprintf(vtime, sizeof(vtime), "%02d:%02d", tm_now.tm_hour, tm_now.tm_min);
        lv_label_set_text(lbl_v_time, vtime);
    } else {
        // Always stay on clock page; swap weather card for compact music footer while playing/paused
        double sec_frac = (double)tm_now.tm_sec + (double)ts.tv_nsec / 1e9;
        double breath = 0.5 + 0.5 * sin(sec_frac * M_PI * 2.0);
        lv_opa_t colon_opa = (lv_opa_t)(90 + (int)(165.0 * breath));
        lv_obj_set_style_text_opa(lbl_colon, colon_opa, 0);

        int32_t bar_val = (int32_t)(tm_now.tm_sec * 1000 + ts.tv_nsec / 1000000);
        lv_bar_set_value(bar_sec, bar_val, LV_ANIM_OFF);

        if (tm_now.tm_sec != last_sec) {
            last_sec = tm_now.tm_sec;
            char buf[16];
            snprintf(buf, sizeof(buf), "%02d", tm_now.tm_hour);
            lv_label_set_text(lbl_hour, buf);
            snprintf(buf, sizeof(buf), "%02d", tm_now.tm_min);
            lv_label_set_text(lbl_min, buf);
            snprintf(buf, sizeof(buf), "%02d", tm_now.tm_sec);
            lv_label_set_text(lbl_sec, buf);

            static const char *wdays[] = {"星期日", "星期一", "星期二", "星期三", "星期四", "星期五", "星期六"};
            char dbuf[64];
            snprintf(dbuf, sizeof(dbuf), "%d月%d日 %s",
                     tm_now.tm_mon + 1, tm_now.tm_mday, wdays[tm_now.tm_wday % 7]);
            lv_label_set_text(lbl_date, dbuf);

            char gbuf[96];
            snprintf(gbuf, sizeof(gbuf), "%s · %s", get_greeting(tm_now.tm_hour), st_city);
            lv_label_set_text(lbl_greeting, gbuf);

            char tbuf[40], hbuf[40];
            snprintf(tbuf, sizeof(tbuf), strchr(st_temp, 'C') ? "%s" : "%s°C", st_temp);
            snprintf(hbuf, sizeof(hbuf), strchr(st_hum, '%') ? "%s" : "%s%%", st_hum);
            lv_label_set_text(lbl_temp, tbuf);
            lv_label_set_text(lbl_hum, hbuf);
            if (wifi_ap_mode) {
                lv_obj_set_style_text_color(lbl_weather_desc, lv_color_hex(0xEA580C), 0);
                lv_label_set_text(lbl_weather_desc, "请连热点 Bonjour-Setup 配网");
            } else {
                lv_obj_set_style_text_color(lbl_weather_desc, lv_color_hex(0xA1887F), 0);
                lv_label_set_text(lbl_weather_desc, st_w_desc);
            }
        }

        if (is_music_active) {
            lv_obj_add_flag(env_card, LV_OBJ_FLAG_HIDDEN);
            lv_obj_clear_flag(clock_music_box, LV_OBJ_FLAG_HIDDEN);

            double t = (double)now_ms / 1000.0;
            for (int i = 0; i < CLOCK_EQ_COUNT; i++) {
                int h = 6;
                if (is_music_playing) {
                    double center_bias = 1.0 - fabs((double)i - 3.0) / 4.2;
                    double w1 = sin(t * 5.8 + i * 0.85);
                    double w2 = cos(t * 9.3 - i * 1.15);
                    double energy = 0.5 + 0.5 * (0.6 * w1 + 0.4 * w2);
                    h = 6 + (int)(26.0 * energy * center_bias);
                    if (h < 5) h = 5;
                    if (h > 30) h = 30;
                }
                lv_obj_set_height(clock_eq_bars[i], h);
                lv_obj_set_y(clock_eq_bars[i], 40 - h);
            }

            char full_t[160];
            snprintf(full_t, sizeof(full_t), "%s %s",
                     is_music_playing ? "♪" : "⏸",
                     (act_title && act_title[0]) ? act_title : "正在播放音乐");
            if (strcmp(last_title, full_t) != 0) {
                snprintf(last_title, sizeof(last_title), "%s", full_t);
                lv_label_set_text(lbl_cm_title, full_t);
            }

            int pct = (act_dur > 0) ? (act_pos * 100 / act_dur) : 0;
            if (pct < 0) pct = 0;
            if (pct > 100) pct = 100;
            lv_bar_set_value(bar_cm_prog, pct, LV_ANIM_OFF);
        } else {
            lv_obj_add_flag(clock_music_box, LV_OBJ_FLAG_HIDDEN);
            lv_obj_clear_flag(env_card, LV_OBJ_FLAG_HIDDEN);
            last_title[0] = '\0';
        }
    }

    if (toast_box && !lv_obj_has_flag(toast_box, LV_OBJ_FLAG_HIDDEN)) {
        if ((int32_t)(now_ms - toast_hide_tick) >= 0) {
            lv_obj_add_flag(toast_box, LV_OBJ_FLAG_HIDDEN);
        }
    }
}

int main(void) {
    setenv("TZ", "CST-8", 1);
    tzset();

    init_fb();
    init_keys();
    read_state_files();

    lv_init();
    lv_tick_set_cb(my_tick_cb);

    lv_display_t *disp = lv_display_create(SCREEN_W, SCREEN_H);
    lv_display_set_flush_cb(disp, fb_flush_cb);
    lv_display_set_buffers(disp, draw_buf, NULL, sizeof(draw_buf), LV_DISPLAY_RENDER_MODE_PARTIAL);

    font_time = lv_freetype_font_create("/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
                                        LV_FREETYPE_FONT_RENDER_MODE_BITMAP, 54, LV_FREETYPE_FONT_STYLE_NORMAL);
    font_colon = lv_freetype_font_create("/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
                                         LV_FREETYPE_FONT_RENDER_MODE_BITMAP, 46, LV_FREETYPE_FONT_STYLE_NORMAL);
    font_sec = lv_freetype_font_create("/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
                                       LV_FREETYPE_FONT_RENDER_MODE_BITMAP, 18, LV_FREETYPE_FONT_STYLE_NORMAL);
    font_cn_md = lv_freetype_font_create("/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
                                         LV_FREETYPE_FONT_RENDER_MODE_BITMAP, 18, LV_FREETYPE_FONT_STYLE_NORMAL);
    font_cn_sm = lv_freetype_font_create("/usr/share/fonts/wqy-zenhei/wqy-zenhei.ttc",
                                         LV_FREETYPE_FONT_RENDER_MODE_BITMAP, 13, LV_FREETYPE_FONT_STYLE_NORMAL);

    build_ui();

    while (1) {
        poll_keys();
        update_ui();
        lv_timer_handler();
        usleep(16000); // ~60fps
    }

    return 0;
}
